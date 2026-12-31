"""PostgreSQL RLS-scoped repository adapter for AI-native Workflows, Versions, Runs, NodeRuns, and Schedules."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from psycopg.errors import ForeignKeyViolation
from sqlalchemy import Connection, text
from sqlalchemy.exc import IntegrityError

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.identity import ResourceConflictError, ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext
from packages.platform_core.domain.workflow_events import (
    EventCursorExpiredError,
    IdempotencyConflictError,
    stream_key_for,
)
from packages.platform_core.domain.workflows import (
    TERMINAL_WORKFLOW_STATUSES,
    NodeRunRecord,
    ScheduleOccurrence,
    StaleScheduleError,
    WorkflowActivity,
    WorkflowApiKeyRecord,
    WorkflowApplicationRecord,
    WorkflowApprovalTaskRecord,
    WorkflowDeploymentRecord,
    WorkflowDispatchIntentRecord,
    WorkflowDomainEventRecord,
    WorkflowEventStreamRecord,
    WorkflowExternalUsage,
    WorkflowIdempotencyRecord,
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
        environment_configs=dict(row.get("environment_configs") or {}),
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
        environment=str(row.get("environment") or "legacy"),
        deployment_id=row.get("deployment_id"),
        application_id=row.get("application_id"),
        api_key_id=row.get("api_key_id"),
        business_key=row.get("business_key"),
        revision=int(row.get("revision") or 1),
        caller_principal_type=str(row.get("caller_principal_type") or "user"),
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
        environment=str(row.get("environment") or "prod"),
        deployment_id=row.get("deployment_id"),
    )


def _to_api_key(row: Any) -> WorkflowApiKeyRecord:
    raw_approvers = row.get("allowed_delegated_approvers")
    return record(
        WorkflowApiKeyRecord, row,
        scopes=list(row["scopes"] or []),
        deployment_id=row.get("deployment_id"),
        application_id=row.get("application_id"),
        environment=row.get("environment"),
        key_kind=str(row.get("key_kind") or "legacy"),
        rotated_from_key_id=row.get("rotated_from_key_id"),
        allowed_delegated_approvers=list(raw_approvers) if isinstance(raw_approvers, list) else None,
    )


def _to_application(row: Any) -> WorkflowApplicationRecord:
    return record(WorkflowApplicationRecord, row)


def _to_deployment(row: Any) -> WorkflowDeploymentRecord:
    return record(
        WorkflowDeploymentRecord, row,
        connector_config_version=int(row.get("connector_config_version") or 1),
        connector_bindings=dict(row.get("connector_bindings") or {}),
        execution_policy=dict(row.get("execution_policy") or {}),
    )


def _to_approval_task(row: Any) -> WorkflowApprovalTaskRecord:
    return record(
        WorkflowApprovalTaskRecord, row,
        activation_seq=int(row.get("activation_seq") or 1),
        run_revision=int(row.get("run_revision") or 1),
        revision=int(row.get("revision") or 1),
        allowed_actions=list(row.get("allowed_actions") or ["approve", "reject"]),
        candidate_principal_ids=list(row.get("candidate_principal_ids") or []),
        candidate_roles=list(row.get("candidate_roles") or []),
        review_fields=list(row.get("review_fields") or []),
        values=dict(row.get("values") or {}),
        attachment_file_ids=list(row.get("attachment_file_ids") or []),
    )


def _to_idempotency(row: Any) -> WorkflowIdempotencyRecord:
    return record(
        WorkflowIdempotencyRecord, row,
        response_status=int(row.get("response_status") or 202),
        response_payload=dict(row.get("response_payload") or {}),
    )


def _to_dispatch_intent(row: Any) -> WorkflowDispatchIntentRecord:
    return record(
        WorkflowDispatchIntentRecord, row,
        fencing_token=int(row.get("fencing_token") or 1),
        run_revision=int(row.get("run_revision") or 1),
        attempts=int(row.get("attempts") or 0),
    )


def _to_domain_event(row: Any) -> WorkflowDomainEventRecord:
    return record(
        WorkflowDomainEventRecord, row,
        stream_seq=int(row.get("stream_seq") or 0),
        run_revision=int(row.get("run_revision") or 1),
        payload=dict(row.get("payload") or {}),
    )


def _to_event_stream(row: Any) -> WorkflowEventStreamRecord:
    return record(
        WorkflowEventStreamRecord, row,
        last_seq=int(row.get("last_seq") or 0),
        min_available_seq=int(row.get("min_available_seq") or 1),
        retention_days=int(row.get("retention_days") or 30),
    )


def _append_domain_events_in_tx(
    conn: Connection,
    run: WorkflowRunRecord,
    events: Sequence[dict[str, Any]],
) -> list[WorkflowDomainEventRecord]:
    """Allocate monotonic gap-free sequence positions under row-level stream lock inside caller's tx."""
    if not events:
        return []
    env = str(run.environment or "legacy")
    # External OA event streams only cover non-debug environments (test / prod / legacy).
    if env == "debug":
        return []
    dep = (run.deployment_id or "").strip()
    app = (run.application_id or "").strip()
    sk = stream_key_for(
        tenant_id=run.tenant_id,
        workflow_id=run.workflow_id,
        deployment_id=dep,
        application_id=app,
        environment=env,
    )
    emitted: list[WorkflowDomainEventRecord] = []
    for ev in events:
        dedup_key = ev.get("dedup_key")
        if dedup_key:
            existing = conn.execute(
                text(
                    "SELECT * FROM workflow.domain_events WHERE stream_key = :sk AND dedup_key = :dk LIMIT 1"
                ),
                {"sk": sk, "dk": str(dedup_key)},
            ).mappings().first()
            if existing is not None:
                emitted.append(_to_domain_event(existing))
                continue
        next_seq = int(
            conn.execute(
                text(
                    """
                    INSERT INTO workflow.event_streams (
                        stream_key, tenant_id, workflow_id, deployment_id, application_id, environment, last_seq
                    )
                    VALUES (:sk, :tid, :wid, :dep, :app, :env, 1)
                    ON CONFLICT (stream_key) DO UPDATE
                    SET last_seq = workflow.event_streams.last_seq + 1, updated_at = now()
                    RETURNING last_seq
                    """
                ),
                {"sk": sk, "tid": run.tenant_id, "wid": run.workflow_id, "dep": dep, "app": app, "env": env},
            ).scalar_one()
        )
        eid = f"wfe_{uuid4().hex[:20]}"
        row = conn.execute(
            text(
                """
                INSERT INTO workflow.domain_events (
                    event_id, stream_key, stream_seq, tenant_id, workflow_id,
                    deployment_id, application_id, environment, version_id,
                    workflow_run_id, business_key, run_revision, event_type,
                    contract_version, payload, dedup_key
                )
                VALUES (
                    :eid, :sk, :seq, :tid, :wid,
                    :dep, :app, :env, :vid,
                    :rid, :bkey, :rev, :etype,
                    '1.0', CAST(:payload AS jsonb), :dk
                )
                RETURNING *
                """
            ),
            {
                "eid": eid,
                "sk": sk,
                "seq": next_seq,
                "tid": run.tenant_id,
                "wid": run.workflow_id,
                "dep": dep,
                "app": app,
                "env": env,
                "vid": run.version_id,
                "rid": run.workflow_run_id,
                "bkey": run.business_key,
                "rev": int(run.revision or 1),
                "etype": str(ev["event_type"]),
                "payload": json.dumps(dict(ev.get("payload") or {}), ensure_ascii=False, default=str),
                "dk": str(dedup_key) if dedup_key else None,
            },
        ).mappings().one()
        emitted.append(_to_domain_event(row))
        if app:
            cb_row = conn.execute(
                text(
                    """
                    SELECT callback_url, callback_enabled
                    FROM workflow.applications
                    WHERE application_id = :aid AND workflow_id = :wid
                    """
                ),
                {"aid": app, "wid": run.workflow_id},
            ).mappings().first()
            if cb_row and cb_row["callback_enabled"] and cb_row["callback_url"]:
                outbox_payload = {
                    "event_id": eid,
                    "stream_seq": next_seq,
                    "type": str(ev["event_type"]),
                    "workflow_id": run.workflow_id,
                    "version_id": run.version_id,
                    "workflow_run_id": run.workflow_run_id,
                    "business_key": run.business_key,
                    "revision": int(run.revision or 1),
                    "environment": env,
                    **(dict(ev.get("payload") or {})),
                }
                conn.execute(
                    text(
                        """
                        INSERT INTO workflow.webhook_outbox (
                            outbox_id, tenant_id, workflow_id, workflow_run_id,
                            application_id, deployment_id, environment,
                            event_id, event_type, target_url, payload, status
                        )
                        VALUES (
                            :oid, :tid, :wid, :rid,
                            :aid, :did, :env,
                            :eid, :etype, :url, CAST(:payload AS jsonb), 'pending'
                        )
                        ON CONFLICT (tenant_id, application_id, event_id) DO NOTHING
                        """
                    ),
                    {
                        "oid": f"wfo_{uuid4().hex[:20]}",
                        "tid": run.tenant_id,
                        "wid": run.workflow_id,
                        "rid": run.workflow_run_id,
                        "aid": app,
                        "did": dep or None,
                        "env": env,
                        "eid": eid,
                        "etype": str(ev["event_type"]),
                        "url": str(cb_row["callback_url"]),
                        "payload": json.dumps(outbox_payload, ensure_ascii=False, default=str),
                    },
                )
    return emitted


