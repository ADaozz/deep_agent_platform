"""Pure unit tests for Domain RBAC & Clean Architecture dependency direction."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from packages.platform_core.domain.credentials import (
    CredentialGrant,
    CredentialMetadata,
    CredentialPermission,
    CredentialScope,
    CredentialType,
)
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.rbac import (
    authorize_credential_permission,
    authorize_project_action,
    authorize_workspace_access,
    require_org_admin,
)
from packages.platform_core.domain.tenancy import (
    ProjectMember,
    ProjectRole,
    TenantContext,
    TenantRole,
    Workspace,
    WorkspaceKind,
)

FORBIDDEN_DOMAIN_IMPORTS = frozenset({"sqlalchemy", "fastapi", "redis", "boto3", "httpx", "jwt", "psycopg", "temporalio"})


def test_domain_layer_has_zero_infrastructure_dependencies() -> None:
    domain_dir = Path(__file__).resolve().parents[2] / "packages" / "platform_core" / "domain"
    for py_file in domain_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in FORBIDDEN_DOMAIN_IMPORTS, f"{py_file.name} imports forbidden {root}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root not in FORBIDDEN_DOMAIN_IMPORTS, f"{py_file.name} imports forbidden {root}"


def test_personal_workspace_private_even_from_org_admin() -> None:
    admin_ctx = TenantContext(tenant_id="ten_a", principal_id="usr_alice", role=TenantRole.ORG_ADMIN)
    bob_personal = Workspace(
        workspace_id="ws_bob",
        tenant_id="ten_a",
        name="Personal Workspace",
        kind=WorkspaceKind.PERSONAL,
        owner_principal_id="usr_bob",
    )
    with pytest.raises(AuthorizationError, match="strictly private"):
        authorize_workspace_access(admin_ctx, bob_personal, write=False)


def test_org_admin_requirement_blocks_member() -> None:
    member_ctx = TenantContext(tenant_id="ten_a", principal_id="usr_bob", role=TenantRole.MEMBER)
    with pytest.raises(AuthorizationError, match="org_admin"):
        require_org_admin(member_ctx, action="workspace.create_team")


def test_project_role_hierarchy() -> None:
    bob_ctx = TenantContext(tenant_id="ten_a", principal_id="usr_bob", role=TenantRole.MEMBER)
    viewer = ProjectMember(project_id="p1", tenant_id="ten_a", principal_id="usr_bob", role=ProjectRole.VIEWER)
    authorize_project_action(bob_ctx, project_tenant_id="ten_a", membership=viewer, minimum_role=ProjectRole.VIEWER)
    with pytest.raises(AuthorizationError, match="insufficient"):
        authorize_project_action(bob_ctx, project_tenant_id="ten_a", membership=viewer, minimum_role=ProjectRole.EDITOR)


def test_credential_use_does_not_imply_reveal() -> None:
    bob_ctx = TenantContext(tenant_id="ten_a", principal_id="usr_bob", role=TenantRole.MEMBER)
    admin_ctx = TenantContext(tenant_id="ten_a", principal_id="usr_alice", role=TenantRole.ORG_ADMIN)
    cred = CredentialMetadata(
        credential_id="cred_1",
        tenant_id="ten_a",
        owner_principal_id="usr_alice",
        name="github-token",
        credential_type=CredentialType.API_KEY,
        scope=CredentialScope.ORGANIZATION,
        vault_path="tenants/ten_a/credentials/cred_1",
    )
    grant = CredentialGrant(
        grant_id="g1",
        tenant_id="ten_a",
        credential_id="cred_1",
        grantee_principal_id="usr_bob",
        permissions=frozenset({CredentialPermission.DISCOVER, CredentialPermission.USE}),
    )
    # Bob can USE...
    authorize_credential_permission(bob_ctx, cred, CredentialPermission.USE, [grant])
    # ...but neither Bob nor even org_admin Alice can REVEAL by default.
    with pytest.raises(AuthorizationError, match="REVEAL"):
        authorize_credential_permission(bob_ctx, cred, CredentialPermission.REVEAL, [grant])
    with pytest.raises(AuthorizationError, match="REVEAL"):
        authorize_credential_permission(admin_ctx, cred, CredentialPermission.REVEAL, [grant])
