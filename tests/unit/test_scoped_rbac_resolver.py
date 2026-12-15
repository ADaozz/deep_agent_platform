"""Unit tests for M1 Scoped Multi-Level RBAC, ResourceScope, ResourceLinks, Policies, and Attenuation."""

from __future__ import annotations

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
    AuthorizationResolver,
    authorize_credential_permission,
    authorize_project_action,
)
from packages.platform_core.domain.scope import (
    EffectiveCapabilityEnvelope,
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
    merge_policies,
    validate_project_policy_override,
)
from packages.platform_core.domain.tenancy import (
    ProjectMember,
    ProjectRole,
    TenantContext,
    TenantRole,
)


def _ctx(principal: str, role: TenantRole, tenant: str = "ten_acme") -> TenantContext:
    return TenantContext(tenant_id=tenant, principal_id=principal, role=role)


def _pm(project_id: str, principal: str, role: ProjectRole, tenant: str = "ten_acme") -> ProjectMember:
    return ProjectMember(project_id=project_id, tenant_id=tenant, principal_id=principal, role=role)


def test_resource_scope_fail_closed_never_falls_back_to_personal() -> None:
    with pytest.raises(ValueError):
        ResourceScope.from_record(scope_value=None, tenant_id="ten_acme", owner_principal_id="usr_1")
    with pytest.raises(ValueError):
        ResourceScope.from_record(scope_value="", tenant_id="ten_acme", owner_principal_id="usr_1")
    with pytest.raises(ValueError):
        ResourceScope.from_record(scope_value="project", tenant_id="ten_acme", project_id=None)
    with pytest.raises(ValueError):
        ResourceScope.from_record(scope_value="personal", tenant_id="ten_acme", owner_principal_id=None)
    with pytest.raises(ValueError):
        ResourceScope.from_record(scope_value="unknown", tenant_id="ten_acme", owner_principal_id="usr_1")

    ok = ResourceScope.from_record(scope_value="project", tenant_id="ten_acme", project_id="prj_a")
    assert ok.scope_type is ScopeType.PROJECT
    assert ok.project_id == "prj_a"


def test_org_rbac_owner_vs_admin_vs_member_hierarchy() -> None:
    owner = _ctx("usr_zhang", TenantRole.ORG_OWNER)
    admin = _ctx("usr_admin", TenantRole.ORG_ADMIN)
    member = _ctx("usr_li", TenantRole.MEMBER)

    assert AuthorizationResolver.has_org_permission(owner, OrgPermission.TRANSFER_OWNERSHIP)
    assert AuthorizationResolver.has_org_permission(owner, OrgPermission.DELETE_ORG)
    assert not AuthorizationResolver.has_org_permission(admin, OrgPermission.TRANSFER_OWNERSHIP)
    assert not AuthorizationResolver.has_org_permission(admin, OrgPermission.DELETE_ORG)
    assert AuthorizationResolver.has_org_permission(admin, OrgPermission.MANAGE_MEMBERS)
    assert AuthorizationResolver.has_org_permission(admin, OrgPermission.GOVERN_PROJECTS)

    # Role assignment hierarchy: org_admin cannot promote/demote org_admin or org_owner
    assert AuthorizationResolver.can_assign_org_role(owner, target_current_role=TenantRole.MEMBER, desired_role=TenantRole.ORG_ADMIN)
    assert AuthorizationResolver.can_assign_org_role(owner, target_current_role=TenantRole.ORG_ADMIN, desired_role=TenantRole.ORG_OWNER)
    assert not AuthorizationResolver.can_assign_org_role(admin, target_current_role=TenantRole.MEMBER, desired_role=TenantRole.ORG_ADMIN)
    assert not AuthorizationResolver.can_assign_org_role(admin, target_current_role=TenantRole.ORG_OWNER, desired_role=TenantRole.MEMBER)
    assert AuthorizationResolver.can_assign_org_role(admin, target_current_role=None, desired_role=TenantRole.MEMBER)

    # Member project creation respects org policy
    allow_policy = SecurityPolicy(tenant_id="ten_acme", allow_member_project_creation=True)
    deny_policy = SecurityPolicy(tenant_id="ten_acme", allow_member_project_creation=False)
    assert AuthorizationResolver.has_org_permission(member, OrgPermission.CREATE_PROJECT, org_policy=allow_policy)
    assert not AuthorizationResolver.has_org_permission(member, OrgPermission.CREATE_PROJECT, org_policy=deny_policy)
    assert AuthorizationResolver.has_org_permission(admin, OrgPermission.CREATE_PROJECT, org_policy=deny_policy)


