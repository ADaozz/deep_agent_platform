"""Lazy Dynamic Capability Provider for Sprint F4 Group Collaboration.

Strictly follows Dynamic Agent, Static Core, Lazy Capabilities:
- ZERO default Tool Schema or System Prompt bloat on ordinary Q&A (`pre_discovery_hint` returns `None`).
- Only loaded when the Agent operates inside a group collaboration task and discovers delegation/group tools.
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

GROUP_CAPABILITY_ID = "group.collaboration"
GROUP_CAPABILITY_VERSION = "1.0.0"

_GROUP_KEYWORDS = (
    "群组",
    "协作",
    "分工",
    "交接",
    "团队",
    "委派",
    "委托",
    "成员",
    "下一位",
    "依次",
    "开发",
    "审查",
    "规划",
    "主动汇报",
    "表情",
    "回应",
    "点赞",
    "reaction",
    "emoji",
    "group",
    "delegate",
    "collaborate",
    "handoff",
    "review",
    "team",
    "agent member",
)

GROUP_INSTRUCTIONS = (
    "你已按需加载群组协作工具：仅在需要另一位专业成员协作且对方尚未在本轮排队回复时调用 delegate_to_group_agent；"
    "被委派成员的回复会自动发送到群聊，你无需复述对方的全部内容，只需做必要衔接或简短收尾；"
    "可使用 react_to_group_message 对指定消息添加或撤销轻量级表情回应（如 👍、👀、✅、🤔），"
    "对简单确认或无需文字展开的消息优先用表情回应代替刷屏；"
    "执行中的中间进度会由活动面板自动展示，不要频繁调用 post_proactive_group_update 发送过程通知。"
    "禁止泄露任何成员的个人私有数据。"
)


class GroupCapabilityProvider:
    capability_id = GROUP_CAPABILITY_ID
    capability_version = GROUP_CAPABILITY_VERSION
    tool_names = (
        "list_group_agents",
        "delegate_to_group_agent",
        "post_proactive_group_update",
        "react_to_group_message",
    )

    def __init__(
        self,
        *,
        group_service: Any,
        group_id: str,
        current_agent_id: str | None,
        parent_task_id: str | None,
        resolve_context: Callable[[str, str], TenantContext],
    ) -> None:
        self._service = group_service
        self._group_id = group_id
        self._current_agent_id = current_agent_id
        self._parent_task_id = parent_task_id
        self._resolve_context = resolve_context

    def _live_ctx(self, scope: RuntimeScope) -> TenantContext | None:
        try:
            ctx = self._resolve_context(scope.principal_id, scope.tenant_id)
            self._service.get_group_detail(ctx, self._group_id)
        except (AuthenticationError, AuthorizationError, ResourceNotFoundError):
            return None
        return ctx

    def pre_discovery_hint(self, scope: RuntimeScope) -> str | None:
        del scope
        # NEVER inject group hints into default prompt!
        return None

    def describe(self, scope: RuntimeScope) -> ToolCapabilityManifest | None:
        if self._live_ctx(scope) is None:
            return None
        return ToolCapabilityManifest(
            capability_id=self.capability_id,
            capability_version=self.capability_version,
            kind=CapabilityKind.TOOL,
            title="群组多 Agent 协作",
            description="查看当前群组内的持久化 Agent 成员、在受控深度预算内委派子任务或发布主动进展汇报。",
            tool_summaries=(
                ("list_group_agents", "列出当前群组启用的持久化 Agent 成员及其职责"),
                ("delegate_to_group_agent", "在受控轮数与委派深度预算内将子任务委派给群组内另一位 Agent"),
                ("post_proactive_group_update", "仅在后台长任务完成或出现关键结果变化时向群组发送简洁结果汇报（中间进度由活动面板展示）"),
                ("react_to_group_message", "对群组中指定消息添加或撤销轻量级表情回应（不触发新对话轮次）"),
            ),
            discovery_keywords=_GROUP_KEYWORDS,
            scope_summary=f"群组 {self._group_id} 授权协作范围",
            authorized_scope={"group_id": self._group_id, "agent_id": self._current_agent_id},
            requires_approval=False,
        )

    def authorize(
        self,
        scope: RuntimeScope,
        record: CapabilityStateRecord | None = None,
    ) -> tuple[bool, dict[str, Any] | None, str | None]:
        del record
        if self._live_ctx(scope) is None:
            return False, None, "当前用户已失去该群组访问权限。"
        return True, {"group_id": self._group_id, "agent_id": self._current_agent_id}, None

    def remaining_budget(self, scope: RuntimeScope) -> int | None:
        del scope
        return 6

    def instructions(self, scope: RuntimeScope, record: CapabilityStateRecord) -> str | None:
        del scope, record
        return GROUP_INSTRUCTIONS

    def build_tools(self, scope: RuntimeScope, record: CapabilityStateRecord) -> Sequence[BaseTool]:
        del record
        if self._live_ctx(scope) is None:
            return ()
        service = self._service
        resolve_ctx = self._resolve_context
        group_id = self._group_id
        current_agent_id = self._current_agent_id
        parent_task_id = self._parent_task_id

        @tool
        def list_group_agents() -> list[dict[str, Any]]:
            """列出当前群组内所有启用的持久化 Agent 成员及其职责。"""
            ctx = resolve_ctx(scope.principal_id, scope.tenant_id)
            detail = service.get_group_detail(ctx, group_id)
            return [
                {
                    "agent_id": a.agent_id,
                    "name": a.name,
                    "role_description": a.role_description,
                    "is_default": a.is_default,
                }
                for a in detail["agents"]
                if a.enabled and a.agent_id != current_agent_id
            ]

        @tool
        def delegate_to_group_agent(target_agent_id: str, instruction: str) -> dict[str, Any]:
            """在群组受控轮数与委派深度预算内，将明确子任务委派给群组内的另一个持久化 Agent。"""
            ctx = resolve_ctx(scope.principal_id, scope.tenant_id)
            try:
                return service.delegate_to_agent(
                    ctx,
                    group_id,
                    target_agent_id=target_agent_id,
                    instruction=instruction,
                    parent_task_id=parent_task_id,
                )
            except (AuthorizationError, ResourceNotFoundError, RunConflictError) as exc:
                return {"error": str(exc)}

        @tool
        def post_proactive_group_update(content: str) -> dict[str, Any]:
            """在任务完成、发现关键变化或需要成员关注时，向群组发送简洁主动汇报。"""
            ctx = resolve_ctx(scope.principal_id, scope.tenant_id)
            if not current_agent_id:
                return {"error": "Current run has no group agent identity"}
            return service.post_proactive_update(ctx, group_id, agent_id=current_agent_id, content=content)

        @tool
        def react_to_group_message(node_id: str, emoji: str, action: str = "add") -> dict[str, Any]:
            """对群组内指定消息（node_id）添加或撤销轻量级表情回应（如 👍、👎、❤️、👀、✅、🤔）。action 为 add 或 remove。"""
            ctx = resolve_ctx(scope.principal_id, scope.tenant_id)
            if not current_agent_id:
                return {"error": "Current run has no group agent identity"}
            try:
                return service.set_agent_reaction(
                    ctx,
                    group_id,
                    agent_id=current_agent_id,
                    node_id=node_id,
                    emoji=emoji,
                    action="remove" if str(action).strip().lower() == "remove" else "add",
                )
            except (AuthorizationError, ResourceNotFoundError, ValueError) as exc:
                return {"error": str(exc)}

        return (list_group_agents, delegate_to_group_agent, post_proactive_group_update, react_to_group_message)
