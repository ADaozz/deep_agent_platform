"""Real PostgreSQL 17 + OpenBao integration tests for M2 Resource Scopes, Multi-Project Links, and Policy Enforcement."""

from __future__ import annotations

import uuid

import pytest

from apps.api.settings import PlatformSettings
from packages.platform_core.adapters.openbao.vault import OpenBaoVaultAdapter
from packages.platform_core.adapters.postgres.audit import PostgresAuditRepository
from packages.platform_core.adapters.postgres.connectors import PostgresConnectorRepository
from packages.platform_core.adapters.postgres.credentials import PostgresCredentialRepository
from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.adapters.postgres.identity import PostgresPrincipalRepository
from packages.platform_core.adapters.postgres.knowledge import KnowledgeIndex
from packages.platform_core.adapters.postgres.policies import PostgresPolicyRepository
from packages.platform_core.adapters.postgres.projects import PostgresProjectRepository, PostgresWorkspaceRepository
from packages.platform_core.adapters.postgres.resource_links import PostgresResourceLinkRepository
from packages.platform_core.adapters.postgres.tenants import PostgresTenantRepository
from packages.platform_core.adapters.postgres.workflows import PostgresWorkflowRepository
from packages.platform_core.application.connector_service import ConnectorService
from packages.platform_core.application.knowledge_service import KnowledgeService
from packages.platform_core.application.policy_service import PolicyService
from packages.platform_core.application.resource_link_service import ResourceLinkService
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.application.vault_service import CredentialVaultService
from packages.platform_core.application.workflow_service import WorkflowService
from packages.platform_core.domain.connectors import (
    ConnectorAuthMode,
    ConnectorAuthType,
    ConnectorScope,
    ConnectorTransport,
)
from packages.platform_core.domain.credentials import CredentialScope, CredentialType
from packages.platform_core.domain.identity import AuthorizationError, Principal
from packages.platform_core.domain.scope import ResourceAction, ResourceType
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext, TenantRole


@pytest.fixture()
def m2_env():
    cfg = PlatformSettings()
    db = PostgresDatabase(cfg.pg_app_url)
    vault = OpenBaoVaultAdapter(addr=cfg.openbao_addr, token=cfg.resolved_openbao_token())
    assert vault.health(), "OpenBao must be running and unsealed for real M2 verification"

    principals = PostgresPrincipalRepository(db)
    tenants = PostgresTenantRepository(db)
    workspaces = PostgresWorkspaceRepository(db)
    projects = PostgresProjectRepository(db)
    audits = PostgresAuditRepository(db)
    policies = PolicyService(repo=PostgresPolicyRepository(db), projects=projects, audits=audits)
    tenancy = TenancyService(
        tenants=tenants, workspaces=workspaces, projects=projects, audits=audits, policy_service=policies
    )
    links = ResourceLinkService(repo=PostgresResourceLinkRepository(db), tenancy=tenancy, audits=audits)
    vault_svc = CredentialVaultService(
        credentials=PostgresCredentialRepository(db), vault=vault, audits=audits, tenancy=tenancy
    )
    connectors = ConnectorService(
        repo=PostgresConnectorRepository(db),
        vault_service=vault_svc,
        vault_port=vault,
        tenancy=tenancy,
        audits=audits,
        policy_service=policies,
        resource_links=links,
    )
    knowledge = KnowledgeService(KnowledgeIndex(db), None, None, set(), None, tenancy=tenancy)
    workflows = WorkflowService(
        repo=PostgresWorkflowRepository(db),
        tenancy=tenancy,
        audits=audits,
        agent_run_service=None,
        file_service=None,
        knowledge_service=knowledge,
        connector_service=connectors,
        policy_service=policies,
        resource_links=links,
    )
    yield {
        "db": db,
        "vault": vault,
        "principals": principals,
        "tenancy": tenancy,
        "policies": policies,
        "links": links,
        "vault_svc": vault_svc,
        "connectors": connectors,
        "knowledge": knowledge,
        "workflows": workflows,
    }
    vault.close()
    db.dispose()


