"""Tenant-scoped PostgreSQL persistence for runs."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from packages.contracts.runtime import PlatformRunStatus, PresentationEvent, PresentationEventType
from packages.platform_core.adapters.postgres.conversations import lock_branch, message_from_row
from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.conversations import (
    MessageNode,
    RunCommand,
    RunCommandType,
    RunConflictError,
    RunRecord,
)
from packages.platform_core.domain.run_trace import completion_metrics
from packages.platform_core.domain.tenancy import TenantContext


class PostgresRunRepository(PostgresRepository):
    def input_message(self, ctx: TenantContext, run_id: str) -> MessageNode:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(text("""
                SELECT * FROM conversation.message_nodes WHERE run_id=:run AND role='user'
            """), {"run": run_id}).mappings().one()
            return message_from_row(row)

    def get_command(self, ctx: TenantContext, run_id: str, command_id: str) -> RunCommand:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(text("""
                SELECT * FROM runtime.run_commands
                WHERE run_id=:run AND command_id=:cmd AND status='accepted'
            """), {"run": run_id, "cmd": command_id}).mappings().one()
            return self._to_cmd(row)

    def quarantine(self, ctx: TenantContext, run_id: str, revision: str) -> bool:
        # Lock the lease before testing expiry so a concurrent renewal wins if it commits first.
        # A disconnected worker might still own processes. Retain the branch reservation.
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(text("""
                UPDATE runtime.runs r SET status='CLEANUP_PENDING', updated_at=NOW(),
                    error_message='执行连接中断，等待核实运行状态'
                WHERE r.tenant_id=:tenant AND r.run_id=:run AND r.principal_id=:owner
                  AND r.completed_at IS NULL AND r.status IN ('PREPARING','RUNNING')
                  AND COALESCE(r.turn_revision, r.updated_at)=CAST(:rev AS timestamptz)
                  AND COALESCE((
                      SELECT l.expires_at <= NOW() FROM runtime.run_leases l
                      WHERE l.tenant_id=r.tenant_id AND l.thread_id=r.runtime_thread_id
                      FOR UPDATE
                  ), TRUE)
            """), {"tenant": ctx.tenant_id, "run": run_id, "owner": ctx.principal_id, "rev": revision})
            return int(res.rowcount or 0) == 1

    def list_reconciliation_candidates(
        self,
        ctx: TenantContext,
        *,
        stale_after_seconds: int = 20,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """List orphaned queued/recovering runs and expired-lease preparing/running runs under tenant RLS."""
        params = {"tenant": ctx.tenant_id, "owner": ctx.principal_id, "stale": max(0, stale_after_seconds)}
        with self._db.tenant_transaction(ctx) as conn:
            orphans = [
                dict(row)
                for row in conn.execute(text("""
                    SELECT r.run_id, r.tenant_id, r.principal_id, r.updated_at,
                           (SELECT c.command_id FROM runtime.run_commands c
                            WHERE r.status='RECOVERING' AND c.tenant_id=r.tenant_id
                              AND c.principal_id=r.principal_id AND c.run_id=r.run_id
                              AND c.status='accepted' AND c.command_type IN ('continue','retry')
                              AND c.created_at <= r.updated_at AND (r.turn_revision IS NULL OR c.created_at > r.turn_revision)
                            ORDER BY c.created_at DESC, c.command_id DESC LIMIT 1) AS pending_cmd
                    FROM runtime.runs r
                    LEFT JOIN runtime.run_leases l
                      ON l.tenant_id=r.tenant_id AND l.thread_id=r.runtime_thread_id
                    WHERE r.tenant_id=:tenant AND r.principal_id=:owner AND r.completed_at IS NULL
                      AND (r.status='RECOVERING' OR (r.status='QUEUED' AND r.started_at IS NULL AND r.turn_revision IS NULL))
                      AND r.updated_at <= NOW() - make_interval(secs => :stale)
                      AND (l.expires_at IS NULL OR l.expires_at <= NOW())
                    ORDER BY r.updated_at, r.run_id LIMIT 20
                """), params).mappings()
            ]
            expired_active = [
                dict(row)
                for row in conn.execute(text("""
                    SELECT r.run_id, r.turn_revision, r.updated_at
                    FROM runtime.runs r
                    LEFT JOIN runtime.run_leases l
                      ON l.tenant_id=r.tenant_id AND l.thread_id=r.runtime_thread_id
                    WHERE r.tenant_id=:tenant AND r.principal_id=:owner AND r.completed_at IS NULL
                      AND r.status IN ('PREPARING','RUNNING')
                      AND r.updated_at <= NOW() - make_interval(secs => :stale)
                      AND (l.expires_at IS NULL OR l.expires_at <= NOW())
                    ORDER BY r.updated_at, r.run_id LIMIT 20
                """), params).mappings()
            ]
        return orphans, expired_active

    def controls(self, ctx: TenantContext, run_id: str) -> list[RunCommand]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(text("""
                SELECT * FROM runtime.run_commands WHERE run_id=:run AND status='accepted'
                AND command_type IN ('cancel','pause','steer','follow_up') ORDER BY created_at
            """), {"run": run_id}).mappings()
            return [self._to_cmd(row) for row in rows]

    @staticmethod
    def _lock_control(conn, ctx, run: RunRecord, version: int | None) -> None:
        if version is not None and not conn.scalar(text("""
            SELECT 1 FROM conversation.conversations WHERE conversation_id=:cid AND status='active'
              AND manager_kind='group_agent' AND owner_principal_id=:pid AND control_version=:version FOR UPDATE
        """), {"cid": run.conversation_id, "pid": ctx.principal_id, "version": version}):
            raise RunConflictError("Session control state changed concurrently")

    def create_run(self, ctx: TenantContext, run: RunRecord, *, control_version: int | None = None) -> RunRecord:
        with self._db.tenant_transaction(ctx) as conn:
            if control_version is not None:
                lock_branch(conn, run.branch_id)
                self._lock_control(conn, ctx, run, control_version)
            return self.insert_run(conn, run)

    def create_managed_retry(
        self, ctx: TenantContext, run: RunRecord, *, failed: RunRecord, control_version: int,
    ) -> tuple[RunRecord, bool]:
        """Reserve the branch only while the displayed failure is still its last, safe assignment."""
        from packages.platform_core.adapters.postgres.conversations import insert_message
        from packages.platform_core.domain.group_execution import reference_id

        with self._db.tenant_transaction(ctx) as conn:
            head = lock_branch(conn, run.branch_id)
            self._lock_control(conn, ctx, run, control_version)
            latest = conn.execute(text("""
                SELECT * FROM runtime.runs WHERE branch_id=:bid ORDER BY created_at DESC, run_id DESC LIMIT 1
            """), {"bid": run.branch_id}).mappings().first()
            if latest and latest["run_id"] == run.run_id and latest["principal_id"] == ctx.principal_id:
                return self._to_run(latest), False
            if not latest or latest["run_id"] != failed.run_id:
                raise RunConflictError("会话已有新进展，请核实最新结果后发送新指令。")
            safe = conn.scalar(text("""
                SELECT 1 FROM runtime.runs r
                JOIN conversation.conversations c ON c.conversation_id=r.conversation_id
                JOIN conversation.message_nodes m ON m.node_id=:head AND m.run_id=r.run_id
                JOIN collab.group_agents a ON a.agent_id=c.manager_agent_id AND a.group_id=c.manager_group_id AND a.enabled
                JOIN collab.groups g ON g.group_id=c.manager_group_id AND NOT g.archived
                JOIN collab.group_members gm ON gm.group_id=g.group_id AND gm.principal_id=:pid
                JOIN collab.group_tasks t ON t.run_id=r.run_id AND t.group_id=c.manager_group_id
                    AND t.owner_agent_id=c.manager_agent_id AND t.initiator_principal_id=r.principal_id
                    AND t.managed_conversation_id=c.conversation_id AND t.managed_branch_id=r.branch_id
                WHERE c.conversation_id=:cid AND c.default_branch_id=:bid
                  AND c.control_owner='user' AND c.control_principal_id=:pid
                  AND r.run_id=:source AND r.updated_at=:revision AND r.principal_id=:pid
                  AND r.branch_id=:bid AND r.runtime_thread_id=:thread AND r.prompt_text=:prompt
                  AND r.model_id=:model AND r.skill_versions=CAST(:skills AS jsonb)
                  AND r.knowledge_space_id IS NOT DISTINCT FROM CAST(:space AS text)
                  AND r.status='FAILED' AND r.completed_at IS NOT NULL AND r.pending_interaction IS NULL
                  AND r.connector_calls='{}'::jsonb AND r.output_text=''
                  AND m.role='user' AND m.branch_id=:bid AND m.content=r.prompt_text
                  AND t.status='FAILED' AND t.payload->>'kind'='execution'
                  AND t.payload->'draft_only'='false'::jsonb
                  AND t.payload->'grant' = c.execution_policy - ARRAY[
                      'task_id','assignment_id','parent_task_id','source_message_id',
                      'coordinator_agent_id','initiator_principal_id','max_runs'
                  ]::text[]
                  AND t.payload->'operations_started'='false'::jsonb AND t.payload->'valid_output'='false'::jsonb
                  AND COALESCE(t.payload->'resources', '{}'::jsonb)='{}'::jsonb
                  AND COALESCE(t.payload->'warnings', '{}'::jsonb)='{}'::jsonb
                  AND t.payload->'result'=CAST(:failure AS jsonb)
                  AND t.task_id=(SELECT task_id FROM collab.group_tasks WHERE managed_branch_id=:bid
                                 AND payload->>'kind'='execution' ORDER BY created_at DESC, task_id DESC LIMIT 1)
            """), {
                "head": head["head_node_id"], "cid": run.conversation_id, "bid": run.branch_id,
                "pid": ctx.principal_id, "source": failed.run_id, "revision": failed.updated_at,
                "thread": run.runtime_thread_id, "prompt": run.prompt_text,
                "model": run.model_id, "skills": json.dumps(dict(run.skill_versions)), "space": run.knowledge_space_id,
                "failure": json.dumps({
                    "status": "failed", "verification": [], "warnings": ["run_failed"], "requires_user_action": False,
                }),
            })
            if not safe:
                raise RunConflictError("上次执行的状态或结果无法确认，请先核实，再发送新指令。")
            saved = self.insert_run(conn, run)
            insert_message(conn, MessageNode(
                node_id=reference_id("msg", run.run_id), conversation_id=run.conversation_id,
                branch_id=run.branch_id, tenant_id=ctx.tenant_id, parent_node_id=head["head_node_id"],
                role="user", content=run.prompt_text, run_id=run.run_id,
            ))
            return saved, True

    @classmethod
    def insert_run(cls, conn: Any, run: RunRecord) -> RunRecord:
        if lock_branch(conn, run.branch_id)["archived"]:
            raise RunConflictError("Branch is archived")
        row = conn.execute(
            text(
                """
                INSERT INTO runtime.runs (
                    run_id, tenant_id, principal_id, conversation_id, branch_id,
                    runtime_thread_id, status, model_id, permission_mode, reasoning_effort, skill_versions, knowledge_space_id, prompt_text
                )
                VALUES (:rid, :tid, :pid, :cid, :bid, :rtid, :status, :mid, :pmode, :effort, CAST(:skills AS jsonb), :knowledge, :prompt)
                ON CONFLICT (tenant_id, branch_id)
                WHERE status NOT IN ('COMPLETED', 'CANCELLED', 'FAILED') DO NOTHING
                RETURNING run_id, tenant_id, principal_id, conversation_id, branch_id,
                          runtime_thread_id, status, model_id, permission_mode, reasoning_effort, skill_versions, knowledge_space_id, prompt_text,
                          output_text, error_message, pending_interaction,
                          created_at, started_at, completed_at, updated_at
                """
            ),
            {
                "rid": run.run_id,
                "tid": run.tenant_id,
                "pid": run.principal_id,
                "cid": run.conversation_id,
                "bid": run.branch_id,
                "rtid": run.runtime_thread_id,
                "status": run.status.value,
                "mid": run.model_id,
                "pmode": run.permission_mode,
                "effort": run.reasoning_effort,
                "skills": json.dumps(dict(run.skill_versions)),
                "knowledge": run.knowledge_space_id,
                "prompt": run.prompt_text,
            },
        ).mappings().one_or_none()
        if row is None:
            raise RunConflictError("This branch already has an active run")
        return cls._to_run(row)

    def get_run(self, ctx: TenantContext, run_id: str) -> RunRecord | None:
        row = self._db.row(ctx, """
            SELECT run_id, tenant_id, principal_id, conversation_id, branch_id, runtime_thread_id, status, model_id, permission_mode, reasoning_effort, skill_versions, knowledge_space_id, prompt_text, output_text, error_message, pending_interaction, created_at, started_at, completed_at, updated_at
            FROM runtime.runs
            WHERE run_id = :rid
        """,
            rid=run_id,
        )
        return self._to_run(row) if row else None

    def reopen_failed_run(
        self,
        ctx: TenantContext,
        run_id: str,
        *,
        expected: RunRecord,
        control_version: int | None = None,
    ) -> RunRecord | None:
        """Atomically reopen the branch's latest FAILED run back to RECOVERING without adding a duplicate user turn."""
        with self._db.tenant_transaction(ctx) as conn:
            if lock_branch(conn, expected.branch_id)["archived"]:
                raise RunConflictError("Branch is archived")
            self._lock_control(conn, ctx, expected, control_version)
            latest_rid = conn.execute(
                text(
                    "SELECT run_id FROM runtime.runs WHERE branch_id = :bid ORDER BY created_at DESC LIMIT 1"
                ),
                {"bid": expected.branch_id},
            ).scalar()
            if latest_rid != run_id:
                raise RunConflictError("Only the latest run on this branch can be retried")
            try:
                row = conn.execute(
                    text(
                        """
                        UPDATE runtime.runs
                        SET status = 'RECOVERING',
                            error_message = NULL,
                            pending_interaction = NULL,
                            completed_at = NULL,
                            updated_at = NOW()
                        WHERE run_id = :rid
                          AND status = 'FAILED'
                          AND completed_at IS NOT NULL
                          AND updated_at = :revision
                        RETURNING run_id, tenant_id, principal_id, conversation_id, branch_id,
                                  runtime_thread_id, status, model_id, permission_mode, reasoning_effort,
                                  skill_versions, knowledge_space_id, prompt_text, output_text,
                                  error_message, pending_interaction, created_at, started_at,
                                  completed_at, updated_at
                        """
                    ),
                    {"rid": run_id, "revision": expected.updated_at},
                ).mappings().one_or_none()
            except IntegrityError as exc:
                raise RunConflictError("This branch already has an active run") from exc
        return self._to_run(row) if row else None

    def list_runs_for_branch(self, ctx: TenantContext, branch_id: str, *, limit: int = 50) -> list[RunRecord]:
        rows = self._db.rows(ctx, """
            SELECT run_id, tenant_id, principal_id, conversation_id, branch_id, runtime_thread_id, status, model_id, permission_mode, reasoning_effort, skill_versions, knowledge_space_id, prompt_text, output_text, error_message, pending_interaction, created_at, started_at, completed_at, updated_at
            FROM runtime.runs
            WHERE branch_id = :bid
            ORDER BY created_at DESC LIMIT :lim
        """,
            bid=branch_id,
            lim=limit,
        )
        return [self._to_run(r) for r in rows]

    def count_runs_for_conversation(self, ctx: TenantContext, conversation_id: str) -> int:
        val = self._db.scalar(
            ctx,
            "SELECT COUNT(*) FROM runtime.runs WHERE conversation_id = :cid",
            cid=conversation_id,
        )
        return int(val or 0)

    def update_run_state(
        self,
        ctx: TenantContext,
        run_id: str,
        *,
        status: PlatformRunStatus,
        output_text: str | None = None,
        error_message: str | None = None,
        pending_interaction: Any = None,
        started: bool = False,
        completed: bool = False,
        expected: RunRecord | None = None,
        fencing_token: int | None = None,
        claim_fencing_token: int | None = None,
        control_version: int | None = None,
    ) -> RunRecord | None:
        pending_json = (
            json.dumps(dict(pending_interaction), ensure_ascii=False, default=str)
            if pending_interaction is not None
            else None
        )
        row = self._db.row(ctx, """
            WITH verified AS (
                SELECT c.conversation_id FROM conversation.conversations c
                WHERE CAST(:version AS integer) IS NOT NULL AND c.control_version=:version
                  AND c.conversation_id=(SELECT r.conversation_id FROM runtime.runs r WHERE r.run_id=:rid)
                  AND c.manager_kind='group_agent' AND c.status='active' FOR UPDATE
            )
            UPDATE runtime.runs
            SET status = :status,
                turn_revision = CASE WHEN :started THEN updated_at ELSE turn_revision END,
                fencing_token = CASE
                    WHEN CAST(:claim_ftok AS bigint) IS NOT NULL THEN CAST(:claim_ftok AS bigint)
                    ELSE fencing_token
                END,
                output_text = COALESCE(:out, output_text),
                error_message = :err,
                pending_interaction = CAST(:pending AS jsonb),
                started_at = CASE WHEN :started AND started_at IS NULL THEN NOW() ELSE started_at END,
                completed_at = CASE WHEN :completed THEN NOW() ELSE completed_at END,
                updated_at = NOW()
            WHERE run_id = :rid AND completed_at IS NULL AND status <> 'CLEANUP_PENDING'
              AND (CAST(:version AS integer) IS NULL OR conversation_id IN (SELECT conversation_id FROM verified))
              AND (CAST(:previous AS text) IS NULL OR
                   (status = :previous AND updated_at = :revision))
              AND (CAST(:claim_ftok AS bigint) IS NULL OR fencing_token <= CAST(:claim_ftok AS bigint))
              AND (CAST(:ftok AS bigint) IS NULL OR fencing_token = CAST(:ftok AS bigint))
            RETURNING run_id, tenant_id, principal_id, conversation_id, branch_id,
                      runtime_thread_id, status, model_id, permission_mode, reasoning_effort, skill_versions, knowledge_space_id, prompt_text,
                      output_text, error_message, pending_interaction,
                      created_at, started_at, completed_at, updated_at
        """,
            rid=run_id,
            status=status.value, version=control_version,
            out=output_text,
            err=error_message,
            pending=pending_json,
            started=started,
            completed=completed,
            previous=expected.status.value if expected else None,
            revision=expected.updated_at if expected else None,
            ftok=fencing_token,
            claim_ftok=claim_fencing_token,
        )
        return self._to_run(row) if row else None

    def get_connector_calls(self, ctx: TenantContext, run_id: str) -> dict[str, int]:
        with self._db.tenant_transaction(ctx) as conn:
            raw = conn.execute(
                text("SELECT connector_calls FROM runtime.runs WHERE run_id = :rid"),
                {"rid": run_id},
            ).scalar()
        if not isinstance(raw, dict):
            return {}
        return {str(k): int(v) for k, v in raw.items() if isinstance(v, int)}

    def increment_connector_call(self, ctx: TenantContext, run_id: str, capability_id: str, *, limit: int) -> tuple[bool, int]:
        """Atomically consume 1 call from persisted per-run connector budget (survives worker restart)."""
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text("SELECT connector_calls FROM runtime.runs WHERE run_id = :rid FOR UPDATE"),
                {"rid": run_id},
            ).first()
            if row is None:
                return False, 0
            counts = dict(row[0] or {}) if isinstance(row[0], dict) else {}
            used = int(counts.get(capability_id, 0))
            if used >= limit:
                return False, 0
            used += 1
            counts[capability_id] = used
            conn.execute(
                text("UPDATE runtime.runs SET connector_calls = CAST(:counts AS jsonb) WHERE run_id = :rid"),
                {"rid": run_id, "counts": json.dumps(counts)},
            )
            return True, max(0, limit - used)

    def append_event(self, ctx: TenantContext, event: PresentationEvent) -> None:
        self._db.execute(ctx, """
            INSERT INTO runtime.run_events (
                event_id, sequence, run_id, tenant_id, conversation_id,
                branch_id, schema_version, event_type, payload
            )
            VALUES (:eid, :seq, :rid, :tid, :cid, :bid, :sv, :etype, CAST(:payload AS jsonb))
        """,
            eid=event.event_id,
            seq=event.sequence,
            rid=event.run_id,
            tid=event.tenant_id,
            cid=event.conversation_id,
            bid=event.branch_id,
            sv=event.schema_version,
            etype=event.event_type.value,
            payload=json.dumps(dict(event.payload), ensure_ascii=False, default=str),
        )

    def list_events(
        self,
        ctx: TenantContext,
        run_id: str,
        *,
        after_sequence: int = 0,
        limit: int = 500,
    ) -> list[PresentationEvent]:
        rows = self._db.rows(ctx, """
            SELECT event_id, sequence, run_id, tenant_id, conversation_id, branch_id, schema_version, event_type, payload, created_at
            FROM runtime.run_events
            WHERE run_id = :rid AND sequence > :after
            ORDER BY sequence ASC LIMIT :lim
        """,
            rid=run_id,
            after=after_sequence,
            lim=limit,
        )
        return [self._to_event(r) for r in rows]

    @staticmethod
    def _to_event(row: Any) -> PresentationEvent:
        return record(
            PresentationEvent, row,
            event_type=PresentationEventType(row["event_type"]),
            payload=row["payload"] or {},
            timestamp=row["created_at"],
        )

    def message_metrics(
        self, ctx: TenantContext, conversation_id: str, run_ids: Sequence[str],
    ) -> dict[str, dict[str, Any]]:
        if not run_ids:
            return {}
        rows = self._db.rows(ctx, """
            SELECT r.run_id, e.payload,
                   EXTRACT(EPOCH FROM r.completed_at - COALESCE(r.started_at, r.created_at)) * 1000 AS elapsed_ms
            FROM runtime.runs r LEFT JOIN LATERAL (
                SELECT payload FROM runtime.run_events
                WHERE tenant_id=r.tenant_id AND conversation_id=r.conversation_id AND branch_id=r.branch_id
                  AND run_id=r.run_id AND event_type='RunCompleted'
                ORDER BY sequence DESC LIMIT 1
            ) e ON TRUE
            WHERE r.conversation_id=:cid AND r.run_id=ANY(:ids)
        """, cid=conversation_id, ids=list(run_ids))
        return {row.run_id: completion_metrics(row.payload, elapsed_ms=row.elapsed_ms) for row in rows}

    def trace_events(
        self, ctx: TenantContext, conversation_id: str, run_ids: Sequence[str], *, summaries_only: bool = False,
    ) -> dict[str, list[PresentationEvent]]:
        """Read the trace projection only. Join runs to verify the conversation of every task in the page."""
        if not run_ids:
            return {}
        types = [PresentationEventType.ACTIVITY_SUMMARY_UPDATED.value]
        if not summaries_only:
            types.extend([PresentationEventType.THINKING_DELTA.value, PresentationEventType.RUN_COMPLETED.value])
        traces: dict[str, list[PresentationEvent]] = {}
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(text("""
                SELECT e.* FROM runtime.run_events e
                JOIN runtime.runs r USING (tenant_id, conversation_id, branch_id, run_id)
                WHERE e.conversation_id=:cid AND e.run_id=ANY(:ids) AND e.event_type=ANY(:types)
                ORDER BY e.run_id, e.sequence
            """), {"cid": conversation_id, "ids": list(run_ids), "types": types}).mappings()
            for row in rows:
                traces.setdefault(row.run_id, []).append(self._to_event(row))
        return traces

    def get_last_sequence(self, ctx: TenantContext, run_id: str) -> int:
        with self._db.tenant_transaction(ctx) as conn:
            val = conn.execute(
                text("SELECT COALESCE(MAX(sequence), 0) FROM runtime.run_events WHERE run_id = :rid"),
                {"rid": run_id},
            ).scalar()
        return int(val or 0)

    def record_command(self, ctx: TenantContext, command: RunCommand) -> tuple[RunCommand, bool]:
        with self._db.tenant_transaction(ctx) as conn:
            if "_control_version" in command.payload and not conn.scalar(text("""
                SELECT 1 FROM conversation.conversations c JOIN runtime.runs r ON c.conversation_id=r.conversation_id
                WHERE r.run_id=:run AND c.status='active' AND c.manager_kind='group_agent'
                  AND c.control_version=:version AND (NOT :agent OR c.control_owner='agent')
                FOR UPDATE OF c
            """), {"run": command.run_id, "version": command.payload["_control_version"],
                   "agent": command.payload["_agent"]}):
                raise RunConflictError("Session control state changed concurrently")
            inserted = conn.execute(
                text(
                    """
                    INSERT INTO runtime.run_commands (
                        command_id, run_id, tenant_id, principal_id,
                        idempotency_key, command_type, payload, status
                    )
                    VALUES (:cid, :rid, :tid, :pid, :ikey, :ctype, CAST(:payload AS jsonb), :status)
                    ON CONFLICT (run_id, idempotency_key) DO NOTHING
                    RETURNING command_id, run_id, tenant_id, principal_id,
                              idempotency_key, command_type, payload, status, created_at, processed_at
                    """
                ),
                {
                    "cid": command.command_id,
                    "rid": command.run_id,
                    "tid": command.tenant_id,
                    "pid": command.principal_id,
                    "ikey": command.idempotency_key,
                    "ctype": command.command_type.value,
                    "payload": json.dumps(dict(command.payload), ensure_ascii=False, default=str),
                    "status": command.status,
                },
            ).mappings().first()
            if inserted is not None:
                if command.payload.get("draft_only") is True and not conn.scalar(text("""
                    UPDATE collab.group_tasks t SET payload=jsonb_set(t.payload, '{draft_only}', 'true'::jsonb),
                        updated_at=now()
                    WHERE t.run_id=:rid AND t.initiator_principal_id=:pid AND t.status='RUNNING'
                      AND t.payload->>'kind'='execution' AND EXISTS (
                        SELECT 1 FROM runtime.runs r WHERE r.run_id=t.run_id AND r.status='RUNNING'
                          AND r.principal_id=:pid AND r.completed_at IS NULL)
                    RETURNING task_id
                """), {"rid": command.run_id, "pid": ctx.principal_id}):
                    raise RunConflictError("Assignment no longer active")
                return self._to_cmd(inserted), True
            existing = conn.execute(
                text(
                    "SELECT command_id, run_id, tenant_id, principal_id, "
                    "idempotency_key, command_type, payload, status, created_at, processed_at "
                    "FROM runtime.run_commands WHERE run_id = :rid AND idempotency_key = :ikey"
                ),
                {"rid": command.run_id, "ikey": command.idempotency_key},
            ).mappings().one()
        return self._to_cmd(existing), False

    def mark_command_processed(self, ctx: TenantContext, command_id: str, *, status: str = "processed") -> None:
        self._db.execute(ctx, """
            UPDATE runtime.run_commands SET status = :st, processed_at = NOW() WHERE command_id = :cid AND status='accepted'
        """, st=status, cid=command_id)

    @staticmethod
    def _to_run(r: Any) -> RunRecord:
        return record(
            RunRecord, r,
            status=PlatformRunStatus(r["status"]),
            pending_interaction=dict(r["pending_interaction"]) if r["pending_interaction"] else None,
        )

    @staticmethod
    def _to_cmd(r: Any) -> RunCommand:
        return record(
            RunCommand, r,
            command_type=RunCommandType(r["command_type"]),
            payload=dict(r["payload"] or {}),
        )
