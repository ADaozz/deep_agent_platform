"""PostgreSQL RLS-scoped repository adapter for AI-native Workflows, Versions, Runs, NodeRuns, and Schedules."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.identity import ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext
from packages.platform_core.domain.workflows import (
    NodeRunRecord,
    WorkflowRecord,
    WorkflowRunRecord,
    WorkflowRunStatus,
    WorkflowScheduleRecord,
    WorkflowVersionRecord,
)


def _to_workflow(row: Any) -> WorkflowRecord:
    return WorkflowRecord(
        workflow_id=row["workflow_id"],
        tenant_id=row["tenant_id"],
        workspace_id=row["workspace_id"],
        project_id=row["project_id"],
        owner_principal_id=row["owner_principal_id"],
        visibility=row["visibility"],
        name=row["name"],
        description=row["description"],
        draft_dsl=dict(row["draft_dsl"] or {}),
        latest_version_num=int(row["latest_version_num"] or 0),
        published_version_id=row["published_version_id"],
        source_conversation_id=row["source_conversation_id"],
        source_branch_id=row["source_branch_id"],
        archived=bool(row["archived"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _to_version(row: Any) -> WorkflowVersionRecord:
    return WorkflowVersionRecord(
        version_id=row["version_id"],
        tenant_id=row["tenant_id"],
        workflow_id=row["workflow_id"],
        version_num=int(row["version_num"]),
        dsl=dict(row["dsl"] or {}),
        dsl_hash=row["dsl_hash"],
        created_by=row["created_by"],
        created_at=row["created_at"],
    )


def _to_run(row: Any) -> WorkflowRunRecord:
    return WorkflowRunRecord(
        workflow_run_id=row["workflow_run_id"],
        tenant_id=row["tenant_id"],
        workflow_id=row["workflow_id"],
        version_id=row["version_id"],
        workspace_id=row["workspace_id"],
        principal_id=row["principal_id"],
        trigger_type=row["trigger_type"],
        schedule_id=row["schedule_id"],
        status=WorkflowRunStatus(row["status"]),
        inputs=dict(row["inputs"] or {}),
        outputs=dict(row["outputs"] or {}),
        dsl_snapshot=dict(row["dsl_snapshot"] or {}),
        error_message=row["error_message"],
        fencing_token=int(row["fencing_token"] or 1),
        temporal_workflow_id=row["temporal_workflow_id"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _to_node_run(row: Any) -> NodeRunRecord:
    return NodeRunRecord(
        node_run_id=row["node_run_id"],
        tenant_id=row["tenant_id"],
        workflow_run_id=row["workflow_run_id"],
        node_id=row["node_id"],
        node_type=row["node_type"],
        attempt=int(row["attempt"]) if row["attempt"] is not None else 0,
        status=WorkflowRunStatus(row["status"]),
        inputs=dict(row["inputs"] or {}),
        output_text=row["output_text"] or "",
        output_data=dict(row["output_data"] or {}),
        artifact_ids=list(row["artifact_ids"] or []),
        agent_run_id=row["agent_run_id"],
        runtime_thread_id=row["runtime_thread_id"],
        pending_interaction=dict(row["pending_interaction"]) if isinstance(row["pending_interaction"], dict) else None,
        error_message=row["error_message"],
        side_effect_committed=bool(row["side_effect_committed"]),
        started_at=row["started_at"],
        completed_at=row["completed_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _to_schedule(row: Any) -> WorkflowScheduleRecord:
    return WorkflowScheduleRecord(
        schedule_id=row["schedule_id"],
        tenant_id=row["tenant_id"],
        workflow_id=row["workflow_id"],
        version_id=row["version_id"],
        workspace_id=row["workspace_id"],
        owner_principal_id=row["owner_principal_id"],
        execution_principal_id=row["execution_principal_id"],
        name=row["name"],
        schedule_type=row["schedule_type"],
        cron_expr=row["cron_expr"],
        run_at=row["run_at"],
        timezone=row["timezone"],
        inputs=dict(row["inputs"] or {}),
        budget_override=dict(row["budget_override"] or {}),
        status=row["status"],
        last_run_id=row["last_run_id"],
        last_run_at=row["last_run_at"],
        next_run_at=row["next_run_at"],
        temporal_schedule_id=row["temporal_schedule_id"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class PostgresWorkflowRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def create_workflow(self, ctx: TenantContext, wf: WorkflowRecord) -> WorkflowRecord:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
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
                    """
                ),
                {
                    "wid": wf.workflow_id,
                    "tid": ctx.tenant_id,
                    "wsid": wf.workspace_id,
                    "pid": wf.project_id,
                    "owner": ctx.principal_id,
                    "vis": wf.visibility,
                    "name": wf.name,
                    "desc": wf.description,
                    "dsl": json.dumps(wf.draft_dsl, ensure_ascii=False),
                    "vnum": wf.latest_version_num,
                    "pvid": wf.published_version_id,
                    "scid": wf.source_conversation_id,
                    "sbid": wf.source_branch_id,
                    "arch": wf.archived,
                },
            ).mappings().one()
        return _to_workflow(row)

    def get_workflow(self, ctx: TenantContext, workflow_id: str) -> WorkflowRecord | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text("SELECT * FROM workflow.workflows WHERE workflow_id = :wid"),
                {"wid": workflow_id},
            ).mappings().first()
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
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(text(sql), params).mappings().all()
        return [_to_workflow(r) for r in rows]

    def update_workflow_draft(
        self,
        ctx: TenantContext,
        workflow_id: str,
        *,
        name: str,
        description: str,
        draft_dsl: dict[str, Any],
    ) -> WorkflowRecord:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    UPDATE workflow.workflows
                    SET name = :name, description = :desc, draft_dsl = CAST(:dsl AS jsonb), updated_at = now()
                    WHERE workflow_id = :wid
                    RETURNING *
                    """
                ),
                {"wid": workflow_id, "name": name, "desc": description, "dsl": json.dumps(draft_dsl, ensure_ascii=False)},
            ).mappings().first()
        if row is None:
            raise ResourceNotFoundError(f"Workflow '{workflow_id}' not found")
        return _to_workflow(row)

    def set_workflow_archived(self, ctx: TenantContext, workflow_id: str, *, archived: bool) -> WorkflowRecord:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text("UPDATE workflow.workflows SET archived = :arch, updated_at = now() WHERE workflow_id = :wid RETURNING *"),
                {"wid": workflow_id, "arch": archived},
            ).mappings().first()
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
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    UPDATE workflow.workflows
                    SET source_conversation_id = :scid, source_branch_id = :sbid, updated_at = now()
                    WHERE workflow_id = :wid
                    RETURNING *
                    """
                ),
                {"wid": workflow_id, "scid": conversation_id, "sbid": branch_id},
            ).mappings().first()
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
                        version_id, tenant_id, workflow_id, version_num, dsl, dsl_hash, created_by
                    )
                    VALUES (:vid, :tid, :wid, :vnum, CAST(:dsl AS jsonb), :h, :by)
                    RETURNING *
                    """
                ),
                {
                    "vid": version.version_id,
                    "tid": ctx.tenant_id,
                    "wid": workflow_id,
                    "vnum": next_num,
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

    def get_version(self, ctx: TenantContext, version_id: str) -> WorkflowVersionRecord | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text("SELECT * FROM workflow.versions WHERE version_id = :vid"),
                {"vid": version_id},
            ).mappings().first()
        return _to_version(row) if row else None

    def list_versions(self, ctx: TenantContext, workflow_id: str) -> list[WorkflowVersionRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text("SELECT * FROM workflow.versions WHERE workflow_id = :wid ORDER BY version_num DESC"),
                {"wid": workflow_id},
            ).mappings().all()
        return [_to_version(r) for r in rows]

    def create_run(self, ctx: TenantContext, run: WorkflowRunRecord) -> WorkflowRunRecord:
        with self._db.tenant_transaction(ctx) as conn:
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
        return _to_run(row)

    def get_run(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowRunRecord | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text("SELECT * FROM workflow.runs WHERE workflow_run_id = :rid"),
                {"rid": workflow_run_id},
            ).mappings().first()
        return _to_run(row) if row else None

    def list_runs(self, ctx: TenantContext, workflow_id: str, *, limit: int = 30) -> list[WorkflowRunRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text("SELECT * FROM workflow.runs WHERE workflow_id = :wid ORDER BY created_at DESC LIMIT :lim"),
                {"wid": workflow_id, "lim": max(1, min(100, int(limit)))},
            ).mappings().all()
        return [_to_run(r) for r in rows]

    def list_pending_review_runs(self, ctx: TenantContext) -> list[WorkflowRunRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT * FROM workflow.runs
                    WHERE principal_id = :pid AND status IN ('WAITING_APPROVAL', 'WAITING_INPUT')
                    ORDER BY updated_at DESC LIMIT 50
                    """
                ),
                {"pid": ctx.principal_id},
            ).mappings().all()
        return [_to_run(r) for r in rows]

    def update_run(self, ctx: TenantContext, workflow_run_id: str, **fields: Any) -> WorkflowRunRecord:
        allowed = {
            "status", "outputs", "error_message", "fencing_token",
            "temporal_workflow_id", "started_at", "completed_at",
        }
        sets: list[str] = ["updated_at = now()"]
        params: dict[str, Any] = {"rid": workflow_run_id}
        for key, val in fields.items():
            if key not in allowed:
                continue
            if key == "status" and isinstance(val, WorkflowRunStatus):
                val = val.value
            if key == "outputs":
                sets.append("outputs = CAST(:outputs AS jsonb)")
                params["outputs"] = json.dumps(val or {}, ensure_ascii=False)
            else:
                sets.append(f"{key} = :{key}")
                params[key] = val
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"UPDATE workflow.runs SET {', '.join(sets)} WHERE workflow_run_id = :rid RETURNING *"),
                params,
            ).mappings().first()
        if row is None:
            raise ResourceNotFoundError(f"Workflow run '{workflow_run_id}' not found")
        return _to_run(row)

    def upsert_node_run(self, ctx: TenantContext, node_run: NodeRunRecord) -> NodeRunRecord:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO workflow.node_runs (
                        node_run_id, tenant_id, workflow_run_id, node_id, node_type, attempt,
                        status, inputs, output_text, output_data, artifact_ids, agent_run_id,
                        runtime_thread_id, pending_interaction, error_message,
                        side_effect_committed, started_at, completed_at
                    )
                    VALUES (
                        :nrid, :tid, :wrid, :nid, :ntype, :att,
                        :status, CAST(:inputs AS jsonb), :otext, CAST(:odata AS jsonb), CAST(:arts AS jsonb), :arid,
                        :rtid, CAST(:pint AS jsonb), :err,
                        :sec, :started, :completed
                    )
                    ON CONFLICT (workflow_run_id, node_id) DO UPDATE SET
                        attempt = EXCLUDED.attempt,
                        status = EXCLUDED.status,
                        inputs = EXCLUDED.inputs,
                        output_text = EXCLUDED.output_text,
                        output_data = EXCLUDED.output_data,
                        artifact_ids = EXCLUDED.artifact_ids,
                        agent_run_id = COALESCE(EXCLUDED.agent_run_id, workflow.node_runs.agent_run_id),
                        runtime_thread_id = COALESCE(EXCLUDED.runtime_thread_id, workflow.node_runs.runtime_thread_id),
                        pending_interaction = EXCLUDED.pending_interaction,
                        error_message = EXCLUDED.error_message,
                        side_effect_committed = workflow.node_runs.side_effect_committed OR EXCLUDED.side_effect_committed,
                        started_at = COALESCE(workflow.node_runs.started_at, EXCLUDED.started_at),
                        completed_at = EXCLUDED.completed_at,
                        updated_at = now()
                    RETURNING *
                    """
                ),
                {
                    "nrid": node_run.node_run_id,
                    "tid": ctx.tenant_id,
                    "wrid": node_run.workflow_run_id,
                    "nid": node_run.node_id,
                    "ntype": node_run.node_type,
                    "att": node_run.attempt,
                    "status": node_run.status.value,
                    "inputs": json.dumps(node_run.inputs, ensure_ascii=False),
                    "otext": node_run.output_text,
                    "odata": json.dumps(node_run.output_data, ensure_ascii=False),
                    "arts": json.dumps(node_run.artifact_ids, ensure_ascii=False),
                    "arid": node_run.agent_run_id,
                    "rtid": node_run.runtime_thread_id,
                    "pint": json.dumps(node_run.pending_interaction, ensure_ascii=False) if node_run.pending_interaction is not None else None,
                    "err": node_run.error_message,
                    "sec": node_run.side_effect_committed,
                    "started": node_run.started_at,
                    "completed": node_run.completed_at,
                },
            ).mappings().one()
        return _to_node_run(row)

    def list_node_runs(self, ctx: TenantContext, workflow_run_id: str) -> list[NodeRunRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text("SELECT * FROM workflow.node_runs WHERE workflow_run_id = :wrid ORDER BY created_at ASC, node_id ASC"),
                {"wrid": workflow_run_id},
            ).mappings().all()
        return [_to_node_run(r) for r in rows]

    def create_schedule(self, ctx: TenantContext, sched: WorkflowScheduleRecord) -> WorkflowScheduleRecord:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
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
                    """
                ),
                {
                    "sid": sched.schedule_id,
                    "tid": ctx.tenant_id,
                    "wid": sched.workflow_id,
                    "vid": sched.version_id,
                    "wsid": sched.workspace_id,
                    "owner": ctx.principal_id,
                    "execp": sched.execution_principal_id,
                    "name": sched.name,
                    "stype": sched.schedule_type,
                    "cron": sched.cron_expr,
                    "run_at": sched.run_at,
                    "tz": sched.timezone,
                    "inputs": json.dumps(sched.inputs, ensure_ascii=False),
                    "budget": json.dumps(sched.budget_override, ensure_ascii=False),
                    "status": sched.status,
                    "next_run": sched.next_run_at,
                    "tsid": sched.temporal_schedule_id,
                },
            ).mappings().one()
        return _to_schedule(row)

    def get_schedule(self, ctx: TenantContext, schedule_id: str) -> WorkflowScheduleRecord | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text("SELECT * FROM workflow.schedules WHERE schedule_id = :sid"),
                {"sid": schedule_id},
            ).mappings().first()
        return _to_schedule(row) if row else None

    def list_schedules(self, ctx: TenantContext, *, workflow_id: str | None = None) -> list[WorkflowScheduleRecord]:
        sql = "SELECT * FROM workflow.schedules"
        params: dict[str, Any] = {}
        if workflow_id is not None:
            sql += " WHERE workflow_id = :wid"
            params["wid"] = workflow_id
        sql += " ORDER BY created_at DESC"
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(text(sql), params).mappings().all()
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
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"UPDATE workflow.schedules SET {', '.join(sets)} WHERE schedule_id = :sid RETURNING *"),
                params,
            ).mappings().first()
        if row is None:
            raise ResourceNotFoundError(f"Schedule '{schedule_id}' not found")
        return _to_schedule(row)

    def claim_due_schedules(self, now: datetime, *, limit: int = 10) -> list[WorkflowScheduleRecord]:
        """Atomically read active due schedules under the system scheduler transaction."""
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
            rows = conn.execute(
                text(
                    """
                    SELECT * FROM workflow.schedules
                    WHERE status = 'active' AND next_run_at IS NOT NULL AND next_run_at <= :now
                    ORDER BY next_run_at ASC
                    LIMIT :lim
                    FOR UPDATE SKIP LOCKED
                    """
                ),
                {"now": now, "lim": max(1, min(50, int(limit)))},
            ).mappings().all()
        return [_to_schedule(r) for r in rows]

    def revoke_schedule_as_system(self, schedule_id: str, *, reason: str = "principal_revoked") -> None:
        """Persist permanent schedule revocation under system scheduler RLS even after principal removal."""
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
            conn.execute(
                text(
                    """
                    UPDATE workflow.schedules
                    SET status = 'revoked',
                        paused_reason = :reason,
                        next_run_at = NULL,
                        updated_at = now()
                    WHERE schedule_id = :sid
                    """
                ),
                {"sid": schedule_id, "reason": reason},
            )
