"""Lazy Dynamic Capability Provider for Role-Managed Agent Sessions.

Allows a Group Agent role to asynchronously create, inspect, instruct, pause,
resume, and cancel one or more independent Agent sessions (reusing Conversation,
Branch, Run, Checkpointer, and Temporal execution) without cramming unrelated
tasks into a single context or polling when idle.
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
    ) -> None:
        self._service = group_service
        self._group_id = group_id
        self._agent_id = agent_id
        self._resolve_context = resolve_context

    def _live_ctx(self, scope: RuntimeScope) -> TenantContext | None:
        try:
            ctx = self._resolve_context(scope.principal_id, scope.tenant_id)
            detail = self._service.get_group_detail(ctx, self._group_id)
            agent = next((a for a in detail["agents"] if a.agent_id == self._agent_id and a.enabled), None)
            if agent is None or detail["group"].archived:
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
                ("inspect_managed_session", "查看指定托管会话的最新状态、控制权、摘要与近期进展"),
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
        resolve_ctx = self._resolve_context
        group_id = self._group_id
        agent_id = self._agent_id

        @tool
        def create_managed_session(
            title: str,
            initial_instruction: str,
            max_runs: int = 12,
            notify_group_on_milestone: bool = True,
            idempotency_key: str | None = None,
        ) -> dict[str, Any]:
            """为独立任务创建新的角色托管会话并在后台异步启动执行。"""
            ctx = resolve_ctx(scope.principal_id, scope.tenant_id)
            try:
                return service.create_managed_session(
                    ctx,
                    group_id,
                    agent_id=agent_id,
                    title=title,
                    initial_instruction=initial_instruction,
                    trigger_source="group_agent",
                    max_runs=max_runs,
                    notify_group_on_milestone=notify_group_on_milestone,
                    idempotency_key=idempotency_key,
                )
            except (AuthorizationError, ResourceNotFoundError, RunConflictError, ValueError) as exc:
                return {"error": str(exc)}

        @tool
        def list_managed_sessions(status_filter: str = "all", scope_filter: str = "mine") -> list[dict[str, Any]]:
            """列出本群组下的托管 Agent 任务会话及状态。status_filter 可选 all / active / completed；scope_filter 可选 mine（仅当前 Bot）/ group（群内全部）。"""
            ctx = resolve_ctx(scope.principal_id, scope.tenant_id)
            filter_aid = None if str(scope_filter).strip().lower() == "group" else agent_id
            items = service.list_managed_sessions(ctx, group_id, agent_id=filter_aid)
            if status_filter == "active":
                items = [i for i in items if i.get("session_status") in {"running", "waiting", "paused"}]
            elif status_filter == "completed":
                items = [i for i in items if i.get("session_status") in {"completed", "idle"}]
            return items

        @tool
        def inspect_managed_session(conversation_id: str) -> dict[str, Any]:
            """查看本群组下指定托管会话的状态、控制权归属、摘要和近期消息。"""
            ctx = resolve_ctx(scope.principal_id, scope.tenant_id)
            try:
                return service.inspect_managed_session(ctx, group_id, conversation_id, expected_agent_id=None)
            except (AuthorizationError, ResourceNotFoundError, RunConflictError, ValueError) as exc:
                return {"error": str(exc)}

        @tool
        def instruct_managed_session(
            conversation_id: str,
            instruction: str,
            mode: str = "auto",
            idempotency_key: str | None = None,
        ) -> dict[str, Any]:
            """向指定托管会话发送指导或启动新一轮执行（用户接管后会被拒绝）。mode 可选 auto / steer / follow_up。"""
            ctx = resolve_ctx(scope.principal_id, scope.tenant_id)
            try:
                return service.instruct_managed_session(
                    ctx,
                    group_id,
                    conversation_id,
                    instruction=instruction,
                    expected_agent_id=agent_id,
                    mode=mode,
                    idempotency_key=idempotency_key,
                    as_agent=True,
                )
            except (AuthorizationError, ResourceNotFoundError, RunConflictError, ValueError) as exc:
                return {"error": str(exc)}

        @tool
        def control_managed_session(conversation_id: str, action: str) -> dict[str, Any]:
            """控制指定托管会话的执行。action 必须为 pause、resume 或 cancel（用户接管后会被拒绝）。"""
            ctx = resolve_ctx(scope.principal_id, scope.tenant_id)
            try:
                return service.control_managed_session(
                    ctx,
                    group_id,
                    conversation_id,
                    action=action,
                    expected_agent_id=agent_id,
                    as_agent=True,
                )
            except (AuthorizationError, ResourceNotFoundError, RunConflictError, ValueError) as exc:
                return {"error": str(exc)}

        return (
            create_managed_session,
            list_managed_sessions,
            inspect_managed_session,
            instruct_managed_session,
            control_managed_session,
        )
