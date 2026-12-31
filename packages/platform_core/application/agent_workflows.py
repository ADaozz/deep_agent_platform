"""Bind workflow discovery, authoring and execution to the current runtime role.

Ordinary conversations load the provider on demand. Group coordination binds
only the status tools. Managed executors get scoped operations with live checks.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from packages.contracts.capabilities import (
    CapabilityKind,
    CapabilityStateRecord,
    ToolCapabilityManifest,
)
from packages.contracts.runtime import RuntimeScope
from packages.platform_core.application.platform_capability_catalog import WORKFLOW_TOOLS
from packages.platform_core.domain.identity import (
    AuthenticationError,
    AuthorizationError,
    ResourceConflictError,
    ResourceNotFoundError,
)
from packages.platform_core.domain.scope import matches_policy_pattern
from packages.platform_core.domain.tenancy import TenantContext
from packages.platform_core.domain.workflow_events import compute_request_fingerprint, sanitize_dsl_snapshot
from packages.platform_core.domain.workflows import (
    NodeRunRecord,
    WorkflowConfirmationRequired,
    WorkflowDSL,
    WorkflowRunStatus,
)

WORKFLOW_CAPABILITY_ID = "workflow.automation"
WORKFLOW_CAPABILITY_VERSION = "1.0.0"

_NODE_CHECKS = {
    "input": ("input_contract", "核对必填字段、字段类型和输入格式。"),
    "file_parse": ("file_parsing", "核对文件类型、读取权限和解析模式。"),
    "knowledge": ("knowledge_retrieval", "检查知识库授权、索引状态和检索条件。"),
    "tool": ("connector_call", "核对连接器授权、工具参数和外部操作记录。"),
    "llm": ("model_call", "检查模型可用性、预算和输出格式约束。"),
    "code": ("code_execution", "核对输入映射、脚本入口和返回字段类型。"),
    "condition": ("branch_selection", "核对条件引用的字段和分支标签。"),
    "merge": ("branch_merge", "核对上游分支状态和汇合条件。"),
    "human_review": ("human_review", "核对审批人规则、表单字段和决策分支。"),
    "subworkflow": ("subworkflow", "核对子工作流版本、执行权限和入参映射。"),
    "timer": ("timer", "核对等待时长或目标时间。"),
    "for_each": ("iteration", "核对列表来源、单项映射和失败策略。"),
    "resource_lease": ("resource_lease", "核对资源键、租约时限和当前占用状态。"),
    "output": ("output_contract", "核对输出字段映射、类型和交付格式。"),
}


def _failed_node(node: NodeRunRecord) -> dict[str, Any]:
    category, suggestion = _NODE_CHECKS.get(node.node_type, ("node_execution", "核对节点配置和上游状态。"))
    if node.side_effect_committed:
        suggestion = "该节点已提交外部操作，请先核实结果，避免重复执行。" + suggestion
    return {
        "node_id": node.node_id, "node_type": node.node_type, "status": node.status.value,
        "attempt": node.attempt, "category": category, "suggestion": suggestion,
    }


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
    "会签",
    "或签",
    "多数决",
    "多级审批",
    "资源租约",
    "封禁",
    "定时等待",
    "批量拆项",
    "工作流模板",
)

WORKFLOW_INSTRUCTIONS = (
    "当前已按需加载 AI 原生工作流能力（支持同工作空间工作流状态查看、运行干预、内置模板实例化与可组合状态机编排）。\n"
    "1. 查看与干预当前工作空间的工作流：\n"
    "   - 先用 discover_workflows 查看同工作空间已有工作流、发布状态、调度与最近一次运行状态（latest_run_id/latest_run_status/active_run_count/waiting_human_count）。\n"
    "   - 用 list_workflow_runs 查看某工作流的历史或运行中记录；用 get_workflow_run 查看具体运行各节点的输入输出、报错原因与待审核项。\n"
    "   - 干预运行：支持 cancel_workflow_run 取消运行中任务、resume_workflow_run 恢复失败/中断任务（已提交外部副作用的节点不会盲目重跑）、respond_workflow_human_review 处理等待人工审核/输入的节点。\n"
    "2. 模板优先与创建/修改规则：\n"
    "   - 创建多级审批、会签、或签、批量资源定时封禁/租约、定时跟进等标准业务流前，优先调用 list_workflow_templates 查看内置初始模板；匹配时用 create_workflow_from_template 一键实例化，再用 patch_workflow 增量微调。\n"
    "   - 从零创建或修改草稿时使用 create_workflow_draft / patch_workflow（schema_version='1.0'）。修改已有草稿必须使用 patch_workflow，严禁重复创建同名工作流。\n"
    "   - 只读工作流（已归档 archived=true、无编辑权限 can_edit=false、或已发布版本快照）严禁修改或发布；如用户试图修改只读工作流，应直接说明原因，不要尝试绕过。\n"
    "3. 支持的节点原语（高内聚、可组合）：\n"
    "   - input：定义多字段业务 inputs 与 input_contract（format='json'|'xml'、xml_root、文件类型字段 type='file'）。\n"
    "   - file_parse：确定性文件解析（Excel/CSV/PDF/Word/PPT/Markdown/JSON，配 file_source='{{inputs.xxx}}' 或 file_ids 及 parse_mode='auto'|'table'|'template'|'text'）。\n"
    "   - llm：大模型推理，支持 system_prompt/instruction、response_format='json_schema' + output_schema、state_updates、masking_policy。\n"
    "   - code：安全 Python 脚本，支持通过 input_mapping 映射自定义入参（如 `def main(arg1, arg2):` 或兼容 `def main(inputs, nodes, state):`）及 output_schema 声明输出字段，支持 retry_policy 与 failure_policy。\n"
    "   - knowledge：知识库检索；tool：调用个人/组织已授权的连接器工具。\n"
    "   - condition：二元 expression（出边 condition_label='true'/'false'）或多路 cases（出边对应 case.id 或 'else'）。\n"
    "   - 并行扇出与 merge 分支汇合：任意节点直接连出多条出边即可原生并行执行（不存在 parallel 节点类型）；使用 merge 节点汇合多条分支，支持 merge_join_mode='all'（全员/全部完成）| 'any'（任一完成）| 'quorum'（达到 merge_quorum 票）以及 merge_cancel_remaining=True（达成条件后自动取消其余分支及未完成审批待办）。\n"
    "   - human_review：单步人工确认原语，原生支持通过/驳回双出口（出边 condition_label='approved' / 'rejected'）。接入外部 OA/业务系统时，必须使用零 PII 的 assignee_policy（type='submitter_manager'|'submitter_dept_head'|'biz_dept_owner'|'role'|'input_var'，配 code/level/label，如 {'type':'role','code':'FINANCE_APPROVER'} 或 {'type':'submitter_manager','level':1}）、业务进度文案 status_text 与 Return-Intent 指令 emit_commands，严禁在 DSL 中硬编码外部企业员工姓名/手机号/邮箱。\n"
    "   - subworkflow：调用同作用域已发布子工作流（subworkflow_id + input_mapping）；子工作流内部包含 human_review 或 timer 时会自动异步挂起父流程并在完成后自动恢复，可将通用业务片段拆分为子工作流复用。\n"
    "   - timer：耐久定时等待原语（timer_mode='duration' + timer_delay_seconds，或 timer_mode='until' + timer_until），等待期间完全释放 Worker 且崩溃可恢复。\n"
    "   - for_each：批量拆项原语（items_source='{{inputs.items}}'、for_each_mode='code'|'tool'|'subworkflow'、for_each_on_error='continue'|'fail_fast'），支持单项失败容错隔离与逐项结果汇总。\n"
    "   - resource_lease：声明式共享资源租约原语（lease_action='claim'|'release'|'query'、lease_resource_type、lease_keys_source、lease_ttl_seconds/lease_ttl_template、lease_merge_policy='presence_union'|'highest_priority'|'numeric_sum'、lease_reconcile_mode='connector'|'pull_ack'|'hybrid'），由平台在运行机制层自动合并跨流程重叠有效期、幂等去重与到期释放。\n"
    "   - output：支持 output_contract（format='json'|'xml'、xml_root）、output_fields、masking_policy 脱敏及交付文件。\n"
    "4. 架构铁律（严禁违反）：\n"
    "   - 【严禁创建 http_request 节点】数据接口请求与网页采集节点已全局禁用，创建会被校验拦截；外部集成必须通过已授权 tool 连接器、发布固定版本业务 API、resource_lease(pull_ack) 或 Webhook Outbox 实现。\n"
    "   - 【审批模式一律通过原语组合实现】不要在单节点配置旧审批模式或臆造“多级审批”单节点：\n"
    "     * 多级逐级审批 = 多个 human_review 与 condition 串联，驳回走 rejected / else 出边；\n"
    "     * 会签 = 上游节点直接连出多个并行 human_review → merge(merge_join_mode='all')；\n"
    "     * 或签 = 上游节点直接连出多个并行 human_review → merge(merge_join_mode='any', merge_cancel_remaining=True)；\n"
    "     * 多数决 = 上游节点直接连出多个并行 human_review → merge(merge_join_mode='quorum', merge_quorum=N, merge_cancel_remaining=True)。\n"
    "   - 【跨流程共享资源竞争禁止拼装 Redis 锁】遇到批量 IP 定时封禁/解封、重叠有效期权限/配额申请等场景，必须使用 resource_lease 节点声明期望态，严禁在流程里编排“获取 Redis 锁 → 操作 → 释放锁”。\n"
    "   - 【数据脱敏与受控循环】涉及手机号/身份证/银行卡等敏感字段时，在 llm 或 output 节点启用 masking_policy；校验-修复循环使用 edge_kind='loop_back' 指向祖先节点并设置 max_iterations（1..20）与 stagnation_key；共享状态通过 state_schema + state_updates 维护。\n"
    "5. 从当前对话提炼工作流时，先调用 extract_workflow_from_conversation 抽取任务目标与可变输入，抽象为可复用参数化流程，不得固化私有凭证。\n"
    "6. 发布或运行前调用 validate_workflow / test_workflow 校验（测试模式自动阻断真实外部写副作用）。\n"
    "7. 在最终回复中用简洁清晰的语言汇报工作流状态、改动点或 workflow_id，不要向用户暴露内部 JSON Schema 或 Temporal 术语。"
)


class _DiscoverWorkflowsArgs(BaseModel):
    query: str = Field(default="", description="按名称或描述筛选已有工作流")


class _ListTemplatesArgs(BaseModel):
    category: str = Field(default="", description="可选按分类筛选模板（如 '审批协同' | '安全与资源协同' | '自动化跟进'）")


class _CreateFromTemplateArgs(BaseModel):
    template_id: str = Field(description="内置模板 ID（通过 list_workflow_templates 获取）")
    name: str | None = Field(default=None, description="可选自定义工作流名称")
    description: str | None = Field(default=None, description="可选自定义工作流描述")
    visibility: str | None = Field(default=None, description="群聊使用当前项目或组织，普通对话默认 personal")


class _CreateDraftArgs(BaseModel):
    dsl: dict[str, Any] = Field(description="完整结构化 WorkflowDSL（含 schema_version='1.0', name, description, inputs, nodes, edges）")
    visibility: str | None = Field(default=None, description="群聊使用当前项目或组织，普通对话默认 personal")


class _InspectWorkflowArgs(BaseModel):
    workflow_id: str = Field(description="工作流 ID")


class _PatchWorkflowArgs(BaseModel):
    workflow_id: str = Field(description="待修改的工作流 ID")
    expected_updated_at: str | None = Field(default=None, description="群聊必填，来自 inspect_workflow 或创建结果的 updated_at")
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
    interactive_tool_names = (
        "discover_workflows",
        "list_workflow_templates",
        "create_workflow_from_template",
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

    coordinator_tool_names = tuple(item.id for item in WORKFLOW_TOOLS if item.mode == "coordinator")
    executor_tool_names = tuple(item.id for item in WORKFLOW_TOOLS)
    tool_names = tuple(dict.fromkeys((*interactive_tool_names, *executor_tool_names)))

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
        on_resource: Callable[[dict[str, Any]], None] | None = None,
        on_outcome: Callable[[str], None] | None = None,
    ) -> None:
        self._on_resource = on_resource
        self._on_outcome = on_outcome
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

    def _names_for_scope(self, scope: RuntimeScope) -> tuple[str, ...]:
        if self._coordinator_only:
            names = self.coordinator_tool_names
        elif scope.execution_source == "group":
            names = tuple(
                item.id for item in WORKFLOW_TOOLS
                if scope.scope_type != "personal" or item.side_effects == "none"
            )
        else:
            names = self.interactive_tool_names
        return tuple(name for name in names if not matches_policy_pattern(name, scope.blocked_tool_patterns))

    def _is_workflow_allowed_in_scope(
        self,
        ctx: TenantContext,
        wf: Any,
        scope: RuntimeScope,
    ) -> bool:
        if self._restrict_to_workspace and wf.workspace_id != self._workspace_id:
            return False
        if scope.execution_source == "group" or self._coordinator_only:
            return (
                wf.tenant_id == ctx.tenant_id and wf.workspace_id == self._workspace_id
                and not wf.archived and wf.project_id == self._project_id
                and wf.visibility == ("project" if self._project_id else "tenant")
            )
        return True

    def _ensure_workflow_allowed_in_scope(self, ctx: TenantContext, wf: Any, scope: RuntimeScope) -> None:
        if not self._is_workflow_allowed_in_scope(ctx, wf, scope):
            if scope.execution_source == "group":
                raise AuthorizationError("群聊上下文禁止访问个人私有工作流或未授权的其他项目工作流。")
            raise AuthorizationError("该工作流不属于当前授权作用域，无法访问或执行。")

    def _build_parent_execution_auth(self, scope: RuntimeScope) -> dict[str, Any]:
        exec_src = scope.execution_source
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
            if ctx.tenant_id != scope.tenant_id or ctx.principal_id != scope.principal_id:
                return None
            if scope.execution_source == "group" and (
                scope.execution_role != ("group_coordinator" if self._coordinator_only else "session_executor")
                or scope.workspace_id != self._workspace_id or self._project_id != scope.project_id
                or scope.conversation_id != self._conversation_id or scope.branch_id != self._branch_id
            ):
                return None
        except (AuthenticationError, AuthorizationError, ResourceNotFoundError):
            return None
        return ctx

    def describe(self, scope: RuntimeScope) -> ToolCapabilityManifest | None:
        if self._live_ctx(scope) is None:
            return None
        all_summaries = (
            ("discover_workflows", "列出或检索当前工作空间的工作流及其最新运行状态、运行中/待审核数量"),
            ("list_workflow_templates", "查看平台内置的初始工作流模板（多级审批、会签、或签、批量资源租约、定时跟进）"),
            ("create_workflow_from_template", "基于内置模板快速创建可编辑的工作流草稿"),
            ("create_workflow_draft", "根据自然语言意图创建结构化工作流草稿"),
            ("inspect_workflow", "查看工作流草稿节点、连线与已发布版本"),
            ("patch_workflow", "增量修改已有工作流草稿节点、连线、触发条件或输入参数"),
            ("validate_workflow", "校验工作流图结构、表达式安全性、权限与预算"),
            ("test_workflow", "在安全测试模式下试运行工作流草稿"),
            ("publish_workflow", "将校验通过的草稿发布为不可变版本"),
            ("run_workflow", "执行已发布的工作流并交付成果"),
            ("list_workflow_runs", "列出指定工作流的历史及当前运行记录与状态"),
            ("get_workflow_run", "查询工作流运行状态"),
            ("diagnose_workflow_run", "查看本人发起的运行版本和输入契约，定位失败节点并获取排查建议"),
            ("list_workflow_versions", "列出工作流已发布的版本"),
            ("list_workflow_schedules", "查看工作流计划和触发状态"),
            ("cancel_workflow_run", "取消运行中的工作流"),
            ("resume_workflow_run", "恢复失败或中断的工作流运行（安全跳过已提交外部副作用节点）"),
            ("respond_workflow_human_review", "响应等待人工审核或输入的工作流节点（通过/拒绝/跳过）"),
            ("manage_workflow_schedule", "创建、查看、暂停、恢复或取消定时自动化调度"),
            ("extract_workflow_from_conversation", "从当前对话或分支提炼可复用的工作流蓝图"),
        )
        allowed_names = self._names_for_scope(scope)
        summaries = tuple(item for item in all_summaries if item[0] in allowed_names)
        if not summaries:
            return None
        return ToolCapabilityManifest(
            capability_id=self.capability_id,
            capability_version=self.capability_version,
            kind=CapabilityKind.TOOL,
            title="工作流状态查询" if self._coordinator_only else "AI 原生工作流与定时自动化",
            description=(
                "只读查询当前范围的工作流和运行状态。"
                if self._coordinator_only
                else "创建、修改、校验和试运行草稿，查询版本、计划和运行状态，执行已发布版本。"
                if scope.execution_source == "group"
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
        group = scope.execution_source == "group" or self._coordinator_only

        def run_key(wf: Any, inputs: dict[str, Any] | None, version: str | None) -> str:
            return compute_request_fingerprint(inputs=inputs or {}, extra={
                "parent_run_id": scope.run_id, "conversation_id": self._conversation_id, "principal": scope.principal_id,
                "workflow": wf.workflow_id, "version": version or wf.updated_at.isoformat(),
            })

        def draft_view(wf: Any) -> dict[str, Any]:
            if not group:
                return wf.draft_dsl
            draft = sanitize_dsl_snapshot(wf.draft_dsl) or {}
            draft.pop("metadata", None)
            for env in draft.get("env_vars", []):
                if env.get("value_type") == "secret":
                    env.pop("value", None)
            for node in draft.get("nodes", []):
                node.pop("notify_channels", None)
                node.pop("tool_args", None)
            return draft

        def record_draft(wf: Any, report: Any, action: str) -> None:
            if not report.valid and self._on_outcome:
                self._on_outcome("failed")
            if self._on_resource:
                self._on_resource({
                    "type": "workflow", "id": wf.workflow_id, "verified": report.valid, "action": action,
                    "status": "draft" if report.valid else "invalid", "updated_at": wf.updated_at.isoformat(),
                })

        def run_summary(run: Any) -> dict[str, Any]:
            if group and (run.workspace_id != self._workspace_id or run.tenant_id != scope.tenant_id):
                raise AuthorizationError("工作流运行不在当前范围内")
            return {"workflow_run_id": run.workflow_run_id, "workflow_id": run.workflow_id,
                    "version_id": run.version_id, "status": run.status.value, "trigger_type": run.trigger_type}

        def record_run(run: Any, *, diagnosis: dict[str, Any] | None = None) -> str:
            summary = run_summary(run)
            location = {}
            if diagnosis is not None:
                summary.update(diagnosis)
                if not diagnosis["failed_nodes"]:
                    return json.dumps(summary, ensure_ascii=False)
                location = {"action": "located", "node_id": diagnosis["failed_nodes"][0]["node_id"]}
            if self._on_resource:
                self._on_resource({
                    "type": "workflow_run", "id": run.workflow_run_id, "workflow_id": run.workflow_id,
                    "version_id": run.version_id, "status": run.status.value.lower(),
                    "verified": diagnosis is None and run.status == WorkflowRunStatus.COMPLETED, **location,
                })
            return json.dumps(summary, ensure_ascii=False)

        def require_own_run(run: Any) -> None:
            if group:
                run_summary(run)
                auth = (run.dsl_snapshot.get("metadata") or {}).get("execution_auth") or {}
                if (run.principal_id != scope.principal_id or auth.get("execution_source") != "group"
                        or auth.get("parent_conversation_id") != self._conversation_id
                        or auth.get("parent_agent_id") != scope.agent_id):
                    raise AuthorizationError("仅可控制当前托管会话发起的工作流运行。")

        def _err(exc: Exception) -> str:
            if self._on_outcome:
                if isinstance(exc, WorkflowConfirmationRequired):
                    self._on_outcome("requires_user")
                elif isinstance(exc, (PermissionError, ResourceNotFoundError)):
                    self._on_outcome("blocked")
                elif isinstance(exc, ResourceConflictError):
                    self._on_outcome("conflict")
                else:
                    self._on_outcome("failed")
            if self._coordinator_only or (group and not isinstance(exc, (ValueError, ResourceConflictError, AuthorizationError))):
                return json.dumps({"status": "error", "error": "资源不可用或操作失败。"}, ensure_ascii=False)
            return json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False)

        def discover_workflows(query: str = "") -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                q = query.strip().casefold()
                summaries = self._workflows.list_workflow_summaries(ctx, workspace_id=self._workspace_id)
                summaries = [
                    s
                    for s in summaries
                    if self._is_workflow_allowed_in_scope(ctx, s["workflow"], scope)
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
                                **({} if group else {"description": s["workflow"].description}),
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
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def list_workflow_templates(category: str = "") -> str:
            if group and self._live_ctx(scope) is None:
                return _err(AuthorizationError("权限已失效"))
            from packages.platform_core.domain.workflow_templates import list_workflow_templates as _list_tpls

            cat = category.strip()
            items = _list_tpls()
            if cat:
                items = [t for t in items if cat in str(t.get("category") or "")]
            return json.dumps(
                {
                    "templates": [
                        {
                            "template_id": t["template_id"],
                            "name": t["name"],
                            "category": t["category"],
                            "description": t["description"],
                            "tags": t.get("tags") or [],
                            "node_count": t.get("node_count") or len((t.get("dsl") or {}).get("nodes") or []),
                        }
                        for t in items
                    ]
                },
                ensure_ascii=False,
            )

        def create_workflow_from_template(
            template_id: str,
            name: str | None = None,
            description: str | None = None,
            visibility: str | None = None,
        ) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                from packages.platform_core.domain.workflow_templates import get_workflow_template

                tpl = get_workflow_template(template_id)
                if tpl is None:
                    raise ResourceNotFoundError(f"未找到内置工作流模板 '{template_id}'")
                dsl = dict(tpl["dsl"])
                if name and name.strip():
                    dsl["name"] = name.strip()
                if description is not None and description.strip():
                    dsl["description"] = description.strip()
                return create_workflow_draft(dsl=dsl, visibility=visibility)
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def create_workflow_draft(dsl: dict[str, Any], visibility: str | None = None) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                active_pid = self._project_id or getattr(scope, "project_id", None)
                req_vis = (visibility or ("" if group else "personal")).strip().lower()
                if group:
                    vis = "project" if active_pid else "tenant"
                    if scope.scope_type == "personal" or (req_vis and req_vis != vis):
                        raise AuthorizationError("仅可在当前项目或组织范围内创建草稿。")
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
                    source_conversation_id=self._conversation_id if self._attach_source_conversation and not group else None,
                    source_branch_id=self._branch_id if self._attach_source_conversation and not group else None,
                    **({"idempotency_key": self._conversation_id} if group else {}),
                )
                record_draft(wf, report, "created")
                return json.dumps(
                    {
                        "workflow_id": wf.workflow_id,
                        "updated_at": wf.updated_at.isoformat(),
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
                        "archived": bool(wf.archived),
                        "updated_at": wf.updated_at.isoformat(),
                        "can_edit": self._workflows.can_edit_workflow(ctx, wf),
                        "latest_version_num": wf.latest_version_num,
                        "published_version_id": wf.published_version_id,
                        "draft_dsl": draft_view(wf),
                    },
                    ensure_ascii=False,
                )
            except Exception as exc:  # noqa: BLE001
                return _err(exc)

        def patch_workflow(workflow_id: str, operations: list[dict[str, Any]], expected_updated_at: str | None = None) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                existing = self._workflows.get_workflow(ctx, workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, existing, scope)
                if group and not expected_updated_at:
                    raise ValueError("请先用 inspect_workflow 获取更新版本 updated_at。")
                options = {"expected_updated_at": datetime.fromisoformat(expected_updated_at)} if expected_updated_at else {}
                wf, report, changes = self._workflows.patch_workflow(ctx, workflow_id, operations, **options)
                record_draft(wf, report, "updated")
                return json.dumps(
                    {
                        "workflow_id": wf.workflow_id,
                        "updated_at": wf.updated_at.isoformat(),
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
                    ctx, wf.draft_dsl, visibility=wf.visibility, project_id=wf.project_id, current_workflow_id=workflow_id
                )
                record_draft(wf, report, "validated")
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
                    **({
                        "debug_review_mode": "pause", "idempotency_key": run_key(wf, inputs, None),
                        "expected_draft_updated_at": wf.updated_at,
                    } if group else {}),
                    parent_scope=scope,
                    execution_auth=parent_exec_auth,
                )
                if group:
                    return record_run(run)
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
                if group:
                    version_id = version_id or wf.published_version_id
                    if not version_id:
                        raise WorkflowConfirmationRequired("请由用户在工作流编辑器中确认并发布版本后再运行。")
                parent_exec_auth = self._build_parent_execution_auth(scope)
                run = self._workflows.start_run(
                    ctx,
                    workflow_id,
                    inputs=inputs or {},
                    version_id=version_id,
                    trigger_type="manual",
                    execute_inline=False,
                    **({"idempotency_key": run_key(wf, inputs, version_id)} if group else {}),
                    parent_scope=scope,
                    execution_auth=parent_exec_auth,
                )
                if group:
                    return record_run(run)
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
                if group:
                    return json.dumps({"workflow_id": workflow_id, "workflow_name": wf.name,
                                       "runs": [run_summary(r) for r in runs if r.workflow_id == workflow_id]},
                                      ensure_ascii=False)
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
                if group:
                    run = self._workflows.get_run(ctx, workflow_run_id)
                    wf = self._workflows.get_workflow(ctx, run.workflow_id)
                    self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                    return json.dumps(run_summary(run), ensure_ascii=False)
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

        def diagnose_workflow_run(workflow_run_id: str) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None or scope.execution_role != "session_executor":
                return _err(AuthorizationError("工作流运行不可用。"))
            try:
                run, nodes = self._workflows.get_run_detail(ctx, workflow_run_id)
                if (run.workflow_run_id != workflow_run_id or run.tenant_id != ctx.tenant_id
                        or run.workspace_id != self._workspace_id or run.principal_id != ctx.principal_id
                        or run.caller_principal_type != "user"
                        or run.principal_id != (scope.initiator_principal_id or scope.principal_id)):
                    raise AuthorizationError()
                wf = self._workflows.get_workflow(ctx, run.workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                snapshot = WorkflowDSL.model_validate(run.dsl_snapshot)
                auth = snapshot.metadata["execution_auth"]
                if (wf.workflow_id != run.workflow_id or auth["initiator_principal_id"] != ctx.principal_id
                        or auth["execution_principal_id"] != run.principal_id
                        or auth["workflow_project_id"] != wf.project_id or auth["workflow_visibility"] != wf.visibility):
                    raise AuthorizationError()
                specs = {spec.id: spec.type for spec in snapshot.nodes}
                if any(n.tenant_id != ctx.tenant_id or n.workflow_run_id != workflow_run_id
                       or specs[n.node_id] != n.node_type for n in nodes):
                    raise AuthorizationError()
                fields = {
                    name: {"type": spec.type, "required": spec.required}
                    for name, spec in snapshot.inputs.items() if len(name) <= 64 and name.replace("-", "_").isidentifier()
                }
                return record_run(run, diagnosis={
                    "published_version_id": wf.published_version_id,
                    "input_contract": {"format": snapshot.input_contract.format, "fields": fields},
                    "failed_nodes": [_failed_node(n) for n in nodes if n.status == WorkflowRunStatus.FAILED],
                })
            except (PermissionError, LookupError, ValueError, TypeError):
                # Snapshot validation errors may include values from the private run.
                return _err(AuthorizationError("工作流运行不可用。"))
            except Exception:  # noqa: BLE001
                return _err(RuntimeError())

        def cancel_workflow_run(workflow_run_id: str) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                existing = self._workflows.get_run(ctx, workflow_run_id)
                wf = self._workflows.get_workflow(ctx, existing.workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                require_own_run(existing)
                run = self._workflows.cancel_run(ctx, workflow_run_id)
                if group:
                    return record_run(run)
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
                require_own_run(existing)
                run = self._workflows.resume_run(
                    ctx,
                    workflow_run_id,
                    retry_failed=retry_failed,
                    execute_inline=False,
                )
                if group:
                    return record_run(run)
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

        def list_workflow_versions(workflow_id: str) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                wf = self._workflows.get_workflow(ctx, workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                versions = self._workflows.list_versions(ctx, workflow_id)
                return json.dumps({"workflow_id": workflow_id, "versions": [
                    {"version_id": v.version_id, "version_num": v.version_num, "created_at": v.created_at.isoformat()}
                    for v in versions[:30] if v.workflow_id == workflow_id
                ]}, ensure_ascii=False)
            except (PermissionError, ResourceNotFoundError, ValueError) as exc:
                return _err(exc)

        def list_workflow_schedules(workflow_id: str) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return _err(AuthorizationError("权限已失效"))
            try:
                wf = self._workflows.get_workflow(ctx, workflow_id)
                self._ensure_workflow_allowed_in_scope(ctx, wf, scope)
                schedules = self._workflows.list_schedules(ctx, workflow_id=workflow_id)
                return json.dumps({"workflow_id": workflow_id, "schedules": [
                    {"schedule_id": s.schedule_id, "status": s.status,
                     "next_run_at": s.next_run_at.isoformat() if s.next_run_at else None}
                    for s in schedules[:30] if s.workflow_id == workflow_id and s.workspace_id == self._workspace_id
                ]}, ensure_ascii=False)
            except (PermissionError, ResourceNotFoundError, ValueError) as exc:
                return _err(exc)

        all_tools = (
            StructuredTool.from_function(list_workflow_versions, description="查询工作流已发布的版本。", args_schema=_InspectWorkflowArgs),
            StructuredTool.from_function(list_workflow_schedules, description="查询工作流计划及状态。", args_schema=_InspectWorkflowArgs),
            StructuredTool.from_function(discover_workflows, name="discover_workflows", description="列出或检索当前空间已有的工作流。", args_schema=_DiscoverWorkflowsArgs),
            StructuredTool.from_function(list_workflow_templates, name="list_workflow_templates", description="查看内置工作流模板列表（多级审批、会签、或签、批量资源租约、定时跟进）。", args_schema=_ListTemplatesArgs),
            StructuredTool.from_function(create_workflow_from_template, name="create_workflow_from_template", description="基于内置模板一键创建工作流草稿，之后可用 patch_workflow 增量微调。", args_schema=_CreateFromTemplateArgs),
            StructuredTool.from_function(create_workflow_draft, name="create_workflow_draft", description="创建新的结构化工作流草稿（schema_version='1.0'）。", args_schema=_CreateDraftArgs),
            StructuredTool.from_function(inspect_workflow, name="inspect_workflow", description="查看指定工作流草稿详情。", args_schema=_InspectWorkflowArgs),
            StructuredTool.from_function(patch_workflow, name="patch_workflow", description="通过结构化 Patch 增量修改已有工作流草稿，不重复创建工作流。", args_schema=_PatchWorkflowArgs),
            StructuredTool.from_function(validate_workflow, name="validate_workflow", description="校验工作流图、表达式安全性、权限与预算。", args_schema=_ValidateWorkflowArgs),
            StructuredTool.from_function(test_workflow, name="test_workflow", description="在安全测试模式下试运行工作流草稿（不触发真实外部写副作用）。", args_schema=_TestWorkflowArgs),
            StructuredTool.from_function(publish_workflow, name="publish_workflow", description="将校验通过的工作流草稿发布为不可变版本。", args_schema=_PublishWorkflowArgs),
            StructuredTool.from_function(run_workflow, name="run_workflow", description="启动运行已发布的工作流。", args_schema=_RunWorkflowArgs),
            StructuredTool.from_function(list_workflow_runs, name="list_workflow_runs", description="列出指定工作流的历史与运行中记录及其状态。", args_schema=_ListWorkflowRunsArgs),
            StructuredTool.from_function(get_workflow_run, name="get_workflow_run", description="查询工作流运行状态。" if group else "查询工作流运行进度、各节点输出、报错原因、待审核项与交付文件。", args_schema=_GetWorkflowRunArgs),
            StructuredTool.from_function(diagnose_workflow_run, name="diagnose_workflow_run", description="查看本人发起的运行版本和输入契约，定位失败节点并获取排查建议。", args_schema=_GetWorkflowRunArgs),
            StructuredTool.from_function(cancel_workflow_run, name="cancel_workflow_run", description="取消运行中的工作流。", args_schema=_CancelWorkflowRunArgs),
            StructuredTool.from_function(resume_workflow_run, name="resume_workflow_run", description="恢复失败或中断的工作流运行（安全跳过已提交外部副作用的节点）。", args_schema=_ResumeWorkflowRunArgs),
            StructuredTool.from_function(respond_workflow_human_review, name="respond_workflow_human_review", description="响应等待人工审核或输入的工作流节点（通过、拒绝或跳过）。", args_schema=_RespondWorkflowHumanReviewArgs),
            StructuredTool.from_function(manage_workflow_schedule, name="manage_workflow_schedule", description="创建、查看、暂停、恢复或取消工作流定时触发任务。", args_schema=_ManageScheduleArgs),
            StructuredTool.from_function(extract_workflow_from_conversation, name="extract_workflow_from_conversation", description="从当前对话或分支提炼参数化的工作流蓝图（自动脱敏私有凭证）。", args_schema=_ExtractFromConvArgs),
        )
        allowed = self._names_for_scope(scope)
        return tuple(t for t in all_tools if t.name in allowed)

    def instructions(self, scope: RuntimeScope, record: CapabilityStateRecord) -> str:
        if self._coordinator_only:
            return "仅查询当前范围内工作流及运行状态。创建、修改和运行工作流须通过独立托管会话。"
        if scope.execution_source == "group":
            return (
                "仅操作当前范围的工作流。先 discover_workflows 定位目标，inspect_workflow 读取草稿，"
                "patch_workflow 必须传入其 updated_at 作为 expected_updated_at。版本冲突时重新查看。"
                "新建优先 list_workflow_templates，使用 create_workflow_from_template 或 create_workflow_draft。"
                "修改后 validate_workflow，试运行 test_workflow，必要时查询 get_workflow_run。"
                "用 diagnose_workflow_run 查看本人发起的运行契约与失败节点，排查建议不能当作已证实的原因。"
                "set_schedule 只修改草稿，未启动计划。外部操作、通知、凭据和子工作流需用户在工作流页面确认执行。"
                "人工审批、发布、启停定时计划需用户在工作流页面完成。仅运行已发布版本，"
                "仅控制本会话发起的运行。等待、失败和已启动均不得报告为完成。"
            )
        return WORKFLOW_INSTRUCTIONS

    def pre_discovery_hint(self, scope: RuntimeScope) -> str | None:
        # Strict V4.0 invariant: ZERO default prompt overhead on ordinary chats!
        del scope
        return None