def test_same_user_holds_independent_roles_across_org_and_projects() -> None:
    # Li Si is an ordinary org member, Editor in Project A, Owner in Project B
    lisi = _ctx("usr_lisi", TenantRole.MEMBER)
    zhang = _ctx("usr_zhang", TenantRole.ORG_OWNER)
    pm_a = _pm("prj_a", "usr_lisi", ProjectRole.EDITOR)
    pm_b = _pm("prj_b", "usr_lisi", ProjectRole.PROJECT_OWNER)

    # Li Si can edit workflows in Project A, but cannot manage members or delete Project A
    assert AuthorizationResolver.has_project_permission(
        lisi, project_tenant_id="ten_acme", membership=pm_a, permission=ProjectPermission.EDIT_WORKFLOWS
    )
    assert not AuthorizationResolver.has_project_permission(
        lisi, project_tenant_id="ten_acme", membership=pm_a, permission=ProjectPermission.MANAGE_MEMBERS
    )

    # Li Si has full ownership in Project B
    assert AuthorizationResolver.has_project_permission(
        lisi, project_tenant_id="ten_acme", membership=pm_b, permission=ProjectPermission.DELETE_PROJECT
    )
    assert AuthorizationResolver.has_project_permission(
        lisi, project_tenant_id="ten_acme", membership=pm_b, permission=ProjectPermission.TRANSFER_OWNERSHIP
    )

    # Org Owner Zhang San is NOT a member of Project B -> NO implicit business access!
    with pytest.raises(AuthorizationError):
        authorize_project_action(
            zhang, project_tenant_id="ten_acme", membership=None, minimum_role=ProjectRole.VIEWER
        )
    # Explicit governance flag allows ONLY enterprise governance paths
    authorize_project_action(
        zhang,
        project_tenant_id="ten_acme",
        membership=None,
        minimum_role=ProjectRole.PROJECT_OWNER,
        allow_org_governance=True,
    )


def test_multi_project_resource_link_requires_explicit_granted_actions() -> None:
    wang = _ctx("usr_wang", TenantRole.MEMBER)
    pm_b_editor = _pm("prj_b", "usr_wang", ProjectRole.EDITOR)
    pm_b_viewer = _pm("prj_b", "usr_wang", ProjectRole.VIEWER)
    kb_scope_a = ResourceScope.project("ten_acme", "prj_a")

    # Link exists with EMPTY granted_actions -> reference does NOT auto-grant access
    ref_only_link = ResourceLink(
        link_id="lnk_1",
        tenant_id="ten_acme",
        resource_type=ResourceType.KNOWLEDGE_SPACE,
        resource_id="spc_a",
        target_project_id="prj_b",
        granted_actions=frozenset(),
    )
    with pytest.raises(AuthorizationError):
        AuthorizationResolver.authorize_resource_action(
            wang,
            resource_scope=kb_scope_a,
            resource_type=ResourceType.KNOWLEDGE_SPACE,
            action=ResourceAction.READ,
            caller_project_memberships={"prj_b": pm_b_editor},
            resource_links=[ref_only_link],
        )

    # Link explicitly grants READ + USE -> Editor in Project B can READ & USE, NOT MANAGE/SHARE/REVEAL
    auth_link = ResourceLink(
        link_id="lnk_2",
        tenant_id="ten_acme",
        resource_type=ResourceType.KNOWLEDGE_SPACE,
        resource_id="spc_a",
        target_project_id="prj_b",
        granted_actions=frozenset({ResourceAction.READ, ResourceAction.USE}),
    )
    AuthorizationResolver.authorize_resource_action(
        wang,
        resource_scope=kb_scope_a,
        resource_type=ResourceType.KNOWLEDGE_SPACE,
        action=ResourceAction.USE,
        caller_project_memberships={"prj_b": pm_b_editor},
        resource_links=[auth_link],
    )
    # Viewer in Project B can READ (within role) but CANNOT USE (outside viewer role)
    AuthorizationResolver.authorize_resource_action(
        wang,
        resource_scope=kb_scope_a,
        resource_type=ResourceType.KNOWLEDGE_SPACE,
        action=ResourceAction.READ,
        caller_project_memberships={"prj_b": pm_b_viewer},
        resource_links=[auth_link],
    )
    with pytest.raises(AuthorizationError):
        AuthorizationResolver.authorize_resource_action(
            wang,
            resource_scope=kb_scope_a,
            resource_type=ResourceType.KNOWLEDGE_SPACE,
            action=ResourceAction.USE,
            caller_project_memberships={"prj_b": pm_b_viewer},
            resource_links=[auth_link],
        )
    # Links NEVER delegate MANAGE or SHARE
    with pytest.raises(AuthorizationError):
        AuthorizationResolver.authorize_resource_action(
            wang,
            resource_scope=kb_scope_a,
            resource_type=ResourceType.KNOWLEDGE_SPACE,
            action=ResourceAction.MANAGE,
            caller_project_memberships={"prj_b": pm_b_editor},
            resource_links=[auth_link],
        )


