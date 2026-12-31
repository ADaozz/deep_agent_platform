"""Server-owned delegation identity, resource ceilings and execution state."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import NAMESPACE_URL, uuid5

from packages.platform_core.domain.conversations import Branch, Conversation, RunConflictError, RunRecord
from packages.platform_core.domain.groups import GroupRecord, GroupTaskRecord
from packages.platform_core.domain.tenancy import TenantContext

ExpectedOutput = Literal["resource", "analysis", "workflow", "workflow_run", "file", "knowledge_space", "project", "group"]
MAX_ASSIGNMENTS = 12
TERMINAL = frozenset({"COMPLETED", "FAILED", "CANCELLED"})


class DispatchDeferred(RunConflictError):
    """The durable assignment is waiting for a slot or a prerequisite."""


@dataclass(frozen=True)
class Assignment:
    task: GroupTaskRecord
    conversation: Conversation
    branch: Branch
    reuse: bool = False
    expected_run_id: str | None = None


def reference_id(prefix: str, *parts: str) -> str:
    return f"{prefix}_{uuid5(NAMESPACE_URL, repr((prefix, *parts))).hex[:24]}"


def assignment_budget(group: GroupRecord, parent: GroupTaskRecord, task: GroupTaskRecord) -> int:
    """Hold capacity for every possible sibling until the coordinator closes its plan."""
    count = parent.payload["assignment_count"] if parent.status == "COMPLETED" else MAX_ASSIGNMENTS
    plan = min(parent.payload["plan_budget"], group.token_budget)
    return min(task.payload["token_ceiling"], plan // count)


def check_plan(
    group: GroupRecord, parent: GroupTaskRecord, children: Sequence[GroupTaskRecord], task: GroupTaskRecord,
) -> None:
    if not parent.is_coordinator() or parent.status != "RUNNING" or task.payload.get("kind") != "execution":
        raise RunConflictError("Only an active coordinator turn can dispatch")
    if task.delegation_depth > group.max_delegation_depth or task.round_count > group.max_collab_rounds:
        raise RunConflictError("Group delegation limit exceeded")
    if len(children) >= min(MAX_ASSIGNMENTS, max(1, group.max_collab_rounds * group.max_concurrency)):
        raise RunConflictError("Group task budget exceeded")
    if sum(c.payload["token_budget"] for c in children) + task.payload["token_budget"] > group.token_budget:
        raise RunConflictError("Group token budget exceeded")
    deps = set(task.payload["depends_on"])
    if not deps <= {c.task_id for c in children}:
        raise RunConflictError("Dependencies must be earlier assignments of this turn")
    if any(c.status in {"FAILED", "CANCELLED"} and c.task_id in deps for c in children):
        raise RunConflictError("Dependency unavailable")


class ExecutionRepository(Protocol):
    def reserve(self, ctx: TenantContext, group: GroupRecord, assignment: Assignment) -> GroupTaskRecord: ...
    def launch(self, ctx: TenantContext, task: GroupTaskRecord, run: RunRecord) -> RunRecord: ...
    def children(self, ctx: TenantContext, group_id: str, root: str) -> list[GroupTaskRecord]: ...
    def request_external_stop(
        self, ctx: TenantContext, task: GroupTaskRecord, version: int, command_id: str,
    ) -> bool: ...
    def begin_operation(self, ctx: TenantContext, run_id: str) -> bool: ...
    def remember(self, ctx: TenantContext, run_id: str, key: str, resource: dict) -> None: ...
    def for_run(self, ctx: TenantContext, run_id: str) -> GroupTaskRecord | None: ...
    def pending(self, ctx: TenantContext) -> list[GroupTaskRecord]: ...
    def session_heads(self, ctx: TenantContext, ids: Sequence[str]) -> dict[str, dict]: ...
    def outcome(self, ctx: TenantContext, run_id: str, code: str) -> None: ...
    def settle(
        self, ctx: TenantContext, task: GroupTaskRecord, status: str, result: dict, *, valid_output: bool,
        expected_version: int | None = None,
    ) -> bool: ...
