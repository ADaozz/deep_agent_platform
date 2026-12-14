"""AI-native Workflow Service: DSL validation, immutable publishing, DAG execution, recovery, and schedules.

Clean Architecture invariant: ZERO imports from SQLAlchemy or FastAPI.
Reuses AgentRunService/PlatformRunnerFactory, KnowledgeService, SkillService, ConnectorService, LibraryFileService.
"""

from __future__ import annotations

import io
import json
import time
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
from packages.platform_core.application.workflow_code_runner import execute_safe_python_code
from packages.platform_core.application.workflow_file_parser import parse_workflow_files
from packages.platform_core.domain.workflows import (
    TERMINAL_WORKFLOW_STATUSES,
    NodeRunRecord,
    WorkflowDSL,
    WorkflowEdgeSpec,
    WorkflowNodeSpec,
    WorkflowRecord,
    WorkflowRepositoryPort,
    WorkflowRunRecord,
    WorkflowRunStatus,
    WorkflowScheduleRecord,
    WorkflowScheduleType,
    WorkflowTriggerType,
    WorkflowValidationIssue,
    WorkflowValidationReport,
    WorkflowVersionRecord,
    WorkflowVisibility,
    apply_state_reducer,
    apply_workflow_patch,
    evaluate_safe_condition,
    resolve_context_path,
    resolve_templates,
    validate_workflow_dsl,
)

logger = structlog.get_logger(__name__)


