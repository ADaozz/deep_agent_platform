"""Pure platform domain layer."""

from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.credentials import (
    CredentialGrant,
    CredentialMetadata,
    CredentialPermission,
    CredentialScope,
    CredentialType,
)
from packages.platform_core.domain.identity import (
    AuthClaims,
    AuthenticationError,
    AuthorizationError,
    Principal,
    ResourceNotFoundError,
)
from packages.platform_core.domain.rbac import (
    authorize_credential_permission,
    authorize_project_action,
    authorize_workspace_access,
    require_org_admin,
)
from packages.platform_core.domain.tenancy import (
    Membership,
    Project,
    ProjectMember,
    ProjectRole,
    Tenant,
    TenantContext,
    TenantRole,
    Workspace,
    WorkspaceKind,
)

__all__ = [
    "AuditEvent",
    "AuditOutcome",
    "AuthClaims",
    "AuthenticationError",
    "AuthorizationError",
    "CredentialGrant",
    "CredentialMetadata",
    "CredentialPermission",
    "CredentialScope",
    "CredentialType",
    "Membership",
    "Principal",
    "Project",
    "ProjectMember",
    "ProjectRole",
    "ResourceNotFoundError",
    "Tenant",
    "TenantContext",
    "TenantRole",
    "Workspace",
    "WorkspaceKind",
    "authorize_credential_permission",
    "authorize_project_action",
    "authorize_workspace_access",
    "require_org_admin",
]