def test_privacy_walls_and_credential_use_reveal_separation() -> None:
    org_owner = _ctx("usr_zhang", TenantRole.ORG_OWNER)
    proj_owner = _ctx("usr_lisi", TenantRole.MEMBER)
    editor = _ctx("usr_wang", TenantRole.MEMBER)

    # Org owner and Project owner CANNOT read another user's private conversation or personal credential
    wang_conv_scope = ResourceScope.personal("ten_acme", "usr_wang")
    for outsider in (org_owner, proj_owner):
        with pytest.raises(AuthorizationError):
            AuthorizationResolver.authorize_resource_action(
                outsider,
                resource_scope=wang_conv_scope,
                resource_type=ResourceType.CONVERSATION,
                action=ResourceAction.READ,
            )

    proj_cred = CredentialMetadata(
        credential_id="cred_ssh_dev",
        tenant_id="ten_acme",
        owner_principal_id="usr_lisi",
        name="Dev SSH Key",
        credential_type=CredentialType.SSH_KEY,
        scope=CredentialScope.PROJECT,
        vault_path="tenants/ten_acme/credentials/cred_ssh_dev",
        project_id="prj_b",
    )
    # Editor in Project B can USE dev SSH credential, CANNOT MANAGE or REVEAL
    pm_editor = _pm("prj_b", "usr_wang", ProjectRole.EDITOR)
    authorize_credential_permission(editor, proj_cred, CredentialPermission.USE, project_membership=pm_editor)
    with pytest.raises(AuthorizationError):
        authorize_credential_permission(editor, proj_cred, CredentialPermission.MANAGE, project_membership=pm_editor)
    with pytest.raises(AuthorizationError):
        authorize_credential_permission(editor, proj_cred, CredentialPermission.REVEAL, project_membership=pm_editor)

    # Project Owner can MANAGE project credential, still CANNOT REVEAL without explicit REVEAL grant (and NEVER in runtime)
    pm_owner = _pm("prj_b", "usr_lisi", ProjectRole.PROJECT_OWNER)
    authorize_credential_permission(proj_owner, proj_cred, CredentialPermission.MANAGE, project_membership=pm_owner)
    with pytest.raises(AuthorizationError):
        authorize_credential_permission(proj_owner, proj_cred, CredentialPermission.REVEAL, project_membership=pm_owner)
    reveal_grant = CredentialGrant(
        grant_id="cgr_1",
        tenant_id="ten_acme",
        credential_id="cred_ssh_dev",
        grantee_principal_id="usr_lisi",
        permissions=frozenset({CredentialPermission.REVEAL}),
    )
    with pytest.raises(AuthorizationError):
        authorize_credential_permission(
            proj_owner,
            proj_cred,
            CredentialPermission.REVEAL,
            grants=[reveal_grant],
            project_membership=pm_owner,
            is_runtime_execution=True,
        )

    # Org Owner who is NOT a member of Project B gets NO implicit access to Project B credentials
    with pytest.raises(AuthorizationError):
        authorize_credential_permission(org_owner, proj_cred, CredentialPermission.USE, project_membership=None)