def _insert_dispatch_intent_in_tx(
    conn: Connection,
    *,
    tenant_id: str,
    workflow_id: str,
    workflow_run_id: str,
    principal_id: str,
    fencing_token: int,
    run_revision: int,
    reason: str = "start",
) -> None:
    conn.execute(
        text(
            """
            INSERT INTO workflow.dispatch_intents (
                intent_id, tenant_id, workflow_id, workflow_run_id,
                principal_id, fencing_token, run_revision, reason, status
            )
            VALUES (:iid, :tid, :wid, :rid, :pid, :ftok, :rev, :reason, 'pending')
            ON CONFLICT (workflow_run_id, fencing_token, reason) DO NOTHING
            """
        ),
        {
            "iid": f"wfdi_{uuid4().hex[:20]}",
            "tid": tenant_id,
            "wid": workflow_id,
            "rid": workflow_run_id,
            "pid": principal_id,
            "ftok": int(fencing_token),
            "rev": int(run_revision),
            "reason": reason,
        },
    )


_VISIBLE_RUNS = """
    SELECT r.* FROM workflow.runs r
    JOIN workflow.workflows w ON w.workflow_id=r.workflow_id AND w.tenant_id=r.tenant_id
"""


_WORKFLOW_DELETE_BLOCKERS = """
    SELECT EXISTS (
        SELECT 1 FROM workflow.runs
        WHERE tenant_id=:tid AND workflow_id=:wid AND status <> ALL(:terminal)
    ) AS running, EXISTS (
        SELECT 1 FROM workflow.api_keys WHERE tenant_id=:tid AND workflow_id=:wid
          AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())
    ) AS has_keys, EXISTS (
        SELECT 1 FROM governance.resource_links
        WHERE tenant_id=:tid AND resource_type='workflow' AND resource_id=:wid AND revoked_at IS NULL
    ) AS linked
"""


