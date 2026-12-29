"""PostgreSQL RLS-scoped repository adapter for AI-native Workflows, Versions, Runs, NodeRuns, and Schedules."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.identity import ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext
from packages.platform_core.domain.workflows import (
    NodeRunRecord,
    ScheduleOccurrence,
    StaleScheduleError,
    WorkflowActivity,
    WorkflowApiKeyRecord,
    WorkflowProgress,
    WorkflowRecord,
    WorkflowRunRecord,
    WorkflowRunStatus,
    WorkflowScheduleRecord,
    WorkflowVersionRecord,
)


def _to_workflow(row: Any) -> WorkflowRecord:
    return record(
        WorkflowRecord, row,
        draft_dsl=dict(row["draft_dsl"] or {}),
        latest_version_num=int(row["latest_version_num"] or 0),
    )


def _to_version(row: Any) -> WorkflowVersionRecord:
    return record(WorkflowVersionRecord, row, dsl=dict(row["dsl"] or {}), name=str(row.get("name") or ""))


def _to_run(row: Any) -> WorkflowRunRecord:
    return record(
        WorkflowRunRecord, row,
        status=WorkflowRunStatus(row["status"]),
        inputs=dict(row["inputs"] or {}),
        outputs=dict(row["outputs"] or {}),
        dsl_snapshot=dict(row["dsl_snapshot"] or {}),
        fencing_token=int(row["fencing_token"] or 1),
    )


def _to_node_run(row: Any) -> NodeRunRecord:
    return record(
        NodeRunRecord, row,
        attempt=int(row["attempt"]) if row["attempt"] is not None else 0,
        status=WorkflowRunStatus(row["status"]),
        inputs=dict(row["inputs"] or {}),
        output_text=row["output_text"] or "",
        output_data=dict(row["output_data"] or {}),
        artifact_ids=list(row["artifact_ids"] or []),
        pending_interaction=dict(row["pending_interaction"]) if isinstance(row["pending_interaction"], dict) else None,
    )


def _to_schedule(row: Any) -> WorkflowScheduleRecord:
    return record(
        WorkflowScheduleRecord, row,
        inputs=dict(row["inputs"] or {}),
        budget_override=dict(row["budget_override"] or {}),
    )


def _to_api_key(row: Any) -> WorkflowApiKeyRecord:
    return record(
        WorkflowApiKeyRecord, row,
        scopes=list(row["scopes"] or []),
    )


_VISIBLE_RUNS = """
    SELECT r.* FROM workflow.runs r
    JOIN workflow.workflows w ON w.workflow_id=r.workflow_id AND w.tenant_id=r.tenant_id
