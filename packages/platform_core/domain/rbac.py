"""Pure Scoped RBAC & Unified AuthorizationResolver (single authority for authorization rules).

Design invariants:
- Two independent built-in RBAC systems:
  1. Organization RBAC: org_owner > org_admin > member
  2. Project RBAC: project_owner > project_admin > editor > viewer
- Fine-grained ResourceAction (DISCOVER, READ, USE, EDIT, MANAGE, SHARE, REVEAL) separates
  discovery, reading, invocation, editing, administration, sharing, and secret reveal.
- Organization admins/owners retain independent governance rights (directory, audit,
  handover reassignment, emergency archive) and NEVER receive implicit access to project
  business contents or members' private conversations/memories/credentials.
- Project owners/admins NEVER receive implicit access to members' private data.
- Multi-project resource links (ResourceLink) NEVER auto-grant access; only actions explicitly
  included in `link.granted_actions` and permitted by the caller's project role succeed.
- Runtime execution permissions are strictly the intersection:
  P_effective = P_identity ∩ P_resource ∩ P_runtime ∩ P_policy ∩ P_parent
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from packages.platform_core.domain.credentials import (
    CredentialGrant,
    CredentialMetadata,
    CredentialPermission,
    CredentialScope,
)
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.scope import (
    EffectiveCapabilityEnvelope,
    EffectivePolicy,
    ExecutionAuthContext,
    ExecutionSource,
    OrgPermission,
    ProjectPermission,
    ResourceAction,
    ResourceLink,
    ResourceScope,
    ResourceType,
    ScopeType,
    SecurityPolicy,
    matches_policy_pattern,
    merge_policies,
)
from packages.platform_core.domain.tenancy import (
    ProjectMember,
    ProjectRole,
    TenantContext,
    TenantRole,
    Workspace,
    WorkspaceKind,
)

ORG_ROLE_RANK: dict[TenantRole, int] = {
    TenantRole.MEMBER: 1,
    TenantRole.ORG_ADMIN: 2,
    TenantRole.ORG_OWNER: 3,
}

PROJECT_ROLE_RANK: dict[ProjectRole, int] = {
    ProjectRole.VIEWER: 1,
    ProjectRole.EDITOR: 2,
    ProjectRole.PROJECT_ADMIN: 3,
    ProjectRole.PROJECT_OWNER: 4,
}

ORG_ROLE_PERMISSIONS: dict[TenantRole, frozenset[OrgPermission]] = {
    TenantRole.ORG_OWNER: frozenset(OrgPermission),
    TenantRole.ORG_ADMIN: frozenset(
        {
            OrgPermission.MANAGE_MEMBERS,
            OrgPermission.MANAGE_PUBLIC_KNOWLEDGE,
            OrgPermission.MANAGE_PUBLIC_SKILLS,
            OrgPermission.MANAGE_PUBLIC_CONNECTORS,
            OrgPermission.MANAGE_ORG_POLICIES,
            OrgPermission.USE_AUTHORIZED_RESOURCES,
            OrgPermission.CREATE_PROJECT,
            OrgPermission.GOVERN_PROJECTS,
        }
    ),
    TenantRole.MEMBER: frozenset(
        {
            OrgPermission.USE_AUTHORIZED_RESOURCES,
            # OrgPermission.CREATE_PROJECT is evaluated dynamically against org SecurityPolicy
        }
    ),
}

PROJECT_ROLE_PERMISSIONS: dict[ProjectRole, frozenset[ProjectPermission]] = {
    ProjectRole.PROJECT_OWNER: frozenset(ProjectPermission),
    ProjectRole.PROJECT_ADMIN: frozenset(
        {
            ProjectPermission.MANAGE_MEMBERS,
            ProjectPermission.MANAGE_RESOURCES,
            ProjectPermission.MANAGE_CONNECTORS,
            ProjectPermission.MANAGE_CREDENTIALS,
            ProjectPermission.MANAGE_POLICIES,
            ProjectPermission.EDIT_WORKFLOWS,
            ProjectPermission.CREATE_COLLAB,
            ProjectPermission.EXECUTE_TASKS,
            ProjectPermission.VIEW_RESOURCES,
        }
    ),
    ProjectRole.EDITOR: frozenset(
        {
            ProjectPermission.EDIT_WORKFLOWS,
            ProjectPermission.CREATE_COLLAB,
            ProjectPermission.EXECUTE_TASKS,
            ProjectPermission.VIEW_RESOURCES,
        }
    ),
    ProjectRole.VIEWER: frozenset(
        {
            ProjectPermission.VIEW_RESOURCES,
        }
    ),
}

# Fine-grained ResourceAction mapping per ProjectRole for project-owned resources
# Note: ResourceAction.REVEAL is NEVER included in any role matrix.
_PROJECT_ROLE_GENERAL_ACTIONS: dict[ProjectRole, frozenset[ResourceAction]] = {
    ProjectRole.PROJECT_OWNER: frozenset(
        {
            ResourceAction.DISCOVER,
            ResourceAction.READ,
            ResourceAction.USE,
            ResourceAction.EDIT,
            ResourceAction.MANAGE,
            ResourceAction.SHARE,
        }
    ),
    ProjectRole.PROJECT_ADMIN: frozenset(
        {
            ResourceAction.DISCOVER,
            ResourceAction.READ,
            ResourceAction.USE,
            ResourceAction.EDIT,
            ResourceAction.MANAGE,
            ResourceAction.SHARE,
        }
    ),
    ProjectRole.EDITOR: frozenset(
        {
            ResourceAction.DISCOVER,
            ResourceAction.READ,
            ResourceAction.USE,
            ResourceAction.EDIT,
        }
    ),
    ProjectRole.VIEWER: frozenset(
        {
            ResourceAction.DISCOVER,
            ResourceAction.READ,
        }
    ),
}

# Resource types where EDIT/MANAGE is restricted to project admins/owners (not editors)
_PROJECT_ADMIN_ONLY_MUTATION_RESOURCES = frozenset(
    {
        ResourceType.KNOWLEDGE_SPACE,
        ResourceType.SKILL,
        ResourceType.CONNECTOR,
        ResourceType.CREDENTIAL,
        ResourceType.MODEL_CONFIG,
    }
)

_CRED_PERMISSION_TO_ACTION: dict[CredentialPermission, ResourceAction] = {
    CredentialPermission.DISCOVER: ResourceAction.DISCOVER,
    CredentialPermission.USE: ResourceAction.USE,
    CredentialPermission.BIND: ResourceAction.USE,
    CredentialPermission.MANAGE: ResourceAction.MANAGE,
    CredentialPermission.REVOKE: ResourceAction.MANAGE,
    CredentialPermission.REVEAL: ResourceAction.REVEAL,
}


def is_org_privileged(role: TenantRole) -> bool:
    return role in {TenantRole.ORG_OWNER, TenantRole.ORG_ADMIN}


def is_project_privileged(role: ProjectRole) -> bool:
    return role in {ProjectRole.PROJECT_OWNER, ProjectRole.PROJECT_ADMIN}


def require_org_owner(ctx: TenantContext, *, action: str) -> None:
    if ctx.role is not TenantRole.ORG_OWNER:
        raise AuthorizationError(f"Action '{action}' requires org_owner role in tenant '{ctx.tenant_id}'")


def require_org_admin(ctx: TenantContext, *, action: str) -> None:
    """Require org_owner or org_admin in the current tenant."""
    if ctx.role not in {TenantRole.ORG_OWNER, TenantRole.ORG_ADMIN}:
        raise AuthorizationError(f"Action '{action}' requires org_owner or org_admin role in tenant '{ctx.tenant_id}'")


def authorize_workspace_access(ctx: TenantContext, workspace: Workspace, *, write: bool = False) -> None:
    if workspace.tenant_id != ctx.tenant_id:
        raise AuthorizationError("Cross-tenant workspace access denied")
    if workspace.kind is WorkspaceKind.PERSONAL:
        # Hard invariant: Personal Workspace is strictly private to its owner even inside an org.
        if workspace.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Personal workspace is strictly private to its owner")
        return
    # Team workspace: all verified tenant members can read; org_owner/org_admin or workspace owner can write.
    if write and not ctx.is_org_admin_or_owner and workspace.owner_principal_id != ctx.principal_id:
        raise AuthorizationError("Write access to team workspace requires org_owner, org_admin, or workspace owner")


def authorize_project_action(
    ctx: TenantContext,
    *,
    project_tenant_id: str,
    membership: ProjectMember | None,
    minimum_role: ProjectRole,
    allow_org_governance: bool = False,
) -> None:
    """Authorize a project action using Project RBAC ONLY (org admins get NO implicit business bypass).

    Pass `allow_org_governance=True` ONLY for explicit enterprise governance actions
    (directory metadata, emergency archive, owner handover reassignment).
    """
    if project_tenant_id != ctx.tenant_id:
        raise AuthorizationError("Cross-tenant project access denied")
    if allow_org_governance and ctx.is_org_admin_or_owner:
        return
    if membership is None or membership.tenant_id != ctx.tenant_id or membership.principal_id != ctx.principal_id:
        raise AuthorizationError("Principal is not an explicit member of this project")
    if PROJECT_ROLE_RANK[membership.role] < PROJECT_ROLE_RANK[minimum_role]:
        raise AuthorizationError(f"Project role '{membership.role}' insufficient; requires '{minimum_role}'")


def authorize_credential_permission(
    ctx: TenantContext,
    credential: CredentialMetadata,
    permission: CredentialPermission,
    grants: Iterable[CredentialGrant] = (),
    *,
    project_membership: ProjectMember | None = None,
    is_runtime_execution: bool = False,
) -> None:
    """Authorize credential access enforcing Use/Reveal separation & scope isolation."""
    if credential.tenant_id != ctx.tenant_id:
        raise AuthorizationError("Cross-tenant credential access denied")
    if credential.is_revoked and permission not in {CredentialPermission.DISCOVER, CredentialPermission.REVOKE}:
        raise AuthorizationError(f"Credential '{credential.credential_id}' has been revoked")

    # Hard invariant: REVEAL is NEVER granted implicitly and ALWAYS denied in runtime executions.
    if permission is CredentialPermission.REVEAL:
        if is_runtime_execution:
            raise AuthorizationError("Credential REVEAL is strictly prohibited during agent/workflow runtime execution")
        explicit_reveal = any(
            g.tenant_id == ctx.tenant_id
            and g.credential_id == credential.credential_id
            and g.grantee_principal_id == ctx.principal_id
            and CredentialPermission.REVEAL in g.permissions
            for g in grants
        )
        if not explicit_reveal:
            raise AuthorizationError("Credential REVEAL is prohibited by default")
        return

    # Personal credential: strictly private to owner (no org_owner/org_admin/project_owner access).
    if credential.scope is CredentialScope.PERSONAL:
        if credential.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Personal credential belongs exclusively to its owner")
        return

    # Project credential: strictly governed by Project RBAC + explicit grants (NO org_admin business bypass).
    if credential.scope is CredentialScope.PROJECT:
        if not credential.project_id:
            raise AuthorizationError("Project-scoped credential missing project_id; fail-closed")
        if (
            project_membership is not None
            and project_membership.tenant_id == ctx.tenant_id
            and project_membership.project_id == credential.project_id
        ):
            if project_membership.role in {ProjectRole.PROJECT_OWNER, ProjectRole.PROJECT_ADMIN}:
                return
            if project_membership.role is ProjectRole.EDITOR and permission in {
                CredentialPermission.DISCOVER,
                CredentialPermission.USE,
                CredentialPermission.BIND,
            }:
                return
            if project_membership.role is ProjectRole.VIEWER and permission is CredentialPermission.DISCOVER:
                return
        # Explicit per-principal grant (never REVEAL — handled above)
        permitted = any(
            g.tenant_id == ctx.tenant_id
            and g.credential_id == credential.credential_id
            and g.grantee_principal_id == ctx.principal_id
            and permission in g.permissions
            for g in grants
        )
        if not permitted:
            raise AuthorizationError(
                f"Principal '{ctx.principal_id}' lacks '{permission}' on project credential '{credential.credential_id}'"
            )
        return

    # Organization credential: org_owner/org_admin or creator or explicit grantee.
    if ctx.is_org_admin_or_owner or credential.owner_principal_id == ctx.principal_id:
        return

    permitted = any(
        g.tenant_id == ctx.tenant_id
        and g.credential_id == credential.credential_id
        and g.grantee_principal_id == ctx.principal_id
        and permission in g.permissions
        for g in grants
    )
    if not permitted:
        raise AuthorizationError(
            f"Principal '{ctx.principal_id}' lacks '{permission}' on credential '{credential.credential_id}'"
        )


class AuthorizationResolver:
    """Single domain authority unifying Org RBAC, Project RBAC, ResourceActions, ResourceLinks, and Policies."""

    @staticmethod
    def has_org_permission(
        ctx: TenantContext,
        permission: OrgPermission,
        *,
        org_policy: SecurityPolicy | None = None,
    ) -> bool:
        if permission is OrgPermission.CREATE_PROJECT and ctx.role is TenantRole.MEMBER:
            effective_policy = org_policy or SecurityPolicy.default_org(ctx.tenant_id)
            return bool(effective_policy.allow_member_project_creation)
        return permission in ORG_ROLE_PERMISSIONS.get(ctx.role, frozenset())

    @classmethod
    def require_org_permission(
        cls,
        ctx: TenantContext,
        permission: OrgPermission,
        *,
        org_policy: SecurityPolicy | None = None,
    ) -> None:
        if not cls.has_org_permission(ctx, permission, org_policy=org_policy):
            raise AuthorizationError(
                f"Organization permission '{permission.value}' denied for role '{ctx.role.value}'"
            )

    @staticmethod
    def can_assign_org_role(
        ctx: TenantContext,
        *,
        target_current_role: TenantRole | None,
        desired_role: TenantRole,
    ) -> bool:
        """Check whether caller can assign/modify a member's organization role."""
        if ctx.role is TenantRole.ORG_OWNER:
            return True
        if ctx.role is TenantRole.ORG_ADMIN:
            # Admins can only manage regular members; managing owners or other admins requires org_owner.
            if desired_role in {TenantRole.ORG_OWNER, TenantRole.ORG_ADMIN}:
                return False
            return target_current_role not in {TenantRole.ORG_OWNER, TenantRole.ORG_ADMIN}
        return False

    @classmethod
    def require_membership_change(
        cls, ctx: TenantContext, roles: Mapping[str, TenantRole], target_id: str, desired: TenantRole | None,
    ) -> None:
        """Validate against the live roster inside the transaction that commits the change."""
        current = roles.get(target_id)
        if roles.get(ctx.principal_id) is not ctx.role:
            raise AuthorizationError("Organization permissions changed")
        if desired is not None:
            if not cls.can_assign_org_role(ctx, target_current_role=current, desired_role=desired):
                raise AuthorizationError("Not authorized to assign this organization role")
        elif target_id != ctx.principal_id:
            cls.require_org_permission(ctx, OrgPermission.MANAGE_MEMBERS)
            if current in {TenantRole.ORG_OWNER, TenantRole.ORG_ADMIN} and not ctx.is_org_owner:
                raise AuthorizationError("Only an organization owner can remove an organization admin or owner")
        if (
            current is TenantRole.ORG_OWNER and desired is not TenantRole.ORG_OWNER
            and not any(pid != target_id and role is TenantRole.ORG_OWNER for pid, role in roles.items())
        ):
            raise ValueError("Cannot remove or demote the last organization owner; transfer ownership first")

    @staticmethod
    def has_project_permission(
        ctx: TenantContext,
        *,
        project_tenant_id: str,
        membership: ProjectMember | None,
        permission: ProjectPermission,
        allow_org_governance: bool = False,
    ) -> bool:
        if project_tenant_id != ctx.tenant_id:
            return False
        if allow_org_governance and ctx.is_org_admin_or_owner:
            return True
        if membership is None or membership.tenant_id != ctx.tenant_id or membership.principal_id != ctx.principal_id:
            return False
        return permission in PROJECT_ROLE_PERMISSIONS.get(membership.role, frozenset())

    @classmethod
    def require_project_permission(
        cls,
        ctx: TenantContext,
        *,
        project_tenant_id: str,
        membership: ProjectMember | None,
        permission: ProjectPermission,
        allow_org_governance: bool = False,
    ) -> None:
        if not cls.has_project_permission(
            ctx,
            project_tenant_id=project_tenant_id,
            membership=membership,
            permission=permission,
            allow_org_governance=allow_org_governance,
        ):
            role_label = membership.role.value if membership else "non-member"
            raise AuthorizationError(
                f"Project permission '{permission.value}' denied for role '{role_label}'"
            )

    @staticmethod
    def can_assign_project_role(
        caller_membership: ProjectMember | None,
        *,
        target_current_role: ProjectRole | None,
        desired_role: ProjectRole,
    ) -> bool:
        if caller_membership is None:
            return False
        if caller_membership.role is ProjectRole.PROJECT_OWNER:
            return True
        if caller_membership.role is ProjectRole.PROJECT_ADMIN:
            if desired_role is ProjectRole.PROJECT_OWNER:
                return False
            return target_current_role is not ProjectRole.PROJECT_OWNER
        return False

    @classmethod
    def require_project_member_change(
        cls, ctx: TenantContext, project_id: str, members: Mapping[str, ProjectMember],
        target_id: str, desired: ProjectRole | None,
    ) -> None:
        """Enforce the same member hierarchy and last-owner rule for add, update and remove."""
        caller = members.get(ctx.principal_id)
        target = members.get(target_id)
        if any(m.project_id != project_id or m.tenant_id != ctx.tenant_id for m in members.values()):
            raise AuthorizationError("Project membership scope changed")
        if desired is not None or target_id != ctx.principal_id:
            cls.require_project_permission(
                ctx, project_tenant_id=ctx.tenant_id, membership=caller, permission=ProjectPermission.MANAGE_MEMBERS,
            )
            if not cls.can_assign_project_role(
                caller, target_current_role=target.role if target else None, desired_role=desired or ProjectRole.VIEWER,
            ):
                raise AuthorizationError("Not authorized to change this project role")
        if (
            target and target.role is ProjectRole.PROJECT_OWNER and desired is not ProjectRole.PROJECT_OWNER
            and not any(m.role is ProjectRole.PROJECT_OWNER and m.principal_id != target_id for m in members.values())
        ):
            raise ValueError("Cannot remove or demote the last project owner; transfer ownership first")

    @staticmethod
    def project_role_actions(role: ProjectRole, resource_type: ResourceType) -> frozenset[ResourceAction]:
        base = _PROJECT_ROLE_GENERAL_ACTIONS.get(role, frozenset())
        if resource_type in _PROJECT_ADMIN_ONLY_MUTATION_RESOURCES and role is ProjectRole.EDITOR:
            return base - {ResourceAction.EDIT, ResourceAction.MANAGE, ResourceAction.SHARE}
        if resource_type is ResourceType.CREDENTIAL and role is ProjectRole.VIEWER:
            return frozenset({ResourceAction.DISCOVER})
        return base

    @classmethod
    def authorize_resource_action(
        cls,
        ctx: TenantContext,
        *,
        resource_scope: ResourceScope,
        resource_type: ResourceType,
        action: ResourceAction,
        project_membership: ProjectMember | None = None,
        caller_project_memberships: Mapping[str, ProjectMember] | None = None,
        resource_links: Iterable[ResourceLink] = (),
        credential_grants: Iterable[CredentialGrant] = (),
        execution_ctx: ExecutionAuthContext | None = None,
        org_policy: SecurityPolicy | None = None,
        project_policy: SecurityPolicy | None = None,
    ) -> None:
        """Evaluate whether `ctx` may perform `action` on a resource.

        Strictly distinguishes:
        - Ownership (`resource_scope`)
        - Reference + explicit link authorization (`resource_links`)
        - Action granularity (`ResourceAction`)
        - Runtime attenuation & policy (`execution_ctx`, `org_policy`, `project_policy`)
        """
        if resource_scope.tenant_id != ctx.tenant_id:
            raise AuthorizationError("Cross-tenant resource access denied")

        # 1. Runtime attenuation check (downstream calls cannot widen parent envelope)
        if execution_ctx is not None:
            if execution_ctx.tenant_id != ctx.tenant_id:
                raise AuthorizationError("Cross-tenant execution context denied")
            if action is ResourceAction.REVEAL:
                raise AuthorizationError("REVEAL is strictly prohibited in runtime executions")
            if (
                execution_ctx.parent_envelope is not None
                and action not in execution_ctx.parent_envelope.allowed_actions
            ):
                raise AuthorizationError(
                    f"Action '{action.value}' denied by parent execution attenuation boundary"
                )

        # 2. Hard invariant: REVEAL is never implicitly granted via Org/Project RBAC or ResourceLink
        if action is ResourceAction.REVEAL:
            explicit_reveal = any(
                g.tenant_id == ctx.tenant_id
                and g.grantee_principal_id == ctx.principal_id
                and CredentialPermission.REVEAL in g.permissions
                for g in credential_grants
            )
            if not explicit_reveal:
                raise AuthorizationError("Resource REVEAL is prohibited by default")
            return

        # 3. Organization policy gate on personal connectors
        effective_policy = merge_policies(org_policy or SecurityPolicy.default_org(ctx.tenant_id), project_policy)
        if (
            resource_type is ResourceType.CONNECTOR
            and resource_scope.scope_type is ScopeType.PERSONAL
            and action in {ResourceAction.USE, ResourceAction.EDIT, ResourceAction.MANAGE}
            and not effective_policy.allow_personal_connectors
        ):
            raise AuthorizationError("Personal connectors are disabled by organization/project security policy")

        # 4. Personal resource: strictly private to owner (no org_admin / org_owner / project_owner access)
        if resource_scope.scope_type is ScopeType.PERSONAL:
            if resource_scope.owner_principal_id == ctx.principal_id:
                return
            # Personal conversations/credentials/memories are NEVER accessible via project links
            if resource_type in {ResourceType.CONVERSATION, ResourceType.CREDENTIAL}:
                raise AuthorizationError(f"Personal {resource_type.value} is strictly private to its owner")
            # Other personal resources can ONLY be accessed if explicitly linked AND explicitly authorized
            if cls._authorized_via_links(
                ctx,
                resource_type=resource_type,
                action=action,
                caller_project_memberships=caller_project_memberships,
                project_membership=project_membership,
                resource_links=resource_links,
            ):
                return
            raise AuthorizationError(f"Personal {resource_type.value} belongs exclusively to its owner")

        # 5. Organization resource: members can DISCOVER/READ/USE; org_owner/org_admin can EDIT/MANAGE/SHARE
        if resource_scope.scope_type is ScopeType.ORGANIZATION:
            if ctx.is_org_admin_or_owner:
                return
            if action in {ResourceAction.DISCOVER, ResourceAction.READ, ResourceAction.USE}:
                if resource_type is ResourceType.CREDENTIAL:
                    # Org credentials require explicit grant or project link authorization for non-admins
                    has_grant = any(
                        g.tenant_id == ctx.tenant_id
                        and g.grantee_principal_id == ctx.principal_id
                        and _CRED_PERMISSION_TO_ACTION.get(p) == action
                        for g in credential_grants
                        for p in g.permissions
                    )
                    if has_grant:
                        return
                    if cls._authorized_via_links(
                        ctx,
                        resource_type=resource_type,
                        action=action,
                        caller_project_memberships=caller_project_memberships,
                        project_membership=project_membership,
                        resource_links=resource_links,
                    ):
                        return
                    raise AuthorizationError("Organization credential requires explicit USE grant")
                return
            raise AuthorizationError(
                f"Organization {resource_type.value} action '{action.value}' requires org_owner or org_admin"
            )

        # 6. Project resource: explicit project membership OR explicit authorized multi-project ResourceLink
        if resource_scope.scope_type is ScopeType.PROJECT:
            owner_membership = project_membership
            if (
                owner_membership is None
                and caller_project_memberships is not None
                and resource_scope.project_id
            ):
                owner_membership = caller_project_memberships.get(resource_scope.project_id)

            if (
                owner_membership is not None
                and owner_membership.tenant_id == ctx.tenant_id
                and owner_membership.project_id == resource_scope.project_id
            ):
                allowed = cls.project_role_actions(owner_membership.role, resource_type)
                if action in allowed:
                    return

            # Multi-project reference authorization (never auto-grants; requires action in link.granted_actions)
            if cls._authorized_via_links(
                ctx,
                resource_type=resource_type,
                action=action,
                caller_project_memberships=caller_project_memberships,
                project_membership=project_membership,
                resource_links=resource_links,
            ):
                return

            raise AuthorizationError(
                f"Project {resource_type.value} action '{action.value}' denied for principal '{ctx.principal_id}'"
            )

        raise AuthorizationError("Unsupported ResourceScope; fail-closed")

    @classmethod
    def _authorized_via_links(
        cls,
        ctx: TenantContext,
        *,
        resource_type: ResourceType,
        action: ResourceAction,
        caller_project_memberships: Mapping[str, ProjectMember] | None,
        project_membership: ProjectMember | None,
        resource_links: Iterable[ResourceLink],
    ) -> bool:
        """Check whether an active ResourceLink explicitly authorizes `action` via caller's target project role."""
        # SHARE, MANAGE, and REVEAL are NEVER delegated through a reference link.
        if action in {ResourceAction.MANAGE, ResourceAction.SHARE, ResourceAction.REVEAL}:
            return False
        memberships: dict[str, ProjectMember] = dict(caller_project_memberships or {})
        if project_membership is not None:
            memberships.setdefault(project_membership.project_id, project_membership)
        for link in resource_links:
            if not link.is_active or link.tenant_id != ctx.tenant_id:
                continue
            if link.resource_type is not resource_type:
                continue
            if action not in link.granted_actions:
                continue
            pm = memberships.get(link.target_project_id)
            if pm is None or pm.tenant_id != ctx.tenant_id:
                continue
            role_actions = cls.project_role_actions(pm.role, resource_type)
            if action in role_actions:
                return True
        return False

    @classmethod
    def resolve_effective_envelope(
        cls,
        ctx: TenantContext,
        *,
        execution_ctx: ExecutionAuthContext,
        project_membership: ProjectMember | None = None,
        org_policy: SecurityPolicy | None = None,
        project_policy: SecurityPolicy | None = None,
        allowed_knowledge_space_ids: Iterable[str] | None = None,
        allowed_skill_ids: Iterable[str] | None = None,
        allowed_connector_ids: Iterable[str] | None = None,
    ) -> EffectiveCapabilityEnvelope:
        """Compute P_effective = P_identity ∩ P_resource ∩ P_runtime ∩ P_policy ∩ P_parent."""
        if execution_ctx.tenant_id != ctx.tenant_id:
            raise AuthorizationError("Cross-tenant runtime envelope resolution denied")

        scope = execution_ctx.resource_scope
        effective_policy = merge_policies(
            org_policy or SecurityPolicy.default_org(ctx.tenant_id),
            project_policy if scope.scope_type is ScopeType.PROJECT else None,
        )

        # Compute base actions permitted by identity + resource scope
        if scope.scope_type is ScopeType.PERSONAL:
            if scope.owner_principal_id != ctx.principal_id:
                raise AuthorizationError("Cannot execute inside another principal's personal scope")
            base_actions = frozenset({ResourceAction.DISCOVER, ResourceAction.READ, ResourceAction.USE, ResourceAction.EDIT})
            allow_personal_memory = execution_ctx.execution_source is ExecutionSource.CHAT
        elif scope.scope_type is ScopeType.PROJECT:
            if (
                project_membership is None
                or project_membership.tenant_id != ctx.tenant_id
                or project_membership.project_id != scope.project_id
            ):
                raise AuthorizationError("Project execution requires explicit project membership")
            if project_membership.role is ProjectRole.VIEWER:
                base_actions = frozenset({ResourceAction.DISCOVER, ResourceAction.READ})
            else:
                base_actions = frozenset(
                    {ResourceAction.DISCOVER, ResourceAction.READ, ResourceAction.USE, ResourceAction.EDIT}
                )
            # Group chats & scheduled workflows NEVER touch personal long-term memory
            allow_personal_memory = execution_ctx.execution_source is ExecutionSource.CHAT
        else:  # ORGANIZATION
            if ctx.is_org_admin_or_owner:
                base_actions = frozenset(
                    {ResourceAction.DISCOVER, ResourceAction.READ, ResourceAction.USE, ResourceAction.EDIT}
                )
            else:
                base_actions = frozenset({ResourceAction.DISCOVER, ResourceAction.READ, ResourceAction.USE})
            allow_personal_memory = execution_ctx.execution_source is ExecutionSource.CHAT

        if execution_ctx.execution_source in {ExecutionSource.GROUP, ExecutionSource.SCHEDULE}:
            allow_personal_memory = False

        envelope = EffectiveCapabilityEnvelope(
            tenant_id=ctx.tenant_id,
            scope_type=scope.scope_type,
            project_id=scope.project_id,
            allowed_actions=base_actions - {ResourceAction.REVEAL},
            allowed_knowledge_space_ids=frozenset(allowed_knowledge_space_ids)
            if allowed_knowledge_space_ids is not None
            else None,
            allowed_skill_ids=frozenset(allowed_skill_ids) if allowed_skill_ids is not None else None,
            allowed_connector_ids=frozenset(allowed_connector_ids) if allowed_connector_ids is not None else None,
            allowed_model_ids=effective_policy.allowed_model_ids,
            blocked_tool_patterns=effective_policy.blocked_tool_patterns,
            blocked_connector_targets=effective_policy.blocked_connector_targets,
            allow_personal_memory=allow_personal_memory,
            allow_credential_reveal=False,
        )
        return envelope.attenuate_with_parent(execution_ctx.parent_envelope)

    @staticmethod
    def is_tool_blocked(tool_name: str, policy_or_envelope: EffectivePolicy | EffectiveCapabilityEnvelope) -> bool:
        return matches_policy_pattern(tool_name, policy_or_envelope.blocked_tool_patterns)

    @staticmethod
    def is_connector_target_blocked(
        target_hint: str, policy_or_envelope: EffectivePolicy | EffectiveCapabilityEnvelope
    ) -> bool:
        return matches_policy_pattern(target_hint, policy_or_envelope.blocked_connector_targets)

    @classmethod
    def describe_effective_permissions(
        cls,
        ctx: TenantContext,
        *,
        org_policy: SecurityPolicy | None = None,
        project_id: str | None = None,
        project_tenant_id: str | None = None,
        project_membership: ProjectMember | None = None,
        project_policy: SecurityPolicy | None = None,
    ) -> dict[str, Any]:
        """Single server-side permission payload driving frontend UI visibility & button states."""
        eff_org_policy = org_policy or SecurityPolicy.default_org(ctx.tenant_id)
        org_perms = {
            perm.value: cls.has_org_permission(ctx, perm, org_policy=eff_org_policy) for perm in OrgPermission
        }
        proj_perms: dict[str, bool] = {}
        effective_policy = merge_policies(
            eff_org_policy,
            project_policy if project_id else None,
        )
        if project_id:
            pt = project_tenant_id or ctx.tenant_id
            for perm in ProjectPermission:
                proj_perms[perm.value] = cls.has_project_permission(
                    ctx,
                    project_tenant_id=pt,
                    membership=project_membership,
                    permission=perm,
                    allow_org_governance=False,
                )
        return {
            "tenant_id": ctx.tenant_id,
            "principal_id": ctx.principal_id,
            "org_role": ctx.role.value,
            "org_permissions": org_perms,
            "project_id": project_id,
            "project_role": project_membership.role.value if project_membership else None,
            "project_permissions": proj_perms,
            "effective_policy": effective_policy.to_dict(),
        }