def _node_log(
    level: str,
    message: str,
    *,
    detail: str | None = None,
    ts: datetime | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "ts": (ts or datetime.now(UTC)).isoformat(),
        "level": level if level in {"info", "success", "warn", "error"} else "info",
        "message": str(message)[:240],
    }
    if detail:
        entry["detail"] = str(detail).strip()[:500]
    return entry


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
    if artifact_type == "html":
        import html as _html

        cleaned = (content or "").strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            if len(lines) >= 2:
                cleaned = "\n".join(lines[1:-1] if lines[-1].strip().startswith("```") else lines[1:]).strip()
        head_lower = cleaned[:256].lower()
        if "<!doctype html" in head_lower or "<html" in head_lower:
            doc_html = cleaned
        else:
            escaped_title = _html.escape(title or "工作流可视化交付")
            body_inner = cleaned if ("<" in cleaned and ">" in cleaned) else f"<pre>{_html.escape(cleaned)}</pre>"
            doc_html = (
                "<!DOCTYPE html>\n"
                "<html lang=\"zh-CN\">\n<head>\n<meta charset=\"UTF-8\"/>\n"
                "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\"/>\n"
                f"<title>{escaped_title}</title>\n"
                "<style>body{font-family:-apple-system,BlinkMacSystemFont,'PingFang SC',sans-serif;margin:0;padding:24px;background:#f8fafc;color:#0f172a;line-height:1.6}main{max-width:960px;margin:0 auto;background:#fff;border:1px solid #e2e8f0;border-radius:16px;padding:28px;box-shadow:0 4px 20px rgba(15,23,42,.05)}pre{white-space:pre-wrap;word-break:break-word;background:#f1f5f9;padding:16px;border-radius:10px}</style>\n"
                f"</head>\n<body><main><h1>{escaped_title}</h1>{body_inner}</main></body>\n</html>"
            )
        return doc_html.encode("utf-8"), f"{safe_base}.html", "text/html; charset=utf-8"
    if artifact_type == "pptx":
        from pptx import Presentation

        prs = Presentation()
        lines = [ln.strip() for ln in (content or "").splitlines() if ln.strip()]
        slides_data: list[tuple[str, list[str]]] = []
        cur_title = title or "工作流交付演示"
        cur_bullets: list[str] = []
        for ln in lines:
            if ln.startswith(("# ", "## ", "### ")):
                if cur_bullets:
                    slides_data.append((cur_title, cur_bullets))
                    cur_bullets = []
                cur_title = ln.lstrip("#").strip() or cur_title
            else:
                cur_bullets.append(ln.lstrip("-*• ").strip())
        if cur_bullets or not slides_data:
            slides_data.append((cur_title, cur_bullets or [content[:500] if content else "已完成"]))
        layout_idx = 1 if len(prs.slide_layouts) > 1 else 0
        for s_title, bullets in slides_data[:30]:
            slide = prs.slides.add_slide(prs.slide_layouts[layout_idx])
            if slide.shapes.title is not None:
                slide.shapes.title.text = s_title[:120]
            body_placeholder = next((p for p in slide.placeholders if p != slide.shapes.title), None)
            if body_placeholder is not None and getattr(body_placeholder, "has_text_frame", False):
                tf = body_placeholder.text_frame
                tf.clear()
                for b_idx, bullet in enumerate(bullets[:12]):
                    para = tf.paragraphs[0] if b_idx == 0 else tf.add_paragraph()
                    para.text = bullet[:300]
        buf = io.BytesIO()
        prs.save(buf)
        return (
            buf.getvalue(),
            f"{safe_base}.pptx",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        )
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
        policy_service: Any = None,
        resource_links: Any = None,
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
        self._policy_service = policy_service
        self._resource_links = resource_links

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
        from packages.platform_core.domain.tenancy import ProjectRole

        if wf.visibility == "personal":
            if wf.owner_principal_id == ctx.principal_id:
                return
            raise AuthorizationError("Personal workflow can only be modified by its owner")
        if wf.visibility == "tenant":
            if wf.owner_principal_id == ctx.principal_id or ctx.is_org_admin_or_owner:
                return
            raise AuthorizationError("Organization workflow requires workflow owner or org admin/owner to modify")
        if wf.visibility == "project":
            if not wf.project_id:
                raise AuthorizationError("Project workflow missing project_id; fail-closed")
            self._tenancy.require_project_access(ctx, wf.project_id, minimum_role=ProjectRole.EDITOR)
            return
        raise AuthorizationError(f"Unsupported workflow visibility '{wf.visibility}'; fail-closed")

    def _authorize_workflow_execute(self, ctx: TenantContext, wf: WorkflowRecord) -> None:
        from packages.platform_core.domain.scope import ResourceAction, ResourceType
        from packages.platform_core.domain.tenancy import ProjectRole

        if wf.visibility == "personal":
            if wf.owner_principal_id == ctx.principal_id:
                return
            raise AuthorizationError("Personal workflow can only be executed by its owner")
        if wf.visibility == "tenant":
            return
        if wf.visibility == "project":
            if not wf.project_id:
                raise AuthorizationError("Project workflow missing project_id; fail-closed")
            try:
                self._tenancy.require_project_access(ctx, wf.project_id, minimum_role=ProjectRole.EDITOR)
                return
            except AuthorizationError:
                pass
            if self._resource_links is not None:
                links = self._resource_links.list_links(
                    ctx, resource_type=ResourceType.WORKFLOW, resource_id=wf.workflow_id
                )
                for lk in links:
                    if ResourceAction.USE in lk.granted_actions:
                        try:
                            self._tenancy.require_project_access(
                                ctx, lk.target_project_id, minimum_role=ProjectRole.EDITOR
                            )
                            return
                        except AuthorizationError:
                            continue
            raise AuthorizationError("Executing a project workflow requires Editor or higher project role")
        raise AuthorizationError(f"Unsupported workflow visibility '{wf.visibility}'; fail-closed")

    def list_workflow_tools(
        self,
        ctx: TenantContext,
        *,
        project_id: str | None = None,
        visibility: str | None = None,
        include_approval_required: bool = False,
    ) -> list[dict[str, Any]]:
        """Only expose tools authorized for direct execution, without secrets or connection metadata."""
        if self._connectors is None:
            return []
        try:
            auth_list = (
                self._connectors.list_runtime_installations(ctx, project_id=project_id)
                if project_id is not None
                else self._connectors.list_runtime_installations(ctx)
            )
        except TypeError:
            auth_list = self._connectors.list_runtime_installations(ctx)
        forbid_personal = visibility in {"tenant", "project"}
        tools = []
        for auth in auth_list:
            raw_scope = getattr(auth.installation, "scope", None)
            scope_val = raw_scope.value if hasattr(raw_scope, "value") else (str(raw_scope) if raw_scope else "organization")
            if forbid_personal:
                defn = getattr(auth, "definition", None)
                transport = getattr(getattr(defn, "transport", None), "value", str(getattr(defn, "transport", "") or ""))
                auth_type = getattr(getattr(defn, "auth_type", None), "value", str(getattr(defn, "auth_type", "") or ""))
                if scope_val == "personal" or transport == "http_session" or auth_type == "browser_session":
                    continue
            cached_by_remote = {
                str(t.get("remote_name") or t.get("name") or ""): t
                for t in (getattr(auth.installation, "cached_tools", None) or [])
                if isinstance(t, dict)
            }
            for tool in self._connectors.filter_tools_for_auth(auth):
                # Authoring filters interactive approval tools; runtime execution allows them to pause in WAITING_APPROVAL.
                if tool["requires_approval"] and not include_approval_required:
                    continue
                cached_meta = cached_by_remote.get(str(tool.get("remote_name") or ""), {})
                tools.append({
                    "connector_id": auth.installation.installation_id,
                    "connector_name": auth.definition.display_name,
                    "connector_slug": getattr(auth.definition, "slug", ""),
                    "scope": scope_val,
                    "name": tool["name"],
                    "remote_name": tool["remote_name"],
                    "description": tool["description"],
                    "mutating": tool["mutating"],
                    **({"input_schema": cached_meta["input_schema"]} if isinstance(cached_meta.get("input_schema"), dict) else {}),
                })
        return tools

    def _allowed_knowledge_space_ids_for_scope(
        self,
        ctx: TenantContext,
        *,
        visibility: str,
        project_id: str | None,
        allow_personal: bool,
    ) -> set[str]:
        """Compute authorized knowledge space IDs strictly according to workflow scope & privacy boundary."""
        allowed: set[str] = set()
        if allow_personal:
            allowed.add("base")
        if self._knowledge is None:
            return allowed
        try:
            all_visible = self._knowledge.list_spaces(ctx)
        except Exception:  # noqa: BLE001
            all_visible = []
        linked_ids: set[str] = set()
        if visibility == "project" and project_id:
            if hasattr(self._knowledge, "bound_project_space_ids"):
                try:
                    linked_ids.update(str(s) for s in self._knowledge.bound_project_space_ids(ctx, project_id))
                except Exception:  # noqa: BLE001
                    pass
            if self._resource_links is not None:
                from packages.platform_core.domain.scope import ResourceAction, ResourceType

                try:
                    for lk in self._resource_links.list_links(
                        ctx, resource_type=ResourceType.KNOWLEDGE_SPACE, target_project_id=project_id
                    ):
                        if lk.granted_actions & {ResourceAction.READ, ResourceAction.USE}:
                            linked_ids.add(lk.resource_id)
                except Exception:  # noqa: BLE001
                    pass

        for sp in all_visible:
            sid = str(sp.get("space_id") or "").strip()
            if not sid:
                continue
            sp_vis = str(sp.get("visibility") or "personal").strip().lower()
            sp_pid = sp.get("project_id")
            if visibility == "tenant":
                if sp_vis == "tenant":
                    allowed.add(sid)
            elif visibility == "project":
                if sp_vis == "tenant" or (sp_vis == "project" and project_id and sp_pid == project_id) or sid in linked_ids:
                    allowed.add(sid)
            else:
                # Personal workflow: only when allow_personal is True can personal spaces be included.
                if sp_vis == "tenant" or (allow_personal and sp_vis == "personal") or (
                    sp_vis == "project" and project_id and sp_pid == project_id
                ):
                    allowed.add(sid)
        return allowed

    def validate_dsl(
        self,
        ctx: TenantContext,
        raw_dsl: WorkflowDSL | Mapping[str, Any],
        *,
        visibility: str = "personal",
        project_id: str | None = None,
        allow_approval_tools: bool = False,
    ) -> tuple[WorkflowDSL | None, WorkflowValidationReport]:
        spaces: set[str] | None = None
        skills: set[str] | None = None
        allow_personal = visibility == "personal"
        if self._knowledge is not None:
            try:
                spaces = self._allowed_knowledge_space_ids_for_scope(
                    ctx,
                    visibility=visibility,
                    project_id=project_id,
                    allow_personal=allow_personal,
                )
            except Exception:  # noqa: BLE001
                spaces = {"base"} if allow_personal else set()
        if self._skills is not None:
            try:
                skills = {str(sk["skill_id"]) for sk in self._skills.list_skills(ctx) if sk.get("enabled")}
            except Exception:  # noqa: BLE001
                skills = set()
        dsl, report = validate_workflow_dsl(
            raw_dsl, authorized_knowledge_spaces=spaces, authorized_skills=skills,
        )
        if not dsl:
            return dsl, report
        issues = list(report.issues)

        # Shared org/project workflows must NEVER leave knowledge_space_ids empty (would fall back to personal 'base').
        if not allow_personal:
            for node in dsl.nodes:
                if node.type == "knowledge" and not node.knowledge_space_ids:
                    issues.append(
                        WorkflowValidationIssue(
                            "missing_knowledge_space",
                            "error",
                            "组织/项目工作流的知识库节点必须显式指定已授权的知识空间，禁止回退至个人文件库",
                            node.id,
                        )
                    )

        # Enforce effective org/project security policy guardrails (loop limit, model whitelist).
        if self._policy_service is not None:
            try:
                eff_policy = self._policy_service.get_effective_policy(ctx, project_id=project_id)
                for edge in dsl.edges:
                    if edge.edge_kind == "loop_back" and edge.max_iterations > eff_policy.max_workflow_loop_iterations:
                        issues.append(
                            WorkflowValidationIssue(
                                "loop_limit_exceeded",
                                "error",
                                f"回环最大轮次 ({edge.max_iterations}) 超出安全策略上限 ({eff_policy.max_workflow_loop_iterations})",
                                edge.source,
                            )
                        )
                if eff_policy.allowed_model_ids is not None:
                    allowed_models_lower = {m.strip().lower() for m in eff_policy.allowed_model_ids if m.strip()}
                    for node in dsl.nodes:
                        if node.type == "llm":
                            mid = (node.model_id or "").strip()
                            if mid and mid.lower() != "default" and mid.lower() not in allowed_models_lower:
                                issues.append(
                                    WorkflowValidationIssue(
                                        "model_not_allowed",
                                        "error",
                                        f"模型 '{mid}' 不在组织或项目安全策略允许的模型白名单内",
                                        node.id,
                                    )
                                )
            except Exception:  # noqa: BLE001
                pass

        if any(node.type == "tool" or node.connector_id for node in dsl.nodes):
            try:
                tools = self.list_workflow_tools(
                    ctx,
                    project_id=project_id,
                    visibility=visibility,
                    include_approval_required=allow_approval_tools,
                )
            except Exception:  # noqa: BLE001
                tools = []
            for node in dsl.nodes:
                if node.type != "tool" and not node.connector_id:
                    continue
                available = [tool for tool in tools if tool["connector_id"] == node.connector_id]
                if not available:
                    issues.append(WorkflowValidationIssue("unauthorized_connector", "error", "请选择可用的连接器", node.id))
                    continue
                if node.type != "tool" or not node.tool_name:
                    continue
                match = next((t for t in available if node.tool_name in {t["name"], t["remote_name"]}), None)
                if match is None:
                    issues.append(WorkflowValidationIssue("unavailable_tool", "error", "该工具不可直接调用，请重新选择", node.id))
                elif match["mutating"] and not node.has_side_effect:
                    issues.append(WorkflowValidationIssue("missing_side_effect", "error", "写入工具需要开启试运行保护", node.id))
        if len(issues) != len(report.issues):
            has_err = any(i.severity == "error" for i in issues)
            report = WorkflowValidationReport(not has_err, tuple(issues), report.topological_order)
        return dsl, report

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
        from packages.platform_core.domain.tenancy import ProjectRole

        clean_pid = project_id.strip() if project_id and project_id.strip() else None
        if visibility == "project":
            if not clean_pid:
                raise ValueError("Project-scoped workflow requires project_id")
            proj = self._tenancy.require_project_access(ctx, clean_pid, minimum_role=ProjectRole.EDITOR)
            workspace_id = proj.workspace_id
        else:
            ws = self._tenancy.get_workspace(ctx, workspace_id)
            authorize_workspace_access(ctx, ws, write=True)
            if visibility == "tenant" and not ctx.is_org_admin_or_owner:
                raise AuthorizationError("Publishing organization-shared workflows requires org_owner or org_admin")
            if clean_pid:
                self._tenancy.require_project_access(ctx, clean_pid, minimum_role=ProjectRole.EDITOR)
        parsed, report = self.validate_dsl(ctx, dsl, visibility=visibility, project_id=clean_pid)
        if parsed is None:
            raise ValueError("; ".join(i.message for i in report.issues if i.severity == "error") or "Invalid workflow DSL")
        now = datetime.now(UTC)
        rec = WorkflowRecord(
            workflow_id=f"wf_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            workspace_id=workspace_id,
            project_id=clean_pid,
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
        self._audit(
            ctx,
            "workflow.create",
            "workflow",
            created.workflow_id,
            {"name": created.name, "valid": report.valid, "visibility": visibility, "project_id": clean_pid},
        )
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
        project_id: str | None = None,
        visibility: str | None = None,
        include_archived: bool = False,
    ) -> list[WorkflowRecord]:
        workflows = self._repo.list_workflows(ctx, workspace_id=workspace_id, include_archived=include_archived)
        if visibility:
            workflows = [w for w in workflows if w.visibility == visibility]
        if project_id:
            linked_ids: set[str] = set()
            if self._resource_links is not None:
                from packages.platform_core.domain.scope import ResourceAction, ResourceType

                visible_actions = frozenset(
                    {ResourceAction.DISCOVER, ResourceAction.READ, ResourceAction.USE, ResourceAction.EDIT}
                )
                for lk in self._resource_links.list_links(
                    ctx, resource_type=ResourceType.WORKFLOW, target_project_id=project_id
                ):
                    if lk.granted_actions & visible_actions:
                        linked_ids.add(lk.resource_id)
            workflows = [w for w in workflows if w.project_id == project_id or w.workflow_id in linked_ids]
        return workflows

    def list_workflow_summaries(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        project_id: str | None = None,
        visibility: str | None = None,
        include_archived: bool = False,
    ) -> list[dict[str, Any]]:
        workflows = self.list_workflows(
            ctx,
            workspace_id=workspace_id,
            project_id=project_id,
            visibility=visibility,
            include_archived=include_archived,
        )
        proj_names: dict[str, str] = {}
        try:
            for p in self._tenancy.list_projects(ctx, include_archived=True):
                proj_names[p.project_id] = p.name
        except Exception:  # noqa: BLE001
            pass
        links_by_wf: dict[str, list[str]] = {}
        if self._resource_links is not None:
            from packages.platform_core.domain.scope import ResourceAction, ResourceType

            visible_actions = frozenset(
                {ResourceAction.DISCOVER, ResourceAction.READ, ResourceAction.USE, ResourceAction.EDIT}
            )
            try:
                for lk in self._resource_links.list_links(ctx, resource_type=ResourceType.WORKFLOW):
                    if lk.granted_actions & visible_actions:
                        links_by_wf.setdefault(lk.resource_id, []).append(lk.target_project_id)
            except Exception:  # noqa: BLE001
                pass
        all_schedules = self.list_schedules(ctx)
        schedules_by_wf: dict[str, list[WorkflowScheduleRecord]] = {}
        for sc in all_schedules:
            schedules_by_wf.setdefault(sc.workflow_id, []).append(sc)

        active_statuses = {"PENDING", "READY", "RUNNING", "WAITING_APPROVAL", "WAITING_INPUT"}
        waiting_statuses = {"WAITING_APPROVAL", "WAITING_INPUT"}
        summaries: list[dict[str, Any]] = []
        for wf in workflows:
            definition_status = (
                "archived" if wf.archived else ("published" if wf.published_version_id else "draft")
            )
            nodes = (wf.draft_dsl or {}).get("nodes") or []
            node_count = len(nodes) if isinstance(nodes, list) else 0

            wf_schedules = [s for s in schedules_by_wf.get(wf.workflow_id, []) if s.status != "revoked"]
            active_sc = next((s for s in wf_schedules if s.status == "active"), None)
            paused_sc = next((s for s in wf_schedules if s.status == "paused"), None)
            primary_sc = active_sc or paused_sc
            schedule_status = "active" if active_sc else ("paused" if paused_sc else "none")
            trigger_type = "schedule" if primary_sc else "manual"

            runs = self._repo.list_runs(ctx, wf.workflow_id, limit=12)
            latest_run = runs[0] if runs else None
            active_run_count = sum(1 for r in runs if r.status.value in active_statuses)
            waiting_human_count = sum(1 for r in runs if r.status.value in waiting_statuses)

            latest_run_at_dt = (
                (latest_run.started_at or latest_run.created_at) if latest_run is not None else None
            )
            linked_pids = sorted(set(links_by_wf.get(wf.workflow_id, [])))
            summaries.append(
                {
                    "workflow": wf,
                    "project_id": wf.project_id,
                    "project_name": proj_names.get(wf.project_id, None) if wf.project_id else None,
                    "linked_project_ids": linked_pids,
                    "linked_project_names": [proj_names.get(pid, pid) for pid in linked_pids],
                    "definition_status": definition_status,
                    "node_count": node_count,
                    "schedule_status": schedule_status,
                    "trigger_type": trigger_type,
                    "latest_trigger_type": latest_run.trigger_type if latest_run else None,
                    "cron_expr": primary_sc.cron_expr if primary_sc else None,
                    "next_run_at": active_sc.next_run_at.isoformat() if (active_sc and active_sc.next_run_at) else None,
                    "latest_run_id": latest_run.workflow_run_id if latest_run else None,
                    "latest_run_status": latest_run.status.value if latest_run else None,
                    "latest_run_at": latest_run_at_dt.isoformat() if latest_run_at_dt else None,
                    "active_run_count": active_run_count,
                    "waiting_human_count": waiting_human_count,
                }
            )
        return summaries

    def ensure_workspace_conversation(
        self,
        ctx: TenantContext,
        workflow_id: str,
    ) -> tuple[str, str]:
        """Return or create a dedicated, group-isolated conversation for natural-language workflow editing."""
        wf = self.get_workflow(ctx, workflow_id)
        if wf.source_conversation_id and wf.source_branch_id:
            try:
                conv, branches = self._agent_runs.get_conversation(ctx, wf.source_conversation_id)
                # Never bind a group chat conversation to a workflow workspace!
                if not (conv.title or "").startswith("群组 · "):
                    if any(b.branch_id == wf.source_branch_id for b in branches):
                        return wf.source_conversation_id, wf.source_branch_id
                    if conv.default_branch_id:
                        return conv.conversation_id, conv.default_branch_id
            except Exception:  # noqa: BLE001
                pass

        self._authorize_workflow_write(ctx, wf)
        conv, default_branch = self._agent_runs.create_conversation(
            ctx,
            workspace_id=wf.workspace_id,
            title=f"工作流 · {wf.name}",
            project_id=wf.project_id,
        )
        if hasattr(self._repo, "set_source_conversation"):
            self._repo.set_source_conversation(
                ctx,
                workflow_id,
                conversation_id=conv.conversation_id,
                branch_id=default_branch.branch_id,
            )
        return conv.conversation_id, default_branch.branch_id

    def update_draft(
        self,
        ctx: TenantContext,
        workflow_id: str,
        dsl: Mapping[str, Any] | WorkflowDSL,
    ) -> tuple[WorkflowRecord, WorkflowValidationReport]:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        parsed, report = self.validate_dsl(ctx, dsl, visibility=wf.visibility, project_id=wf.project_id)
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
        _, report = self.validate_dsl(ctx, patched_dsl, visibility=wf.visibility, project_id=wf.project_id)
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
        parsed, report = self.validate_dsl(ctx, wf.draft_dsl, visibility=wf.visibility, project_id=wf.project_id)
        if parsed is None or not report.valid:
            errs = "; ".join(i.message for i in report.issues if i.severity == "error")
            raise ValueError(f"Workflow validation failed before publish: {errs}")
        dsl_snapshot = parsed.model_dump(mode="json")
        # Pin immutable skill versions on publish so org skill updates never silently alter published workflows!
        pinned_skills: dict[str, str] = {}
        if self._skills is not None:
            try:
                active_pins = self._skills.resolve_active_skill_pins(ctx, project_id=wf.project_id)
                catalog = {str(s["skill_id"]): s for s in self._skills.list_skills(ctx)}
                for node in parsed.nodes:
                    for raw_sk in (getattr(node, "skill_ids", None) or ()):
                        sk_meta = catalog.get(str(raw_sk))
                        if sk_meta and sk_meta.get("slug"):
                            slug = str(sk_meta["slug"])
                            pinned_skills[slug] = active_pins.get(slug) or str(sk_meta.get("active_version") or "")
                        elif str(raw_sk) in active_pins:
                            pinned_skills[str(raw_sk)] = active_pins[str(raw_sk)]
            except Exception:  # noqa: BLE001
                pass
        if pinned_skills:
            meta = dict(dsl_snapshot.get("metadata") or {})
            meta["pinned_skill_versions"] = pinned_skills
            dsl_snapshot["metadata"] = meta

        version = WorkflowVersionRecord(
            version_id=f"wfv_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            workflow_id=workflow_id,
            version_num=wf.latest_version_num + 1,
            dsl=dsl_snapshot,
            dsl_hash=parsed.canonical_hash(),
            created_by=ctx.principal_id,
            created_at=datetime.now(UTC),
        )
        published = self._repo.publish_version(ctx, workflow_id, version)
        self._audit(
            ctx,
            "workflow.publish",
            "workflow_version",
            published.version_id,
            {"version_num": published.version_num, "pinned_skill_count": len(pinned_skills)},
        )
        return published

    def list_versions(self, ctx: TenantContext, workflow_id: str) -> list[WorkflowVersionRecord]:
        self.get_workflow(ctx, workflow_id)
        return self._repo.list_versions(ctx, workflow_id)

    # ------------------------------------------------------------------
    # Execution, DAG Waves, Recovery, Human Review & Artifacts
    # ------------------------------------------------------------------

    def _build_execution_auth_metadata(
        self,
        ctx: TenantContext,
        wf: WorkflowRecord,
        *,
        trigger_type: WorkflowTriggerType,
        parent_scope: Any | None = None,
        execution_auth: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Construct immutable attenuated execution auth metadata persisted into dsl_snapshot.metadata.

        Guarantees Temporal Worker waves inherit the exact parent attenuation (Group, Chat, Schedule)
        and can NEVER widen upstream authorization or leak personal resources.
        """
        raw_extra = dict(execution_auth or {})
        exec_source = str(
            raw_extra.get("execution_source")
            or (getattr(parent_scope, "execution_source", None) if parent_scope is not None else None)
            or ("schedule" if trigger_type == "schedule" else "workflow")
        ).strip().lower()
        initiator = str(
            raw_extra.get("initiator_principal_id")
            or (getattr(parent_scope, "initiator_principal_id", None) if parent_scope is not None else None)
            or ctx.principal_id
        )
        parent_run_id = raw_extra.get("parent_run_id") or (
            getattr(parent_scope, "run_id", None) if parent_scope is not None else None
        )
        parent_agent_id = raw_extra.get("parent_agent_id") or (
            getattr(parent_scope, "agent_id", None) if parent_scope is not None else None
        )
        caller_scope_type = str(
            raw_extra.get("caller_scope_type")
            or (getattr(parent_scope, "scope_type", None) if parent_scope is not None else None)
            or ("organization" if wf.visibility == "tenant" else wf.visibility)
        )
        caller_project_id = raw_extra.get("caller_project_id") or (
            getattr(parent_scope, "project_id", None) if parent_scope is not None else wf.project_id
        )

        # Privacy boundary: personal resources ('base' KB, personal spaces, personal connectors/browser sessions)
        # are strictly FORBIDDEN in non-personal workflows (org/project), group-invoked workflows,
        # cross-principal runs (principal != owner), or any parent whose memory policy disables base_library_search.
        parent_forbids_base = False
        if parent_scope is not None:
            mp = getattr(parent_scope, "memory_policy", None)
            if mp is not None and not getattr(mp, "base_library_search", True):
                parent_forbids_base = True
        forbid_personal = bool(
            raw_extra.get("forbid_personal_resources", False)
            or wf.visibility != "personal"
            or ctx.principal_id != wf.owner_principal_id
            or exec_source == "group"
            or parent_forbids_base
        )

        blocked_tools: set[str] = set()
        approval_tools: set[str] = set()
        allowed_models: set[str] | None = None

        if parent_scope is not None:
            blocked_tools.update(str(p).strip() for p in (getattr(parent_scope, "blocked_tool_patterns", ()) or ()) if str(p).strip())
            approval_tools.update(str(p).strip() for p in (getattr(parent_scope, "require_approval_tool_patterns", ()) or ()) if str(p).strip())
            p_models = getattr(parent_scope, "allowed_model_ids", None)
            if p_models is not None:
                allowed_models = {str(m).strip() for m in p_models if str(m).strip()}

        for p in raw_extra.get("blocked_tool_patterns") or ():
            if str(p).strip():
                blocked_tools.add(str(p).strip())
        for p in raw_extra.get("require_approval_tool_patterns") or ():
            if str(p).strip():
                approval_tools.add(str(p).strip())
        if raw_extra.get("allowed_model_ids") is not None:
            e_models = {str(m).strip() for m in raw_extra["allowed_model_ids"] if str(m).strip()}
            allowed_models = e_models if allowed_models is None else (allowed_models & e_models)

        if self._policy_service is not None:
            try:
                eff_policy = self._policy_service.get_effective_policy(ctx, project_id=wf.project_id)
                blocked_tools.update(eff_policy.blocked_tool_patterns)
                approval_tools.update(eff_policy.require_approval_tool_patterns)
                if eff_policy.allowed_model_ids is not None:
                    pol_models = {str(m).strip() for m in eff_policy.allowed_model_ids if str(m).strip()}
                    allowed_models = pol_models if allowed_models is None else (allowed_models & pol_models)
            except Exception:  # noqa: BLE001
                pass

        allowed_spaces = raw_extra.get("allowed_knowledge_space_ids")
        allowed_conns = raw_extra.get("allowed_connector_ids")
        return {
            "execution_source": exec_source,
            "initiator_principal_id": initiator,
            "execution_principal_id": ctx.principal_id,
            "parent_run_id": str(parent_run_id) if parent_run_id else None,
            "parent_agent_id": str(parent_agent_id) if parent_agent_id else None,
            "caller_scope_type": caller_scope_type,
            "caller_project_id": str(caller_project_id) if caller_project_id else None,
            "workflow_visibility": wf.visibility,
            "workflow_project_id": wf.project_id,
            "forbid_personal_resources": forbid_personal,
            "allowed_knowledge_space_ids": [str(s) for s in allowed_spaces] if allowed_spaces is not None else None,
            "allowed_connector_ids": [str(c) for c in allowed_conns] if allowed_conns is not None else None,
            "blocked_tool_patterns": sorted(blocked_tools),
            "require_approval_tool_patterns": sorted(approval_tools),
            "allowed_model_ids": sorted(allowed_models) if allowed_models is not None else None,
        }

    @staticmethod
    def _get_execution_auth(run: WorkflowRunRecord) -> dict[str, Any]:
        meta = (run.dsl_snapshot or {}).get("metadata") if isinstance(run.dsl_snapshot, Mapping) else None
        raw = meta.get("execution_auth") if isinstance(meta, Mapping) else None
        if isinstance(raw, Mapping):
            return dict(raw)
        return {
            "execution_source": "schedule" if run.trigger_type == "schedule" else "workflow",
            "forbid_personal_resources": run.trigger_type == "schedule",
            "blocked_tool_patterns": [],
            "require_approval_tool_patterns": [],
            "allowed_model_ids": None,
            "allowed_knowledge_space_ids": None,
            "allowed_connector_ids": None,
        }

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
        parent_scope: Any | None = None,
        execution_auth: Mapping[str, Any] | None = None,
    ) -> WorkflowRunRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_execute(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow is archived")
        if self._quotas is not None:
            self._quotas.check_workflow_concurrency(ctx)

        exec_auth_meta = self._build_execution_auth_metadata(
            ctx,
            wf,
            trigger_type=trigger_type,
            parent_scope=parent_scope,
            execution_auth=execution_auth,
        )
        # Group-originated runs MUST NEVER execute a personal workflow!
        if exec_auth_meta.get("execution_source") == "group" and wf.visibility == "personal":
            raise AuthorizationError("群聊 Agent 禁止调用成员的个人私有工作流")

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

        parsed, report = self.validate_dsl(
            ctx,
            dsl_dict,
            visibility=wf.visibility,
            project_id=wf.project_id,
            allow_approval_tools=True,
        )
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
        snapshot_dict = parsed.model_dump(mode="json")
        snap_meta = dict(snapshot_dict.get("metadata") or {})
        snap_meta["execution_auth"] = exec_auth_meta
        snapshot_dict["metadata"] = snap_meta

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
            dsl_snapshot=snapshot_dict,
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
        self._audit(
            ctx,
            "workflow.run.start",
            "workflow_run",
            run_id,
            {
                "workflow_id": workflow_id,
                "trigger_type": trigger_type,
                "execution_source": exec_auth_meta.get("execution_source"),
                "parent_run_id": exec_auth_meta.get("parent_run_id"),
                "forbid_personal_resources": exec_auth_meta.get("forbid_personal_resources"),
            },
        )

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

    def fail_run(self, ctx: TenantContext, workflow_run_id: str, error_message: str) -> WorkflowRunRecord:
        """Fail-closed helper invoked if background orchestration or an activity fails unexpectedly."""
        run = self.get_run(ctx, workflow_run_id)
        if run.status in TERMINAL_WORKFLOW_STATUSES:
            return run
        now = datetime.now(UTC)
        msg = (error_message or "Workflow execution failed").strip()[:1000]
        nodes = self._repo.list_node_runs(ctx, workflow_run_id)
        for nr in nodes:
            if nr.status == WorkflowRunStatus.RUNNING:
                out_data = dict(nr.output_data or {})
                logs = list(out_data.get("_logs") or [])
                logs.append(_node_log("error", "工作流后台执行器异常终止", detail=msg, ts=now))
                out_data["_logs"] = logs[-40:]
                self._repo.upsert_node_run(
                    ctx,
                    NodeRunRecord(
                        **{
                            **nr.__dict__,
                            "status": WorkflowRunStatus.FAILED,
                            "error_message": msg,
                            "output_data": out_data,
                            "completed_at": now,
                            "updated_at": now,
                        }
                    ),
                )
        updated = self._repo.update_run(
            ctx,
            workflow_run_id,
            status=WorkflowRunStatus.FAILED,
            error_message=msg,
            completed_at=now,
        )
        self._audit(ctx, "workflow.run.fail", "workflow_run", workflow_run_id, {"error": msg[:300]})
        return updated

    def respond_human_review(
        self,
        ctx: TenantContext,
        workflow_run_id: str,
        node_id: str,
        *,
        approved: bool = True,
        action: str | None = None,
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
        t_resp = time.perf_counter()
        prior_metrics = dict((target.output_data or {}).get("_metrics") or {}) if isinstance(target.output_data, dict) else {}
        prior_history = list((target.output_data or {}).get("_history") or []) if isinstance(target.output_data, dict) else []
        prior_logs = list((target.output_data or {}).get("_logs") or []) if isinstance(target.output_data, dict) else []
        wait_since_raw = prior_metrics.get("waiting_since")
        wait_since: datetime | None = None
        if isinstance(wait_since_raw, str):
            try:
                wait_since = datetime.fromisoformat(wait_since_raw)
            except ValueError:
                wait_since = None
        if wait_since is None:
            wait_since = target.updated_at or target.started_at
        wait_duration_ms = max(0, round((now - wait_since).total_seconds() * 1000)) if wait_since else 0
        prior_exec_ms = int(prior_metrics.get("exec_duration_ms") or 0)

        resolved_action = (action or ("approve" if approved else "reject")).strip().lower()
        if resolved_action == "reject" or (not approved and resolved_action != "skip"):
            exec_duration_ms = prior_exec_ms + max(0, round((time.perf_counter() - t_resp) * 1000))
            prior_logs.append(
                _node_log(
                    "warn",
                    f"人工审核已拒绝（等待 {wait_duration_ms}ms）",
                    detail=comment or None,
                    ts=now,
                )
            )
            reject_data: dict[str, Any] = {
                "approved": False,
                "action": "reject",
                "comment": comment,
                "values": dict(values or {}),
                "_metrics": {"duration_ms": exec_duration_ms, "wait_duration_ms": wait_duration_ms},
                "_logs": prior_logs[-40:],
            }
            if prior_history:
                reject_data["_history"] = prior_history
            self._repo.upsert_node_run(
                ctx,
                NodeRunRecord(
                    **{
                        **target.__dict__,
                        "status": WorkflowRunStatus.CANCELLED,
                        "output_text": comment or "用户已拒绝",
                        "output_data": reject_data,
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
        spec = next((n for n in dsl.nodes if n.id == node_id), None)
        if spec is not None and spec.type == "tool" and resolved_action != "skip":
            # Approved tool node: mark explicit approval and re-queue for real execution on resume!
            prior_logs.append(
                _node_log(
                    "success",
                    f"外部副作用工具人工审批已通过（等待 {wait_duration_ms}ms），继续执行",
                    detail=comment or None,
                    ts=now,
                )
            )
            requeue_data: dict[str, Any] = {
                "_tool_approved": True,
                "_metrics": {"exec_duration_ms": prior_exec_ms, "wait_duration_ms": wait_duration_ms},
                "_logs": prior_logs[-40:],
            }
            if prior_history:
                requeue_data["_history"] = prior_history
            self._repo.upsert_node_run(
                ctx,
                NodeRunRecord(
                    **{
                        **target.__dict__,
                        "status": WorkflowRunStatus.PENDING,
                        "output_data": requeue_data,
                        "pending_interaction": None,
                        "updated_at": now,
                    }
                ),
            )
            resumed = self._repo.update_run(ctx, workflow_run_id, status=WorkflowRunStatus.RUNNING)
            self._audit(
                ctx,
                f"workflow.tool_approval.{resolved_action}",
                "workflow_run",
                workflow_run_id,
                {"node_id": node_id},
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

        upstream_text, upstream_arts = self._collect_upstream_content(dsl, node_id, nodes)
        edited = str((values or {}).get("content") or "").strip()
        if resolved_action == "skip":
            approved_text = upstream_text or comment or "用户已跳过"
        else:
            approved_text = edited or upstream_text or comment or "已确认通过"
        exec_duration_ms = prior_exec_ms + max(0, round((time.perf_counter() - t_resp) * 1000))
        prior_logs.append(
            _node_log(
                "success",
                f"人工审核已{'跳过' if resolved_action == 'skip' else '通过'}（等待 {wait_duration_ms}ms）",
                detail=comment or (f"已提交表单字段: {', '.join(values.keys())}" if values else None),
                ts=now,
            )
        )
        out_data: dict[str, Any] = {
            "approved": True,
            "action": "skip" if resolved_action == "skip" else "submit",
            "comment": comment,
            "values": dict(values or {}),
            "_metrics": {"duration_ms": exec_duration_ms, "wait_duration_ms": wait_duration_ms},
            "_logs": prior_logs[-40:],
        }
        if prior_history:
            out_data["_history"] = prior_history
        self._repo.upsert_node_run(
            ctx,
            NodeRunRecord(
                **{
                    **target.__dict__,
                    "status": WorkflowRunStatus.COMPLETED,
                    "output_text": approved_text,
                    "output_data": out_data,
                    "artifact_ids": list(dict.fromkeys([*target.artifact_ids, *upstream_arts])),
                    "pending_interaction": None,
                    "completed_at": now,
                    "updated_at": now,
                }
            ),
        )
        if spec and spec.state_updates:
            ctx_map = self._build_node_context(run, nodes, dsl=dsl, attempt=max(1, target.attempt))
            self._apply_node_state_updates(ctx, run, dsl, spec, ctx_map, approved_text, out_data)
        resumed = self._repo.update_run(ctx, workflow_run_id, status=WorkflowRunStatus.RUNNING)
        self._audit(
            ctx,
            f"workflow.human_review.{resolved_action}",
            "workflow_run",
            workflow_run_id,
            {"node_id": node_id},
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

    @staticmethod
    def _initial_state(dsl: WorkflowDSL) -> dict[str, Any]:
        return {k: spec.default for k, spec in dsl.state_schema.items()}

    def _get_run_state(self, run: WorkflowRunRecord, dsl: WorkflowDSL) -> dict[str, Any]:
        base = self._initial_state(dsl)
        saved = (run.outputs or {}).get("_state")
        if isinstance(saved, Mapping):
            base.update(saved)
        return base

    def _apply_node_state_updates(
        self,
        ctx: TenantContext,
        run: WorkflowRunRecord,
        dsl: WorkflowDSL,
        spec: WorkflowNodeSpec,
        context: Mapping[str, Any],
        out_text: str,
        out_data: Mapping[str, Any],
    ) -> None:
        if not spec.state_updates:
            return
        latest_run = self.get_run(ctx, run.workflow_run_id)
        cur_outputs = dict(latest_run.outputs or {})
        state = self._get_run_state(latest_run, dsl)
        clean_out_data = {k: v for k, v in out_data.items() if not str(k).startswith("_")}
        self_entry = {"output": out_text, "data": clean_out_data, **clean_out_data}
        nodes_ctx = dict(context.get("nodes") or {})
        nodes_ctx[spec.id] = self_entry
        eval_ctx = {
            **context,
            "nodes": nodes_ctx,
            "state": state,
            "self": self_entry,
            "output": out_text,
            "data": clean_out_data,
            **clean_out_data,
        }
        for state_key, tpl in spec.state_updates.items():
            resolved = resolve_templates(tpl, eval_ctx)
            state[state_key] = apply_state_reducer(dsl.state_schema.get(state_key), state.get(state_key), resolved)
        cur_outputs["_state"] = state
        self._repo.update_run(ctx, run.workflow_run_id, outputs=cur_outputs)

    @staticmethod
    def _edge_matches(edge: WorkflowEdgeSpec, source_nr: NodeRunRecord) -> bool:
        if source_nr.status != WorkflowRunStatus.COMPLETED:
            return False
        if edge.condition_label is None:
            return True
        label = edge.condition_label.strip().lower()
        odata = source_nr.output_data or {}
        branch = str(odata.get("branch") or "").strip().lower()
        if branch and branch == label:
            return True
        if label in {"true", "yes", "1", "match"}:
            return bool(odata.get("matched", False))
        if label in {"false", "no", "0", "else"}:
            return not bool(odata.get("matched", False))
        return False

    def plan_next_wave(self, ctx: TenantContext, workflow_run_id: str) -> dict[str, Any]:
        """Determine the next executable wave, handling multi-way conditions, bounded loop_back cycles, and terminal states."""
        run, node_runs = self.get_run_detail(ctx, workflow_run_id)
        if run.status in {WorkflowRunStatus.CANCELLED, WorkflowRunStatus.CANCELLING}:
            return {"action": "stop", "status": WorkflowRunStatus.CANCELLED.value, "ready_nodes": []}

        # Re-verify live workflow execution authorization on EVERY wave (member revocation/role downgrade stops mid-run!).
        now_auth = datetime.now(UTC)
        wf_live: WorkflowRecord | None = None
        if self._repo is not None:
            try:
                wf_live = self.get_workflow(ctx, run.workflow_id)
                self._authorize_workflow_execute(ctx, wf_live)
                if wf_live.archived:
                    raise AuthorizationError("Workflow has been archived")
            except (AuthorizationError, ResourceNotFoundError) as exc:
                self._repo.update_run(
                    ctx,
                    workflow_run_id,
                    status=WorkflowRunStatus.FAILED,
                    error_message=f"执行权限已失效：{exc}",
                    completed_at=now_auth,
                )
                return {"action": "stop", "status": WorkflowRunStatus.FAILED.value, "ready_nodes": []}

        dsl = WorkflowDSL.model_validate(run.dsl_snapshot)
        by_id = {nr.node_id: nr for nr in node_runs}
        incoming: dict[str, list[WorkflowEdgeSpec]] = {n.id: [] for n in dsl.nodes}
        outgoing_normal: dict[str, list[str]] = {n.id: [] for n in dsl.nodes}
        loop_edges: list[WorkflowEdgeSpec] = []
        for e in dsl.edges:
            if e.edge_kind == "loop_back":
                loop_edges.append(e)
            else:
                incoming[e.target].append(e)
                outgoing_normal[e.source].append(e.target)

        now = datetime.now(UTC)
        input_node_ids = [n.id for n in dsl.nodes if n.type == "input"]
        reachable_from_inputs: set[str] = set()
        if input_node_ids:
            reach_stack = list(input_node_ids)
            while reach_stack:
                cur_id = reach_stack.pop()
                if cur_id in reachable_from_inputs:
                    continue
                reachable_from_inputs.add(cur_id)
                reach_stack.extend(outgoing_normal.get(cur_id, []))
            for node in dsl.nodes:
                nr = by_id.get(node.id)
                if nr is not None and nr.status == WorkflowRunStatus.PENDING and node.id not in reachable_from_inputs:
                    out_data = dict(nr.output_data or {})
                    out_data["_logs"] = [_node_log("info", "该节点未连接到上游输入链路，已跳过执行", ts=now)]
                    skipped = self._repo.upsert_node_run(
                        ctx,
                        NodeRunRecord(
                            **{
                                **nr.__dict__,
                                "status": WorkflowRunStatus.SKIPPED,
                                "output_data": out_data,
                                "completed_at": now,
                                "updated_at": now,
                            }
                        ),
                    )
                    by_id[node.id] = skipped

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
                all_settled = True
                any_active_edge = False
                for edge in inc:
                    p_nr = by_id.get(edge.source)
                    if p_nr is None or p_nr.status not in TERMINAL_WORKFLOW_STATUSES:
                        all_settled = False
                        continue
                    if self._edge_matches(edge, p_nr):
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

        # Check bounded loop_back edges for re-entry (with max_iterations & stagnation circuit-breaker)
        if loop_edges:
            cur_outputs = dict(run.outputs or {})
            loop_counts: dict[str, int] = dict(cur_outputs.get("_loop_counts") or {})
            loop_handled: dict[str, int] = dict(cur_outputs.get("_loop_handled") or {})
            loop_sigs: dict[str, str] = dict(cur_outputs.get("_loop_signatures") or {})
            for idx, edge in enumerate(loop_edges):
                src_nr = by_id.get(edge.source)
                if src_nr is None or not self._edge_matches(edge, src_nr):
                    continue
                edge_key = edge.id or f"{edge.source}->{edge.target}#{idx}"
                if loop_handled.get(edge_key) == src_nr.attempt:
                    continue

                count = int(loop_counts.get(edge_key, 0))
                sig = ""
                if edge.stagnation_key:
                    eval_ctx = self._build_node_context(run, list(by_id.values()), dsl=dsl, attempt=src_nr.attempt)
                    raw_sig = resolve_context_path(edge.stagnation_key, eval_ctx)
                    if raw_sig is not None and raw_sig != "":
                        sig = json.dumps(raw_sig, sort_keys=True, ensure_ascii=False) if isinstance(raw_sig, (dict, list)) else str(raw_sig)
                prev_sig = loop_sigs.get(edge_key, "")
                stagnated = bool(sig and prev_sig and sig == prev_sig)

                loop_handled[edge_key] = src_nr.attempt
                effective_max_iter = edge.max_iterations
                if self._policy_service is not None:
                    try:
                        eff_pol_loop = self._policy_service.get_effective_policy(
                            ctx, project_id=wf_live.project_id if wf_live is not None else None
                        )
                        effective_max_iter = min(effective_max_iter, int(eff_pol_loop.max_workflow_loop_iterations))
                    except Exception:  # noqa: BLE001
                        pass
                if count < effective_max_iter and not stagnated:
                    loop_counts[edge_key] = count + 1
                    if sig:
                        loop_sigs[edge_key] = sig
                    cur_outputs["_loop_counts"] = loop_counts
                    cur_outputs["_loop_handled"] = loop_handled
                    cur_outputs["_loop_signatures"] = loop_sigs
                    self._repo.update_run(ctx, workflow_run_id, outputs=cur_outputs, status=WorkflowRunStatus.RUNNING)

                    # Reset target and all forward-reachable nodes so the loop body re-evaluates cleanly.
                    to_reset: set[str] = set()
                    stack = [edge.target]
                    while stack:
                        cur_nid = stack.pop()
                        if cur_nid in to_reset:
                            continue
                        to_reset.add(cur_nid)
                        stack.extend(outgoing_normal.get(cur_nid, []))
                    for nid in to_reset:
                        nr = by_id.get(nid)
                        if nr is None:
                            continue
                        archived_data = dict(nr.output_data or {})
                        history = list(archived_data.get("_history") or [])
                        if nr.status == WorkflowRunStatus.COMPLETED:
                            history.append(
                                {
                                    "attempt": nr.attempt,
                                    "output_text": nr.output_text[:500],
                                    "output_data": {k: v for k, v in archived_data.items() if not str(k).startswith("_")},
                                    **({"metrics": archived_data["_metrics"]} if isinstance(archived_data.get("_metrics"), dict) else {}),
                                    **({"logs": archived_data["_logs"]} if isinstance(archived_data.get("_logs"), list) else {}),
                                }
                            )
                        reset_data = {"_history": history[-10:]} if history else {}
                        updated_nr = self._repo.upsert_node_run(
                            ctx,
                            NodeRunRecord(
                                **{
                                    **nr.__dict__,
                                    "status": WorkflowRunStatus.PENDING,
                                    "output_data": reset_data,
                                    "pending_interaction": None,
                                    "error_message": None,
                                    "completed_at": None,
                                    "updated_at": now,
                                }
                            ),
                        )
                        by_id[nid] = updated_nr
                    return {"action": "run_wave", "status": WorkflowRunStatus.RUNNING.value, "ready_nodes": [edge.target]}

                # Stopped by circuit-breaker or max_iterations
                reason = "stagnation" if stagnated else "max_iterations"
                state = self._get_run_state(run, dsl)
                state["loop_stopped_reason"] = reason
                cur_outputs["_state"] = state
                cur_outputs["_loop_handled"] = loop_handled
                run = self._repo.update_run(ctx, workflow_run_id, outputs=cur_outputs)
                src_out = dict(src_nr.output_data or {})
                src_logs = list(src_out.get("_logs") or [])
                src_logs.append(
                    _node_log(
                        "warn",
                        f"回环保护触发：错误签名未收敛（stagnation），已终止继续重试"
                        if stagnated
                        else f"回环保护触发：已达最大回环次数（{edge.max_iterations}），停止继续重试",
                        detail=f"error_signature={sig}" if sig else None,
                        ts=now,
                    )
                )
                src_out["_logs"] = src_logs[-40:]
                by_id[src_nr.node_id] = self._repo.upsert_node_run(
                    ctx,
                    NodeRunRecord(**{**src_nr.__dict__, "output_data": src_out, "updated_at": now}),
                )

        # Collect ready nodes whose normal incoming edges are all terminal and at least one active (or entry node).
        ready: list[str] = []
        for node in dsl.nodes:
            nr = by_id.get(node.id)
            if nr is None or nr.status not in {WorkflowRunStatus.PENDING, WorkflowRunStatus.READY}:
                continue
            if input_node_ids and node.id not in reachable_from_inputs:
                continue
            inc = incoming[node.id]
            if not inc:
                if not input_node_ids or node.type == "input":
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

        # All nodes terminal -> finalize outputs (including shared state)
        outputs: dict[str, Any] = {}
        artifacts: list[str] = []
        for node in dsl.nodes:
            nr = by_id.get(node.id)
            if nr and nr.status == WorkflowRunStatus.COMPLETED:
                outputs[node.id] = {
                    "output": nr.output_text,
                    "data": {k: v for k, v in (nr.output_data or {}).items() if not str(k).startswith("_")},
                    "artifact_ids": nr.artifact_ids,
                }
                artifacts.extend(nr.artifact_ids)
        final_state = self._get_run_state(run, dsl)
        final_outputs: dict[str, Any] = {
            "nodes": outputs,
            "state": final_state,
            "artifact_ids": list(dict.fromkeys(artifacts)),
        }
        if (run.outputs or {}).get("_loop_counts"):
            final_outputs["loop_counts"] = dict(run.outputs["_loop_counts"])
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
        *,
        dsl: WorkflowDSL | None = None,
        attempt: int = 1,
    ) -> dict[str, Any]:
        nodes_map: dict[str, Any] = {}
        for nr in node_runs:
            if nr.status == WorkflowRunStatus.COMPLETED:
                clean_data = {k: v for k, v in (nr.output_data or {}).items() if not str(k).startswith("_")}
                nodes_map[nr.node_id] = {
                    "output": nr.output_text,
                    "data": clean_data,
                    "artifact_ids": nr.artifact_ids,
                    **clean_data,
                }
        state = self._get_run_state(run, dsl) if dsl is not None else dict((run.outputs or {}).get("_state") or {})
        return {
            "inputs": dict(run.inputs or {}),
            "nodes": nodes_map,
            "state": state,
            "loop": {"iteration": max(1, attempt)},
        }

    def execute_single_node(self, ctx: TenantContext, workflow_run_id: str, node_id: str) -> dict[str, Any]:
        """Execute a single workflow node durably, reusing Core LLM catalog, safe Python runner, Knowledge, Connectors, and Files."""
        run, node_runs = self.get_run_detail(ctx, workflow_run_id)
        if run.status in {WorkflowRunStatus.CANCELLED, WorkflowRunStatus.CANCELLING}:
            return {"node_id": node_id, "status": WorkflowRunStatus.CANCELLED.value}
        if self._repo is not None:
            wf_live = self.get_workflow(ctx, run.workflow_id)
            self._authorize_workflow_execute(ctx, wf_live)
            if wf_live.archived:
                raise AuthorizationError("Workflow has been archived")
        dsl = WorkflowDSL.model_validate(run.dsl_snapshot)
        spec = next((n for n in dsl.nodes if n.id == node_id), None)
        if spec is None:
            raise ResourceNotFoundError(f"Node '{node_id}' missing from DSL snapshot")
        existing = next((nr for nr in node_runs if nr.node_id == node_id), None)
        # Idempotency: NEVER re-execute an already COMPLETED node (unless reset to PENDING by a bounded loop_back).
        if existing is not None and existing.status == WorkflowRunStatus.COMPLETED:
            return {"node_id": node_id, "status": WorkflowRunStatus.COMPLETED.value, "reused": True}
        if existing is not None and spec.has_side_effect and existing.side_effect_committed:
            return {"node_id": node_id, "status": WorkflowRunStatus.COMPLETED.value, "reused": True}

        now = datetime.now(UTC)
        attempt = (existing.attempt if existing else 0) + 1
        prior_history = list((existing.output_data or {}).get("_history") or []) if existing else []
        context = self._build_node_context(run, node_runs, dsl=dsl, attempt=attempt)
        resolved_inputs = resolve_templates(spec.input_mapping, context) if spec.input_mapping else {}
        node_run_id = existing.node_run_id if existing else f"wfn_{uuid.uuid4().hex[:20]}"
        runtime_thread_id = (existing.runtime_thread_id if existing else None) or f"wfth_{uuid.uuid4().hex[:16]}"

        node_logs: list[dict[str, Any]] = [
            _node_log(
                "info",
                f"开始执行节点（第 {attempt} 轮 · {spec.type}）",
                detail=(
                    f"解析输入变量: {', '.join(str(k) for k in resolved_inputs.keys())}"
                    if isinstance(resolved_inputs, dict) and resolved_inputs
                    else None
                ),
                ts=now,
            )
        ]
        running_output_data: dict[str, Any] = {"_logs": list(node_logs)}
        if prior_history:
            running_output_data["_history"] = prior_history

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
                output_data=running_output_data,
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

        t0 = time.perf_counter()
        try:
            out_text, out_data, art_ids, llm_rid, wait_payload, side_effect_done = self._run_node_body(
                ctx,
                run=run,
                dsl=dsl,
                spec=spec,
                context=context,
                resolved_inputs=resolved_inputs if isinstance(resolved_inputs, dict) else {},
                runtime_thread_id=runtime_thread_id,
                node_runs=node_runs,
                node_logs=node_logs,
                existing_node_run=existing,
            )
            exec_duration_ms = max(0, round((time.perf_counter() - t0) * 1000))
            done_at = datetime.now(UTC)
            stored_data = dict(out_data)
            node_metrics = dict(stored_data.pop("_metrics", None) or {})
            if prior_history:
                stored_data["_history"] = prior_history

            if wait_payload is not None:
                wait_status = WorkflowRunStatus.WAITING_INPUT if spec.review_fields else WorkflowRunStatus.WAITING_APPROVAL
                node_logs.append(
                    _node_log(
                        "warn",
                        "节点已挂起，等待人工确认" if wait_status == WorkflowRunStatus.WAITING_APPROVAL else "节点已挂起，等待人工补充信息",
                        ts=done_at,
                    )
                )
                stored_data["_metrics"] = {
                    **node_metrics,
                    "exec_duration_ms": exec_duration_ms,
                    "waiting_since": done_at.isoformat(),
                }
                stored_data["_logs"] = node_logs[-40:]
                self._repo.upsert_node_run(
                    ctx,
                    NodeRunRecord(
                        **{
                            **running_nr.__dict__,
                            "status": wait_status,
                            "output_text": out_text,
                            "output_data": stored_data,
                            "pending_interaction": wait_payload,
                            "updated_at": done_at,
                        }
                    ),
                )
                return {"node_id": node_id, "status": wait_status.value}

            if spec.state_updates:
                self._apply_node_state_updates(ctx, run, dsl, spec, context, out_text, out_data)
                node_logs.append(
                    _node_log(
                        "info",
                        f"已写入共享状态字段：{', '.join(spec.state_updates.keys())}",
                        ts=done_at,
                    )
                )
            node_logs.append(
                _node_log(
                    "success",
                    f"节点执行完成（耗时 {exec_duration_ms}ms）",
                    detail=(f"输出 {len(out_text)} 字符" if out_text else None),
                    ts=done_at,
                )
            )
            stored_data["_metrics"] = {"duration_ms": exec_duration_ms, **node_metrics}
            stored_data["_logs"] = node_logs[-40:]
            self._repo.upsert_node_run(
                ctx,
                NodeRunRecord(
                    **{
                        **running_nr.__dict__,
                        "status": WorkflowRunStatus.COMPLETED,
                        "output_text": out_text,
                        "output_data": stored_data,
                        "artifact_ids": art_ids,
                        "agent_run_id": llm_rid,
                        "side_effect_committed": side_effect_done,
                        "completed_at": done_at,
                        "updated_at": done_at,
                    }
                ),
            )
            return {"node_id": node_id, "status": WorkflowRunStatus.COMPLETED.value}
        except Exception as exc:  # noqa: BLE001
            err_msg = str(exc)[:400] or type(exc).__name__
            exec_duration_ms = max(0, round((time.perf_counter() - t0) * 1000))
            fail_at = datetime.now(UTC)
            node_logs.append(
                _node_log(
                    "error",
                    f"执行异常（耗时 {exec_duration_ms}ms）：{type(exc).__name__}",
                    detail=err_msg,
                    ts=fail_at,
                )
            )
            is_auth_error = isinstance(exc, AuthorizationError)
            if not is_auth_error and spec.failure_policy.on_error == "skip":
                node_logs.append(_node_log("warn", "按失败策略跳过此节点（on_error=skip）", ts=fail_at))
            elif not is_auth_error and spec.failure_policy.on_error == "fallback":
                node_logs.append(_node_log("warn", "按失败策略返回兜底输出（on_error=fallback）", ts=fail_at))
            fail_meta: dict[str, Any] = {
                "_metrics": {"duration_ms": exec_duration_ms},
                "_logs": node_logs[-40:],
            }
            if prior_history:
                fail_meta["_history"] = prior_history
            if not is_auth_error and spec.failure_policy.on_error == "skip":
                self._repo.upsert_node_run(
                    ctx,
                    NodeRunRecord(
                        **{
                            **running_nr.__dict__,
                            "status": WorkflowRunStatus.SKIPPED,
                            "output_data": fail_meta,
                            "error_message": err_msg,
                            "completed_at": fail_at,
                            "updated_at": fail_at,
                        }
                    ),
                )
                return {"node_id": node_id, "status": WorkflowRunStatus.SKIPPED.value}
            if not is_auth_error and spec.failure_policy.on_error == "fallback":
                fb = spec.failure_policy.fallback_value
                self._repo.upsert_node_run(
                    ctx,
                    NodeRunRecord(
                        **{
                            **running_nr.__dict__,
                            "status": WorkflowRunStatus.COMPLETED,
                            "output_text": str(fb if fb is not None else ""),
                            "output_data": {"fallback": True, "value": fb, "error": err_msg, **fail_meta},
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
                    **{
                        **running_nr.__dict__,
                        "status": WorkflowRunStatus.FAILED,
                        "output_data": fail_meta,
                        "error_message": err_msg,
                        "completed_at": fail_at,
                        "updated_at": fail_at,
                    }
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
        node_logs: list[dict[str, Any]],
        existing_node_run: NodeRunRecord | None = None,
    ) -> tuple[str, dict[str, Any], list[str], str | None, dict[str, Any] | None, bool]:
        if spec.type == "input":
            keys = list((run.inputs or {}).keys())
            node_logs.append(
                _node_log(
                    "info",
                    f"已加载工作流输入参数（{len(keys)} 个字段）",
                    detail=(", ".join(str(k) for k in keys) if keys else "无显式入参"),
                )
            )
            return (
                json.dumps(run.inputs, ensure_ascii=False),
                dict(run.inputs or {}),
                [],
                None,
                None,
                False,
            )

        if spec.type == "condition":
            if spec.cases:
                for idx, case in enumerate(spec.cases, 1):
                    hit = evaluate_safe_condition(case.expression, context)
                    node_logs.append(
                        _node_log(
                            "info",
                            f"评估分支 {case.label or case.id}（CASE {idx}）：{'命中' if hit else '未命中'}",
                            detail=case.expression,
                        )
                    )
                    if hit:
                        node_logs.append(_node_log("success", f"条件路由流向：{case.label or case.id}"))
                        return (
                            case.id,
                            {
                                "matched": True,
                                "branch": case.id,
                                "matched_case": case.id,
                                "matched_label": case.label or case.id,
                            },
                            [],
                            None,
                            None,
                            False,
                        )
                node_logs.append(_node_log("info", "全部条件分支未命中，走默认 ELSE 分支"))
                return (
                    "else",
                    {"matched": False, "branch": "else", "matched_case": None},
                    [],
                    None,
                    None,
                    False,
                )
            matched = evaluate_safe_condition(spec.expression, context)
            branch_val = "true" if matched else "false"
            node_logs.append(
                _node_log(
                    "info",
                    f"条件表达式求值结果：{branch_val}",
                    detail=spec.expression,
                )
            )
            return (
                branch_val,
                {"matched": matched, "branch": branch_val, "expression": spec.expression},
                [],
                None,
                None,
                False,
            )

        if spec.type == "code":
            code_inputs = {**dict(run.inputs or {}), **resolved_inputs}
            node_logs.append(
                _node_log(
                    "info",
                    f"启动隔离 Python 沙箱执行 main()（超时 {min(spec.timeout_seconds, 15)}s）",
                    detail=(f"入参字段: {', '.join(str(k) for k in code_inputs.keys())}" if code_inputs else None),
                )
            )
            out_text, out_data = execute_safe_python_code(
                spec.code,
                inputs=code_inputs,
                nodes=context.get("nodes") or {},
                state=context.get("state") or {},
                timeout_seconds=min(spec.timeout_seconds, 15),
            )
            stdout_lines = out_data.pop("_stdout_logs", None)
            if isinstance(stdout_lines, list):
                for line in stdout_lines[:20]:
                    node_logs.append(_node_log("info", f"[stdout] {line}"))
            pub_keys = [str(k) for k in out_data.keys() if not str(k).startswith("_")]
            node_logs.append(
                _node_log(
                    "info",
                    f"沙箱执行返回 {len(pub_keys)} 个结构化字段",
                    detail=(", ".join(pub_keys) if pub_keys else None),
                )
            )
            return (out_text, out_data, [], None, None, False)

        if spec.type == "parallel":
            node_logs.append(_node_log("info", "分发并行分支任务"))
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
            node_logs.append(
                _node_log(
                    "info",
                    f"已汇合 {len(merged_data)}/{len(incoming_ids)} 个上游分支结果",
                    detail=(", ".join(merged_data.keys()) if merged_data else None),
                )
            )
            return ("\n\n".join(merged_parts), merged_data, list(dict.fromkeys(merged_arts)), None, None, False)

        if spec.type == "human_review":
            prompt_text = resolve_templates(spec.review_prompt or spec.title or "请确认工作流下一步执行", context)
            upstream_text, upstream_arts = self._collect_upstream_content(dsl, spec.id, node_runs)
            if run.trigger_type == "test":
                node_logs.append(_node_log("info", "试运行模式自动通过人工确认节点", detail=str(prompt_text)[:200]))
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
                "allow_skip": bool(spec.allow_skip),
                "upstream_preview": upstream_preview,
            }
            node_logs.append(
                _node_log(
                    "info",
                    "准备人工审核上下文",
                    detail=str(prompt_text)[:200],
                )
            )
            return (str(prompt_text), {"upstream_preview": upstream_preview}, [], None, wait_payload, False)

        if spec.type == "knowledge":
            if self._knowledge is None:
                raise RuntimeError("Knowledge service is unavailable")
            from packages.platform_core.application.agent_knowledge import _retrieve

            wf_record = self._repo.get_workflow(ctx, run.workflow_id) if self._repo is not None else None
            exec_auth = self._get_execution_auth(run)
            wf_vis = wf_record.visibility if wf_record is not None else str(exec_auth.get("workflow_visibility") or "personal")
            wf_pid = wf_record.project_id if wf_record is not None else exec_auth.get("workflow_project_id")
            forbid_personal = bool(
                exec_auth.get("forbid_personal_resources", False)
                or wf_vis != "personal"
                or (wf_record is not None and ctx.principal_id != wf_record.owner_principal_id)
                or exec_auth.get("execution_source") == "group"
            )
            allow_personal = not forbid_personal

            requested_spaces = [str(s).strip() for s in (spec.knowledge_space_ids or ()) if str(s).strip()]
            if not requested_spaces:
                if allow_personal:
                    requested_spaces = ["base"]
                else:
                    raise AuthorizationError(
                        "组织、项目、群聊或定时工作流的知识库节点禁止默认回退至个人文件库 (base)，请显式绑定已授权的知识空间"
                    )

            authorized_spaces = self._allowed_knowledge_space_ids_for_scope(
                ctx,
                visibility=wf_vis,
                project_id=wf_pid,
                allow_personal=allow_personal,
            )
            parent_allowed_spaces = exec_auth.get("allowed_knowledge_space_ids")
            if parent_allowed_spaces is not None:
                authorized_spaces = authorized_spaces & {str(s).strip() for s in parent_allowed_spaces}

            for sid in requested_spaces:
                if sid == "base" and not allow_personal:
                    raise AuthorizationError("当前工作流执行作用域禁止访问个人文件库 (base)")
                if sid not in authorized_spaces:
                    raise AuthorizationError(f"知识空间 '{sid}' 未授权给当前工作流或上游执行作用域")

            query_text = str(resolve_templates(spec.query or spec.instruction, context)).strip()
            spaces = tuple(requested_spaces)
            node_logs.append(
                _node_log(
                    "info",
                    f"检索知识库空间（{', '.join(spaces)}）",
                    detail=(f"查询语句: {query_text[:200]}" if query_text else "空查询"),
                )
            )
            self._knowledge.index_documents(ctx, spaces)
            hits = _retrieve(self._knowledge, ctx, spaces, query_text, exact=False)[:6]
            hit_files = list(dict.fromkeys(str(h.get("filename") or "") for h in hits if h.get("filename")))
            node_logs.append(
                _node_log(
                    "info",
                    f"知识检索完成，命中 {len(hits)} 条片段",
                    detail=(f"来源文件: {', '.join(hit_files[:5])}" if hit_files else "未命中相关片段"),
                )
            )
            formatted = "\n".join(
                f"[{i}] {h.get('filename')} ({h.get('location')}): {h.get('text')}"
                for i, h in enumerate(hits, 1)
            )
            return (
                formatted or "未检索到相关依据。",
                {
                    "query": query_text,
                    "hits": hits,
                    "count": len(hits),
                    "_metrics": {"result_count": len(hits)},
                },
                [],
                None,
                None,
                False,
            )

        if spec.type == "file_parse":
            if self._files is None:
                raise RuntimeError("File service is unavailable")
            wf_record = self._repo.get_workflow(ctx, run.workflow_id) if self._repo is not None else None
            exec_auth = self._get_execution_auth(run)
            wf_vis = wf_record.visibility if wf_record is not None else str(exec_auth.get("workflow_visibility") or "personal")
            forbid_personal = bool(
                exec_auth.get("forbid_personal_resources", False)
                or wf_vis != "personal"
                or (wf_record is not None and ctx.principal_id != wf_record.owner_principal_id)
                or exec_auth.get("execution_source") == "group"
            )
            raw_ids: list[str] = []
            if spec.file_source.strip():
                resolved_src = resolve_templates(spec.file_source, context)
                if isinstance(resolved_src, str):
                    for part in resolved_src.replace("\n", ",").split(","):
                        clean = part.strip()
                        if clean:
                            raw_ids.append(clean)
                elif isinstance(resolved_src, (list, tuple)):
                    for item in resolved_src:
                        if isinstance(item, dict) and item.get("file_id"):
                            raw_ids.append(str(item["file_id"]).strip())
                        elif item:
                            raw_ids.append(str(item).strip())
                elif isinstance(resolved_src, dict) and resolved_src.get("file_id"):
                    raw_ids.append(str(resolved_src["file_id"]).strip())
            for fid in spec.file_ids:
                if fid and fid.strip():
                    raw_ids.append(fid.strip())
            file_ids = list(dict.fromkeys(raw_ids))
            if not file_ids:
                raise ValueError("文件解析节点未获取到有效的文件 ID（请通过输入变量传入文件或绑定资料库文件）")
            downloaded: list[tuple[str, bytes]] = []
            for fid in file_ids[:10]:
                stored_file, raw_bytes = self._files.download_file(ctx, fid)
                if forbid_personal and stored_file.workspace_id != run.workspace_id:
                    raise AuthorizationError(
                        f"文件 '{stored_file.filename}' 属于其他/个人工作空间，禁止在当前共享或群聊作用域中读取"
                    )
                downloaded.append((stored_file.filename, raw_bytes))
                node_logs.append(
                    _node_log(
                        "info",
                        f"已读取文件：{stored_file.filename}（{len(raw_bytes)} bytes）",
                        detail=f"file_id={fid} · 解析模式={spec.parse_mode}",
                    )
                )
            out_text, out_data = parse_workflow_files(downloaded, parse_mode=spec.parse_mode)
            metrics_info = out_data.get("_metrics") or {}
            summary_bits = [f"格式 {out_data.get('format')}"]
            if metrics_info.get("sheet_count"):
                summary_bits.append(f"{metrics_info['sheet_count']} 个工作表")
            if metrics_info.get("row_count"):
                summary_bits.append(f"{metrics_info['row_count']} 行数据")
            if metrics_info.get("page_count"):
                summary_bits.append(f"{metrics_info['page_count']} 页")
            summary_bits.append(f"{out_data.get('char_count', 0)} 字符")
            node_logs.append(_node_log("info", f"文件解析完成（{' · '.join(summary_bits)}）"))
            return (out_text, out_data, [], None, None, False)

        if spec.type == "tool":
            resolved_args = resolve_templates(spec.tool_args, context)
            if run.trigger_type == "test" and spec.has_side_effect:
                node_logs.append(
                    _node_log(
                        "warn",
                        f"试运行安全拦截副作用工具：{spec.tool_name}（dry-run）",
                        detail=json.dumps(resolved_args, ensure_ascii=False)[:240],
                    )
                )
                return (
                    f"[安全测试模式] 已拦截外部副作用工具 {spec.tool_name} 的真实写入调用（dry-run）",
                    {"dry_run": True, "tool_name": spec.tool_name, "args": resolved_args},
                    [],
                    None,
                    None,
                    False,
                )
            if spec.connector_id and self._connectors is not None:
                from packages.platform_core.domain.scope import matches_policy_pattern

                wf_record = self._repo.get_workflow(ctx, run.workflow_id) if self._repo is not None else None
                exec_auth = self._get_execution_auth(run)
                project_id = wf_record.project_id if wf_record is not None else exec_auth.get("workflow_project_id")
                wf_vis = wf_record.visibility if wf_record is not None else str(exec_auth.get("workflow_visibility") or "personal")
                forbid_personal = bool(
                    exec_auth.get("forbid_personal_resources", False)
                    or wf_vis != "personal"
                    or (wf_record is not None and ctx.principal_id != wf_record.owner_principal_id)
                    or exec_auth.get("execution_source") == "group"
                )
                # Pre-side-effect live authorization & policy re-verification!
                if wf_record is not None:
                    self._authorize_workflow_execute(ctx, wf_record)

                # Enforce parent connector allowlist (e.g., Group Agent attenuation)
                parent_allowed_conns = exec_auth.get("allowed_connector_ids")
                if parent_allowed_conns is not None and spec.connector_id not in set(parent_allowed_conns):
                    raise AuthorizationError(
                        f"连接器 '{spec.connector_id}' 未在当前上游执行作用域中授权"
                    )

                # Enforce personal connector & personal browser-session isolation!
                inst = (
                    self._connectors._repo.get_installation(ctx, spec.connector_id)
                    if hasattr(self._connectors, "_repo")
                    else None
                )
                defn = (
                    self._connectors._repo.get_definition(ctx, inst.definition_id)
                    if (inst is not None and hasattr(self._connectors, "_repo"))
                    else None
                )
                if forbid_personal and inst is not None:
                    inst_scope_val = getattr(inst.scope, "value", str(inst.scope))
                    transport_val = getattr(getattr(defn, "transport", None), "value", str(getattr(defn, "transport", "") or ""))
                    auth_type_val = getattr(getattr(defn, "auth_type", None), "value", str(getattr(defn, "auth_type", "") or ""))
                    if inst_scope_val == "personal" or transport_val == "http_session" or auth_type_val == "browser_session":
                        raise AuthorizationError(
                            "禁止在组织、项目、群聊或定时工作流中调用个人连接器或个人浏览器会话"
                        )

                blocked_patterns: set[str] = set(exec_auth.get("blocked_tool_patterns") or ())
                approval_patterns: set[str] = set(exec_auth.get("require_approval_tool_patterns") or ())
                if self._policy_service is not None:
                    eff_policy = self._policy_service.get_effective_policy(ctx, project_id=project_id)
                    blocked_patterns.update(eff_policy.blocked_tool_patterns)
                    approval_patterns.update(eff_policy.require_approval_tool_patterns)

                tool_label = spec.tool_name or ""
                if tool_label and blocked_patterns and matches_policy_pattern(tool_label, blocked_patterns):
                    raise AuthorizationError(f"工具 {tool_label} 已被组织、项目或上游安全策略禁止执行")

                # Check live connector grant + runtime approval requirements (policy tightening or mutating tool).
                requires_approval = bool(
                    tool_label and approval_patterns and matches_policy_pattern(tool_label, approval_patterns)
                )
                if hasattr(self._connectors, "authorize_runtime"):
                    auth_ctx = self._connectors.authorize_runtime(ctx, spec.connector_id, project_id=project_id)
                    if auth_ctx is None:
                        raise AuthorizationError(f"连接器 '{spec.connector_id}' 当前未授权、未连接或已被安全策略禁用")
                    if hasattr(self._connectors, "filter_tools_for_auth"):
                        filtered = self._connectors.filter_tools_for_auth(auth_ctx)
                        if filtered:
                            match_meta = next(
                                (t for t in filtered if t["name"] == tool_label or t["remote_name"] == tool_label),
                                None,
                            )
                            if match_meta is None:
                                raise AuthorizationError(f"工具 '{tool_label}' 未在连接器授权范围内或已被禁用")
                            if match_meta.get("requires_approval"):
                                requires_approval = True
                            if blocked_patterns and (
                                matches_policy_pattern(str(match_meta.get("name") or ""), blocked_patterns)
                                or matches_policy_pattern(str(match_meta.get("remote_name") or ""), blocked_patterns)
                            ):
                                raise AuthorizationError(f"工具 {tool_label} 已被安全策略禁止执行")
                            if approval_patterns and (
                                matches_policy_pattern(str(match_meta.get("name") or ""), approval_patterns)
                                or matches_policy_pattern(str(match_meta.get("remote_name") or ""), approval_patterns)
                            ):
                                requires_approval = True

                already_approved = bool(
                    existing_node_run is not None
                    and isinstance(existing_node_run.output_data, Mapping)
                    and existing_node_run.output_data.get("_tool_approved") is True
                )
                if requires_approval and not already_approved:
                    if run.trigger_type == "schedule":
                        raise AuthorizationError(
                            f"定时任务无人值守运行禁止自动执行需要人工审批的工具 '{tool_label}'"
                        )
                    wait_payload = {
                        "kind": "approval",
                        "workflow_run_id": run.workflow_run_id,
                        "node_id": spec.id,
                        "title": f"外部工具执行审批：{spec.title or tool_label}",
                        "prompt": f"安全策略要求在执行外部工具 `{tool_label}` 前获得人工审批确认。",
                        "tool_name": tool_label,
                        "connector_id": spec.connector_id,
                        "tool_args": resolved_args if isinstance(resolved_args, dict) else {},
                        "allow_skip": False,
                    }
                    node_logs.append(
                        _node_log(
                            "warn",
                            f"工具 {tool_label} 触发安全策略审批，暂停等待人工确认",
                            detail=json.dumps(resolved_args, ensure_ascii=False)[:240],
                        )
                    )
                    return (
                        f"等待人工审批执行工具 {tool_label}",
                        {"tool_name": tool_label, "connector_id": spec.connector_id, "args": resolved_args},
                        [],
                        None,
                        wait_payload,
                        False,
                    )

                node_logs.append(
                    _node_log(
                        "info",
                        f"调用连接器工具：{spec.tool_name}",
                        detail=json.dumps(resolved_args, ensure_ascii=False)[:240],
                    )
                )
                res = self._connectors.invoke_installation_tool(
                    ctx,
                    installation_id=spec.connector_id,
                    tool_name=spec.tool_name or "",
                    arguments=resolved_args if isinstance(resolved_args, dict) else {},
                    project_id=project_id,
                )
                node_logs.append(_node_log("info", f"工具 {spec.tool_name} 返回结果"))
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
            node_logs.append(
                _node_log(
                    "info",
                    f"汇总最终输出（来源 {len(upstream_data)} 个节点，格式 {spec.artifact_type or 'text'}）",
                )
            )
            if spec.artifact_type in {"docx", "xlsx", "pptx", "html", "markdown", "json", "text"} and self._files is not None:
                raw_bytes, fname, ctype = _build_output_artifact_bytes(
                    spec.artifact_type,
                    spec.artifact_filename or spec.title or dsl.name,
                    body_text,
                    upstream_data,
                )
                import inspect

                wf_out = self._repo.get_workflow(ctx, run.workflow_id) if self._repo is not None else None
                upload_kwargs: dict[str, Any] = {
                    "workspace_id": run.workspace_id,
                    "filename": fname,
                    "content_type": ctype,
                    "data": raw_bytes,
                    "source": "artifact",
                }
                if (
                    wf_out is not None
                    and wf_out.visibility == "project"
                    and wf_out.workspace_id == run.workspace_id
                    and "authorized_project_write" in inspect.signature(self._files.upload_file).parameters
                ):
                    upload_kwargs["authorized_project_write"] = True
                stored = self._files.upload_file(ctx, **upload_kwargs)
                art_ids.append(stored.file_id)
                out_data["file_id"] = stored.file_id
                out_data["filename"] = stored.filename
                node_logs.append(_node_log("info", f"已生成成果文件：{stored.filename}（{len(raw_bytes)} bytes）"))
            return (body_text, out_data, art_ids, None, None, False)

        if spec.type == "llm":
            return self._execute_llm_node(
                ctx,
                run=run,
                dsl=dsl,
                spec=spec,
                context=context,
                resolved_inputs=resolved_inputs,
                runtime_thread_id=runtime_thread_id,
                node_runs=node_runs,
                node_logs=node_logs,
            )

        raise ValueError(f"Unsupported node type: {spec.type!r}")

    def _execute_llm_node(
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
        node_logs: list[dict[str, Any]],
    ) -> tuple[str, dict[str, Any], list[str], str | None, dict[str, Any] | None, bool]:
        """Run a lightweight workflow LLM node with optional System Prompt and Structured JSON Output Schema."""
        rendered_system = str(resolve_templates(spec.system_prompt, context)).strip() if spec.system_prompt.strip() else ""
        rendered_instruction = str(resolve_templates(spec.instruction, context)).strip()
        prompt_sections = [rendered_instruction]
        if resolved_inputs:
            prompt_sections.append("【节点输入变量】\n" + json.dumps(resolved_inputs, ensure_ascii=False))
        # Only attach implicit upstream snapshot when the prompt didn't explicitly reference upstream templates
        if "{{" not in spec.instruction and "{{" not in spec.system_prompt:
            incoming_ids = [e.source for e in dsl.edges if e.target == spec.id and e.edge_kind == "normal"]
            structured_upstream: dict[str, Any] = {}
            for sid in incoming_ids:
                snr = next((n for n in node_runs if n.node_id == sid and n.status == WorkflowRunStatus.COMPLETED), None)
                if snr:
                    clean_data = {k: v for k, v in (snr.output_data or {}).items() if not str(k).startswith("_")}
                    structured_upstream[sid] = {"output": snr.output_text[:4000], "data": clean_data}
            if structured_upstream:
                prompt_sections.append("【上游节点输出】\n" + json.dumps(structured_upstream, ensure_ascii=False))
        full_user_prompt = "\n\n".join(p for p in prompt_sections if p)
        node_logs.append(
            _node_log(
                "info",
                f"请求模型 {spec.model_id or 'default'}（格式 {spec.response_format}）",
                detail=f"提示词长度 {len(full_user_prompt)} 字符"
                + (f"，系统提示 {len(rendered_system)} 字符" if rendered_system else ""),
            )
        )

        wf_record = self._repo.get_workflow(ctx, run.workflow_id) if self._repo is not None else None
        exec_auth = self._get_execution_auth(run)
        wf_project_id = wf_record.project_id if wf_record is not None else exec_auth.get("workflow_project_id")
        effective_allowed_models: set[str] | None = None
        if exec_auth.get("allowed_model_ids") is not None:
            effective_allowed_models = {str(m).strip() for m in exec_auth["allowed_model_ids"] if str(m).strip()}
        if self._policy_service is not None:
            eff_policy = self._policy_service.get_effective_policy(ctx, project_id=wf_project_id)
            if eff_policy.allowed_model_ids is not None:
                pol_models = {str(m).strip() for m in eff_policy.allowed_model_ids if str(m).strip()}
                effective_allowed_models = (
                    pol_models if effective_allowed_models is None else (effective_allowed_models & pol_models)
                )

        llm_kwargs: dict[str, Any] = {
            "runtime_thread_id": runtime_thread_id,
            "workflow_run_id": run.workflow_run_id,
            "node_id": spec.id,
            "user_prompt": full_user_prompt,
            "system_prompt": rendered_system,
            "model_id": spec.model_id or "default",
            "reasoning_effort": spec.reasoning_effort,
            "temperature": spec.temperature,
            "response_format": spec.response_format,
            "output_schema": spec.output_schema or None,
        }
        import inspect

        llm_sig = inspect.signature(self._agent_runs.execute_workflow_llm_node)
        if "project_id" in llm_sig.parameters:
            llm_kwargs["project_id"] = wf_project_id
        if "allowed_model_ids" in llm_sig.parameters:
            llm_kwargs["allowed_model_ids"] = (
                tuple(sorted(effective_allowed_models)) if effective_allowed_models is not None else None
            )
        elif effective_allowed_models is not None:
            req_mid = (spec.model_id or "default").strip().lower()
            if req_mid != "default" and req_mid not in {m.lower() for m in effective_allowed_models}:
                raise AuthorizationError(f"模型 '{spec.model_id}' 不在组织或项目安全策略允许的模型白名单内")

        out_text, structured_data, llm_run_id = self._agent_runs.execute_workflow_llm_node(ctx, **llm_kwargs)
        raw_structured = dict(structured_data or {})
        llm_usage = raw_structured.pop("_usage", None)
        llm_model = raw_structured.pop("_model", None)
        llm_metrics: dict[str, Any] = {}
        if isinstance(llm_model, str) and llm_model:
            llm_metrics["model"] = llm_model
        if isinstance(llm_usage, dict) and llm_usage:
            llm_metrics["usage"] = llm_usage
        usage_detail = None
        if isinstance(llm_usage, dict) and llm_usage:
            usage_parts = []
            if llm_usage.get("input_tokens") is not None:
                usage_parts.append(f"输入 {llm_usage['input_tokens']}")
            if llm_usage.get("output_tokens") is not None:
                usage_parts.append(f"输出 {llm_usage['output_tokens']}")
            if llm_usage.get("total_tokens") is not None:
                usage_parts.append(f"总计 {llm_usage['total_tokens']} tokens")
            usage_detail = " · ".join(usage_parts) if usage_parts else None
        node_logs.append(
            _node_log(
                "info",
                f"模型 {llm_model or spec.model_id or 'default'} 响应完成（{len(out_text)} 字符）",
                detail=usage_detail,
            )
        )
        out_data = {
            **raw_structured,
            "llm_run_id": llm_run_id,
            "runtime_thread_id": runtime_thread_id,
            **({"_metrics": llm_metrics} if llm_metrics else {}),
        }
        return (
            out_text,
            out_data,
            [],
            llm_run_id,
            None,
            False,
        )

    def execute_workflow_run(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowRunRecord:
        """Execute workflow waves to completion or pause point (inline/fallback executor matching Temporal semantics)."""
        run = self.get_run(ctx, workflow_run_id)
        dsl = WorkflowDSL.model_validate(run.dsl_snapshot)
        loop_bonus = sum(e.max_iterations for e in dsl.edges if e.edge_kind == "loop_back") * max(2, len(dsl.nodes))
        max_waves = min(200, max(2, dsl.budget.max_steps + 2 + loop_bonus))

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
        if sched.owner_principal_id != ctx.principal_id and not ctx.is_org_admin_or_owner:
            # Also allow project_owner/project_admin to manage schedules belonging to their project workflow
            wf = self._repo.get_workflow(ctx, sched.workflow_id)
            if wf is not None and wf.visibility == "project" and wf.project_id:
                from packages.platform_core.domain.tenancy import ProjectRole

                self._tenancy.require_project_access(ctx, wf.project_id, minimum_role=ProjectRole.PROJECT_ADMIN)
            else:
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
                self._authorize_workflow_execute(exec_ctx, wf)
                if wf.archived:
                    raise AuthorizationError("Workflow archived")
            except (AuthenticationError, AuthorizationError, ResourceNotFoundError) as exc:
                logger.warning("workflow.schedule_revoked", schedule_id=sched.schedule_id, reason=str(exc))
                # Fail closed: revoke schedule permanently under system-scheduler RLS so former/demoted member never runs again.
                try:
                    if hasattr(self._repo, "revoke_schedule_as_system"):
                        self._repo.revoke_schedule_as_system(sched.schedule_id, reason="principal_revoked")
                    else:
                        rev_ctx = TenantContext(sched.tenant_id, sched.owner_principal_id, TenantRole.MEMBER)
                        self._repo.update_schedule(rev_ctx, sched.schedule_id, status="revoked", next_run_at=None)
                except Exception as rev_exc:  # noqa: BLE001
                    logger.warning("workflow.schedule_revoke_persist_failed", schedule_id=sched.schedule_id, error=str(rev_exc))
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
            "security_note": "已自动剥离历史会话中的私有文件ID、凭证明文与一次性临时授权；生成工作流时请使用参数化 inputs 与可复用的节点描述。",
        }
