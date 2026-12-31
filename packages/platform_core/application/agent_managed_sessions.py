"""Bind execution-session scheduling and control tools to a live group coordinator.

The coordinator receives scoped identifiers and status. Instructions, results and
private messages remain in the Conversation, Branch and Run of the execution session.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.tools import BaseTool, tool

from packages.contracts.capabilities import (
    CapabilityKind,
    CapabilityStateRecord,
    ToolCapabilityManifest,
)
from packages.contracts.runtime import RuntimeScope
from packages.platform_core.domain.conversations import RunConflictError
from packages.platform_core.domain.group_execution import ExpectedOutput
from packages.platform_core.domain.identity import AuthenticationError, AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext

MANAGED_SESSION_CAPABILITY_ID = "group.managed_sessions"
MANAGED_SESSION_CAPABILITY_VERSION = "1.0.0"

_MANAGED_SESSION_KEYWORDS = (
    "托管会话",
    "独立会话",
    "后台任务",
    "并行任务",
    "异步执行",
    "会话管理",
    "长任务",
    "任务会话",
    "暂停任务",
    "恢复任务",
    "取消任务",
    "跟进任务",
    "指示会话",
    "managed session",
    "background session",
    "independent session",
    "async task",
    "parallel task",
    "session",
    "steer",
    "pause",
    "resume",
)

MANAGED_SESSION_INSTRUCTIONS = (
    "你已按需加载角色托管会话管理工具：当遇到独立、耗时长或需并行推进的任务时，"
    "可使用 create_managed_session 为每项任务创建独立会话并在后台异步执行，避免把不同任务混入同一个上下文。"
    "不要在无任务时轮询或空转；用户若已接管会话（control_owner=user），禁止再通过工具驱动该会话。"
    "在群聊中只需简洁汇报任务已启动、关键成果或阻塞事项，中间执行细节会展示在活动面板与托管会话详情中。"
)


class ManagedSessionCapabilityProvider:
    capability_id = MANAGED_SESSION_CAPABILITY_ID
    capability_version = MANAGED_SESSION_CAPABILITY_VERSION
    tool_names = (
        "create_managed_session",
        "list_managed_sessions",
        "inspect_managed_session",
        "instruct_managed_session",
        "control_managed_session",
    )

    def __init__(
        self,
        *,
        group_service: Any,
        group_id: str,
        agent_id: str,
        resolve_context: Callable[[str, str], TenantContext],
        parent_task_id: str | None = None,
    ) -> None:
        self._parent_task_id = parent_task_id
        self._service = group_service
        self._group_id = group_id
        self._agent_id = agent_id
        self._resolve_context = resolve_context

    def _live_ctx(self, scope: RuntimeScope) -> TenantContext | None:
        if not scope.is_coordinator or scope.agent_id != self._agent_id:
            return None
        try:
            ctx = self._resolve_context(scope.principal_id, scope.tenant_id)
            detail = self._service.get_group_detail(ctx, self._group_id)
            agent = next((a for a in detail["agents"] if a.agent_id == self._agent_id and a.enabled), None)
            group = detail["group"]
            if (agent is None or group.archived or group.group_id != self._group_id
                    or group.conversation_id != scope.conversation_id or group.workspace_id != scope.workspace_id
                    or group.project_id != scope.project_id or ctx.principal_id != scope.principal_id
                    or ctx.tenant_id != scope.tenant_id):
                return None
        except (AuthenticationError, AuthorizationError, ResourceNotFoundError):
            return None
        return ctx

    def pre_discovery_hint(self, scope: RuntimeScope) -> str | None:
        del scope
        return None

    def describe(self, scope: RuntimeScope) -> ToolCapabilityManifest | None:
        if self._live_ctx(scope) is None:
            return None
        return ToolCapabilityManifest(
            capability_id=self.capability_id,
            capability_version=self.capability_version,
            kind=CapabilityKind.TOOL,
            title="角色托管会话管理",
            description="为不同独立任务创建、查询、指导、暂停、恢复和取消由当前角色异步托管的 Agent 会话。",
            tool_summaries=(
                ("create_managed_session", "创建一个新的独立托管会话并在后台异步启动执行"),
                ("list_managed_sessions", "列出当前角色在本群组下托管的所有独立会话及状态"),
                ("inspect_managed_session", "查看指定执行会话的状态和当前控制版本"),
                ("instruct_managed_session", "向指定托管会话发送补充指导、纠偏指令或启动新一轮执行"),
                ("control_managed_session", "暂停、恢复或取消指定托管会话的当前执行"),
            ),
            discovery_keywords=_MANAGED_SESSION_KEYWORDS,
            scope_summary=f"群组 {self._group_id} / 角色 {self._agent_id} 托管会话范围",
            authorized_scope={"group_id": self._group_id, "agent_id": self._agent_id},
            requires_approval=False,
        )

    def authorize(
        self,
        scope: RuntimeScope,
        record: CapabilityStateRecord | None = None,
    ) -> tuple[bool, dict[str, Any] | None, str | None]:
        del record
        if self._live_ctx(scope) is None:
            return False, None, "当前角色或群组访问权限已失效。"
        return True, {"group_id": self._group_id, "agent_id": self._agent_id}, None

    def remaining_budget(self, scope: RuntimeScope) -> int | None:
        del scope
        return 10

    def instructions(self, scope: RuntimeScope, record: CapabilityStateRecord) -> str | None:
        del scope, record
        return MANAGED_SESSION_INSTRUCTIONS

    def build_tools(self, scope: RuntimeScope, record: CapabilityStateRecord) -> Sequence[BaseTool]:
        del record
        if self._live_ctx(scope) is None:
            return ()
        service = self._service
        group_id = self._group_id
        agent_id = self._agent_id
        parent = self._parent_task_id

        def authorized() -> TenantContext:
            ctx = self._live_ctx(scope)
            if ctx is None or ctx.tenant_id != scope.tenant_id or ctx.principal_id != scope.principal_id:
                raise AuthorizationError("群聊授权已失效")
            return ctx

        def metadata(item: dict[str, Any]) -> dict[str, Any]:
            fields = (
                "task_id", "parent_task_id", "assignment_id", "conversation_id", "branch_id", "run_id",
                "session_status", "status", "control_version", "control_owner", "latest_run_id",
                "latest_run_status", "manager_agent_id", "coordinator_agent_id", "source_message_id",
                "agent_name", "updated_at", "action",
            )
            return {key: item[key] for key in fields if key in item}

        @tool
        def create_managed_session(
            title: str,
            initial_instruction: str,
            executor_agent_id: str | None = None,
            required_connector_id: str | None = None,
            depends_on_task_ids: list[str] | None = None,
            max_runs: int = 12,
            draft_only: bool = False,
            expected_output: ExpectedOutput = "resource",
            idempotency_key: str | None = None,
        ) -> dict[str, Any]:
            """派发独立执行会话。可指定执行角色和本轮已派发的前置 task_id。独立任务可并行。任务依赖连接器时指定 required_connector_id。expected_output 指定实际产物类型。纯分析选 analysis，文字不能证明资源已创建。只做草稿时传 draft_only=true。受理后结束本轮。"""
            if not parent or not initial_instruction.strip():
                return {"error": "缺少来源任务或执行指令"}
            try:
                return metadata(service.dispatch_execution(
                    authorized(), group_id, parent_task_id=parent, coordinator_agent_id=agent_id,
                    executor_agent_id=executor_agent_id or agent_id, title=title, required_connector_id=required_connector_id,
                    initial_instruction=initial_instruction, depends_on_task_ids=depends_on_task_ids or (),
                    max_runs=max_runs, idempotency_key=idempotency_key, expected_output=expected_output, draft_only=draft_only,
                ))
            except (AuthorizationError, ResourceNotFoundError, RunConflictError, ValueError):
                return {"error": "派发未获受理，请检查角色、任务依赖与授权。"}

        @tool
        def list_managed_sessions(status_filter: str = "all") -> list[dict[str, Any]]:
            """查询当前发起人由本角色统筹的会话状态。可按 active 或 completed 筛选。"""
            try:
                items = service.list_managed_sessions(authorized(), group_id, coordinator_agent_id=agent_id)
            except (AuthorizationError, ResourceNotFoundError):
                return []
            statuses = {"active": {"running", "waiting", "paused", "queued", "idle"}, "completed": {"completed"}}
            return [metadata(i) for i in items
                    if status_filter == "all" or i.get("session_status") in statuses.get(status_filter, set())]

        @tool
        def inspect_managed_session(conversation_id: str) -> dict[str, Any]:
            """查看执行会话状态和控制版本，不读取执行正文。"""
            try:
                return metadata(service.inspect_managed_session(
                    authorized(), group_id, conversation_id, expected_agent_id=agent_id, include_messages=False,
                ))
            except (AuthorizationError, ResourceNotFoundError, RunConflictError, ValueError):
                return {"error": "会话不可用"}

        @tool
        def instruct_managed_session(
            conversation_id: str, instruction: str, expected_version: int, expected_run_id: str | None, mode: str = "auto",
            idempotency_key: str | None = None, expected_output: ExpectedOutput = "resource", draft_only: bool = False,
        ) -> dict[str, Any]:
            """按当前 control_version 和 latest_run_id 向原会话补充要求。执行中可 steer，结束后在同一会话开启下一轮。用户要求只保留草稿时传 draft_only=true，收紧当前任务约束。"""
            if not parent:
                return {"error": "缺少来源任务"}
            try:
                return metadata(service.instruct_managed_session(
                    authorized(), group_id, conversation_id, instruction=instruction, expected_agent_id=agent_id,
                    mode=mode, idempotency_key=idempotency_key, as_agent=True, expected_version=expected_version,
                    parent_task_id=parent, expected_output=expected_output, expected_run_id=expected_run_id, draft_only=draft_only,
                ))
            except (AuthorizationError, ResourceNotFoundError, RunConflictError, ValueError):
                return {"error": "会话或控制版本已变化，请重新查看状态。"}

        @tool
        def control_managed_session(
            conversation_id: str, action: str, expected_version: int, expected_run_id: str | None,
            expected_task_id: str | None = None, idempotency_key: str | None = None,
        ) -> dict[str, Any]:
            """按当前 control_version 和 latest_run_id 执行 pause、resume、cancel。取消尚未运行的排队任务必须传 expected_task_id。"""
            if not parent:
                return {"error": "缺少来源任务"}
            try:
                return metadata(service.control_managed_session(
                    authorized(), group_id, conversation_id, action=action, expected_agent_id=agent_id,
                    as_agent=True, expected_version=expected_version, parent_task_id=parent,
                    expected_run_id=expected_run_id, expected_task_id=expected_task_id, idempotency_key=idempotency_key,
                ))
            except (AuthorizationError, ResourceNotFoundError, RunConflictError, ValueError):
                return {"error": "会话或控制版本已变化，请重新查看状态。"}

        return (
            create_managed_session, list_managed_sessions, inspect_managed_session,
            instruct_managed_session, control_managed_session,
        )
