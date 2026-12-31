"""Fence commands to the current controller and the specific displayed execution attempt."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from packages.platform_core.application.audit import audit
from packages.platform_core.domain.audit import AuditOutcome
from packages.platform_core.domain.conversations import Conversation, RunConflictError
from packages.platform_core.domain.group_execution import reference_id
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext

if TYPE_CHECKING:
    from packages.platform_core.application.group_service import GroupService


class SessionControl:
    def __init__(self, groups: GroupService):
        self.groups = groups

    def position(self, ctx: TenantContext, conversation_id: str) -> dict[str, Any]:
        head = self.groups.execution_store.session_heads(ctx, [conversation_id]).get(conversation_id)
        if not head:
            raise ResourceNotFoundError("Execution session unavailable")
        return head

    def authorize(
        self, ctx: TenantContext, group_id: str, conversation_id: str, *, as_agent: bool,
        expected_agent_id: str | None, expected_version: int | None, parent_task_id: str | None,
        expected_run_id: str | None, cancel_task_id: str | None = None,
    ):
        try:
            group, _ = self.groups.require_group_member(ctx, group_id)
            conv, _ = self.groups._agent_runs.get_conversation(ctx, conversation_id)
            if conv.manager_kind != "group_agent" or conv.manager_group_id != group_id:
                raise ResourceNotFoundError("Execution session unavailable")
            if group.archived or conv.status != "active":
                raise RunConflictError("Archived execution")
            if expected_version != conv.control_version:
                raise RunConflictError("Session control state changed concurrently")
            if as_agent:
                if conv.control_owner != "agent":
                    raise RunConflictError("该会话已由用户接管")
                if (not self.groups.executions or not parent_task_id or not expected_agent_id
                    or conv.execution_policy.get("coordinator_agent_id") != expected_agent_id
                    or ctx.principal_id != conv.owner_principal_id):
                    raise AuthorizationError("Invalid coordinator")
                origin = self.groups.executions.require_origin(ctx, group, parent_task_id, expected_agent_id)
                if origin.status != "RUNNING":
                    raise RunConflictError("Coordinator turn ended")
            elif ctx.principal_id != (conv.control_principal_id or conv.owner_principal_id):
                raise AuthorizationError("Not the session controller")
            head = self.position(ctx, conversation_id)
            # An unstarted cancellation exposes the preceding run again. Only the
            # matching receipt in cancel_queued can acknowledge this specific replay.
            replay = (expected_run_id is None and cancel_task_id and cancel_task_id == head["task_id"]
                      and head["execution_status"] == "CANCELLED" and head["assignment_run_id"] is None)
            if head["latest_run_id"] != expected_run_id and not replay:
                raise RunConflictError("Session run changed concurrently")
            latest = self.groups._agent_runs.get_run(ctx, expected_run_id) if expected_run_id else None
            return conv, latest, head
        except (AuthorizationError, ResourceNotFoundError, RunConflictError):
            audit(self.groups._audits, ctx, "execution.control", "conversation", conversation_id, outcome=AuditOutcome.DENY)
            raise

    def cancel_queued(self, ctx: TenantContext, conv: Conversation, head: dict, key: str) -> None:
        task = self.groups._repo.get_task(ctx, head["task_id"]) if head["task_id"] else None
        if (
            not task or task.run_id or task.payload.get("kind") != "execution"
            or task.group_id != conv.manager_group_id or task.initiator_principal_id != ctx.principal_id
            or task.owner_agent_id != conv.manager_agent_id or task.managed_conversation_id != conv.conversation_id
            or task.managed_branch_id != conv.default_branch_id or not task.parent_task_id
            or task.payload.get("coordinator_agent_id") != conv.execution_policy.get("coordinator_agent_id")
        ):
            raise RunConflictError("No queued assignment")
        receipt = reference_id("cancel", task.task_id, str(conv.control_version), key)
        if task.status == "CANCELLED" and task.payload.get("result", {}).get("command_id") == receipt:
            return
        if task.status != "QUEUED" or not self.groups.executions.results.stop(
            ctx, task, "CANCELLED", "user_cancelled", expected_version=conv.control_version, command_id=receipt,
        ):
            raise RunConflictError("Session control state changed concurrently")
        self.groups.executions.reconcile(ctx)
        self.groups.notify_managed_session_updated(ctx, conv)

    def cancel_external(self, ctx: TenantContext, conv: Conversation, run, key: str) -> dict:
        task = self.groups.execution_store.for_run(ctx, run.run_id)
        if not task or task.managed_conversation_id != conv.conversation_id or task.group_id != conv.manager_group_id:
            raise RunConflictError("No waiting assignment")
        receipt = reference_id("cancel", task.task_id, run.run_id, str(conv.control_version), key)
        if not self.groups.execution_store.request_external_stop(ctx, task, conv.control_version, receipt):
            raise RunConflictError("Assignment or its controller changed")
        self.groups.executions.on_run(ctx, run.run_id)
        task = self.groups.execution_store.for_run(ctx, run.run_id)
        return {"conversation_id": conv.conversation_id, "run_id": run.run_id, "command_id": receipt,
                "action": "cancel", "status": task.status}
