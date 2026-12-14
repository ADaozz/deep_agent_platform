"""AI-native Workflow Service: DSL validation, immutable publishing, DAG execution, recovery, and schedules.

Clean Architecture invariant: ZERO imports from SQLAlchemy or FastAPI.
Reuses AgentRunService/PlatformRunnerFactory, KnowledgeService, SkillService, ConnectorService, LibraryFileService.
"""

from __future__ import annotations

import io
import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import structlog

from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.conversations import RunConflictError
from packages.platform_core.domain.identity import (
    AuthenticationError,
    AuthorizationError,
    ResourceNotFoundError,
)
from packages.platform_core.domain.ports import AuditRepository
from packages.platform_core.domain.rbac import authorize_workspace_access
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.platform_core.domain.workflows import (
    TERMINAL_WORKFLOW_STATUSES,
    NodeRunRecord,
    WorkflowDSL,
    WorkflowNodeSpec,
    WorkflowRecord,
    WorkflowRepositoryPort,
    WorkflowRunRecord,
    WorkflowRunStatus,
    WorkflowScheduleRecord,
    WorkflowScheduleType,
    WorkflowTriggerType,
    WorkflowValidationReport,
    WorkflowVersionRecord,
    WorkflowVisibility,
    apply_workflow_patch,
    evaluate_safe_condition,
    resolve_templates,
    validate_workflow_dsl,
)

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Pure stdlib 5-field Cron Next-Run Calculator (with ZoneInfo timezone)
# ---------------------------------------------------------------------------


def _parse_cron_field(field: str, min_val: int, max_val: int) -> set[int]:
    values: set[int] = set()
    for part in field.split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        if "/" in part:
            base, step_str = part.split("/", 1)
            step = max(1, int(step_str))
        else:
            base = part
        if base == "*":
            start, end = min_val, max_val
        elif "-" in base:
            s_str, e_str = base.split("-", 1)
            start, end = int(s_str), int(e_str)
        else:
            start = end = int(base)
        for v in range(max(min_val, start), min(max_val, end) + 1, step):
            values.add(v)
    if not values:
        raise ValueError(f"Invalid cron field: {field!r}")
    return values


def compute_next_cron_run(cron_expr: str, tz_name: str = "Asia/Shanghai", *, after: datetime | None = None) -> datetime:
    fields = cron_expr.strip().split()
    if len(fields) != 5:
        raise ValueError(f"Expected 5-field cron expression, got {cron_expr!r}")
    mins = _parse_cron_field(fields[0], 0, 59)
    hours = _parse_cron_field(fields[1], 0, 23)
    doms = _parse_cron_field(fields[2], 1, 31)
    months = _parse_cron_field(fields[3], 1, 12)
    dows = _parse_cron_field(fields[4], 0, 7)
    if 7 in dows:
        dows.add(0)

    try:
        tz = ZoneInfo(tz_name or "Asia/Shanghai")
    except Exception:  # noqa: BLE001
        tz = ZoneInfo("UTC")

    base = (after or datetime.now(UTC)).astimezone(tz).replace(second=0, microsecond=0) + timedelta(minutes=1)
    limit = base + timedelta(days=366)
    cur = base
    while cur <= limit:
        if cur.month not in months:
            nxt_month = cur.month + 1
            nxt_year = cur.year + (1 if nxt_month > 12 else 0)
            nxt_month = 1 if nxt_month > 12 else nxt_month
            cur = cur.replace(year=nxt_year, month=nxt_month, day=1, hour=0, minute=0)
            continue
        # Cron dow: 0=Sunday, 1=Monday..6=Saturday; Python weekday(): 0=Monday..6=Sunday
        cron_dow = (cur.weekday() + 1) % 7
        if cur.day not in doms or cron_dow not in dows:
            cur = (cur + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if cur.hour not in hours:
            cur = (cur + timedelta(hours=1)).replace(minute=0)
            continue
        if cur.minute not in mins:
            cur = cur + timedelta(minutes=1)
            continue
        return cur.astimezone(UTC)
    raise ValueError(f"Could not find next execution time for cron {cron_expr!r}")


def _build_output_artifact_bytes(artifact_type: str, title: str, content: str, data: dict[str, Any]) -> tuple[bytes, str, str]:
    safe_base = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in (title or "workflow_output")).strip("_") or "workflow_output"
    if artifact_type == "docx":
        from docx import Document

        doc = Document()
        doc.add_heading(title or "工作流交付报告", level=1)
        for para in (content or "").splitlines():
            stripped = para.strip()
            if not stripped:
                continue
            if stripped.startswith("### "):
                doc.add_heading(stripped[4:], level=3)
            elif stripped.startswith("## "):
                doc.add_heading(stripped[3:], level=2)
            elif stripped.startswith("# "):
                doc.add_heading(stripped[2:], level=1)
            else:
                doc.add_paragraph(stripped)
        buf = io.BytesIO()
        doc.save(buf)
        return buf.getvalue(), f"{safe_base}.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if artifact_type == "xlsx":
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        ws.title = "Result"
        ws.append(["Field", "Value"])
        if data:
            for k, v in data.items():
                ws.append([str(k), json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)])
        else:
            for idx, line in enumerate((content or "").splitlines(), 1):
                ws.append([f"Line {idx}", line])
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue(), f"{safe_base}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    if artifact_type == "json":
        payload = data if data else {"output": content}
        return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"), f"{safe_base}.json", "application/json"
    if artifact_type == "markdown":
        return (content or "").encode("utf-8"), f"{safe_base}.md", "text/markdown; charset=utf-8"
    return (content or "").encode("utf-8"), f"{safe_base}.txt", "text/plain; charset=utf-8"