"""


class PostgresWorkflowRepository(PostgresRepository):
    def create_workflow(self, ctx: TenantContext, wf: WorkflowRecord) -> WorkflowRecord:
        row = self._db.required_row(ctx, """
            INSERT INTO workflow.workflows (
                workflow_id, tenant_id, workspace_id, project_id, owner_principal_id,
                visibility, name, description, draft_dsl, latest_version_num,
                published_version_id, source_conversation_id, source_branch_id, archived
            )
            VALUES (
                :wid, :tid, :wsid, :pid, :owner,
                :vis, :name, :desc, CAST(:dsl AS jsonb), :vnum,
                :pvid, :scid, :sbid, :arch
            )
            RETURNING *
        """,
            wid=wf.workflow_id,
            tid=ctx.tenant_id,
            wsid=wf.workspace_id,
            pid=wf.project_id,
            owner=ctx.principal_id,
            vis=wf.visibility,
            name=wf.name,
            desc=wf.description,
            dsl=json.dumps(wf.draft_dsl, ensure_ascii=False),
            vnum=wf.latest_version_num,
            pvid=wf.published_version_id,
            scid=wf.source_conversation_id,
            sbid=wf.source_branch_id,
            arch=wf.archived,
        )
        return _to_workflow(row)

    def get_workflow(self, ctx: TenantContext, workflow_id: str) -> WorkflowRecord | None:
        row = self._db.row(ctx, "SELECT * FROM workflow.workflows WHERE workflow_id = :wid", wid=workflow_id)
        return _to_workflow(row) if row else None

    def list_workflows(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        include_archived: bool = False,
    ) -> list[WorkflowRecord]:
        clauses = ["1=1"]
        params: dict[str, Any] = {}
        if workspace_id is not None:
            clauses.append("workspace_id = :wsid")
            params["wsid"] = workspace_id
        if not include_archived:
            clauses.append("archived = false")
        sql = f"SELECT * FROM workflow.workflows WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC"
        rows = self._db.rows(ctx, sql, reuse_plan=True, **params)
        return [_to_workflow(r) for r in rows]

    def list_activity(self, ctx: TenantContext, workflow_ids: Sequence[str]) -> dict[str, WorkflowActivity]:
        """Count outstanding work across all runs. Never fetch run inputs, snapshots or outputs for a list."""
        if not workflow_ids:
            return {}
        with self._db.tenant_transaction(ctx, reuse_plan=True) as conn:
            rows = conn.execute(text("""
                SELECT w.workflow_id, counts.active_run_count, counts.waiting_human_count,
                       r.workflow_run_id AS latest_run_id, r.status AS latest_run_status,
                       coalesce(r.started_at,r.created_at) AS latest_run_at, r.trigger_type AS latest_trigger_type,
                       coalesce(s.status,'none') AS schedule_status, s.cron_expr,
                       CASE WHEN s.status='active' THEN s.next_run_at END AS next_run_at,
                       s.schedule_id, s.timezone AS schedule_timezone, s.last_run_at AS schedule_last_run_at
                FROM workflow.workflows w
                CROSS JOIN LATERAL (
                    SELECT count(*) AS active_run_count,
                           count(*) FILTER (WHERE status IN ('WAITING_INPUT','WAITING_APPROVAL')) AS waiting_human_count
                    FROM workflow.runs
                    WHERE tenant_id=w.tenant_id AND workflow_id=w.workflow_id
                      AND status IN ('PENDING','READY','RUNNING','WAITING_INPUT','WAITING_APPROVAL')
                ) counts
                LEFT JOIN LATERAL (
                    SELECT workflow_run_id,status,started_at,created_at,trigger_type FROM workflow.runs
                    WHERE tenant_id=w.tenant_id AND workflow_id=w.workflow_id
                    ORDER BY created_at DESC,workflow_run_id DESC LIMIT 1
                ) r ON true
                LEFT JOIN LATERAL (
                    SELECT schedule_id,status,cron_expr,timezone,last_run_at,next_run_at FROM workflow.schedules
                    WHERE tenant_id=w.tenant_id AND workflow_id=w.workflow_id AND status IN ('active','paused')
                    ORDER BY (status='active') DESC,created_at DESC,schedule_id DESC LIMIT 1
                ) s ON true
                WHERE w.workflow_id=ANY(:ids)
            """), {"ids": list(workflow_ids)}).mappings()
            return {row.workflow_id: WorkflowActivity(**row) for row in rows}

    def update_workflow_draft(
        self,
        ctx: TenantContext,
        workflow_id: str,
        *,
        name: str,
        description: str,
        draft_dsl: dict[str, Any],
    ) -> WorkflowRecord:
        row = self._db.row(ctx, """
            UPDATE workflow.workflows
            SET name = :name, description = :desc, draft_dsl = CAST(:dsl AS jsonb), updated_at = now()
            WHERE workflow_id = :wid
            RETURNING *
        """, wid=workflow_id, name=name, desc=description, dsl=json.dumps(draft_dsl, ensure_ascii=False))
        if row is None:
            raise ResourceNotFoundError(f"Workflow '{workflow_id}' not found")
        return _to_workflow(row)

    def set_workflow_archived(self, ctx: TenantContext, workflow_id: str, *, archived: bool) -> WorkflowRecord:
        row = self._db.row(ctx, """
            UPDATE workflow.workflows SET archived = :arch, updated_at = now() WHERE workflow_id = :wid RETURNING *
        """, wid=workflow_id, arch=archived)
        if row is None:
            raise ResourceNotFoundError(f"Workflow '{workflow_id}' not found")
        return _to_workflow(row)

    def set_source_conversation(
        self,
        ctx: TenantContext,
        workflow_id: str,
        *,
        conversation_id: str,
        branch_id: str,
    ) -> WorkflowRecord:
        row = self._db.row(ctx, """
            UPDATE workflow.workflows
            SET source_conversation_id = :scid, source_branch_id = :sbid, updated_at = now()
            WHERE workflow_id = :wid
            RETURNING *
        """, wid=workflow_id, scid=conversation_id, sbid=branch_id)
        if row is None:
            raise ResourceNotFoundError(f"Workflow '{workflow_id}' not found")
        return _to_workflow(row)

    def publish_version(
        self,
        ctx: TenantContext,
        workflow_id: str,
        version: WorkflowVersionRecord,
    ) -> WorkflowVersionRecord:
        with self._db.tenant_transaction(ctx) as conn:
            wf_row = conn.execute(
                text("SELECT latest_version_num FROM workflow.workflows WHERE workflow_id = :wid FOR UPDATE"),
                {"wid": workflow_id},
            ).mappings().first()
            if wf_row is None:
                raise ResourceNotFoundError(f"Workflow '{workflow_id}' not found")
            next_num = int(wf_row["latest_version_num"] or 0) + 1
            v_row = conn.execute(
                text(
                    """
                    INSERT INTO workflow.versions (
                        version_id, tenant_id, workflow_id, version_num, name, dsl, dsl_hash, created_by
                    )
                    VALUES (:vid, :tid, :wid, :vnum, :name, CAST(:dsl AS jsonb), :h, :by)
                    RETURNING *
                    """
                ),
                {
                    "vid": version.version_id,
                    "tid": ctx.tenant_id,
                    "wid": workflow_id,
                    "vnum": next_num,
                    "name": version.name or "",
                    "dsl": json.dumps(version.dsl, ensure_ascii=False),
                    "h": version.dsl_hash,
                    "by": ctx.principal_id,
                },
            ).mappings().one()
            conn.execute(
                text(
                    """
                    UPDATE workflow.workflows
                    SET latest_version_num = :vnum, published_version_id = :vid, updated_at = now()
                    WHERE workflow_id = :wid
                    """
                ),
                {"vnum": next_num, "vid": version.version_id, "wid": workflow_id},
            )
        return _to_version(v_row)

    def update_version_name(self, ctx: TenantContext, version_id: str, *, name: str) -> WorkflowVersionRecord:
        row = self._db.row(
            ctx,
            "UPDATE workflow.versions SET name = :name WHERE version_id = :vid RETURNING *",
            vid=version_id,
            name=name,
        )
        if row is None:
            raise ResourceNotFoundError(f"Workflow version '{version_id}' not found")
        return _to_version(row)

    def get_version(self, ctx: TenantContext, version_id: str) -> WorkflowVersionRecord | None:
        row = self._db.row(ctx, "SELECT * FROM workflow.versions WHERE version_id = :vid", vid=version_id)
        return _to_version(row) if row else None

    def get_version_by_num(
        self, ctx: TenantContext, workflow_id: str, version_num: int
    ) -> WorkflowVersionRecord | None:
        row = self._db.row(
            ctx,
            "SELECT * FROM workflow.versions WHERE workflow_id = :wid AND version_num = :vnum",
            wid=workflow_id,
            vnum=int(version_num),
        )
        return _to_version(row) if row else None

    def list_versions(self, ctx: TenantContext, workflow_id: str) -> list[WorkflowVersionRecord]:
        rows = self._db.rows(
            ctx, "SELECT * FROM workflow.versions WHERE workflow_id = :wid ORDER BY version_num DESC",
            wid=workflow_id,
        )
        return [_to_version(r) for r in rows]

    def create_api_key(self, ctx: TenantContext, key: WorkflowApiKeyRecord) -> WorkflowApiKeyRecord:
        row = self._db.required_row(
            ctx,
            """
            INSERT INTO workflow.api_keys (
                api_key_id, tenant_id, workflow_id, pinned_version_id, name,
                key_prefix, key_hash, scopes, created_by, expires_at
            )
            VALUES (
                :kid, :tid, :wid, :pvid, :name,
                :prefix, :khash, CAST(:scopes AS jsonb), :by, :exp
            )
            RETURNING *
            """,
            kid=key.api_key_id,
            tid=ctx.tenant_id,
            wid=key.workflow_id,
            pvid=key.pinned_version_id,
            name=key.name,
            prefix=key.key_prefix,
            khash=key.key_hash,
            scopes=json.dumps(list(key.scopes), ensure_ascii=False),
            by=ctx.principal_id,
            exp=key.expires_at,
        )
        return _to_api_key(row)

    def list_api_keys(self, ctx: TenantContext, workflow_id: str) -> list[WorkflowApiKeyRecord]:
        rows = self._db.rows(
            ctx,
            "SELECT * FROM workflow.api_keys WHERE workflow_id = :wid ORDER BY created_at DESC",
            wid=workflow_id,
        )
        return [_to_api_key(r) for r in rows]

    def revoke_api_key(self, ctx: TenantContext, workflow_id: str, api_key_id: str) -> WorkflowApiKeyRecord:
        row = self._db.row(
            ctx,
            """
            UPDATE workflow.api_keys
            SET revoked_at = COALESCE(revoked_at, now())
            WHERE workflow_id = :wid AND api_key_id = :kid
            RETURNING *
            """,
            wid=workflow_id,
            kid=api_key_id,
        )
        if row is None:
            raise ResourceNotFoundError(f"Workflow API key '{api_key_id}' not found")
        return _to_api_key(row)

    def lookup_api_key_by_hash(self, key_hash: str) -> WorkflowApiKeyRecord | None:
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.api_key_lookup', 'on', true)"))
            row = conn.execute(
                text("SELECT * FROM workflow.api_keys WHERE key_hash = :khash LIMIT 1"),
                {"khash": key_hash},
            ).mappings().first()
        return _to_api_key(row) if row else None

    def touch_api_key_used(self, api_key_id: str, used_at: datetime) -> None:
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.api_key_lookup', 'on', true)"))
            conn.execute(
                text("UPDATE workflow.api_keys SET last_used_at = :used WHERE api_key_id = :kid"),
                {"used": used_at, "kid": api_key_id},
            )

    def create_run(
        self, ctx: TenantContext, run: WorkflowRunRecord, *, occurrence: ScheduleOccurrence | None = None
    ) -> WorkflowRunRecord:
        with self._db.tenant_transaction(ctx) as conn:
            if occurrence:
                plan = occurrence.plan
                # Compare the exact candidate revision before creating a run. A stale
                # worker can neither duplicate it nor resurrect a paused schedule.
                claimed = conn.execute(text("""
                    UPDATE workflow.schedules
                    SET last_run_id=:rid, last_run_at=:fired, next_run_at=:next, status=:status,
                        paused_reason=NULL, updated_at=now()
                    WHERE schedule_id=:sid AND tenant_id=:tid AND workflow_id=:wid AND version_id=:vid
                      AND execution_principal_id=:pid AND status='active'
                      AND next_run_at=:due AND next_run_at <= :fired AND updated_at=:revision
                    RETURNING schedule_id
                """), {
                    "rid": run.workflow_run_id, "fired": occurrence.fired_at, "next": occurrence.next_run_at,
                    "status": "active" if occurrence.next_run_at else "paused",
                    "sid": run.schedule_id, "tid": ctx.tenant_id, "wid": run.workflow_id, "vid": run.version_id,
                    "pid": ctx.principal_id, "due": plan.next_run_at, "revision": plan.updated_at,
                }).scalar_one_or_none()
                if claimed is None:
                    raise StaleScheduleError(plan.schedule_id)
            row = conn.execute(
                text(
                    """
                    INSERT INTO workflow.runs (
                        workflow_run_id, tenant_id, workflow_id, version_id, workspace_id,
                        principal_id, trigger_type, schedule_id, status, inputs, outputs,
                        dsl_snapshot, error_message, fencing_token, temporal_workflow_id,
                        started_at, completed_at
                    )
                    VALUES (
                        :rid, :tid, :wid, :vid, :wsid,
                        :pid, :trig, :sid, :status, CAST(:inputs AS jsonb), CAST(:outputs AS jsonb),
                        CAST(:snap AS jsonb), :err, :ftok, :twid,
                        :started, :completed
                    )
                    RETURNING *
                    """
                ),
                {
                    "rid": run.workflow_run_id,
                    "tid": ctx.tenant_id,
                    "wid": run.workflow_id,
                    "vid": run.version_id,
                    "wsid": run.workspace_id,
                    "pid": ctx.principal_id,
                    "trig": run.trigger_type,
                    "sid": run.schedule_id,
                    "status": run.status.value,
                    "inputs": json.dumps(run.inputs, ensure_ascii=False),
                    "outputs": json.dumps(run.outputs, ensure_ascii=False),
                    "snap": json.dumps(run.dsl_snapshot, ensure_ascii=False),
                    "err": run.error_message,
                    "ftok": run.fencing_token,
                    "twid": run.temporal_workflow_id,
                    "started": run.started_at,
                    "completed": run.completed_at,
                },
            ).mappings().one()
            conn.execute(text("""
                INSERT INTO workflow.node_runs
                    (node_run_id,tenant_id,workflow_run_id,node_id,node_type,attempt,status)
                SELECT 'wfn_' || left(replace(gen_random_uuid()::text, '-', ''), 20),
                       r.tenant_id,r.workflow_run_id,n->>'id',n->>'type',0,'PENDING'
                FROM workflow.runs r CROSS JOIN LATERAL jsonb_array_elements(r.dsl_snapshot->'nodes') n
                WHERE r.workflow_run_id=:rid
            """), {"rid": run.workflow_run_id})
        return _to_run(row)

    def get_run(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowRunRecord | None:
        row = self._db.row(ctx, _VISIBLE_RUNS + ' WHERE r.workflow_run_id = :rid', rid=workflow_run_id)
        return _to_run(row) if row else None

    def list_runs(self, ctx: TenantContext, workflow_id: str, *, limit: int = 30) -> list[WorkflowRunRecord]:
        rows = self._db.rows(
            ctx, _VISIBLE_RUNS + ' WHERE r.workflow_id = :wid ORDER BY r.created_at DESC, r.workflow_run_id DESC LIMIT :lim',
            wid=workflow_id,
            lim=max(1, min(100, int(limit))),
        )
        return [_to_run(r) for r in rows]

    def execution_scope(self, ctx: TenantContext, workflow_run_id: str) -> tuple[WorkflowRecord, bool]:
        row = self._db.row(ctx, """
            SELECT w.*, jsonb_path_exists(r.dsl_snapshot, '$.edges[*] ? (@.edge_kind == "loop_back")') AS has_loops
            FROM workflow.workflows w JOIN workflow.runs r USING (tenant_id, workflow_id)
            WHERE r.workflow_run_id=:rid
        """, rid=workflow_run_id)
        if row is None:
            raise ResourceNotFoundError(f"Workflow run '{workflow_run_id}' not found")
        return _to_workflow(row), row.has_loops

    @staticmethod
    def _progress(
        conn: Connection, run_id: str, *, write: bool, node_id: str | None = None,
    ) -> WorkflowProgress:
        # All writers take the parent lock first. A reader never sees a mixture of two waves.
        lock = "FOR UPDATE OF r" if write else "FOR SHARE OF r"
        row = conn.execute(text(_VISIBLE_RUNS + " WHERE r.workflow_run_id=:rid " + lock), {"rid": run_id}).mappings().first()
        if row is None:
            raise ResourceNotFoundError(f"Workflow run '{run_id}' not found")
        rows = conn.execute(text("""
            SELECT * FROM workflow.node_runs
            WHERE workflow_run_id=:rid AND (CAST(:nid AS text) IS NULL OR node_id=:nid)
            ORDER BY created_at, node_id
        """), {"rid": run_id, "nid": node_id}).mappings()
        return WorkflowProgress(_to_run(row), {n.node_id: _to_node_run(n) for n in rows})

    def progress(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowProgress:
        with self._db.tenant_transaction(ctx) as conn:
            return self._progress(conn, workflow_run_id, write=False)

    @contextmanager
    def edit_run(
        self, ctx: TenantContext, workflow_run_id: str, *, node_id: str | None = None,
    ) -> Iterator[WorkflowProgress]:
        with self._db.tenant_transaction(ctx) as conn:
            state = self._progress(conn, workflow_run_id, write=True, node_id=node_id)
            original, nodes = state.run, state.nodes.copy()
            yield state
            changes = [vars(n) for key, n in state.nodes.items() if nodes[key] is not n]
            if changes:
                updated = conn.execute(text("""
                    UPDATE workflow.node_runs n
                    SET attempt=v.attempt, status=v.status, inputs=v.inputs, output_text=v.output_text,
                        output_data=v.output_data, artifact_ids=v.artifact_ids, agent_run_id=v.agent_run_id,
                        runtime_thread_id=v.runtime_thread_id, pending_interaction=v.pending_interaction,
                        error_message=v.error_message, side_effect_committed=n.side_effect_committed OR v.side_effect_committed,
                        started_at=v.started_at, completed_at=v.completed_at, updated_at=v.updated_at
                    FROM jsonb_populate_recordset(NULL::workflow.node_runs, CAST(:changes AS jsonb)) v
                    WHERE n.workflow_run_id=:rid AND n.node_run_id=v.node_run_id AND n.node_id=v.node_id
                """), {"rid": workflow_run_id, "changes": json.dumps(changes, ensure_ascii=False, default=datetime.isoformat)})
                if updated.rowcount != len(changes):
                    raise ResourceNotFoundError("Workflow nodes changed during execution")
            if state.run is not original:
                params = vars(state.run) | {"outputs": json.dumps(state.run.outputs, ensure_ascii=False)}
                conn.execute(text("""
                    UPDATE workflow.runs SET status=:status, outputs=CAST(:outputs AS jsonb), error_message=:error_message,
                        fencing_token=:fencing_token, started_at=:started_at, completed_at=:completed_at, updated_at=:updated_at
                    WHERE workflow_run_id=:workflow_run_id
                """), params)

    def create_schedule(self, ctx: TenantContext, sched: WorkflowScheduleRecord) -> WorkflowScheduleRecord:
        row = self._db.required_row(ctx, """
            INSERT INTO workflow.schedules (
                schedule_id, tenant_id, workflow_id, version_id, workspace_id,
                owner_principal_id, execution_principal_id, name, schedule_type,
                cron_expr, run_at, timezone, inputs, budget_override,
                status, next_run_at, temporal_schedule_id
            )
            VALUES (
                :sid, :tid, :wid, :vid, :wsid,
                :owner, :execp, :name, :stype,
                :cron, :run_at, :tz, CAST(:inputs AS jsonb), CAST(:budget AS jsonb),
                :status, :next_run, :tsid
            )
            RETURNING *
        """,
            sid=sched.schedule_id,
            tid=ctx.tenant_id,
            wid=sched.workflow_id,
            vid=sched.version_id,
            wsid=sched.workspace_id,
            owner=ctx.principal_id,
            execp=sched.execution_principal_id,
            name=sched.name,
            stype=sched.schedule_type,
            cron=sched.cron_expr,
            run_at=sched.run_at,
            tz=sched.timezone,
            inputs=json.dumps(sched.inputs, ensure_ascii=False),
            budget=json.dumps(sched.budget_override, ensure_ascii=False),
            status=sched.status,
            next_run=sched.next_run_at,
            tsid=sched.temporal_schedule_id,
        )
        return _to_schedule(row)

    def get_schedule(self, ctx: TenantContext, schedule_id: str) -> WorkflowScheduleRecord | None:
        row = self._db.row(ctx, "SELECT * FROM workflow.schedules WHERE schedule_id = :sid", sid=schedule_id)
        return _to_schedule(row) if row else None

    def list_schedules(self, ctx: TenantContext, *, workflow_id: str | None = None) -> list[WorkflowScheduleRecord]:
        sql = """SELECT s.* FROM workflow.schedules s
                 JOIN workflow.workflows w ON s.tenant_id=w.tenant_id AND s.workflow_id=w.workflow_id
                 WHERE s.status != 'cancelled'"""
        params: dict[str, Any] = {}
        if workflow_id is not None:
            sql += " AND s.workflow_id = :wid"
            params["wid"] = workflow_id
        sql += " ORDER BY s.created_at DESC"
        rows = self._db.rows(ctx, sql, **params)
        return [_to_schedule(r) for r in rows]

    def update_schedule(self, ctx: TenantContext, schedule_id: str, **fields: Any) -> WorkflowScheduleRecord:
        allowed = {
            "status",
            "paused_reason",
            "cron_expr",
            "run_at",
            "timezone",
            "inputs",
            "last_run_id",
            "last_run_at",
            "next_run_at",
            "name",
            "version_id",
        }
        sets = ["updated_at = now()"]
        params: dict[str, Any] = {"sid": schedule_id}
        for key, val in fields.items():
            if key not in allowed:
                continue
            if key == "inputs":
                sets.append("inputs = CAST(:inputs AS jsonb)")
                params["inputs"] = json.dumps(val or {}, ensure_ascii=False)
            else:
                sets.append(f"{key} = :{key}")
                params[key] = val
        row = self._db.row(
            ctx, f"UPDATE workflow.schedules SET {', '.join(sets)} WHERE schedule_id = :sid RETURNING *",
            **params,
        )
        if row is None:
            raise ResourceNotFoundError(f"Schedule '{schedule_id}' not found")
        return _to_schedule(row)

    def list_due_schedules(self, now: datetime, *, limit: int = 10) -> list[WorkflowScheduleRecord]:
        """Read candidates. The create_run transaction owns the actual claim."""
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
            rows = conn.execute(
                text(
                    """
                    SELECT * FROM workflow.schedules
                    WHERE status = 'active' AND next_run_at IS NOT NULL AND next_run_at <= :now
                    ORDER BY next_run_at ASC, schedule_id
                    LIMIT :lim
                    """
                ),
                {"now": now, "lim": max(1, min(50, int(limit)))},
            ).mappings().all()
        return [_to_schedule(r) for r in rows]

    def deactivate_due_schedule(self, plan: WorkflowScheduleRecord, *, reason: str) -> None:
        """A revoked user has no tenant context. Update only the unchanged candidate."""
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
            conn.execute(text("""
                UPDATE workflow.schedules
                SET status=:status, paused_reason=:reason, next_run_at=NULL, updated_at=now()
                WHERE tenant_id=:tid AND schedule_id=:sid AND updated_at=:revision AND status='active'
            """), {
                "tid": plan.tenant_id, "sid": plan.schedule_id, "revision": plan.updated_at, "reason": reason,
                "status": "revoked" if reason == "principal_revoked" else "paused",
            })
