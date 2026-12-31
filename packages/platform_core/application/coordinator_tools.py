"""Only the group turn can bind coordinator operations to a live run."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from weakref import ref

from langchain_core.tools import BaseTool

from packages.contracts.runtime import RuntimeScope
from packages.platform_core.application.agent_groups import CoordinatorReceipt
from packages.platform_core.domain.scope import matches_policy_pattern

COORDINATOR_TOOL_NAMES = frozenset(
    {
        "discover_platform_capabilities",
        "query_group_resources",
        "query_attention_inbox",
        "discover_workflows",
        "list_workflow_runs",
        "get_workflow_run",
        "list_group_agents",
        "create_managed_session",
        "list_managed_sessions",
        "inspect_managed_session",
        "instruct_managed_session",
        "control_managed_session",
    }
)


def coordinator_allows(scope: RuntimeScope, name: str) -> bool:
    return (
        scope.is_coordinator
        and name in COORDINATOR_TOOL_NAMES
        and not matches_policy_pattern(name, scope.blocked_tool_patterns)
    )


class CoordinatorTool(BaseTool):
    """An operation bound to one exact tool instance and one execution scope."""

    _scope: RuntimeScope
    _instance: ref
    _target: BaseTool
    _authorize: Callable[[str], None]
    _on_result: Callable[[CoordinatorReceipt], None] | None

    def __init__(
        self, scope: RuntimeScope, target: BaseTool, authorize: Callable[[str], None],
        *, on_result: Callable[[CoordinatorReceipt], None] | None = None,
    ):
        if not coordinator_allows(scope, target.name):
            raise PermissionError("Operation unavailable to coordinator")

        def invalid_arguments(_error):
            if on_result:
                on_result(CoordinatorReceipt(target.name, False))
            return "参数无效"

        super().__init__(
            name=target.name,
            description=target.description,
            args_schema=target.args_schema,
            handle_validation_error=invalid_arguments,
        )
        self._scope = scope
        self._instance = ref(self)
        self._target = target
        self._authorize = authorize
        self._on_result = on_result

    def bound_to(self, scope: RuntimeScope) -> bool:
        return (
            self._scope is scope
            and self._instance() is self
            and self.name == self._target.name
            and coordinator_allows(scope, self.name)
        )

    def _run(self, **kwargs: Any) -> Any:
        unavailable = {"error": "资源不可用"}
        if not self.bound_to(self._scope):
            return unavailable
        try:
            self._authorize(self.name)
            result = self._target.invoke(kwargs)
        except Exception:  # noqa: BLE001 - errors from providers may contain private data
            result = unavailable
        if self._on_result:
            self._on_result(CoordinatorReceipt.from_result(self.name, result))
        return unavailable if isinstance(result, dict) and "error" in result else result
