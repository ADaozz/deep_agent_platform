"""Isolated group coordination, with no native, plug-in or workspace execution."""

from __future__ import annotations

from collections.abc import Sequence
from threading import Event

from agent.runtime.contracts import RunResult
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.tools import BaseTool

from packages.contracts.runtime import ExecutionLease, PlatformRunStatus, RunEventSink, RuntimeScope
from packages.platform_core.application.coordinator_tools import CoordinatorTool
from packages.platform_core.application.run_events import private_execution_text
from packages.runtime_adapter.event_projector import PresentationProjector, map_run_result_status


class _CoordinatorGuard(AgentMiddleware):
    """Reject the entire batch before dispatch, then recheck each concrete operation."""

    def __init__(self, scope: RuntimeScope, tools: dict[str, CoordinatorTool], lease: ExecutionLease):
        self.scope = scope
        self.operations = tools
        self.lease = lease
        self.cancelled = Event()
        self.remaining_calls = 12
        self.remaining_steps = 8
        self.remaining_tokens = scope.token_budget

    def _require_active(self) -> None:
        if self.cancelled.is_set() or not self.lease.heartbeat():
            self.cancelled.set()
            raise InterruptedError

    def before_model(self, state, runtime):
        self._require_active()
        if self.remaining_steps <= 0:
            raise PermissionError
        self.remaining_steps -= 1

    def after_model(self, state, runtime):
        self._require_active()
        message = state["messages"][-1]
        if not isinstance(message, AIMessage) or message.invalid_tool_calls:
            raise PermissionError
        if self.remaining_tokens is not None:
            tokens = (message.usage_metadata or {}).get("total_tokens", 0)
            if tokens <= 0:
                tokens = count_tokens_approximately(state["messages"], tools=list(self.operations.values()))
            self.remaining_tokens -= tokens
            if self.remaining_tokens < 0 or (not self.remaining_tokens and message.tool_calls):
                raise PermissionError
        self.remaining_calls -= len(message.tool_calls)
        if self.remaining_calls < 0 or any(call["name"] not in self.operations for call in message.tool_calls):
            raise PermissionError

    def wrap_tool_call(self, request, handler):
        self._require_active()
        operation = self.operations.get(request.tool_call["name"])
        if operation is None or request.tool is not operation or not operation.bound_to(self.scope):
            raise PermissionError
        return handler(request)


class CoordinatorRunner:
    """GroupService supplies the visible transcript. Never replay another turn's private tool results."""

    def __init__(
        self,
        *,
        scope: RuntimeScope,
        model: BaseChatModel,
        tools: Sequence[BaseTool],
        instructions: str | None,
        lease: ExecutionLease,
        event_sink: RunEventSink | None,
    ):
        self.scope = scope
        self.lease = lease
        self.status = PlatformRunStatus.PREPARING
        self.policy_denied = False
        self._projector = PresentationProjector(scope=scope, sink=event_sink)
        operations = {t.name: t for t in tools if type(t) is CoordinatorTool and t.bound_to(scope)}
        self._guard = _CoordinatorGuard(scope, operations, lease)
        self._graph = create_agent(
            model=model,
            tools=list(operations.values()),
            system_prompt=instructions or None,
            middleware=[self._guard],
        )

    def invoke(self, text: str) -> RunResult:
        if self.status != PlatformRunStatus.PREPARING:
            raise RuntimeError("Coordinator turns are single use")
        self.status = PlatformRunStatus.RUNNING
        self._projector.emit_state(self.status)
        try:
            state = self._graph.invoke({"messages": [HumanMessage(content=text)]}, config={"max_concurrency": 1})
            reply = state["messages"][-1]
            result = RunResult(status="completed", output=private_execution_text(reply.text))
        except PermissionError:
            self.policy_denied = True
            result = RunResult(status="failed")
        except Exception:  # noqa: BLE001 - never project model or tool exceptions to the group
            result = RunResult(status="failed")
        if self._guard.cancelled.is_set():
            result = RunResult(status="cancelled")
        self.status = map_run_result_status(result.status)
        self._projector.on_run_result(result)
        return result

    def request_cancel(self) -> None:
        self._guard.cancelled.set()

    def close(self) -> None:
        self._guard.cancelled.set()
        self.lease.release()