def test_policy_monotonic_tightening_and_runtime_attenuation() -> None:
    org_policy = SecurityPolicy(
        tenant_id="ten_acme",
        scope_type=ScopeType.ORGANIZATION,
        allow_personal_connectors=False,
        allow_stdio_mcp=False,
        allowed_model_ids=("deepseek-v4.1-flash", "gpt-6.2"),
        blocked_tool_patterns=("prod_*",),
        max_workflow_loop_iterations=6,
    )
    # Project attempts to relax org bans -> REJECTED
    bad_relax = SecurityPolicy(
        tenant_id="ten_acme",
        scope_type=ScopeType.PROJECT,
        project_id="prj_b",
        allow_personal_connectors=True,
        max_workflow_loop_iterations=6,
    )
    with pytest.raises(PermissionError):
        validate_project_policy_override(org_policy, bad_relax)

    bad_model = SecurityPolicy(
        tenant_id="ten_acme",
        scope_type=ScopeType.PROJECT,
        project_id="prj_b",
        allow_personal_connectors=False,
        allowed_model_ids=("deepseek-v4.1-flash", "unapproved-model"),
        max_workflow_loop_iterations=6,
    )
    with pytest.raises(PermissionError):
        validate_project_policy_override(org_policy, bad_model)

    # Valid tighter project policy -> ACCEPTED & intersected
    tight_proj = SecurityPolicy(
        tenant_id="ten_acme",
        scope_type=ScopeType.PROJECT,
        project_id="prj_b",
        allow_personal_connectors=False,
        allow_stdio_mcp=False,
        allowed_model_ids=("deepseek-v4.1-flash",),
        blocked_tool_patterns=("delete_*",),
        max_workflow_loop_iterations=4,
    )
    validate_project_policy_override(org_policy, tight_proj)
    eff = merge_policies(org_policy, tight_proj)
    assert eff.allowed_model_ids == frozenset({"deepseek-v4.1-flash"})
    assert eff.blocked_tool_patterns == frozenset({"prod_*", "delete_*"})
    assert eff.max_workflow_loop_iterations == 4

    # Nested execution attenuation: parent has only READ + spc_1; child tries to request EDIT + spc_1,spc_2
    lisi = _ctx("usr_lisi", TenantRole.MEMBER)
    pm_owner = _pm("prj_b", "usr_lisi", ProjectRole.PROJECT_OWNER)
    parent_env = EffectiveCapabilityEnvelope(
        tenant_id="ten_acme",
        scope_type=ScopeType.PROJECT,
        project_id="prj_b",
        allowed_actions=frozenset({ResourceAction.DISCOVER, ResourceAction.READ}),
        allowed_knowledge_space_ids=frozenset({"spc_1"}),
        allowed_model_ids=frozenset({"deepseek-v4.1-flash"}),
        blocked_tool_patterns=frozenset({"shell_*"}),
        allow_personal_memory=False,
    )
    parent_exec = ExecutionAuthContext(
        tenant_id="ten_acme",
        initiator_principal_id="usr_lisi",
        executor_principal_id="usr_lisi",
        resource_scope=ResourceScope.project("ten_acme", "prj_b"),
        execution_source=ExecutionSource.GROUP,
        group_id="grp_1",
    )
    child_exec = parent_exec.derive_child(
        execution_source=ExecutionSource.WORKFLOW,
        parent_run_id="run_parent",
        parent_envelope=parent_env,
        workflow_id="wf_1",
    )
    child_env = AuthorizationResolver.resolve_effective_envelope(
        lisi,
        execution_ctx=child_exec,
        project_membership=pm_owner,
        org_policy=org_policy,
        project_policy=tight_proj,
        allowed_knowledge_space_ids={"spc_1", "spc_2"},
    )
    assert ResourceAction.EDIT not in child_env.allowed_actions
    assert child_env.allowed_knowledge_space_ids == frozenset({"spc_1"})
    assert "shell_*" in child_env.blocked_tool_patterns
    assert "prod_*" in child_env.blocked_tool_patterns
    assert child_env.allow_personal_memory is False
    assert child_env.allow_credential_reveal is False


def test_project_permissions_are_bound_to_the_current_principal() -> None:
    from packages.platform_core.domain.rbac import authorize_project_action

    actor = _ctx("usr_1", TenantRole.MEMBER)
    other = _pm("project", "usr_2", ProjectRole.PROJECT_OWNER)
    assert not AuthorizationResolver.has_project_permission(
        actor, project_tenant_id=actor.tenant_id, membership=other, permission=ProjectPermission.MANAGE_MEMBERS,
    )
    with pytest.raises(AuthorizationError):
        authorize_project_action(
            actor, project_tenant_id=actor.tenant_id, membership=other, minimum_role=ProjectRole.VIEWER,
        )
