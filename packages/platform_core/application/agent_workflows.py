"""Lazy Dynamic Capability Provider for AI-native Workflow authoring, patching, distillation, and execution.

Zero default Tool Schema and zero default System Prompt overhead on ordinary conversations.
Loaded ONLY when `discover_tools` matches workflow/automation intent.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from packages.contracts.capabilities import (
    CapabilityKind,
    CapabilityStateRecord,
    ToolCapabilityManifest,
)
from packages.contracts.runtime import RuntimeScope
from packages.platform_core.domain.identity import (
    AuthenticationError,
    AuthorizationError,
    ResourceNotFoundError,
)
from packages.platform_core.domain.tenancy import TenantContext

WORKFLOW_CAPABILITY_ID = "workflow.automation"
WORKFLOW_CAPABILITY_VERSION = "1.0.0"

_WORKFLOW_KEYWORDS = (
    "workflow",
    "workflows",
    "workflow_run",
    "workflow status",
    "workflow run",
    "automate",
    "automation",
    "schedule",
    "scheduled",
    "cron",
    "pipeline",
    "recurring",
    "daily",
    "weekly",
    "monthly",
    "工作流",
    "工作流状态",
    "流程",
    "流程状态",
    "运行状态",
    "自动化",
    "定时",
    "每天",
    "每周",
    "每月",
    "周期",
    "周报",
    "保存为工作流",
    "保存为流程",
    "可重复执行",
    "编排",
    "审批节点",
    "人工审核",
    "并行步骤",
    "修改流程",
    "修改工作流",
    "干预",
    "恢复运行",
    "试运行",
    "发布工作流",
)

WORKFLOW_INSTRUCTIONS = (
    "当前已按需加载 AI 原生工作流能力（支持同工作空间工作流状态查看、运行干预与 LangGraph 级别状态机编排）。\n"
    "1. 查看与干预当前工作空间的工作流：\n"
    "   - 先用 discover_workflows 查看同工作空间已有工作流、发布状态、调度与最近一次运行状态（latest_run_id/latest_run_status/active_run_count/waiting_human_count）。\n"
    "   - 用 list_workflow_runs 查看某工作流的历史或运行中记录；用 get_workflow_run 查看具体运行各节点的输入输出、报错原因与待审核项。\n"
    "   - 干预运行：支持 cancel_workflow_run 取消运行中任务、resume_workflow_run 恢复失败/中断任务（已提交外部副作用的节点不会盲目重跑）、respond_workflow_human_review 处理等待人工审核/输入的节点。\n"
    "2. 创建或修改工作流时，先用 create_workflow_draft 或 patch_workflow 生成/更新结构化 DSL（schema_version='1.0'）：\n"
    "   - 节点类型支持：input、file_parse（确定性文件解析节点，支持 Excel/CSV/PDF/Word/PPT/Markdown/JSON，配置 file_source='{{inputs.xxx}}' 或 file_ids 及 parse_mode='auto'|'table'|'template'|'text'）、"
    "llm（大模型推理，支持 system_prompt/instruction、response_format='json_schema' + output_schema、state_updates）、"
    "code（确定性安全 Python 脚本 `def main(inputs, nodes, state):`，用于校验/归一化/编译，零 Token 消耗）、knowledge、tool（调用个人/组织已授权连接器工具）、"
    "http_request（网页与社媒采集/数据接口请求节点，支持 http_entry_kind='web_collect'|'api_request'、http_scenario 如 xiaohongshu/x_twitter/douyin/web_traffic/ecommerce/maps_reviews/github_public/custom_api、http_auth_mode='connector'|'none'、connector_id、http_method、http_url、http_parse_mode='auto'|'json'|'html_text'|'raw'；严禁在 URL 或请求头明文硬编码 Cookie/Token/密码，所有凭证必须绑定连接器）、condition、"
    "human_review（支持平台提醒与邮件/钉钉/Webhook 外部通知、待审核附件展示、单选/多选/文本字段、allow_skip、拒绝时中止或继续下游 on_reject='cancel'|'continue'，并支持审核原因与附件回传）、"
    "subworkflow（引用同作用域已有工作流作为可复用子节点，通过 subworkflow_id 与 input_mapping 传参）、output（支持 text/markdown/json/html/docx/xlsx/pptx 交付，其中 html 支持可视化交互表单与报告）。\n"
    "   - 共享状态通过顶层 state_schema 定义（支持 replace/append/merge Reducer），节点通过 state_updates 写回，模板和条件支持 {{state.xxx}} 与 loop.iteration。\n"
    "   - 条件节点支持二元 expression（出边 condition_label='true'/'false'）或多路 cases（出边 condition_label 对应 case.id 或 'else'）。\n"
    "   - 校验-修复等受控循环使用 edge_kind='loop_back' 指向祖先节点，必须配置 max_iterations（1..20），可选配置 loop_condition（安全条件表达式，满足时继续循环）与 stagnation_key 防止重复报错空转。\n"
    "   - 并行步骤由同一上游分别连向多个后继，等待汇合时直接连向共同后继，不额外创建 parallel 或仅用于等待的 merge。\n"
    "3. 修改已有工作流草稿必须使用 patch_workflow 增量修改，不得重复创建同名工作流。\n"
    "4. 从当前对话提炼工作流时，先调用 extract_workflow_from_conversation 抽取任务目标与可变输入，"
    "抽象为可复用参数化流程，不得机械重放工具日志或固化私有凭证。\n"
    "5. 发布或运行前调用 validate_workflow / test_workflow 校验（测试模式自动阻断真实外部写副作用）。\n"
    "6. 在最终回复中用简洁清晰的语言汇报工作流状态、改动点或 workflow_id，不要向用户暴露内部 JSON Schema 或 Temporal 术语。"
)


class _DiscoverWorkflowsArgs(BaseModel):
    query: str = Field(default="", description="按名称或描述筛选已有工作流")


class _CreateDraftArgs(BaseModel):
    dsl: dict[str, Any] = Field(description="完整结构化 WorkflowDSL（含 schema_version='1.0', name, description, inputs, nodes, edges）")
    visibility: str = Field(default="personal", description="'personal' 或 'tenant'")


class _InspectWorkflowArgs(BaseModel):
    workflow_id: str = Field(description="工作流 ID")


class _PatchWorkflowArgs(BaseModel):
    workflow_id: str = Field(description="待修改的工作流 ID")
    operations: list[dict[str, Any]] = Field(
        description="结构化补丁操作列表，支持 add_node / update_node / remove_node / add_edge / remove_edge / set_metadata / set_schedule / set_inputs / set_state_schema / set_budget"
    )


class _ValidateWorkflowArgs(BaseModel):
    workflow_id: str = Field(description="待校验的工作流 ID")


class _TestWorkflowArgs(BaseModel):
    workflow_id: str = Field(description="待测试运行的工作流 ID（安全测试模式不执行真实外部写副作用）")
    inputs: dict[str, Any] = Field(default_factory=dict, description="测试输入参数")


class _PublishWorkflowArgs(BaseModel):
    workflow_id: str = Field(description="待发布为不可变版本的工作流 ID")


class _RunWorkflowArgs(BaseModel):
    workflow_id: str = Field(description="要运行的工作流 ID")
    inputs: dict[str, Any] = Field(default_factory=dict, description="运行输入参数")
    version_id: str | None = Field(default=None, description="可选指定版本 ID，默认运行最新发布版本")


class _ListWorkflowRunsArgs(BaseModel):
    workflow_id: str = Field(description="工作流 ID")
    limit: int = Field(default=10, ge=1, le=30, description="返回最近运行记录条数")


class _GetWorkflowRunArgs(BaseModel):
    workflow_run_id: str = Field(description="工作流运行 ID")


class _CancelWorkflowRunArgs(BaseModel):
    workflow_run_id: str = Field(description="要取消的工作流运行 ID")


class _ResumeWorkflowRunArgs(BaseModel):
    workflow_run_id: str = Field(description="要恢复或重试失败节点的工作流运行 ID")
    retry_failed: bool = Field(default=True, description="是否重置失败/中断节点并重试（已提交副作用节点除外）")


class _RespondWorkflowHumanReviewArgs(BaseModel):
    workflow_run_id: str = Field(description="等待人工审核/输入的工作流运行 ID")
    node_id: str = Field(description="等待人工处理的节点 ID")
    approved: bool = Field(default=True, description="是否审核通过")
    action: str | None = Field(default=None, description="可选明确动作：'approve' | 'reject' | 'skip'")
    comment: str = Field(default="", description="审核意见或补充说明")
    values: dict[str, Any] = Field(default_factory=dict, description="人工表单提交字段值")


class _ManageScheduleArgs(BaseModel):
    action: str = Field(description="'create' | 'list' | 'pause' | 'resume' | 'cancel'")
    workflow_id: str | None = Field(default=None, description="工作流 ID（create/list 时使用）")
    schedule_id: str | None = Field(default=None, description="定时任务 ID（pause/resume/cancel 时使用）")
    name: str = Field(default="", description="定时任务名称")
    schedule_type: str = Field(default="cron", description="'cron' | 'once' | 'interval'")
    cron_expr: str | None = Field(default=None, description="5位 Cron 表达式（如 '0 17 * * 5' 表示每周五 17:00）或间隔秒数")
    run_at: str | None = Field(default=None, description="一次性触发 ISO 时间戳")
    timezone: str = Field(default="Asia/Shanghai", description="时区")
    inputs: dict[str, Any] = Field(default_factory=dict, description="定时运行输入参数")


class _ExtractFromConvArgs(BaseModel):
    branch_id: str | None = Field(default=None, description="可选指定分支 ID，默认当前对话分支")


class WorkflowCapabilityProvider:
    """Lazy DynamicToolCapabilityProvider for AI-native workflow authoring & execution."""

    capability_id = WORKFLOW_CAPABILITY_ID
    capability_version = WORKFLOW_CAPABILITY_VERSION
    tool_names = (
        "discover_workflows",
        "create_workflow_draft",
        "inspect_workflow",
        "patch_workflow",
        "validate_workflow",
        "test_workflow",
        "publish_workflow",
        "run_workflow",
        "list_workflow_runs",
        "get_workflow_run",
        "cancel_workflow_run",
        "resume_workflow_run",
        "respond_workflow_human_review",
        "manage_workflow_schedule",
        "extract_workflow_from_conversation",
    )

    coordinator_tool_names = (
        "discover_workflows",
        "inspect_workflow",
        "list_workflow_runs",
        "get_workflow_run",
        "run_workflow",
        "cancel_workflow_run",
        "resume_workflow_run",
        "respond_workflow_human_review",
    )

    def __init__(
        self,
        *,
        workflow_service: Any,
        workspace_id: str,
        project_id: str | None,
        conversation_id: str,
        branch_id: str,
        resolve_context: Callable[[str, str], TenantContext],
        restrict_to_workspace: bool = False,
        attach_source_conversation: bool = True,
        allowed_knowledge_space_ids: Sequence[str] | None = None,
        allowed_connector_ids: Sequence[str] | None = None,
        coordinator_only: bool = False,
    ) -> None:
        self._workflows = workflow_service
        self._workspace_id = workspace_id
        self._project_id = project_id
        self._conversation_id = conversation_id
        self._branch_id = branch_id
        self._resolve_context = resolve_context
        self._restrict_to_workspace = restrict_to_workspace
        self._attach_source_conversation = attach_source_conversation
        self._coordinator_only = bool(coordinator_only)
        if self._coordinator_only:
            self.tool_names = self.coordinator_tool_names
        self._allowed_knowledge_space_ids = (
            tuple(str(s) for s in allowed_knowledge_space_ids)
            if allowed_knowledge_space_ids is not None
            else None
        )
        self._allowed_connector_ids = (
            tuple(str(c) for c in allowed_connector_ids)
            if allowed_connector_ids is not None
            else None
        )

    def _ensure_same_workspace(self, resource_workspace_id: str | None) -> None:
        if self._restrict_to_workspace and resource_workspace_id != self._workspace_id:
            raise AuthorizationError("该工作流不属于当前工作空间，无法在当前上下文中访问或修改。")

    def _linked_workflow_ids_for_project(self, ctx: TenantContext, project_id: str | None) -> set[str]:
        if not project_id or getattr(self._workflows, "_resource_links", None) is None:
            return set()
        from packages.platform_core.domain.scope import ResourceAction, ResourceType

        visible_actions = frozenset(
            {ResourceAction.DISCOVER, ResourceAction.READ, ResourceAction.USE, ResourceAction.EDIT}
        )
        try:
            return {
                lk.resource_id
                for lk in self._workflows._resource_links.list_links(
                    ctx, resource_type=ResourceType.WORKFLOW, target_project_id=project_id
                )
                if lk.granted_actions & visible_actions
            }
        except Exception:  # noqa: BLE001
            return set()

    def _is_workflow_allowed_in_scope(
        self,
        ctx: TenantContext,
        wf: Any,
        scope: RuntimeScope,
        *,
        linked_ids: set[str] | None = None,
    ) -> bool:
        if self._restrict_to_workspace and getattr(wf, "workspace_id", None) != self._workspace_id:
            return False
        exec_src = str(getattr(scope, "execution_source", "") or "").strip().lower()
        vis = str(getattr(wf, "visibility", "personal") or "personal").strip().lower()
        if exec_src == "group":
            # STRICT PRIVACY BOUNDARY: Group Agents can NEVER discover, inspect, edit, or execute personal workflows!
            if vis == "personal":
                return False
            active_pid = self._project_id or getattr(scope, "project_id", None)
            if active_pid:
                if vis == "tenant" or getattr(wf, "project_id", None) == active_pid:
                    return True
                lids = linked_ids if linked_ids is not None else self._linked_workflow_ids_for_project(ctx, active_pid)
                return getattr(wf, "workflow_id", None) in lids
            return vis == "tenant"
        return True

    def _ensure_workflow_allowed_in_scope(self, ctx: TenantContext, wf: Any, scope: RuntimeScope) -> None:
        self._ensure_same_workspace(getattr(wf, "workspace_id", None))
        if not self._is_workflow_allowed_in_scope(ctx, wf, scope):
            if str(getattr(scope, "execution_source", "") or "").lower() == "group":
                raise AuthorizationError("群聊上下文禁止访问个人私有工作流或未授权的其他项目工作流。")
            raise AuthorizationError("该工作流不属于当前授权作用域，无法访问或执行。")

    def _build_parent_execution_auth(self, scope: RuntimeScope) -> dict[str, Any]:
        exec_src = str(getattr(scope, "execution_source", "") or "chat").strip().lower()
        forbid_personal = bool(
            exec_src == "group"
            or (getattr(scope, "memory_policy", None) is not None and not scope.memory_policy.base_library_search)
        )
        return {
            "execution_source": exec_src,
            "initiator_principal_id": getattr(scope, "initiator_principal_id", None) or scope.principal_id,
            "parent_run_id": scope.run_id,
            "parent_agent_id": getattr(scope, "agent_id", None),
            "caller_scope_type": getattr(scope, "scope_type", None) or "personal",
            "caller_project_id": self._project_id or getattr(scope, "project_id", None),
            "forbid_personal_resources": forbid_personal,
            "allowed_knowledge_space_ids": (
                list(self._allowed_knowledge_space_ids) if self._allowed_knowledge_space_ids is not None else None
            ),
            "allowed_connector_ids": (
                list(self._allowed_connector_ids) if self._allowed_connector_ids is not None else None
            ),
            "blocked_tool_patterns": list(getattr(scope, "blocked_tool_patterns", ()) or ()),
            "allowed_model_ids": (
                list(scope.allowed_model_ids) if getattr(scope, "allowed_model_ids", None) is not None else None
            ),
        }

    def _live_ctx(self, scope: RuntimeScope) -> TenantContext | None:
        try:
            ctx = self._resolve_context(scope.principal_id, scope.tenant_id)
        except (AuthenticationError, AuthorizationError, ResourceNotFoundError):
            return None
        if ctx.tenant_id != scope.tenant_id or ctx.principal_id != scope.principal_id:
            return None
        return ctx

    def describe(self, scope: RuntimeScope) -> ToolCapabilityManifest | None:
        if self._live_ctx(scope) is None:
            return None
        all_summaries = (
            ("discover_workflows", "列出或检索当前工作空间的工作流及其最新运行状态、运行中/待审核数量"),
            ("create_workflow_draft", "根据自然语言意图创建结构化工作流草稿"),
            ("inspect_workflow", "查看工作流草稿节点、连线与已发布版本"),
            ("patch_workflow", "增量修改已有工作流草稿节点、连线、触发条件或输入参数"),
            ("validate_workflow", "校验工作流图结构、表达式安全性、权限与预算"),
            ("test_workflow", "在安全测试模式下试运行工作流草稿"),
            ("publish_workflow", "将校验通过的草稿发布为不可变版本"),
            ("run_workflow", "执行已发布的工作流并交付成果"),
            ("list_workflow_runs", "列出指定工作流的历史及当前运行记录与状态"),
            ("get_workflow_run", "查询工作流运行状态、各节点结果、报错原因及待审核项"),
            ("cancel_workflow_run", "取消运行中的工作流"),
            ("resume_workflow_run", "恢复失败或中断的工作流运行（安全跳过已提交外部副作用节点）"),
            ("respond_workflow_human_review", "响应等待人工审核或输入的工作流节点（通过/拒绝/跳过）"),
            ("manage_workflow_schedule", "创建、查看、暂停、恢复或取消定时自动化调度"),
            ("extract_workflow_from_conversation", "从当前对话或分支提炼可复用的工作流蓝图"),
        )
        allowed_names = set(self.coordinator_tool_names) if self._coordinator_only else None
        summaries = tuple(item for item in all_summaries if allowed_names is None or item[0] in allowed_names)
        return ToolCapabilityManifest(
            capability_id=self.capability_id,
            capability_version=self.capability_version,
            kind=CapabilityKind.TOOL,
            title="工作流状态查询与调度" if self._coordinator_only else "AI 原生工作流与定时自动化",
            description=(
                "查询当前空间工作流与运行状态、定位报错或待审批节点，并异步启动、恢复、取消或响应工作流运行。"
                if self._coordinator_only
                else "用自然语言创建、修改、校验、测试、发布和运行可重复执行的自动化工作流，"
                "从成功对话或分支收束提炼参数化工作流，以及创建、暂停、恢复或取消定时自动化任务。"
            ),
            tool_summaries=summaries,
            discovery_keywords=_WORKFLOW_KEYWORDS,
            scope_summary="当前工作空间已授权工作流与定时自动化",
            authorized_scope={"workspace_id": self._workspace_id, "project_id": self._project_id},
            requires_approval=False,
        )

    def authorize(
        self,
        scope: RuntimeScope,
        record: CapabilityStateRecord | None = None,
    ) -> tuple[bool, dict[str, Any] | None, str | None]:
        del record
        if self._live_ctx(scope) is None:
            return False, None, "当前用户权限已失效，无法操作工作流。"
        return True, {"workspace_id": self._workspace_id, "project_id": self._project_id}, None

    def remaining_budget(self, scope: RuntimeScope) -> int | None:
        del scope
        return None

    def build_tools(self, scope: RuntimeScope, record: CapabilityStateRecord) -> Sequence[BaseTool]:
        del record
        if self._live_ctx(scope) is None:
            return ()

        def _err(exc: Exception) -> str:
            return json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False)

        def discover_workflows(query: str = "") -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                q = query.strip().casefold()
                active_pid = self._project_id or getattr(scope, "project_id", None)
                linked_ids = self._linked_workflow_ids_for_project(ctx, active_pid)
                if hasattr(self._workflows, "list_workflow_summaries"):
                    summaries = self._workflows.list_workflow_summaries(ctx, workspace_id=self._workspace_id)
                    summaries = [
                        s
                        for s in summaries
                        if self._is_workflow_allowed_in_scope(ctx, s["workflow"], scope, linked_ids=linked_ids)
                    ]
                    if q:
                        summaries = [
                            s
                            for s in summaries
                            if q in s["workflow"].name.casefold() or q in s["workflow"].description.casefold()
                        ]
                    return json.dumps(
                        {
                            "workspace_id": self._workspace_id,
                            "workflows": [
                                {
                                    "workflow_id": s["workflow"].workflow_id,
                                    "name": s["workflow"].name,
                                    "description": s["workflow"].description,
                                    "visibility": getattr(s["workflow"], "visibility", "personal"),
                                    "project_id": getattr(s["workflow"], "project_id", None),
                                    "definition_status": s["definition_status"],
                                    "latest_version_num": s["workflow"].latest_version_num,
                                    "published_version_id": s["workflow"].published_version_id,
                                    "node_count": s["node_count"],
                                    "trigger_type": s["trigger_type"],
                                    "schedule_status": s["schedule_status"],
                                    "cron_expr": s["cron_expr"],
                                    "latest_run_id": s["latest_run_id"],
                                    "latest_run_status": s["latest_run_status"],
                                    "latest_run_at": s["latest_run_at"],
                                    "active_run_count": s["active_run_count"],
                                    "waiting_human_count": s["waiting_human_count"],
                                }
                                for s in summaries[:20]
                            ],
                        },
                        ensure_ascii=False,
                    )
                items = self._workflows.list_workflows(ctx, workspace_id=self._workspace_id)
                items = [
                    w for w in items if self._is_workflow_allowed_in_scope(ctx, w, scope, linked_ids=linked_ids)
                ]
                if q:
                    items = [w for w in items if q in w.name.casefold() or q in w.description.casefold()]
                return json.dumps(
                    {
                        "workspace_id": self._workspace_id,
                        "workflows": [
                            {
                                "workflow_id": w.workflow_id,
                                "name": w.name,
                                "description": w.description,
                                "visibility": getattr(w, "visibility", "personal"),
                                "project_id": getattr(w, "project_id", None),
                                "latest_version_num": w.latest_version_num,
                                "published_version_id": w.published_version_id,
                                "node_count": len((w.draft_dsl or {}).get("nodes") or []),
                            }
                            for w in items[:20]
                        ],
                    },
                    ensure_ascii=False,
                )
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def create_workflow_draft(dsl: dict[str, Any], visibility: str = "personal") -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                exec_src = str(getattr(scope, "execution_source", "") or "").lower()
                active_pid = self._project_id or getattr(scope, "project_id", None)
                req_vis = (visibility or "").strip().lower()
                if exec_src == "group":
                    if req_vis == "personal":
                        raise AuthorizationError("群聊上下文禁止创建个人私有工作流，请使用 project 或 tenant 作用域。")
                    vis = "tenant" if req_vis == "tenant" else ("project" if active_pid else "tenant")
                elif req_vis == "tenant":
                    vis = "tenant"
                elif req_vis == "project" or (active_pid and req_vis != "personal"):
                    vis = "project"
                else:
                    vis = "personal"
                wf, report = self._workflows.create_workflow(
                    ctx,
                    workspace_id=self._workspace_id,
                    project_id=active_pid if vis == "project" else None,
                    dsl=dsl,
                    visibility=vis,
                    source_conversation_id=self._conversation_id if self._attach_source_conversation else None,
                    source_branch_id=self._branch_id if self._attach_source_conversation else None,
                )
                return json.dumps(
                    {
                        "workflow_id": wf.workflow_id,
                        "name": wf.name,
                        "description": wf.description,
                        "visibility": wf.visibility,
                        "project_id": wf.project_id,
                        "validation": report.to_dict(),
                        "nodes": [
                            {"id": n["id"], "type": n["type"], "title": n.get("title") or n["id"]}
                            for n in (wf.draft_dsl.get("nodes") or [])
                        ],
                    },
                    ensure_ascii=False,
                )
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def inspect_workflow(workflow_id: str) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                wf = self._workflows.get_workflow(ctx, workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                return json.dumps(
                    {
                        "workflow_id": wf.workflow_id,
                        "name": wf.name,
                        "description": wf.description,
                        "visibility": getattr(wf, "visibility", "personal"),
                        "project_id": getattr(wf, "project_id", None),
                        "latest_version_num": wf.latest_version_num,
                        "published_version_id": wf.published_version_id,
                        "draft_dsl": wf.draft_dsl,
                    },
                    ensure_ascii=False,
                )
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def patch_workflow(workflow_id: str, operations: list[dict[str, Any]]) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                existing = self._workflows.get_workflow(ctx, workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, existing, scope)
                wf, report, changes = self._workflows.patch_workflow(ctx, workflow_id, operations)
                return json.dumps(
                    {
                        "workflow_id": wf.workflow_id,
                        "name": wf.name,
                        "changes": changes,
                        "validation": report.to_dict(),
                        "nodes": [
                            {"id": n["id"], "type": n["type"], "title": n.get("title") or n["id"]}
                            for n in (wf.draft_dsl.get("nodes") or [])
                        ],
                    },
                    ensure_ascii=False,
                )
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def validate_workflow(workflow_id: str) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                wf = self._workflows.get_workflow(ctx, workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                _, report = self._workflows.validate_dsl(
                    ctx, wf.draft_dsl, visibility=wf.visibility, project_id=wf.project_id
                )
                return json.dumps({"workflow_id": workflow_id, **report.to_dict()}, ensure_ascii=False)
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def test_workflow(workflow_id: str, inputs: dict[str, Any] | None = None) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                wf = self._workflows.get_workflow(ctx, workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                parent_exec_auth = self._build_parent_execution_auth(scope)
                run = self._workflows.start_run(
                    ctx,
                    workflow_id,
                    inputs=inputs or {},
                    trigger_type="test",
                    execute_inline=True,
                    parent_scope=scope,
                    execution_auth=parent_exec_auth,
                )
                _, nodes = self._workflows.get_run_detail(ctx, run.workflow_run_id)
                return json.dumps(
                    {
                        "workflow_run_id": run.workflow_run_id,
                        "status": run.status.value,
                        "error_message": run.error_message,
                        "nodes": [
                            {
                                "node_id": n.node_id,
                                "status": n.status.value,
                                "output": n.output_text[:400],
                                "error_message": n.error_message,
                                "artifact_ids": n.artifact_ids,
                            }
                            for n in nodes
                        ],
                    },
                    ensure_ascii=False,
                )
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def publish_workflow(workflow_id: str) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                wf = self._workflows.get_workflow(ctx, workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                ver = self._workflows.publish_workflow(ctx, workflow_id)
                return json.dumps(
                    {
                        "workflow_id": workflow_id,
                        "version_id": ver.version_id,
                        "version_num": ver.version_num,
                        "dsl_hash": ver.dsl_hash,
                    },
                    ensure_ascii=False,
                )
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def run_workflow(workflow_id: str, inputs: dict[str, Any] | None = None, version_id: str | None = None) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                wf = self._workflows.get_workflow(ctx, workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                parent_exec_auth = self._build_parent_execution_auth(scope)
                run = self._workflows.start_run(
                    ctx,
                    workflow_id,
                    inputs=inputs or {},
                    version_id=version_id,
                    trigger_type="manual",
                    execute_inline=False,
                    parent_scope=scope,
                    execution_auth=parent_exec_auth,
                )
                return json.dumps(
                    {
                        "workflow_run_id": run.workflow_run_id,
                        "workflow_id": run.workflow_id,
                        "version_id": run.version_id,
                        "status": run.status.value,
                    },
                    ensure_ascii=False,
                )
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def list_workflow_runs(workflow_id: str, limit: int = 10) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                wf = self._workflows.get_workflow(ctx, workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                runs = self._workflows.list_runs(ctx, workflow_id, limit=max(1, min(30, limit)))
                return json.dumps(
                    {
                        "workflow_id": workflow_id,
                        "workflow_name": wf.name,
                        "runs": [
                            {
                                "workflow_run_id": r.workflow_run_id,
                                "status": r.status.value,
                                "trigger_type": r.trigger_type,
                                "error_message": r.error_message,
                                "started_at": r.started_at.isoformat() if r.started_at else None,
                                "completed_at": r.completed_at.isoformat() if r.completed_at else None,
                                "created_at": r.created_at.isoformat(),
                            }
                            for r in runs
                        ],
                    },
                    ensure_ascii=False,
                )
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def get_workflow_run(workflow_run_id: str) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                run, nodes = self._workflows.get_run_detail(ctx, workflow_run_id)
                wf = self._workflows.get_workflow(ctx, run.workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                return json.dumps(
                    {
                        "workflow_run_id": run.workflow_run_id,
                        "workflow_id": run.workflow_id,
                        "status": run.status.value,
                        "trigger_type": run.trigger_type,
                        "error_message": run.error_message,
                        "outputs": run.outputs,
                        "nodes": [
                            {
                                "node_id": n.node_id,
                                "node_type": n.node_type,
                                "status": n.status.value,
                                "output": n.output_text[:600],
                                "error_message": n.error_message,
                                "pending_interaction": n.pending_interaction,
                                "artifact_ids": n.artifact_ids,
                            }
                            for n in nodes
                        ],
                    },
                    ensure_ascii=False,
                )
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def cancel_workflow_run(workflow_run_id: str) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                existing = self._workflows.get_run(ctx, workflow_run_id)
                wf = self._workflows.get_workflow(ctx, existing.workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                run = self._workflows.cancel_run(ctx, workflow_run_id)
                return json.dumps({"workflow_run_id": run.workflow_run_id, "status": run.status.value}, ensure_ascii=False)
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def resume_workflow_run(workflow_run_id: str, retry_failed: bool = True) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                existing = self._workflows.get_run(ctx, workflow_run_id)
                wf = self._workflows.get_workflow(ctx, existing.workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                run = self._workflows.resume_run(
                    ctx,
                    workflow_run_id,
                    retry_failed=retry_failed,
                    execute_inline=False,
                )
                return json.dumps(
                    {
                        "workflow_run_id": run.workflow_run_id,
                        "workflow_id": run.workflow_id,
                        "status": run.status.value,
                        "error_message": run.error_message,
                    },
                    ensure_ascii=False,
                )
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def respond_workflow_human_review(
            workflow_run_id: str,
            node_id: str,
            approved: bool = True,
            action: str | None = None,
            comment: str = "",
            values: dict[str, Any] | None = None,
        ) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                existing = self._workflows.get_run(ctx, workflow_run_id)
                wf = self._workflows.get_workflow(ctx, existing.workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                import inspect

                review_kwargs: dict[str, Any] = {
                    "approved": approved,
                    "action": action,
                    "values": values or {},
                    "comment": comment,
                    "execute_inline": False,
                }
                if "invoked_by_agent" in inspect.signature(self._workflows.respond_human_review).parameters:
                    review_kwargs["invoked_by_agent"] = True
                run = self._workflows.respond_human_review(
                    ctx,
                    workflow_run_id,
                    node_id,
                    **review_kwargs,
                )
                return json.dumps(
                    {
                        "workflow_run_id": run.workflow_run_id,
                        "node_id": node_id,
                        "status": run.status.value,
                        "error_message": run.error_message,
                    },
                    ensure_ascii=False,
                )
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def manage_workflow_schedule(
            action: str,
            workflow_id: str | None = None,
            schedule_id: str | None = None,
            name: str = "",
            schedule_type: str = "cron",
            cron_expr: str | None = None,
            run_at: str | None = None,
            timezone: str = "Asia/Shanghai",
            inputs: dict[str, Any] | None = None,
        ) -> str:
            from datetime import datetime

            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                act = action.strip().lower()
                if act == "create":
                    if not workflow_id:
                        raise ValueError("workflow_id is required to create schedule")
                    wf = self._workflows.get_workflow(ctx, workflow_id)
                    self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                    parsed_run_at = datetime.fromisoformat(run_at) if run_at else None
                    st = schedule_type if schedule_type in {"once", "cron", "interval"} else "cron"
                    sc = self._workflows.create_schedule(
                        ctx,
                        workflow_id,
                        name=name or "定时自动化",
                        schedule_type=st,
                        cron_expr=cron_expr,
                        run_at=parsed_run_at,
                        timezone=timezone,
                        inputs=inputs or {},
                    )
                    return json.dumps(
                        {
                            "schedule_id": sc.schedule_id,
                            "status": sc.status,
                            "next_run_at": sc.next_run_at.isoformat() if sc.next_run_at else None,
                        },
                        ensure_ascii=False,
                    )
                if act == "list":
                    items = self._workflows.list_schedules(ctx, workflow_id=workflow_id)
                    if self._restrict_to_workspace:
                        items = [s for s in items if getattr(s, "workspace_id", None) == self._workspace_id]
                    scoped_items = []
                    for s in items:
                        try:
                            swf = self._workflows.get_workflow(ctx, s.workflow_id)
                            if self._is_workflow_allowed_in_scope(ctx, swf, scope):
                                scoped_items.append(s)
                        except Exception:
                            logging.getLogger(__name__).debug("Skipping inaccessible schedule workflow", exc_info=True)
                            continue
                    return json.dumps(
                        {
                            "schedules": [
                                {
                                    "schedule_id": s.schedule_id,
                                    "workflow_id": s.workflow_id,
                                    "name": s.name,
                                    "status": s.status,
                                    "cron_expr": s.cron_expr,
                                    "next_run_at": s.next_run_at.isoformat() if s.next_run_at else None,
                                }
                                for s in scoped_items
                            ]
                        },
                        ensure_ascii=False,
                    )
                if act in {"pause", "resume", "cancel"}:
                    if not schedule_id:
                        raise ValueError("schedule_id is required")
                    all_scheds = self._workflows.list_schedules(ctx)
                    target_sched = next((s for s in all_scheds if s.schedule_id == schedule_id), None)
                    if target_sched is not None:
                        swf = self._workflows.get_workflow(ctx, target_sched.workflow_id)
                        self._ensure_workflow_allowed_in_scope(ctx, swf, scope)
                    target_status = {"pause": "paused", "resume": "active", "cancel": "cancelled"}[act]
                    sc = self._workflows.update_schedule_status(ctx, schedule_id, status=target_status)
                    return json.dumps({"schedule_id": sc.schedule_id, "status": sc.status}, ensure_ascii=False)
                raise ValueError(f"Unsupported schedule action: {action!r}")
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def extract_workflow_from_conversation(branch_id: str | None = None) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                bp = self._workflows.extract_workflow_blueprint_from_conversation(
                    ctx,
                    conversation_id=self._conversation_id,
                    branch_id=branch_id or self._branch_id,
                )
                return json.dumps(bp, ensure_ascii=False)
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        all_tools = (
            StructuredTool.from_function(discover_workflows, name="discover_workflows", description="列出或检索当前空间已有的工作流。", args_schema=_DiscoverWorkflowsArgs),
            StructuredTool.from_function(create_workflow_draft, name="create_workflow_draft", description="创建新的结构化工作流草稿（schema_version='1.0'）。", args_schema=_CreateDraftArgs),
            StructuredTool.from_function(inspect_workflow, name="inspect_workflow", description="查看指定工作流草稿详情。", args_schema=_InspectWorkflowArgs),
            StructuredTool.from_function(patch_workflow, name="patch_workflow", description="通过结构化 Patch 增量修改已有工作流草稿，不重复创建工作流。", args_schema=_PatchWorkflowArgs),
            StructuredTool.from_function(validate_workflow, name="validate_workflow", description="校验工作流图、表达式安全性、权限与预算。", args_schema=_ValidateWorkflowArgs),
            StructuredTool.from_function(test_workflow, name="test_workflow", description="在安全测试模式下试运行工作流草稿（不触发真实外部写副作用）。", args_schema=_TestWorkflowArgs),
            StructuredTool.from_function(publish_workflow, name="publish_workflow", description="将校验通过的工作流草稿发布为不可变版本。", args_schema=_PublishWorkflowArgs),
            StructuredTool.from_function(run_workflow, name="run_workflow", description="启动运行已发布的工作流。", args_schema=_RunWorkflowArgs),
            StructuredTool.from_function(list_workflow_runs, name="list_workflow_runs", description="列出指定工作流的历史与运行中记录及其状态。", args_schema=_ListWorkflowRunsArgs),
            StructuredTool.from_function(get_workflow_run, name="get_workflow_run", description="查询工作流运行进度、各节点输出、报错原因、待审核项与交付文件。", args_schema=_GetWorkflowRunArgs),
            StructuredTool.from_function(cancel_workflow_run, name="cancel_workflow_run", description="取消运行中的工作流。", args_schema=_CancelWorkflowRunArgs),
            StructuredTool.from_function(resume_workflow_run, name="resume_workflow_run", description="恢复失败或中断的工作流运行（安全跳过已提交外部副作用的节点）。", args_schema=_ResumeWorkflowRunArgs),
            StructuredTool.from_function(respond_workflow_human_review, name="respond_workflow_human_review", description="响应等待人工审核或输入的工作流节点（通过、拒绝或跳过）。", args_schema=_RespondWorkflowHumanReviewArgs),
            StructuredTool.from_function(manage_workflow_schedule, name="manage_workflow_schedule", description="创建、查看、暂停、恢复或取消工作流定时触发任务。", args_schema=_ManageScheduleArgs),
            StructuredTool.from_function(extract_workflow_from_conversation, name="extract_workflow_from_conversation", description="从当前对话或分支提炼参数化的工作流蓝图（自动脱敏私有凭证）。", args_schema=_ExtractFromConvArgs),
        )
        if self._coordinator_only:
            allowed = set(self.coordinator_tool_names)
            return tuple(t for t in all_tools if t.name in allowed)
        return all_tools

    def instructions(self, scope: RuntimeScope, record: CapabilityStateRecord) -> str:
        del scope, record
        return WORKFLOW_INSTRUCTIONS

    def pre_discovery_hint(self, scope: RuntimeScope) -> str | None:
        # Strict V4.0 invariant: ZERO default prompt overhead on ordinary chats!
        del scope
        return None