class PostgresWorkflowRepository(PostgresRepository):
    def create_workflow(self, ctx: TenantContext, wf: WorkflowRecord) -> WorkflowRecord:
        row = self._db.row(ctx, """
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
            ON CONFLICT (workflow_id) DO NOTHING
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
        if row is None:
            raise ResourceConflictError("该工作流已创建。")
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
        waiting = ["WAITING_INPUT", "WAITING_APPROVAL"]
        active = ["PENDING", "READY", "RUNNING", *waiting]
        with self._db.tenant_transaction(ctx, reuse_plan=True) as conn:
            rows = conn.execute(text("""
                SELECT w.workflow_id, counts.active_run_count, counts.waiting_human_count,
                       published.version_num AS published_version_num,
                       CASE WHEN w.published_version_id IS NULL THEN 'draft'
                            WHEN w.draft_dsl - 'metadata' = published.dsl - 'metadata' THEN 'published'
                            ELSE 'changed' END AS publication_state,
                       r.workflow_run_id AS latest_run_id, r.status AS latest_run_status,
                       coalesce(r.started_at,r.created_at) AS latest_run_at, r.trigger_type AS latest_trigger_type,
                       coalesce(s.status,'none') AS schedule_status, s.cron_expr,
                       CASE WHEN s.status='active' THEN s.next_run_at END AS next_run_at,
                       s.schedule_id, s.timezone AS schedule_timezone, s.last_run_at AS schedule_last_run_at,
                       usage.*, a.name AS application_name, v.version_num, v.dsl_hash
                FROM workflow.workflows w
                LEFT JOIN workflow.versions published ON published.tenant_id=w.tenant_id
                    AND published.workflow_id=w.workflow_id AND published.version_id=w.published_version_id
                CROSS JOIN LATERAL (
                    SELECT count(*) AS active_run_count,
                           count(*) FILTER (WHERE status=ANY(:waiting)) AS waiting_human_count
                    FROM workflow.runs
                    WHERE tenant_id=w.tenant_id AND workflow_id=w.workflow_id
                      AND status=ANY(:active)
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
                LEFT JOIN LATERAL (
                    SELECT DISTINCT ON (application_id, environment, version_id)
                           application_id, environment, version_id,
                           count(*) OVER calls AS run_count,
                           count(*) FILTER (WHERE active) OVER calls AS active_count,
                           count(*) FILTER (WHERE waiting) OVER calls AS waiting_count,
                           workflow_run_id AS latest_external_run_id, status AS latest_status,
                           coalesce(started_at,created_at) AS latest_at,
                           first_value(CASE WHEN active THEN workflow_run_id END)
                               OVER (calls ORDER BY waiting DESC,active DESC,created_at DESC,workflow_run_id DESC) AS active_run_id
                    FROM (
                        SELECT application_id, environment, version_id, workflow_run_id, status, started_at, created_at,
                               status=ANY(:active) AS active, status=ANY(:waiting) AS waiting
                        FROM workflow.runs
                        WHERE tenant_id=w.tenant_id AND workflow_id=w.workflow_id AND trigger_type='api'
                    ) external_calls
                    WINDOW calls AS (PARTITION BY application_id, environment, version_id)
                    ORDER BY application_id, environment, version_id, created_at DESC, workflow_run_id DESC
                ) usage ON true
                LEFT JOIN workflow.applications a ON a.tenant_id=w.tenant_id
                    AND a.workflow_id=w.workflow_id AND a.application_id=usage.application_id
                LEFT JOIN workflow.versions v ON v.tenant_id=w.tenant_id
                    AND v.workflow_id=w.workflow_id AND v.version_id=usage.version_id
                WHERE w.workflow_id=ANY(:ids)
                ORDER BY usage.active_count>0 DESC, usage.latest_at DESC, usage.latest_external_run_id DESC
            """), {"ids": list(workflow_ids), "active": active, "waiting": waiting}).mappings()
            activity: dict[str, WorkflowActivity] = {}
            for row in rows:
                if row.workflow_id not in activity:
                    activity[row.workflow_id] = record(WorkflowActivity, row)
                if row.run_count is not None:
                    activity[row.workflow_id].external_usage.append(
                        record(WorkflowExternalUsage, row, latest_run_id=row.latest_external_run_id,
                               latest_status=WorkflowRunStatus(row.latest_status))
                    )
            return activity

    def update_workflow_draft(
        self,
        ctx: TenantContext,
        workflow_id: str,
        *,
        name: str,
        description: str,
        draft_dsl: dict[str, Any],
        expected_updated_at: datetime | None = None,
    ) -> WorkflowRecord:
        row = self._db.row(ctx, """
            UPDATE workflow.workflows
            SET name = :name, description = :desc, draft_dsl = CAST(:dsl AS jsonb),
                updated_at = greatest(clock_timestamp(), updated_at + interval '1 microsecond')
            WHERE workflow_id = :wid AND NOT archived
              AND (CAST(:expected AS timestamptz) IS NULL OR updated_at = :expected)
            RETURNING *
        """, wid=workflow_id, name=name, desc=description, dsl=json.dumps(draft_dsl, ensure_ascii=False),
            expected=expected_updated_at)
        if row is None:
            if expected_updated_at is not None:
                raise ResourceConflictError("草稿已更新或不可编辑，请重新查看后再修改。")
            raise ResourceNotFoundError(f"Workflow '{workflow_id}' not found")
        return _to_workflow(row)

    def set_workflow_archived(self, ctx: TenantContext, workflow_id: str, *, archived: bool) -> WorkflowRecord:
        row = self._db.row(ctx, """
            UPDATE workflow.workflows SET archived = :arch, updated_at = now() WHERE workflow_id = :wid RETURNING *
        """, wid=workflow_id, arch=archived)
        if row is None:
            raise ResourceNotFoundError(f"Workflow '{workflow_id}' not found")
        return _to_workflow(row)

    def delete_workflow(self, ctx: TenantContext, workflow_id: str, *, expected_updated_at: datetime) -> None:
        params = {"wid": workflow_id, "tid": ctx.tenant_id, "terminal": list(TERMINAL_WORKFLOW_STATUSES)}
        with self._db.tenant_transaction(ctx) as conn:
            revision = conn.scalar(text("""
                SELECT updated_at FROM workflow.workflows
                WHERE tenant_id=:tid AND workflow_id=:wid FOR UPDATE
            """), params)
            if revision is None:
                raise ResourceNotFoundError("工作流不存在。")
            if revision != expected_updated_at:
                raise ResourceConflictError("工作流已更新，请刷新后再删除。")

            blockers = conn.execute(text(_WORKFLOW_DELETE_BLOCKERS), params).one()
            if blockers.running:
                raise ResourceConflictError("工作流还有未结束的运行，请等待运行结束或取消后再删除。")
            if blockers.has_keys:
                raise ResourceConflictError("请先撤销工作流的有效 API 密钥，再删除工作流。")
            if blockers.linked:
                raise ResourceConflictError("工作流已共享给其他项目，请先撤销共享再删除。")

            try:
                deleted = conn.scalar(text("""
                    DELETE FROM workflow.workflows WHERE tenant_id=:tid AND workflow_id=:wid RETURNING workflow_id
                """), params)
            except IntegrityError as exc:
                if not isinstance(exc.orig, ForeignKeyViolation):
                    raise
                if exc.orig.diag.constraint_name == "workflow_caller":
                    raise ResourceConflictError("其他工作流仍引用此工作流，请先移除引用再删除。") from exc
                raise ResourceConflictError("工作流的版本或部署仍被引用，请先解除引用再删除。") from exc
            if deleted is None:
                raise ResourceNotFoundError("工作流不存在。")

            deleted_dependencies = conn.execute(text("""
                WITH callbacks AS (
                    DELETE FROM workflow.webhook_outbox
                    WHERE tenant_id=:tid AND workflow_id=:wid RETURNING status
                ), claims AS (
                    DELETE FROM workflow.resource_claims
                    WHERE tenant_id=:tid AND owner_workflow_id=:wid RETURNING status
                )
                SELECT EXISTS (SELECT 1 FROM callbacks WHERE status <> 'delivered') AS webhooks,
                       EXISTS (SELECT 1 FROM claims WHERE status='active') AS resources
            """), params).one()
            if deleted_dependencies.webhooks:
                raise ResourceConflictError("工作流还有未送达的回调，请等待投递或重放失败的回调后再删除。")
            if deleted_dependencies.resources:
                raise ResourceConflictError("工作流仍占用资源，请先释放资源再删除。")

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
            SET source_conversation_id = :scid, source_branch_id = :sbid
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

    def update_workflow_environments(
        self,
        ctx: TenantContext,
        workflow_id: str,
        *,
        environment_configs: dict[str, Any],
    ) -> WorkflowRecord:
        row = self._db.row(
            ctx,
            """
            UPDATE workflow.workflows
            SET environment_configs = CAST(:cfg AS jsonb), updated_at = now()
            WHERE workflow_id = :wid
            RETURNING *
            """,
            wid=workflow_id,
            cfg=json.dumps(environment_configs or {}, ensure_ascii=False),
        )
        if row is None:
            raise ResourceNotFoundError(f"Workflow '{workflow_id}' not found")
        return _to_workflow(row)

    def create_application(
        self, ctx: TenantContext, app: WorkflowApplicationRecord
    ) -> WorkflowApplicationRecord:
        row = self._db.required_row(
            ctx,
            """
            INSERT INTO workflow.applications (
                application_id, tenant_id, workspace_id, project_id, workflow_id,
                name, description, status, created_by
            )
            VALUES (:aid, :tid, :wsid, :pid, :wid, :name, :desc, :status, :by)
            RETURNING *
            """,
            aid=app.application_id,
            tid=ctx.tenant_id,
            wsid=app.workspace_id,
            pid=app.project_id,
            wid=app.workflow_id,
            name=app.name,
            desc=app.description,
            status=app.status,
            by=ctx.principal_id,
        )
        return _to_application(row)

    def get_application(self, ctx: TenantContext, application_id: str) -> WorkflowApplicationRecord | None:
        row = self._db.row(
            ctx,
            "SELECT * FROM workflow.applications WHERE application_id = :aid",
            aid=application_id,
        )
        return _to_application(row) if row else None

    def list_applications(self, ctx: TenantContext, workflow_id: str) -> list[WorkflowApplicationRecord]:
        rows = self._db.rows(
            ctx,
            "SELECT * FROM workflow.applications WHERE workflow_id = :wid ORDER BY created_at DESC",
            wid=workflow_id,
        )
        return [_to_application(r) for r in rows]

    def create_deployment(
        self,
        ctx: TenantContext,
        dep: WorkflowDeploymentRecord,
        *,
        application_ids: Sequence[str] = (),
        allowed_scopes: Sequence[str] = ("invoke", "read_run", "read_events"),
    ) -> WorkflowDeploymentRecord:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO workflow.deployments (
                        deployment_id, tenant_id, workspace_id, project_id, workflow_id,
                        version_id, environment, status, connector_config_version,
                        connector_bindings, execution_policy, created_by
                    )
                    VALUES (
                        :did, :tid, :wsid, :pid, :wid,
                        :vid, :env, :status, :ccv,
                        CAST(:bindings AS jsonb), CAST(:policy AS jsonb), :by
                    )
                    RETURNING *
                    """
                ),
                {
                    "did": dep.deployment_id,
                    "tid": ctx.tenant_id,
                    "wsid": dep.workspace_id,
                    "pid": dep.project_id,
                    "wid": dep.workflow_id,
                    "vid": dep.version_id,
                    "env": dep.environment,
                    "status": dep.status,
                    "ccv": int(dep.connector_config_version or 1),
                    "bindings": json.dumps(dep.connector_bindings or {}, ensure_ascii=False),
                    "policy": json.dumps(dep.execution_policy or {}, ensure_ascii=False),
                    "by": ctx.principal_id,
                },
            ).mappings().one()
            for aid in dict.fromkeys(str(a).strip() for a in application_ids if str(a).strip()):
                conn.execute(
                    text(
                        """
                        INSERT INTO workflow.deployment_applications (deployment_id, application_id, tenant_id, allowed_scopes)
                        VALUES (:did, :aid, :tid, CAST(:scopes AS jsonb))
                        ON CONFLICT (deployment_id, application_id) DO NOTHING
                        """
                    ),
                    {
                        "did": dep.deployment_id,
                        "aid": aid,
                        "tid": ctx.tenant_id,
                        "scopes": json.dumps(list(allowed_scopes), ensure_ascii=False),
                    },
                )
        return _to_deployment(row)

    def get_deployment(self, ctx: TenantContext, deployment_id: str) -> WorkflowDeploymentRecord | None:
        row = self._db.row(
            ctx,
            "SELECT * FROM workflow.deployments WHERE deployment_id = :did",
            did=deployment_id,
        )
        return _to_deployment(row) if row else None

    def list_deployments(self, ctx: TenantContext, workflow_id: str) -> list[WorkflowDeploymentRecord]:
        rows = self._db.rows(
            ctx,
            "SELECT * FROM workflow.deployments WHERE workflow_id = :wid ORDER BY created_at DESC",
            wid=workflow_id,
        )
        return [_to_deployment(r) for r in rows]

    def update_deployment(
        self,
        ctx: TenantContext,
        deployment_id: str,
        *,
        status: str | None = None,
        connector_bindings: dict[str, str] | None = None,
        application_ids: Sequence[str] | None = None,
    ) -> WorkflowDeploymentRecord:
        with self._db.tenant_transaction(ctx) as conn:
            sets = ["updated_at = now()"]
            params: dict[str, Any] = {"did": deployment_id}
            if status is not None:
                sets.append("status = :status")
                params["status"] = status
            if connector_bindings is not None:
                sets.append("connector_bindings = CAST(:bindings AS jsonb)")
                sets.append("connector_config_version = connector_config_version + 1")
                params["bindings"] = json.dumps(connector_bindings, ensure_ascii=False)
            row = conn.execute(
                text(f"UPDATE workflow.deployments SET {', '.join(sets)} WHERE deployment_id = :did RETURNING *"),
                params,
            ).mappings().first()
            if row is None:
                raise ResourceNotFoundError(f"Workflow deployment '{deployment_id}' not found")
            if application_ids is not None:
                for aid in dict.fromkeys(str(a).strip() for a in application_ids if str(a).strip()):
                    conn.execute(
                        text(
                            """
                            INSERT INTO workflow.deployment_applications (deployment_id, application_id, tenant_id)
                            VALUES (:did, :aid, :tid)
                            ON CONFLICT (deployment_id, application_id) DO NOTHING
                            """
                        ),
                        {"did": deployment_id, "aid": aid, "tid": ctx.tenant_id},
                    )
        return _to_deployment(row)

    def bind_application_to_deployment(
        self,
        ctx: TenantContext,
        *,
        deployment_id: str,
        application_id: str,
        allowed_scopes: Sequence[str] = ("invoke", "read_run", "read_events"),
    ) -> None:
        self._db.execute(
            ctx,
            """
            INSERT INTO workflow.deployment_applications (deployment_id, application_id, tenant_id, allowed_scopes)
            VALUES (:did, :aid, :tid, CAST(:scopes AS jsonb))
            ON CONFLICT (deployment_id, application_id)
            DO UPDATE SET allowed_scopes = EXCLUDED.allowed_scopes
            """,
            did=deployment_id,
            aid=application_id,
            tid=ctx.tenant_id,
            scopes=json.dumps(list(allowed_scopes), ensure_ascii=False),
        )

    def list_deployment_applications(
        self, ctx: TenantContext, deployment_id: str
    ) -> list[dict[str, Any]]:
        rows = self._db.rows(
            ctx,
            """
            SELECT a.application_id, a.name, a.status, da.allowed_scopes
            FROM workflow.deployment_applications da
            JOIN workflow.applications a ON a.application_id = da.application_id AND a.tenant_id = da.tenant_id
            WHERE da.deployment_id = :did
            ORDER BY a.created_at ASC
            """,
            did=deployment_id,
        )
        return [
            {
                "application_id": str(r["application_id"]),
                "name": str(r["name"]),
                "status": str(r["status"]),
                "allowed_scopes": list(r["allowed_scopes"] or []),
            }
            for r in rows
        ]

    def is_application_bound_to_deployment(
        self, ctx: TenantContext, *, deployment_id: str, application_id: str
    ) -> bool:
        row = self._db.row(
            ctx,
            """
            SELECT 1 AS ok
            FROM workflow.deployment_applications da
            JOIN workflow.applications a ON a.application_id = da.application_id AND a.tenant_id = da.tenant_id
            WHERE da.deployment_id = :did AND da.application_id = :aid AND a.status = 'active'
            """,
            did=deployment_id,
            aid=application_id,
        )
        return row is not None

    def get_deployment_stats(self, ctx: TenantContext, deployment_id: str) -> dict[str, int]:
        row = self._db.row(
            ctx,
            """
            SELECT
                count(*) AS total_runs,
                count(*) FILTER (WHERE status IN ('PENDING','READY','RUNNING')) AS active_runs,
                count(*) FILTER (WHERE status IN ('WAITING_APPROVAL','WAITING_INPUT')) AS waiting_runs,
                count(*) FILTER (WHERE status = 'COMPLETED') AS completed_runs,
                count(*) FILTER (WHERE status = 'FAILED') AS failed_runs
            FROM workflow.runs
            WHERE deployment_id = :did
            """,
            did=deployment_id,
        )
        if not row:
            return {"total_runs": 0, "active_runs": 0, "waiting_runs": 0, "completed_runs": 0, "failed_runs": 0}
        return {k: int(row[k] or 0) for k in ("total_runs", "active_runs", "waiting_runs", "completed_runs", "failed_runs")}

    def create_api_key(self, ctx: TenantContext, key: WorkflowApiKeyRecord) -> WorkflowApiKeyRecord:
        row = self._db.required_row(
            ctx,
            """
            INSERT INTO workflow.api_keys (
                api_key_id, tenant_id, workflow_id, pinned_version_id,
                deployment_id, application_id, environment, key_kind,
                rotated_from_key_id, allowed_delegated_approvers,
                name, key_prefix, key_hash, scopes, created_by, expires_at
            )
            VALUES (
                :kid, :tid, :wid, :pvid,
                :did, :aid, :env, :kkind,
                :rot_from, CAST(:delegated AS jsonb),
                :name, :prefix, :khash, CAST(:scopes AS jsonb), :by, :exp
            )
            RETURNING *
            """,
            kid=key.api_key_id,
            tid=ctx.tenant_id,
            wid=key.workflow_id,
            pvid=key.pinned_version_id,
            did=key.deployment_id,
            aid=key.application_id,
            env=key.environment,
            kkind=key.key_kind,
            rot_from=key.rotated_from_key_id,
            delegated=json.dumps(list(key.allowed_delegated_approvers), ensure_ascii=False)
            if key.allowed_delegated_approvers is not None
            else None,
            name=key.name,
            prefix=key.key_prefix,
            khash=key.key_hash,
            scopes=json.dumps(list(key.scopes), ensure_ascii=False),
            by=ctx.principal_id,
            exp=key.expires_at,
        )
        return _to_api_key(row)

    def get_api_key(self, ctx: TenantContext, workflow_id: str, api_key_id: str) -> WorkflowApiKeyRecord | None:
        row = self._db.row(
            ctx,
            "SELECT * FROM workflow.api_keys WHERE workflow_id = :wid AND api_key_id = :kid",
            wid=workflow_id,
            kid=api_key_id,
        )
        return _to_api_key(row) if row else None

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

    def bind_api_key(
        self,
        ctx: TenantContext,
        workflow_id: str,
        api_key_id: str,
        *,
        pinned_version_id: str,
        deployment_id: str,
        application_id: str,
        environment: str,
        key_kind: str = "deployment",
    ) -> WorkflowApiKeyRecord:
        row = self._db.row(
            ctx,
            """
            UPDATE workflow.api_keys
            SET pinned_version_id = :pvid,
                deployment_id = :dep,
                application_id = :app,
                environment = :env,
                key_kind = :kkind
            WHERE workflow_id = :wid AND api_key_id = :kid AND revoked_at IS NULL
            RETURNING *
            """,
            wid=workflow_id,
            kid=api_key_id,
            pvid=pinned_version_id,
            dep=deployment_id,
            app=application_id,
            env=environment,
            kkind=key_kind,
        )
        if row is None:
            raise ResourceNotFoundError(f"Active workflow API key '{api_key_id}' not found")
        return _to_api_key(row)

    def lookup_api_key_by_hash(self, key_hash: str) -> WorkflowApiKeyRecord | None:
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.api_key_lookup', 'on', true)"))
            row = conn.execute(
                text("SELECT * FROM workflow.api_keys WHERE key_hash = :khash LIMIT 1"),
                {"khash": key_hash},
            ).mappings().first()
        return _to_api_key(row) if row else None

    def touch_api_key_used(
        self,
        ctx_or_key_id: TenantContext | str,
        api_key_id_or_used_at: str | datetime,
        used_at: datetime | None = None,
    ) -> None:
        """Update last_used_at strictly inside verified tenant_transaction (never via api_key_lookup)."""
        if isinstance(ctx_or_key_id, TenantContext):
            ctx = ctx_or_key_id
            key_id = str(api_key_id_or_used_at)
            ts = used_at or datetime.now(UTC)
            self._db.execute(
                ctx,
                "UPDATE workflow.api_keys SET last_used_at = :used WHERE api_key_id = :kid",
                used=ts,
                kid=key_id,
            )
            return
        # Legacy signature fallback without TenantContext is intentionally a no-op under tightened RLS
        return

    def create_run(
        self,
        ctx: TenantContext,
        run: WorkflowRunRecord,
        *,
        occurrence: ScheduleOccurrence | None = None,
        idempotency: WorkflowIdempotencyRecord | None = None,
        queue_dispatch_intent: bool = False,
        initial_events: Sequence[dict[str, Any]] = (),
    ) -> WorkflowRunRecord:
        with self._db.tenant_transaction(ctx) as conn:
            if idempotency is not None:
                inserted_idem = conn.execute(
                    text(
                        """
                        INSERT INTO workflow.idempotency_records (
                            idempotency_id, tenant_id, workflow_id, deployment_id,
                            application_id, environment, operation, idempotency_key,
                            request_fingerprint, resource_id, response_status, response_payload
                        )
                        VALUES (
                            :iid, :tid, :wid, :dep,
                            :app, :env, :op, :ikey,
                            :fp, :res_id, :status, CAST(:payload AS jsonb)
                        )
                        ON CONFLICT (tenant_id, workflow_id, deployment_id, application_id, environment, operation, idempotency_key)
                        DO NOTHING
                        RETURNING *
                        """
                    ),
                    {
                        "iid": idempotency.idempotency_id,
                        "tid": ctx.tenant_id,
                        "wid": idempotency.workflow_id,
                        "dep": idempotency.deployment_id,
                        "app": idempotency.application_id,
                        "env": idempotency.environment,
                        "op": idempotency.operation,
                        "ikey": idempotency.idempotency_key,
                        "fp": idempotency.request_fingerprint,
                        "res_id": run.workflow_run_id,
                        "status": int(idempotency.response_status or 202),
                        "payload": json.dumps(idempotency.response_payload or {}, ensure_ascii=False),
                    },
                ).mappings().first()
                if inserted_idem is None:
                    existing_idem = conn.execute(
                        text(
                            """
                            SELECT * FROM workflow.idempotency_records
                            WHERE tenant_id = :tid AND workflow_id = :wid
                              AND deployment_id = :dep AND application_id = :app
                              AND environment = :env AND operation = :op
                              AND idempotency_key = :ikey
                            LIMIT 1
                            """
                        ),
                        {
                            "tid": ctx.tenant_id,
                            "wid": idempotency.workflow_id,
                            "dep": idempotency.deployment_id,
                            "app": idempotency.application_id,
                            "env": idempotency.environment,
                            "op": idempotency.operation,
                            "ikey": idempotency.idempotency_key,
                        },
                    ).mappings().first()
                    if existing_idem is not None:
                        if str(existing_idem["request_fingerprint"]) != idempotency.request_fingerprint:
                            raise IdempotencyConflictError(
                                f"Idempotency-Key '{idempotency.idempotency_key}' was already used with different request payload"
                            )
                        existing_run_row = conn.execute(
                            text(_VISIBLE_RUNS + " WHERE r.workflow_run_id = :rid"),
                            {"rid": str(existing_idem["resource_id"])},
                        ).mappings().first()
                        if existing_run_row is not None:
                            return _to_run(existing_run_row)
            if occurrence:
                plan = occurrence.plan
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
                        started_at, completed_at,
                        environment, deployment_id, application_id, api_key_id,
                        business_key, revision, caller_principal_type
                    )
                    VALUES (
                        :rid, :tid, :wid, :vid, :wsid,
                        :pid, :trig, :sid, :status, CAST(:inputs AS jsonb), CAST(:outputs AS jsonb),
                        CAST(:snap AS jsonb), :err, :ftok, :twid,
                        :started, :completed,
                        :env, :dep, :app, :akid,
                        :bkey, :rev, :cptype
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
                    "env": run.environment,
                    "dep": run.deployment_id,
                    "app": run.application_id,
                    "akid": run.api_key_id,
                    "bkey": run.business_key,
                    "rev": int(run.revision or 1),
                    "cptype": run.caller_principal_type,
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
            created = _to_run(row)
            if queue_dispatch_intent:
                _insert_dispatch_intent_in_tx(
                    conn,
                    tenant_id=ctx.tenant_id,
                    workflow_id=created.workflow_id,
                    workflow_run_id=created.workflow_run_id,
                    principal_id=created.principal_id,
                    fencing_token=created.fencing_token,
                    run_revision=created.revision,
                    reason="start",
                )
            if initial_events:
                _append_domain_events_in_tx(conn, created, initial_events)
        return created

    def get_run(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowRunRecord | None:
        row = self._db.row(ctx, _VISIBLE_RUNS + ' WHERE r.workflow_run_id = :rid', rid=workflow_run_id)
        return _to_run(row) if row else None

    def list_runs(
        self,
        ctx: TenantContext,
        workflow_id: str,
        *,
        limit: int = 30,
        channel: str | None = None,
        environment: str | None = None,
        version_id: str | None = None,
        deployment_id: str | None = None,
        application_id: str | None = None,
        business_key: str | None = None,
        status: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[WorkflowRunRecord]:
        clauses = ["r.workflow_id = :wid"]
        params: dict[str, Any] = {"wid": workflow_id, "lim": max(1, min(200, int(limit)))}
        if channel == "external_api":
            clauses.append("r.trigger_type = 'api'")
        elif channel == "internal":
            clauses.append("r.trigger_type <> 'api'")
        if environment:
            clauses.append("r.environment = :env")
            params["env"] = environment
        if version_id:
            clauses.append("r.version_id = :vid")
            params["vid"] = version_id
        if deployment_id:
            clauses.append("r.deployment_id = :dep")
            params["dep"] = deployment_id
        if application_id:
            clauses.append("r.application_id = :app")
            params["app"] = application_id
        if business_key:
            clauses.append("r.business_key = :bkey")
            params["bkey"] = business_key
        if status:
            clauses.append("r.status = :status")
            params["status"] = status
        if since is not None:
            clauses.append("r.created_at >= :since")
            params["since"] = since
        if until is not None:
            clauses.append("r.created_at <= :until")
            params["until"] = until
        sql = (
            _VISIBLE_RUNS
            + " WHERE "
            + " AND ".join(clauses)
            + " ORDER BY r.created_at DESC, r.workflow_run_id DESC LIMIT :lim"
        )
        rows = self._db.rows(ctx, sql, **params)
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
                        fencing_token=:fencing_token, revision=:revision, temporal_workflow_id=:temporal_workflow_id,
                        started_at=:started_at, completed_at=:completed_at, updated_at=:updated_at
                    WHERE workflow_run_id=:workflow_run_id
                """), params)
            for task in state.pending_approval_tasks:
                conn.execute(
                    text(
                        """
                        INSERT INTO workflow.approval_tasks (
                            task_id, tenant_id, workflow_id, workflow_run_id,
                            environment, deployment_id, application_id, node_id,
                            activation_seq, run_revision, revision, status,
                            title, prompt, allowed_actions, candidate_principal_ids,
                            candidate_roles, review_fields
                        )
                        VALUES (
                            :tid_pk, :ten, :wid, :rid,
                            :env, :dep, :app, :nid,
                            :seq, :rrev, :rev, :status,
                            :title, :prompt, CAST(:actions AS jsonb), CAST(:cands AS jsonb),
                            CAST(:roles AS jsonb), CAST(:fields AS jsonb)
                        )
                        ON CONFLICT (workflow_run_id, node_id, activation_seq) DO NOTHING
                        """
                    ),
                    {
                        "tid_pk": task.task_id,
                        "ten": state.run.tenant_id,
                        "wid": state.run.workflow_id,
                        "rid": state.run.workflow_run_id,
                        "env": state.run.environment,
                        "dep": state.run.deployment_id,
                        "app": state.run.application_id,
                        "nid": task.node_id,
                        "seq": int(task.activation_seq),
                        "rrev": int(task.run_revision),
                        "rev": int(task.revision),
                        "status": task.status,
                        "title": task.title,
                        "prompt": task.prompt,
                        "actions": json.dumps(task.allowed_actions, ensure_ascii=False),
                        "cands": json.dumps(task.candidate_principal_ids, ensure_ascii=False),
                        "roles": json.dumps(task.candidate_roles, ensure_ascii=False),
                        "fields": json.dumps(task.review_fields, ensure_ascii=False),
                    },
                )
            for upd in state.approval_task_updates:
                conn.execute(
                    text(
                        """
                        UPDATE workflow.approval_tasks
                        SET status = :status,
                            decision = :decision,
                            decided_by_actor_type = :actor_type,
                            decided_by_principal_id = :pid,
                            decided_by_label = :label,
                            decided_by_api_key_id = :akid,
                            comment = :comment,
                            values = CAST(:vals AS jsonb),
                            attachment_file_ids = CAST(:atts AS jsonb),
                            idempotency_key = COALESCE(:ikey, idempotency_key),
                            decided_at = :decided_at,
                            revision = revision + 1,
                            updated_at = now()
                        WHERE task_id = :task_id AND status = 'pending'
                        """
                    ),
                    {
                        "task_id": upd["task_id"],
                        "status": upd["status"],
                        "decision": upd["decision"],
                        "actor_type": upd.get("decided_by_actor_type"),
                        "pid": upd.get("decided_by_principal_id"),
                        "label": upd.get("decided_by_label"),
                        "akid": upd.get("decided_by_api_key_id"),
                        "comment": upd.get("comment"),
                        "vals": json.dumps(upd.get("values") or {}, ensure_ascii=False),
                        "atts": json.dumps(upd.get("attachment_file_ids") or [], ensure_ascii=False),
                        "ikey": upd.get("idempotency_key"),
                        "decided_at": upd.get("decided_at") or datetime.now(UTC),
                    },
                )
            if state.cancel_pending_tasks:
                had_waiting = any(
                    n.status in {WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT}
                    for n in nodes.values()
                )
                if had_waiting:
                    conn.execute(
                        text(
                            """
                            UPDATE workflow.approval_tasks
                            SET status = 'cancelled', revision = revision + 1, updated_at = now()
                            WHERE workflow_run_id = :rid AND status = 'pending'
                            """
                        ),
                        {"rid": workflow_run_id},
                    )
                if state.run.environment != "debug":
                    conn.execute(
                        text(
                            """
                            UPDATE workflow.dispatch_intents
                            SET status = 'cancelled', updated_at = now()
                            WHERE workflow_run_id = :rid AND status = 'pending'
                            """
                        ),
                        {"rid": workflow_run_id},
                    )
            if state.pending_dispatch:
                _insert_dispatch_intent_in_tx(
                    conn,
                    tenant_id=state.run.tenant_id,
                    workflow_id=state.run.workflow_id,
                    workflow_run_id=state.run.workflow_run_id,
                    principal_id=str(state.pending_dispatch.get("principal_id") or state.run.principal_id),
                    fencing_token=state.run.fencing_token,
                    run_revision=state.run.revision,
                    reason=str(state.pending_dispatch.get("reason") or "resume"),
                )
            if state.pending_events:
                _append_domain_events_in_tx(conn, state.run, state.pending_events)

    def create_schedule(self, ctx: TenantContext, sched: WorkflowScheduleRecord) -> WorkflowScheduleRecord:
        row = self._db.required_row(ctx, """
            INSERT INTO workflow.schedules (
                schedule_id, tenant_id, workflow_id, version_id, workspace_id,
                owner_principal_id, execution_principal_id, name, schedule_type,
                cron_expr, run_at, timezone, inputs, budget_override,
                status, next_run_at, temporal_schedule_id, environment, deployment_id
            )
            VALUES (
                :sid, :tid, :wid, :vid, :wsid,
                :owner, :execp, :name, :stype,
                :cron, :run_at, :tz, CAST(:inputs AS jsonb), CAST(:budget AS jsonb),
                :status, :next_run, :tsid, :env, :dep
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
            env=sched.environment,
            dep=sched.deployment_id,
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
        """Read candidates with FOR UPDATE SKIP LOCKED to avoid multi-worker thundering herd."""
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
            rows = conn.execute(
                text(
                    """
                    SELECT * FROM workflow.schedules
                    WHERE status = 'active' AND next_run_at IS NOT NULL AND next_run_at <= :now
                    ORDER BY next_run_at ASC, schedule_id
                    FOR UPDATE SKIP LOCKED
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

    # ------------------------------------------------------------------
    # Approval Tasks, Idempotency, Side-Effect Ledger, Dispatch Intents & Events
    # ------------------------------------------------------------------

    def get_approval_task(self, ctx: TenantContext, task_id: str) -> WorkflowApprovalTaskRecord | None:
        row = self._db.row(
            ctx,
            "SELECT * FROM workflow.approval_tasks WHERE task_id = :tid",
            tid=task_id,
        )
        return _to_approval_task(row) if row else None

    def list_approval_tasks(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str | None = None,
        workflow_run_id: str | None = None,
        environment: str | None = None,
        deployment_id: str | None = None,
        application_id: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[WorkflowApprovalTaskRecord]:
        clauses = ["1=1"]
        params: dict[str, Any] = {"lim": max(1, min(200, int(limit)))}
        if workflow_id:
            clauses.append("workflow_id = :wid")
            params["wid"] = workflow_id
        if workflow_run_id:
            clauses.append("workflow_run_id = :rid")
            params["rid"] = workflow_run_id
        if environment:
            clauses.append("environment = :env")
            params["env"] = environment
        if deployment_id is not None:
            clauses.append("deployment_id = :dep")
            params["dep"] = deployment_id
        if application_id is not None:
            clauses.append("application_id = :app")
            params["app"] = application_id
        if status:
            clauses.append("status = :status")
            params["status"] = status
        order = "created_at ASC, activation_seq ASC" if workflow_run_id else "created_at DESC"
        rows = self._db.rows(
            ctx,
            f"SELECT * FROM workflow.approval_tasks WHERE {' AND '.join(clauses)} ORDER BY {order} LIMIT :lim",
            **params,
        )
        return [_to_approval_task(r) for r in rows]

    def lookup_idempotency(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str,
        deployment_id: str,
        application_id: str,
        environment: str,
        operation: str,
        idempotency_key: str,
    ) -> WorkflowIdempotencyRecord | None:
        row = self._db.row(
            ctx,
            """
            SELECT * FROM workflow.idempotency_records
            WHERE tenant_id = :tid AND workflow_id = :wid
              AND deployment_id = :dep AND application_id = :app
              AND environment = :env AND operation = :op
              AND idempotency_key = :ikey
            LIMIT 1
            """,
            tid=ctx.tenant_id,
            wid=workflow_id,
            dep=deployment_id,
            app=application_id,
            env=environment,
            op=operation,
            ikey=idempotency_key,
        )
        return _to_idempotency(row) if row else None

    def save_idempotency(
        self, ctx: TenantContext, rec: WorkflowIdempotencyRecord
    ) -> WorkflowIdempotencyRecord:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO workflow.idempotency_records (
                        idempotency_id, tenant_id, workflow_id, deployment_id,
                        application_id, environment, operation, idempotency_key,
                        request_fingerprint, resource_id, response_status, response_payload
                    )
                    VALUES (
                        :iid, :tid, :wid, :dep,
                        :app, :env, :op, :ikey,
                        :fp, :res_id, :status, CAST(:payload AS jsonb)
                    )
                    ON CONFLICT (tenant_id, workflow_id, deployment_id, application_id, environment, operation, idempotency_key)
                    DO NOTHING
                    RETURNING *
                    """
                ),
                {
                    "iid": rec.idempotency_id,
                    "tid": ctx.tenant_id,
                    "wid": rec.workflow_id,
                    "dep": rec.deployment_id,
                    "app": rec.application_id,
                    "env": rec.environment,
                    "op": rec.operation,
                    "ikey": rec.idempotency_key,
                    "fp": rec.request_fingerprint,
                    "res_id": rec.resource_id,
                    "status": int(rec.response_status),
                    "payload": json.dumps(rec.response_payload or {}, ensure_ascii=False, default=str),
                },
            ).mappings().first()
            if row is None:
                existing = conn.execute(
                    text(
                        """
                        SELECT * FROM workflow.idempotency_records
                        WHERE tenant_id = :tid AND workflow_id = :wid
                          AND deployment_id = :dep AND application_id = :app
                          AND environment = :env AND operation = :op
                          AND idempotency_key = :ikey
                        LIMIT 1
                        """
                    ),
                    {
                        "tid": ctx.tenant_id,
                        "wid": rec.workflow_id,
                        "dep": rec.deployment_id,
                        "app": rec.application_id,
                        "env": rec.environment,
                        "op": rec.operation,
                        "ikey": rec.idempotency_key,
                    },
                ).mappings().one()
                if str(existing["request_fingerprint"]) != rec.request_fingerprint:
                    raise IdempotencyConflictError(
                        f"Idempotency-Key '{rec.idempotency_key}' was already used with a different payload"
                    )
                return _to_idempotency(existing)
            return _to_idempotency(row)

    def prepare_side_effect(
        self,
        ctx: TenantContext,
        *,
        side_effect_id: str,
        workflow_run_id: str,
        node_id: str,
        attempt: int,
        environment: str,
        operation_key: str,
    ) -> tuple[bool, dict[str, Any] | None]:
        """Register side-effect intent idempotently. Returns (should_execute, existing_summary)."""
        with self._db.tenant_transaction(ctx) as conn:
            inserted = conn.execute(
                text(
                    """
                    INSERT INTO workflow.side_effect_ledger (
                        side_effect_id, tenant_id, workflow_run_id, node_id,
                        attempt, environment, operation_key, status
                    )
                    VALUES (:seid, :tid, :rid, :nid, :att, :env, :op, 'prepared')
                    ON CONFLICT (side_effect_id) DO NOTHING
                    RETURNING *
                    """
                ),
                {
                    "seid": side_effect_id,
                    "tid": ctx.tenant_id,
                    "rid": workflow_run_id,
                    "nid": node_id,
                    "att": int(attempt),
                    "env": environment,
                    "op": operation_key,
                },
            ).mappings().first()
            if inserted is not None:
                return True, None
            existing = conn.execute(
                text("SELECT * FROM workflow.side_effect_ledger WHERE side_effect_id = :seid"),
                {"seid": side_effect_id},
            ).mappings().first()
            if existing and existing["status"] in {"committed", "reconciled"}:
                return False, dict(existing["result_summary"] or {})
            return True, None

    def commit_side_effect(
        self,
        ctx: TenantContext,
        *,
        side_effect_id: str,
        status: str = "committed",
        external_ref: str | None = None,
        result_summary: dict[str, Any] | None = None,
    ) -> None:
        self._db.execute(
            ctx,
            """
            UPDATE workflow.side_effect_ledger
            SET status = :status, external_ref = COALESCE(:ext_ref, external_ref),
                result_summary = CAST(:summary AS jsonb), updated_at = now()
            WHERE side_effect_id = :seid
            """,
            seid=side_effect_id,
            status=status,
            ext_ref=external_ref,
            summary=json.dumps(result_summary or {}, ensure_ascii=False, default=str),
        )

    def mark_dispatch_intent(
        self,
        ctx: TenantContext,
        *,
        workflow_run_id: str,
        fencing_token: int,
        status: str,
        last_error: str | None = None,
        retry_delay_seconds: int = 5,
    ) -> None:
        self._db.execute(
            ctx,
            """
            UPDATE workflow.dispatch_intents
            SET status = :status,
                attempts = attempts + 1,
                dispatched_at = CASE WHEN :status = 'dispatched' THEN now() ELSE dispatched_at END,
                last_error = :err,
                next_attempt_at = CASE
                    WHEN :status = 'pending' THEN now() + make_interval(secs => :delay)
                    ELSE next_attempt_at
                END,
                updated_at = now()
            WHERE workflow_run_id = :rid AND fencing_token = :ftok AND status = 'pending'
            """,
            rid=workflow_run_id,
            ftok=int(fencing_token),
            status=status,
            err=(last_error or "")[:400] if last_error else None,
            delay=max(1, int(retry_delay_seconds)),
        )

    def list_due_dispatch_intents(self, now: datetime, *, limit: int = 25) -> list[WorkflowDispatchIntentRecord]:
        """Atomically claim pending workflow dispatch intents using FOR UPDATE SKIP LOCKED + 30s lease."""
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
            rows = conn.execute(
                text(
                    """
                    WITH due AS (
                        SELECT intent_id
                        FROM workflow.dispatch_intents
                        WHERE status = 'pending' AND next_attempt_at <= :now
                        ORDER BY next_attempt_at ASC, created_at ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT :lim
                    )
                    UPDATE workflow.dispatch_intents d
                    SET next_attempt_at = :now + interval '30 seconds',
                        updated_at = now()
                    FROM due
                    WHERE d.intent_id = due.intent_id
                    RETURNING d.*
                    """
                ),
                {"now": now, "lim": max(1, min(100, int(limit)))},
            ).mappings().all()
        return [_to_dispatch_intent(r) for r in rows]

    def list_stuck_running_nodes(
        self,
        now: datetime,
        *,
        stale_after_seconds: int = 600,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        """Find workflow node_runs stuck in RUNNING beyond stale_after_seconds across active runs."""
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
            rows = conn.execute(
                text(
                    """
                    SELECT
                        r.tenant_id,
                        r.principal_id,
                        r.workflow_run_id,
                        r.fencing_token,
                        nr.node_id,
                        nr.attempt,
                        nr.updated_at AS node_updated_at
                    FROM workflow.node_runs nr
                    JOIN workflow.runs r ON r.workflow_run_id = nr.workflow_run_id
                    WHERE r.status = 'RUNNING'
                      AND nr.status = 'RUNNING'
                      AND nr.updated_at <= :now - make_interval(secs => :stale_secs)
                    ORDER BY nr.updated_at ASC
                    LIMIT :lim
                    """
                ),
                {"now": now, "stale_secs": max(30, int(stale_after_seconds)), "lim": max(1, min(100, int(limit)))},
            ).mappings().all()
        return [dict(r) for r in rows]

    def list_due_timer_nodes(self, now: datetime, *, limit: int = 25) -> list[dict[str, Any]]:
        """Find durable timer wait nodes whose pending_interaction.fire_at <= now with SKIP LOCKED."""
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
            rows = conn.execute(
                text(
                    """
                    SELECT
                        r.tenant_id,
                        r.principal_id,
                        r.workflow_run_id,
                        r.fencing_token,
                        nr.node_id,
                        nr.attempt,
                        nr.pending_interaction->>'fire_at' AS fire_at
                    FROM workflow.node_runs nr
                    JOIN workflow.runs r ON r.workflow_run_id = nr.workflow_run_id
                    WHERE nr.node_type = 'timer'
                      AND nr.status = 'WAITING_INPUT'
                      AND r.status IN ('WAITING_INPUT', 'WAITING_APPROVAL', 'RUNNING')
                      AND NULLIF(nr.pending_interaction->>'fire_at', '') IS NOT NULL
                      AND (nr.pending_interaction->>'fire_at')::timestamptz <= :now
                    ORDER BY (nr.pending_interaction->>'fire_at')::timestamptz ASC
                    FOR UPDATE OF nr SKIP LOCKED
                    LIMIT :lim
                    """
                ),
                {"now": now, "lim": max(1, min(100, int(limit)))},
            ).mappings().all()
        return [dict(r) for r in rows]

    def sweep_expired_event_retention(self, now: datetime, *, limit: int = 20) -> int:
        """Advance retention floor & delete domain events older than each stream's retention_days."""
        purged_streams = 0
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
            streams = conn.execute(
                text(
                    """
                    SELECT stream_key, retention_days, min_available_seq
                    FROM workflow.event_streams
                    ORDER BY updated_at ASC
                    LIMIT :lim
                    """
                ),
                {"lim": max(1, min(100, int(limit)))},
            ).mappings().all()
            for st in streams:
                days = max(1, int(st["retention_days"] or 30))
                max_expired_seq = conn.execute(
                    text(
                        """
                        SELECT MAX(stream_seq)
                        FROM workflow.domain_events
                        WHERE stream_key = :sk
                          AND occurred_at < :now - make_interval(days => :days)
                        """
                    ),
                    {"sk": st["stream_key"], "now": now, "days": days},
                ).scalar_one_or_none()
                if max_expired_seq is None:
                    continue
                new_floor = max(int(st["min_available_seq"] or 1), int(max_expired_seq) + 1)
                conn.execute(
                    text(
                        """
                        UPDATE workflow.event_streams
                        SET min_available_seq = GREATEST(min_available_seq, :floor), updated_at = now()
                        WHERE stream_key = :sk
                        """
                    ),
                    {"sk": st["stream_key"], "floor": new_floor},
                )
                conn.execute(
                    text("DELETE FROM workflow.domain_events WHERE stream_key = :sk AND stream_seq < :floor"),
                    {"sk": st["stream_key"], "floor": new_floor},
                )
                purged_streams += 1
        return purged_streams

    def get_or_init_event_stream(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str,
        deployment_id: str,
        application_id: str,
        environment: str,
    ) -> WorkflowEventStreamRecord:
        sk = stream_key_for(
            tenant_id=ctx.tenant_id,
            workflow_id=workflow_id,
            deployment_id=deployment_id,
            application_id=application_id,
            environment=environment,
        )
        with self._db.tenant_transaction(ctx) as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO workflow.event_streams (
                        stream_key, tenant_id, workflow_id, deployment_id, application_id, environment, last_seq
                    )
                    VALUES (:sk, :tid, :wid, :dep, :app, :env, 0)
                    ON CONFLICT (stream_key) DO NOTHING
                    """
                ),
                {
                    "sk": sk,
                    "tid": ctx.tenant_id,
                    "wid": workflow_id,
                    "dep": deployment_id,
                    "app": application_id,
                    "env": environment,
                },
            )
            row = conn.execute(
                text("SELECT * FROM workflow.event_streams WHERE stream_key = :sk"),
                {"sk": sk},
            ).mappings().one()
        return _to_event_stream(row)

    def read_domain_events(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str,
        deployment_id: str,
        application_id: str,
        environment: str,
        after_seq: int | None = None,
        limit: int = 100,
    ) -> tuple[list[WorkflowDomainEventRecord], int, bool, WorkflowEventStreamRecord]:
        """Read gap-free committed events strictly after `after_seq`.

        Raises EventCursorExpiredError when `after_seq` falls below retention floor (`min_available_seq - 1`).
        """
        sk = stream_key_for(
            tenant_id=ctx.tenant_id,
            workflow_id=workflow_id,
            deployment_id=deployment_id,
            application_id=application_id,
            environment=environment,
        )
        page_size = max(1, min(200, int(limit)))
        with self._db.tenant_transaction(ctx) as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO workflow.event_streams (
                        stream_key, tenant_id, workflow_id, deployment_id, application_id, environment, last_seq
                    )
                    VALUES (:sk, :tid, :wid, :dep, :app, :env, 0)
                    ON CONFLICT (stream_key) DO NOTHING
                    """
                ),
                {
                    "sk": sk,
                    "tid": ctx.tenant_id,
                    "wid": workflow_id,
                    "dep": deployment_id,
                    "app": application_id,
                    "env": environment,
                },
            )
            stream_row = conn.execute(
                text("SELECT * FROM workflow.event_streams WHERE stream_key = :sk"),
                {"sk": sk},
            ).mappings().one()
            stream = _to_event_stream(stream_row)
            if after_seq is not None and after_seq < (stream.min_available_seq - 1):
                raise EventCursorExpiredError(
                    f"Event cursor sequence {after_seq} has expired (min available: {stream.min_available_seq})",
                    stream_key=sk,
                    requested_seq=after_seq,
                    min_available_seq=stream.min_available_seq,
                    retention_days=stream.retention_days,
                )
            start_after = (stream.min_available_seq - 1) if after_seq is None else max(0, int(after_seq))
            rows = conn.execute(
                text(
                    """
                    SELECT * FROM workflow.domain_events
                    WHERE stream_key = :sk AND stream_seq > :after_seq AND stream_seq >= :min_seq
                    ORDER BY stream_seq ASC
                    LIMIT :lim
                    """
                ),
                {
                    "sk": sk,
                    "after_seq": start_after,
                    "min_seq": stream.min_available_seq,
                    "lim": page_size + 1,
                },
            ).mappings().all()
        has_more = len(rows) > page_size
        page = [_to_domain_event(r) for r in rows[:page_size]]
        next_seq = page[-1].stream_seq if page else start_after
        return page, next_seq, has_more, stream

    def advance_event_retention_floor(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str,
        deployment_id: str,
        application_id: str,
        environment: str,
        min_available_seq: int,
    ) -> WorkflowEventStreamRecord:
        """Advance retention floor and purge expired events (used by retention jobs & 410 tests)."""
        sk = stream_key_for(
            tenant_id=ctx.tenant_id,
            workflow_id=workflow_id,
            deployment_id=deployment_id,
            application_id=application_id,
            environment=environment,
        )
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    UPDATE workflow.event_streams
                    SET min_available_seq = GREATEST(min_available_seq, :floor), updated_at = now()
                    WHERE stream_key = :sk
                    RETURNING *
                    """
                ),
                {"sk": sk, "floor": max(1, int(min_available_seq))},
            ).mappings().first()
            if row is None:
                raise ResourceNotFoundError(f"Event stream '{sk}' not found")
            conn.execute(
                text("DELETE FROM workflow.domain_events WHERE stream_key = :sk AND stream_seq < :floor"),
                {"sk": sk, "floor": max(1, int(min_available_seq))},
            )
        return _to_event_stream(row)

    def read_reconcile_snapshot(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str,
        version_id: str,
        deployment_id: str,
        application_id: str,
        environment: str,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[int, list[WorkflowRunRecord], dict[str, list[WorkflowApprovalTaskRecord]], bool]:
        """Read a single-transaction consistent high-water mark + paginated runs & approval history."""
        sk = stream_key_for(
            tenant_id=ctx.tenant_id,
            workflow_id=workflow_id,
            deployment_id=deployment_id,
            application_id=application_id,
            environment=environment,
        )
        page_size = max(1, min(200, int(limit)))
        with self._db.tenant_transaction(ctx) as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO workflow.event_streams (
                        stream_key, tenant_id, workflow_id, deployment_id, application_id, environment, last_seq
                    )
                    VALUES (:sk, :tid, :wid, :dep, :app, :env, 0)
                    ON CONFLICT (stream_key) DO NOTHING
                    """
                ),
                {
                    "sk": sk,
                    "tid": ctx.tenant_id,
                    "wid": workflow_id,
                    "dep": deployment_id,
                    "app": application_id,
                    "env": environment,
                },
            )
            hwm = int(
                conn.execute(
                    text("SELECT last_seq FROM workflow.event_streams WHERE stream_key = :sk"),
                    {"sk": sk},
                ).scalar_one()
            )
            run_rows = conn.execute(
                text(
                    _VISIBLE_RUNS
                    + """
                    WHERE r.workflow_id = :wid
                      AND r.version_id = :vid
                      AND r.deployment_id = :dep
                      AND r.application_id = :app
                      AND r.environment = :env
                    ORDER BY r.created_at ASC, r.workflow_run_id ASC
                    LIMIT :lim OFFSET :off
                    """
                ),
                {
                    "wid": workflow_id,
                    "vid": version_id,
                    "dep": deployment_id,
                    "app": application_id,
                    "env": environment,
                    "lim": page_size + 1,
                    "off": max(0, int(offset)),
                },
            ).mappings().all()
            has_more = len(run_rows) > page_size
            runs = [_to_run(r) for r in run_rows[:page_size]]
            approvals_by_run: dict[str, list[WorkflowApprovalTaskRecord]] = {}
            if runs:
                run_ids = [r.workflow_run_id for r in runs]
                task_rows = conn.execute(
                    text(
                        """
                        SELECT * FROM workflow.approval_tasks
                        WHERE workflow_run_id = ANY(:rids)
                        ORDER BY created_at ASC, activation_seq ASC
                        """
                    ),
                    {"rids": run_ids},
                ).mappings().all()
                for tr in task_rows:
                    t = _to_approval_task(tr)
                    approvals_by_run.setdefault(t.workflow_run_id, []).append(t)
        return hwm, runs, approvals_by_run, has_more
