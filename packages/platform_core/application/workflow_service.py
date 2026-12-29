"""AI-native Workflow Service: DSL validation, immutable publishing, DAG execution, recovery, and schedules.

Clean Architecture invariant: ZERO imports from SQLAlchemy or FastAPI.
Reuses AgentRunService/PlatformRunnerFactory, KnowledgeService, SkillService, ConnectorService, LibraryFileService.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import re
import secrets
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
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
from packages.platform_core.domain.scope import ResourceType
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext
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
    WorkflowApiKeyRecord,
    WorkflowDSL,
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
    resolve_templates,
    validate_workflow_dsl,
)

__all__ = ["WorkflowService", "compute_next_cron_run"]

logger = structlog.get_logger(__name__)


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
        self._dispatch_workflow = dispatch_workflow
        self._quotas = quota_service
        self._policy_service = policy_service
        self._resource_links = resource_links
        self._attention_notifier: Any = None

    def set_attention_notifier(self, notifier: Any) -> None:
        self._attention_notifier = notifier

    def _notify_attention(self, ctx: TenantContext, *, activity: bool = True) -> None:
        notifier = self._attention_notifier
        if notifier is None:
            return
        notifier.notify_blocking_change(ctx, broadcast_tenant=True)
        if activity:
            notifier.notify_activity_changed(ctx)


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
                    logger.debug("workflow.bound_project_spaces_lookup_failed", error=str(exc))
            if self._resource_links is not None:
                from packages.platform_core.domain.scope import ResourceAction, ResourceType

                try:
                    for lk in self._resource_links.list_links(
                        ctx, resource_type=ResourceType.KNOWLEDGE_SPACE, target_project_id=project_id
                    ):
                        if lk.granted_actions & {ResourceAction.READ, ResourceAction.USE}:
                            linked_ids.add(lk.resource_id)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("workflow.linked_spaces_lookup_failed", error=str(exc))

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
                        f"当前账号无权执行子工作流「{target_wf.name}」",
                        node.id,
                    )
                )
                continue
            if parent_visibility in {"tenant", "project"} and target_wf.visibility == "personal":
                issues.append(
                    WorkflowValidationIssue(
                        "unauthorized_subworkflow",
                        "error",
                        f"组织或项目工作流不可引用个人私有工作流「{target_wf.name}」",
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
                logger.debug("workflow.validate_policy_lookup_failed", error=str(exc))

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
                    available = [tool for tool in tools if tool["connector_id"] == node.connector_id]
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
    ) -> tuple[WorkflowRecord, list[WorkflowVersionRecord], list[WorkflowScheduleRecord]]:
        wf = self.get_workflow(ctx, workflow_id)
        return wf, self._repo.list_versions(ctx, workflow_id), self._repo.list_schedules(ctx, workflow_id=workflow_id)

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
            summaries.append({
                "workflow": wf,
                **projects.describe(wf.workflow_id, wf.project_id),
                "definition_status": "archived" if wf.archived else "published" if wf.published_version_id else "draft",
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
                # Never bind a group chat conversation to a workflow workspace!
                if not (conv.title or "").startswith("群组 · "):
                    if any(b.branch_id == wf.source_branch_id for b in branches):
                        return wf.source_conversation_id, wf.source_branch_id
                    if conv.default_branch_id:
                        return conv.conversation_id, conv.default_branch_id
            except Exception as exc:  # noqa: BLE001
                logger.debug("workflow.source_conversation_lookup_failed", workflow_id=workflow_id, error=str(exc))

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
    ) -> tuple[WorkflowRecord, WorkflowValidationReport, list[str]]:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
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

    def publish_workflow(self, ctx: TenantContext, workflow_id: str, *, name: str = "") -> WorkflowVersionRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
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
                logger.debug("workflow.publish_skill_pin_lookup_failed", workflow_id=workflow_id, error=str(exc))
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
    # Fixed-Version Business API Invocation & Workflow-Scoped API Keys
    # ------------------------------------------------------------------

    _VERSION_REF_RE = re.compile(r"^v(\d+)-([a-fA-F0-9]{8,64})$")
    _VALID_API_KEY_SCOPES = frozenset({"invoke", "read_run", "respond_review"})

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

    def create_api_key(
        self,
        ctx: TenantContext,
        workflow_id: str,
        *,
        name: str,
        pinned_version_id: str | None = None,
        scopes: Sequence[str] | None = None,
        expires_in_days: int | None = None,
    ) -> tuple[WorkflowApiKeyRecord, str]:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow is archived")
        clean_name = (name or "").strip()[:80]
        if not clean_name:
            raise ValueError("API Key 名称不能为空")
        clean_pvid = (pinned_version_id or "").strip() or None
        if clean_pvid is not None:
            ver = self._repo.get_version(ctx, clean_pvid)
            if ver is None or ver.workflow_id != workflow_id:
                raise ResourceNotFoundError(f"Workflow version '{clean_pvid}' not found")
        resolved_scopes = (
            [str(s).strip() for s in scopes if str(s).strip() in self._VALID_API_KEY_SCOPES]
            if scopes is not None
            else ["invoke", "read_run", "respond_review"]
        )
        if not resolved_scopes:
            raise ValueError("至少需要选择一个有效的接口权限作用域")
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
            scopes=list(dict.fromkeys(resolved_scopes)),
            created_by=ctx.principal_id,
            expires_at=expires_at,
            last_used_at=None,
            revoked_at=None,
            created_at=now,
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
                "scopes": created.scopes,
                "expires_at": expires_at.isoformat() if expires_at else None,
            },
        )
        return created, raw_key

    def list_api_keys(self, ctx: TenantContext, workflow_id: str) -> list[WorkflowApiKeyRecord]:
        self.get_workflow(ctx, workflow_id)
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

    def authenticate_api_key(
        self,
        raw_key: str,
        *,
        workflow_id: str,
        required_scope: str = "invoke",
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
        if required_scope and required_scope not in rec.scopes:
            raise AuthorizationError(f"该 API Key 缺少所需权限作用域 '{required_scope}'")
        if not self._resolve_context:
            raise AuthenticationError("No execution context resolver configured")
        ctx = self._resolve_context(rec.created_by, rec.tenant_id)
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_execute(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow is archived")
        try:
            self._repo.touch_api_key_used(rec.api_key_id, now)
        except Exception as exc:  # noqa: BLE001
            logger.debug("workflow.api_key_touch_failed", api_key_id=rec.api_key_id, error=str(exc))
        return ctx, rec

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
        import inspect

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
        }

    def build_version_contract_schema(
        self,
        ctx: TenantContext,
        workflow_id: str,
        version_ref: str,
    ) -> dict[str, Any]:
        wf, ver = self.resolve_version_by_ref(ctx, workflow_id, version_ref)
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
            "status": "COMPLETED",
            "data": sample_data,
        }
        if out_contract.carry_files:
            sample_envelope["files"] = [
                {
                    "file_id": "fil_example001",
                    "filename": "result.pdf",
                    "content_type": "application/pdf",
                    "size_bytes": 10240,
                    "download_url": "/api/v1/files/fil_example001/download",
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
            "workflow_id": workflow_id,
            "workflow_name": wf.name,
            "version_id": ver.version_id,
            "version_num": ver.version_num,
            "version_name": ver.name,
            "dsl_hash": ver.dsl_hash,
            "short_hash": short_version_hash(ver.dsl_hash),
            "version_ref": ref_slug,
            "endpoint_path": endpoint_path,
            "run_status_path": f"/api/v1/workflows/{workflow_id}/versions/{ref_slug}/runs/{{run_id}}",
            "review_respond_path": f"/api/v1/workflows/{workflow_id}/versions/{ref_slug}/runs/{{run_id}}/nodes/{{node_id}}/respond",
            "input_contract": dsl.input_contract.model_dump(mode="json"),
            "inputs": {k: v.model_dump(mode="json") for k, v in dsl.inputs.items()},
            "output_contract": out_contract.model_dump(mode="json"),
            "output_fields": {k: v.model_dump(mode="json") for k, v in output_fields.items()},
            "masking_nodes": masking_nodes,
            "sample_request": build_sample_request(
                dsl.inputs, fmt=dsl.input_contract.format, xml_root=dsl.input_contract.xml_root or "request"
            ),
            "sample_response": sample_response,
        }

    def build_api_run_envelope(
        self,
        ver: WorkflowVersionRecord,
        run: WorkflowRunRecord,
        node_runs: Sequence[NodeRunRecord],
    ) -> tuple[dict[str, Any], str, str]:
        dsl = WorkflowDSL.model_validate(ver.dsl)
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

        envelope: dict[str, Any] = {
            "run_id": run.workflow_run_id,
            "workflow_id": run.workflow_id,
            "version": f"v{ver.version_num}",
            "dsl_hash": short_version_hash(ver.dsl_hash),
            "status": run.status.value,
        }
        if run.status == WorkflowRunStatus.COMPLETED:
            if isinstance(outs.get("response"), Mapping):
                envelope["data"] = dict(outs["response"])
            else:
                completed_outs = [n for n in node_runs if n.node_type == "output" and n.status == WorkflowRunStatus.COMPLETED]
                envelope["data"] = {"output": completed_outs[-1].output_text if completed_outs else ""}
            files = outs.get("response_files")
            if isinstance(files, list) and files:
                envelope["files"] = files
        elif run.status in {WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT}:
            waiting = next(
                (n for n in node_runs if n.status in {WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT}),
                None,
            )
            if waiting is not None:
                waiting_spec = next((n for n in dsl.nodes if n.id == waiting.node_id), None)
                pi = dict(waiting.pending_interaction or {})
                envelope["pending_interaction"] = {
                    "node_id": waiting.node_id,
                    "kind": pi.get("kind") or "approval",
                    "title": pi.get("title") or waiting.node_id,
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
    ) -> tuple[WorkflowVersionRecord, WorkflowRunRecord, list[NodeRunRecord]]:
        _wf, ver = self.resolve_version_by_ref(ctx, workflow_id, version_ref)
        if api_key is not None and api_key.pinned_version_id and api_key.pinned_version_id != ver.version_id:
            raise AuthorizationError("该 API Key 已锁定至其他固定版本，无权调用当前版本")
        dsl = WorkflowDSL.model_validate(ver.dsl)
        coerced_inputs = validate_and_coerce_inputs(raw_inputs, dsl.inputs)

        clean_mode = (mode or "sync").strip().lower()
        if clean_mode not in {"sync", "async"}:
            raise ValueError("mode 参数仅支持 'sync' 或 'async'")
        run_inline = clean_mode == "sync" and self._dispatch_workflow is None
        run = self.start_run(
            ctx,
            workflow_id,
            inputs=coerced_inputs,
            version_id=ver.version_id,
            trigger_type="api",
            execute_inline=run_inline,
        )
        if clean_mode == "sync" and not run_inline:
            deadline = time.monotonic() + min(max(int(wait_seconds or 30), 1), 60)
            settle_states = set(TERMINAL_WORKFLOW_STATUSES) | {
                WorkflowRunStatus.WAITING_APPROVAL,
                WorkflowRunStatus.WAITING_INPUT,
            }
            while run.status not in settle_states and time.monotonic() < deadline:
                time.sleep(0.15)
                run = self.get_run(ctx, run.workflow_run_id)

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
                "api_key_id": api_key.api_key_id if api_key is not None else None,
            },
        )
        return ver, run, nodes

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
                logger.debug("workflow.exec_auth_policy_lookup_failed", workflow_id=wf.workflow_id, error=str(exc))

        allowed_spaces = raw_extra.get("allowed_knowledge_space_ids")
        allowed_conns = raw_extra.get("allowed_connector_ids")
        sub_ancestry = [str(w) for w in (raw_extra.get("subworkflow_ancestry") or ()) if str(w).strip()]
        if wf.workflow_id not in sub_ancestry:
            sub_ancestry.append(wf.workflow_id)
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
            "allowed_model_ids": sorted(allowed_models) if allowed_models is not None else None,
            "subworkflow_depth": int(raw_extra.get("subworkflow_depth") or 0),
            "subworkflow_ancestry": sub_ancestry,
        }

    @staticmethod
    def _get_execution_auth(run: WorkflowRunRecord) -> dict[str, Any]:
        snap = getattr(run, "dsl_snapshot", None)
        meta = snap.get("metadata") if isinstance(snap, Mapping) else None
        raw = meta.get("execution_auth") if isinstance(meta, Mapping) else None
        if isinstance(raw, Mapping):
            return dict(raw)
        trigger = str(getattr(run, "trigger_type", "manual") or "manual")
        return {
            "execution_source": "schedule" if trigger == "schedule" else "workflow",
            "forbid_personal_resources": trigger == "schedule",
            "blocked_tool_patterns": [],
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
        occurrence: ScheduleOccurrence | None = None,
        execute_inline: bool = False,
        parent_scope: Any | None = None,
        execution_auth: Mapping[str, Any] | None = None,
    ) -> WorkflowRunRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_execute(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow is archived")
        if self._quotas is not None:
            self._quotas.enforce(ctx, "workflow_concurrency")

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
            current_workflow_id=workflow_id,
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
        )
        created = self._repo.create_run(ctx, run, occurrence=occurrence)
        audit(
            self._audits, ctx, "workflow.run.start", "workflow_run", run_id,
            metadata={
                "workflow_id": workflow_id,
                "trigger_type": trigger_type,
                "execution_source": exec_auth_meta.get("execution_source"),
                "parent_run_id": exec_auth_meta.get("parent_run_id"),
                "forbid_personal_resources": exec_auth_meta.get("forbid_personal_resources"),
            },
        )

        return self._dispatch_run(ctx, created, execute_inline)

    def _dispatch_run(self, ctx: TenantContext, run: WorkflowRunRecord, inline: bool) -> WorkflowRunRecord:
        rid = run.workflow_run_id
        active_token = run.fencing_token
        if not inline and self._dispatch_workflow is not None:
            ref = {
                "tenant": run.tenant_id, "principal": run.principal_id, "workflow_run_id": rid,
                "revision": run.updated_at.isoformat(), "fencing_token": str(run.fencing_token),
            }
            try:
                self._dispatch_workflow(ref)
            except Exception as exc:  # noqa: BLE001 - fence out any stale worker before local fallback
                if type(exc).__name__ == "WorkflowAlreadyStartedError":
                    return self.get_run(ctx, rid)
                logger.warning("workflow.temporal_dispatch_failed", run_id=rid, error=type(exc).__name__)
                # Bump fencing_token before falling back inline so a late Temporal worker cannot split-brain!
                with self._repo.edit_run(ctx, rid) as progress:
                    if progress.run.status in TERMINAL_WORKFLOW_STATUSES:
                        return progress.run
                    if progress.expired(run.fencing_token):
                        return progress.run
                    active_token = progress.run.fencing_token + 1
                    progress.update(fencing_token=active_token)
            else:
                return self.get_run(ctx, rid)
        return self.execute_workflow_run(ctx, rid, fencing_token=active_token)

    def get_run(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowRunRecord:
        rec = self._repo.get_run(ctx, workflow_run_id)
        if rec is None:
            raise ResourceNotFoundError(f"Workflow run '{workflow_run_id}' not found")
        return rec

    def list_runs(self, ctx: TenantContext, workflow_id: str, *, limit: int = 30) -> list[WorkflowRunRecord]:
        self.get_workflow(ctx, workflow_id)
        return self._repo.list_runs(ctx, workflow_id, limit=limit)

    def get_run_detail(self, ctx: TenantContext, workflow_run_id: str) -> tuple[WorkflowRunRecord, list[NodeRunRecord]]:
        progress = self._repo.progress(ctx, workflow_run_id)
        return progress.run, list(progress.nodes.values())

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
                logger.debug("workflow.human_review_role_lookup_failed", project_id=wf.project_id, error=str(exc))
        if caller_roles & allowed_roles:
            return
        raise AuthorizationError(
            f"当前主体不满足人工确认节点「{spec.title or spec.id}」配置的决策者约束"
        )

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
        reason: str | None = None,
        attachment_file_ids: Sequence[str] = (),
        execute_inline: bool = False,
        invoked_by_agent: bool = False,
    ) -> WorkflowRunRecord:
        run = self.get_run(ctx, workflow_run_id)
        dsl = WorkflowDSL.model_validate(run.dsl_snapshot)
        spec = next((n for n in dsl.nodes if n.id == node_id), None)
        if spec is None:
            raise ResourceNotFoundError(f"Node '{node_id}' not found in workflow run '{workflow_run_id}'")
        wf = self.get_workflow(ctx, run.workflow_id)
        self._authorize_human_review_decision_maker(ctx, wf, spec, invoked_by_agent=invoked_by_agent)
        decision = review_action(spec, approved, action)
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
        needs_continuation = decision != "reject" or spec.on_reject == "continue" or has_reject_branch(dsl, spec.id)
        actor = self._execution_context(ctx, run, wf) if needs_continuation else ctx
        reviewer_label: str | None = None
        if self._tenancy is not None and hasattr(self._tenancy, "list_members"):
            try:
                member = next(
                    (
                        m
                        for m in self._tenancy.list_members(ctx)
                        if getattr(m, "principal_id", None) == ctx.principal_id
                    ),
                    None,
                )
                if member is not None:
                    dname = str(getattr(member, "display_name", "") or "").strip()
                    email = str(getattr(member, "email", "") or "").strip()
                    if dname and email:
                        reviewer_label = f"{dname} ({email})"
                    elif dname or email:
                        reviewer_label = dname or email
            except Exception as exc:  # noqa: BLE001
                logger.debug("workflow.reviewer_label_lookup_failed", principal_id=ctx.principal_id, error=str(exc))
        with self._repo.edit_run(ctx, workflow_run_id) as progress:
            if progress.expired(run.fencing_token):
                raise RunConflictError("Review is no longer active")
            decide(
                progress,
                dsl,
                spec,
                decision,
                values or {},
                comment,
                reviewer_principal_id=ctx.principal_id,
                reviewer_label=reviewer_label,
                reason=reason,
                attachments=resolved_attachments,
            )
        audit(
            self._audits, ctx, f"workflow.human_review.{decision}", "workflow_run", workflow_run_id,
            metadata={
                "node_id": node_id,
                "invoked_by_agent": invoked_by_agent,
                "attachment_count": len(resolved_attachments),
                "on_reject": spec.on_reject,
            },
        )
        if progress.run.status != WorkflowRunStatus.RUNNING:
            self._notify_attention(ctx)
            return progress.run
        resumed = self._dispatch_run(actor, progress.run, execute_inline)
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
                logger.debug("workflow.recover_save_draft_skipped", workflow_id=wf.workflow_id, error=str(exc))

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
            result_wave = {"action": action, "status": progress.run.status.value, "ready_nodes": ready}
        if result_wave["status"] in {
            WorkflowRunStatus.WAITING_APPROVAL.value,
            WorkflowRunStatus.WAITING_INPUT.value,
            WorkflowRunStatus.COMPLETED.value,
            WorkflowRunStatus.FAILED.value,
            WorkflowRunStatus.CANCELLED.value,
        }:
            self._notify_attention(ctx)
        return result_wave

    def execute_single_node(
        self, ctx: TenantContext, workflow_run_id: str, node_id: str, *, fencing_token: int | None = None,
    ) -> dict[str, Any]:
        self._active_workflow(ctx, workflow_run_id)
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
        result = attempt.perform(ctx, self._run_node_body)
        with self._repo.edit_run(ctx, workflow_run_id, node_id=node_id) as progress:
            committed = attempt.commit(progress, result)
        if committed.status in {WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT, WorkflowRunStatus.FAILED}:
            self._notify_attention(ctx)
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
    ) -> NodeRunRecord:
        """Execute a single workflow node standalone in an ephemeral test context without creating a persistent run."""
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_execute(ctx, wf)
        if wf.archived:
            raise AuthorizationError("Workflow has been archived")
        raw_dsl = dsl_override if dsl_override is not None else wf.draft_dsl
        dsl = WorkflowDSL.model_validate(raw_dsl)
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

        ref_run: WorkflowRunRecord | None = None
        if source_run_id:
            candidate = self._repo.get_run(ctx, source_run_id)
            if candidate and candidate.workflow_id == workflow_id:
                ref_run = candidate
        if ref_run is None:
            recent = self._repo.list_runs(ctx, workflow_id, limit=1)
            if recent:
                ref_run = recent[0]
        if ref_run is not None:
            try:
                prev_progress = self._repo.progress(ctx, ref_run.workflow_run_id)
                seeded_inputs.update(dict(prev_progress.run.inputs or {}))
                prev_state = (prev_progress.run.outputs or {}).get("_state")
                if isinstance(prev_state, Mapping):
                    seeded_state.update(dict(prev_state))
                for nid, nr in prev_progress.nodes.items():
                    if nid != node_id:
                        prior_nodes[nid] = nr
            except ResourceNotFoundError:
                pass

        if inputs:
            seeded_inputs.update(dict(inputs))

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
            dsl_snapshot=dsl.model_dump(mode="json"),
            error_message=None,
            fencing_token=1,
            temporal_workflow_id=None,
            started_at=now,
            completed_at=None,
            created_at=now,
            updated_at=now,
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
            if run.trigger_type == "test":
                node_logs.append(_node_log("info", "试运行模式自动通过人工确认节点", detail=prompt_text[:200]))
                return (
                    upstream_text or f"[测试模式自动通过人工审核] {prompt_text}",
                    {
                        "approved": True,
                        "decision": "approved",
                        "branch": "approved",
                        "reason": "试运行自动通过",
                        "comment": "试运行自动通过",
                        "reviewed_by_label": "试运行自动通过",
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
            notifications: list[dict[str, Any]] = []
            if spec.notify_platform:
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
                rendered_title = str(resolve_templates(ch.title_template or f"【人工确认】{review_title}", notify_ctx)).strip()
                rendered_msg = str(resolve_templates(ch.message_template or prompt_text, notify_ctx)).strip()
                rendered_recipients = [
                    str(resolve_templates(r, notify_ctx)).strip() for r in ch.recipients if str(r).strip()
                ]
                try:
                    if ch.channel_type == "connector":
                        if not ch.connector_id or not ch.tool_name:
                            raise ValueError("外部通知连接器缺少 connector_id 或 tool_name")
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
                            connector_id=ch.connector_id,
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
                                "connector_id": ch.connector_id,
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
                "prompt": prompt_text,
                "fields": list(spec.review_fields or []),
                "allow_skip": bool(spec.allow_skip),
                "allow_response_attachments": bool(spec.allow_response_attachments),
                "require_reason_on_reject": bool(spec.require_reason_on_reject),
                "on_reject": spec.on_reject,
                "notify_platform": bool(spec.notify_platform),
                "notifications": notifications,
                "attachments": review_attachments,
                "upstream_preview": upstream_preview,
            }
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
                res = self._authorize_and_invoke_connector_tool(
                    ctx,
                    run=run,
                    connector_id=spec.connector_id,
                    tool_name=spec.tool_name or "",
                    arguments=resolved_args if isinstance(resolved_args, dict) else {},
                    node_logs=node_logs,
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

        if spec.type == "subworkflow":
            return self._execute_subworkflow_node(
                ctx,
                run=run,
                spec=spec,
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

            art_ids = list(dict.fromkeys(inherited_arts))
            out_data: dict[str, Any] = {
                "artifact_type": spec.artifact_type or "text",
                "response_format": out_contract.format,
                "response_xml_root": out_contract.xml_root or "response",
                "upstream": upstream_data,
            }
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
                import inspect

                wf_out = self._repo.get_workflow(ctx, run.workflow_id) if self._repo is not None else None
                target_workspace_id = run.workspace_id
                shared_workflow = wf_out is not None and wf_out.visibility in {"project", "tenant"}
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
                inline_bytes_budget = MAX_INLINE_FILE_BASE64_BYTES
                for item in resolved_out_files[: out_contract.max_files]:
                    fid = str(item.get("file_id") or "")
                    if not fid:
                        continue
                    entry: dict[str, Any] = {
                        "file_id": fid,
                        "filename": item.get("filename") or fid,
                        "content_type": item.get("content_type") or "application/octet-stream",
                        "size_bytes": item.get("size_bytes") or 0,
                        "download_url": f"/api/v1/files/{fid}/download",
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
                            logger.debug("workflow.output_file_base64_failed", file_id=fid, error=str(exc))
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
                    logger.debug("workflow.review_attachment_lookup_failed", file_id=fid, error=str(exc))
                    continue
                if forbid_personal and meta.workspace_id != run.workspace_id:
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

    def _execute_subworkflow_node(
        self,
        ctx: TenantContext,
        *,
        run: WorkflowRunRecord,
        spec: WorkflowNodeSpec,
        resolved_inputs: dict[str, Any],
        node_logs: list[dict[str, Any]],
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
        child_trigger: WorkflowTriggerType = "test" if run.trigger_type == "test" else "manual"
        child_run = self.start_run(
            ctx,
            sub_id,
            inputs=resolved_inputs,
            version_id=spec.subworkflow_version_id if child_trigger != "test" else None,
            trigger_type=child_trigger,
            execute_inline=True,
            execution_auth=child_exec_auth,
        )
        child_run, child_nodes = self.get_run_detail(ctx, child_run.workflow_run_id)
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
        if child_run.status in {WorkflowRunStatus.WAITING_APPROVAL, WorkflowRunStatus.WAITING_INPUT}:
            raise RuntimeError(
                f"子工作流「{target_wf.name}」(Run #{child_run.workflow_run_id[-6:]}) 暂停等待人工确认，请在子工作流中处理后重试"
            )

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
            "sub_workflow_name": target_wf.name,
            "status": child_run.status.value,
            "outputs": child_outputs if isinstance(child_outputs, Mapping) else {},
            "state": child_state if isinstance(child_state, Mapping) else {},
            "artifact_ids": child_artifacts,
            "_metrics": {"result_count": len(completed_nodes)},
        }
        if primary_node is not None and isinstance(primary_node.output_data, Mapping):
            for k, v in primary_node.output_data.items():
                if not str(k).startswith("_") and k not in out_data:
                    out_data[k] = v
        return (primary_text, out_data, child_artifacts, None, None, False)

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
    ) -> WorkflowScheduleRecord:
        wf = self.get_workflow(ctx, workflow_id)
        self._authorize_workflow_write(ctx, wf)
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
            except Exception:
                logger.exception("workflow.schedule_tick_failed", schedule_id=plan.schedule_id)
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
