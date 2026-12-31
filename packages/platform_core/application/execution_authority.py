"""Delegated grants come from server policy, bounded at session creation, dispatch and use."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from packages.contracts.runtime import PlatformRunStatus
from packages.platform_core.application.audit import audit
from packages.platform_core.application.platform_capability_catalog import (
    PLATFORM_TOOLS,
    WORKFLOW_TOOLS,
    available_capabilities,
)
from packages.platform_core.domain.audit import AuditOutcome
from packages.platform_core.domain.conversations import RunConflictError
from packages.platform_core.domain.groups import GroupAgentRecord, GroupRecord, GroupTaskRecord
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.rbac import AuthorizationResolver
from packages.platform_core.domain.scope import (
    EffectiveCapabilityEnvelope,
    ExecutionAuthContext,
    ExecutionSource,
    ResourceAction,
    ResourceScope,
    ScopeType,
)
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext

if TYPE_CHECKING:
    from packages.platform_core.application.group_service import GroupService

_OPERATIONS = (*PLATFORM_TOOLS, *WORKFLOW_TOOLS)
_NAMES = frozenset(item.id for item in _OPERATIONS)
DRAFT_RESTRICTIONS = frozenset({"run_workflow", "test_workflow", "resume_workflow_run", "publish_workflow",
                                "manage_workflow_schedule"})


def _ceiling(grant: dict[str, Any]) -> EffectiveCapabilityEnvelope:
    # Never infer new grants for a missing field or a tool registered after dispatch.
    return EffectiveCapabilityEnvelope(
        tenant_id=grant["tenant_id"], scope_type=ScopeType(grant["scope_type"]), project_id=grant["project_id"],
        allowed_actions=frozenset(ResourceAction(a) for a in grant["allowed_actions"]),
        allowed_knowledge_space_ids=frozenset(grant["allowed_knowledge_space_ids"]),
        allowed_skill_ids=frozenset(grant["allowed_skill_ids"]),
        allowed_connector_ids=frozenset(grant["allowed_connector_ids"]),
        allowed_model_ids=frozenset(grant["allowed_model_ids"]),
        blocked_tool_patterns=frozenset(grant["blocked_tool_patterns"]) | (_NAMES - set(grant["allowed_operations"])),
        blocked_connector_targets=frozenset(grant["blocked_connector_targets"]),
    )


class ExecutionAuthority:
    def __init__(self, groups: GroupService):
        self.groups = groups

    def resolve(
        self, ctx: TenantContext, group: GroupRecord, agent: GroupAgentRecord,
        *ceilings: dict[str, Any], required_connector_id: str | None = None,
    ) -> EffectiveCapabilityEnvelope:
        if (group.archived or not agent.enabled or agent.group_id != group.group_id
                or group.tenant_id != ctx.tenant_id or agent.tenant_id != ctx.tenant_id):
            raise AuthorizationError("Executor unavailable")
        member = None
        tenancy = self.groups._tenancy
        if group.project_id:
            member = tenancy.get_project_member(ctx, group.project_id, ctx.principal_id)
            if not member or member.principal_id != ctx.principal_id or member.role == ProjectRole.VIEWER:
                raise AuthorizationError("Project execution grant unavailable")
            scope = ResourceScope.project(ctx.tenant_id, group.project_id)
        elif group.scope == "personal":
            scope = ResourceScope.personal(ctx.tenant_id, ctx.principal_id)
        else:
            scope = ResourceScope.organization(ctx.tenant_id)
        if scope.scope_type.value != group.scope:
            raise AuthorizationError("Group scope changed")
        spaces, connectors = self.groups.resolve_group_agent_resources(ctx, group, agent)
        if required_connector_id:
            connectors = [required_connector_id] if required_connector_id in connectors else []
        sessions = self.groups._agent_runs
        policies = sessions._policy_service
        live = AuthorizationResolver.resolve_effective_envelope(
            ctx, execution_ctx=ExecutionAuthContext(
                tenant_id=ctx.tenant_id, initiator_principal_id=ctx.principal_id, executor_principal_id=ctx.principal_id,
                resource_scope=scope, execution_source=ExecutionSource.GROUP, permission_mode="allow",
                agent_id=agent.agent_id, group_id=group.group_id,
            ),
            project_membership=member, org_policy=policies.get_org_policy(ctx) if policies else None,
            project_policy=policies.get_project_policy(ctx, group.project_id) if policies and group.project_id else None,
            allowed_knowledge_space_ids=spaces, allowed_connector_ids=connectors, allowed_skill_ids=agent.skill_ids,
        )
        if not ceilings:
            models = frozenset(m.model_id for m in sessions.list_models(ctx, group.project_id))
            live = replace(live, allowed_model_ids=models if live.allowed_model_ids is None else models & live.allowed_model_ids)
        for grant in ceilings:
            limit = _ceiling(grant)
            if (limit.project_id, limit.scope_type) != (live.project_id, live.scope_type):
                raise AuthorizationError("Delegation scope changed")
            # Connector targets are checked by the live domain policy. A policy relaxation
            # must not enable a target that the original delegation prohibited.
            if limit.blocked_connector_targets - live.blocked_connector_targets:
                live = replace(live, allowed_connector_ids=frozenset())
            live = live.attenuate_with_parent(limit)
        if required_connector_id and required_connector_id not in live.allowed_connector_ids:
            raise AuthorizationError("Connector is outside the delegated scope")
        group_member = self.groups._repo.get_member(ctx, group.group_id, ctx.principal_id)
        if not group_member:
            raise AuthorizationError("Group membership revoked")
        allowed = available_capabilities(
            _OPERATIONS, ctx=ctx, project_id=group.project_id, project_member=member,
            blocked_tool_patterns=tuple(live.blocked_tool_patterns), group_scope=group.scope,
            group_owner=group_member.role == "owner", can_create_project=group.scope == "organization" and tenancy.can_create_project(ctx),
        )
        denied = _NAMES - {item.id for item in allowed}
        return replace(live, blocked_tool_patterns=live.blocked_tool_patterns | denied)

    def snapshot(self, *args, **kwargs) -> dict[str, Any]:
        grant = self.resolve(*args, **kwargs)
        return {**grant.to_metadata(), "allowed_operations": sorted(_NAMES - grant.blocked_tool_patterns)}

    def assignment(
        self, ctx: TenantContext, group: GroupRecord, task: GroupTaskRecord, *, require_original: bool = False,
    ) -> EffectiveCapabilityEnvelope:
        conv = self.groups._agent_runs._require_conversation(ctx, task.managed_conversation_id)
        agent = self.groups._repo.get_agent(ctx, task.owner_agent_id)
        if (not agent or group.group_id != task.group_id or task.tenant_id != ctx.tenant_id
                or task.initiator_principal_id != ctx.principal_id or conv.manager_agent_id != task.owner_agent_id
                or conv.manager_group_id != group.group_id or conv.default_branch_id != task.managed_branch_id
                or conv.status != "active"):
            raise AuthorizationError("Assignment unavailable")
        grant = task.payload["grant"]
        live = self.resolve(ctx, group, agent, conv.execution_policy, grant)
        if require_original and live != _ceiling(grant):
            raise AuthorizationError("Upstream grants changed")
        return live

    def workflow(self, ctx: TenantContext, run, auth) -> EffectiveCapabilityEnvelope:
        """Recheck the originating session before creating or advancing a workflow."""
        sessions = self.groups._agent_runs
        try:
            conv = sessions._require_conversation(ctx, auth["parent_conversation_id"])
            group, agent = sessions._authorize_conversation_actor(ctx, conv, write=True)
            parent = sessions._runs.get_run(ctx, auth["parent_run_id"])
            if (not group or not agent or not parent or parent.principal_id != ctx.principal_id
                    or parent.tenant_id != ctx.tenant_id or parent.conversation_id != conv.conversation_id
                    or parent.branch_id != auth["parent_branch_id"] or conv.manager_agent_id != auth["parent_agent_id"]
                    or agent.agent_id != conv.manager_agent_id or conv.workspace_id != run.workspace_id
                    or conv.project_id != auth["caller_project_id"] or group.scope != auth["caller_scope_type"]
                    or parent.status not in {PlatformRunStatus.RUNNING, PlatformRunStatus.COMPLETED}):
                raise AuthorizationError("Workflow origin unavailable")
            task = self.groups.execution_store.for_run(ctx, parent.run_id)
            grants = [conv.execution_policy]
            if task:
                if (task.status != "RUNNING" or task.payload.get("cancel_command") or task.payload.get("draft_only")
                        or task.group_id != group.group_id or task.owner_agent_id != agent.agent_id
                        or task.managed_conversation_id != conv.conversation_id or task.managed_branch_id != parent.branch_id
                        or task.initiator_principal_id != ctx.principal_id):
                    raise AuthorizationError("Workflow assignment stopped")
                root = self.groups.executions.require_origin(ctx, group, task.parent_task_id, task.payload["coordinator_agent_id"])
                if root.payload.get("cancel_requested"):
                    raise AuthorizationError("Workflow assignment stopped")
                grants.append(task.payload["grant"])
            elif conv.control_owner != "user" and "task_id" in conv.execution_policy:
                raise AuthorizationError("Workflow assignment unavailable")
            return self.resolve(ctx, group, agent, *grants)
        except (PermissionError, ResourceNotFoundError, KeyError, RunConflictError, TypeError, ValueError):
            audit(self.groups._audits, ctx, "execution.workflow", "workflow_run", run.workflow_run_id, outcome=AuditOutcome.DENY)
            raise AuthorizationError("Workflow authorization revoked") from None
