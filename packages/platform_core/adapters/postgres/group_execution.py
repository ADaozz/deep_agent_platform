"""Short transactions for managed assignments. Temporal delivery happens after commit."""

import json
from collections.abc import Sequence
from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.conversations import (
    PostgresConversationRepository,
    insert_message,
    lock_branch,
)
from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.groups import _lock_tasks, _to_task, insert_task
from packages.platform_core.adapters.postgres.runs import PostgresRunRepository
from packages.platform_core.domain.conversations import MessageNode, RunConflictError, RunRecord
from packages.platform_core.domain.group_execution import Assignment, DispatchDeferred, check_plan, reference_id
from packages.platform_core.domain.groups import GroupRecord, GroupTaskRecord
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext


def _children(conn: Any, group_id: str, root: str) -> list[GroupTaskRecord]:
    return [_to_task(row) for row in conn.execute(text("""
        SELECT * FROM collab.group_tasks
        WHERE group_id=:gid AND parent_task_id=:root AND payload->>'kind'='execution'
        ORDER BY created_at, task_id
    """), {"gid": group_id, "root": root}).mappings()]


class PostgresExecutionRepository(PostgresRepository):
    def children(self, ctx: TenantContext, group_id: str, root: str) -> list[GroupTaskRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            return _children(conn, group_id, root)

    def session_heads(self, ctx: TenantContext, ids: Sequence[str]) -> dict[str, dict]:
        if not ids:
            return {}
        rows = self._db.rows(ctx, """
            SELECT c.conversation_id, c.session_status, a.task_id, a.trigger_message_id AS source_message_id,
                   a.parent_task_id, a.idempotency_key AS assignment_id, a.status AS execution_status, a.run_id AS assignment_run_id,
                   r.run_id AS latest_run_id, r.status AS latest_run_status
            FROM conversation.conversations c
            LEFT JOIN LATERAL (
                SELECT task_id, trigger_message_id, parent_task_id, idempotency_key, status, run_id
                FROM collab.group_tasks t WHERE t.tenant_id=c.tenant_id AND t.group_id=c.manager_group_id
                  AND t.managed_conversation_id=c.conversation_id AND t.managed_branch_id=c.default_branch_id
                  AND t.payload->>'kind'='execution' AND t.initiator_principal_id=:pid
                ORDER BY t.created_at DESC, t.task_id DESC LIMIT 1
            ) a ON true
            LEFT JOIN LATERAL (
                SELECT run_id, status FROM runtime.runs
                WHERE conversation_id=c.conversation_id AND branch_id=c.default_branch_id AND principal_id=:pid
                ORDER BY created_at DESC, run_id DESC LIMIT 1
            ) r ON a.status IS DISTINCT FROM 'QUEUED'
            WHERE c.manager_kind='group_agent' AND c.conversation_id=ANY(:ids) AND c.owner_principal_id=:pid
        """, ids=list(ids), pid=ctx.principal_id)
        return {r["conversation_id"]: {**dict(r), "session_status": (
            r["execution_status"].lower() if r["execution_status"] in {"CANCELLED", "FAILED"} and (
                r["latest_run_status"] == "COMPLETED" and r["latest_run_id"] == r["assignment_run_id"]
            ) else "queued" if r["execution_status"] == "QUEUED"
            else "waiting" if r["latest_run_status"] == "CLEANUP_PENDING" or (
                r["execution_status"] == "RUNNING" and r["latest_run_status"] == "COMPLETED"
            ) else r["session_status"]
        )} for r in rows}

    def reserve(self, ctx: TenantContext, group: GroupRecord, assignment: Assignment) -> GroupTaskRecord:
        task, conv = assignment.task, assignment.conversation
        with self._db.tenant_transaction(ctx) as conn:
            _lock_tasks(conn, ctx, group.group_id)
            parent = conn.execute(text("""
                SELECT * FROM collab.group_tasks WHERE group_id=:gid AND task_id=:root
                    AND payload->>'kind'='coordinator' AND initiator_principal_id=:pid AND owner_agent_id=:bot FOR UPDATE
            """), {"gid": group.group_id, "root": task.parent_task_id, "pid": ctx.principal_id,
                   "bot": task.payload["coordinator_agent_id"]}).mappings().first()
            if not parent:
                raise AuthorizationError("Invalid assignment origin")
            children = _children(conn, group.group_id, parent["task_id"])
            for existing in children:
                if existing.idempotency_key == task.idempotency_key:
                    if existing.payload["request_key"] != task.payload["request_key"]:
                        raise RunConflictError("Assignment key already used with different inputs")
                    return existing
            check_plan(group, _to_task(parent), children, task)
            if not assignment.reuse:
                PostgresConversationRepository.insert_conversation(conn, conv, assignment.branch)
            else:
                self._lock_session(conn, ctx, task)
                if not conn.scalar(text("""
                    SELECT (SELECT run_id FROM runtime.runs WHERE branch_id=:bid
                            ORDER BY created_at DESC, run_id DESC LIMIT 1)
                               IS NOT DISTINCT FROM CAST(:expected AS text)
                       AND NOT EXISTS (SELECT 1 FROM collab.group_tasks WHERE managed_branch_id=:bid
                            AND payload->>'kind'='execution' AND status IN ('QUEUED','RUNNING'))
                """), {"bid": task.managed_branch_id, "expected": assignment.expected_run_id}):
                    raise RunConflictError("Another assignment already owns this session")
            saved = insert_task(conn, {**vars(task), "payload_json": json.dumps(task.payload)})
            conn.execute(text("""
                UPDATE collab.group_tasks SET payload=payload || jsonb_build_object(
                    'report_pending', true, 'assignment_count', CAST(:count AS integer),
                    'plan_budget', CAST(:budget AS integer))
                WHERE task_id=:root
            """), {"root": task.parent_task_id, "count": len(children) + 1,
                   "budget": min(group.token_budget, parent["payload"].get("plan_budget", group.token_budget))})
            return saved

    @staticmethod
    def _lock_session(conn: Any, ctx: TenantContext, task: GroupTaskRecord) -> None:
        if not conn.scalar(text("""
            SELECT 1 FROM conversation.conversations
            WHERE conversation_id=:cid AND default_branch_id=:bid AND manager_group_id=:gid
              AND manager_agent_id=:agent AND owner_principal_id=:pid AND status='active'
              AND control_owner='agent' AND control_version=:version FOR UPDATE
        """), {"cid": task.managed_conversation_id, "bid": task.managed_branch_id, "gid": task.group_id,
               "agent": task.owner_agent_id, "pid": ctx.principal_id, "version": task.payload["control_version"]}):
            raise RunConflictError("Session control state changed concurrently")

    def launch(self, ctx: TenantContext, task: GroupTaskRecord, run: RunRecord) -> RunRecord:
        with self._db.tenant_transaction(ctx) as conn:
            _lock_tasks(conn, ctx, task.group_id)
            params = {"tid": task.task_id, "pid": ctx.principal_id, "gid": task.group_id, "rid": run.run_id,
                      "cid": run.conversation_id, "bid": run.branch_id}
            ready = conn.execute(text("""
                SELECT g.max_concurrency FROM collab.group_tasks t
                JOIN collab.groups g ON g.group_id=t.group_id AND NOT g.archived
                JOIN collab.group_members m ON m.group_id=g.group_id AND m.principal_id=:pid
                JOIN collab.group_agents a ON a.agent_id=t.owner_agent_id AND a.group_id=g.group_id AND a.enabled
                JOIN collab.group_tasks p ON p.task_id=t.parent_task_id AND p.status IN ('RUNNING','COMPLETED')
                  AND p.payload->>'cancel_requested' IS DISTINCT FROM 'true'
                WHERE t.task_id=:tid AND t.group_id=:gid AND t.initiator_principal_id=:pid
                  AND t.payload->>'kind'='execution' AND p.payload->>'kind'='coordinator'
                  AND p.group_id=t.group_id AND p.initiator_principal_id=t.initiator_principal_id
                  AND t.status='QUEUED' AND t.run_id IS NULL
                  AND t.managed_conversation_id=:cid AND t.managed_branch_id=:bid FOR UPDATE OF t
            """), params).scalar_one_or_none()
            if ready is None:
                raise DispatchDeferred("Assignment no longer queued")
            active = conn.scalar(text("""
                SELECT count(*) FROM collab.group_tasks WHERE group_id=:gid
                  AND payload->>'kind'='execution' AND status='RUNNING'
            """), params)
            if active >= ready:
                raise DispatchDeferred("Group execution slots busy")
            deps = task.payload["depends_on"]
            if deps:
                done = conn.scalar(text("""
                    SELECT count(*) FROM collab.group_tasks WHERE group_id=:gid AND task_id=ANY(:deps)
                      AND status='COMPLETED' AND payload->>'valid_output'='true'
                """), {**params, "deps": deps})
                if done != len(deps):
                    raise DispatchDeferred("Waiting for upstream output")
            head = lock_branch(conn, run.branch_id)
            self._lock_session(conn, ctx, task)
            saved = PostgresRunRepository.insert_run(conn, run)
            insert_message(conn, MessageNode(
                node_id=reference_id("msg", run.run_id), conversation_id=run.conversation_id,
                branch_id=run.branch_id, tenant_id=ctx.tenant_id, parent_node_id=head["head_node_id"],
                role="user", content=run.prompt_text, run_id=run.run_id,
            ))
            conn.execute(text("""
                UPDATE collab.group_tasks SET status='RUNNING', run_id=:rid, updated_at=now()
                WHERE task_id=:tid
            """), params)
            conn.execute(text("""
                UPDATE conversation.conversations SET session_status='running', last_summary='', updated_at=now()
                WHERE conversation_id=:cid
            """), params)
            return saved

    def request_external_stop(
        self, ctx: TenantContext, task: GroupTaskRecord, version: int, command_id: str,
    ) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            params = {"task": task.task_id, "rid": task.run_id, "cid": task.managed_conversation_id,
                      "pid": ctx.principal_id, "version": version, "command": command_id}
            if not conn.scalar(text("""
                SELECT 1 FROM conversation.conversations c
                WHERE c.conversation_id=:cid AND c.status='active' AND c.owner_principal_id=:pid
                  AND c.control_version=:version AND c.manager_kind='group_agent'
                  AND (SELECT run_id FROM runtime.runs WHERE branch_id=c.default_branch_id
                       ORDER BY created_at DESC, run_id DESC LIMIT 1)=:rid
                FOR UPDATE
            """), params):
                return False
            return bool(conn.scalar(text("""
                UPDATE collab.group_tasks t
                SET payload=payload || jsonb_build_object('cancel_command', CAST(:command AS text)), updated_at=now()
                WHERE task_id=:task AND initiator_principal_id=:pid AND managed_conversation_id=:cid AND run_id=:rid
                  AND payload->>'kind'='execution' AND (payload->>'cancel_command'=:command
                    OR (status='RUNNING' AND NOT payload ? 'cancel_command' AND EXISTS (
                      SELECT 1 FROM runtime.runs WHERE run_id=:rid AND principal_id=:pid AND status='COMPLETED'
                    )))
                RETURNING task_id
            """), params))

    def begin_operation(self, ctx: TenantContext, run_id: str) -> bool:
        """Persist the retry fence before handing control to any tool."""
        return self._db.row(ctx, """
            UPDATE collab.group_tasks t SET payload=jsonb_set(t.payload,'{operations_started}','true'::jsonb)
            WHERE t.run_id=:rid AND t.initiator_principal_id=:pid AND t.payload->>'kind'='execution'
              AND t.status='RUNNING' AND EXISTS (
                SELECT 1 FROM runtime.runs r JOIN collab.group_tasks p ON p.task_id=t.parent_task_id
                WHERE r.run_id=t.run_id AND r.principal_id=:pid AND r.status='RUNNING' AND r.completed_at IS NULL
                  AND r.conversation_id=t.managed_conversation_id AND r.branch_id=t.managed_branch_id
                  AND p.payload->>'cancel_requested' IS DISTINCT FROM 'true')
            RETURNING task_id
        """, rid=run_id, pid=ctx.principal_id) is not None

    def remember(self, ctx: TenantContext, run_id: str, key: str, resource: dict[str, Any]) -> None:
        self._db.execute(ctx, """
            UPDATE collab.group_tasks t
            SET payload = jsonb_set(payload, '{resources}',
                COALESCE(payload->'resources', '{}'::jsonb) || jsonb_build_object(CAST(:key AS text),
                    CASE WHEN CAST(:ref AS jsonb)->>'action'='located'
                         AND (t.payload->'resources'->:key->>'type')='workflow_run'
                         AND (t.payload->'resources'->:key->>'action') IS DISTINCT FROM 'located'
                         THEN t.payload->'resources'->:key || (CAST(:ref AS jsonb) - 'action' - 'verified')
                         WHEN CAST(:ref AS jsonb)->>'action'='located'
                         AND t.payload->'resources'->:key->>'action' IN ('created','updated','validated')
                         AND t.payload->'resources'->:key->>'updated_at' IS NOT DISTINCT FROM CAST(:ref AS jsonb)->>'updated_at'
                         THEN t.payload->'resources'->:key
                         WHEN CAST(:ref AS jsonb)->>'action'='validated'
                         AND t.payload->'resources'->:key->>'action' IN ('created','updated')
                         AND t.payload->'resources'->:key->>'updated_at'=CAST(:ref AS jsonb)->>'updated_at'
                         THEN CAST(:ref AS jsonb) || jsonb_build_object('action',t.payload->'resources'->:key->>'action')
                         ELSE CAST(:ref AS jsonb) END))
            WHERE t.run_id=:rid AND t.initiator_principal_id=:pid AND t.payload->>'kind'='execution'
              AND t.status='RUNNING' AND (t.payload->'resources' ? :key OR
                (SELECT count(*) FROM jsonb_object_keys(t.payload->'resources')) < 20)
              AND EXISTS (SELECT 1 FROM runtime.runs r WHERE r.run_id=t.run_id AND r.principal_id=:pid
                          AND r.conversation_id=t.managed_conversation_id AND r.branch_id=t.managed_branch_id
                          AND r.completed_at IS NULL)
        """, pid=ctx.principal_id, rid=run_id, key=key, ref=json.dumps(resource))

    def for_run(self, ctx: TenantContext, run_id: str) -> GroupTaskRecord | None:
        row = self._db.row(ctx, """
            SELECT * FROM collab.group_tasks WHERE run_id=:rid AND payload->>'kind'='execution'
              AND initiator_principal_id=:pid
        """, rid=run_id, pid=ctx.principal_id)
        return _to_task(row) if row else None

    def pending(self, ctx: TenantContext) -> list[GroupTaskRecord]:
        # Rotate the bounded page so a long human review cannot starve later deliveries.
        rows = self._db.rows(ctx, """
            WITH due AS (
                SELECT task_id FROM collab.group_tasks
                WHERE initiator_principal_id=:pid AND payload->>'kind'='coordinator' AND payload->>'report_pending'='true'
                  AND status IN ('COMPLETED','CANCELLED','FAILED')
                ORDER BY updated_at, task_id LIMIT 24 FOR UPDATE SKIP LOCKED
            )
            UPDATE collab.group_tasks t SET updated_at=now()
            FROM due WHERE t.task_id=due.task_id RETURNING t.*
        """, pid=ctx.principal_id)
        return [_to_task(row) for row in rows]

    def outcome(self, ctx: TenantContext, run_id: str, code: str) -> None:
        self._db.execute(ctx, """
            UPDATE collab.group_tasks
            SET payload=jsonb_set(payload, '{warnings}',
                COALESCE(payload->'warnings', '{}'::jsonb) || jsonb_build_object(CAST(:code AS text), true))
            WHERE run_id=:rid AND initiator_principal_id=:pid AND payload->>'kind'='execution'
              AND status='RUNNING'
        """, rid=run_id, pid=ctx.principal_id, code=code)

    def settle(
        self, ctx: TenantContext, task: GroupTaskRecord, status: str, result: dict, *, valid_output: bool,
        expected_version: int | None = None,
    ) -> bool:
        if status not in {"FAILED", "CANCELLED", "COMPLETED"}:
            raise ValueError("Expected a terminal assignment")
        args = {
            "task": task.task_id, "pid": ctx.principal_id, "previous": task.status, "rid": task.run_id,
            "valid": valid_output, "result": json.dumps(result), "status": status, "cid": task.managed_conversation_id,
            "gid": task.group_id, "agent": task.owner_agent_id, "version": expected_version,
        }
        with self._db.tenant_transaction(ctx) as conn:
            if not task.run_id:
                # Match launch's group → task → conversation lock order. Never cancel a different run.
                _lock_tasks(conn, ctx, task.group_id)
            changed = conn.execute(text("""
                UPDATE collab.group_tasks SET status=:status, updated_at=now(),
                    payload=payload || jsonb_build_object('valid_output', CAST(:valid AS boolean), 'result', CAST(:result AS jsonb))
                WHERE task_id=:task AND initiator_principal_id=:pid AND status=:previous
                  AND status IN ('QUEUED','RUNNING') AND payload->>'kind'='execution'
                  AND run_id IS NOT DISTINCT FROM CAST(:rid AS text) AND managed_conversation_id=:cid
            """), args)
            if changed.rowcount != 1:
                return False
            if task.run_id:
                # A worker can exit after committing the run but before updating the
                # conversation. Repair only that run, never a later turn or a fork.
                conn.execute(text("""
                    UPDATE conversation.conversations c
                    SET session_status=lower(r.status), updated_at=now()
                    FROM runtime.runs r
                    WHERE c.conversation_id=:cid AND c.owner_principal_id=:pid AND c.status='active'
                      AND c.manager_group_id=:gid AND c.manager_agent_id=:agent
                      AND r.conversation_id=c.conversation_id AND r.branch_id=c.default_branch_id
                      AND r.run_id=:rid AND r.principal_id=:pid AND r.completed_at IS NOT NULL
                      AND r.status IN ('COMPLETED','CANCELLED','FAILED')
                      AND c.session_status IS DISTINCT FROM lower(r.status)
                      AND r.run_id=(SELECT latest.run_id FROM runtime.runs latest
                                    WHERE latest.branch_id=c.default_branch_id
                                    ORDER BY latest.created_at DESC, latest.run_id DESC LIMIT 1)
                """), args)
            else:
                session = conn.execute(text("""
                    UPDATE conversation.conversations c
                    SET session_status=lower(:status), updated_at=now()
                    WHERE c.conversation_id=:cid AND c.owner_principal_id=:pid AND c.manager_group_id=:gid
                      AND c.manager_agent_id=:agent AND c.status='active'
                      AND (CAST(:version AS integer) IS NULL OR c.control_version=:version)
                      AND NOT EXISTS (SELECT 1 FROM runtime.runs r
                          WHERE r.conversation_id=c.conversation_id AND r.completed_at IS NULL)
                """), args)
                if expected_version is not None and session.rowcount != 1:
                    raise RunConflictError("Session control changed before cancellation")
            return True
