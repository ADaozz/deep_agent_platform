"""The coordinator can discover execution roles in its own group."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from langchain_core.tools import BaseTool, tool

from packages.contracts.runtime import RuntimeScope
from packages.platform_core.domain.groups import GroupAgentRecord
from packages.platform_core.domain.identity import AuthorizationError


def group_roster_tool(
    scope: RuntimeScope, group_id: str, roster: Callable[[], Sequence[GroupAgentRecord]],
) -> BaseTool:
    if not scope.is_coordinator or not scope.agent_id:
        raise AuthorizationError("Group coordinator required")

    @tool
    def list_group_agents() -> list[dict[str, Any]]:
        """列出本群其他可用的执行角色及其职责，供派发独立执行会话时选择。"""
        return [
            {
                "agent_id": agent.agent_id,
                "name": agent.name,
                "role_description": agent.role_description,
                "is_default": agent.is_default,
            }
            for agent in roster()
            if agent.enabled and agent.tenant_id == scope.tenant_id and agent.group_id == group_id
            and agent.agent_id != scope.agent_id
        ]

    return list_group_agents


@dataclass(frozen=True)
class CoordinatorReceipt:
    """References from a bound operation. Model arguments and response text are never copied."""

    name: str
    ok: bool
    resources: tuple[dict[str, str], ...] = ()

    @classmethod
    def from_result(cls, name: str, result: Any) -> CoordinatorReceipt:
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except ValueError:
                return cls(name, False)
        if not isinstance(result, (dict, list)) or (
            isinstance(result, dict) and ("error" in result or result.get("status") == "error")
        ):
            return cls(name, False)

        refs = []
        if isinstance(result, dict):
            rows = {
                "query_attention_inbox": "items",
                "query_group_resources": "knowledge_spaces",
                "discover_workflows": "workflows",
                "list_workflow_runs": "runs",
            }.get(name)
            result = result.get(rows, []) if rows else [result]
        if not isinstance(result, list):
            return cls(name, False)

        for row in result[:20]:
            if not isinstance(row, dict):
                continue
            if name == "discover_platform_capabilities":
                # Broad discovery is for planning, not a request to print a settings menu.
                if len(result) > 3 or row.get("mode") != "manual":
                    continue
                target = {"type": "manual_action", "id": row.get("id")}
            elif name in {"list_workflow_runs", "get_workflow_run"}:
                target = {"type": "workflow_run", "id": row.get("workflow_run_id"), "workflow_id": row.get("workflow_id")}
            elif name == "discover_workflows":
                target = {"type": "workflow", "id": row.get("workflow_id")}
            elif name == "query_attention_inbox":
                target = {"type": "attention", "id": row.get("id")}
            elif name == "query_group_resources":
                target = {"type": "knowledge_space", "id": row.get("space_id")}
            elif name in {
                "create_managed_session", "inspect_managed_session", "list_managed_sessions",
                "instruct_managed_session", "control_managed_session",
            }:
                target = {"type": "conversation", "id": row.get("conversation_id")}
                for key in ("branch_id", "task_id"):
                    if row.get(key):
                        target[key] = row[key]
            else:
                continue
            if all(isinstance(value, str) and 0 < len(value) <= 128 for value in target.values()):
                refs.append(target)
        return cls(name, True, tuple(refs))


def coordinator_summary(receipts: Sequence[CoordinatorReceipt]) -> str:
    latest = receipts[-1]
    if not latest.ok:
        return "请求未完成，请检查资源和权限。"
    if latest.name == "discover_platform_capabilities" and latest.resources:
        return "此操作需要你在平台中确认。"
    if latest.name == "create_managed_session":
        return "未能确认任务是否已受理。"
    if latest.name == "instruct_managed_session":
        return "已提交补充要求。"
    if latest.name == "control_managed_session":
        return "已提交会话控制请求。"
    if latest.name in {"inspect_managed_session", "list_managed_sessions"}:
        return "已查询执行会话状态。"
    if latest.name in {"get_workflow_run", "list_workflow_runs", "discover_workflows"}:
        return "已查询工作流状态。"
    if latest.name == "query_attention_inbox":
        return "已查询待处理事项。"
    return "已查询群组可用资源。"