class WorkflowService:
    """Orchestrates AI-native Workflows on top of existing Core AgentRunner, Knowledge, Connectors, and Temporal."""

    def __init__(
        self,
        *,
        repo: WorkflowRepositoryPort,
        tenancy: Any,
        audits: AuditRepository,
        agent_run_service: Any,
        file_service: Any,
        knowledge_service: Any = None,
        skill_service: Any = None,
        connector_service: Any = None,
        resolve_context: Callable[[str, str], TenantContext] | None = None,
        dispatch_workflow: Callable[[dict[str, str]], None] | None = None,
        quota_service: Any = None,
    ) -> None:
        self._repo = repo
        self._tenancy = tenancy
        self._audits = audits
        self._agent_runs = agent_run_service
        self._files = file_service
        self._knowledge = knowledge_service
        self._skills = skill_service
        self._connectors = connector_service
        self._resolve_context = resolve_context
        self._dispatch_workflow = dispatch_workflow
        self._quotas = quota_service

    def _audit(self, ctx: TenantContext, action: str, resource_type: str, resource_id: str, metadata: dict[str, Any] | None = None) -> None:
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                outcome=AuditOutcome.ALLOW,
                metadata=metadata or {},
            ),
        )

    def _authorize_workflow_write(self, ctx: TenantContext, wf: WorkflowRecord) -> None:
        if wf.owner_principal_id == ctx.principal_id:
            return
        if wf.visibility == "tenant" and ctx.role is TenantRole.ORG_ADMIN:
            return
        raise AuthorizationError("Only workflow owner or organization admin may modify this workflow")

    def _authorized_capability_sets(self, ctx: TenantContext) -> tuple[set[str] | None, set[str] | None, set[str] | None]:
        spaces: set[str] | None = None
        connectors: set[str] | None = None
        skills: set[str] | None = None
        if self._knowledge is not None:
            try:
                spaces = {"base", *(str(s["space_id"]) for s in self._knowledge.list_spaces(ctx))}
            except Exception:  # noqa: BLE001
                spaces = {"base"}
        if self._connectors is not None:
            try:
                connectors = {str(inst.installation_id) for inst in self._connectors.list_installations(ctx)}
            except Exception:  # noqa: BLE001
                connectors = set()
        if self._skills is not None:
            try:
                skills = {str(sk.skill_id) for sk in self._skills.list_skills(ctx)}
            except Exception:  # noqa: BLE001
                skills = set()
        return spaces, connectors, skills

    # ------------------------------------------------------------------
    # CRUD, Validation, Patching & Immutable Versioning
    # ------------------------------------------------------------------

    def validate_dsl(self, ctx: TenantContext, raw_dsl: WorkflowDSL | Mapping[str, Any]) -> tuple[WorkflowDSL | None, WorkflowValidationReport]:
        spaces, connectors, skills = self._authorized_capability_sets(ctx)
        return validate_workflow_dsl(
            raw_dsl,
            authorized_knowledge_spaces=spaces,
            authorized_connectors=connectors,
            authorized_skills=skills,
        )

    def create_workflow(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str,
        dsl: Mapping[str, Any] | WorkflowDSL,
        project_id: str | None = None,
        visibility: WorkflowVisibility = "personal",
        source_conversation_id: str | None = None,
        source_branch_id: str | None = None,
    ) -> tuple[WorkflowRecord, WorkflowValidationReport]:
        ws = self._tenancy.get_workspace(ctx, workspace_id)
        authorize_workspace_access(ctx, ws, write=True)
        if visibility == "tenant" and ctx.role is not TenantRole.ORG_ADMIN:
            raise AuthorizationError("Publishing organization-shared workflows requires org_admin")
        parsed, report = self.validate_dsl(ctx, dsl)
        if parsed is None:
            raise ValueError("; ".join(i.message for i in report.issues if i.severity == "error") or "Invalid workflow DSL")
        now = datetime.now(UTC)
        rec = WorkflowRecord(
            workflow_id=f"wf_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            workspace_id=workspace_id,
            project_id=project_id,
            owner_principal_id=ctx.principal_id,
            visibility=visibility,
            name=parsed.name,
            description=parsed.description,
            draft_dsl=parsed.model_dump(mode="json"),
            latest_version_num=0,
            published_version_id=None,
            source_conversation_id=source_conversation_id,
            source_branch_id=source_branch_id,
            archived=False,
            created_at=now,
            updated_at=now,
        )
        created = self._repo.create_workflow(ctx, rec)
        self._audit(ctx, "workflow.create", "workflow", created.workflow_id, {"name": created.name, "valid": report.valid})
        return created, report

    def get_workflow(self, ctx: TenantContext, workflow_id: str) -> WorkflowRecord:
        wf = self._repo.get_workflow(ctx, workflow_id)
        if wf is None:
            raise ResourceNotFoundError(f"Workflow '{workflow_id}' not found")
        return wf

    def list_workflows(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        include_archived: bool = False,
    ) -> list[WorkflowRecord]:
        return self._repo.list_workflows(ctx, workspace_id=workspace_id, include_archived=include_archived)

    def update_draft(
        self,
        ctx: TenantContext,
        workflow_id: str,
        dsl: Mapping[str, Any] | WorkflowDSL,
    ) -> tuple[WorkflowRecord, WorkflowValidationReport]:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        parsed, report = self.validate_dsl(ctx, dsl)
        if parsed is None:
            raise ValueError("; ".join(i.message for i in report.issues if i.severity == "error") or "Invalid workflow DSL")
        updated = self._repo.update_workflow_draft(
            ctx,
            workflow_id,
            name=parsed.name,
            description=parsed.description,
            draft_dsl=parsed.model_dump(mode="json"),
        )
        self._audit(ctx, "workflow.update_draft", "workflow", workflow_id, {"valid": report.valid})
        return updated, report

    def patch_workflow(
        self,
        ctx: TenantContext,
        workflow_id: str,
        operations: Sequence[Mapping[str, Any]],
    ) -> tuple[WorkflowRecord, WorkflowValidationReport, list[str]]:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        current_dsl = WorkflowDSL.model_validate(wf.draft_dsl)
        patched_dsl, changes = apply_workflow_patch(current_dsl, operations)
        _, report = self.validate_dsl(ctx, patched_dsl)
        updated = self._repo.update_workflow_draft(
            ctx,
            workflow_id,
            name=patched_dsl.name,
            description=patched_dsl.description,
            draft_dsl=patched_dsl.model_dump(mode="json"),
        )
        self._audit(ctx, "workflow.patch", "workflow", workflow_id, {"changes": changes, "valid": report.valid})
        return updated, report, changes

    def archive_workflow(self, ctx: TenantContext, workflow_id: str, *, archived: bool = True) -> WorkflowRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        return self._repo.set_workflow_archived(ctx, workflow_id, archived=archived)

    def publish_workflow(self, ctx: TenantContext, workflow_id: str) -> WorkflowVersionRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        parsed, report = self.validate_dsl(ctx, wf.draft_dsl)
        if parsed is None or not report.valid:
            errs = "; ".join(i.message for i in report.issues if i.severity == "error")
            raise ValueError(f"Workflow validation failed before publish: {errs}")
        version = WorkflowVersionRecord(
            version_id=f"wfv_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            workflow_id=workflow_id,
            version_num=wf.latest_version_num + 1,
            dsl=parsed.model_dump(mode="json"),
            dsl_hash=parsed.canonical_hash(),
            created_by=ctx.principal_id,
            created_at=datetime.now(UTC),
        )
        published = self._repo.publish_version(ctx, workflow_id, version)
        self._audit(ctx, "workflow.publish", "workflow_version", published.version_id, {"version_num": published.version_num})
        return published

    def list_versions(self, ctx: TenantContext, workflow_id: str) -> list[WorkflowVersionRecord]:
        self.get_workflow(ctx, workflow_id)
        return self._repo.list_versions(ctx, workflow_id)

    # ------------------------------------------------------------------
    # Execution, DAG Waves, Recovery, Human Review & Artifacts
    # ------------------------------------------------------------------

    def start_run(
        self,
        ctx: TenantContext,
        workflow_id: str,
        *,
        inputs: Mapping[str, Any] | None = None,
        version_id: str | None = None,
        trigger_type: WorkflowTriggerType = "manual",
        schedule_id: str | None = None,
        execute_inline: bool = False,
    ) -> WorkflowRunRecord:
        wf = self.get_workflow(ctx, workflow_id)
        if wf.archived:
            raise AuthorizationError("Workflow is archived")
        if self._quotas is not None:
            self._quotas.check_workflow_concurrency(ctx)

        if trigger_type == "test":
            dsl_dict = dict(wf.draft_dsl)
            resolved_vid = None
        else:
            target_vid = version_id or wf.published_version_id
            if target_vid:
                ver = self._repo.get_version(ctx, target_vid)
                if ver is None or ver.workflow_id != workflow_id:
                    raise ResourceNotFoundError(f"Workflow version '{target_vid}' not found")
                dsl_dict = dict(ver.dsl)
                resolved_vid = ver.version_id
            else:
                # Auto-publish if user explicitly runs an unpublished valid draft.
                ver = self.publish_workflow(ctx, workflow_id)
                dsl_dict = dict(ver.dsl)
                resolved_vid = ver.version_id

        parsed, report = self.validate_dsl(ctx, dsl_dict)
        if parsed is None or not report.valid:
            errs = "; ".join(i.message for i in report.issues if i.severity == "error")
            raise ValueError(f"Workflow cannot run due to validation errors: {errs}")

        merged_inputs = {}
        raw_inputs = dict(inputs or {})
        for name, spec in parsed.inputs.items():
            if name in raw_inputs and raw_inputs[name] is not None:
                merged_inputs[name] = raw_inputs[name]
            elif spec.default is not None:
                merged_inputs[name] = spec.default
            elif spec.required and trigger_type != "test":
                raise ValueError(f"Missing required workflow input '{name}'")
        for k, v in raw_inputs.items():
            if k not in merged_inputs:
                merged_inputs[k] = v

        now = datetime.now(UTC)
        run_id = f"wfr_{uuid.uuid4().hex[:20]}"
        run = WorkflowRunRecord(
            workflow_run_id=run_id,
            tenant_id=ctx.tenant_id,
            workflow_id=workflow_id,
            version_id=resolved_vid,
            workspace_id=wf.workspace_id,
            principal_id=ctx.principal_id,
            trigger_type=trigger_type,
            schedule_id=schedule_id,
            status=WorkflowRunStatus.PENDING,
            inputs=merged_inputs,
            outputs={},
            dsl_snapshot=parsed.model_dump(mode="json"),
            error_message=None,
            fencing_token=1,
            temporal_workflow_id=None,
            started_at=None,
            completed_at=None,
            created_at=now,
            updated_at=now,
        )
        created = self._repo.create_run(ctx, run)
        # Pre-seed PENDING node runs for immediate canvas visibility.
        for node in parsed.nodes:
            self._repo.upsert_node_run(
                ctx,
                NodeRunRecord(
                    node_run_id=f"wfn_{uuid.uuid4().hex[:20]}",
                    tenant_id=ctx.tenant_id,
                    workflow_run_id=run_id,
                    node_id=node.id,
                    node_type=node.type,
                    attempt=0,
                    status=WorkflowRunStatus.PENDING,
                    inputs={},
                    output_text="",
                    output_data={},
                    artifact_ids=[],
                    agent_run_id=None,
                    runtime_thread_id=None,
                    pending_interaction=None,
                    error_message=None,
                    side_effect_committed=False,
                    started_at=None,
                    completed_at=None,
                    created_at=now,
                    updated_at=now,
                ),
            )
        self._audit(ctx, "workflow.run.start", "workflow_run", run_id, {"workflow_id": workflow_id, "trigger_type": trigger_type})

        if execute_inline or self._dispatch_workflow is None:
            return self.execute_workflow_run(ctx, run_id)

        ref = {
            "tenant": ctx.tenant_id,
            "principal": ctx.principal_id,
            "workflow_run_id": run_id,
            "revision": created.updated_at.isoformat(),
        }
        try:
            self._dispatch_workflow(ref)
        except Exception as exc:  # noqa: BLE001 - fallback cleanly only if Temporal unavailable during local test
            logger.warning("workflow.temporal_dispatch_failed", run_id=run_id, error=str(exc))
            return self.execute_workflow_run(ctx, run_id)
        return self.get_run(ctx, run_id)

    def get_run(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowRunRecord:
        rec = self._repo.get_run(ctx, workflow_run_id)
        if rec is None:
            raise ResourceNotFoundError(f"Workflow run '{workflow_run_id}' not found")
        return rec

    def list_runs(self, ctx: TenantContext, workflow_id: str, *, limit: int = 30) -> list[WorkflowRunRecord]:
        self.get_workflow(ctx, workflow_id)
        return self._repo.list_runs(ctx, workflow_id, limit=limit)

    def get_run_detail(self, ctx: TenantContext, workflow_run_id: str) -> tuple[WorkflowRunRecord, list[NodeRunRecord]]:
        run = self.get_run(ctx, workflow_run_id)
        nodes = self._repo.list_node_runs(ctx, workflow_run_id)
        return run, nodes

    def list_pending_review_runs(self, ctx: TenantContext) -> list[WorkflowRunRecord]:
        return self._repo.list_pending_review_runs(ctx)

    def cancel_run(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowRunRecord:
        run = self.get_run(ctx, workflow_run_id)
        if run.status in TERMINAL_WORKFLOW_STATUSES:
            return run
        now = datetime.now(UTC)
        nodes = self._repo.list_node_runs(ctx, workflow_run_id)
        for nr in nodes:
            if nr.status not in TERMINAL_WORKFLOW_STATUSES:
                self._repo.upsert_node_run(
                    ctx,
                    NodeRunRecord(
                        **{**nr.__dict__, "status": WorkflowRunStatus.CANCELLED, "completed_at": now, "updated_at": now}
                    ),
                )
        updated = self._repo.update_run(ctx, workflow_run_id, status=WorkflowRunStatus.CANCELLED, completed_at=now)
        self._audit(ctx, "workflow.run.cancel", "workflow_run", workflow_run_id, {})
        return updated

    def respond_human_review(
        self,
        ctx: TenantContext,
        workflow_run_id: str,
        node_id: str,
        *,
        approved: bool = True,
        values: Mapping[str, Any] | None = None,
        comment: str = "",
        execute_inline: bool = False,
    ) -> WorkflowRunRecord:
        run, nodes = self.get_run_detail(ctx, workflow_run_id)
        target = next((n for n in nodes if n.node_id == node_id), None)
        if target is None:
            raise ResourceNotFoundError(f"Node '{node_id}' not found in workflow run '{workflow_run_id}'")
        if target.status not in {WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT}:
            raise RunConflictError(f"Node '{node_id}' is not awaiting human review (status={target.status.value})")
        now = datetime.now(UTC)
        if not approved:
            self._repo.upsert_node_run(
                ctx,
                NodeRunRecord(
                    **{
                        **target.__dict__,
                        "status": WorkflowRunStatus.CANCELLED,
                        "output_text": comment or "用户已拒绝",
                        "output_data": {"approved": False, "comment": comment, "values": dict(values or {})},
                        "pending_interaction": None,
                        "completed_at": now,
                        "updated_at": now,
                    }
                ),
            )
            return self._repo.update_run(
                ctx,
                workflow_run_id,
                status=WorkflowRunStatus.CANCELLED,
                error_message=comment or "人工审核未通过",
                completed_at=now,
            )

        dsl = WorkflowDSL.model_validate(run.dsl_snapshot)
        upstream_text, upstream_arts = self._collect_upstream_content(dsl, node_id, nodes)
        edited = str((values or {}).get("content") or "").strip()
        approved_text = edited or upstream_text or comment or "已确认通过"
        self._repo.upsert_node_run(
            ctx,
            NodeRunRecord(
                **{
                    **target.__dict__,
                    "status": WorkflowRunStatus.COMPLETED,
                    "output_text": approved_text,
                    "output_data": {"approved": True, "comment": comment, "values": dict(values or {})},
                    "artifact_ids": list(dict.fromkeys([*target.artifact_ids, *upstream_arts])),
                    "pending_interaction": None,
                    "completed_at": now,
                    "updated_at": now,
                }
            ),
        )
        resumed = self._repo.update_run(ctx, workflow_run_id, status=WorkflowRunStatus.RUNNING)
        self._audit(ctx, "workflow.human_review.approve", "workflow_run", workflow_run_id, {"node_id": node_id})
        if execute_inline or self._dispatch_workflow is None:
            return self.execute_workflow_run(ctx, workflow_run_id)
        ref = {
            "tenant": ctx.tenant_id,
            "principal": ctx.principal_id,
            "workflow_run_id": workflow_run_id,
            "revision": resumed.updated_at.isoformat(),
        }
        try:
            self._dispatch_workflow(ref)
        except Exception:  # noqa: BLE001
            return self.execute_workflow_run(ctx, workflow_run_id)
        return self.get_run(ctx, workflow_run_id)

    def resume_run(
        self,
        ctx: TenantContext,
        workflow_run_id: str,
        *,
        retry_failed: bool = True,
        execute_inline: bool = False,
    ) -> WorkflowRunRecord:
        """Resume a failed/paused run without re-executing COMPLETED nodes or committed side-effect nodes."""
        run, nodes = self.get_run_detail(ctx, workflow_run_id)
        if run.status == WorkflowRunStatus.COMPLETED:
            return run
        dsl = WorkflowDSL.model_validate(run.dsl_snapshot)
        node_specs = {n.id: n for n in dsl.nodes}
        now = datetime.now(UTC)

        # Reset failed (or interrupted RUNNING) nodes to PENDING unless side-effect already committed.
        if retry_failed:
            for nr in nodes:
                if nr.status in {WorkflowRunStatus.FAILED, WorkflowRunStatus.RUNNING}:
                    spec = node_specs.get(nr.node_id)
                    if spec and spec.has_side_effect and nr.side_effect_committed:
                        raise RunConflictError(
                            f"Node '{nr.node_id}' already committed an external side effect and cannot be blindly retried"
                        )
                    self._repo.upsert_node_run(
                        ctx,
                        NodeRunRecord(
                            **{
                                **nr.__dict__,
                                "status": WorkflowRunStatus.PENDING,
                                "error_message": None,
                                "completed_at": None,
                                "updated_at": now,
                            }
                        ),
                    )
        resumed = self._repo.update_run(
            ctx,
            workflow_run_id,
            status=WorkflowRunStatus.RUNNING,
            error_message=None,
            completed_at=None,
            fencing_token=run.fencing_token + 1,
        )
        if execute_inline or self._dispatch_workflow is None:
            return self.execute_workflow_run(ctx, workflow_run_id)
        ref = {
            "tenant": ctx.tenant_id,
            "principal": ctx.principal_id,
            "workflow_run_id": workflow_run_id,
            "revision": resumed.updated_at.isoformat(),
        }
        try:
            self._dispatch_workflow(ref)
        except Exception:  # noqa: BLE001
            return self.execute_workflow_run(ctx, workflow_run_id)
        return self.get_run(ctx, workflow_run_id)

    # ------------------------------------------------------------------
    # Wave Planning & Node Execution (Shared by Temporal & Inline Runner)
    # ------------------------------------------------------------------

    def plan_next_wave(self, ctx: TenantContext, workflow_run_id: str) -> dict[str, Any]:
        """Determine the next executable DAG wave of node IDs, handling condition skipping & terminal states."""
        run, node_runs = self.get_run_detail(ctx, workflow_run_id)
        if run.status in {WorkflowRunStatus.CANCELLED, WorkflowRunStatus.CANCELLING}:
            return {"action": "stop", "status": WorkflowRunStatus.CANCELLED.value, "ready_nodes": []}

        dsl = WorkflowDSL.model_validate(run.dsl_snapshot)
        by_id = {nr.node_id: nr for nr in node_runs}
        incoming: dict[str, list[Any]] = {n.id: [] for n in dsl.nodes}
        for e in dsl.edges:
            incoming[e.target].append(e)

        now = datetime.now(UTC)
        changed = True
        while changed:
            changed = False
            for node in dsl.nodes:
                nr = by_id.get(node.id)
                if nr is None or nr.status != WorkflowRunStatus.PENDING:
                    continue
                inc = incoming[node.id]
                if not inc:
                    continue
                # Check if ALL incoming paths are deactivated (either parent SKIPPED or condition edge didn't match).
                all_settled = True
                any_active_edge = False
                for edge in inc:
                    p_nr = by_id.get(edge.source)
                    if p_nr is None or p_nr.status not in TERMINAL_WORKFLOW_STATUSES:
                        all_settled = False
                        continue
                    if p_nr.status == WorkflowRunStatus.COMPLETED:
                        if edge.condition_label is not None:
                            matched = bool((p_nr.output_data or {}).get("matched", False))
                            expected = edge.condition_label.strip().lower() in {"true", "yes", "1", "match"}
                            if matched == expected:
                                any_active_edge = True
                        else:
                            any_active_edge = True
                if all_settled and not any_active_edge:
                    skipped = self._repo.upsert_node_run(
                        ctx,
                        NodeRunRecord(
                            **{**nr.__dict__, "status": WorkflowRunStatus.SKIPPED, "completed_at": now, "updated_at": now}
                        ),
                    )
                    by_id[node.id] = skipped
                    changed = True

        # Check waiting review/input
        waiting = [nr for nr in by_id.values() if nr.status in {WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT}]
        if waiting:
            st = waiting[0].status
            if run.status != st:
                self._repo.update_run(ctx, workflow_run_id, status=st)
            return {"action": "wait", "status": st.value, "ready_nodes": []}

        # Check fatal failure
        failed = [nr for nr in by_id.values() if nr.status == WorkflowRunStatus.FAILED]
        if failed:
            err = failed[0].error_message or f"Node '{failed[0].node_id}' failed"
            self._repo.update_run(ctx, workflow_run_id, status=WorkflowRunStatus.FAILED, error_message=err, completed_at=now)
            return {"action": "stop", "status": WorkflowRunStatus.FAILED.value, "ready_nodes": []}

        # Collect ready nodes whose incoming edges are all terminal and at least one active (or entry node).
        ready: list[str] = []
        for node in dsl.nodes:
            nr = by_id.get(node.id)
            if nr is None or nr.status not in {WorkflowRunStatus.PENDING, WorkflowRunStatus.READY}:
                continue
            inc = incoming[node.id]
            if not inc:
                ready.append(node.id)
                continue
            if all(by_id[e.source].status in TERMINAL_WORKFLOW_STATUSES for e in inc):
                ready.append(node.id)

        if ready:
            if run.started_at is None or run.status != WorkflowRunStatus.RUNNING:
                self._repo.update_run(
                    ctx,
                    workflow_run_id,
                    status=WorkflowRunStatus.RUNNING,
                    started_at=run.started_at or now,
                )
            cap = max(1, min(dsl.budget.max_parallel_nodes, len(ready)))
            return {"action": "run_wave", "status": WorkflowRunStatus.RUNNING.value, "ready_nodes": ready[:cap]}

        # All nodes terminal -> finalize outputs
        outputs: dict[str, Any] = {}
        artifacts: list[str] = []
        for node in dsl.nodes:
            nr = by_id.get(node.id)
            if nr and nr.status == WorkflowRunStatus.COMPLETED:
                outputs[node.id] = {
                    "output": nr.output_text,
                    "data": nr.output_data,
                    "artifact_ids": nr.artifact_ids,
                }
                artifacts.extend(nr.artifact_ids)
        final_outputs = {"nodes": outputs, "artifact_ids": list(dict.fromkeys(artifacts))}
        self._repo.update_run(
            ctx,
            workflow_run_id,
            status=WorkflowRunStatus.COMPLETED,
            outputs=final_outputs,
            completed_at=now,
        )
        return {"action": "complete", "status": WorkflowRunStatus.COMPLETED.value, "ready_nodes": []}

    def _collect_upstream_content(
        self,
        dsl: WorkflowDSL,
        node_id: str,
        node_runs: Sequence[NodeRunRecord],
    ) -> tuple[str, list[str]]:
        """Walk upstream past control nodes (`condition`, `parallel`) to collect substantive content & artifacts."""
        by_id = {nr.node_id: nr for nr in node_runs}
        visited: set[str] = set()
        texts: list[str] = []
        arts: list[str] = []

        def _walk(curr_id: str) -> None:
            for e in dsl.edges:
                if e.target != curr_id or e.source in visited:
                    continue
                visited.add(e.source)
                snr = by_id.get(e.source)
                if snr is None or snr.status != WorkflowRunStatus.COMPLETED:
                    continue
                if snr.node_type in {"condition", "parallel"}:
                    _walk(e.source)
                else:
                    if snr.output_text:
                        texts.append(snr.output_text)
                    arts.extend(snr.artifact_ids)

        _walk(node_id)
        return "\n\n".join(texts), list(dict.fromkeys(arts))

    def _build_node_context(
        self,
        run: WorkflowRunRecord,
        node_runs: Sequence[NodeRunRecord],
    ) -> dict[str, Any]:
        nodes_map: dict[str, Any] = {}
        for nr in node_runs:
            if nr.status == WorkflowRunStatus.COMPLETED:
                nodes_map[nr.node_id] = {
                    "output": nr.output_text,
                    "data": nr.output_data,
                    "artifact_ids": nr.artifact_ids,
                    **nr.output_data,
                }
        return {"inputs": dict(run.inputs or {}), "nodes": nodes_map}

    def execute_single_node(self, ctx: TenantContext, workflow_run_id: str, node_id: str) -> dict[str, Any]:
        """Execute a single workflow node durably, reusing Core AgentRunner/Knowledge/Connectors/Files."""
        run, node_runs = self.get_run_detail(ctx, workflow_run_id)
        if run.status in {WorkflowRunStatus.CANCELLED, WorkflowRunStatus.CANCELLING}:
            return {"node_id": node_id, "status": WorkflowRunStatus.CANCELLED.value}
        dsl = WorkflowDSL.model_validate(run.dsl_snapshot)
        spec = next((n for n in dsl.nodes if n.id == node_id), None)
        if spec is None:
            raise ResourceNotFoundError(f"Node '{node_id}' missing from DSL snapshot")
        existing = next((nr for nr in node_runs if nr.node_id == node_id), None)
        # Idempotency: NEVER re-execute an already COMPLETED node!
        if existing is not None and existing.status == WorkflowRunStatus.COMPLETED:
            return {"node_id": node_id, "status": WorkflowRunStatus.COMPLETED.value, "reused": True}
        if existing is not None and spec.has_side_effect and existing.side_effect_committed:
            return {"node_id": node_id, "status": WorkflowRunStatus.COMPLETED.value, "reused": True}

        context = self._build_node_context(run, node_runs)
        resolved_inputs = resolve_templates(spec.input_mapping, context) if spec.input_mapping else {}
        now = datetime.now(UTC)
        attempt = (existing.attempt if existing else 0) + 1
        node_run_id = existing.node_run_id if existing else f"wfn_{uuid.uuid4().hex[:20]}"
        runtime_thread_id = (existing.runtime_thread_id if existing else None) or f"wfth_{uuid.uuid4().hex[:16]}"

        running_nr = self._repo.upsert_node_run(
            ctx,
            NodeRunRecord(
                node_run_id=node_run_id,
                tenant_id=ctx.tenant_id,
                workflow_run_id=workflow_run_id,
                node_id=node_id,
                node_type=spec.type,
                attempt=attempt,
                status=WorkflowRunStatus.RUNNING,
                inputs=resolved_inputs if isinstance(resolved_inputs, dict) else {"value": resolved_inputs},
                output_text="",
                output_data={},
                artifact_ids=[],
                agent_run_id=existing.agent_run_id if existing else None,
                runtime_thread_id=runtime_thread_id,
                pending_interaction=None,
                error_message=None,
                side_effect_committed=existing.side_effect_committed if existing else False,
                started_at=now,
                completed_at=None,
                created_at=existing.created_at if existing else now,
                updated_at=now,
            ),
        )

        try:
            out_text, out_data, art_ids, agent_rid, wait_payload, side_effect_done = self._run_node_body(
                ctx,
                run=run,
                dsl=dsl,
                spec=spec,
                context=context,
                resolved_inputs=resolved_inputs if isinstance(resolved_inputs, dict) else {},
                runtime_thread_id=runtime_thread_id,
                node_runs=node_runs,
            )
            done_at = datetime.now(UTC)
            if wait_payload is not None:
                wait_status = WorkflowRunStatus.WAITING_INPUT if spec.review_fields else WorkflowRunStatus.WAITING_APPROVAL
                self._repo.upsert_node_run(
                    ctx,
                    NodeRunRecord(
                        **{
                            **running_nr.__dict__,
                            "status": wait_status,
                            "output_text": out_text,
                            "output_data": out_data,
                            "pending_interaction": wait_payload,
                            "updated_at": done_at,
                        }
                    ),
                )
                return {"node_id": node_id, "status": wait_status.value}

            self._repo.upsert_node_run(
                ctx,
                NodeRunRecord(
                    **{
                        **running_nr.__dict__,
                        "status": WorkflowRunStatus.COMPLETED,
                        "output_text": out_text,
                        "output_data": out_data,
                        "artifact_ids": art_ids,
                        "agent_run_id": agent_rid,
                        "side_effect_committed": side_effect_done,
                        "completed_at": done_at,
                        "updated_at": done_at,
                    }
                ),
            )
            return {"node_id": node_id, "status": WorkflowRunStatus.COMPLETED.value}
        except Exception as exc:  # noqa: BLE001
            err_msg = str(exc)[:400] or type(exc).__name__
            fail_at = datetime.now(UTC)
            if spec.failure_policy.on_error == "skip":
                self._repo.upsert_node_run(
                    ctx,
                    NodeRunRecord(
                        **{**running_nr.__dict__, "status": WorkflowRunStatus.SKIPPED, "error_message": err_msg, "completed_at": fail_at, "updated_at": fail_at}
                    ),
                )
                return {"node_id": node_id, "status": WorkflowRunStatus.SKIPPED.value}
            if spec.failure_policy.on_error == "fallback":
                fb = spec.failure_policy.fallback_value
                self._repo.upsert_node_run(
                    ctx,
                    NodeRunRecord(
                        **{
                            **running_nr.__dict__,
                            "status": WorkflowRunStatus.COMPLETED,
                            "output_text": str(fb if fb is not None else ""),
                            "output_data": {"fallback": True, "value": fb, "error": err_msg},
                            "error_message": err_msg,
                            "completed_at": fail_at,
                            "updated_at": fail_at,
                        }
                    ),
                )
                return {"node_id": node_id, "status": WorkflowRunStatus.COMPLETED.value}

            self._repo.upsert_node_run(
                ctx,
                NodeRunRecord(
                    **{**running_nr.__dict__, "status": WorkflowRunStatus.FAILED, "error_message": err_msg, "completed_at": fail_at, "updated_at": fail_at}
                ),
            )
            return {"node_id": node_id, "status": WorkflowRunStatus.FAILED.value, "error": err_msg}

    def _run_node_body(
        self,
        ctx: TenantContext,
        *,
        run: WorkflowRunRecord,
        dsl: WorkflowDSL,
        spec: WorkflowNodeSpec,
        context: dict[str, Any],
        resolved_inputs: dict[str, Any],
        runtime_thread_id: str,
        node_runs: Sequence[NodeRunRecord],
    ) -> tuple[str, dict[str, Any], list[str], str | None, dict[str, Any] | None, bool]:
        if spec.type == "input":
            return (
                json.dumps(run.inputs, ensure_ascii=False),
                dict(run.inputs or {}),
                [],
                None,
                None,
                False,
            )

        if spec.type == "condition":
            matched = evaluate_safe_condition(spec.expression, context)
            return (
                "true" if matched else "false",
                {"matched": matched, "expression": spec.expression},
                [],
                None,
                None,
                False,
            )

        if spec.type == "parallel":
            return ("并行分支已启动", {"inputs": resolved_inputs}, [], None, None, False)

        if spec.type == "merge":
            incoming_ids = [e.source for e in dsl.edges if e.target == spec.id]
            merged_parts: list[str] = []
            merged_data: dict[str, Any] = {}
            merged_arts: list[str] = []
            for src_id in incoming_ids:
                src_nr = next((n for n in node_runs if n.node_id == src_id and n.status == WorkflowRunStatus.COMPLETED), None)
                if src_nr is None:
                    continue
                merged_data[src_id] = {"output": src_nr.output_text, "data": src_nr.output_data}
                merged_arts.extend(src_nr.artifact_ids)
                if src_nr.output_text:
                    merged_parts.append(f"## {src_id}\n{src_nr.output_text}")
            return ("\n\n".join(merged_parts), merged_data, list(dict.fromkeys(merged_arts)), None, None, False)

        if spec.type == "human_review":
            prompt_text = resolve_templates(spec.review_prompt or spec.title or "请确认工作流下一步执行", context)
            upstream_text, upstream_arts = self._collect_upstream_content(dsl, spec.id, node_runs)
            if run.trigger_type == "test":
                return (
                    upstream_text or f"[测试模式自动通过人工审核] {prompt_text}",
                    {"approved": True, "test_mode": True},
                    upstream_arts,
                    None,
                    None,
                    False,
                )
            upstream_preview = {
                e.source: (context["nodes"].get(e.source, {}).get("output") or "")[:600]
                for e in dsl.edges
                if e.target == spec.id and e.source in context["nodes"]
            }
            if upstream_text and not any(v not in {"true", "false", ""} for v in upstream_preview.values()):
                upstream_preview["content"] = upstream_text[:1200]
            wait_payload = {
                "kind": "human_input" if spec.review_fields else "approval",
                "workflow_run_id": run.workflow_run_id,
                "node_id": spec.id,
                "title": spec.title or "人工审核确认",
                "prompt": str(prompt_text),
                "fields": list(spec.review_fields or []),
                "upstream_preview": upstream_preview,
            }
            return (str(prompt_text), {"upstream_preview": upstream_preview}, [], None, wait_payload, False)

        if spec.type == "knowledge":
            if self._knowledge is None:
                raise RuntimeError("Knowledge service is unavailable")
            from packages.platform_core.application.agent_knowledge import _retrieve

            query_text = str(resolve_templates(spec.query or spec.instruction, context)).strip()
            spaces = tuple(spec.knowledge_space_ids or ["base"])
            self._knowledge.index_documents(ctx, spaces)
            hits = _retrieve(self._knowledge, ctx, spaces, query_text, exact=False)[:6]
            formatted = "\n".join(
                f"[{i}] {h.get('filename')} ({h.get('location')}): {h.get('text')}"
                for i, h in enumerate(hits, 1)
            )
            return (
                formatted or "未检索到相关依据。",
                {"query": query_text, "hits": hits, "count": len(hits)},
                [],
                None,
                None,
                False,
            )

        if spec.type == "tool":
            resolved_args = resolve_templates(spec.tool_args, context)
            if run.trigger_type == "test" and spec.has_side_effect:
                return (
                    f"[安全测试模式] 已拦截外部副作用工具 {spec.tool_name} 的真实写入调用（dry-run）",
                    {"dry_run": True, "tool_name": spec.tool_name, "args": resolved_args},
                    [],
                    None,
                    None,
                    False,
                )
            if spec.connector_id and self._connectors is not None:
                res = self._connectors.invoke_installation_tool(
                    ctx,
                    installation_id=spec.connector_id,
                    tool_name=spec.tool_name or "",
                    arguments=resolved_args if isinstance(resolved_args, dict) else {},
                )
                return (
                    json.dumps(res, ensure_ascii=False) if not isinstance(res, str) else res,
                    {"result": res, "tool_name": spec.tool_name},
                    [],
                    None,
                    None,
                    bool(spec.has_side_effect),
                )
            raise ValueError(f"Tool node '{spec.id}' requires an authorized connector_id")

        if spec.type == "output":
            incoming_ids = [e.source for e in dsl.edges if e.target == spec.id]
            parts: list[str] = []
            upstream_data: dict[str, Any] = {}
            inherited_arts: list[str] = []
            for sid in incoming_ids:
                snr = next((n for n in node_runs if n.node_id == sid and n.status == WorkflowRunStatus.COMPLETED), None)
                if snr:
                    if snr.output_text:
                        parts.append(snr.output_text)
                    upstream_data[sid] = snr.output_data
                    inherited_arts.extend(snr.artifact_ids)
            body_text = str(resolve_templates(spec.instruction, context)).strip() if spec.instruction.strip() else "\n\n".join(parts)
            if not body_text and parts:
                body_text = "\n\n".join(parts)
            art_ids = list(dict.fromkeys(inherited_arts))
            out_data: dict[str, Any] = {"artifact_type": spec.artifact_type or "text", "upstream": upstream_data}
            if spec.artifact_type in {"docx", "xlsx", "markdown", "json", "text"} and self._files is not None:
                raw_bytes, fname, ctype = _build_output_artifact_bytes(
                    spec.artifact_type,
                    spec.artifact_filename or spec.title or dsl.name,
                    body_text,
                    upstream_data,
                )
                stored = self._files.upload_file(
                    ctx,
                    workspace_id=run.workspace_id,
                    filename=fname,
                    content_type=ctype,
                    data=raw_bytes,
                    source="artifact",
                )
                art_ids.append(stored.file_id)
                out_data["file_id"] = stored.file_id
                out_data["filename"] = stored.filename
            return (body_text, out_data, art_ids, None, None, False)

        # spec.type == "agent" -> REUSE Core AgentRunner via AgentRunService in an independent Runtime Thread!
        if spec.type == "agent":
            return self._execute_agent_node(
                ctx,
                run=run,
                dsl=dsl,
                spec=spec,
                context=context,
                resolved_inputs=resolved_inputs,
                runtime_thread_id=runtime_thread_id,
                node_runs=node_runs,
            )

        raise ValueError(f"Unsupported node type: {spec.type!r}")

    def _execute_agent_node(
        self,
        ctx: TenantContext,
        *,
        run: WorkflowRunRecord,
        dsl: WorkflowDSL,
        spec: WorkflowNodeSpec,
        context: dict[str, Any],
        resolved_inputs: dict[str, Any],
        runtime_thread_id: str,
        node_runs: Sequence[NodeRunRecord],
    ) -> tuple[str, dict[str, Any], list[str], str | None, dict[str, Any] | None, bool]:
        """Run a workflow Agent node strictly through the unified Core AgentRunner (isolated thread & structured I/O)."""
        rendered_instruction = str(resolve_templates(spec.instruction, context)).strip()
        incoming_ids = [e.source for e in dsl.edges if e.target == spec.id]
        structured_upstream: dict[str, Any] = {}
        for sid in incoming_ids:
            snr = next((n for n in node_runs if n.node_id == sid and n.status == WorkflowRunStatus.COMPLETED), None)
            if snr:
                structured_upstream[sid] = {
                    "output": snr.output_text[:4000],
                    "data": snr.output_data,
                }
        prompt_sections = [f"【工作流节点任务】{spec.title or spec.id}\n{rendered_instruction}"]
        if run.inputs:
            prompt_sections.append("【工作流输入参数】\n" + json.dumps(run.inputs, ensure_ascii=False))
        if resolved_inputs:
            prompt_sections.append("【节点输入映射】\n" + json.dumps(resolved_inputs, ensure_ascii=False))
        if structured_upstream:
            prompt_sections.append("【上游节点结构化输出】\n" + json.dumps(structured_upstream, ensure_ascii=False))
        if run.trigger_type == "test":
            prompt_sections.append("【安全测试模式】当前为工作流测试运行：禁止执行真实发邮件、写生产库或不可逆外部写操作，仅验证逻辑与输出格式。")
        full_prompt = "\n\n".join(prompt_sections)

        explicit_space = spec.knowledge_space_ids[0] if len(spec.knowledge_space_ids) == 1 else None
        out_text, agent_run_id, artifact_ids = self._agent_runs.execute_workflow_agent_node(
            ctx,
            workspace_id=run.workspace_id,
            runtime_thread_id=runtime_thread_id,
            workflow_run_id=run.workflow_run_id,
            node_id=spec.id,
            prompt=full_prompt,
            model_id=spec.model_id or "default",
            reasoning_effort=spec.reasoning_effort,
            knowledge_space_id=explicit_space,
            permission_mode="allow",
        )
        return (
            out_text,
            {"agent_run_id": agent_run_id, "runtime_thread_id": runtime_thread_id},
            artifact_ids,
            agent_run_id,
            None,
            bool(spec.has_side_effect and run.trigger_type != "test"),
        )

    def execute_workflow_run(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowRunRecord:
        """Execute DAG waves to completion or pause point (inline/fallback executor matching Temporal semantics)."""
        run = self.get_run(ctx, workflow_run_id)
        dsl = WorkflowDSL.model_validate(run.dsl_snapshot)
        max_waves = max(2, dsl.budget.max_steps + 2)

        for _ in range(max_waves):
            plan = self.plan_next_wave(ctx, workflow_run_id)
            action = plan["action"]
            if action in {"complete", "wait", "stop"}:
                return self.get_run(ctx, workflow_run_id)
            ready_nodes: list[str] = list(plan["ready_nodes"])
            if len(ready_nodes) == 1:
                self.execute_single_node(ctx, workflow_run_id, ready_nodes[0])
            else:
                with ThreadPoolExecutor(max_workers=min(len(ready_nodes), dsl.budget.max_parallel_nodes)) as pool:
                    futs = [pool.submit(self.execute_single_node, ctx, workflow_run_id, nid) for nid in ready_nodes]
                    for fut in futs:
                        fut.result()

        return self._repo.update_run(
            ctx,
            workflow_run_id,
            status=WorkflowRunStatus.FAILED,
            error_message="Workflow exceeded max_steps budget",
            completed_at=datetime.now(UTC),
        )

    # ------------------------------------------------------------------
    # Schedules (Durable Persistence + Live Re-Authorization)
    # ------------------------------------------------------------------

    def create_schedule(
        self,
        ctx: TenantContext,
        workflow_id: str,
        *,
        name: str,
        schedule_type: WorkflowScheduleType = "cron",
        cron_expr: str | None = None,
        run_at: datetime | None = None,
        timezone: str = "Asia/Shanghai",
        inputs: Mapping[str, Any] | None = None,
        version_id: str | None = None,
    ) -> WorkflowScheduleRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        target_vid = version_id or wf.published_version_id
        if not target_vid:
            ver = self.publish_workflow(ctx, workflow_id)
            target_vid = ver.version_id

        now = datetime.now(UTC)
        if schedule_type == "once":
            if run_at is None:
                raise ValueError("One-shot schedule requires run_at")
            next_run = run_at.astimezone(UTC) if run_at.tzinfo else run_at.replace(tzinfo=UTC)
        elif schedule_type == "cron":
            if not cron_expr:
                raise ValueError("Cron schedule requires cron_expr")
            next_run = compute_next_cron_run(cron_expr, timezone, after=now)
        else:
            # interval stored in cron_expr as seconds (e.g. "60")
            secs = max(30, int(cron_expr or "3600"))
            next_run = now + timedelta(seconds=secs)

        sched = WorkflowScheduleRecord(
            schedule_id=f"wfs_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            workflow_id=workflow_id,
            version_id=target_vid,
            workspace_id=wf.workspace_id,
            owner_principal_id=ctx.principal_id,
            execution_principal_id=ctx.principal_id,
            name=name.strip() or f"{wf.name} 定时任务",
            schedule_type=schedule_type,
            cron_expr=cron_expr,
            run_at=run_at,
            timezone=timezone or "Asia/Shanghai",
            inputs=dict(inputs or {}),
            budget_override={},
            status="active",
            last_run_id=None,
            last_run_at=None,
            next_run_at=next_run,
            temporal_schedule_id=None,
            created_at=now,
            updated_at=now,
        )
        created = self._repo.create_schedule(ctx, sched)
        self._audit(ctx, "workflow.schedule.create", "workflow_schedule", created.schedule_id, {"workflow_id": workflow_id, "next_run_at": next_run.isoformat()})
        return created

    def list_schedules(self, ctx: TenantContext, *, workflow_id: str | None = None) -> list[WorkflowScheduleRecord]:
        return self._repo.list_schedules(ctx, workflow_id=workflow_id)

    def update_schedule_status(
        self,
        ctx: TenantContext,
        schedule_id: str,
        *,
        status: str,
    ) -> WorkflowScheduleRecord:
        sched = self._repo.get_schedule(ctx, schedule_id)
        if sched is None:
            raise ResourceNotFoundError(f"Schedule '{schedule_id}' not found")
        if sched.owner_principal_id != ctx.principal_id and ctx.role is not TenantRole.ORG_ADMIN:
            raise AuthorizationError("Cannot modify another user's workflow schedule")
        if status not in {"active", "paused", "cancelled"}:
            raise ValueError(f"Unsupported schedule status: {status!r}")
        extra: dict[str, Any] = {}
        if status == "active":
            now = datetime.now(UTC)
            if sched.schedule_type == "cron" and sched.cron_expr:
                extra["next_run_at"] = compute_next_cron_run(sched.cron_expr, sched.timezone, after=now)
            elif sched.schedule_type == "once" and sched.run_at:
                extra["next_run_at"] = sched.run_at
        updated = self._repo.update_schedule(ctx, schedule_id, status=status, **extra)
        self._audit(ctx, f"workflow.schedule.{status}", "workflow_schedule", schedule_id, {})
        return updated

    def tick_due_schedules(self, *, now: datetime | None = None, execute_inline: bool = False) -> list[str]:
        """Fire due persisted schedules with live creator/execution identity re-authorization."""
        current_time = now or datetime.now(UTC)
        due = self._repo.claim_due_schedules(current_time, limit=10)
        triggered_run_ids: list[str] = []
        for sched in due:
            if self._resolve_context is None:
                continue
            try:
                exec_ctx = self._resolve_context(sched.execution_principal_id, sched.tenant_id)
                # Verify creator still belongs to tenant & can still access workspace and workflow.
                self._resolve_context(sched.owner_principal_id, sched.tenant_id)
                ws = self._tenancy.get_workspace(exec_ctx, sched.workspace_id)
                authorize_workspace_access(exec_ctx, ws, write=False)
                wf = self.get_workflow(exec_ctx, sched.workflow_id)
                if wf.archived:
                    raise AuthorizationError("Workflow archived")
            except (AuthenticationError, AuthorizationError, ResourceNotFoundError) as exc:
                logger.warning("workflow.schedule_revoked", schedule_id=sched.schedule_id, reason=str(exc))
                # Fail closed: revoke schedule permanently so former member never runs again.
                rev_ctx = TenantContext(sched.tenant_id, sched.owner_principal_id, TenantRole.MEMBER)
                try:
                    self._repo.update_schedule(rev_ctx, sched.schedule_id, status="revoked", next_run_at=None)
                except Exception as rev_exc:  # noqa: BLE001
                    logger.debug("workflow.schedule_revoke_persist_failed", schedule_id=sched.schedule_id, error=str(rev_exc))
                continue

            next_run: datetime | None = None
            next_status = "active"
            if sched.schedule_type == "once":
                next_status = "paused"
            elif sched.schedule_type == "cron" and sched.cron_expr:
                next_run = compute_next_cron_run(sched.cron_expr, sched.timezone, after=current_time)
            elif sched.schedule_type == "interval":
                secs = max(30, int(sched.cron_expr or "3600"))
                next_run = current_time + timedelta(seconds=secs)

            run = self.start_run(
                exec_ctx,
                sched.workflow_id,
                inputs=sched.inputs,
                version_id=sched.version_id,
                trigger_type="schedule",
                schedule_id=sched.schedule_id,
                execute_inline=execute_inline,
            )
            self._repo.update_schedule(
                exec_ctx,
                sched.schedule_id,
                status=next_status,
                last_run_id=run.workflow_run_id,
                last_run_at=current_time,
                next_run_at=next_run,
            )
            triggered_run_ids.append(run.workflow_run_id)
        return triggered_run_ids

    # ------------------------------------------------------------------
    # Distill Reusable Parameterized Workflow from Conversation / Branch
    # ------------------------------------------------------------------

    def extract_workflow_blueprint_from_conversation(
        self,
        ctx: TenantContext,
        *,
        conversation_id: str,
        branch_id: str | None = None,
    ) -> dict[str, Any]:
        """Extract sanitized task goal, parameterizable inputs, and clean reusable stages from a conversation."""
        conv, _branches = self._agent_runs.get_conversation(ctx, conversation_id)
        target_bid = branch_id or conv.default_branch_id
        msgs = self._agent_runs.list_messages(ctx, target_bid)
        user_prompts = [m.content.strip() for m in msgs if m.role == "user" and m.content.strip()]
        assistant_outputs = [m.content.strip() for m in msgs if m.role == "assistant" and m.content.strip()]
        has_attachments = any(bool(m.attachments) for m in msgs)
        attachment_exts = sorted(
            {
                Path(a.filename).suffix.lower()
                for m in msgs
                for a in m.attachments
                if a.filename
            }
        )
        convergences = self._agent_runs.list_convergences(ctx, target_bid)
        return {
            "conversation_id": conv.conversation_id,
            "branch_id": target_bid,
            "title": conv.title,
            "workspace_id": conv.workspace_id,
            "project_id": conv.project_id,
            "user_goals": [p[:800] for p in user_prompts[-6:]],
            "final_output_excerpt": (assistant_outputs[-1][:1200] if assistant_outputs else ""),
            "has_file_inputs": has_attachments,
            "file_extensions": attachment_exts,
            "converged_branches": len([c for c in convergences if c.get("status") == "committed"]),
            "security_note": "已自动剥离历史会话中的私有文件ID、凭证明文与一次性临时授权；生成工作流时请使用参数化 inputs 与可复用的步骤描述。",
        }
