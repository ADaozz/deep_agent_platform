"""AI-native Workflow Service: DSL validation, immutable publishing, DAG execution, recovery, and schedules.

Clean Architecture invariant: ZERO imports from SQLAlchemy or FastAPI.
Reuses AgentRunService/PlatformRunnerFactory, KnowledgeService, SkillService, ConnectorService, LibraryFileService.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import inspect
import io
import json
import os
import re
import secrets
import uuid
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import structlog

from packages.platform_core.application.audit import audit
from packages.platform_core.application.project_references import ProjectReferences, visible_links
from packages.platform_core.application.workflow_attempt import CONTROLS, NodeAttempt, control_result
from packages.platform_core.application.workflow_code_runner import execute_safe_python_code
from packages.platform_core.application.workflow_file_parser import parse_workflow_files
from packages.platform_core.application.workflow_model import WorkflowModelPort
from packages.platform_core.application.workflow_notify import dispatch_webhook_notification
from packages.platform_core.application.workflow_rate_limit import WorkflowRunWakeBus
from packages.platform_core.domain.audit import AuditOutcome
from packages.platform_core.domain.conversations import RunConflictError
from packages.platform_core.domain.identity import (
    AuthenticationError,
    AuthorizationError,
    ResourceConflictError,
    ResourceNotFoundError,
)
from packages.platform_core.domain.ports import AuditRepository
from packages.platform_core.domain.rbac import authorize_workspace_access
from packages.platform_core.domain.scope import (
    EffectiveCapabilityEnvelope,
    ResourceAction,
    ResourceType,
    ScopeType,
    matches_policy_pattern,
)
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext
from packages.platform_core.domain.workflow_events import (
    IdempotencyConflictError,
    compute_request_fingerprint,
    decode_event_cursor,
    encode_event_cursor,
    sanitize_dsl_snapshot,
    side_effect_id_for,
)
from packages.platform_core.domain.workflow_execution import WavePlanner, upstream_content
from packages.platform_core.domain.workflow_execution import node_log as _node_log
from packages.platform_core.domain.workflow_masking import mask_text, mask_value
from packages.platform_core.domain.workflow_review import decide, has_reject_branch, review_action
from packages.platform_core.domain.workflow_schedule import compute_next_cron_run, next_schedule_time
from packages.platform_core.domain.workflow_wire import (
    MAX_INLINE_FILE_BASE64_BYTES,
    build_sample_request,
    coerce_field_value,
    sample_value_for_type,
    serialize_to_xml,
    short_version_hash,
    validate_and_coerce_inputs,
    version_invoke_path,
    version_ref_slug,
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
    WorkflowConfirmationRequired,
    WorkflowDeploymentRecord,
    WorkflowDSL,
    WorkflowEnvironment,
    WorkflowExecutionChannel,
    WorkflowIdempotencyRecord,
    WorkflowIOContract,
    WorkflowNodeSpec,
    WorkflowProgress,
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
    apply_workflow_patch,
    execution_channel_of,
    resolve_templates,
    validate_workflow_dsl,
)

__all__ = ["WorkflowService", "compute_next_cron_run"]

logger = structlog.get_logger(__name__)


def _version_summary(item: WorkflowActivity, can_edit: bool) -> dict[str, Any]:
    """Expose observed usage without business data or editor-only application names."""
    return {
        "publication_state": item.publication_state,
        "published_version_num": item.published_version_num,
        "external_usage": [
            {
                "application_id": call.application_id,
                "application_name": call.application_name if can_edit else None,
                "environment": call.environment,
                "version_id": call.version_id,
                "version_num": call.version_num,
                "version_ref": version_ref_slug(call.version_num, call.dsl_hash)
                if call.version_num is not None and call.dsl_hash else None,
                "run_count": call.run_count,
                "active_count": call.active_count,
                "waiting_count": call.waiting_count,
                "latest_run_id": call.latest_run_id,
                "latest_status": call.latest_status.value,
                "latest_at": call.latest_at.isoformat(),
                "active_run_id": call.active_run_id,
            }
            for call in item.external_usage
        ],
    }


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
        workflow_model: WorkflowModelPort | None = None,
        knowledge_service: Any = None,
        skill_service: Any = None,
        connector_service: Any = None,
        resolve_context: Callable[[str, str], TenantContext] | None = None,
        dispatch_workflow: Callable[[dict[str, str]], None] | None = None,
        quota_service: Any = None,
        policy_service: Any = None,
        resource_links: Any = None,
        event_cursor_secret: str | None = None,
        wake_bus: WorkflowRunWakeBus | None = None,
        authorize_group_workflow: Callable[
            [TenantContext, WorkflowRunRecord, Mapping[str, Any]], EffectiveCapabilityEnvelope
        ] | None = None,
    ) -> None:
        self._repo = repo
        self._tenancy = tenancy
        self._audits = audits
        self._agent_runs = agent_run_service
        self._workflow_model = workflow_model
        self._files = file_service
        self._knowledge = knowledge_service
        self._skills = skill_service
        self._connectors = connector_service
        self._resolve_context = resolve_context
        self._authorize_group_workflow = authorize_group_workflow
        self._dispatch_workflow = dispatch_workflow
        self._quotas = quota_service
        self._policy_service = policy_service
        self._resource_links = resource_links
        self._wake_bus = wake_bus or WorkflowRunWakeBus(None)
        self._event_cursor_secret = (
            event_cursor_secret
            or os.environ.get("DAP_WORKFLOW_CURSOR_SECRET")
            or os.environ.get("DAP_JWT_SECRET")
            or "dap-dev-workflow-cursor-secret-v1"
        )
        self._attention_notifier: Any = None
        self._resource_lease_service: Any = None
        self._webhook_outbox_service: Any = None

    def set_resource_lease_service(self, service: Any) -> None:
        self._resource_lease_service = service

    def set_webhook_outbox_service(self, service: Any) -> None:
        self._webhook_outbox_service = service

    def _publish_run_settled(self, workflow_run_id: str, status: str) -> None:
        self._wake_bus.publish_settled(workflow_run_id, status)

    def set_attention_notifier(self, notifier: Any) -> None:
        self._attention_notifier = notifier

    def _notify_attention(self, ctx: TenantContext, *, activity: bool = True) -> None:
        notifier = self._attention_notifier
        if notifier is None:
            return
        notifier.notify_blocking_change(ctx, broadcast_tenant=True)
        if activity:
            notifier.notify_activity_changed(ctx)


    def can_edit_workflow(self, ctx: TenantContext, wf: WorkflowRecord) -> bool:
        try:
            self._authorize_workflow_write(ctx, wf)
            return True
        except (AuthorizationError, ResourceNotFoundError):
            return False

    def can_delete_workflow(
        self, ctx: TenantContext, wf: WorkflowRecord, *, projects: ProjectReferences | None = None
    ) -> bool:
        if wf.tenant_id != ctx.tenant_id:
            return False
        if wf.visibility != "project":
            return self.can_edit_workflow(ctx, wf)
        if not wf.project_id:
            return False
        if projects is not None:
            return projects.has_role(wf.project_id, ProjectRole.PROJECT_ADMIN)
        try:
            self._tenancy.require_project_access(ctx, wf.project_id, minimum_role=ProjectRole.PROJECT_ADMIN)
            return True
        except (AuthorizationError, ResourceNotFoundError):
            return False

    def _authorize_workflow_write(self, ctx: TenantContext, wf: WorkflowRecord) -> None:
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
    ) -> list[dict[str, Any]]:
        """Only expose tools authorized by installation/grant scope and security policy, without secrets."""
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
                cached_meta = cached_by_remote.get(str(tool.get("remote_name") or ""), {})
                tools.append({
                    "connector_id": auth.installation.installation_id,
                    "connector_name": auth.definition.display_name,
                    "connector_slug": getattr(auth.definition, "slug", ""),
                    "scope": scope_val,
                    "name": tool["name"],
                    "remote_name": tool["remote_name"],
                    "description": tool["description"],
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
                except Exception as exc:  # noqa: BLE001
                    logger.debug("workflow.bound_project_spaces_lookup_failed", error_type=type(exc).__name__)
            if self._resource_links is not None:
                from packages.platform_core.domain.scope import ResourceAction, ResourceType

                try:
                    for lk in self._resource_links.list_links(
                        ctx, resource_type=ResourceType.KNOWLEDGE_SPACE, target_project_id=project_id
                    ):
                        if lk.granted_actions & {ResourceAction.READ, ResourceAction.USE}:
                            linked_ids.add(lk.resource_id)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("workflow.linked_spaces_lookup_failed", error_type=type(exc).__name__)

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

    _MAX_SUBWORKFLOW_DEPTH = 5

    def _check_subworkflow_graph(
        self,
        ctx: TenantContext,
        dsl: WorkflowDSL,
        *,
        current_workflow_id: str | None,
        parent_visibility: str,
    ) -> list[WorkflowValidationIssue]:
        issues: list[WorkflowValidationIssue] = []
        sub_nodes = [n for n in dsl.nodes if n.type == "subworkflow" and (n.subworkflow_id or "").strip()]
        if not sub_nodes:
            return issues
        for node in sub_nodes:
            target_id = (node.subworkflow_id or "").strip()
            if current_workflow_id and target_id == current_workflow_id:
                issues.append(
                    WorkflowValidationIssue(
                        "subworkflow_cycle",
                        "error",
                        "子工作流不能直接引用当前工作流自身",
                        node.id,
                    )
                )
                continue
            target_wf = self._repo.get_workflow(ctx, target_id) if self._repo is not None else None
            if target_wf is None or target_wf.archived:
                issues.append(
                    WorkflowValidationIssue(
                        "unavailable_subworkflow",
                        "error",
                        f"引用的子工作流 '{target_id}' 不存在或已归档",
                        node.id,
                    )
                )
                continue
            try:
                self._authorize_workflow_execute(ctx, target_wf)
            except AuthorizationError:
                issues.append(
                    WorkflowValidationIssue(
                        "unauthorized_subworkflow",
                        "error",
                        "当前账号无权执行该子工作流",
                        node.id,
                    )
                )
                continue
            if parent_visibility in {"tenant", "project"} and target_wf.visibility == "personal":
                issues.append(
                    WorkflowValidationIssue(
                        "unauthorized_subworkflow",
                        "error",
                        "组织或项目工作流不可引用个人私有工作流",
                        node.id,
                    )
                )
                continue
            # Detect transitive cycles and excessive nesting depth
            initial_path = (current_workflow_id, target_id) if current_workflow_id else (target_id,)
            stack: list[tuple[WorkflowRecord, tuple[str, ...]]] = [(target_wf, initial_path)]
            while stack:
                cur_wf, path = stack.pop()
                if len(path) - (1 if current_workflow_id else 0) > self._MAX_SUBWORKFLOW_DEPTH:
                    issues.append(
                        WorkflowValidationIssue(
                            "subworkflow_depth_exceeded",
                            "error",
                            f"子工作流嵌套层级超过上限（最多 {self._MAX_SUBWORKFLOW_DEPTH} 层）",
                            node.id,
                        )
                    )
                    break
                raw_nodes = (cur_wf.draft_dsl or {}).get("nodes") or []
                for rn in raw_nodes:
                    if not isinstance(rn, Mapping) or rn.get("type") != "subworkflow":
                        continue
                    nxt_id = str(rn.get("subworkflow_id") or "").strip()
                    if not nxt_id:
                        continue
                    if nxt_id in path:
                        issues.append(
                            WorkflowValidationIssue(
                                "subworkflow_cycle",
                                "error",
                                f"检测到子工作流循环引用（{' → '.join([*path, nxt_id])}）",
                                node.id,
                            )
                        )
                        stack.clear()
                        break
                    nxt_wf = self._repo.get_workflow(ctx, nxt_id) if self._repo is not None else None
                    if nxt_wf is not None:
                        stack.append((nxt_wf, (*path, nxt_id)))
        return issues

    def validate_dsl(
        self,
        ctx: TenantContext,
        raw_dsl: WorkflowDSL | Mapping[str, Any],
        *,
        visibility: str = "personal",
        project_id: str | None = None,
        current_workflow_id: str | None = None,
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
            except Exception as exc:  # noqa: BLE001
                logger.debug("workflow.validate_policy_lookup_failed", error_type=type(exc).__name__)

        has_connector_refs = any(
            node.type == "tool"
            or node.connector_id
            or any(ch.channel_type == "connector" and (ch.connector_id or ch.tool_name) for ch in node.notify_channels)
            for node in dsl.nodes
        )
        if has_connector_refs:
            try:
                tools = self.list_workflow_tools(
                    ctx,
                    project_id=project_id,
                    visibility=visibility,
                )
            except Exception:  # noqa: BLE001
                tools = []
            forbid_personal = visibility in {"tenant", "project"}
            for node in dsl.nodes:
                if node.type == "http_request":
                    if not node.connector_id:
                        continue
                    if self._connectors is None or not hasattr(self._connectors, "_repo"):
                        continue
                    inst = self._connectors._repo.get_installation(ctx, node.connector_id)
                    if inst is None or inst.revoked_at is not None or not inst.enabled:
                        issues.append(
                            WorkflowValidationIssue(
                                "unauthorized_connector",
                                "error",
                                "所选 HTTP 连接器不可用或已被撤销，请重新选择",
                                node.id,
                            )
                        )
                        continue
                    defn = self._connectors._repo.get_definition(ctx, inst.definition_id)
                    if defn is None or not defn.enabled:
                        issues.append(
                            WorkflowValidationIssue(
                                "unauthorized_connector",
                                "error",
                                "所选 HTTP 连接器定义已停用",
                                node.id,
                            )
                        )
                        continue
                    if defn.transport.value not in {"http_session", "http_api"}:
                        issues.append(
                            WorkflowValidationIssue(
                                "unauthorized_connector",
                                "error",
                                "网络请求节点仅支持绑定 Chrome 登录态或 HTTP API 类型连接器",
                                node.id,
                            )
                        )
                        continue
                    if forbid_personal and (
                        inst.scope.value == "personal"
                        or defn.transport.value == "http_session"
                        or defn.auth_type.value == "browser_session"
                    ):
                        issues.append(
                            WorkflowValidationIssue(
                                "unauthorized_connector",
                                "error",
                                "组织或项目共享工作流禁止绑定个人连接器或 Chrome 登录态，请改用项目或组织级 HTTP API 凭证",
                                node.id,
                            )
                        )
                        continue
                    if self._connectors.authorize_runtime(ctx, node.connector_id, project_id=project_id) is None:
                        issues.append(
                            WorkflowValidationIssue(
                                "connector_auth_warning",
                                "warning",
                                f"连接器「{defn.display_name}」当前未连接凭证或登录态已过期，运行前建议刷新凭证",
                                node.id,
                            )
                        )
                    continue
                if node.type == "tool" or node.connector_id:
                    cid = (node.connector_id or "").strip()
                    if cid.startswith(("slot:", "env:")):
                        if len(cid.split(":", 1)[1].strip()) == 0:
                            issues.append(WorkflowValidationIssue("unauthorized_connector", "error", "逻辑连接器槽位名称不能为空", node.id))
                    else:
                        available = [tool for tool in tools if tool["connector_id"] == cid]
                        if not available:
                            issues.append(WorkflowValidationIssue("unauthorized_connector", "error", "请选择可用的连接器", node.id))
                        elif node.type == "tool" and node.tool_name:
                            match = next((t for t in available if node.tool_name in {t["name"], t["remote_name"]}), None)
                            if match is None:
                                issues.append(WorkflowValidationIssue("unavailable_tool", "error", "该工具未授权或已被安全策略禁止", node.id))
                if node.type == "human_review":
                    for ch in node.notify_channels:
                        if ch.channel_type != "connector" or not ch.connector_id:
                            continue
                        if ch.connector_id.strip().startswith(("slot:", "env:")):
                            continue
                        available = [tool for tool in tools if tool["connector_id"] == ch.connector_id]
                        if not available:
                            issues.append(
                                WorkflowValidationIssue(
                                    "unauthorized_connector",
                                    "error",
                                    f"通知渠道「{ch.label or ch.connector_id}」所属连接器不可用或未授权",
                                    node.id,
                                )
                            )
                        elif ch.tool_name:
                            match = next((t for t in available if ch.tool_name in {t["name"], t["remote_name"]}), None)
                            if match is None:
                                issues.append(
                                    WorkflowValidationIssue(
                                        "unavailable_tool",
                                        "error",
                                        f"通知工具「{ch.tool_name}」未授权或已被安全策略禁止",
                                        node.id,
                                    )
                                )
        issues.extend(
            self._check_subworkflow_graph(
                ctx,
                dsl,
                current_workflow_id=current_workflow_id,
                parent_visibility=visibility,
            )
        )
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
        idempotency_key: str | None = None,
    ) -> tuple[WorkflowRecord, WorkflowValidationReport]:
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
        if any(n.type == "http_request" for n in parsed.nodes):
            raise ValueError("数据接口请求与网页采集节点当前已禁用，不可创建包含该节点的工作流")
        now = datetime.now(UTC)
        if idempotency_key:
            identity = compute_request_fingerprint(inputs={
                "tenant": ctx.tenant_id, "principal": ctx.principal_id, "workspace": workspace_id,
                "project": clean_pid, "visibility": visibility, "key": idempotency_key, "name": parsed.name,
            })
        else:
            identity = uuid.uuid4().hex
        rec = WorkflowRecord(
            workflow_id=f"wf_{identity[:20]}",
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
        try:
            created = self._repo.create_workflow(ctx, rec)
        except ResourceConflictError:
            if not idempotency_key:
                raise
            current = self.get_workflow(ctx, rec.workflow_id)
            if (current.archived or current.owner_principal_id != ctx.principal_id
                    or current.workspace_id != workspace_id or current.project_id != clean_pid
                    or current.visibility != visibility or current.draft_dsl != rec.draft_dsl):
                raise ResourceConflictError("同名草稿已变更，请查看当前版本后再修改。") from None
            return current, report
        audit(
            self._audits, ctx, "workflow.create", "workflow", created.workflow_id,
            metadata={"name": created.name, "valid": report.valid, "visibility": visibility, "project_id": clean_pid},
        )
        return created, report

    def get_workflow(self, ctx: TenantContext, workflow_id: str) -> WorkflowRecord:
        wf = self._repo.get_workflow(ctx, workflow_id)
        if wf is None:
            raise ResourceNotFoundError(f"Workflow '{workflow_id}' not found")
        return wf

    def get_workflow_detail(
        self, ctx: TenantContext, workflow_id: str
    ) -> tuple[WorkflowRecord, list[WorkflowVersionRecord], list[WorkflowScheduleRecord], dict[str, Any]]:
        wf = self.get_workflow(ctx, workflow_id)
        can_edit = self.can_edit_workflow(ctx, wf)
        activity = self._repo.list_activity(ctx, [workflow_id]).get(workflow_id)
        if activity is None:
            raise ResourceNotFoundError("Workflow unavailable")
        return (
            wf, self._repo.list_versions(ctx, workflow_id), self._repo.list_schedules(ctx, workflow_id=workflow_id),
            {"can_edit": can_edit, "can_delete": self.can_delete_workflow(ctx, wf), **_version_summary(activity, can_edit)},
        )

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
            linked_ids = visible_links(ctx, self._resource_links, ResourceType.WORKFLOW, project_id)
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
        if not workflows:
            return []
        projects = ProjectReferences.load(ctx, self._tenancy, self._resource_links, ResourceType.WORKFLOW)
        activity = self._repo.list_activity(ctx, [wf.workflow_id for wf in workflows])
        summaries = []
        for wf in workflows:
            item = activity.get(wf.workflow_id)
            if not item:
                continue
            nodes = (wf.draft_dsl or {}).get("nodes")
            if wf.visibility == "project":
                can_edit = projects.has_role(wf.project_id, ProjectRole.EDITOR)
            else:
                can_edit = self.can_edit_workflow(ctx, wf)
            summaries.append({
                "workflow": wf,
                "can_edit": can_edit,
                "can_delete": self.can_delete_workflow(ctx, wf, projects=projects),
                **projects.describe(wf.workflow_id, wf.project_id),
                "definition_status": "archived" if wf.archived else "published" if wf.published_version_id else "draft",
                **_version_summary(item, can_edit),
                "node_count": len(nodes) if isinstance(nodes, list) else 0,
                "schedule_id": item.schedule_id,
                "schedule_status": item.schedule_status,
                "schedule_timezone": item.schedule_timezone,
                "schedule_last_run_at": item.schedule_last_run_at.isoformat() if item.schedule_last_run_at else None,
                "trigger_type": "schedule" if item.schedule_status != "none" else "manual",
                "latest_trigger_type": item.latest_trigger_type,
                "cron_expr": item.cron_expr,
                "next_run_at": item.next_run_at.isoformat() if item.next_run_at else None,
                "latest_run_id": item.latest_run_id,
                "latest_run_status": item.latest_run_status,
                "latest_run_at": item.latest_run_at.isoformat() if item.latest_run_at else None,
                "active_run_count": item.active_run_count,
                "waiting_human_count": item.waiting_human_count,
            })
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
                if (conv.manager_kind == "user" and not conv.group_transcript and conv.status == "active"
                        and conv.owner_principal_id == ctx.principal_id and conv.workspace_id == wf.workspace_id
                        and conv.project_id == wf.project_id and conv.tenant_id == ctx.tenant_id
                        and any(b.branch_id == wf.source_branch_id and not b.archived for b in branches)):
                    return wf.source_conversation_id, wf.source_branch_id
            except (AuthorizationError, ResourceNotFoundError):
                pass

        self._authorize_workflow_write(ctx, wf)
        conv, default_branch = self._agent_runs.create_conversation(
            ctx,
            workspace_id=wf.workspace_id,
            title=f"工作流 · {wf.name}",
            project_id=wf.project_id,
        )
        self._repo.set_source_conversation(
            ctx, workflow_id, conversation_id=conv.conversation_id, branch_id=default_branch.branch_id,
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
        if wf.archived:
            raise AuthorizationError("Workflow is archived and read-only")
        parsed, report = self.validate_dsl(
            ctx, dsl, visibility=wf.visibility, project_id=wf.project_id, current_workflow_id=workflow_id
        )
        if parsed is None:
            raise ValueError("; ".join(i.message for i in report.issues if i.severity == "error") or "Invalid workflow DSL")
        existing_http_ids = {
            str(n.get("id"))
            for n in ((wf.draft_dsl or {}).get("nodes") or [])
            if isinstance(n, Mapping) and n.get("type") == "http_request"
        }
        for n in parsed.nodes:
            if n.type == "http_request" and n.id not in existing_http_ids:
                raise ValueError("数据接口请求与网页采集节点当前已禁用，不可新增")
        updated = self._repo.update_workflow_draft(
            ctx,
            workflow_id,
            name=parsed.name,
            description=parsed.description,
            draft_dsl=parsed.model_dump(mode="json"),
        )
        audit(self._audits, ctx, "workflow.update_draft", "workflow", workflow_id, metadata={"valid": report.valid})
        return updated, report

    def patch_workflow(
        self,
        ctx: TenantContext,
        workflow_id: str,
        operations: Sequence[Mapping[str, Any]],
        *,
        expected_updated_at: datetime | None = None,
    ) -> tuple[WorkflowRecord, WorkflowValidationReport, list[str]]:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow is archived and read-only")
        if expected_updated_at is not None and expected_updated_at != wf.updated_at:
            raise ResourceConflictError("草稿已更新，请重新查看后再修改。")
        current_dsl = WorkflowDSL.model_validate(wf.draft_dsl)
        patched_dsl, changes = apply_workflow_patch(current_dsl, operations)
        _, report = self.validate_dsl(
            ctx, patched_dsl, visibility=wf.visibility, project_id=wf.project_id, current_workflow_id=workflow_id
        )
        updated = self._repo.update_workflow_draft(
            ctx,
            workflow_id,
            name=patched_dsl.name,
            description=patched_dsl.description,
            draft_dsl=patched_dsl.model_dump(mode="json"),
            **({"expected_updated_at": expected_updated_at} if expected_updated_at is not None else {}),
        )
        audit(
            self._audits, ctx, "workflow.patch", "workflow", workflow_id,
            metadata={"changes": changes, "valid": report.valid},
        )
        return updated, report, changes

    def archive_workflow(self, ctx: TenantContext, workflow_id: str, *, archived: bool = True) -> WorkflowRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        return self._repo.set_workflow_archived(ctx, workflow_id, archived=archived)

    def delete_workflow(self, ctx: TenantContext, workflow_id: str, *, expected_updated_at: datetime) -> None:
        try:
            wf = self.get_workflow(ctx, workflow_id)
            if not self.can_delete_workflow(ctx, wf):
                raise AuthorizationError("没有删除此工作流的权限。")
            if wf.updated_at != expected_updated_at:
                raise ResourceConflictError("工作流已更新，请刷新后重新确认删除。")
            self._repo.delete_workflow(ctx, workflow_id, expected_updated_at=expected_updated_at)
        except (AuthorizationError, ResourceNotFoundError, ResourceConflictError) as exc:
            audit(
                self._audits, ctx, "workflow.delete", "workflow", workflow_id,
                outcome=AuditOutcome.DENY, metadata={"reason": type(exc).__name__},
            )
            raise
        audit(
            self._audits, ctx, "workflow.delete", "workflow", workflow_id,
            metadata={"visibility": wf.visibility, "updated_at": wf.updated_at.isoformat()},
        )

    def publish_workflow(self, ctx: TenantContext, workflow_id: str, *, name: str = "") -> WorkflowVersionRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow is archived and read-only")
        parsed, report = self.validate_dsl(
            ctx, wf.draft_dsl, visibility=wf.visibility, project_id=wf.project_id, current_workflow_id=workflow_id
        )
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
                    for raw_sk in (getattr(node, "skill_refs", None) or ()):
                        sk_key = (
                            str(raw_sk.get("skill_id") or raw_sk.get("slug") or "")
                            if isinstance(raw_sk, Mapping)
                            else str(raw_sk)
                        ).strip()
                        if not sk_key:
                            continue
                        sk_meta = catalog.get(sk_key)
                        if sk_meta and sk_meta.get("slug"):
                            slug = str(sk_meta["slug"])
                            pinned_skills[slug] = active_pins.get(slug) or str(sk_meta.get("active_version") or "")
                        elif sk_key in active_pins:
                            pinned_skills[sk_key] = active_pins[sk_key]
            except Exception as exc:  # noqa: BLE001
                logger.debug("workflow.publish_skill_pin_lookup_failed", workflow_id=workflow_id, error_type=type(exc).__name__)
        if pinned_skills:
            meta = dict(dsl_snapshot.get("metadata") or {})
            meta["pinned_skill_versions"] = pinned_skills
            dsl_snapshot["metadata"] = meta

        clean_name = (name or "").strip()[:120]
        version = WorkflowVersionRecord(
            version_id=f"wfv_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            workflow_id=workflow_id,
            version_num=wf.latest_version_num + 1,
            dsl=dsl_snapshot,
            dsl_hash=parsed.canonical_hash(),
            created_by=ctx.principal_id,
            created_at=datetime.now(UTC),
            name=clean_name,
        )
        published = self._repo.publish_version(ctx, workflow_id, version)
        audit(
            self._audits, ctx, "workflow.publish", "workflow_version", published.version_id,
            metadata={"version_num": published.version_num, "name": published.name, "pinned_skill_count": len(pinned_skills)},
        )
        return published

    def rename_version(
        self,
        ctx: TenantContext,
        workflow_id: str,
        version_id: str,
        *,
        name: str,
    ) -> WorkflowVersionRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        ver = self._repo.get_version(ctx, version_id)
        if ver is None or ver.workflow_id != workflow_id:
            raise ResourceNotFoundError(f"Workflow version '{version_id}' not found")
        clean_name = (name or "").strip()[:120]
        updated = self._repo.update_version_name(ctx, version_id, name=clean_name)
        audit(
            self._audits, ctx, "workflow.version.rename", "workflow_version", version_id,
            metadata={"workflow_id": workflow_id, "version_num": updated.version_num, "name": clean_name},
        )
        return updated

    # ------------------------------------------------------------------
    # Environment Configs, Applications, Deployments, Fixed-Version API & Keys
    # ------------------------------------------------------------------

    _VERSION_REF_RE = re.compile(r"^v(\d+)-([a-fA-F0-9]{8,64})$")
    _VALID_API_KEY_SCOPES = frozenset({"invoke", "read_run", "read_events", "respond_review"})
    _DEFAULT_API_KEY_SCOPES = ("invoke", "read_run")
    _VALID_ENVIRONMENTS = frozenset({"debug", "test", "prod", "legacy"})
    _DEPLOYABLE_ENVIRONMENTS = frozenset({"test", "prod"})

    def update_environment_configs(
        self,
        ctx: TenantContext,
        workflow_id: str,
        environment_configs: Mapping[str, Any],
    ) -> WorkflowRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        normalized: dict[str, Any] = {}
        for env_key in ("debug", "test", "prod"):
            raw_cfg = environment_configs.get(env_key)
            if not isinstance(raw_cfg, Mapping):
                continue
            raw_bindings = raw_cfg.get("connector_bindings")
            bindings = (
                {
                    str(k).strip(): str(v).strip()
                    for k, v in raw_bindings.items()
                    if str(k).strip() and str(v).strip()
                }
                if isinstance(raw_bindings, Mapping)
                else {}
            )
            raw_policy = raw_cfg.get("policy")
            policy = dict(raw_policy) if isinstance(raw_policy, Mapping) else {}
            normalized[env_key] = {"connector_bindings": bindings, "policy": policy}
        updated = self._repo.update_workflow_environments(ctx, workflow_id, environment_configs=normalized)
        audit(
            self._audits,
            ctx,
            "workflow.environments.update",
            "workflow",
            workflow_id,
            metadata={"environments": sorted(normalized.keys())},
        )
        return updated

    def create_application(
        self,
        ctx: TenantContext,
        workflow_id: str,
        *,
        name: str,
        description: str = "",
    ) -> WorkflowApplicationRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow is archived")
        clean_name = (name or "").strip()[:100]
        if not clean_name:
            raise ValueError("应用名称不能为空")
        now = datetime.now(UTC)
        rec = WorkflowApplicationRecord(
            application_id=f"wfa_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            workspace_id=wf.workspace_id,
            project_id=wf.project_id,
            workflow_id=workflow_id,
            name=clean_name,
            description=(description or "").strip()[:400],
            status="active",
            created_by=ctx.principal_id,
            created_at=now,
            updated_at=now,
        )
        created = self._repo.create_application(ctx, rec)
        audit(
            self._audits,
            ctx,
            "workflow.application.create",
            "workflow_application",
            created.application_id,
            metadata={"workflow_id": workflow_id, "name": clean_name},
        )
        return created

    def list_applications(self, ctx: TenantContext, workflow_id: str) -> list[WorkflowApplicationRecord]:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        if not hasattr(self._repo, "list_applications"):
            return []
        return self._repo.list_applications(ctx, workflow_id)

    def create_deployment(
        self,
        ctx: TenantContext,
        workflow_id: str,
        *,
        version_id: str,
        environment: str,
        application_ids: Sequence[str] = (),
        connector_bindings: Mapping[str, str] | None = None,
        execution_policy: Mapping[str, Any] | None = None,
    ) -> WorkflowDeploymentRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow is archived")
        clean_env = (environment or "").strip().lower()
        if clean_env not in self._DEPLOYABLE_ENVIRONMENTS:
            raise ValueError("部署环境仅支持 'test' 或 'prod'")
        ver = self._repo.get_version(ctx, (version_id or "").strip())
        if ver is None or ver.workflow_id != workflow_id:
            raise ResourceNotFoundError(f"Workflow version '{version_id}' not found")
        clean_app_ids: list[str] = []
        for aid in dict.fromkeys(str(a).strip() for a in (application_ids or ()) if str(a).strip()):
            app = self._repo.get_application(ctx, aid)
            if app is None or app.workflow_id != workflow_id:
                raise ResourceNotFoundError(f"Workflow application '{aid}' not found")
            clean_app_ids.append(aid)
        default_env_cfg = (wf.environment_configs or {}).get(clean_env)
        default_bindings = (
            dict(default_env_cfg.get("connector_bindings") or {})
            if isinstance(default_env_cfg, Mapping)
            else {}
        )
        merged_bindings = {
            **default_bindings,
            **(
                {str(k).strip(): str(v).strip() for k, v in connector_bindings.items() if str(k).strip() and str(v).strip()}
                if isinstance(connector_bindings, Mapping)
                else {}
            ),
        }
        now = datetime.now(UTC)
        dep = WorkflowDeploymentRecord(
            deployment_id=f"wfd_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            workspace_id=wf.workspace_id,
            project_id=wf.project_id,
            workflow_id=workflow_id,
            version_id=ver.version_id,
            environment=clean_env,  # type: ignore[arg-type]
            status="active",
            connector_config_version=1,
            connector_bindings=merged_bindings,
            execution_policy=dict(execution_policy or {}),
            created_by=ctx.principal_id,
            created_at=now,
            updated_at=now,
        )
        created = self._repo.create_deployment(ctx, dep, application_ids=clean_app_ids)
        audit(
            self._audits,
            ctx,
            "workflow.deployment.create",
            "workflow_deployment",
            created.deployment_id,
            metadata={
                "workflow_id": workflow_id,
                "version_id": ver.version_id,
                "version_num": ver.version_num,
                "environment": clean_env,
                "application_ids": clean_app_ids,
            },
        )
        return created

    def list_deployment_views(self, ctx: TenantContext, workflow_id: str) -> list[dict[str, Any]]:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        if not hasattr(self._repo, "list_deployments"):
            return []
        deps = self._repo.list_deployments(ctx, workflow_id)
        versions = {v.version_id: v for v in self._repo.list_versions(ctx, workflow_id)}
        out: list[dict[str, Any]] = []
        for d in deps:
            ver = versions.get(d.version_id)
            apps = self._repo.list_deployment_applications(ctx, d.deployment_id)
            stats = self._repo.get_deployment_stats(ctx, d.deployment_id)
            out.append(
                {
                    "deployment_id": d.deployment_id,
                    "tenant_id": d.tenant_id,
                    "workspace_id": d.workspace_id,
                    "project_id": d.project_id,
                    "workflow_id": d.workflow_id,
                    "version_id": d.version_id,
                    "version_num": ver.version_num if ver else None,
                    "version_name": ver.name if ver else "",
                    "short_hash": short_version_hash(ver.dsl_hash) if ver else "",
                    "version_ref": version_ref_slug(ver.version_num, ver.dsl_hash) if ver else "",
                    "environment": d.environment,
                    "status": d.status,
                    "connector_config_version": d.connector_config_version,
                    "connector_bindings": dict(d.connector_bindings or {}),
                    "execution_policy": dict(d.execution_policy or {}),
                    "applications": apps,
                    "stats": stats,
                    "created_by": d.created_by,
                    "created_at": d.created_at,
                    "updated_at": d.updated_at,
                }
            )
        return out

    def update_deployment(
        self,
        ctx: TenantContext,
        workflow_id: str,
        deployment_id: str,
        *,
        status: str | None = None,
        connector_bindings: Mapping[str, str] | None = None,
        application_ids: Sequence[str] | None = None,
    ) -> WorkflowDeploymentRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        dep = self._repo.get_deployment(ctx, deployment_id)
        if dep is None or dep.workflow_id != workflow_id:
            raise ResourceNotFoundError(f"Workflow deployment '{deployment_id}' not found")
        clean_status = None
        if status is not None:
            clean_status = status.strip().lower()
            if clean_status not in {"active", "paused", "retired"}:
                raise ValueError("部署状态仅支持 active / paused / retired")
        clean_app_ids = None
        if application_ids is not None:
            clean_app_ids = []
            for aid in dict.fromkeys(str(a).strip() for a in application_ids if str(a).strip()):
                app = self._repo.get_application(ctx, aid)
                if app is None or app.workflow_id != workflow_id:
                    raise ResourceNotFoundError(f"Workflow application '{aid}' not found")
                clean_app_ids.append(aid)
        clean_bindings = (
            {str(k).strip(): str(v).strip() for k, v in connector_bindings.items() if str(k).strip() and str(v).strip()}
            if connector_bindings is not None
            else None
        )
        updated = self._repo.update_deployment(
            ctx,
            deployment_id,
            status=clean_status,
            connector_bindings=clean_bindings,
            application_ids=clean_app_ids,
        )
        audit(
            self._audits,
            ctx,
            "workflow.deployment.update",
            "workflow_deployment",
            deployment_id,
            metadata={"workflow_id": workflow_id, "status": updated.status, "connector_config_version": updated.connector_config_version},
        )
        return updated

    def resolve_version_by_ref(
        self,
        ctx: TenantContext,
        workflow_id: str,
        version_ref: str,
    ) -> tuple[WorkflowRecord, WorkflowVersionRecord]:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_execute(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow is archived")
        match = self._VERSION_REF_RE.match((version_ref or "").strip())
        if not match:
            raise ValueError("版本号与哈希格式无效，应为 v{版本号}-{哈希前缀}（例如 v1-a1b2c3d4e5f6）")
        version_num = int(match.group(1))
        provided_hash = match.group(2).lower()
        ver = self._repo.get_version_by_num(ctx, workflow_id, version_num)
        if ver is None:
            raise ResourceNotFoundError(f"工作流版本 v{version_num} 不存在")
        expected_prefix = (ver.dsl_hash or "").strip().lower()[: len(provided_hash)]
        if not expected_prefix or not hmac.compare_digest(expected_prefix, provided_hash):
            raise ResourceConflictError(
                f"版本 v{version_num} 的哈希校验不匹配（期望前缀 {short_version_hash(ver.dsl_hash)}），请核对接入地址"
            )
        return wf, ver

    def _validate_api_key_scopes(self, scopes: Sequence[str] | None) -> list[str]:
        if scopes is None:
            return list(self._DEFAULT_API_KEY_SCOPES)
        resolved: list[str] = []
        invalid: list[str] = []
        for raw in scopes:
            clean = str(raw).strip()
            if not clean:
                continue
            if clean not in self._VALID_API_KEY_SCOPES:
                invalid.append(clean)
            elif clean not in resolved:
                resolved.append(clean)
        if invalid:
            raise ValueError(f"包含无效的接口权限作用域：{', '.join(invalid)}")
        if not resolved:
            raise ValueError("至少需要选择一个有效的接口权限作用域")
        return resolved

    def create_api_key(
        self,
        ctx: TenantContext,
        workflow_id: str,
        *,
        name: str,
        pinned_version_id: str | None = None,
        deployment_id: str | None = None,
        application_id: str | None = None,
        scopes: Sequence[str] | None = None,
        expires_in_days: int | None = None,
        allowed_delegated_approvers: Sequence[str] | None = None,
    ) -> tuple[WorkflowApiKeyRecord, str]:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow is archived")
        clean_name = (name or "").strip()[:80]
        if not clean_name:
            raise ValueError("API Key 名称不能为空")
        resolved_scopes = self._validate_api_key_scopes(scopes)

        clean_dep_id = (deployment_id or "").strip() or None
        clean_app_id = (application_id or "").strip() or None
        clean_pvid = (pinned_version_id or "").strip() or None
        resolved_env: WorkflowEnvironment | None = None
        key_kind = "legacy"

        if clean_dep_id is not None:
            if not hasattr(self._repo, "get_deployment"):
                raise RuntimeError("Deployment repository is unavailable")
            dep = self._repo.get_deployment(ctx, clean_dep_id)
            if dep is None or dep.workflow_id != workflow_id:
                raise ResourceNotFoundError(f"Workflow deployment '{clean_dep_id}' not found")
            if dep.environment not in self._DEPLOYABLE_ENVIRONMENTS:
                raise ValueError("部署级 API Key 仅支持绑定 test 或 prod 环境部署")
            if not clean_app_id:
                raise ValueError("绑定部署的 API Key 必须同时指定应用（application_id）")
            app = self._repo.get_application(ctx, clean_app_id)
            if app is None or app.workflow_id != workflow_id or app.status != "active":
                raise ResourceNotFoundError(f"Active workflow application '{clean_app_id}' not found")
            if clean_pvid and clean_pvid != dep.version_id:
                raise ValueError("指定的 pinned_version_id 与部署所绑定的不可变版本不一致")
            clean_pvid = dep.version_id
            resolved_env = dep.environment
            key_kind = "deployment"
            self._repo.bind_application_to_deployment(
                ctx, deployment_id=clean_dep_id, application_id=clean_app_id, allowed_scopes=resolved_scopes
            )
        else:
            if clean_pvid is None:
                raise ValueError("必须绑定固定版本（pinned_version_id）或部署（deployment_id），禁止创建未锁版全版本通行 Key")
            ver = self._repo.get_version(ctx, clean_pvid)
            if ver is None or ver.workflow_id != workflow_id:
                raise ResourceNotFoundError(f"Workflow version '{clean_pvid}' not found")

        clean_delegated: list[str] | None = None
        if allowed_delegated_approvers is not None:
            clean_delegated = list(
                dict.fromkeys(str(p).strip() for p in allowed_delegated_approvers if str(p).strip())
            )
        if "respond_review" in resolved_scopes and clean_delegated is not None and not clean_delegated:
            raise ValueError("授予 respond_review 权限时，若指定委托审批人白名单则不可为空")

        now = datetime.now(UTC)
        expires_at = None
        if expires_in_days is not None:
            if expires_in_days < 1 or expires_in_days > 3650:
                raise ValueError("过期天数必须在 1 到 3650 之间")
            expires_at = now + timedelta(days=int(expires_in_days))

        raw_key = f"dap_wf_{secrets.token_urlsafe(32)}"
        key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        rec = WorkflowApiKeyRecord(
            api_key_id=f"wfk_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            workflow_id=workflow_id,
            pinned_version_id=clean_pvid,
            name=clean_name,
            key_prefix=raw_key[:16],
            key_hash=key_hash,
            scopes=resolved_scopes,
            created_by=ctx.principal_id,
            expires_at=expires_at,
            last_used_at=None,
            revoked_at=None,
            created_at=now,
            deployment_id=clean_dep_id,
            application_id=clean_app_id,
            environment=resolved_env,
            key_kind=key_kind,
            rotated_from_key_id=None,
            allowed_delegated_approvers=clean_delegated,
        )
        created = self._repo.create_api_key(ctx, rec)
        audit(
            self._audits,
            ctx,
            "workflow.api_key.create",
            "workflow_api_key",
            created.api_key_id,
            metadata={
                "workflow_id": workflow_id,
                "name": clean_name,
                "pinned_version_id": clean_pvid,
                "deployment_id": clean_dep_id,
                "application_id": clean_app_id,
                "environment": resolved_env,
                "scopes": created.scopes,
                "expires_at": expires_at.isoformat() if expires_at else None,
            },
        )
        return created, raw_key

    def rotate_api_key(
        self,
        ctx: TenantContext,
        workflow_id: str,
        api_key_id: str,
        *,
        name: str | None = None,
        expires_in_days: int | None = None,
        revoke_old: bool = False,
    ) -> tuple[WorkflowApiKeyRecord, str]:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        old = (
            self._repo.get_api_key(ctx, workflow_id, api_key_id)
            if hasattr(self._repo, "get_api_key")
            else next((k for k in self._repo.list_api_keys(ctx, workflow_id) if k.api_key_id == api_key_id), None)
        )
        if old is None:
            raise ResourceNotFoundError(f"Workflow API key '{api_key_id}' not found")
        if old.revoked_at is not None:
            raise ResourceConflictError("已吊销的 API Key 不可轮换，请创建新密钥")
        if old.pinned_version_id is None:
            raise ValueError("存量未锁版 API Key 不可直接轮换，请先绑定固定部署与版本")

        now = datetime.now(UTC)
        expires_at = old.expires_at
        if expires_in_days is not None:
            if expires_in_days < 1 or expires_in_days > 3650:
                raise ValueError("过期天数必须在 1 到 3650 之间")
            expires_at = now + timedelta(days=int(expires_in_days))

        raw_key = f"dap_wf_{secrets.token_urlsafe(32)}"
        key_hash = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        new_name = (name or "").strip()[:80] or f"{old.name} (rotated)"[:80]
        rec = WorkflowApiKeyRecord(
            api_key_id=f"wfk_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            workflow_id=workflow_id,
            pinned_version_id=old.pinned_version_id,
            name=new_name,
            key_prefix=raw_key[:16],
            key_hash=key_hash,
            scopes=list(old.scopes),
            created_by=ctx.principal_id,
            expires_at=expires_at,
            last_used_at=None,
            revoked_at=None,
            created_at=now,
            deployment_id=old.deployment_id,
            application_id=old.application_id,
            environment=old.environment,
            key_kind=old.key_kind,
            rotated_from_key_id=old.api_key_id,
            allowed_delegated_approvers=(
                list(old.allowed_delegated_approvers) if old.allowed_delegated_approvers is not None else None
            ),
        )
        created = self._repo.create_api_key(ctx, rec)
        if revoke_old:
            self._repo.revoke_api_key(ctx, workflow_id, old.api_key_id)
        audit(
            self._audits,
            ctx,
            "workflow.api_key.rotate",
            "workflow_api_key",
            created.api_key_id,
            metadata={
                "workflow_id": workflow_id,
                "rotated_from_key_id": old.api_key_id,
                "deployment_id": created.deployment_id,
                "application_id": created.application_id,
                "revoked_old": revoke_old,
            },
        )
        return created, raw_key

    def bind_legacy_api_key(
        self,
        ctx: TenantContext,
        workflow_id: str,
        api_key_id: str,
        *,
        deployment_id: str,
        application_id: str,
    ) -> WorkflowApiKeyRecord:
        """Explicitly migrate a legacy unpinned or unbound API key to a concrete deployment + application."""
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        dep = self._repo.get_deployment(ctx, deployment_id)
        if dep is None or dep.workflow_id != workflow_id:
            raise ResourceNotFoundError(f"Workflow deployment '{deployment_id}' not found")
        app = self._repo.get_application(ctx, application_id)
        if app is None or app.workflow_id != workflow_id or app.status != "active":
            raise ResourceNotFoundError(f"Active workflow application '{application_id}' not found")
        self._repo.bind_application_to_deployment(ctx, deployment_id=deployment_id, application_id=application_id)
        bound = self._repo.bind_api_key(
            ctx,
            workflow_id,
            api_key_id,
            pinned_version_id=dep.version_id,
            deployment_id=dep.deployment_id,
            application_id=app.application_id,
            environment=dep.environment,
            key_kind="deployment",
        )
        audit(
            self._audits,
            ctx,
            "workflow.api_key.bind_deployment",
            "workflow_api_key",
            api_key_id,
            metadata={
                "workflow_id": workflow_id,
                "deployment_id": dep.deployment_id,
                "application_id": app.application_id,
                "version_id": dep.version_id,
                "environment": dep.environment,
            },
        )
        return bound

    def list_api_keys(self, ctx: TenantContext, workflow_id: str) -> list[WorkflowApiKeyRecord]:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        return self._repo.list_api_keys(ctx, workflow_id)

    def revoke_api_key(self, ctx: TenantContext, workflow_id: str, api_key_id: str) -> WorkflowApiKeyRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        revoked = self._repo.revoke_api_key(ctx, workflow_id, api_key_id)
        audit(
            self._audits,
            ctx,
            "workflow.api_key.revoke",
            "workflow_api_key",
            api_key_id,
            metadata={"workflow_id": workflow_id},
        )
        return revoked

    def _touch_api_key_used_safe(self, ctx: TenantContext, api_key_id: str, now: datetime) -> None:
        try:
            fn = self._repo.touch_api_key_used
            params = list(inspect.signature(fn).parameters.values())
            if len(params) >= 3:
                fn(ctx, api_key_id, now)
            else:
                fn(api_key_id, now)
        except Exception as exc:  # noqa: BLE001
            logger.debug("workflow.api_key_touch_failed", api_key_id=api_key_id, error_type=type(exc).__name__)

    def authenticate_api_key(
        self,
        raw_key: str,
        *,
        workflow_id: str,
        required_scope: str = "invoke",
        version_id: str | None = None,
    ) -> tuple[TenantContext, WorkflowApiKeyRecord]:
        clean = (raw_key or "").strip()
        if not clean.startswith("dap_wf_"):
            raise AuthenticationError("无效的工作流 API Key 格式")
        key_hash = hashlib.sha256(clean.encode("utf-8")).hexdigest()
        rec = self._repo.lookup_api_key_by_hash(key_hash)
        if rec is None:
            raise AuthenticationError("工作流 API Key 无效或不存在")
        if rec.revoked_at is not None:
            raise AuthenticationError("工作流 API Key 已被吊销")
        now = datetime.now(UTC)
        if rec.expires_at is not None and rec.expires_at <= now:
            raise AuthenticationError("工作流 API Key 已过期")
        if rec.workflow_id != workflow_id:
            raise AuthorizationError("该 API Key 无权调用此工作流")
        if rec.pinned_version_id is None:
            raise AuthorizationError("存量未锁版 API Key 已被停用，请先显式绑定部署与固定版本或轮换为新密钥")
        if version_id is not None and rec.pinned_version_id != version_id:
            raise AuthorizationError("该 API Key 已锁定至其他固定版本，无权访问当前版本")
        if required_scope and required_scope not in rec.scopes:
            raise AuthorizationError(f"该 API Key 缺少所需权限作用域 '{required_scope}'")
        if not self._resolve_context:
            raise AuthenticationError("No execution context resolver configured")
        ctx = self._resolve_context(rec.created_by, rec.tenant_id)
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_execute(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow is archived")
        if rec.deployment_id and hasattr(self._repo, "get_deployment"):
            dep = self._repo.get_deployment(ctx, rec.deployment_id)
            if dep is None or dep.workflow_id != workflow_id:
                raise AuthorizationError("该 API Key 关联的部署不存在或归属不匹配")
            if dep.version_id != rec.pinned_version_id or dep.environment != rec.environment:
                raise AuthorizationError("该 API Key 与部署的版本/环境绑定不一致")
            if required_scope == "invoke" and dep.status != "active":
                raise AuthorizationError(f"部署当前状态为 {dep.status}，已暂停受理新调用（既有实例查询与事件同步不受影响）")
            if (
                rec.application_id
                and hasattr(self._repo, "is_application_bound_to_deployment")
                and not self._repo.is_application_bound_to_deployment(
                    ctx, deployment_id=rec.deployment_id, application_id=rec.application_id
                )
            ):
                raise AuthorizationError("该 API Key 所属应用已被停用或解除部署绑定")
        self._touch_api_key_used_safe(ctx, rec.api_key_id, now)
        return ctx, rec

    def assert_api_run_access(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str,
        ver: WorkflowVersionRecord,
        run: WorkflowRunRecord,
        api_key: WorkflowApiKeyRecord | None,
    ) -> None:
        """Enforce strict 8-tuple ownership check (channel, tenant, workflow, non-null version, deployment, application, env, run)."""
        if run.tenant_id != ctx.tenant_id or run.workflow_id != workflow_id:
            raise AuthorizationError("运行实例不属于当前工作流或租户")
        if execution_channel_of(run.trigger_type) != "external_api":
            raise AuthorizationError("该运行实例属于平台内运行，禁止通过外部版本 API 访问或操作")
        if not run.version_id or run.version_id != ver.version_id:
            raise AuthorizationError("运行实例版本为空或与当前工作流固定版本不匹配")
        if api_key is not None:
            if api_key.pinned_version_id != ver.version_id:
                raise AuthorizationError("该 API Key 已锁定至其他固定版本")
            if api_key.deployment_id:
                if run.deployment_id != api_key.deployment_id:
                    raise AuthorizationError("无权访问其他部署的运行实例")
                if api_key.application_id and run.application_id != api_key.application_id:
                    raise AuthorizationError("无权访问其他应用的运行实例")
                if run.environment != api_key.environment:
                    raise AuthorizationError("无权跨环境访问运行实例")
            else:
                # Legacy pinned key without deployment cannot see isolated deployment/app runs
                if run.deployment_id is not None or run.application_id is not None:
                    raise AuthorizationError("传统密钥无权访问已绑定部署/应用的隔离运行实例")
                if api_key.environment in {"test", "prod"} and run.environment != api_key.environment:
                    raise AuthorizationError("无权跨环境访问运行实例")

    def assert_api_task_access(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str,
        ver: WorkflowVersionRecord,
        task: WorkflowApprovalTaskRecord,
        api_key: WorkflowApiKeyRecord | None,
    ) -> WorkflowRunRecord:
        run = self.get_run(ctx, task.workflow_run_id)
        self.assert_api_run_access(ctx, workflow_id=workflow_id, ver=ver, run=run, api_key=api_key)
        if task.workflow_id != workflow_id or task.tenant_id != ctx.tenant_id:
            raise AuthorizationError("审批任务归属不匹配")
        return run

    def upload_api_input_file(
        self,
        ctx: TenantContext,
        workflow_id: str,
        *,
        filename: str,
        content_type: str,
        data: bytes,
    ) -> dict[str, Any]:
        if self._files is None:
            raise RuntimeError("File service is unavailable")
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_execute(ctx, wf)
        shared_workflow = wf.visibility in {"project", "tenant"}
        upload_kwargs: dict[str, Any] = {
            "workspace_id": wf.workspace_id,
            "filename": (filename or "upload.bin")[:180],
            "content_type": content_type or "application/octet-stream",
            "data": data,
            "source": "upload",
        }
        if shared_workflow and "authorized_project_write" in inspect.signature(self._files.upload_file).parameters:
            upload_kwargs["authorized_project_write"] = True
        stored = self._files.upload_file(ctx, **upload_kwargs)
        return {
            "file_id": stored.file_id,
            "filename": stored.filename,
            "content_type": stored.content_type,
            "size_bytes": stored.size_bytes,
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    def download_api_run_file(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str,
        ver: WorkflowVersionRecord,
        workflow_run_id: str,
        file_id: str,
        api_key: WorkflowApiKeyRecord | None = None,
    ) -> tuple[Any, bytes]:
        if self._files is None:
            raise RuntimeError("File service is unavailable")
        run, nodes = self.get_run_detail(ctx, workflow_run_id)
        self.assert_api_run_access(ctx, workflow_id=workflow_id, ver=ver, run=run, api_key=api_key)
        allowed_fids: set[str] = set()
        if isinstance(run.inputs, Mapping):
            for item in run.inputs.get("_files") or ():
                if isinstance(item, Mapping) and item.get("file_id"):
                    allowed_fids.add(str(item["file_id"]))
            for val in run.inputs.values():
                if isinstance(val, str) and val.startswith("fil_"):
                    allowed_fids.add(val)
        if isinstance(run.outputs, Mapping):
            for item in run.outputs.get("response_files") or ():
                if isinstance(item, Mapping) and item.get("file_id"):
                    allowed_fids.add(str(item["file_id"]))
            for fid in run.outputs.get("artifact_ids") or ():
                allowed_fids.add(str(fid))
        for nr in nodes:
            for fid in nr.artifact_ids or ():
                allowed_fids.add(str(fid))
        if file_id not in allowed_fids:
            raise AuthorizationError("该文件未关联至当前授权的运行实例")
        return self._files.download_file(ctx, file_id)

    def build_version_contract_schema(
        self,
        ctx: TenantContext,
        workflow_id: str,
        version_ref: str,
        *,
        resolved: tuple[WorkflowRecord, WorkflowVersionRecord] | None = None,
    ) -> dict[str, Any]:
        wf, ver = resolved if resolved is not None else self.resolve_version_by_ref(ctx, workflow_id, version_ref)
        dsl = WorkflowDSL.model_validate(ver.dsl)
        output_nodes = [n for n in dsl.nodes if n.type == "output"]
        primary_out = output_nodes[-1] if output_nodes else None
        out_contract = (
            primary_out.output_contract
            if (primary_out is not None and primary_out.output_contract is not None)
            else WorkflowIOContract(format="json", xml_root="response", carry_files=False, file_transfer_mode="file_id")
        )
        output_fields = primary_out.output_fields if primary_out is not None else {}
        ref_slug = version_ref_slug(ver.version_num, ver.dsl_hash)
        base_path = f"/api/v1/workflows/{workflow_id}/versions/{ref_slug}"
        endpoint_path = version_invoke_path(workflow_id, ver.version_num, ver.dsl_hash)

        sample_data = (
            {
                fname: sample_value_for_type(fspec.type, fname, fspec.default)
                for fname, fspec in output_fields.items()
            }
            if output_fields
            else {"output": "执行完成结果"}
        )
        sample_envelope: dict[str, Any] = {
            "run_id": "wfr_example000000000001",
            "workflow_id": workflow_id,
            "version": f"v{ver.version_num}",
            "dsl_hash": short_version_hash(ver.dsl_hash),
            "execution_channel": "external_api",
            "status": "COMPLETED",
            "status_text": "审批已通过",
            "revision": 4,
            "business_key": "OA-PO-2026-0001",
            "environment": "prod",
            "current_steps": [],
            "next_tasks": [],
            "closed_task_ids": [],
            "commands": [],
            "next_poll_after": None,
            "data": sample_data,
        }
        if out_contract.carry_files:
            sample_envelope["files"] = [
                {
                    "file_id": "fil_example001",
                    "filename": "result.pdf",
                    "content_type": "application/pdf",
                    "size_bytes": 10240,
                    "download_url": f"{base_path}/runs/wfr_example000000000001/files/fil_example001",
                }
            ]
        sample_response = (
            serialize_to_xml(sample_envelope, root_tag=out_contract.xml_root or "response")
            if out_contract.format == "xml"
            else json.dumps(sample_envelope, ensure_ascii=False, indent=2)
        )
        masking_nodes = [
            {
                "node_id": n.id,
                "title": n.title or n.id,
                "node_type": n.type,
                "apply_to": list(n.masking_policy.apply_to),
                "strategy": n.masking_policy.strategy,
                "presets": list(n.masking_policy.presets),
                "target_fields": list(n.masking_policy.target_fields),
            }
            for n in dsl.nodes
            if n.masking_policy is not None and n.masking_policy.enabled
        ]
        return {
            "contract_version": "1.2",
            "workflow_id": workflow_id,
            "workflow_name": wf.name,
            "version_id": ver.version_id,
            "version_num": ver.version_num,
            "version_name": ver.name,
            "dsl_hash": ver.dsl_hash,
            "short_hash": short_version_hash(ver.dsl_hash),
            "version_ref": ref_slug,
            "endpoint_path": endpoint_path,
            "run_status_path": f"{base_path}/runs/{{run_id}}",
            "run_approvals_path": f"{base_path}/runs/{{run_id}}/approvals",
            "run_files_path": f"{base_path}/runs/{{run_id}}/files/{{file_id}}",
            "tasks_path": f"{base_path}/tasks",
            "task_complete_path": f"{base_path}/tasks/{{task_id}}/complete",
            "events_path": f"{base_path}/events",
            "reconcile_path": f"{base_path}/reconcile",
            "review_respond_path": f"{base_path}/runs/{{run_id}}/nodes/{{node_id}}/respond",
            "input_contract": dsl.input_contract.model_dump(mode="json"),
            "inputs": {k: v.model_dump(mode="json") for k, v in dsl.inputs.items()},
            "output_contract": out_contract.model_dump(mode="json"),
            "output_fields": {k: v.model_dump(mode="json") for k, v in output_fields.items()},
            "masking_nodes": masking_nodes,
            "permissions": {
                "default_scopes": list(self._DEFAULT_API_KEY_SCOPES),
                "available_scopes": sorted(self._VALID_API_KEY_SCOPES),
                "respond_review_requires_actor_identity": True,
                "headers": {
                    "api_key": "X-Workflow-Api-Key",
                    "idempotency_key": "Idempotency-Key",
                    "business_key": "X-Business-Key",
                    "external_actor_id": "X-External-Actor-Id",
                    "external_actor_label": "X-External-Actor-Label",
                    "delegated_approver": "X-Delegated-Approver-Id",
                },
            },
            "statuses": [s.value for s in WorkflowRunStatus],
            "errors": {
                "400": "无效游标或请求参数错误",
                "401": "缺少或无效的认证凭证 / Key 已吊销或过期",
                "403": "越权访问（跨租户、跨应用、跨环境、错版本或缺少作用域）",
                "404": "工作流、版本、运行实例或待办任务不存在",
                "409": "幂等键负载冲突、版本哈希不匹配、revision 冲突或审批任务已处理",
                "410": "增量事件游标已过保留期，需调用 /reconcile 获取一致性快照与 resume_cursor",
                "422": "报文格式（JSON/Safe-XML）或入参契约校验失败",
                "429": "触发配额或频率限制，遵循 Retry-After 重试",
            },
            "idempotency": {
                "header": "Idempotency-Key",
                "business_key_header": "X-Business-Key",
                "scope": "(tenant_id, workflow_id, deployment_id, application_id, environment, operation, idempotency_key)",
                "conflict_status": 409,
                "legacy_without_key": "未携带 Idempotency-Key 时仍兼容受理，但不提供重试去重保证",
            },
            "cursor_contract": {
                "endpoint": f"{base_path}/events?cursor=<opaque>&limit=100",
                "reconcile_endpoint": f"{base_path}/reconcile?limit=100&offset=0",
                "delivery": "at_least_once",
                "dedup_field": "event_id",
                "poll_guidance": {
                    "has_more_true": "立即翻页拉取下一页",
                    "idle_events_seconds": [10, 30],
                    "single_run_running_seconds": [3, 5],
                    "single_run_waiting_seconds": [30, 120],
                    "single_run_terminal": "停止轮询",
                },
            },
            "sample_request": build_sample_request(
                dsl.inputs, fmt=dsl.input_contract.format, xml_root=dsl.input_contract.xml_root or "request"
            ),
            "sample_response": sample_response,
        }

    @staticmethod
    def _resolve_assignee_policy(
        spec: WorkflowNodeSpec,
        context: Mapping[str, Any],
    ) -> dict[str, Any] | None:
        policy = spec.assignee_policy
        if policy is None:
            return None
        payload = policy.model_dump(mode="json")
        if policy.type == "input_var" and policy.code.strip():
            expr = policy.code.strip()
            if not (expr.startswith("{{") and expr.endswith("}}")):
                expr = "{{" + expr + "}}"
            resolved = resolve_templates(expr, context)
            if isinstance(resolved, (list, tuple)):
                payload["resolved_refs"] = [str(x).strip() for x in resolved if str(x).strip()]
            elif resolved is not None and str(resolved).strip():
                payload["resolved_refs"] = [
                    part.strip() for part in str(resolved).split(",") if part.strip()
                ]
            else:
                payload["resolved_refs"] = []
        return payload

    @staticmethod
    def _render_node_commands(
        run: WorkflowRunRecord,
        spec: WorkflowNodeSpec,
        attempt: int,
        context: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
        if not spec.emit_commands:
            return []
        is_external = execution_channel_of(run.trigger_type) == "external_api"
        commands: list[dict[str, Any]] = []
        for idx, cmd in enumerate(spec.emit_commands):
            resolved_params = resolve_templates(cmd.params, context)
            params_dict = dict(resolved_params) if isinstance(resolved_params, Mapping) else {}
            item: dict[str, Any] = {
                "command_id": f"cmd_{run.workflow_run_id}_{spec.id}_{max(1, attempt)}_{idx + 1}",
                "node_id": spec.id,
                "code": cmd.code.strip(),
                "params": params_dict,
            }
            if not is_external:
                item["channel_skipped"] = True
            commands.append(item)
        return commands

    def build_api_run_envelope(
        self,
        ver: WorkflowVersionRecord,
        run: WorkflowRunRecord,
        node_runs: Sequence[NodeRunRecord],
        *,
        view: str = "full",
        closed_task_ids: Sequence[str] = (),
    ) -> tuple[dict[str, Any], str, str]:
        dsl = WorkflowDSL.model_validate(ver.dsl)
        spec_by_id = {n.id: n for n in dsl.nodes}
        output_nodes = [n for n in dsl.nodes if n.type == "output"]
        primary_out = output_nodes[-1] if output_nodes else None
        fallback_contract = (
            primary_out.output_contract
            if (primary_out is not None and primary_out.output_contract is not None)
            else WorkflowIOContract(format="json", xml_root="response", carry_files=False, file_transfer_mode="file_id")
        )
        outs = run.outputs if isinstance(run.outputs, Mapping) else {}
        resp_fmt = str(outs.get("response_format") or fallback_contract.format or "json")
        resp_xml_root = str(outs.get("response_xml_root") or fallback_contract.xml_root or "response")

        waiting_nodes = [
            n for n in node_runs if n.status in {WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT}
        ]
        running_nodes = [
            n for n in node_runs if n.status in {WorkflowRunStatus.READY, WorkflowRunStatus.RUNNING}
        ]
        current_steps: list[dict[str, Any]] = []
        next_tasks: list[dict[str, Any]] = []
        for n in [*waiting_nodes, *running_nodes]:
            spec_n = spec_by_id.get(n.node_id)
            pi = dict(n.pending_interaction or {})
            node_title = pi.get("title") or (spec_n.title if spec_n else n.node_id) or n.node_id
            step_item: dict[str, Any] = {
                "node_id": n.node_id,
                "node_type": n.node_type,
                "title": node_title,
                "status": n.status.value,
                "attempt": int(n.attempt or 1),
            }
            if n.status in {WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT}:
                allowed_actions = (
                    list(pi["allowed_actions"])
                    if isinstance(pi.get("allowed_actions"), list) and pi.get("allowed_actions")
                    else (["approve", "reject", "skip"] if pi.get("allow_skip") else ["approve", "reject"])
                )
                step_status_text = (
                    str(pi.get("status_text") or "").strip()
                    or (spec_n.status_text.strip() if spec_n and spec_n.status_text else "")
                    or f"待{node_title}"
                )
                approval_mode = str(
                    pi.get("approval_mode") or (spec_n.approval_mode if spec_n else "any_one") or "any_one"
                )
                assignee_policy = (
                    pi.get("assignee_policy")
                    if isinstance(pi.get("assignee_policy"), Mapping)
                    else (
                        spec_n.assignee_policy.model_dump(mode="json")
                        if (spec_n is not None and spec_n.assignee_policy is not None)
                        else None
                    )
                )
                step_item["task_id"] = pi.get("task_id")
                step_item["activation_seq"] = int(pi.get("activation_seq") or n.attempt or 1)
                step_item["kind"] = pi.get("kind") or "approval"
                step_item["allowed_actions"] = allowed_actions
                step_item["status_text"] = step_status_text
                step_item["approval_mode"] = approval_mode
                step_item["assignee_policy"] = assignee_policy
                next_tasks.append(
                    {
                        "task_id": pi.get("task_id"),
                        "node_id": n.node_id,
                        "activation_seq": int(pi.get("activation_seq") or n.attempt or 1),
                        "title": node_title,
                        "status_text": step_status_text,
                        "approval_mode": approval_mode,
                        "assignee_policy": assignee_policy,
                        "allowed_actions": allowed_actions,
                        "prompt": pi.get("prompt") or "",
                    }
                )
            current_steps.append(step_item)

        # Collect emitted Return-Intent business commands deterministically from active/completed nodes.
        emitted_commands: list[dict[str, Any]] = []
        seen_cmd_ids: set[str] = set()
        ordered_nodes = sorted(
            node_runs,
            key=lambda nr: (
                nr.updated_at.timestamp() if nr.updated_at else 0.0,
                nr.node_id,
            ),
        )
        for nr in ordered_nodes:
            if nr.status not in {
                WorkflowRunStatus.COMPLETED,
                WorkflowRunStatus.WAITING_APPROVAL,
                WorkflowRunStatus.WAITING_INPUT,
            }:
                continue
            raw_cmds = nr.output_data.get("_commands") if isinstance(nr.output_data, Mapping) else None
            if not isinstance(raw_cmds, list):
                continue
            for cmd in raw_cmds:
                if not isinstance(cmd, Mapping) or cmd.get("channel_skipped"):
                    continue
                cid = str(cmd.get("command_id") or "").strip()
                if not cid or cid in seen_cmd_ids:
                    continue
                seen_cmd_ids.add(cid)
                emitted_commands.append(
                    {
                        "command_id": cid,
                        "node_id": str(cmd.get("node_id") or nr.node_id),
                        "code": str(cmd.get("code") or ""),
                        "params": dict(cmd.get("params") or {}) if isinstance(cmd.get("params"), Mapping) else {},
                    }
                )

        if run.status in TERMINAL_WORKFLOW_STATUSES:
            next_poll_after: int | None = None
        elif run.status in {WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT}:
            next_poll_after = 30
        else:
            next_poll_after = 3

        status_text = ""
        if next_tasks:
            status_text = "、".join(dict.fromkeys(str(t["status_text"]) for t in next_tasks if t.get("status_text")))
        elif run.status == WorkflowRunStatus.COMPLETED:
            completed_outs = [
                n for n in node_runs if n.node_type == "output" and n.status == WorkflowRunStatus.COMPLETED
            ]
            last_out_status = (
                str((completed_outs[-1].output_data or {}).get("status_text") or "").strip()
                if completed_outs
                else ""
            )
            if last_out_status:
                status_text = last_out_status
            elif outs.get("business_outcome") == "rejected":
                status_text = "审批已驳回"
            elif outs.get("business_outcome") == "approved":
                status_text = "审批已通过"
            else:
                status_text = "流程已完成"
        elif run.status == WorkflowRunStatus.CANCELLED:
            status_text = "审批已驳回" if outs.get("business_outcome") == "rejected" else "流程已取消"
        elif run.status == WorkflowRunStatus.FAILED:
            status_text = "流程执行失败"
        else:
            status_text = "流程处理中"

        envelope: dict[str, Any] = {
            "run_id": run.workflow_run_id,
            "workflow_id": run.workflow_id,
            "version": f"v{ver.version_num}",
            "dsl_hash": short_version_hash(ver.dsl_hash),
            "execution_channel": execution_channel_of(run.trigger_type),
            "status": run.status.value,
            "status_text": status_text,
            "revision": int(run.revision or 1),
            "business_key": run.business_key,
            "environment": run.environment,
            "deployment_id": run.deployment_id,
            "application_id": run.application_id,
            "current_steps": current_steps,
            "next_tasks": next_tasks,
            "closed_task_ids": [str(tid) for tid in closed_task_ids if str(tid).strip()],
            "commands": emitted_commands,
            "next_poll_after": next_poll_after,
        }
        if outs.get("business_outcome"):
            envelope["business_outcome"] = str(outs["business_outcome"])

        if run.status == WorkflowRunStatus.COMPLETED:
            if isinstance(outs.get("response"), Mapping):
                envelope["data"] = dict(outs["response"])
            else:
                completed_outs = [n for n in node_runs if n.node_type == "output" and n.status == WorkflowRunStatus.COMPLETED]
                envelope["data"] = {"output": completed_outs[-1].output_text if completed_outs else ""}
            if view != "summary":
                files = outs.get("response_files")
                if isinstance(files, list) and files:
                    envelope["files"] = files
        elif run.status in {WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT}:
            waiting = waiting_nodes[0] if waiting_nodes else None
            if waiting is not None:
                waiting_spec = spec_by_id.get(waiting.node_id)
                pi = dict(waiting.pending_interaction or {})
                envelope["pending_interaction"] = {
                    "task_id": pi.get("task_id"),
                    "activation_seq": int(pi.get("activation_seq") or waiting.attempt or 1),
                    "node_id": waiting.node_id,
                    "kind": pi.get("kind") or "approval",
                    "title": pi.get("title") or waiting.node_id,
                    "status_text": next_tasks[0]["status_text"] if next_tasks else status_text,
                    "approval_mode": next_tasks[0]["approval_mode"] if next_tasks else "any_one",
                    "assignee_policy": next_tasks[0]["assignee_policy"] if next_tasks else None,
                    "prompt": pi.get("prompt") or "",
                    "fields": pi.get("fields") or [],
                    "allow_skip": bool(pi.get("allow_skip", False)),
                    "require_reason_on_reject": bool(pi.get("require_reason_on_reject", False)),
                    "reviewer_principal_ids": list(waiting_spec.reviewer_principal_ids) if waiting_spec else [],
                    "reviewer_roles": list(waiting_spec.reviewer_roles) if waiting_spec else [],
                }
        elif run.status in {WorkflowRunStatus.FAILED, WorkflowRunStatus.CANCELLED}:
            envelope["error"] = run.error_message or f"Workflow run {run.status.value}"
        return envelope, resp_fmt, resp_xml_root

    def invoke_published_version(
        self,
        ctx: TenantContext,
        workflow_id: str,
        version_ref: str,
        *,
        raw_inputs: Mapping[str, Any],
        mode: str = "sync",
        wait_seconds: int = 30,
        api_key: WorkflowApiKeyRecord | None = None,
        idempotency_key: str | None = None,
        business_key: str | None = None,
        file_digests: Sequence[str] = (),
        resolved: tuple[WorkflowRecord, WorkflowVersionRecord] | None = None,
        environment: WorkflowEnvironment | None = None,
        deployment_id: str | None = None,
        application_id: str | None = None,
    ) -> tuple[WorkflowVersionRecord, WorkflowRunRecord, list[NodeRunRecord]]:
        _wf, ver = resolved if resolved is not None else self.resolve_version_by_ref(ctx, workflow_id, version_ref)
        if api_key is not None and api_key.pinned_version_id and api_key.pinned_version_id != ver.version_id:
            raise AuthorizationError("该 API Key 已锁定至其他固定版本，无权调用当前版本")
        dsl = WorkflowDSL.model_validate(ver.dsl)
        coerced_inputs = validate_and_coerce_inputs(raw_inputs, dsl.inputs)

        clean_mode = (mode or "sync").strip().lower()
        if clean_mode not in {"sync", "async"}:
            raise ValueError("mode 参数仅支持 'sync' 或 'async'")

        eff_dep_id = api_key.deployment_id if api_key is not None else deployment_id
        eff_app_id = api_key.application_id if api_key is not None else application_id
        eff_env: WorkflowEnvironment = (
            (api_key.environment or "legacy")
            if api_key is not None
            else (environment or "prod")
        )
        if eff_env == "debug":
            raise AuthorizationError("外部 API 入口禁止调用 DEBUG 环境")

        clean_idem = (idempotency_key or "").strip()[:160] or None
        clean_bkey = (business_key or "").strip()[:160] or None
        fp = (
            compute_request_fingerprint(
                inputs=coerced_inputs,
                business_key=clean_bkey,
                file_digests=file_digests,
            )
            if clean_idem
            else None
        )

        # Async path MUST NEVER execute business nodes inline on the HTTP request thread.
        run_inline = clean_mode == "sync" and self._dispatch_workflow is None
        allow_inline_fallback = clean_mode == "sync"
        run = self.start_run(
            ctx,
            workflow_id,
            inputs=coerced_inputs,
            version_id=ver.version_id,
            trigger_type="api",
            execute_inline=run_inline,
            allow_inline_fallback=allow_inline_fallback,
            environment=eff_env,
            deployment_id=eff_dep_id,
            application_id=eff_app_id,
            api_key_id=api_key.api_key_id if api_key is not None else None,
            business_key=clean_bkey,
            caller_principal_type="application" if api_key is not None else "user",
            idempotency_key=clean_idem,
            request_fingerprint=fp,
        )
        if clean_mode == "sync" and not run_inline:
            wait_cap = min(max(int(wait_seconds or 8), 1), 60)
            settle_states = set(TERMINAL_WORKFLOW_STATUSES) | {
                WorkflowRunStatus.WAITING_APPROVAL,
                WorkflowRunStatus.WAITING_INPUT,
            }
            run = self._wake_bus.wait_for_settle(
                run.workflow_run_id,
                fetch_run=lambda: self.get_run(ctx, run.workflow_run_id),
                settle_states=settle_states,
                timeout_seconds=wait_cap,
            )

        run, nodes = self.get_run_detail(ctx, run.workflow_run_id)
        audit(
            self._audits,
            ctx,
            "workflow.api.invoke",
            "workflow_run",
            run.workflow_run_id,
            metadata={
                "workflow_id": workflow_id,
                "version_num": ver.version_num,
                "short_hash": short_version_hash(ver.dsl_hash),
                "mode": clean_mode,
                "status": run.status.value,
                "environment": run.environment,
                "deployment_id": run.deployment_id,
                "application_id": run.application_id,
                "business_key": run.business_key,
                "api_key_id": api_key.api_key_id if api_key is not None else None,
            },
        )
        return ver, run, nodes

    def poll_domain_events(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str,
        ver: WorkflowVersionRecord,
        api_key: WorkflowApiKeyRecord | None,
        cursor: str | None = None,
        limit: int = 100,
        event_types: Sequence[str] | None = None,
        deployment_id: str | None = None,
        application_id: str | None = None,
        environment: WorkflowEnvironment | None = None,
    ) -> dict[str, Any]:
        eff_dep = (api_key.deployment_id if api_key is not None else deployment_id) or ""
        eff_app = (api_key.application_id if api_key is not None else application_id) or ""
        eff_env = ((api_key.environment or "legacy") if api_key is not None else (environment or "prod"))
        clean_types = sorted({str(t).strip() for t in (event_types or ()) if str(t).strip()})
        filter_hash = hashlib.sha256(",".join(clean_types).encode("utf-8")).hexdigest()[:16] if clean_types else ""

        after_seq: int | None = None
        if cursor and cursor.strip():
            after_seq = decode_event_cursor(
                cursor.strip(),
                secret=self._event_cursor_secret,
                tenant_id=ctx.tenant_id,
                workflow_id=workflow_id,
                deployment_id=eff_dep,
                application_id=eff_app,
                environment=eff_env,
                filter_hash=filter_hash,
            )

        page, next_seq, has_more, stream = self._repo.read_domain_events(
            ctx,
            workflow_id=workflow_id,
            deployment_id=eff_dep,
            application_id=eff_app,
            environment=eff_env,
            after_seq=after_seq,
            limit=limit,
        )
        if clean_types:
            allowed_types = set(clean_types)
            page_filtered = [e for e in page if e.event_type in allowed_types]
        else:
            page_filtered = page

        next_cursor = encode_event_cursor(
            secret=self._event_cursor_secret,
            tenant_id=ctx.tenant_id,
            workflow_id=workflow_id,
            deployment_id=eff_dep,
            application_id=eff_app,
            environment=eff_env,
            seq=next_seq,
            filter_hash=filter_hash,
        )
        items = [
            {
                "event_id": ev.event_id,
                "stream_seq": ev.stream_seq,
                "type": ev.event_type,
                "contract_version": ev.contract_version,
                "occurred_at": ev.occurred_at.isoformat(),
                "workflow_id": ev.workflow_id,
                "version_id": ev.version_id,
                "workflow_run_id": ev.workflow_run_id,
                "business_key": ev.business_key,
                "revision": ev.run_revision,
                "environment": ev.environment,
                **(dict(ev.payload) if isinstance(ev.payload, Mapping) else {}),
            }
            for ev in page_filtered
        ]
        return {
            "items": items,
            "next_cursor": next_cursor,
            "has_more": has_more,
            "next_poll_after": 0 if has_more else 15,
            "retention_floor_seq": stream.min_available_seq,
            "stream_last_seq": stream.last_seq,
            "version_ref": version_ref_slug(ver.version_num, ver.dsl_hash),
        }

    def reconcile_deployment_state(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str,
        ver: WorkflowVersionRecord,
        api_key: WorkflowApiKeyRecord | None,
        limit: int = 100,
        offset: int = 0,
        deployment_id: str | None = None,
        application_id: str | None = None,
        environment: WorkflowEnvironment | None = None,
    ) -> dict[str, Any]:
        eff_dep = (api_key.deployment_id if api_key is not None else deployment_id) or ""
        eff_app = (api_key.application_id if api_key is not None else application_id) or ""
        eff_env = ((api_key.environment or "legacy") if api_key is not None else (environment or "prod"))
        hwm, runs, approvals_by_run, has_more = self._repo.read_reconcile_snapshot(
            ctx,
            workflow_id=workflow_id,
            version_id=ver.version_id,
            deployment_id=eff_dep,
            application_id=eff_app,
            environment=eff_env,
            limit=limit,
            offset=offset,
        )
        resume_cursor = encode_event_cursor(
            secret=self._event_cursor_secret,
            tenant_id=ctx.tenant_id,
            workflow_id=workflow_id,
            deployment_id=eff_dep,
            application_id=eff_app,
            environment=eff_env,
            seq=hwm,
            filter_hash="",
        )
        items = []
        for r in runs:
            outs = r.outputs if isinstance(r.outputs, Mapping) else {}
            tasks = approvals_by_run.get(r.workflow_run_id, [])
            items.append(
                {
                    "workflow_run_id": r.workflow_run_id,
                    "business_key": r.business_key,
                    "status": r.status.value,
                    "revision": int(r.revision or 1),
                    "environment": r.environment,
                    "business_outcome": outs.get("business_outcome"),
                    "data": dict(outs["response"]) if isinstance(outs.get("response"), Mapping) else None,
                    "error": r.error_message,
                    "created_at": r.created_at.isoformat(),
                    "updated_at": r.updated_at.isoformat(),
                    "completed_at": r.completed_at.isoformat() if r.completed_at else None,
                    "approvals": [
                        {
                            "task_id": t.task_id,
                            "node_id": t.node_id,
                            "activation_seq": t.activation_seq,
                            "title": t.title,
                            "status": t.status,
                            "decision": t.decision,
                            "decided_by_label": t.decided_by_label,
                            "decided_at": t.decided_at.isoformat() if t.decided_at else None,
                        }
                        for t in tasks
                    ],
                }
            )
        return {
            "high_water_seq": hwm,
            "resume_cursor": resume_cursor,
            "has_more": has_more,
            "limit": max(1, min(200, int(limit))),
            "offset": max(0, int(offset)),
            "items": items,
            "note": "已过保留期且未归档的历史中间事件无法还原；请先分页应用本一致性快照，再使用 resume_cursor 从高水位续拉增量事件并按 event_id 去重。",
        }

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
        environment: WorkflowEnvironment = "prod",
        deployment_id: str | None = None,
        application_id: str | None = None,
        api_key_id: str | None = None,
        debug_review_mode: str | None = None,
        connector_bindings: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Construct immutable attenuated execution auth metadata persisted into dsl_snapshot.metadata.

        Guarantees Temporal Worker waves inherit the exact parent attenuation (Group, Chat, Schedule, API)
        and can NEVER widen upstream authorization or leak personal/production resources.
        """
        raw_extra = dict(execution_auth or {})
        exec_source = str(
            raw_extra.get("execution_source")
            or (getattr(parent_scope, "execution_source", None) if parent_scope is not None else None)
            or ("api" if (trigger_type == "api" or api_key_id) else ("schedule" if trigger_type == "schedule" else "workflow"))
        ).strip().lower()
        initiator = str(
            raw_extra.get("initiator_principal_id")
            or (getattr(parent_scope, "initiator_principal_id", None) if parent_scope is not None else None)
            or ctx.principal_id
        )
        parent_run_id = raw_extra.get("parent_run_id") or (
            getattr(parent_scope, "run_id", None) if parent_scope is not None else None
        )
        parent_node_id = raw_extra.get("parent_node_id")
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
        # cross-principal runs, machine API/schedule runs, or any parent whose memory policy disables base_library_search.
        parent_forbids_base = False
        if parent_scope is not None:
            mp = getattr(parent_scope, "memory_policy", None)
            if mp is not None and not getattr(mp, "base_library_search", True):
                parent_forbids_base = True
        forbid_personal = bool(
            raw_extra.get("forbid_personal_resources", False)
            or wf.visibility != "personal"
            or ctx.principal_id != wf.owner_principal_id
            or exec_source in {"group", "api", "schedule"}
            or trigger_type in {"api", "schedule"}
            or parent_forbids_base
        )

        blocked_tools: set[str] = set()
        allowed_models: set[str] | None = None

        if parent_scope is not None:
            blocked_tools.update(str(p).strip() for p in (getattr(parent_scope, "blocked_tool_patterns", ()) or ()) if str(p).strip())
            p_models = getattr(parent_scope, "allowed_model_ids", None)
            if p_models is not None:
                allowed_models = {str(m).strip() for m in p_models if str(m).strip()}

        for p in raw_extra.get("blocked_tool_patterns") or ():
            if str(p).strip():
                blocked_tools.add(str(p).strip())
        if raw_extra.get("allowed_model_ids") is not None:
            e_models = {str(m).strip() for m in raw_extra["allowed_model_ids"] if str(m).strip()}
            allowed_models = e_models if allowed_models is None else (allowed_models & e_models)

        if self._policy_service is not None:
            try:
                eff_policy = self._policy_service.get_effective_policy(ctx, project_id=wf.project_id)
                blocked_tools.update(eff_policy.blocked_tool_patterns)
                if eff_policy.allowed_model_ids is not None:
                    pol_models = {str(m).strip() for m in eff_policy.allowed_model_ids if str(m).strip()}
                    allowed_models = pol_models if allowed_models is None else (allowed_models & pol_models)
            except Exception as exc:  # noqa: BLE001
                logger.debug("workflow.exec_auth_policy_lookup_failed", workflow_id=wf.workflow_id, error_type=type(exc).__name__)

        allowed_spaces = raw_extra.get("allowed_knowledge_space_ids")
        allowed_conns = raw_extra.get("allowed_connector_ids")
        group_origin = {}
        if exec_source == "group" or getattr(parent_scope, "execution_source", None) == "group":
            if (
                exec_source != "group" or getattr(parent_scope, "execution_source", None) != "group"
                or getattr(parent_scope, "execution_role", None) != "session_executor"
                or parent_scope.tenant_id != ctx.tenant_id or parent_scope.principal_id != ctx.principal_id
                or initiator != ctx.principal_id or parent_scope.workspace_id != wf.workspace_id
                or parent_scope.project_id != wf.project_id or parent_scope.scope_type != caller_scope_type
                or parent_run_id != parent_scope.run_id or parent_agent_id != parent_scope.agent_id
                or parent_node_id or not parent_agent_id or not parent_scope.conversation_id
            ):
                raise AuthorizationError("群组工作流缺少有效的执行会话。")
            group_origin = {
                "parent_conversation_id": parent_scope.conversation_id,
                "parent_branch_id": parent_scope.branch_id,
            }
            allowed_spaces = allowed_spaces or ()
            allowed_conns = allowed_conns or ()
        sub_ancestry = [str(w) for w in (raw_extra.get("subworkflow_ancestry") or ()) if str(w).strip()]
        if wf.workflow_id not in sub_ancestry:
            sub_ancestry.append(wf.workflow_id)
        return {
            "execution_source": exec_source,
            "initiator_principal_id": initiator,
            "execution_principal_id": ctx.principal_id,
            "parent_run_id": str(parent_run_id) if parent_run_id else None,
            **group_origin,
            "parent_node_id": str(parent_node_id) if parent_node_id else None,
            "parent_agent_id": str(parent_agent_id) if parent_agent_id else None,
            "caller_scope_type": caller_scope_type,
            "caller_project_id": str(caller_project_id) if caller_project_id else None,
            "workflow_visibility": wf.visibility,
            "workflow_project_id": wf.project_id,
            "environment": environment,
            "deployment_id": deployment_id,
            "application_id": application_id,
            "api_key_id": api_key_id,
            "debug_review_mode": debug_review_mode,
            "connector_bindings": dict(connector_bindings or {}),
            "forbid_personal_resources": forbid_personal,
            "allowed_knowledge_space_ids": [str(s) for s in allowed_spaces] if allowed_spaces is not None else None,
            "allowed_connector_ids": [str(c) for c in allowed_conns] if allowed_conns is not None else None,
            "blocked_tool_patterns": sorted(blocked_tools),
            "allowed_model_ids": sorted(allowed_models) if allowed_models is not None else None,
            "subworkflow_depth": int(raw_extra.get("subworkflow_depth") or 0),
            "subworkflow_ancestry": sub_ancestry,
        }

    @staticmethod
    def _get_execution_auth(run: WorkflowRunRecord) -> dict[str, Any]:
        snap = getattr(run, "dsl_snapshot", None)
        meta = snap.get("metadata") if isinstance(snap, Mapping) else None
        raw = meta.get("execution_auth") if isinstance(meta, Mapping) else None
        return dict(raw) if isinstance(raw, Mapping) else {}

    def start_run(
        self,
        ctx: TenantContext,
        workflow_id: str,
        *,
        inputs: Mapping[str, Any] | None = None,
        version_id: str | None = None,
        trigger_type: WorkflowTriggerType = "manual",
        occurrence: ScheduleOccurrence | None = None,
        execute_inline: bool = False,
        allow_inline_fallback: bool = True,
        parent_scope: Any | None = None,
        execution_auth: Mapping[str, Any] | None = None,
        environment: WorkflowEnvironment | None = None,
        deployment_id: str | None = None,
        application_id: str | None = None,
        api_key_id: str | None = None,
        business_key: str | None = None,
        caller_principal_type: str | None = None,
        idempotency_key: str | None = None,
        request_fingerprint: str | None = None,
        debug_review_mode: str | None = None,
        dsl_override: Mapping[str, Any] | None = None,
        expected_draft_updated_at: datetime | None = None,
    ) -> WorkflowRunRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_execute(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow is archived")
        if self._quotas is not None:
            self._quotas.enforce(ctx, "workflow_concurrency")

        dep_rec: WorkflowDeploymentRecord | None = None
        if deployment_id and hasattr(self._repo, "get_deployment"):
            dep_rec = self._repo.get_deployment(ctx, deployment_id)
            if dep_rec is None or dep_rec.workflow_id != workflow_id:
                raise ResourceNotFoundError(f"Workflow deployment '{deployment_id}' not found")

        if environment is not None:
            resolved_env: WorkflowEnvironment = environment
        elif dep_rec is not None:
            resolved_env = dep_rec.environment
        elif trigger_type == "test":
            resolved_env = "debug"
        else:
            resolved_env = "prod"
        if resolved_env not in self._VALID_ENVIRONMENTS:
            raise ValueError(f"Unsupported workflow environment: {resolved_env!r}")

        # External triggers (API / Schedule) MUST NEVER execute draft/debug or auto-publish drafts
        if trigger_type in {"api", "schedule"} and resolved_env == "debug":
            raise AuthorizationError("外部 API 或定时任务禁止在 DEBUG 草稿环境运行")

        env_cfg = (wf.environment_configs or {}).get(resolved_env)
        env_bindings = (
            dict(env_cfg.get("connector_bindings") or {})
            if isinstance(env_cfg, Mapping)
            else {}
        )
        if dep_rec is not None and dep_rec.connector_bindings:
            env_bindings.update(dep_rec.connector_bindings)

        eff_debug_review_mode = debug_review_mode
        if resolved_env == "debug" and eff_debug_review_mode is None:
            eff_debug_review_mode = "auto_approve" if trigger_type == "test" else "pause"

        exec_auth_meta = self._build_execution_auth_metadata(
            ctx,
            wf,
            trigger_type=trigger_type,
            parent_scope=parent_scope,
            execution_auth=execution_auth,
            environment=resolved_env,
            deployment_id=deployment_id,
            application_id=application_id,
            api_key_id=api_key_id,
            debug_review_mode=eff_debug_review_mode,
            connector_bindings=env_bindings,
        )
        managed = exec_auth_meta.get("execution_source") == "group"
        if managed:
            if wf.visibility == "personal" or exec_auth_meta["caller_project_id"] != wf.project_id:
                raise AuthorizationError("当前工作流不属于群组授权范围。")
            if (dsl_override is not None or deployment_id or api_key_id or application_id or occurrence
                    or caller_principal_type not in (None, "user")):
                raise AuthorizationError("群组执行不支持覆盖草稿或切换调用身份。")
            if trigger_type == "test" and resolved_env == "debug" and version_id is None:
                if wf.updated_at != expected_draft_updated_at:
                    raise ResourceConflictError("工作流草稿已更新，请重新查看后再试运行。")
                exec_auth_meta["debug_review_mode"] = "pause"
            elif trigger_type != "manual" or resolved_env != "prod" or not version_id:
                raise WorkflowConfirmationRequired("请由用户在工作流编辑器中确认并发布版本后再运行。")

        if resolved_env == "debug" or trigger_type == "test":
            if dsl_override is not None:
                self._authorize_workflow_write(ctx, wf)
                dsl_dict = dict(dsl_override)
            else:
                dsl_dict = dict(wf.draft_dsl)
            resolved_vid = None
        else:
            target_vid = version_id or (dep_rec.version_id if dep_rec is not None else None) or wf.published_version_id
            if target_vid:
                ver = self._repo.get_version(ctx, target_vid)
                if ver is None or ver.workflow_id != workflow_id or ver.version_id != target_vid:
                    raise ResourceNotFoundError(f"Workflow version '{target_vid}' not found")
                if dep_rec is not None and ver.version_id != dep_rec.version_id:
                    raise AuthorizationError("指定版本与部署绑定的不可变版本不一致")
                dsl_dict = dict(ver.dsl)
                resolved_vid = ver.version_id
            else:
                if trigger_type in {"api", "schedule"} or resolved_env == "test":
                    raise ValueError("外部 API、TEST 环境或定时任务禁止自动发布草稿，请先显式发布固定版本")
                # Auto-publish if user explicitly runs an unpublished valid draft manually.
                ver = self.publish_workflow(ctx, workflow_id)
                dsl_dict = dict(ver.dsl)
                resolved_vid = ver.version_id

        parsed, report = self.validate_dsl(
            ctx,
            dsl_dict,
            visibility=wf.visibility,
            project_id=wf.project_id,
            current_workflow_id=workflow_id,
        )
        if parsed is None or not report.valid:
            errs = "; ".join(i.message for i in report.issues if i.severity == "error")
            raise ValueError(f"Workflow cannot run due to validation errors: {errs}")
        if managed:
            self._authorize_managed_execution(parsed, exec_auth_meta)

        merged_inputs = {}
        raw_inputs = dict(inputs or {})
        for name, spec in parsed.inputs.items():
            if name in raw_inputs and raw_inputs[name] is not None:
                merged_inputs[name] = raw_inputs[name]
            elif spec.default is not None:
                merged_inputs[name] = spec.default
            elif spec.required and resolved_env != "debug" and trigger_type != "test":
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

        clean_bkey = (business_key or "").strip()[:160] or None
        eff_caller_type = caller_principal_type or ("application" if api_key_id else ("schedule" if trigger_type == "schedule" else "user"))

        run = WorkflowRunRecord(
            workflow_run_id=run_id,
            tenant_id=ctx.tenant_id,
            workflow_id=workflow_id,
            version_id=resolved_vid,
            workspace_id=wf.workspace_id,
            principal_id=ctx.principal_id,
            trigger_type=trigger_type,
            schedule_id=occurrence.plan.schedule_id if occurrence else None,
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
            environment=resolved_env,
            deployment_id=deployment_id,
            application_id=application_id,
            api_key_id=api_key_id,
            business_key=clean_bkey,
            revision=1,
            caller_principal_type=eff_caller_type,
        )
        if managed:
            exec_auth_meta.update(self._group_run_binding(run, parsed))
            run = self._live_workflow_run(ctx, run, parsed, wf)

        idem_rec: WorkflowIdempotencyRecord | None = None
        if idempotency_key:
            fp = request_fingerprint or compute_request_fingerprint(inputs=merged_inputs, business_key=clean_bkey)
            idem_rec = WorkflowIdempotencyRecord(
                idempotency_id=f"wfi_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                workflow_id=workflow_id,
                deployment_id=deployment_id or "",
                application_id=application_id or "",
                environment=resolved_env,
                operation="invoke",
                idempotency_key=idempotency_key,
                request_fingerprint=fp,
                resource_id=run_id,
                response_status=202,
                response_payload={},
                created_at=now,
            )

        initial_events = [
            {
                "event_type": "run.created",
                "dedup_key": f"run.created:{run_id}",
                "payload": {
                    "status": WorkflowRunStatus.PENDING.value,
                    "business_key": clean_bkey,
                    "environment": resolved_env,
                    "version_id": resolved_vid,
                },
            }
        ]
        create_params = inspect.signature(self._repo.create_run).parameters
        create_kwargs: dict[str, Any] = {"occurrence": occurrence}
        if "idempotency" in create_params:
            create_kwargs["idempotency"] = idem_rec
        if "queue_dispatch_intent" in create_params:
            create_kwargs["queue_dispatch_intent"] = not execute_inline
        if "initial_events" in create_params:
            create_kwargs["initial_events"] = initial_events

        created = self._repo.create_run(ctx, run, **create_kwargs)
        # Idempotent replay returned an existing run: do NOT emit duplicate dispatch/audit!
        if created.workflow_run_id != run_id:
            return created

        audit(
            self._audits, ctx, "workflow.run.start", "workflow_run", run_id,
            metadata={
                "workflow_id": workflow_id,
                "trigger_type": trigger_type,
                "environment": resolved_env,
                "deployment_id": deployment_id,
                "application_id": application_id,
                "business_key": clean_bkey,
                "execution_source": exec_auth_meta.get("execution_source"),
                "parent_run_id": exec_auth_meta.get("parent_run_id"),
                "forbid_personal_resources": exec_auth_meta.get("forbid_personal_resources"),
            },
        )

        return self._dispatch_run(ctx, created, execute_inline, allow_inline_fallback=allow_inline_fallback)

    @staticmethod
    def _authorize_managed_execution(dsl: WorkflowDSL, auth: Mapping[str, Any]) -> None:
        allowed_spaces = set(auth.get("allowed_knowledge_space_ids") or ())
        if any(var.value_type == "secret" for var in dsl.env_vars):
            raise WorkflowConfirmationRequired("含密钥的工作流需用户在工作流页面确认执行。")
        for node in dsl.nodes:
            if (node.type in {"tool", "subworkflow", "resource_lease", "http_request"}
                    or (node.type == "for_each" and node.for_each_mode != "code")
                    or node.notify_channels or node.credential_slot or node.has_side_effect):
                raise WorkflowConfirmationRequired("含外部操作、凭据或子工作流的流程需用户在工作流页面确认执行。")
            if not allowed_spaces.issuperset(node.knowledge_space_ids):
                raise AuthorizationError("工作流包含未授权给该群组的知识库。")

    @staticmethod
    def _group_run_binding(run: WorkflowRunRecord, dsl: WorkflowDSL) -> dict[str, Any]:
        return {
            "workflow_run_id": run.workflow_run_id,
            "workflow_id": run.workflow_id,
            "workflow_version_id": run.version_id,
            "workflow_trigger_type": run.trigger_type,
            "workflow_dsl_hash": dsl.canonical_hash(),
            "environment": run.environment,
        }

    def _live_workflow_run(
        self, ctx: TenantContext, run: WorkflowRunRecord, dsl: WorkflowDSL | None, wf: WorkflowRecord,
    ) -> WorkflowRunRecord:
        """Narrow the immutable group snapshot for this attempt only, including retries."""
        auth = self._get_execution_auth(run)
        if not auth.get("execution_source") or auth.get("execution_principal_id") != run.principal_id:
            raise AuthorizationError("工作流执行身份不可用。")
        if auth.get("execution_source") != "group":
            if "parent_conversation_id" in auth or "workflow_dsl_hash" in auth:
                raise AuthorizationError("群组工作流调用身份已变更。")
            return run
        dsl = dsl or WorkflowDSL.model_validate(run.dsl_snapshot)
        trial = run.trigger_type == "test"
        scope = ScopeType.PROJECT if wf.project_id else ScopeType.ORGANIZATION
        origin = ("parent_run_id", "parent_conversation_id", "parent_branch_id", "parent_agent_id")
        if (
            self._authorize_group_workflow is None or not all(auth.get(key) for key in origin)
            or not (run.tenant_id == wf.tenant_id == ctx.tenant_id)
            or not (run.principal_id == ctx.principal_id == auth.get("initiator_principal_id"))
            or run.workflow_id != wf.workflow_id or run.workspace_id != wf.workspace_id or wf.archived
            or wf.visibility != ("project" if wf.project_id else "tenant")
            or wf.visibility != auth.get("workflow_visibility") or scope.value != auth.get("caller_scope_type")
            or not (wf.project_id == auth.get("caller_project_id") == auth.get("workflow_project_id"))
            or auth.get("forbid_personal_resources") is not True
        ):
            raise AuthorizationError("群组工作流的原始授权无效。")
        if (
            not self._group_run_binding(run, dsl).items() <= auth.items()
            or run.trigger_type not in {"test", "manual"} or trial != (run.version_id is None)
            or run.environment != ("debug" if trial else "prod") or (trial and auth.get("debug_review_mode") != "pause")
            or run.caller_principal_type != "user" or run.deployment_id or run.api_key_id or run.application_id
            or run.schedule_id
        ):
            raise AuthorizationError("群组工作流的运行版本或触发方式无效。")
        try:
            current = self._authorize_group_workflow(ctx, run, auth)
            if (not isinstance(current, EffectiveCapabilityEnvelope) or current.tenant_id != ctx.tenant_id
                    or current.project_id != wf.project_id or current.scope_type != scope
                    or ResourceAction.USE not in current.allowed_actions or current.allowed_knowledge_space_ids is None):
                raise AuthorizationError("群组工作流执行权限已失效。")
            ceiling = EffectiveCapabilityEnvelope(
                ctx.tenant_id, scope, project_id=wf.project_id,
                allowed_knowledge_space_ids=frozenset(auth["allowed_knowledge_space_ids"]),
                allowed_connector_ids=frozenset(auth["allowed_connector_ids"]),
                allowed_model_ids=frozenset(auth["allowed_model_ids"]) if auth["allowed_model_ids"] is not None else None,
                blocked_tool_patterns=frozenset(auth["blocked_tool_patterns"]),
            )
        except (PermissionError, ResourceNotFoundError, RunConflictError, KeyError, TypeError, ValueError) as exc:
            raise AuthorizationError("群组工作流执行权限已失效。") from exc
        effective = current.attenuate_with_parent(ceiling)
        if matches_policy_pattern("test_workflow" if trial else "run_workflow", effective.blocked_tool_patterns):
            raise AuthorizationError("当前安全策略禁止执行该工作流。")
        auth.update(effective.to_metadata())
        self._authorize_managed_execution(dsl, auth)
        metadata = {**dsl.metadata, "execution_auth": auth}
        return replace(run, dsl_snapshot={**run.dsl_snapshot, "metadata": metadata})

    def _mark_dispatch_intent_safe(
        self,
        ctx: TenantContext,
        *,
        workflow_run_id: str,
        fencing_token: int,
        status: str,
        last_error: str | None = None,
        retry_delay_seconds: int = 5,
    ) -> None:
        if hasattr(self._repo, "mark_dispatch_intent"):
            try:
                self._repo.mark_dispatch_intent(
                    ctx,
                    workflow_run_id=workflow_run_id,
                    fencing_token=fencing_token,
                    status=status,
                    last_error=last_error,
                    retry_delay_seconds=retry_delay_seconds,
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("workflow.mark_dispatch_intent_failed", run_id=workflow_run_id, error_type=type(exc).__name__)

    def _dispatch_run(
        self,
        ctx: TenantContext,
        run: WorkflowRunRecord,
        inline: bool,
        *,
        allow_inline_fallback: bool = True,
    ) -> WorkflowRunRecord:
        rid = run.workflow_run_id
        active_token = run.fencing_token
        if not inline:
            if self._dispatch_workflow is not None:
                ref = {
                    "tenant": run.tenant_id,
                    "principal": run.principal_id,
                    "workflow_run_id": rid,
                    "revision": run.updated_at.isoformat(),
                    "fencing_token": str(run.fencing_token),
                }
                try:
                    self._dispatch_workflow(ref)
                except Exception as exc:  # noqa: BLE001
                    if type(exc).__name__ == "WorkflowAlreadyStartedError":
                        self._mark_dispatch_intent_safe(ctx, workflow_run_id=rid, fencing_token=active_token, status="dispatched")
                        return self.get_run(ctx, rid)
                    logger.warning("workflow.temporal_dispatch_failed", run_id=rid, error=type(exc).__name__)
                    if not allow_inline_fallback:
                        # Reliable async path: leave durable dispatch_intent pending for Worker reconciliation;
                        # NEVER execute slow business nodes inside the HTTP request thread!
                        self._mark_dispatch_intent_safe(
                            ctx,
                            workflow_run_id=rid,
                            fencing_token=active_token,
                            status="pending",
                            last_error=f"{type(exc).__name__}: {exc}",
                            retry_delay_seconds=3,
                        )
                        return self.get_run(ctx, rid)
                    # Sync/legacy inline fallback: bump fencing_token so a late worker cannot split-brain
                    with self._repo.edit_run(ctx, rid) as progress:
                        if progress.run.status in TERMINAL_WORKFLOW_STATUSES:
                            return progress.run
                        if progress.expired(run.fencing_token):
                            return progress.run
                        active_token = progress.run.fencing_token + 1
                        progress.update(fencing_token=active_token)
                else:
                    self._mark_dispatch_intent_safe(ctx, workflow_run_id=rid, fencing_token=active_token, status="dispatched")
                    return self.get_run(ctx, rid)
            elif not allow_inline_fallback:
                # No external dispatcher configured for an async request: durable dispatch_intent stays pending
                # until a worker or reconciler executes it. Never block HTTP thread!
                return run
        return self.execute_workflow_run(ctx, rid, fencing_token=active_token)

    def reconcile_dispatch_intents(
        self,
        *,
        now: datetime | None = None,
        limit: int = 25,
        execute_inline_if_no_dispatcher: bool = False,
    ) -> int:
        """Sweep pending workflow.dispatch_intents after crash/dispatch failure and resume reliably."""
        if not self._resolve_context or not hasattr(self._repo, "list_due_dispatch_intents"):
            return 0
        current = now or datetime.now(UTC)
        dispatched_count = 0
        for intent in self._repo.list_due_dispatch_intents(current, limit=limit):
            try:
                ctx = self._resolve_context(intent.principal_id, intent.tenant_id)
                run = self._repo.get_run(ctx, intent.workflow_run_id)
                if run is None or run.status in TERMINAL_WORKFLOW_STATUSES or run.fencing_token != intent.fencing_token:
                    self._mark_dispatch_intent_safe(
                        ctx,
                        workflow_run_id=intent.workflow_run_id,
                        fencing_token=intent.fencing_token,
                        status="cancelled",
                    )
                    continue
                if run.status in {WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT}:
                    self._mark_dispatch_intent_safe(
                        ctx,
                        workflow_run_id=intent.workflow_run_id,
                        fencing_token=intent.fencing_token,
                        status="cancelled",
                    )
                    continue
                if self._dispatch_workflow is not None:
                    ref = {
                        "tenant": run.tenant_id,
                        "principal": run.principal_id,
                        "workflow_run_id": run.workflow_run_id,
                        "revision": run.updated_at.isoformat(),
                        "fencing_token": str(run.fencing_token),
                    }
                    try:
                        self._dispatch_workflow(ref)
                    except Exception as exc:  # noqa: BLE001
                        if type(exc).__name__ != "WorkflowAlreadyStartedError":
                            self._mark_dispatch_intent_safe(
                                ctx,
                                workflow_run_id=run.workflow_run_id,
                                fencing_token=run.fencing_token,
                                status="pending",
                                last_error=f"{type(exc).__name__}: {exc}",
                                retry_delay_seconds=min(60, 5 * max(1, intent.attempts + 1)),
                            )
                            continue
                    self._mark_dispatch_intent_safe(
                        ctx,
                        workflow_run_id=run.workflow_run_id,
                        fencing_token=run.fencing_token,
                        status="dispatched",
                    )
                    dispatched_count += 1
                elif execute_inline_if_no_dispatcher:
                    self._mark_dispatch_intent_safe(
                        ctx,
                        workflow_run_id=run.workflow_run_id,
                        fencing_token=run.fencing_token,
                        status="dispatched",
                    )
                    self.execute_workflow_run(ctx, run.workflow_run_id, fencing_token=run.fencing_token)
                    dispatched_count += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "workflow.dispatch_intent_reconcile_failed",
                    intent_id=intent.intent_id,
                    run_id=intent.workflow_run_id,
                    error_type=type(exc).__name__,
                )
        return dispatched_count

    def reconcile_stuck_running_nodes(
        self,
        *,
        now: datetime | None = None,
        stale_after_seconds: int = 600,
        limit: int = 25,
    ) -> int:
        """Detect workflow node_runs stuck in RUNNING after worker crash/Temporal disruption and fail them safely."""
        if not self._resolve_context or not hasattr(self._repo, "list_stuck_running_nodes"):
            return 0
        current = now or datetime.now(UTC)
        recovered = 0
        candidates = self._repo.list_stuck_running_nodes(
            current, stale_after_seconds=stale_after_seconds, limit=limit
        )
        for item in candidates:
            try:
                ctx = self._resolve_context(str(item["principal_id"]), str(item["tenant_id"]))
                rid = str(item["workflow_run_id"])
                nid = str(item["node_id"])
                ftok = int(item["fencing_token"])
                node_updated_at = item.get("node_updated_at")
                should_dispatch = False
                settled_status: str | None = None
                with self._repo.edit_run(ctx, rid) as progress:
                    run = progress.run
                    if run.status != WorkflowRunStatus.RUNNING or run.fencing_token != ftok:
                        continue
                    nr = progress.nodes.get(nid)
                    if nr is None or nr.status != WorkflowRunStatus.RUNNING:
                        continue
                    dsl = WorkflowDSL.model_validate(run.dsl_snapshot)
                    spec = next((n for n in dsl.nodes if n.id == nid), None)
                    effective_timeout = max(
                        int(stale_after_seconds),
                        int(spec.timeout_seconds if spec else stale_after_seconds) + 60,
                    )
                    ref_ts = nr.updated_at or node_updated_at
                    if ref_ts is not None and (current - ref_ts).total_seconds() < effective_timeout:
                        continue
                    msg = f"节点「{spec.title if spec else nid}」运行超时卡死（超过 {effective_timeout}s 未响应），已由后台巡检终止"
                    logs = list(nr.output_data.get("_logs") or [])
                    logs.append(_node_log("error", msg, ts=current))
                    policy = spec.failure_policy.on_error if spec else "fail"
                    if policy == "skip":
                        progress.change_node(
                            nid,
                            status=WorkflowRunStatus.SKIPPED,
                            error_message=msg,
                            completed_at=current,
                            output_data={**nr.output_data, "_logs": logs[-40:]},
                        )
                        progress.update(fencing_token=run.fencing_token + 1)
                        progress.queue_dispatch(reason="stuck_node_skipped")
                        should_dispatch = True
                    elif policy == "fallback":
                        fallback = spec.failure_policy.fallback_value if spec else None
                        progress.change_node(
                            nid,
                            status=WorkflowRunStatus.COMPLETED,
                            output_text=str(fallback if fallback is not None else ""),
                            error_message=msg,
                            completed_at=current,
                            output_data={**nr.output_data, "fallback": True, "value": fallback, "_logs": logs[-40:]},
                        )
                        progress.update(fencing_token=run.fencing_token + 1)
                        progress.queue_dispatch(reason="stuck_node_fallback")
                        should_dispatch = True
                    else:
                        progress.change_node(
                            nid,
                            status=WorkflowRunStatus.FAILED,
                            error_message=msg,
                            completed_at=current,
                            output_data={**nr.output_data, "_logs": logs[-40:]},
                        )
                        progress.update(status=WorkflowRunStatus.FAILED, error_message=msg, completed_at=current)
                        progress.emit_event(
                            "run.failed",
                            {"status": WorkflowRunStatus.FAILED.value, "node_id": nid, "error_message": msg[:240]},
                            dedup_key=f"run.failed:{rid}:stuck:{nid}:{nr.attempt}",
                        )
                        settled_status = WorkflowRunStatus.FAILED.value
                    recovered += 1
                if settled_status:
                    self._publish_run_settled(rid, settled_status)
                elif should_dispatch:
                    self._dispatch_run(ctx, self.get_run(ctx, rid), False, allow_inline_fallback=False)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "workflow.stuck_node_reconcile_failed",
                    run_id=item.get("workflow_run_id"),
                    node_id=item.get("node_id"),
                    error_type=type(exc).__name__,
                )
        return recovered

    def sweep_event_retention(self, *, now: datetime | None = None, limit: int = 20) -> int:
        """Periodically prune expired domain events beyond each stream's retention_days."""
        if not hasattr(self._repo, "sweep_expired_event_retention"):
            return 0
        return int(self._repo.sweep_expired_event_retention(now or datetime.now(UTC), limit=limit) or 0)

    def get_run(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowRunRecord:
        rec = self._repo.get_run(ctx, workflow_run_id)
        if rec is None:
            raise ResourceNotFoundError(f"Workflow run '{workflow_run_id}' not found")
        return rec

    def list_runs(
        self,
        ctx: TenantContext,
        workflow_id: str,
        *,
        limit: int = 30,
        channel: WorkflowExecutionChannel | None = None,
        environment: str | None = None,
        version_id: str | None = None,
        deployment_id: str | None = None,
        application_id: str | None = None,
        business_key: str | None = None,
        status: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[WorkflowRunRecord]:
        self.get_workflow(ctx, workflow_id)
        params = inspect.signature(self._repo.list_runs).parameters
        kwargs: dict[str, Any] = {"limit": limit}
        for key, val in (
            ("channel", channel),
            ("environment", environment),
            ("version_id", version_id),
            ("deployment_id", deployment_id),
            ("application_id", application_id),
            ("business_key", business_key),
            ("status", status),
            ("since", since),
            ("until", until),
        ):
            if val is not None and key in params:
                kwargs[key] = val
        runs = self._repo.list_runs(ctx, workflow_id, **kwargs)
        if channel is not None and "channel" not in params:
            runs = [r for r in runs if execution_channel_of(r.trigger_type) == channel]
        return runs

    def get_run_detail(self, ctx: TenantContext, workflow_run_id: str) -> tuple[WorkflowRunRecord, list[NodeRunRecord]]:
        progress = self._repo.progress(ctx, workflow_run_id)
        return progress.run, list(progress.nodes.values())

    def get_safe_run_detail(
        self, ctx: TenantContext, workflow_run_id: str
    ) -> tuple[WorkflowRunRecord, list[NodeRunRecord], dict[str, Any] | None, bool]:
        """Return run + node runs + sanitized read-only DSL snapshot stripped of internal execution_auth/secrets."""
        run, nodes = self.get_run_detail(ctx, workflow_run_id)
        raw_snap = run.dsl_snapshot
        snapshot_available = isinstance(raw_snap, Mapping) and bool(raw_snap.get("nodes"))
        safe_snap = sanitize_dsl_snapshot(raw_snap) if snapshot_available else None
        return run, nodes, safe_snap, snapshot_available

    def _authorize_run_control(self, ctx: TenantContext, run: WorkflowRunRecord) -> None:
        wf = self.get_workflow(ctx, run.workflow_id)
        if run.principal_id == ctx.principal_id:
            self._authorize_workflow_execute(ctx, wf)
        else:
            self._authorize_workflow_write(ctx, wf)

    def _execution_context(self, ctx: TenantContext, run: WorkflowRunRecord, wf: WorkflowRecord) -> TenantContext:
        if run.principal_id != ctx.principal_id:
            if not self._resolve_context:
                raise AuthorizationError("Cannot restore the execution principal")
            ctx = self._resolve_context(run.principal_id, run.tenant_id)
        self._authorize_workflow_execute(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow has been archived")
        return ctx

    def cancel_run(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowRunRecord:
        self._authorize_run_control(ctx, self.get_run(ctx, workflow_run_id))
        with self._repo.edit_run(ctx, workflow_run_id) as progress:
            if progress.run.status in TERMINAL_WORKFLOW_STATUSES:
                return progress.run
            progress.cancel(datetime.now(UTC))
        audit(self._audits, ctx, "workflow.run.cancel", "workflow_run", workflow_run_id)
        self._publish_run_settled(workflow_run_id, progress.run.status.value)
        self._notify_parent_subworkflow_settled(ctx, progress.run)
        if (
            progress.run.environment != "debug"
            and progress.run.trigger_type != "test"
            and execution_channel_of(progress.run.trigger_type) == "internal"
        ):
            self._notify_attention(ctx)
        return progress.run

    def fail_run(
        self, ctx: TenantContext, workflow_run_id: str, error_message: str, *, fencing_token: int | None = None,
    ) -> WorkflowRunRecord:
        """Ignore errors from an older dispatch, including failures arriving after cancellation."""
        msg = (error_message.strip() or "Workflow execution failed")[:1000]
        with self._repo.edit_run(ctx, workflow_run_id) as progress:
            if progress.expired(fencing_token) or progress.run.status in TERMINAL_WORKFLOW_STATUSES:
                return progress.run
            now = datetime.now(UTC)
            for key, node in progress.nodes.items():
                if node.status == WorkflowRunStatus.RUNNING:
                    logs = list(node.output_data.get("_logs") or [])
                    logs.append(_node_log("error", "工作流后台执行器异常终止", detail=msg, ts=now))
                    progress.change_node(
                        key, status=WorkflowRunStatus.FAILED, error_message=msg, completed_at=now,
                        output_data={**node.output_data, "_logs": logs[-40:]},
                    )
            progress.update(status=WorkflowRunStatus.FAILED, error_message=msg, completed_at=now)
        audit(self._audits, ctx, "workflow.run.fail", "workflow_run", workflow_run_id, metadata={"error": msg[:300]})
        self._publish_run_settled(workflow_run_id, progress.run.status.value)
        self._notify_parent_subworkflow_settled(ctx, progress.run)
        if execution_channel_of(progress.run.trigger_type) == "internal":
            self._notify_attention(ctx)
        return progress.run

    def _authorize_human_review_decision_maker(
        self,
        ctx: TenantContext,
        wf: WorkflowRecord | None,
        spec: WorkflowNodeSpec | None,
        *,
        invoked_by_agent: bool,
    ) -> None:
        if spec is None or spec.type != "human_review":
            raise AuthorizationError("仅支持对人工确认节点（human_review）提交审核结果")
        if invoked_by_agent and not spec.allow_agent_review:
            raise AuthorizationError(
                f"人工确认节点「{spec.title or spec.id}」未开启 Agent 授权处理，需由指定审核人人工确认"
            )
        allowed_principals = {p.strip() for p in (spec.reviewer_principal_ids or ()) if p and p.strip()}
        allowed_roles = {r.strip().lower() for r in (spec.reviewer_roles or ()) if r and r.strip()}
        if not allowed_principals and not allowed_roles:
            if wf is not None:
                self._authorize_workflow_execute(ctx, wf)
            return
        if ctx.principal_id in allowed_principals:
            return
        caller_roles: set[str] = {ctx.role.value.lower()}
        if wf is not None and wf.project_id and self._tenancy is not None:
            try:
                pm = self._tenancy.get_project_member(ctx, wf.project_id, ctx.principal_id)
                if pm is not None:
                    caller_roles.add(pm.role.value.lower())
            except Exception as exc:  # noqa: BLE001
                logger.debug("workflow.human_review_role_lookup_failed", project_id=wf.project_id, error_type=type(exc).__name__)
        if caller_roles & allowed_roles:
            return
        raise AuthorizationError(
            f"当前主体不满足人工确认节点「{spec.title or spec.id}」配置的决策者约束"
        )

    def _lookup_reviewer_label(self, ctx: TenantContext, principal_id: str) -> str | None:
        if self._tenancy is None or not hasattr(self._tenancy, "list_members"):
            return None
        try:
            member = next(
                (m for m in self._tenancy.list_members(ctx) if getattr(m, "principal_id", None) == principal_id),
                None,
            )
            if member is not None:
                dname = str(getattr(member, "display_name", "") or "").strip()
                email = str(getattr(member, "email", "") or "").strip()
                if dname and email:
                    return f"{dname} ({email})"
                if dname or email:
                    return dname or email
        except Exception as exc:  # noqa: BLE001
            logger.debug("workflow.reviewer_label_lookup_failed", principal_id=principal_id, error_type=type(exc).__name__)
        return None

    def list_approval_tasks(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str | None = None,
        workflow_run_id: str | None = None,
        ver: WorkflowVersionRecord | None = None,
        api_key: WorkflowApiKeyRecord | None = None,
        status: str | None = "pending",
        limit: int = 100,
    ) -> list[WorkflowApprovalTaskRecord]:
        if not hasattr(self._repo, "list_approval_tasks"):
            return []
        eff_dep = api_key.deployment_id if api_key is not None else None
        eff_app = api_key.application_id if api_key is not None else None
        eff_env = api_key.environment if (api_key is not None and api_key.environment in {"test", "prod"}) else None
        tasks = self._repo.list_approval_tasks(
            ctx,
            workflow_id=workflow_id,
            workflow_run_id=workflow_run_id,
            environment=eff_env,
            deployment_id=eff_dep,
            application_id=eff_app,
            status=status,
            limit=limit,
        )
        if ver is not None:
            filtered: list[WorkflowApprovalTaskRecord] = []
            run_cache: dict[str, WorkflowRunRecord] = {}
            for t in tasks:
                run = run_cache.get(t.workflow_run_id)
                if run is None:
                    run = self._repo.get_run(ctx, t.workflow_run_id)
                    if run is not None:
                        run_cache[t.workflow_run_id] = run
                if run is None:
                    continue
                try:
                    self.assert_api_run_access(ctx, workflow_id=workflow_id or run.workflow_id, ver=ver, run=run, api_key=api_key)
                except AuthorizationError:
                    continue
                filtered.append(t)
            return filtered
        return tasks

    def list_run_approvals(
        self,
        ctx: TenantContext,
        workflow_run_id: str,
        *,
        workflow_id: str | None = None,
        ver: WorkflowVersionRecord | None = None,
        api_key: WorkflowApiKeyRecord | None = None,
    ) -> list[dict[str, Any]]:
        run, nodes = self.get_run_detail(ctx, workflow_run_id)
        if ver is not None:
            self.assert_api_run_access(
                ctx, workflow_id=workflow_id or run.workflow_id, ver=ver, run=run, api_key=api_key
            )
        else:
            self.get_workflow(ctx, run.workflow_id)
        if hasattr(self._repo, "list_approval_tasks"):
            tasks = self._repo.list_approval_tasks(ctx, workflow_run_id=workflow_run_id, status=None, limit=200)
            if tasks:
                return [
                    {
                        "task_id": t.task_id,
                        "workflow_run_id": t.workflow_run_id,
                        "node_id": t.node_id,
                        "activation_seq": t.activation_seq,
                        "run_revision": t.run_revision,
                        "revision": t.revision,
                        "title": t.title,
                        "status": t.status,
                        "decision": t.decision,
                        "decided_by_actor_type": t.decided_by_actor_type,
                        "decided_by_label": t.decided_by_label,
                        "comment": (t.comment or "")[:500],
                        "attachment_file_ids": list(t.attachment_file_ids or ()),
                        "created_at": t.created_at.isoformat(),
                        "decided_at": t.decided_at.isoformat() if t.decided_at else None,
                    }
                    for t in tasks
                ]
        # Fallback for historical runs before 0041 approval_tasks table
        out: list[dict[str, Any]] = []
        for nr in nodes:
            if nr.node_type != "human_review" or nr.attempt == 0:
                continue
            od = nr.output_data if isinstance(nr.output_data, Mapping) else {}
            out.append(
                {
                    "task_id": od.get("task_id"),
                    "workflow_run_id": run.workflow_run_id,
                    "node_id": nr.node_id,
                    "activation_seq": int(od.get("activation_seq") or nr.attempt or 1),
                    "run_revision": int(run.revision or 1),
                    "revision": 1,
                    "title": (nr.pending_interaction or {}).get("title") or nr.node_id,
                    "status": "pending" if nr.status in {WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT} else str(od.get("decision") or nr.status.value.lower()),
                    "decision": od.get("decision"),
                    "decided_by_actor_type": od.get("reviewed_by_actor_type") or "user",
                    "decided_by_label": od.get("reviewed_by_label"),
                    "comment": str(od.get("comment") or od.get("reason") or "")[:500],
                    "attachment_file_ids": list(od.get("attachment_ids") or ()),
                    "created_at": (nr.started_at or nr.created_at).isoformat(),
                    "decided_at": od.get("reviewed_at"),
                }
            )
        return out

    def complete_approval_task(
        self,
        ctx: TenantContext,
        task_id: str,
        *,
        action: str | None = None,
        approved: bool | None = None,
        expected_revision: int | None = None,
        values: Mapping[str, Any] | None = None,
        comment: str = "",
        reason: str | None = None,
        attachment_file_ids: Sequence[str] = (),
        idempotency_key: str | None = None,
        api_key: WorkflowApiKeyRecord | None = None,
        delegated_approver_id: str | None = None,
        external_actor_ref: str | None = None,
        external_actor_label: str | None = None,
        ver: WorkflowVersionRecord | None = None,
        workflow_id: str | None = None,
        execute_inline: bool = False,
        allow_inline_fallback: bool = True,
        channel: WorkflowExecutionChannel = "internal",
    ) -> WorkflowRunRecord:
        if not hasattr(self._repo, "get_approval_task"):
            raise ResourceNotFoundError(f"Approval task '{task_id}' not found")
        task = self._repo.get_approval_task(ctx, task_id)
        if task is None:
            raise ResourceNotFoundError(f"Approval task '{task_id}' not found")
        if ver is not None:
            self.assert_api_task_access(
                ctx, workflow_id=workflow_id or task.workflow_id, ver=ver, task=task, api_key=api_key
            )
        return self.respond_human_review(
            ctx,
            task.workflow_run_id,
            task.node_id,
            approved=approved,
            action=action,
            values=values,
            comment=comment,
            reason=reason,
            attachment_file_ids=attachment_file_ids,
            execute_inline=execute_inline,
            allow_inline_fallback=allow_inline_fallback,
            task_id=task.task_id,
            expected_revision=expected_revision,
            idempotency_key=idempotency_key,
            api_key=api_key,
            delegated_approver_id=delegated_approver_id,
            external_actor_ref=external_actor_ref,
            external_actor_label=external_actor_label,
            channel=channel,
        )

    def respond_human_review(
        self,
        ctx: TenantContext,
        workflow_run_id: str,
        node_id: str,
        *,
        approved: bool | None = None,
        action: str | None = None,
        values: Mapping[str, Any] | None = None,
        comment: str = "",
        reason: str | None = None,
        attachment_file_ids: Sequence[str] = (),
        execute_inline: bool = False,
        allow_inline_fallback: bool = True,
        invoked_by_agent: bool = False,
        task_id: str | None = None,
        expected_revision: int | None = None,
        idempotency_key: str | None = None,
        api_key: WorkflowApiKeyRecord | None = None,
        delegated_approver_id: str | None = None,
        external_actor_ref: str | None = None,
        external_actor_label: str | None = None,
        channel: WorkflowExecutionChannel = "internal",
    ) -> WorkflowRunRecord:
        run = self.get_run(ctx, workflow_run_id)
        run_channel = execution_channel_of(run.trigger_type)
        effective_channel: WorkflowExecutionChannel = "external_api" if (channel == "external_api" or api_key is not None) else "internal"
        if effective_channel == "internal" and run_channel == "external_api":
            raise AuthorizationError("该运行实例由外部 API 发起，请在外部业务系统侧通过版本审批接口处理，禁止平台内跨渠道代审")
        if effective_channel == "external_api" and run_channel != "external_api":
            raise AuthorizationError("外部审批接口禁止操作平台内运行实例")

        dsl = WorkflowDSL.model_validate(run.dsl_snapshot)
        spec = next((n for n in dsl.nodes if n.id == node_id), None)
        if spec is None:
            raise ResourceNotFoundError(f"Node '{node_id}' not found in workflow run '{workflow_run_id}'")
        wf = self.get_workflow(ctx, run.workflow_id)

        # Resolve and strictly authorize the ACTUAL approver identity.
        # Machine API keys NEVER silently inherit their creator's personal approver role!
        clean_ext_actor = (external_actor_ref or "").strip()[:120] or None
        clean_ext_label = (external_actor_label or "").strip()[:120] or None
        if api_key is not None:
            if "respond_review" not in api_key.scopes:
                raise AuthorizationError("该 API Key 未被授予 respond_review 审批权限")
            clean_delegated = (delegated_approver_id or "").strip()
            if clean_ext_actor:
                # Zero-PII external directory mode: OA locally resolves assignee_policy and authorizes its own user.
                if api_key.allowed_delegated_approvers and spec.assignee_policy is None:
                    raise AuthorizationError("该 API Key 已限定仅允许白名单内的平台委托审批人，请提供 X-Delegated-Approver-Id")
                reviewer_principal_id = None
                reviewer_actor_type = "external_actor"
                reviewer_label = (
                    f"{clean_ext_label} ({clean_ext_actor})"
                    if (clean_ext_label and clean_ext_label != clean_ext_actor)
                    else clean_ext_actor
                )
            elif clean_delegated:
                if not api_key.allowed_delegated_approvers or clean_delegated not in api_key.allowed_delegated_approvers:
                    raise AuthorizationError("该委托审批人不在 API Key 的可信审批白名单范围内")
                if not self._resolve_context:
                    raise AuthenticationError("No execution context resolver configured")
                approver_ctx = self._resolve_context(clean_delegated, ctx.tenant_id)
                self._authorize_human_review_decision_maker(approver_ctx, wf, spec, invoked_by_agent=False)
                reviewer_principal_id = approver_ctx.principal_id
                reviewer_actor_type = "delegated_api"
                reviewer_label = self._lookup_reviewer_label(approver_ctx, approver_ctx.principal_id) or approver_ctx.principal_id
            else:
                raise AuthorizationError(
                    "通过外部 API Key 提交审批必须提供 X-External-Actor-Id（外部审批人标识）或 X-Delegated-Approver-Id，禁止隐式使用密钥创建者身份"
                )
        else:
            if effective_channel == "external_api" and clean_ext_actor:
                self._authorize_workflow_execute(ctx, wf)
                reviewer_principal_id = None
                reviewer_actor_type = "external_actor"
                reviewer_label = (
                    f"{clean_ext_label} ({clean_ext_actor})"
                    if (clean_ext_label and clean_ext_label != clean_ext_actor)
                    else clean_ext_actor
                )
            else:
                self._authorize_human_review_decision_maker(ctx, wf, spec, invoked_by_agent=invoked_by_agent)
                reviewer_principal_id = ctx.principal_id
                reviewer_actor_type = "agent" if invoked_by_agent else "user"
                reviewer_label = self._lookup_reviewer_label(ctx, ctx.principal_id)

        decision = review_action(spec, approved, action, require_explicit=True)
        clean_att_ids = [str(fid).strip() for fid in (attachment_file_ids or ()) if str(fid).strip()]
        if clean_att_ids and not spec.allow_response_attachments:
            raise ValueError("该人工确认节点未开启回传附件功能")
        resolved_attachments: list[dict[str, Any]] = []
        for fid in list(dict.fromkeys(clean_att_ids))[:10]:
            if self._files is not None and hasattr(self._files, "get_file"):
                meta = self._files.get_file(ctx, fid)
                resolved_attachments.append(
                    {
                        "file_id": meta.file_id,
                        "filename": meta.filename,
                        "content_type": meta.content_type,
                        "size_bytes": meta.size_bytes,
                    }
                )
            else:
                resolved_attachments.append({"file_id": fid, "filename": fid})

        clean_idem = (idempotency_key or "").strip()[:160] or None
        decision_fp = compute_request_fingerprint(
            inputs={
                "node_id": node_id,
                "task_id": task_id,
                "decision": decision,
                "values": dict(values or {}),
                "comment": (reason if reason is not None and reason.strip() else comment).strip(),
                "attachments": [a["file_id"] for a in resolved_attachments],
                "reviewer": reviewer_principal_id or clean_ext_actor or reviewer_label or "",
            }
        )
        idem_op = f"review:{task_id or f'{workflow_run_id}:{node_id}'}"
        if clean_idem and hasattr(self._repo, "lookup_idempotency"):
            existing_idem = self._repo.lookup_idempotency(
                ctx,
                workflow_id=run.workflow_id,
                deployment_id=run.deployment_id or "",
                application_id=run.application_id or "",
                environment=run.environment,
                operation=idem_op,
                idempotency_key=clean_idem,
            )
            if existing_idem is not None:
                if existing_idem.request_fingerprint != decision_fp:
                    raise IdempotencyConflictError("相同的审批 Idempotency-Key 携带了不一致的审批决策或表单内容")
                return self.get_run(ctx, workflow_run_id)

        needs_continuation = decision != "reject" or spec.on_reject == "continue" or has_reject_branch(dsl, spec.id)
        actor = self._execution_context(ctx, run, wf) if needs_continuation else ctx

        idempotent_replay = False
        with self._repo.edit_run(ctx, workflow_run_id) as progress:
            cur_node = progress.nodes.get(node_id)
            if cur_node is None:
                raise ResourceNotFoundError(f"Node '{node_id}' not found")
            # Check idempotent task replay inside the row lock to handle races cleanly
            if cur_node.status not in {WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT}:
                if clean_idem and task_id and hasattr(self._repo, "get_approval_task"):
                    prev_task = self._repo.get_approval_task(ctx, task_id)
                    if prev_task is not None and prev_task.idempotency_key == clean_idem:
                        prev_dec = "approve" if prev_task.decision == "approved" else ("reject" if prev_task.decision == "rejected" else (prev_task.decision or ""))
                        same_actor = (
                            prev_task.decided_by_principal_id == reviewer_principal_id
                            if reviewer_principal_id is not None
                            else (prev_task.decided_by_label or "") == (reviewer_label or "")
                        )
                        if prev_dec == decision and same_actor:
                            idempotent_replay = True
                        else:
                            raise IdempotencyConflictError("该审批任务已被其他决策处理")
                if not idempotent_replay:
                    raise RunConflictError(f"审批任务或节点 '{node_id}' 已处理、已取消或不在等待状态")
            if not idempotent_replay:
                # Loop re-entry safety: legacy nodes/{node_id}/respond without task_id must reject ambiguous round > 1
                if not task_id and int(cur_node.attempt or 1) > 1:
                    raise ResourceConflictError(
                        f"节点 '{node_id}' 已进入第 {cur_node.attempt} 轮循环重入，必须提供明确的 task_id 以避免误操作错误轮次"
                    )
                if expected_revision is None and progress.expired(run.fencing_token):
                    raise RunConflictError("Review is no longer active")
                decide(
                    progress,
                    dsl,
                    spec,
                    decision,
                    values or {},
                    comment,
                    reviewer_principal_id=reviewer_principal_id,
                    reviewer_label=reviewer_label,
                    reviewer_actor_type=reviewer_actor_type,
                    api_key_id=api_key.api_key_id if api_key is not None else None,
                    task_id=task_id,
                    expected_revision=expected_revision,
                    idempotency_key=clean_idem,
                    reason=reason,
                    attachments=resolved_attachments,
                )

        if idempotent_replay:
            return self.get_run(ctx, workflow_run_id)

        if clean_idem and hasattr(self._repo, "save_idempotency"):
            self._repo.save_idempotency(
                ctx,
                WorkflowIdempotencyRecord(
                    idempotency_id=f"wfi_{uuid.uuid4().hex[:20]}",
                    tenant_id=ctx.tenant_id,
                    workflow_id=run.workflow_id,
                    deployment_id=run.deployment_id or "",
                    application_id=run.application_id or "",
                    environment=run.environment,
                    operation=idem_op,
                    idempotency_key=clean_idem,
                    request_fingerprint=decision_fp,
                    resource_id=task_id or workflow_run_id,
                    response_status=200,
                    response_payload={"workflow_run_id": workflow_run_id, "decision": decision},
                    created_at=datetime.now(UTC),
                ),
            )

        audit(
            self._audits, ctx, f"workflow.human_review.{decision}", "workflow_run", workflow_run_id,
            metadata={
                "node_id": node_id,
                "task_id": task_id,
                "execution_channel": run_channel,
                "reviewer_principal_id": reviewer_principal_id,
                "external_actor_ref": clean_ext_actor,
                "reviewer_actor_type": reviewer_actor_type,
                "api_key_id": api_key.api_key_id if api_key is not None else None,
                "invoked_by_agent": invoked_by_agent,
                "attachment_count": len(resolved_attachments),
                "on_reject": spec.on_reject,
            },
        )
        if progress.run.status != WorkflowRunStatus.RUNNING:
            self._publish_run_settled(workflow_run_id, progress.run.status.value)
            if progress.run.status in TERMINAL_WORKFLOW_STATUSES:
                self._notify_parent_subworkflow_settled(ctx, progress.run)
            if run_channel == "internal":
                self._notify_attention(ctx)
            return progress.run
        resumed = self._dispatch_run(actor, progress.run, execute_inline, allow_inline_fallback=allow_inline_fallback)
        if run_channel == "internal":
            self._notify_attention(ctx)
        return resumed

    def recover_node_credential(
        self,
        ctx: TenantContext,
        workflow_run_id: str,
        node_id: str,
        *,
        connector_id: str | None = None,
        save_to_draft: bool = False,
        execute_inline: bool = False,
    ) -> dict[str, Any]:
        """Verify refreshed/selected credential via live probe and resume a paused `http_request` node in place."""
        if self._connectors is None:
            raise RuntimeError("Connector service is unavailable")
        run = self.get_run(ctx, workflow_run_id)
        wf = self.get_workflow(ctx, run.workflow_id)
        self._authorize_run_control(ctx, run)
        dsl = WorkflowDSL.model_validate(run.dsl_snapshot)
        spec = next((n for n in dsl.nodes if n.id == node_id), None)
        if spec is None:
            raise ResourceNotFoundError(f"Node '{node_id}' not found in workflow run '{workflow_run_id}'")
        if spec.type != "http_request":
            raise ValueError("仅支持对网络请求节点（http_request）执行凭证修复续跑")

        progress_view = self._repo.progress(ctx, workflow_run_id)
        cur_node = progress_view.nodes.get(node_id)
        if (
            cur_node is None
            or cur_node.status != WorkflowRunStatus.WAITING_INPUT
            or not isinstance(cur_node.pending_interaction, Mapping)
            or cur_node.pending_interaction.get("kind") != "credential_recovery"
        ):
            raise RunConflictError("该节点当前不处于等待凭证修复状态")

        target_connector_id = (
            (connector_id or "").strip()
            or str(cur_node.pending_interaction.get("connector_id") or "").strip()
            or (spec.connector_id or "").strip()
        )
        if not target_connector_id:
            raise ValueError("请先添加或选择一个可用的连接器凭证后再续跑")

        exec_auth = self._get_execution_auth(run)
        forbid_personal = bool(
            exec_auth.get("forbid_personal_resources", False)
            or wf.visibility != "personal"
            or ctx.principal_id != wf.owner_principal_id
            or exec_auth.get("execution_source") == "group"
        )
        inst = self._connectors._repo.get_installation(ctx, target_connector_id)
        if inst is None or inst.revoked_at is not None or not inst.enabled:
            raise ResourceNotFoundError(f"Connector installation '{target_connector_id}' not found or disabled")
        defn = self._connectors._repo.get_definition(ctx, inst.definition_id)
        if defn is None or not defn.enabled:
            raise ResourceNotFoundError("Connector definition unavailable")
        if defn.transport.value not in {"http_session", "http_api"}:
            raise ValueError("仅支持绑定 Chrome 登录态（http_session）或 HTTP API（http_api）连接器")
        if forbid_personal and (
            inst.scope.value == "personal"
            or defn.transport.value == "http_session"
            or defn.auth_type.value == "browser_session"
        ):
            raise AuthorizationError("组织、项目、群聊或定时工作流严禁绑定个人连接器或 Chrome 登录态")

        if self._connectors.authorize_runtime(ctx, target_connector_id, project_id=wf.project_id) is None:
            raise AuthorizationError("连接器尚未绑定有效凭证或登录态仍处于失效状态，请先刷新凭证")

        test_res = self._connectors.test_installation(ctx, target_connector_id, project_id=wf.project_id)
        if not test_res.get("ok"):
            raise ValueError(f"连接测试仍未通过：{test_res.get('error') or '请确认登录状态或凭证后重试'}")

        if save_to_draft:
            self._authorize_workflow_write(ctx, wf)
            try:
                draft_nodes = (wf.draft_dsl or {}).get("nodes") or []
                if any(isinstance(n, Mapping) and n.get("id") == node_id for n in draft_nodes):
                    self.patch_workflow(
                        ctx,
                        wf.workflow_id,
                        [
                            {
                                "op": "update_node",
                                "node_id": node_id,
                                "patch": {
                                    "http_auth_mode": "connector",
                                    "connector_id": target_connector_id,
                                },
                            }
                        ],
                    )
            except Exception as exc:  # noqa: BLE001
                logger.debug("workflow.recover_save_draft_skipped", workflow_id=wf.workflow_id, error_type=type(exc).__name__)

        actor = self._execution_context(ctx, run, wf)
        now = datetime.now(UTC)
        with self._repo.edit_run(ctx, workflow_run_id) as progress:
            if progress.expired(run.fencing_token):
                raise RunConflictError("Workflow run state changed concurrently; refresh and retry")
            locked_node = progress.nodes.get(node_id)
            if (
                locked_node is None
                or locked_node.status != WorkflowRunStatus.WAITING_INPUT
                or not isinstance(locked_node.pending_interaction, Mapping)
                or locked_node.pending_interaction.get("kind") != "credential_recovery"
            ):
                raise RunConflictError("该节点已不再处于等待凭证修复状态")
            new_outputs = dict(progress.run.outputs or {})
            overrides = dict(new_outputs.get("_connector_overrides") or {})
            overrides[node_id] = target_connector_id
            new_outputs["_connector_overrides"] = overrides
            logs = list(locked_node.output_data.get("_logs") or [])
            logs.append(
                _node_log(
                    "success",
                    f"连接器「{defn.display_name}」连通性校验通过，正在原地恢复执行",
                    detail=f"HTTP {test_res.get('status_code', 200)} · {test_res.get('latency_ms', 0)}ms",
                    ts=now,
                )
            )
            progress.change_node(
                node_id,
                status=WorkflowRunStatus.PENDING,
                pending_interaction=None,
                error_message=None,
                completed_at=None,
                output_data={**locked_node.output_data, "_logs": logs[-40:]},
            )
            progress.update(
                status=WorkflowRunStatus.RUNNING,
                outputs=new_outputs,
                error_message=None,
                completed_at=None,
                fencing_token=progress.run.fencing_token + 1,
            )

        audit(
            self._audits,
            ctx,
            "workflow.node.recover_credential",
            "workflow_run",
            workflow_run_id,
            metadata={
                "node_id": node_id,
                "connector_id": target_connector_id,
                "save_to_draft": save_to_draft,
            },
        )
        resumed = self._dispatch_run(actor, progress.run, execute_inline)
        self._notify_attention(ctx)
        return {
            "run": resumed,
            "connector_id": target_connector_id,
            "test_result": test_res,
        }

    def resume_run(
        self, ctx: TenantContext, workflow_run_id: str, *, retry_failed: bool = True, execute_inline: bool = False,
    ) -> WorkflowRunRecord:
        run = self.get_run(ctx, workflow_run_id)
        self._authorize_run_control(ctx, run)
        if run.status == WorkflowRunStatus.COMPLETED:
            return run
        actor = self._execution_context(ctx, run, self.get_workflow(ctx, run.workflow_id))
        with self._repo.edit_run(ctx, workflow_run_id) as progress:
            if progress.expired(run.fencing_token) or progress.run.status != WorkflowRunStatus.FAILED:
                raise RunConflictError("Only failed workflow runs can be retried")
            if retry_failed:
                for key, node in progress.nodes.items():
                    if node.status not in {WorkflowRunStatus.FAILED, WorkflowRunStatus.RUNNING}:
                        continue
                    if node.side_effect_committed:
                        raise RunConflictError(f"Node '{key}' already committed an external side effect")
                    progress.change_node(key, status=WorkflowRunStatus.PENDING, error_message=None, completed_at=None)
            progress.update(
                status=WorkflowRunStatus.RUNNING, error_message=None, completed_at=None,
                fencing_token=progress.run.fencing_token + 1,
            )
        resumed = self._dispatch_run(actor, progress.run, execute_inline)
        self._notify_attention(ctx)
        return resumed

    def _active_workflow(self, ctx: TenantContext, rid: str) -> tuple[WorkflowRecord, bool]:
        wf, has_loops = self._repo.execution_scope(ctx, rid)
        self._authorize_workflow_execute(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow has been archived")
        return wf, has_loops

    def plan_next_wave(
        self, ctx: TenantContext, workflow_run_id: str, *, fencing_token: int | None = None,
        advance_controls: bool = False,
    ) -> dict[str, Any]:
        """Settle local control flow, yielding to workers before any external call."""
        try:
            wf, has_loops = self._active_workflow(ctx, workflow_run_id)
            # Resolve external grants outside the progress row lock.
            active = self.get_run(ctx, workflow_run_id)
            if active.principal_id != ctx.principal_id or (fencing_token is not None and active.fencing_token != fencing_token):
                return {"action": "stop", "status": active.status.value, "ready_nodes": []}
            self._live_workflow_run(ctx, active, None, wf)
        except AuthorizationError as exc:
            failed = self.fail_run(ctx, workflow_run_id, f"执行权限已失效：{exc}", fencing_token=fencing_token)
            return {"action": "stop", "status": failed.status.value, "ready_nodes": []}
        except ResourceNotFoundError as exc:
            if self._repo.get_run(ctx, workflow_run_id) is None:
                raise
            failed = self.fail_run(ctx, workflow_run_id, f"关联工作流不可用：{exc}", fencing_token=fencing_token)
            return {"action": "stop", "status": failed.status.value, "ready_nodes": []}
        limit = None
        if self._policy_service is not None and has_loops:
            limit = self._policy_service.get_effective_policy(ctx, project_id=wf.project_id).max_workflow_loop_iterations
        with self._repo.edit_run(ctx, workflow_run_id) as progress:
            run = progress.run
            if progress.expired(fencing_token) or run.principal_id != ctx.principal_id:
                return {"action": "stop", "status": run.status.value, "ready_nodes": []}
            dsl = WorkflowDSL.model_validate(run.dsl_snapshot)
            planner = WavePlanner(progress, dsl, loop_limit=limit)
            # Bound the length of a short transaction even when back-edges are present.
            for wave in range(len(dsl.nodes) + 1):
                action, ready = planner.next()
                if not ready:
                    break
                specs = [planner.graph.nodes[key] for key in ready]
                if not advance_controls or wave == len(dsl.nodes) or any(s.type not in CONTROLS for s in specs):
                    for key in ready:
                        if progress.nodes[key].status == WorkflowRunStatus.PENDING:
                            progress.change_node(key, status=WorkflowRunStatus.READY)
                    break
                # Capture all inputs before reducing the results of this wave.
                attempts = [NodeAttempt(progress, dsl, spec) for spec in specs]
                for attempt in attempts:
                    attempt.commit(progress, attempt.perform(ctx))
            node_timeouts = {
                key: int(planner.graph.nodes[key].timeout_seconds or 300)
                for key in ready
                if key in planner.graph.nodes
            }
            result_wave = {
                "action": action,
                "status": progress.run.status.value,
                "ready_nodes": ready,
                "node_timeouts": node_timeouts,
            }
            wave_channel = execution_channel_of(progress.run.trigger_type)
        if result_wave["status"] in {
            WorkflowRunStatus.WAITING_APPROVAL.value,
            WorkflowRunStatus.WAITING_INPUT.value,
            WorkflowRunStatus.COMPLETED.value,
            WorkflowRunStatus.FAILED.value,
            WorkflowRunStatus.CANCELLED.value,
        }:
            self._publish_run_settled(workflow_run_id, result_wave["status"])
            if result_wave["status"] in {
                WorkflowRunStatus.COMPLETED.value,
                WorkflowRunStatus.FAILED.value,
                WorkflowRunStatus.CANCELLED.value,
            }:
                self._notify_parent_subworkflow_settled(ctx, progress.run)
            if wave_channel == "internal":
                self._notify_attention(ctx)
        return result_wave

    def execute_single_node(
        self, ctx: TenantContext, workflow_run_id: str, node_id: str, *, fencing_token: int | None = None,
    ) -> dict[str, Any]:
        wf, _ = self._active_workflow(ctx, workflow_run_id)
        with self._repo.edit_run(ctx, workflow_run_id) as progress:
            run = progress.run
            if progress.expired(fencing_token) or run.status in TERMINAL_WORKFLOW_STATUSES:
                return {"node_id": node_id, "status": run.status.value, "reused": True}
            if run.principal_id != ctx.principal_id:
                raise AuthorizationError("Workflow execution principal changed")
            node = progress.nodes.get(node_id)
            if node is None:
                raise ResourceNotFoundError(f"Node '{node_id}' missing from DSL snapshot")
            if node.status != WorkflowRunStatus.READY or run.status != WorkflowRunStatus.RUNNING:
                return {"node_id": node_id, "status": node.status.value, "reused": True}
            dsl = WorkflowDSL.model_validate(run.dsl_snapshot)
            spec = next(n for n in dsl.nodes if n.id == node_id)
            attempt = NodeAttempt(progress, dsl, spec)

        def perform_node(actor: TenantContext, *, run: WorkflowRunRecord, dsl: WorkflowDSL, **kwargs: Any):
            authorized = self._live_workflow_run(actor, run, dsl, wf)
            return self._run_node_body(actor, run=authorized, dsl=dsl, **kwargs)

        result = attempt.perform(ctx, perform_node)
        with self._repo.edit_run(ctx, workflow_run_id, node_id=node_id) as progress:
            committed = attempt.commit(progress, result)
            node_channel = execution_channel_of(progress.run.trigger_type)
        if committed.status in {
            WorkflowRunStatus.WAITING_APPROVAL,
            WorkflowRunStatus.WAITING_INPUT,
            WorkflowRunStatus.FAILED,
        }:
            self._publish_run_settled(workflow_run_id, committed.status.value)
            if node_channel == "internal":
                self._notify_attention(ctx)
            # Race-free post-commit check for async subworkflow that may have finished before parent committed WAITING
            pi = committed.pending_interaction if isinstance(committed.pending_interaction, Mapping) else None
            if (
                committed.status in {WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT}
                and pi
                and pi.get("kind") == "subworkflow_wait"
                and pi.get("sub_run_id")
            ):
                try:
                    sub_run = self._repo.get_run(ctx, str(pi["sub_run_id"]))
                    if sub_run is not None and sub_run.status in TERMINAL_WORKFLOW_STATUSES:
                        self._notify_parent_subworkflow_settled(ctx, sub_run)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("workflow.subworkflow_post_commit_recheck_ignored", error_type=type(exc).__name__)
        response = {"node_id": node_id, "status": committed.status.value}
        if committed.status == WorkflowRunStatus.FAILED:
            response["error"] = committed.error_message
        return response

    def run_single_node(
        self,
        ctx: TenantContext,
        workflow_id: str,
        node_id: str,
        *,
        inputs: Mapping[str, Any] | None = None,
        dsl_override: Mapping[str, Any] | None = None,
        source_run_id: str | None = None,
        mock_review_decision: str | None = None,
    ) -> NodeRunRecord:
        """Execute a single workflow node standalone in an ephemeral DEBUG context without creating a persistent run."""
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_execute(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow has been archived")
        if dsl_override is not None:
            self._authorize_workflow_write(ctx, wf)
            parsed_dsl, report = self.validate_dsl(
                ctx,
                dsl_override,
                visibility=wf.visibility,
                project_id=wf.project_id,
                current_workflow_id=workflow_id,
            )
            if parsed_dsl is None:
                errs = "; ".join(i.message for i in report.issues if i.severity == "error")
                raise ValueError(f"无效的草稿 DSL：{errs or '格式错误'}")
            dsl = parsed_dsl
        else:
            dsl = WorkflowDSL.model_validate(wf.draft_dsl)
        spec = next((n for n in dsl.nodes if n.id == node_id), None)
        if spec is None:
            raise ResourceNotFoundError(f"Node '{node_id}' not found in workflow")
        if spec.type == "http_request":
            raise ValueError("数据接口请求与网页采集节点当前已禁用，无法单独运行")

        now = datetime.now(UTC)
        seeded_inputs: dict[str, Any] = {}
        for key, fspec in dsl.inputs.items():
            if fspec.default is not None:
                seeded_inputs[key] = fspec.default
        seeded_state: dict[str, Any] = {
            key: fspec.default for key, fspec in dsl.state_schema.items() if fspec.default is not None
        }
        prior_nodes: dict[str, NodeRunRecord] = {}

        # Strict isolation: NEVER implicitly load latest run (which could be PROD/TEST)!
        # Only explicit DEBUG runs owned by the current principal may seed single-node context.
        if source_run_id:
            candidate = self._repo.get_run(ctx, source_run_id)
            if candidate is None or candidate.workflow_id != workflow_id:
                raise ResourceNotFoundError(f"Source debug run '{source_run_id}' not found")
            if candidate.environment != "debug" and candidate.trigger_type != "test":
                raise AuthorizationError("单节点调试禁止引用 TEST / PROD / 历史正式运行实例数据，仅可引用本人 DEBUG 实例")
            if candidate.principal_id != ctx.principal_id:
                raise AuthorizationError("单节点调试仅允许引用本人发起的 DEBUG 实例")
            prev_progress = self._repo.progress(ctx, candidate.workflow_run_id)
            seeded_inputs.update(dict(prev_progress.run.inputs or {}))
            prev_state = (prev_progress.run.outputs or {}).get("_state")
            if isinstance(prev_state, Mapping):
                seeded_state.update(dict(prev_state))
            for nid, nr in prev_progress.nodes.items():
                if nid != node_id:
                    prior_nodes[nid] = nr

        if inputs:
            seeded_inputs.update(dict(inputs))

        clean_mock = (mock_review_decision or "").strip().lower() or None
        debug_review_mode = (
            "auto_reject"
            if clean_mock in {"reject", "rejected", "auto_reject"}
            else ("pause" if clean_mock == "pause" else "auto_approve")
        )
        env_cfg = (wf.environment_configs or {}).get("debug")
        debug_bindings = (
            dict(env_cfg.get("connector_bindings") or {})
            if isinstance(env_cfg, Mapping)
            else {}
        )
        exec_auth_meta = self._build_execution_auth_metadata(
            ctx,
            wf,
            trigger_type="test",
            environment="debug",
            debug_review_mode=debug_review_mode,
            connector_bindings=debug_bindings,
        )
        snap_dict = dsl.model_dump(mode="json")
        snap_meta = dict(snap_dict.get("metadata") or {})
        snap_meta["execution_auth"] = exec_auth_meta
        snap_dict["metadata"] = snap_meta

        synthetic_run_id = f"wfr_single_{uuid.uuid4().hex[:12]}"
        synthetic_run = WorkflowRunRecord(
            workflow_run_id=synthetic_run_id,
            tenant_id=ctx.tenant_id,
            workflow_id=wf.workflow_id,
            version_id=None,
            workspace_id=wf.workspace_id,
            principal_id=ctx.principal_id,
            trigger_type="test",
            schedule_id=None,
            status=WorkflowRunStatus.RUNNING,
            inputs=seeded_inputs,
            outputs={"_state": seeded_state} if seeded_state else {},
            dsl_snapshot=snap_dict,
            error_message=None,
            fencing_token=1,
            temporal_workflow_id=None,
            started_at=now,
            completed_at=None,
            created_at=now,
            updated_at=now,
            environment="debug",
            caller_principal_type="user",
        )
        nodes_map: dict[str, NodeRunRecord] = {}
        for n in dsl.nodes:
            if n.id != node_id and n.id in prior_nodes:
                nodes_map[n.id] = prior_nodes[n.id]
            else:
                nodes_map[n.id] = NodeRunRecord(
                    node_run_id=f"nr_single_{uuid.uuid4().hex[:12]}",
                    tenant_id=ctx.tenant_id,
                    workflow_run_id=synthetic_run_id,
                    node_id=n.id,
                    node_type=n.type,
                    attempt=0,
                    status=WorkflowRunStatus.READY if n.id == node_id else WorkflowRunStatus.PENDING,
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
                )

        progress = WorkflowProgress(run=synthetic_run, nodes=nodes_map)
        attempt = NodeAttempt(progress, dsl, spec)
        return attempt.perform(ctx, self._run_node_body)

    def _resolve_connector_for_node(
        self,
        ctx: TenantContext,
        *,
        run: WorkflowRunRecord,
        logical_connector_id: str,
    ) -> str:
        """Resolve a logical connector slot strictly within the run's environment.

        Missing mappings in TEST/PROD/DEBUG are rejected immediately and NEVER fall back to PROD.
        """
        raw_id = (logical_connector_id or "").strip()
        if not raw_id:
            raise ValueError("节点未配置连接器或逻辑槽位")
        wf_record = self._repo.get_workflow(ctx, run.workflow_id) if self._repo is not None else None
        exec_auth = self._get_execution_auth(run)
        run_env = str(getattr(run, "environment", None) or exec_auth.get("environment") or "legacy").strip().lower()

        env_configs = wf_record.environment_configs if (wf_record is not None and isinstance(wf_record.environment_configs, Mapping)) else {}
        current_bindings: dict[str, str] = {}
        env_entry = env_configs.get(run_env)
        if isinstance(env_entry, Mapping) and isinstance(env_entry.get("connector_bindings"), Mapping):
            current_bindings.update(
                {str(k).strip(): str(v).strip() for k, v in env_entry["connector_bindings"].items() if str(k).strip() and str(v).strip()}
            )
        if isinstance(exec_auth.get("connector_bindings"), Mapping):
            current_bindings.update(
                {str(k).strip(): str(v).strip() for k, v in exec_auth["connector_bindings"].items() if str(k).strip() and str(v).strip()}
            )

        all_slot_keys: set[str] = set()
        prod_physical_ids: set[str] = set()
        for ename, ecfg in env_configs.items():
            if isinstance(ecfg, Mapping) and isinstance(ecfg.get("connector_bindings"), Mapping):
                for sk, pv in ecfg["connector_bindings"].items():
                    if str(sk).strip():
                        all_slot_keys.add(str(sk).strip())
                    if str(ename).strip().lower() == "prod" and str(pv).strip():
                        prod_physical_ids.add(str(pv).strip())

        is_logical_slot = raw_id.startswith(("slot:", "env:")) or raw_id in all_slot_keys
        if is_logical_slot:
            resolved = current_bindings.get(raw_id)
            if not resolved:
                raise AuthorizationError(
                    f"环境 '{run_env}' 缺少逻辑连接器 '{raw_id}' 的映射配置，已拒绝执行（严禁回退至生产连接器）"
                )
            if run_env in {"debug", "test"} and resolved in prod_physical_ids and resolved not in set(
                (env_configs.get(run_env) or {}).get("connector_bindings", {}).values()
                if isinstance(env_configs.get(run_env), Mapping)
                else ()
            ):
                raise AuthorizationError(f"环境 '{run_env}' 禁止引用生产连接器 '{resolved}'")
            return resolved

        # Guard against hardcoded production physical connector IDs leaking into TEST or DEBUG
        if run_env in {"debug", "test"} and raw_id in prod_physical_ids and raw_id not in set(current_bindings.values()):
            raise AuthorizationError(
                f"环境 '{run_env}' 禁止直接调用已归属生产环境的连接器 '{raw_id}'，请改为逻辑槽位并配置独立测试连接器"
            )
        return raw_id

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
        if spec.type in CONTROLS:
            return control_result(run, dsl, spec, context, resolved_inputs, node_runs, node_logs)

        if spec.type == "code":
            code_inputs = {**dict(run.inputs or {}), **resolved_inputs}
            node_logs.append(
                _node_log(
                    "info",
                    f"启动隔离 Python 沙箱执行 main()（超时 {min(spec.timeout_seconds, 15)}s）",
                    detail=(f"入参字段: {', '.join(str(k) for k in code_inputs)}" if code_inputs else None),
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
            pub_keys = [str(k) for k in out_data if not str(k).startswith("_")]
            node_logs.append(
                _node_log(
                    "info",
                    f"沙箱执行返回 {len(pub_keys)} 个结构化字段",
                    detail=(", ".join(pub_keys) if pub_keys else None),
                )
            )
            return (out_text, out_data, [], None, None, False)

        if spec.type == "human_review":
            prompt_text = str(resolve_templates(spec.review_prompt or spec.title or "请确认工作流下一步执行", context))
            upstream_text, upstream_arts = upstream_content(dsl, spec.id, node_runs)
            review_attachments = self._resolve_review_attachments(
                ctx,
                run=run,
                sources=spec.review_attachment_sources,
                fallback_file_ids=upstream_arts,
                context=context,
            )
            exec_auth = self._get_execution_auth(run)
            run_env = str(getattr(run, "environment", None) or ("debug" if run.trigger_type == "test" else "legacy"))
            is_debug_env = run_env == "debug" or run.trigger_type == "test"
            debug_mode = str(exec_auth.get("debug_review_mode") or ("auto_approve" if run.trigger_type == "test" else "pause"))
            if is_debug_env and debug_mode in {"auto_approve", "auto_reject"}:
                is_rej = debug_mode == "auto_reject"
                node_logs.append(
                    _node_log(
                        "warn" if is_rej else "info",
                        "调试模式模拟驳回人工确认节点" if is_rej else "试运行模式自动通过人工确认节点",
                        detail=prompt_text[:200],
                    )
                )
                return (
                    (f"[调试模式模拟驳回] {prompt_text}" if is_rej else (upstream_text or f"[测试模式自动通过人工审核] {prompt_text}")),
                    {
                        "approved": not is_rej,
                        "decision": "rejected" if is_rej else "approved",
                        "branch": "rejected" if is_rej else "approved",
                        "reason": "调试模式模拟驳回" if is_rej else "试运行自动通过",
                        "comment": "调试模式模拟驳回" if is_rej else "试运行自动通过",
                        "reviewed_by_label": "调试模拟" if is_rej else "试运行自动通过",
                        "attachments": review_attachments,
                        "attachment_ids": [a["file_id"] for a in review_attachments],
                        "test_mode": True,
                    },
                    list(dict.fromkeys([*upstream_arts, *(a["file_id"] for a in review_attachments)])),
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

            review_title = spec.title or "人工审核确认"
            is_external_api = execution_channel_of(run.trigger_type) == "external_api"
            resolved_policy = self._resolve_assignee_policy(spec, context)
            resolved_status_text = (
                str(resolve_templates(spec.status_text, context)).strip()
                if spec.status_text.strip()
                else f"待{review_title}"
            )
            node_attempt = max(1, int(existing_node_run.attempt or 1)) if existing_node_run else 1
            rendered_commands = self._render_node_commands(run, spec, node_attempt, context)
            notifications: list[dict[str, Any]] = []
            if spec.notify_platform and not is_debug_env and not is_external_api:
                notifications.append(
                    {
                        "id": "platform",
                        "channel_type": "platform",
                        "label": "平台待办提醒",
                        "status": "sent",
                    }
                )
            notify_ctx = {
                **context,
                "review": {
                    "title": review_title,
                    "prompt": prompt_text,
                    "run_id": run.workflow_run_id,
                    "workflow_id": run.workflow_id,
                    "node_id": spec.id,
                    "attachments": review_attachments,
                },
            }
            for idx, ch in enumerate(spec.notify_channels):
                ch_label = ch.label or ch.tool_name or (ch.webhook_url or f"通知渠道 {idx + 1}")
                if is_debug_env:
                    notifications.append(
                        {
                            "id": ch.id or f"ch_{idx + 1}",
                            "channel_type": ch.channel_type,
                            "label": ch_label,
                            "status": "simulated_dry_run",
                        }
                    )
                    node_logs.append(_node_log("info", f"DEBUG 模式已跳过外部通知发送：{ch_label}（dry-run）"))
                    continue
                rendered_title = str(resolve_templates(ch.title_template or f"【人工确认】{review_title}", notify_ctx)).strip()
                rendered_msg = str(resolve_templates(ch.message_template or prompt_text, notify_ctx)).strip()
                rendered_recipients = [
                    str(resolve_templates(r, notify_ctx)).strip() for r in ch.recipients if str(r).strip()
                ]
                try:
                    if ch.channel_type == "connector":
                        if not ch.connector_id or not ch.tool_name:
                            raise ValueError("外部通知连接器缺少 connector_id 或 tool_name")
                        resolved_notify_conn = self._resolve_connector_for_node(
                            ctx, run=run, logical_connector_id=ch.connector_id
                        )
                        raw_args = resolve_templates(ch.tool_args, notify_ctx)
                        call_args = dict(raw_args) if isinstance(raw_args, Mapping) else {}
                        call_args.setdefault("title", rendered_title)
                        call_args.setdefault("subject", rendered_title)
                        call_args.setdefault("message", rendered_msg)
                        call_args.setdefault("content", rendered_msg)
                        if rendered_recipients:
                            call_args.setdefault("recipients", rendered_recipients)
                            call_args.setdefault("to", rendered_recipients[0] if len(rendered_recipients) == 1 else rendered_recipients)
                        if review_attachments:
                            call_args.setdefault("attachments", review_attachments)
                            call_args.setdefault("attachment_ids", [a["file_id"] for a in review_attachments])
                        call_args.setdefault("workflow_run_id", run.workflow_run_id)
                        call_args.setdefault("node_id", spec.id)
                        self._authorize_and_invoke_connector_tool(
                            ctx,
                            run=run,
                            connector_id=resolved_notify_conn,
                            tool_name=ch.tool_name,
                            arguments=call_args,
                            node_logs=node_logs,
                            log_prefix="发送人工确认通知",
                        )
                        notifications.append(
                            {
                                "id": ch.id or f"ch_{idx + 1}",
                                "channel_type": "connector",
                                "label": ch_label,
                                "connector_id": resolved_notify_conn,
                                "tool_name": ch.tool_name,
                                "status": "sent",
                            }
                        )
                    elif ch.channel_type == "webhook":
                        dispatch_webhook_notification(
                            ch.webhook_url or "",
                            title=rendered_title,
                            message=rendered_msg,
                            workflow_run_id=run.workflow_run_id,
                            node_id=spec.id,
                            recipients=rendered_recipients,
                            attachments=review_attachments,
                        )
                        notifications.append(
                            {
                                "id": ch.id or f"ch_{idx + 1}",
                                "channel_type": "webhook",
                                "label": ch_label,
                                "status": "sent",
                            }
                        )
                        node_logs.append(_node_log("info", f"已发送 Webhook 人工确认通知：{ch_label}"))
                except Exception as exc:  # noqa: BLE001 - external notification failure must not discard review pause
                    err_msg = str(exc)[:240]
                    notifications.append(
                        {
                            "id": ch.id or f"ch_{idx + 1}",
                            "channel_type": ch.channel_type,
                            "label": ch_label,
                            "status": "failed",
                            "detail": err_msg,
                        }
                    )
                    node_logs.append(_node_log("warn", f"外部通知渠道「{ch_label}」发送失败", detail=err_msg))

            wait_payload = {
                "kind": "human_input" if spec.review_fields else "approval",
                "workflow_run_id": run.workflow_run_id,
                "node_id": spec.id,
                "title": review_title,
                "status_text": resolved_status_text,
                "approval_mode": spec.approval_mode,
                "assignee_policy": resolved_policy,
                "prompt": prompt_text,
                "fields": list(spec.review_fields or []),
                "allow_skip": bool(spec.allow_skip),
                "allow_response_attachments": bool(spec.allow_response_attachments),
                "require_reason_on_reject": bool(spec.require_reason_on_reject),
                "on_reject": spec.on_reject,
                "notify_platform": bool(spec.notify_platform and not is_external_api),
                "notifications": notifications,
                "attachments": review_attachments,
                "upstream_preview": upstream_preview,
            }
            if rendered_commands:
                node_logs.append(
                    _node_log(
                        "info",
                        f"{'已生成外部业务指令' if is_external_api else '外部指令预览（平台内运行跳过下发）'}：{', '.join(c['code'] for c in rendered_commands)}",
                    )
                )
            node_logs.append(
                _node_log(
                    "info",
                    f"准备人工审核上下文（附件 {len(review_attachments)} 个 · 通知渠道 {len(notifications)} 个）",
                    detail=prompt_text[:200],
                )
            )
            return (
                prompt_text,
                {
                    "upstream_preview": upstream_preview,
                    "review_attachments": review_attachments,
                    "notifications": notifications,
                    "status_text": resolved_status_text,
                    "approval_mode": spec.approval_mode,
                    "assignee_policy": resolved_policy,
                    **({"_commands": rendered_commands} if rendered_commands else {}),
                },
                [a["file_id"] for a in review_attachments],
                None,
                wait_payload,
                False,
            )

        if spec.type == "knowledge":
            if self._knowledge is None:
                raise RuntimeError("Knowledge service is unavailable")
            from packages.platform_core.application.agent_knowledge import _retrieve
            from packages.platform_core.application.rag import RETRIEVAL_TOP_K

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
            hits = _retrieve(self._knowledge, ctx, spaces, query_text, exact=False)[:RETRIEVAL_TOP_K]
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
                if exec_auth.get("execution_source") == "group":
                    item = self._files.get_file(ctx, fid)
                    if (not item.project_id or item.project_id != exec_auth.get("caller_project_id")
                            or item.workspace_id != run.workspace_id):
                        raise AuthorizationError("工作流仅可读取当前项目的文件。")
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

        if spec.type == "http_request":
            raise ValueError("数据接口请求与网页采集节点当前已禁用，无法执行")

        if spec.type == "tool":
            resolved_args = resolve_templates(spec.tool_args, context)
            run_env = str(getattr(run, "environment", None) or ("debug" if run.trigger_type == "test" else "legacy"))
            is_debug_env = run_env == "debug" or run.trigger_type == "test"
            if is_debug_env and spec.has_side_effect:
                node_logs.append(
                    _node_log(
                        "warn",
                        f"DEBUG 环境安全拦截副作用工具：{spec.tool_name}（dry-run，生产调用次数=0）",
                        detail=json.dumps(resolved_args, ensure_ascii=False)[:240],
                    )
                )
                return (
                    f"[DEBUG 模拟外写] 已拦截外部副作用工具 {spec.tool_name} 的真实写入调用（dry-run）",
                    {"dry_run": True, "environment": "debug", "tool_name": spec.tool_name, "args": resolved_args},
                    [],
                    None,
                    None,
                    False,
                )
            if spec.connector_id and self._connectors is not None:
                resolved_conn_id = self._resolve_connector_for_node(
                    ctx, run=run, logical_connector_id=spec.connector_id
                )
                attempt_num = max(1, (existing_node_run.attempt if existing_node_run else 1))
                seid = side_effect_id_for(
                    tenant_id=ctx.tenant_id,
                    workflow_run_id=run.workflow_run_id,
                    node_id=spec.id,
                    attempt=attempt_num,
                    environment=run_env,
                    operation_key=f"tool:{resolved_conn_id}:{spec.tool_name}",
                )
                if spec.has_side_effect and hasattr(self._repo, "prepare_side_effect"):
                    should_exec, prev_summary = self._repo.prepare_side_effect(
                        ctx,
                        side_effect_id=seid,
                        workflow_run_id=run.workflow_run_id,
                        node_id=spec.id,
                        attempt=attempt_num,
                        environment=run_env,
                        operation_key=f"tool:{resolved_conn_id}:{spec.tool_name}",
                    )
                    if not should_exec and prev_summary is not None:
                        node_logs.append(
                            _node_log(
                                "info",
                                f"命中外部回写幂等账本（{seid}），跳过重复执行",
                            )
                        )
                        cached_res = prev_summary.get("result")
                        return (
                            json.dumps(cached_res, ensure_ascii=False) if not isinstance(cached_res, str) else cached_res,
                            {
                                "result": cached_res,
                                "tool_name": spec.tool_name,
                                "side_effect_id": seid,
                                "deduplicated": True,
                            },
                            [],
                            None,
                            None,
                            True,
                        )
                call_args = dict(resolved_args) if isinstance(resolved_args, Mapping) else {}
                if spec.has_side_effect:
                    call_args.setdefault("side_effect_id", seid)
                res = self._authorize_and_invoke_connector_tool(
                    ctx,
                    run=run,
                    connector_id=resolved_conn_id,
                    tool_name=spec.tool_name or "",
                    arguments=call_args,
                    node_logs=node_logs,
                )
                if spec.has_side_effect and hasattr(self._repo, "commit_side_effect"):
                    self._repo.commit_side_effect(
                        ctx,
                        side_effect_id=seid,
                        status="committed",
                        result_summary={"result": res, "tool_name": spec.tool_name, "connector_id": resolved_conn_id},
                    )
                return (
                    json.dumps(res, ensure_ascii=False) if not isinstance(res, str) else res,
                    {
                        "result": res,
                        "tool_name": spec.tool_name,
                        "connector_id": resolved_conn_id,
                        **({"side_effect_id": seid} if spec.has_side_effect else {}),
                    },
                    [],
                    None,
                    None,
                    bool(spec.has_side_effect),
                )
            raise ValueError(f"Tool node '{spec.id}' requires an authorized connector_id")

        if spec.type == "subworkflow":
            return self._execute_subworkflow_node(
                ctx,
                run=run,
                spec=spec,
                resolved_inputs=resolved_inputs,
                node_logs=node_logs,
                existing_node_run=existing_node_run,
            )

        if spec.type == "timer":
            return self._execute_timer_node(
                ctx,
                run=run,
                spec=spec,
                context=context,
                node_logs=node_logs,
            )

        if spec.type == "for_each":
            return self._execute_for_each_node(
                ctx,
                run=run,
                dsl=dsl,
                spec=spec,
                context=context,
                resolved_inputs=resolved_inputs,
                node_logs=node_logs,
            )

        if spec.type == "resource_lease":
            return self._execute_resource_lease_node(
                ctx,
                run=run,
                spec=spec,
                context=context,
                resolved_inputs=resolved_inputs,
                node_logs=node_logs,
            )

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

            out_contract = spec.output_contract or WorkflowIOContract(
                format="json", xml_root="response", carry_files=False, file_transfer_mode="file_id"
            )
            structured_output: dict[str, Any] | None = None
            if spec.output_fields:
                structured_output = {}
                for fname, fspec in spec.output_fields.items():
                    tpl = (fspec.value_template or "").strip()
                    if tpl:
                        raw_val = resolve_templates(tpl, context)
                    elif fspec.default is not None:
                        raw_val = fspec.default
                    else:
                        # Fallback: look up matching key from immediate upstream nodes or auto approval context
                        matched_val = None
                        for udata in upstream_data.values():
                            if isinstance(udata, Mapping) and fname in udata:
                                matched_val = udata[fname]
                                break
                        if matched_val is None and isinstance(context.get("approval"), Mapping) and fname in context["approval"]:
                            matched_val = context["approval"][fname]
                        raw_val = matched_val
                    if raw_val is None or (isinstance(raw_val, str) and not raw_val.strip() and fspec.type != "string"):
                        if fspec.default is not None:
                            raw_val = fspec.default
                        elif fspec.required:
                            raise ValueError(f"输出节点必填字段 '{fname}' 缺少有效值或上游映射")
                        else:
                            structured_output[fname] = None
                            continue
                    structured_output[fname] = coerce_field_value(fname, raw_val, fspec.type)

            body_text = str(resolve_templates(spec.instruction, context)).strip() if spec.instruction.strip() else ""
            if not body_text:
                if structured_output is not None:
                    if out_contract.format == "xml":
                        body_text = serialize_to_xml(structured_output, root_tag=out_contract.xml_root or "response")
                    else:
                        body_text = json.dumps(structured_output, ensure_ascii=False, indent=2)
                else:
                    body_text = "\n\n".join(parts)

            if spec.masking_policy is not None and spec.masking_policy.enabled:
                total_resp_hits = 0
                if structured_output is not None:
                    masked_struct, h1 = mask_value(structured_output, spec.masking_policy, scope="api_response")
                    if isinstance(masked_struct, dict):
                        structured_output = masked_struct
                    total_resp_hits += h1
                masked_body, h2 = mask_text(body_text, spec.masking_policy, scope="api_response")
                body_text = masked_body
                total_resp_hits += h2
                if total_resp_hits > 0:
                    node_logs.append(
                        _node_log("info", f"已对输出响应执行数据脱敏（命中 {total_resp_hits} 处）")
                    )

            node_attempt = max(1, int(existing_node_run.attempt or 1)) if existing_node_run else 1
            rendered_commands = self._render_node_commands(run, spec, node_attempt, context)
            resolved_out_status = (
                str(resolve_templates(spec.status_text, context)).strip()
                if spec.status_text.strip()
                else ""
            )
            art_ids = list(dict.fromkeys(inherited_arts))
            out_data: dict[str, Any] = {
                "artifact_type": spec.artifact_type or "text",
                "response_format": out_contract.format,
                "response_xml_root": out_contract.xml_root or "response",
                "upstream": upstream_data,
                **({"status_text": resolved_out_status} if resolved_out_status else {}),
                **({"_commands": rendered_commands} if rendered_commands else {}),
            }
            if rendered_commands:
                is_external_api = execution_channel_of(run.trigger_type) == "external_api"
                node_logs.append(
                    _node_log(
                        "info",
                        f"{'已生成外部业务指令' if is_external_api else '外部指令预览（平台内运行跳过下发）'}：{', '.join(c['code'] for c in rendered_commands)}",
                    )
                )
            if structured_output is not None:
                out_data["structured_output"] = structured_output
                for k, v in structured_output.items():
                    if not str(k).startswith("_") and k not in out_data:
                        out_data[k] = v

            node_logs.append(
                _node_log(
                    "info",
                    f"汇总最终输出（格式 {out_contract.format.upper()}"
                    + (f" · {len(structured_output)} 个结构化字段" if structured_output is not None else "")
                    + (f" · 成果文件 {spec.artifact_type}" if spec.artifact_type else "")
                    + "）",
                )
            )
            if spec.artifact_type in {"docx", "xlsx", "pptx", "html", "markdown", "json", "text"} and self._files is not None:
                raw_bytes, fname, ctype = _build_output_artifact_bytes(
                    spec.artifact_type,
                    spec.artifact_filename or spec.title or dsl.name,
                    body_text,
                    structured_output if structured_output is not None else upstream_data,
                )
                wf_out = self._repo.get_workflow(ctx, run.workflow_id) if self._repo is not None else None
                run_env = str(getattr(run, "environment", None) or ("debug" if run.trigger_type == "test" else "legacy"))
                shared_workflow = wf_out is not None and wf_out.visibility in {"project", "tenant"}
                if run_env == "debug" and shared_workflow:
                    out_data["filename"] = fname
                    out_data["simulated_artifact"] = True
                    out_data["size_bytes"] = len(raw_bytes)
                    node_logs.append(_node_log("info", f"DEBUG 模式模拟生成成果文件（未写入共享/生产存储）：{fname}（{len(raw_bytes)} bytes）"))
                else:
                    target_workspace_id = run.workspace_id
                    if self._tenancy is not None:
                        try:
                            ws_check = self._tenancy.get_workspace(ctx, target_workspace_id)
                            authorize_workspace_access(ctx, ws_check, write=not shared_workflow)
                            if ws_check.kind.value == "personal" and ws_check.owner_principal_id != ctx.principal_id:
                                raise AuthorizationError("Cannot write into another user's personal workspace")
                        except (ResourceNotFoundError, AuthorizationError):
                            workspaces = self._tenancy.list_workspaces(ctx)
                            writable = next(
                                (w for w in workspaces if w.owner_principal_id == ctx.principal_id),
                                workspaces[0] if workspaces else None,
                            )
                            if writable is not None:
                                target_workspace_id = writable.workspace_id
                    upload_kwargs: dict[str, Any] = {
                        "workspace_id": target_workspace_id,
                        "filename": fname,
                        "content_type": ctype,
                        "data": raw_bytes,
                        "source": "artifact",
                    }
                    if (
                        shared_workflow
                        and wf_out is not None
                        and wf_out.workspace_id == target_workspace_id
                        and "authorized_project_write" in inspect.signature(self._files.upload_file).parameters
                    ):
                        upload_kwargs["authorized_project_write"] = True
                    stored = self._files.upload_file(ctx, **upload_kwargs)
                    art_ids.append(stored.file_id)
                    out_data["file_id"] = stored.file_id
                    out_data["filename"] = stored.filename
                    node_logs.append(_node_log("info", f"已生成成果文件：{stored.filename}（{len(raw_bytes)} bytes）"))

            response_files: list[dict[str, Any]] = []
            if out_contract.carry_files:
                resolved_out_files = self._resolve_review_attachments(
                    ctx,
                    run=run,
                    sources=spec.output_file_sources,
                    fallback_file_ids=art_ids,
                    context=context,
                )
                ver_for_url = (
                    self._repo.get_version(ctx, run.version_id)
                    if (run.version_id and run.trigger_type == "api" and self._repo is not None)
                    else None
                )
                api_ref_slug = version_ref_slug(ver_for_url.version_num, ver_for_url.dsl_hash) if ver_for_url else None
                inline_bytes_budget = MAX_INLINE_FILE_BASE64_BYTES
                for item in resolved_out_files[: out_contract.max_files]:
                    fid = str(item.get("file_id") or "")
                    if not fid:
                        continue
                    dl_url = (
                        f"/api/v1/workflows/{run.workflow_id}/versions/{api_ref_slug}/runs/{run.workflow_run_id}/files/{fid}"
                        if api_ref_slug
                        else f"/api/v1/files/{fid}/content"
                    )
                    entry: dict[str, Any] = {
                        "file_id": fid,
                        "filename": item.get("filename") or fid,
                        "content_type": item.get("content_type") or "application/octet-stream",
                        "size_bytes": item.get("size_bytes") or 0,
                        "download_url": dl_url,
                    }
                    if out_contract.file_transfer_mode == "base64" and self._files is not None:
                        try:
                            _meta, raw_file_bytes = self._files.download_file(ctx, fid)
                            if len(raw_file_bytes) <= inline_bytes_budget:
                                entry["content_base64"] = base64.b64encode(raw_file_bytes).decode("ascii")
                                inline_bytes_budget -= len(raw_file_bytes)
                            else:
                                entry["inline_omitted_reason"] = "file_exceeds_inline_limit"
                        except Exception as exc:  # noqa: BLE001
                            logger.debug("workflow.output_file_base64_failed", file_id=fid, error_type=type(exc).__name__)
                    response_files.append(entry)
                out_data["response_files"] = response_files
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

    def _resolve_review_attachments(
        self,
        ctx: TenantContext,
        *,
        run: WorkflowRunRecord,
        sources: Sequence[str],
        fallback_file_ids: Sequence[str],
        context: Mapping[str, Any],
    ) -> list[dict[str, Any]]:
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
        for src in sources or ():
            clean_src = str(src or "").strip()
            if not clean_src:
                continue
            resolved = resolve_templates(clean_src, context)
            if isinstance(resolved, str):
                for part in resolved.replace("\n", ",").split(","):
                    if part.strip():
                        raw_ids.append(part.strip())
            elif isinstance(resolved, (list, tuple)):
                for item in resolved:
                    if isinstance(item, Mapping) and item.get("file_id"):
                        raw_ids.append(str(item["file_id"]).strip())
                    elif item:
                        raw_ids.append(str(item).strip())
            elif isinstance(resolved, Mapping) and resolved.get("file_id"):
                raw_ids.append(str(resolved["file_id"]).strip())
        if not raw_ids:
            raw_ids.extend(str(fid).strip() for fid in (fallback_file_ids or ()) if str(fid).strip())
        unique_ids = list(dict.fromkeys(raw_ids))[:10]
        attachments: list[dict[str, Any]] = []
        for fid in unique_ids:
            if self._files is not None and hasattr(self._files, "get_file"):
                try:
                    meta = self._files.get_file(ctx, fid)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("workflow.review_attachment_lookup_failed", file_id=fid, error_type=type(exc).__name__)
                    continue
                if forbid_personal and meta.workspace_id != run.workspace_id:
                    continue
                if exec_auth.get("execution_source") == "group" and (
                    not meta.project_id or meta.project_id != exec_auth.get("caller_project_id")
                ):
                    continue
                attachments.append(
                    {
                        "file_id": meta.file_id,
                        "filename": meta.filename,
                        "content_type": meta.content_type,
                        "size_bytes": meta.size_bytes,
                    }
                )
            else:
                attachments.append({"file_id": fid, "filename": fid})
        return attachments

    def _authorize_and_invoke_connector_tool(
        self,
        ctx: TenantContext,
        *,
        run: WorkflowRunRecord,
        connector_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        node_logs: list[dict[str, Any]],
        log_prefix: str = "调用连接器工具",
    ) -> Any:
        if self._connectors is None:
            raise RuntimeError("Connector service is unavailable")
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
        if wf_record is not None:
            self._authorize_workflow_execute(ctx, wf_record)

        parent_allowed_conns = exec_auth.get("allowed_connector_ids")
        if parent_allowed_conns is not None and connector_id not in set(parent_allowed_conns):
            raise AuthorizationError(f"连接器 '{connector_id}' 未在当前上游执行作用域中授权")

        inst = (
            self._connectors._repo.get_installation(ctx, connector_id)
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
        if self._policy_service is not None:
            eff_policy = self._policy_service.get_effective_policy(ctx, project_id=project_id)
            blocked_patterns.update(eff_policy.blocked_tool_patterns)

        if tool_name and blocked_patterns and matches_policy_pattern(tool_name, blocked_patterns):
            raise AuthorizationError(f"工具 {tool_name} 已被组织、项目或上游安全策略禁止执行")

        if hasattr(self._connectors, "authorize_runtime"):
            auth_ctx = self._connectors.authorize_runtime(ctx, connector_id, project_id=project_id)
            if auth_ctx is None:
                raise AuthorizationError(f"连接器 '{connector_id}' 当前未授权、未连接或已被安全策略禁用")
            if hasattr(self._connectors, "filter_tools_for_auth"):
                filtered = self._connectors.filter_tools_for_auth(auth_ctx)
                if auth_ctx.installation.cached_tools:
                    match_meta = next(
                        (t for t in filtered if t["name"] == tool_name or t["remote_name"] == tool_name),
                        None,
                    )
                    if match_meta is None:
                        raise AuthorizationError(f"工具 '{tool_name}' 未在连接器授权范围内或已被禁用")
                    if blocked_patterns and (
                        matches_policy_pattern(str(match_meta.get("name") or ""), blocked_patterns)
                        or matches_policy_pattern(str(match_meta.get("remote_name") or ""), blocked_patterns)
                    ):
                        raise AuthorizationError(f"工具 {tool_name} 已被安全策略禁止执行")

        node_logs.append(
            _node_log(
                "info",
                f"{log_prefix}：{tool_name}",
                detail=json.dumps(arguments, ensure_ascii=False)[:240],
            )
        )
        res = self._connectors.invoke_installation_tool(
            ctx,
            installation_id=connector_id,
            tool_name=tool_name,
            arguments=arguments,
            project_id=project_id,
        )
        node_logs.append(_node_log("info", f"工具 {tool_name} 返回结果"))
        return res

    @staticmethod
    def _collect_subworkflow_result(
        target_wf_name: str,
        sub_id: str,
        child_run: WorkflowRunRecord,
        child_nodes: Sequence[NodeRunRecord],
    ) -> tuple[str, dict[str, Any], list[str]]:
        completed_nodes = [n for n in child_nodes if n.status == WorkflowRunStatus.COMPLETED]
        output_nodes = [n for n in completed_nodes if n.node_type == "output"]
        primary_node = output_nodes[-1] if output_nodes else (completed_nodes[-1] if completed_nodes else None)
        primary_text = primary_node.output_text if primary_node is not None else ""
        child_outputs = child_run.outputs.get("nodes") if isinstance(child_run.outputs, Mapping) else {}
        child_state = child_run.outputs.get("state") if isinstance(child_run.outputs, Mapping) else {}
        child_artifacts = list(
            dict.fromkeys(
                [
                    *(child_run.outputs.get("artifact_ids") or () if isinstance(child_run.outputs, Mapping) else ()),
                    *(fid for n in completed_nodes for fid in (n.artifact_ids or ())),
                ]
            )
        )
        out_data: dict[str, Any] = {
            "sub_run_id": child_run.workflow_run_id,
            "sub_workflow_id": sub_id,
            "sub_workflow_name": target_wf_name,
            "status": child_run.status.value,
            "outputs": child_outputs if isinstance(child_outputs, Mapping) else {},
            "state": child_state if isinstance(child_state, Mapping) else {},
            "artifact_ids": child_artifacts,
            "_metrics": {"result_count": len(completed_nodes)},
        }
        if isinstance(child_run.outputs, Mapping) and child_run.outputs.get("business_outcome"):
            out_data["business_outcome"] = child_run.outputs["business_outcome"]
        if primary_node is not None and isinstance(primary_node.output_data, Mapping):
            for k, v in primary_node.output_data.items():
                if not str(k).startswith("_") and k not in out_data:
                    out_data[k] = v
        return primary_text, out_data, child_artifacts

    def _notify_parent_subworkflow_settled(
        self,
        ctx: TenantContext,
        child_run: WorkflowRunRecord,
        *,
        execute_inline: bool | None = None,
    ) -> None:
        """Automatically wake and resume a paused parent workflow when its child subworkflow settles."""
        exec_auth = self._get_execution_auth(child_run)
        parent_run_id = str(exec_auth.get("parent_run_id") or "").strip()
        parent_node_id = str(exec_auth.get("parent_node_id") or "").strip()
        if not parent_run_id or not parent_node_id:
            return
        try:
            child_detail, child_nodes = self.get_run_detail(ctx, child_run.workflow_run_id)
            child_wf = self._repo.get_workflow(ctx, child_detail.workflow_id)
            child_wf_name = child_wf.name if child_wf is not None else child_detail.workflow_id
            now = datetime.now(UTC)
            should_dispatch = False
            settled_parent_run: WorkflowRunRecord | None = None
            with self._repo.edit_run(ctx, parent_run_id) as progress:
                p_run = progress.run
                if p_run.status in TERMINAL_WORKFLOW_STATUSES:
                    return
                p_node = progress.nodes.get(parent_node_id)
                if p_node is None or p_node.status not in {WorkflowRunStatus.WAITING_INPUT, WorkflowRunStatus.WAITING_APPROVAL}:
                    return
                pi = p_node.pending_interaction if isinstance(p_node.pending_interaction, Mapping) else {}
                if str(pi.get("sub_run_id") or "") != child_detail.workflow_run_id:
                    return
                p_dsl = WorkflowDSL.model_validate(p_run.dsl_snapshot)
                p_spec = next((n for n in p_dsl.nodes if n.id == parent_node_id), None)
                logs = list(p_node.output_data.get("_logs") or [])
                if child_detail.status == WorkflowRunStatus.COMPLETED:
                    primary_text, out_data, child_artifacts = self._collect_subworkflow_result(
                        child_wf_name, child_detail.workflow_id, child_detail, child_nodes
                    )
                    logs.append(
                        _node_log(
                            "success",
                            f"子工作流「{child_wf_name}」已完成，自动恢复父工作流",
                            detail=f"sub_run_id={child_detail.workflow_run_id}",
                            ts=now,
                        )
                    )
                    out_data["_logs"] = logs[-40:]
                    completed_node = progress.change_node(
                        parent_node_id,
                        status=WorkflowRunStatus.COMPLETED,
                        output_text=primary_text,
                        output_data=out_data,
                        artifact_ids=child_artifacts,
                        pending_interaction=None,
                        completed_at=now,
                    )
                    if p_spec is not None and p_spec.state_updates:
                        from packages.platform_core.domain.workflow_execution import apply_updates, node_context

                        apply_updates(
                            progress,
                            p_dsl,
                            p_spec,
                            node_context(p_run, list(progress.nodes.values()), p_dsl, p_node.attempt),
                            completed_node,
                        )
                    progress.update(status=WorkflowRunStatus.RUNNING, fencing_token=p_run.fencing_token + 1)
                    progress.queue_dispatch(reason="subworkflow_completed")
                    progress.emit_event(
                        "subworkflow.completed",
                        {
                            "node_id": parent_node_id,
                            "sub_run_id": child_detail.workflow_run_id,
                            "sub_workflow_id": child_detail.workflow_id,
                            "sub_status": child_detail.status.value,
                        },
                        dedup_key=f"subworkflow.completed:{parent_run_id}:{parent_node_id}:{child_detail.workflow_run_id}",
                    )
                    should_dispatch = True
                else:
                    err_msg = f"子工作流「{child_wf_name}」{child_detail.status.value}：{child_detail.error_message or '已终止'}"
                    policy = p_spec.failure_policy.on_error if p_spec is not None else "fail"
                    logs.append(_node_log("error" if policy == "fail" else "warn", err_msg, ts=now))
                    if policy == "skip":
                        progress.change_node(
                            parent_node_id,
                            status=WorkflowRunStatus.SKIPPED,
                            error_message=err_msg,
                            pending_interaction=None,
                            completed_at=now,
                            output_data={**p_node.output_data, "_logs": logs[-40:]},
                        )
                        progress.update(status=WorkflowRunStatus.RUNNING, fencing_token=p_run.fencing_token + 1)
                        progress.queue_dispatch(reason="subworkflow_skipped")
                        should_dispatch = True
                    elif policy == "fallback":
                        fb = p_spec.failure_policy.fallback_value if p_spec is not None else None
                        progress.change_node(
                            parent_node_id,
                            status=WorkflowRunStatus.COMPLETED,
                            output_text=str(fb if fb is not None else ""),
                            error_message=err_msg,
                            pending_interaction=None,
                            completed_at=now,
                            output_data={**p_node.output_data, "fallback": True, "value": fb, "_logs": logs[-40:]},
                        )
                        progress.update(status=WorkflowRunStatus.RUNNING, fencing_token=p_run.fencing_token + 1)
                        progress.queue_dispatch(reason="subworkflow_fallback")
                        should_dispatch = True
                    else:
                        progress.change_node(
                            parent_node_id,
                            status=WorkflowRunStatus.FAILED,
                            error_message=err_msg,
                            pending_interaction=None,
                            completed_at=now,
                            output_data={**p_node.output_data, "_logs": logs[-40:]},
                        )
                        progress.update(status=WorkflowRunStatus.FAILED, error_message=err_msg, completed_at=now)
                        progress.emit_event(
                            "run.failed",
                            {"status": WorkflowRunStatus.FAILED.value, "node_id": parent_node_id, "error": err_msg[:240]},
                            dedup_key=f"run.failed:{parent_run_id}:sub:{child_detail.workflow_run_id}",
                        )
                settled_parent_run = progress.run
            if settled_parent_run is None:
                return
            if should_dispatch:
                run_inline = (self._dispatch_workflow is None) if execute_inline is None else execute_inline
                self._dispatch_run(ctx, settled_parent_run, run_inline, allow_inline_fallback=run_inline)
            elif settled_parent_run.status in TERMINAL_WORKFLOW_STATUSES:
                self._publish_run_settled(parent_run_id, settled_parent_run.status.value)
                self._notify_parent_subworkflow_settled(ctx, settled_parent_run, execute_inline=execute_inline)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "workflow.notify_parent_subworkflow_failed",
                parent_run_id=parent_run_id,
                child_run_id=child_run.workflow_run_id,
                error_type=type(exc).__name__,
            )

    def _execute_subworkflow_node(
        self,
        ctx: TenantContext,
        *,
        run: WorkflowRunRecord,
        spec: WorkflowNodeSpec,
        resolved_inputs: dict[str, Any],
        node_logs: list[dict[str, Any]],
        existing_node_run: NodeRunRecord | None = None,
    ) -> tuple[str, dict[str, Any], list[str], str | None, dict[str, Any] | None, bool]:
        sub_id = (spec.subworkflow_id or "").strip()
        if not sub_id:
            raise ValueError(f"Subworkflow node '{spec.id}' requires subworkflow_id")

        exec_auth = self._get_execution_auth(run)
        ancestry = [str(w) for w in (exec_auth.get("subworkflow_ancestry") or [run.workflow_id]) if str(w).strip()]
        if run.workflow_id not in ancestry:
            ancestry.append(run.workflow_id)
        depth = int(exec_auth.get("subworkflow_depth") or 0)
        if sub_id in ancestry:
            raise ValueError(f"检测到子工作流循环引用：{' → '.join([*ancestry, sub_id])}")
        if depth >= self._MAX_SUBWORKFLOW_DEPTH:
            raise ValueError(f"子工作流嵌套层级超过上限（最多 {self._MAX_SUBWORKFLOW_DEPTH} 层）")

        target_wf = self.get_workflow(ctx, sub_id)
        self._authorize_workflow_execute(ctx, target_wf)
        if target_wf.archived:
            raise AuthorizationError(f"子工作流「{target_wf.name}」已归档，无法执行")

        # Crash/retry reuse: if an existing child run is already attached to this node, inspect it instead of duplicating
        prev_sub_run_id = None
        if existing_node_run is not None:
            if isinstance(existing_node_run.pending_interaction, Mapping) and existing_node_run.pending_interaction.get("sub_run_id"):
                prev_sub_run_id = str(existing_node_run.pending_interaction["sub_run_id"])
            elif isinstance(existing_node_run.output_data, Mapping) and existing_node_run.output_data.get("sub_run_id"):
                prev_sub_run_id = str(existing_node_run.output_data["sub_run_id"])

        child_run: WorkflowRunRecord | None = None
        child_nodes: list[NodeRunRecord] = []
        if prev_sub_run_id:
            try:
                existing_child, existing_child_nodes = self.get_run_detail(ctx, prev_sub_run_id)
                if existing_child.status not in {WorkflowRunStatus.FAILED, WorkflowRunStatus.CANCELLED}:
                    child_run, child_nodes = existing_child, existing_child_nodes
                    node_logs.append(
                        _node_log("info", f"复用已有子工作流实例 #{prev_sub_run_id[-6:]}（状态：{child_run.status.value}）")
                    )
            except ResourceNotFoundError:
                child_run = None

        if child_run is None:
            parent_wf = self._repo.get_workflow(ctx, run.workflow_id) if self._repo is not None else None
            parent_vis = parent_wf.visibility if parent_wf is not None else str(exec_auth.get("workflow_visibility") or "personal")
            forbid_personal = bool(
                exec_auth.get("forbid_personal_resources", False)
                or parent_vis != "personal"
                or (parent_wf is not None and ctx.principal_id != parent_wf.owner_principal_id)
                or exec_auth.get("execution_source") == "group"
            )
            if forbid_personal and target_wf.visibility == "personal":
                raise AuthorizationError(f"当前共享或受限作用域禁止调用个人私有工作流「{target_wf.name}」")

            child_exec_auth: dict[str, Any] = {
                "execution_source": exec_auth.get("execution_source") or "workflow",
                "initiator_principal_id": exec_auth.get("initiator_principal_id") or ctx.principal_id,
                "parent_run_id": run.workflow_run_id,
                "parent_node_id": spec.id,
                "parent_agent_id": exec_auth.get("parent_agent_id"),
                "caller_scope_type": exec_auth.get("caller_scope_type") or parent_vis,
                "caller_project_id": exec_auth.get("caller_project_id"),
                "forbid_personal_resources": forbid_personal,
                "allowed_knowledge_space_ids": exec_auth.get("allowed_knowledge_space_ids"),
                "allowed_connector_ids": exec_auth.get("allowed_connector_ids"),
                "blocked_tool_patterns": list(exec_auth.get("blocked_tool_patterns") or ()),
                "allowed_model_ids": exec_auth.get("allowed_model_ids"),
                "subworkflow_depth": depth + 1,
                "subworkflow_ancestry": [*ancestry, sub_id],
            }
            node_logs.append(
                _node_log(
                    "info",
                    f"启动子工作流「{target_wf.name}」（第 {depth + 1} 层嵌套）",
                    detail=f"workflow_id={sub_id}" + (f" · 入参: {', '.join(resolved_inputs)}" if resolved_inputs else ""),
                )
            )
            child_env: WorkflowEnvironment = getattr(run, "environment", None) or ("debug" if run.trigger_type == "test" else "prod")
            child_trigger: WorkflowTriggerType = "test" if child_env == "debug" or run.trigger_type == "test" else run.trigger_type
            if child_env in {"test", "prod"} and not (spec.subworkflow_version_id or target_wf.published_version_id):
                raise AuthorizationError(f"在 {child_env.upper()} 环境下调用子工作流「{target_wf.name}」必须绑定已发布版本，禁止执行草稿")

            # Use non-blocking async dispatch when Temporal workflow_queue is available; inline in unit tests / no-dispatcher mode
            use_inline = self._dispatch_workflow is None
            started_child = self.start_run(
                ctx,
                sub_id,
                inputs=resolved_inputs,
                version_id=spec.subworkflow_version_id if child_env != "debug" else None,
                trigger_type=child_trigger,
                execute_inline=use_inline,
                allow_inline_fallback=use_inline,
                execution_auth=child_exec_auth,
                environment=child_env,
                deployment_id=run.deployment_id,
                application_id=run.application_id,
                business_key=run.business_key,
                debug_review_mode=exec_auth.get("debug_review_mode"),
            )
            child_run, child_nodes = self.get_run_detail(ctx, started_child.workflow_run_id)

        node_logs.append(
            _node_log(
                "info" if child_run.status == WorkflowRunStatus.COMPLETED else "warn",
                f"子工作流运行 #{child_run.workflow_run_id[-6:]} 状态：{child_run.status.value}",
            )
        )
        if child_run.status == WorkflowRunStatus.FAILED:
            raise RuntimeError(f"子工作流「{target_wf.name}」执行失败：{child_run.error_message or '未知错误'}")
        if child_run.status == WorkflowRunStatus.CANCELLED:
            raise RuntimeError(f"子工作流「{target_wf.name}」已取消：{child_run.error_message or '已取消'}")
        if child_run.status != WorkflowRunStatus.COMPLETED:
            # Async pausable subworkflow: release Worker cleanly and let child settlement auto-resume parent!
            wait_payload = {
                "kind": "subworkflow_wait",
                "sub_run_id": child_run.workflow_run_id,
                "sub_workflow_id": sub_id,
                "sub_workflow_name": target_wf.name,
                "sub_status": child_run.status.value,
                "title": f"等待子工作流「{target_wf.name}」完成",
            }
            return (
                f"等待子工作流「{target_wf.name}」执行完成",
                {
                    "sub_run_id": child_run.workflow_run_id,
                    "sub_workflow_id": sub_id,
                    "sub_workflow_name": target_wf.name,
                    "status": child_run.status.value,
                },
                [],
                None,
                wait_payload,
                False,
            )

        primary_text, out_data, child_artifacts = self._collect_subworkflow_result(
            target_wf.name, sub_id, child_run, child_nodes
        )
        return (primary_text, out_data, child_artifacts, None, None, False)

    def _execute_timer_node(
        self,
        ctx: TenantContext,
        *,
        run: WorkflowRunRecord,
        spec: WorkflowNodeSpec,
        context: dict[str, Any],
        node_logs: list[dict[str, Any]],
    ) -> tuple[str, dict[str, Any], list[str], str | None, dict[str, Any] | None, bool]:
        now = datetime.now(UTC)
        if spec.timer_mode == "until":
            raw_until = str(resolve_templates(spec.timer_until, context)).strip()
            if not raw_until:
                raise ValueError("定时等待节点目标时间为空")
            fire_at = datetime.fromisoformat(raw_until)
            if fire_at.tzinfo is None:
                fire_at = fire_at.replace(tzinfo=UTC)
            delay_seconds = max(0, int((fire_at - now).total_seconds()))
        else:
            delay_seconds = max(1, int(spec.timer_delay_seconds or 60))
            fire_at = now + timedelta(seconds=delay_seconds)

        exec_auth = self._get_execution_auth(run)
        is_debug_fast = getattr(run, "environment", None) == "debug" and exec_auth.get("debug_review_mode") == "auto_approve"
        if fire_at <= now or is_debug_fast:
            node_logs.append(
                _node_log(
                    "info",
                    "定时等待已到期（或 DEBUG 自动快进），直接继续下游",
                    detail=f"fire_at={fire_at.isoformat()}",
                )
            )
            return (
                f"定时已触发（{fire_at.isoformat()}）",
                {"fire_at": fire_at.isoformat(), "delay_seconds": delay_seconds, "fast_forwarded": is_debug_fast},
                [],
                None,
                None,
                False,
            )
        wait_payload = {
            "kind": "timer_wait",
            "fire_at": fire_at.isoformat(),
            "delay_seconds": delay_seconds,
            "title": f"定时等待至 {fire_at.isoformat()}",
        }
        node_logs.append(_node_log("info", f"已登记耐久定时等待，将于 {fire_at.isoformat()} 自动唤醒"))
        return (
            f"等待至 {fire_at.isoformat()}",
            {"fire_at": fire_at.isoformat(), "delay_seconds": delay_seconds},
            [],
            None,
            wait_payload,
            False,
        )

    def tick_due_timers(self, *, now: datetime | None = None, execute_inline: bool = False, limit: int = 25) -> int:
        """Wake durable `timer` wait nodes whose fire_at <= now and resume their workflow runs."""
        if not self._resolve_context or not hasattr(self._repo, "list_due_timer_nodes"):
            return 0
        current = now or datetime.now(UTC)
        woken = 0
        for item in self._repo.list_due_timer_nodes(current, limit=limit):
            try:
                ctx = self._resolve_context(str(item["principal_id"]), str(item["tenant_id"]))
                rid = str(item["workflow_run_id"])
                nid = str(item["node_id"])
                should_dispatch = False
                resumed_run: WorkflowRunRecord | None = None
                with self._repo.edit_run(ctx, rid) as progress:
                    run = progress.run
                    if run.status in TERMINAL_WORKFLOW_STATUSES:
                        continue
                    nr = progress.nodes.get(nid)
                    if nr is None or nr.status != WorkflowRunStatus.WAITING_INPUT or nr.node_type != "timer":
                        continue
                    pi = nr.pending_interaction if isinstance(nr.pending_interaction, Mapping) else {}
                    fire_raw = str(pi.get("fire_at") or "").strip()
                    if fire_raw:
                        fire_dt = datetime.fromisoformat(fire_raw)
                        if fire_dt.tzinfo is None:
                            fire_dt = fire_dt.replace(tzinfo=UTC)
                        if fire_dt > current:
                            continue
                    logs = list(nr.output_data.get("_logs") or [])
                    logs.append(_node_log("success", f"定时等待已到期（{current.isoformat()}），自动唤醒流程", ts=current))
                    progress.change_node(
                        nid,
                        status=WorkflowRunStatus.COMPLETED,
                        output_text=f"定时已触发（{current.isoformat()}）",
                        output_data={**nr.output_data, "fired_at": current.isoformat(), "_logs": logs[-40:]},
                        pending_interaction=None,
                        completed_at=current,
                    )
                    progress.update(status=WorkflowRunStatus.RUNNING, fencing_token=run.fencing_token + 1)
                    progress.queue_dispatch(reason="timer_fired")
                    progress.emit_event(
                        "timer.fired",
                        {"node_id": nid, "fire_at": fire_raw, "fired_at": current.isoformat()},
                        dedup_key=f"timer.fired:{rid}:{nid}:{nr.attempt}",
                    )
                    resumed_run = progress.run
                    should_dispatch = True
                    woken += 1
                if should_dispatch and resumed_run is not None:
                    self._dispatch_run(ctx, resumed_run, execute_inline, allow_inline_fallback=execute_inline)
            except Exception as exc:  # noqa: BLE001
                logger.warning("workflow.timer_wake_failed", run_id=item.get("workflow_run_id"), error_type=type(exc).__name__)
        return woken

    @staticmethod
    def _parse_batch_items(raw_val: Any) -> list[Any]:
        if raw_val is None:
            return []
        if isinstance(raw_val, list):
            return raw_val[:200]
        if isinstance(raw_val, tuple):
            return list(raw_val)[:200]
        text_val = str(raw_val).strip()
        if not text_val:
            return []
        if text_val.startswith("["):
            try:
                parsed = json.loads(text_val)
                if isinstance(parsed, list):
                    return parsed[:200]
            except json.JSONDecodeError:
                pass
        return [part.strip() for part in re.split(r"[\r\n,;]+", text_val) if part.strip()][:200]

    def _execute_for_each_node(
        self,
        ctx: TenantContext,
        *,
        run: WorkflowRunRecord,
        dsl: WorkflowDSL,
        spec: WorkflowNodeSpec,
        context: dict[str, Any],
        resolved_inputs: dict[str, Any],
        node_logs: list[dict[str, Any]],
    ) -> tuple[str, dict[str, Any], list[str], str | None, dict[str, Any] | None, bool]:
        raw_items = resolve_templates(spec.items_source, context)
        items = self._parse_batch_items(raw_items)
        node_logs.append(_node_log("info", f"批量拆项开始：共 {len(items)} 项（模式 {spec.for_each_mode} · 容错 {spec.for_each_on_error}）"))
        if not items:
            empty = {
                "total": 0,
                "succeeded_count": 0,
                "failed_count": 0,
                "partial_failure": False,
                "items": [],
                "succeeded": [],
                "failed": [],
            }
            return (json.dumps(empty, ensure_ascii=False), empty, [], None, None, False)

        item_var = (spec.item_var or "item").strip() or "item"
        run_env = getattr(run, "environment", None) or ("debug" if run.trigger_type == "test" else "prod")
        max_workers = max(1, min(8, int(spec.for_each_concurrency or 4), len(items)))

        def _run_one(idx: int, item_val: Any) -> dict[str, Any]:
            item_ctx = {**context, item_var: item_val, "item": item_val, "index": idx}
            try:
                if spec.for_each_mode == "code":
                    code_inputs = {**dict(run.inputs or {}), **resolved_inputs, item_var: item_val, "item": item_val, "index": idx}
                    out_text, out_data = execute_safe_python_code(
                        spec.code,
                        inputs=code_inputs,
                        nodes=context.get("nodes") or {},
                        state=context.get("state") or {},
                        timeout_seconds=min(spec.timeout_seconds, 15),
                    )
                    return {"index": idx, "item": item_val, "status": "succeeded", "output": out_data or out_text}
                if spec.for_each_mode == "tool":
                    if not spec.connector_id or not spec.tool_name:
                        raise ValueError("批量拆项（工具模式）需要配置 connector_id 与 tool_name")
                    if run_env == "debug" and spec.has_side_effect:
                        return {
                            "index": idx,
                            "item": item_val,
                            "status": "succeeded",
                            "output": {"dry_run": True, "item": item_val},
                        }
                    resolved_conn = self._resolve_connector_for_node(ctx, run=run, logical_connector_id=spec.connector_id)
                    raw_args = resolve_templates(spec.tool_args, item_ctx)
                    call_args = dict(raw_args) if isinstance(raw_args, Mapping) else {}
                    call_args.setdefault(item_var, item_val)
                    res = self._authorize_and_invoke_connector_tool(
                        ctx,
                        run=run,
                        connector_id=resolved_conn,
                        tool_name=spec.tool_name,
                        arguments=call_args,
                        node_logs=[],
                        log_prefix=f"批量拆项[{idx}]",
                    )
                    return {"index": idx, "item": item_val, "status": "succeeded", "output": res}
                if spec.for_each_mode == "subworkflow":
                    sub_in = {**resolved_inputs, item_var: item_val, "item": item_val, "index": idx}
                    sub_text, sub_data, _arts, _aid, wait, _comm = self._execute_subworkflow_node(
                        ctx,
                        run=run,
                        spec=spec,
                        resolved_inputs=sub_in,
                        node_logs=[],
                    )
                    return {
                        "index": idx,
                        "item": item_val,
                        "status": "waiting" if wait else "succeeded",
                        "output": sub_data if sub_data else sub_text,
                    }
                raise ValueError(f"Unsupported for_each_mode: {spec.for_each_mode!r}")
            except Exception as exc:  # noqa: BLE001
                return {"index": idx, "item": item_val, "status": "failed", "error": str(exc)[:300]}

        results: list[dict[str, Any]] = []
        if spec.for_each_on_error == "fail_fast" or max_workers == 1:
            for i, it in enumerate(items):
                rec = _run_one(i, it)
                results.append(rec)
                if rec["status"] == "failed" and spec.for_each_on_error == "fail_fast":
                    raise RuntimeError(f"批量拆项第 {i + 1} 项 ({it}) 执行失败：{rec.get('error')}")
        else:
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                futs = [pool.submit(_run_one, i, it) for i, it in enumerate(items)]
                results = [f.result() for f in futs]

        succeeded = [r for r in results if r["status"] != "failed"]
        failed = [r for r in results if r["status"] == "failed"]
        node_logs.append(
            _node_log(
                "warn" if failed else "success",
                f"批量拆项完成：成功 {len(succeeded)}/{len(items)}，失败 {len(failed)}",
            )
        )
        summary = {
            "total": len(items),
            "succeeded_count": len(succeeded),
            "failed_count": len(failed),
            "partial_failure": len(failed) > 0,
            "items": results,
            "succeeded": succeeded,
            "failed": failed,
        }
        return (json.dumps(summary, ensure_ascii=False), summary, [], None, None, False)

    def _execute_resource_lease_node(
        self,
        ctx: TenantContext,
        *,
        run: WorkflowRunRecord,
        spec: WorkflowNodeSpec,
        context: dict[str, Any],
        resolved_inputs: dict[str, Any],
        node_logs: list[dict[str, Any]],
    ) -> tuple[str, dict[str, Any], list[str], str | None, dict[str, Any] | None, bool]:
        if self._resource_lease_service is None:
            raise RuntimeError("ResourceLeaseService is not configured")
        return self._resource_lease_service.execute_workflow_node(
            ctx,
            run=run,
            spec=spec,
            context=context,
            resolved_inputs=resolved_inputs,
            node_logs=node_logs,
        )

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
        llm_context = context
        masked_input_hits = 0
        if spec.masking_policy is not None and spec.masking_policy.enabled:
            masked_ctx, h_ctx = mask_value(context, spec.masking_policy, scope="input_to_llm")
            if isinstance(masked_ctx, dict):
                llm_context = masked_ctx
            masked_input_hits += h_ctx

        rendered_system = str(resolve_templates(spec.system_prompt, llm_context)).strip() if spec.system_prompt.strip() else ""
        rendered_instruction = str(resolve_templates(spec.instruction, llm_context)).strip()
        prompt_sections = [rendered_instruction]
        if resolved_inputs:
            llm_inputs = resolved_inputs
            if spec.masking_policy is not None and spec.masking_policy.enabled:
                m_in, h_in = mask_value(resolved_inputs, spec.masking_policy, scope="input_to_llm")
                if isinstance(m_in, dict):
                    llm_inputs = m_in
                masked_input_hits += h_in
            prompt_sections.append("【节点输入变量】\n" + json.dumps(llm_inputs, ensure_ascii=False))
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
                if spec.masking_policy is not None and spec.masking_policy.enabled:
                    m_up, h_up = mask_value(structured_upstream, spec.masking_policy, scope="input_to_llm")
                    if isinstance(m_up, dict):
                        structured_upstream = m_up
                    masked_input_hits += h_up
                prompt_sections.append("【上游节点输出】\n" + json.dumps(structured_upstream, ensure_ascii=False))
        full_user_prompt = "\n\n".join(p for p in prompt_sections if p)
        if spec.masking_policy is not None and spec.masking_policy.enabled:
            rendered_system, h_sys = mask_text(rendered_system, spec.masking_policy, scope="input_to_llm")
            full_user_prompt, h_usr = mask_text(full_user_prompt, spec.masking_policy, scope="input_to_llm")
            masked_input_hits += h_sys + h_usr
            if masked_input_hits > 0:
                node_logs.append(
                    _node_log("info", f"已对入模提示词与上下文执行数据脱敏（命中 {masked_input_hits} 处）")
                )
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

        if self._workflow_model is None:
            raise RuntimeError("Workflow model is not configured")
        result = self._workflow_model(
            ctx, spec, project_id=wf_project_id, allowed=effective_allowed_models, session_id=runtime_thread_id,
            user_prompt=full_user_prompt, system_prompt=rendered_system,
        )
        metrics: dict[str, Any] = {"model": result.model}
        if masked_input_hits > 0:
            metrics["masked_input_hits"] = masked_input_hits
        if result.usage:
            metrics["usage"] = result.usage
        detail = " · ".join(
            f"{label} {result.usage[key]}{suffix}" for key, label, suffix in (
                ("input_tokens", "输入", ""), ("output_tokens", "输出", ""), ("total_tokens", "总计", " tokens"),
            ) if key in result.usage
        )
        node_logs.append(_node_log(
            "info", f"模型 {result.model} 响应完成（{len(result.text)} 字符）", detail=detail or None,
        ))
        data = {**result.data, "llm_run_id": result.run_id, "runtime_thread_id": runtime_thread_id, "_metrics": metrics}
        return result.text, data, [], result.run_id, None, False

    def execute_workflow_run(
        self, ctx: TenantContext, workflow_run_id: str, *, fencing_token: int | None = None,
    ) -> WorkflowRunRecord:
        """The local executor uses the same generation checks and wave planner as the queue."""
        if fencing_token is None:
            fencing_token = self.get_run(ctx, workflow_run_id).fencing_token

        def execute(key: str) -> None:
            self.execute_single_node(ctx, workflow_run_id, key, fencing_token=fencing_token)

        for _ in range(200):
            wave = self.plan_next_wave(ctx, workflow_run_id, fencing_token=fencing_token, advance_controls=True)
            ready = wave["ready_nodes"]
            if not ready:
                return self.get_run(ctx, workflow_run_id)
            if len(ready) == 1:
                execute(ready[0])
            else:
                with ThreadPoolExecutor(max_workers=len(ready)) as pool:
                    list(pool.map(execute, ready))
        return self.fail_run(ctx, workflow_run_id, "Workflow exceeded max_steps budget", fencing_token=fencing_token)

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
        environment: WorkflowEnvironment = "prod",
        deployment_id: str | None = None,
    ) -> WorkflowScheduleRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        if environment not in self._DEPLOYABLE_ENVIRONMENTS:
            raise ValueError("定时任务仅支持绑定 test 或 prod 环境")
        now = datetime.now(UTC)
        next_run = next_schedule_time(schedule_type, cron_expr, timezone, run_at, after=now)
        if wf.archived:
            raise AuthorizationError("Workflow is archived")
        target_vid = version_id or wf.published_version_id
        if not target_vid:
            ver = self.publish_workflow(ctx, workflow_id)
            target_vid = ver.version_id
        else:
            ver = self._repo.get_version(ctx, target_vid)
            if ver is None or ver.workflow_id != workflow_id:
                raise ResourceNotFoundError(f"Workflow version '{target_vid}' not found")
            parsed_ver, ver_report = self.validate_dsl(
                ctx,
                ver.dsl,
                visibility=wf.visibility,
                project_id=wf.project_id,
            )
            if parsed_ver is None or not ver_report.valid:
                errs = "; ".join(i.message for i in ver_report.issues if i.severity == "error")
                raise ValueError(f"Workflow cannot be scheduled due to validation errors: {errs}")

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
            environment=environment,
            deployment_id=deployment_id,
        )
        created = self._repo.create_schedule(ctx, sched)
        audit(
            self._audits, ctx, "workflow.schedule.create", "workflow_schedule", created.schedule_id,
            metadata={"workflow_id": workflow_id, "next_run_at": next_run.isoformat()},
        )
        return created

    def list_schedules(self, ctx: TenantContext, *, workflow_id: str | None = None) -> list[WorkflowScheduleRecord]:
        if workflow_id is not None:
            self.get_workflow(ctx, workflow_id)
        return self._repo.list_schedules(ctx, workflow_id=workflow_id)

    @staticmethod
    def preview_schedule(
        *,
        cron_expr: str,
        timezone: str = "Asia/Shanghai",
        after: datetime | None = None,
    ) -> datetime:
        return next_schedule_time(
            "cron",
            (cron_expr or "").strip(),
            (timezone or "Asia/Shanghai").strip(),
            None,
            after=after or datetime.now(UTC),
        )

    def update_schedule(
        self,
        ctx: TenantContext,
        schedule_id: str,
        *,
        status: str | None = None,
        cron_expr: str | None = None,
        timezone: str | None = None,
        name: str | None = None,
    ) -> WorkflowScheduleRecord:
        sched = self._repo.get_schedule(ctx, schedule_id)
        if sched is None:
            raise ResourceNotFoundError(f"Schedule '{schedule_id}' not found")
        wf = self.get_workflow(ctx, sched.workflow_id)
        if sched.owner_principal_id != ctx.principal_id and not ctx.is_org_admin_or_owner:
            if wf.visibility != "project" or not wf.project_id:
                raise AuthorizationError("Cannot modify another user's workflow schedule")
            self._tenancy.require_project_access(ctx, wf.project_id, minimum_role=ProjectRole.PROJECT_ADMIN)
        if sched.status in {"revoked", "cancelled"}:
            if status == "cancelled" and sched.status == "cancelled" and cron_expr is None and timezone is None and name is None:
                return sched
            raise RunConflictError("A cancelled or revoked schedule cannot be reactivated")

        next_status = status if status is not None else sched.status
        if next_status not in {"active", "paused", "cancelled"}:
            raise ValueError(f"Unsupported schedule status: {next_status!r}")

        next_cron = cron_expr.strip() if cron_expr is not None else sched.cron_expr
        next_tz = (timezone.strip() or "Asia/Shanghai") if timezone is not None else sched.timezone
        next_name = (name.strip() or sched.name) if name is not None else sched.name

        updates: dict[str, Any] = {}
        if name is not None and next_name != sched.name:
            updates["name"] = next_name
        if cron_expr is not None and next_cron != sched.cron_expr:
            updates["cron_expr"] = next_cron
        if timezone is not None and next_tz != sched.timezone:
            updates["timezone"] = next_tz
        if next_status != sched.status:
            updates["status"] = next_status
            updates["paused_reason"] = None

        if not updates:
            return sched

        if next_status == "active":
            if wf.archived:
                raise AuthorizationError("Workflow is archived")
            next_run = next_schedule_time(
                sched.schedule_type, next_cron, next_tz, sched.run_at, after=datetime.now(UTC)
            )
            updates["next_run_at"] = next_run
            updates["paused_reason"] = None
        else:
            if cron_expr is not None or timezone is not None:
                # Validate cron/timezone syntax even when saving while paused.
                next_schedule_time(
                    sched.schedule_type, next_cron, next_tz, sched.run_at, after=datetime.now(UTC)
                )
            if next_status in {"paused", "cancelled"}:
                updates["next_run_at"] = None

        updated = self._repo.update_schedule(ctx, schedule_id, **updates)
        audit(
            self._audits,
            ctx,
            f"workflow.schedule.{next_status}" if "status" in updates else "workflow.schedule.update",
            "workflow_schedule",
            schedule_id,
            metadata={
                "workflow_id": sched.workflow_id,
                "cron_expr": updated.cron_expr,
                "timezone": updated.timezone,
                "next_run_at": updated.next_run_at.isoformat() if updated.next_run_at else None,
            },
        )
        return updated

    def update_schedule_status(
        self,
        ctx: TenantContext,
        schedule_id: str,
        *,
        status: str,
    ) -> WorkflowScheduleRecord:
        return self.update_schedule(ctx, schedule_id, status=status)

    def _schedule_context(self, plan: WorkflowScheduleRecord) -> TenantContext:
        if not self._resolve_context:
            raise AuthenticationError("No execution context resolver")
        for principal in dict.fromkeys((plan.owner_principal_id, plan.execution_principal_id)):
            ctx = self._resolve_context(principal, plan.tenant_id)
            ws = self._tenancy.get_workspace(ctx, plan.workspace_id)
            authorize_workspace_access(ctx, ws, write=False)
            wf = self.get_workflow(ctx, plan.workflow_id)
            self._authorize_workflow_execute(ctx, wf)
            if wf.archived:
                raise AuthorizationError("Workflow archived")
        return ctx

    def _fire_due_schedule(self, plan: WorkflowScheduleRecord, now: datetime, inline: bool) -> str | None:
        try:
            ctx = self._schedule_context(plan)
        except (AuthenticationError, AuthorizationError, ResourceNotFoundError):
            self._repo.deactivate_due_schedule(plan, reason="principal_revoked")
            return None

        try:
            following = None if plan.schedule_type == "once" else next_schedule_time(
                plan.schedule_type, plan.cron_expr, plan.timezone, plan.run_at, after=now
            )
            run = self.start_run(
                ctx, plan.workflow_id, inputs=plan.inputs, version_id=plan.version_id, trigger_type="schedule",
                occurrence=ScheduleOccurrence(plan, now, following), execute_inline=inline,
                environment=plan.environment or "prod",
                deployment_id=plan.deployment_id,
            )
            return run.workflow_run_id
        except StaleScheduleError:
            return None
        except (AuthenticationError, AuthorizationError, ResourceNotFoundError, ValueError) as exc:
            self._repo.deactivate_due_schedule(plan, reason="policy_blocked")
            audit(
                self._audits, ctx, "workflow.schedule.blocked", "workflow_schedule", plan.schedule_id,
                metadata={"workflow_id": plan.workflow_id, "reason": str(exc)[:240]},
                outcome=AuditOutcome.DENY,
            )
            return None

    def tick_due_schedules(self, *, now: datetime | None = None, execute_inline: bool = False) -> list[str]:
        if not self._resolve_context:
            return []
        current = now or datetime.now(UTC)
        fired = []
        for plan in self._repo.list_due_schedules(current, limit=10):
            try:
                run_id = self._fire_due_schedule(plan, current, execute_inline)
                if run_id:
                    fired.append(run_id)
            except Exception as exc:  # noqa: BLE001
                logger.error("workflow.schedule_tick_failed", schedule_id=plan.schedule_id, error_type=type(exc).__name__)
        return fired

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
