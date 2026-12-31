"""Bound one managed run across model turns, parallel tools and checkpoint resumes."""

from __future__ import annotations

from typing import Annotated, NotRequired, TypedDict

from agent.tools.catalog import ROOT_TASK_TOOLS
from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain.agents.middleware.types import ExtendedModelResponse, PrivateStateAttr
from langchain_core.messages import AIMessage
from langchain_core.messages.utils import count_tokens_approximately
from langgraph.types import Command

from packages.contracts.runtime import SESSION_BUDGET_EXHAUSTED, ExecutionCheck, ExecutionLease, RuntimeScope
from packages.platform_core.domain.scope import matches_policy_pattern

# Child runs would receive independent budgets and could outlive the initiating grant.
EXECUTOR_FORBIDDEN_TOOLS = ROOT_TASK_TOOLS | {
    "task",
    "delegate_to_group_agent",
    "create_managed_session",
    "instruct_managed_session",
    "control_managed_session",
    "post_proactive_group_update",
    "react_to_group_message",
}


class _Usage(TypedDict):
    run_id: str
    steps: int
    actions: int
    tokens: int


class _ExecutionState(AgentState):
    _execution_usage: Annotated[NotRequired[_Usage], PrivateStateAttr]


class SessionExecutionGuard(AgentMiddleware):
    state_schema = _ExecutionState

    def __init__(self, scope: RuntimeScope, lease: ExecutionLease, require_active: ExecutionCheck | None):
        self.scope = scope
        self.lease = lease
        self.require_active = require_active

    def _check(self, name: str | None) -> int:
        if name is not None and (
            name in EXECUTOR_FORBIDDEN_TOOLS or matches_policy_pattern(name, self.scope.blocked_tool_patterns)
        ):
            raise PermissionError("Tool unavailable to session executor")
        if not self.lease.heartbeat():
            raise PermissionError("Session executor lease expired")
        live_limit = self.require_active(name) if self.require_active is not None else None
        ceiling = self.scope.token_budget if self.scope.token_budget is not None else 60_000
        return ceiling if live_limit is None else min(ceiling, live_limit)

    def wrap_model_call(self, request, handler):
        limit = self._check(None)
        usage = request.state.get("_execution_usage")
        if usage is None or usage["run_id"] != self.scope.run_id:
            usage = _Usage(run_id=self.scope.run_id, steps=0, actions=0, tokens=0)
        remaining = limit - usage["tokens"]
        if usage["steps"] >= 32 or remaining <= 0:
            raise PermissionError(SESSION_BUDGET_EXHAUSTED)

        settings = dict(request.model_settings)
        configured = settings.get("max_tokens") or getattr(request.model, "max_tokens", None)
        settings["max_tokens"] = min(remaining, configured) if configured else remaining
        response = handler(request.override(model_settings=settings))
        remaining = self._check(None) - usage["tokens"]
        message = response.result[-1]
        if not isinstance(message, AIMessage) or message.invalid_tool_calls:
            raise PermissionError("Invalid session executor response")
        tokens = (message.usage_metadata or {}).get("total_tokens", 0)
        if tokens <= 0:
            messages = [request.system_message] if request.system_message else []
            tokens = count_tokens_approximately([*messages, *request.messages, message], tools=request.tools)
        actions = usage["actions"] + len(message.tool_calls)
        if tokens > remaining or actions > 64 or (tokens == remaining and message.tool_calls):
            raise PermissionError(SESSION_BUDGET_EXHAUSTED)

        # Preflight all names before any sibling or native merged edit can commit.
        for name in dict.fromkeys(call["name"] for call in message.tool_calls):
            self._check(name)
        updated = _Usage(
            run_id=self.scope.run_id,
            steps=usage["steps"] + 1,
            actions=actions,
            tokens=usage["tokens"] + tokens,
        )
        return ExtendedModelResponse(model_response=response, command=Command(update={"_execution_usage": updated}))

    def wrap_tool_call(self, request, handler):
        self._check(request.tool_call["name"])
        return handler(request)