def _mk_user(principals: PostgresPrincipalRepository, name: str) -> Principal:
    tag = uuid.uuid4().hex[:8]
    return principals.upsert_principal(
        Principal(
            principal_id=f"usr_{uuid.uuid4().hex[:20]}",
            oidc_subject=f"m2-{name}-{tag}",
            email=f"{name}-{tag}@example.com",
            display_name=name,
        )
    )


def _simple_dsl(name: str) -> dict:
    return {
        "name": name,
        "description": "M2 workflow test",
        "nodes": [
            {"id": "input", "type": "input", "title": "输入"},
            {"id": "output", "type": "output", "title": "输出", "instruction": "{{inputs.text}}"},
        ],
        "edges": [{"source": "input", "target": "output"}],
    }


def test_m2_project_credentials_connectors_knowledge_workflows_and_multi_project_links(m2_env) -> None:
    principals = m2_env["principals"]
    tenancy: TenancyService = m2_env["tenancy"]
    policies: PolicyService = m2_env["policies"]
    links: ResourceLinkService = m2_env["links"]
    vault_svc: CredentialVaultService = m2_env["vault_svc"]
    connectors: ConnectorService = m2_env["connectors"]
    knowledge: KnowledgeService = m2_env["knowledge"]
    workflows: WorkflowService = m2_env["workflows"]

    zhang = _mk_user(principals, "zhang")
    lisi = _mk_user(principals, "lisi")
    wang = _mk_user(principals, "wang")

    tenant, ctx_zhang, _ = tenancy.create_tenant(zhang, name="M2 Tech", slug=f"m2-{uuid.uuid4().hex[:8]}")
    try:
        tenancy.add_member(ctx_zhang, target_principal_id=lisi.principal_id, role=TenantRole.MEMBER)
        tenancy.add_member(ctx_zhang, target_principal_id=wang.principal_id, role=TenantRole.MEMBER)
        ctx_lisi = TenantContext(tenant.tenant_id, lisi.principal_id, TenantRole.MEMBER)
        ctx_wang = TenantContext(tenant.tenant_id, wang.principal_id, TenantRole.MEMBER)
        team_ws = tenancy.create_team_workspace(ctx_zhang, name="R&D")

        # Li Si owns Project A (invites Wang as Viewer); Wang owns Project B (invites Li Si as Project Admin)
        proj_a = tenancy.create_project(ctx_lisi, workspace_id=team_ws.workspace_id, name="Project A")
        tenancy.add_project_member(ctx_lisi, project_id=proj_a.project_id, target_principal_id=wang.principal_id, role=ProjectRole.VIEWER)
        proj_b = tenancy.create_project(ctx_wang, workspace_id=team_ws.workspace_id, name="Project B")
        tenancy.add_project_member(ctx_wang, project_id=proj_b.project_id, target_principal_id=lisi.principal_id, role=ProjectRole.PROJECT_ADMIN)

        # 1. Project-scoped Credential in real OpenBao:
        #    - Viewer Wang CANNOT create project credential in Project A
        #    - Owner Li Si CAN create project credential in Project A
        #    - Li Si can USE it at runtime, CANNOT REVEAL it
        #    - Org Owner Zhang (non-member of Project A) CANNOT see/use it!
        with pytest.raises(AuthorizationError):
            vault_svc.create_credential(
                ctx_wang,
                name="Unauthorized Key",
                credential_type=CredentialType.API_KEY,
                scope=CredentialScope.PROJECT,
                project_id=proj_a.project_id,
                secret_payload={"api_key": "sk-denied"},
            )
        cred_a = vault_svc.create_credential(
            ctx_lisi,
            name="Project A Dev GitLab",
            credential_type=CredentialType.API_KEY,
            scope=CredentialScope.PROJECT,
            project_id=proj_a.project_id,
            secret_payload={"api_key": "glpat-dev-secret-12345"},
        )
        assert vault_svc.resolve_for_runtime_use(ctx_lisi, cred_a.credential_id)["api_key"] == "glpat-dev-secret-12345"
        with pytest.raises(AuthorizationError):
            vault_svc.reveal_secret(ctx_lisi, cred_a.credential_id)
        assert vault_svc.list_credentials(ctx_zhang, project_id=proj_a.project_id) == []

        # Personal credential CANNOT be linked to a project
        pcred = vault_svc.create_credential(
            ctx_lisi,
            name="Li Personal Token",
            credential_type=CredentialType.API_KEY,
            scope=CredentialScope.PERSONAL,
            secret_payload={"api_key": "personal-secret-999"},
        )
        with pytest.raises(AuthorizationError):
            links.create_or_update_link(
                ctx_lisi,
                resource_type=ResourceType.CREDENTIAL,
                resource_id=pcred.credential_id,
                target_project_id=proj_b.project_id,
                granted_actions=[ResourceAction.USE],
            )

        # 2. Project-scoped Connector + Org Security Policy enforcement:
        #    - Li Si creates a project connector for dev GitLab in Project A
        #    - Prod target is blocked automatically by default org blocked_connector_targets ('prod', 'production')
        cdef_dev = connectors.create_definition(
            ctx_lisi,
            scope=ConnectorScope.PROJECT,
            project_id=proj_a.project_id,
            slug="dev_gitlab",
            display_name="Dev GitLab",
            transport=ConnectorTransport.STREAMABLE_HTTP,
            endpoint_url="https://example.com/mcp",
            auth_type=ConnectorAuthType.API_KEY,
        )
        cinst_dev = connectors.create_installation(
            ctx_lisi,
            definition_id=cdef_dev.definition_id,
            scope=ConnectorScope.PROJECT,
            project_id=proj_a.project_id,
            auth_mode=ConnectorAuthMode.ORG_SERVICE_IDENTITY,
            service_credential_id=cred_a.credential_id,
        )
        assert connectors.authorize_runtime(ctx_lisi, cinst_dev.installation_id, project_id=proj_a.project_id) is not None
        # Without explicit ResourceLink, Project B CANNOT use Project A's connector
        assert connectors.authorize_runtime(ctx_wang, cinst_dev.installation_id, project_id=proj_b.project_id) is None

        # Link Project A's connector to Project B with READ only -> STILL cannot USE!
        lk_conn = links.create_or_update_link(
            ctx_lisi,
            resource_type=ResourceType.CONNECTOR,
            resource_id=cinst_dev.installation_id,
            target_project_id=proj_b.project_id,
            granted_actions=[ResourceAction.DISCOVER],
        )
        assert connectors.authorize_runtime(ctx_wang, cinst_dev.installation_id, project_id=proj_b.project_id) is None

        # Only someone with SHARE at the source and management rights at the target may widen the grant.
        actions = [ResourceAction.DISCOVER, ResourceAction.USE]
        with pytest.raises(AuthorizationError):
            links.update_link(ctx_wang, lk_conn.link_id, granted_actions=actions)
        assert links.get_link(ctx_wang, lk_conn.link_id).granted_actions == {ResourceAction.DISCOVER}
        links.update_link(ctx_lisi, lk_conn.link_id, granted_actions=actions)
        assert connectors.authorize_runtime(ctx_wang, cinst_dev.installation_id, project_id=proj_b.project_id) is not None

        # Prod connector is blocked by org policy blocked_connector_targets
        cdef_prod = connectors.create_definition(
            ctx_lisi,
            scope=ConnectorScope.PROJECT,
            project_id=proj_a.project_id,
            slug="prod_ssh",
            display_name="Production SSH",
            transport=ConnectorTransport.STREAMABLE_HTTP,
            endpoint_url="https://example.com/prod-ssh",
            auth_type=ConnectorAuthType.NONE,
        )
        cinst_prod = connectors.create_installation(
            ctx_lisi,
            definition_id=cdef_prod.definition_id,
            scope=ConnectorScope.PROJECT,
            project_id=proj_a.project_id,
            auth_mode=ConnectorAuthMode.NONE,
        )
        assert connectors.authorize_runtime(ctx_lisi, cinst_prod.installation_id, project_id=proj_a.project_id) is None

        # Org policy disabling personal connectors blocks creation immediately
        policies.update_org_policy(ctx_zhang, allow_personal_connectors=False)
        with pytest.raises(AuthorizationError):
            connectors.create_definition(
                ctx_wang,
                scope=ConnectorScope.PERSONAL,
                slug="my_personal_mcp",
                display_name="My Personal MCP",
                transport=ConnectorTransport.STREAMABLE_HTTP,
                endpoint_url="https://example.com/personal",
            )
        policies.update_org_policy(ctx_zhang, allow_personal_connectors=True)

        # 3. Project Knowledge Space + Multi-project Link without copying entity:
        spc_a = knowledge.create_space(ctx_lisi, "Project A Specs", visibility="project", project_id=proj_a.project_id)
        assert spc_a["visibility"] == "project"
        assert spc_a["project_id"] == proj_a.project_id
        # Wang is Viewer in Project A -> can see space; cannot create project space in Project A
        with pytest.raises(AuthorizationError):
            knowledge.create_space(ctx_wang, "Viewer Denied KB", visibility="project", project_id=proj_a.project_id)
        # Link Project A KB into Project B -> Project B's project_spaces now includes it without copying
        links.create_or_update_link(
            ctx_lisi,
            resource_type=ResourceType.KNOWLEDGE_SPACE,
            resource_id=spc_a["space_id"],
            target_project_id=proj_b.project_id,
            granted_actions=[ResourceAction.READ, ResourceAction.USE],
        )
        assert spc_a["space_id"] in knowledge.bound_project_space_ids(ctx_wang, proj_b.project_id)

        # 4. Project Workflow RBAC:
        #    - Owner Li Si creates project workflow in Project A
        #    - Viewer Wang can READ workflow but CANNOT update_draft or execute start_run!
        #    - Non-member Org Owner Zhang CANNOT access Project A workflow!
        wf_a, _rep = workflows.create_workflow(
            ctx_lisi,
            workspace_id=team_ws.workspace_id,
            project_id=proj_a.project_id,
            visibility="project",
            dsl=_simple_dsl("Project A Release Flow"),
        )
        assert workflows.get_workflow(ctx_wang, wf_a.workflow_id).workflow_id == wf_a.workflow_id
        with pytest.raises(AuthorizationError):
            workflows.update_draft(ctx_wang, wf_a.workflow_id, _simple_dsl("Viewer Tamper"))
        with pytest.raises(AuthorizationError):
            workflows.start_run(ctx_wang, wf_a.workflow_id, inputs={"text": "hi"}, trigger_type="test", execute_inline=True)
        # Linking workflow to Project B with USE allows Project B owner Wang to execute it!
        links.create_or_update_link(
            ctx_lisi,
            resource_type=ResourceType.WORKFLOW,
            resource_id=wf_a.workflow_id,
            target_project_id=proj_b.project_id,
            granted_actions=[ResourceAction.READ, ResourceAction.USE],
        )
        summaries_b = workflows.list_workflow_summaries(ctx_wang, project_id=proj_b.project_id)
        assert any(s["workflow"].workflow_id == wf_a.workflow_id and proj_b.project_id in s["linked_project_ids"] for s in summaries_b)

        # Cleanup vault secrets before deleting tenant
        vault_svc.revoke_credential(ctx_lisi, cred_a.credential_id)
        vault_svc.revoke_credential(ctx_lisi, pcred.credential_id)
    finally:
        tenancy.delete_tenant(ctx_zhang)
