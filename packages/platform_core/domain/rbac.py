"""Pure RBAC & tenant isolation policy engine (single authority for authorization rules)."""

from __future__ import annotations

from collections.abc import Iterable

from packages.platform_core.domain.credentials import (
    CredentialGrant,
    CredentialMetadata,
    CredentialPermission,
    CredentialScope,
)
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import (
    ProjectMember,
    ProjectRole,
    TenantContext,
    TenantRole,
    Workspace,
    WorkspaceKind,
)


def require_org_admin(ctx: TenantContext, *, action: str) -> None:
    if ctx.role is not TenantRole.ORG_ADMIN:
        raise AuthorizationError(f"Action '{action}' requires org_admin role in tenant '{ctx.tenant_id}'")


def authorize_workspace_access(ctx: TenantContext, workspace: Workspace, *, write: bool = False) -> None:
    if workspace.tenant_id != ctx.tenant_id:
        raise AuthorizationError("Cross-tenant workspace access denied")
    if workspace.kind is WorkspaceKind.PERSONAL:
        # Hard invariant: Personal Workspace is strictly private to its owner even inside an org.
        if workspace.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Personal workspace is strictly private to its owner")
        return
    # Team workspace: all verified tenant members can read; org_admin or owner can write by default.
    if write and ctx.role is not TenantRole.ORG_ADMIN and workspace.owner_principal_id != ctx.principal_id:
        raise AuthorizationError("Write access to team workspace requires org_admin or workspace owner")


def authorize_project_action(
    ctx: TenantContext,
    *,
    project_tenant_id: str,
    membership: ProjectMember | None,
    minimum_role: ProjectRole,
) -> None:
    if project_tenant_id != ctx.tenant_id:
        raise AuthorizationError("Cross-tenant project access denied")
    if ctx.role is TenantRole.ORG_ADMIN:
        return
    if membership is None or membership.tenant_id != ctx.tenant_id:
        raise AuthorizationError("Principal is not a member of this project")
    rank = {ProjectRole.VIEWER: 1, ProjectRole.EDITOR: 2, ProjectRole.PROJECT_ADMIN: 3}
    if rank[membership.role] < rank[minimum_role]:
        raise AuthorizationError(f"Project role '{membership.role}' insufficient; requires '{minimum_role}'")


def authorize_credential_permission(
    ctx: TenantContext,
    credential: CredentialMetadata,
    permission: CredentialPermission,
    grants: Iterable[CredentialGrant] = (),
) -> None:
    if credential.tenant_id != ctx.tenant_id:
        raise AuthorizationError("Cross-tenant credential access denied")
    if credential.is_revoked and permission not in {CredentialPermission.DISCOVER, CredentialPermission.REVOKE}:
        raise AuthorizationError(f"Credential '{credential.credential_id}' has been revoked")

    # Hard invariant: REVEAL is NEVER granted implicitly (even to org_admin or USE holders).
    if permission is CredentialPermission.REVEAL:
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

    if credential.scope is CredentialScope.PERSONAL:
        if credential.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Personal credential belongs exclusively to its owner")
        return

    if ctx.role is TenantRole.ORG_ADMIN or credential.owner_principal_id == ctx.principal_id:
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
