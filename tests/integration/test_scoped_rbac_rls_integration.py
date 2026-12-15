"""Real PostgreSQL 17 RLS & Scoped RBAC integration tests for M1."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from apps.api.settings import PlatformSettings
from packages.platform_core.adapters.postgres.audit import PostgresAuditRepository
from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.adapters.postgres.identity import PostgresPrincipalRepository
from packages.platform_core.adapters.postgres.policies import PostgresPolicyRepository
from packages.platform_core.adapters.postgres.projects import PostgresProjectRepository, PostgresWorkspaceRepository
from packages.platform_core.adapters.postgres.tenants import PostgresTenantRepository
from packages.platform_core.application.policy_service import PolicyService
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.domain.identity import AuthorizationError, Principal
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext, TenantRole


@pytest.fixture()
def pg_env():
    cfg = PlatformSettings()
    db = PostgresDatabase(cfg.pg_app_url)
    principals = PostgresPrincipalRepository(db)
    tenants = PostgresTenantRepository(db)
    workspaces = PostgresWorkspaceRepository(db)
    projects = PostgresProjectRepository(db)
    audits = PostgresAuditRepository(db)
    policies = PolicyService(repo=PostgresPolicyRepository(db), projects=projects, audits=audits)
    tenancy = TenancyService(
        tenants=tenants,
        workspaces=workspaces,
        projects=projects,
        audits=audits,
        policy_service=policies,
    )
    yield {
        "db": db,
        "principals": principals,
        "tenants": tenants,
        "workspaces": workspaces,
        "projects": projects,
        "policies": policies,
        "tenancy": tenancy,
    }
    db.dispose()


def _mk_principal(principals: PostgresPrincipalRepository, label: str) -> Principal:
    tag = uuid.uuid4().hex[:8]
    return principals.upsert_principal(
        Principal(
            principal_id=f"usr_{uuid.uuid4().hex[:20]}",
            oidc_subject=f"sub-{label}-{tag}",
            email=f"{label}-{tag}@example.com",
            display_name=label,
        )
    )


def test_m1_org_and_project_rbac_rls_and_revocation_e2e(pg_env) -> None:
    db: PostgresDatabase = pg_env["db"]
    principals: PostgresPrincipalRepository = pg_env["principals"]
    tenancy: TenancyService = pg_env["tenancy"]
    policies: PolicyService = pg_env["policies"]

    zhang = _mk_principal(principals, "zhang")
    lisi = _mk_principal(principals, "lisi")
    wang = _mk_principal(principals, "wang")

    # 1. Zhang creates organization -> automatically becomes ORG_OWNER
    slug = f"org-{uuid.uuid4().hex[:8]}"
    tenant, ctx_zhang, _ws_z = tenancy.create_tenant(zhang, name="Acme R&D", slug=slug)
    assert ctx_zhang.role is TenantRole.ORG_OWNER
    assert tenant.is_personal is False

    # Add Li Si (member) and Wang Wu (member)
    tenancy.add_member(ctx_zhang, target_principal_id=lisi.principal_id, role=TenantRole.MEMBER)
    tenancy.add_member(ctx_zhang, target_principal_id=wang.principal_id, role=TenantRole.MEMBER)
    ctx_lisi = TenantContext(tenant_id=tenant.tenant_id, principal_id=lisi.principal_id, role=TenantRole.MEMBER)
    ctx_wang = TenantContext(tenant_id=tenant.tenant_id, principal_id=wang.principal_id, role=TenantRole.MEMBER)

    # Create a team workspace (verifies fixed workspaces_insert RLS works for org_owner!)
    team_ws = tenancy.create_team_workspace(ctx_zhang, name="Engineering")

    # 2. Ordinary member Li Si CAN create a project inside Team Workspace & becomes PROJECT_OWNER
    proj_b = tenancy.create_project(ctx_lisi, workspace_id=team_ws.workspace_id, name="Data Analytics")
    pm_lisi = tenancy.get_project_member(ctx_lisi, proj_b.project_id, lisi.principal_id)
    assert pm_lisi is not None and pm_lisi.role is ProjectRole.PROJECT_OWNER

    # When org policy disables allow_member_project_creation, ordinary member is blocked
    policies.update_org_policy(ctx_zhang, allow_member_project_creation=False)
    with pytest.raises(AuthorizationError):
        tenancy.create_project(ctx_wang, workspace_id=team_ws.workspace_id, name="Blocked Project")
    policies.update_org_policy(ctx_zhang, allow_member_project_creation=True)

    # 3. Org Owner Zhang San is NOT a member of Project B:
    #    - list_projects returns [] (no implicit business access)
    #    - get_project raises AuthorizationError
    #    - list_governance_project_directory DOES show Project B metadata!
    assert tenancy.list_projects(ctx_zhang) == []
    with pytest.raises(AuthorizationError):
        tenancy.get_project(ctx_zhang, proj_b.project_id)
    directory = tenancy.list_governance_project_directory(ctx_zhang)
    assert any(d["project_id"] == proj_b.project_id and d["my_project_role"] is None for d in directory)

    # 4. Li Si invites Wang Wu as Viewer & Zhang San as Editor -> verify project role boundaries
    tenancy.add_project_member(ctx_lisi, project_id=proj_b.project_id, target_principal_id=wang.principal_id, role=ProjectRole.VIEWER)
    tenancy.add_project_member(ctx_lisi, project_id=proj_b.project_id, target_principal_id=zhang.principal_id, role=ProjectRole.EDITOR)

    # Last project_owner guard: Li Si cannot demote or remove self
    with pytest.raises(ValueError, match="last project owner"):
        tenancy.update_project_member_role(
            ctx_lisi, project_id=proj_b.project_id, target_principal_id=lisi.principal_id, role=ProjectRole.PROJECT_ADMIN
        )
    with pytest.raises(ValueError, match="last project owner"):
        tenancy.remove_project_member(ctx_lisi, project_id=proj_b.project_id, target_principal_id=lisi.principal_id)

    # Last org_owner guard: Zhang cannot demote or remove self
    with pytest.raises(ValueError, match="last organization owner"):
        tenancy.update_member_role(ctx_zhang, target_principal_id=zhang.principal_id, role=TenantRole.ORG_ADMIN)
    with pytest.raises(ValueError, match="last organization owner"):
        tenancy.remove_member(ctx_zhang, target_principal_id=zhang.principal_id)

    # 5. PostgreSQL 17 RLS isolation for project-scoped knowledge, workflow, and resource_links
    proj_a = tenancy.create_project(ctx_wang, workspace_id=team_ws.workspace_id, name="Project Alpha")
    spc_b = f"spc_{uuid.uuid4().hex[:12]}"
    wf_b = f"wf_{uuid.uuid4().hex[:12]}"
    with db.tenant_transaction(ctx_lisi) as conn:
        conn.execute(
            text(
                "INSERT INTO knowledge.spaces (tenant_id, principal_id, space_id, name, visibility, project_id) "
                "VALUES (:tid, :pid, :sid, 'Project B Docs', 'project', :proj)"
            ),
            {"tid": tenant.tenant_id, "pid": lisi.principal_id, "sid": spc_b, "proj": proj_b.project_id},
        )
        conn.execute(
            text(
                "INSERT INTO workflow.workflows (workflow_id, tenant_id, workspace_id, project_id, owner_principal_id, visibility, name, draft_dsl) "
                "VALUES (:wid, :tid, :ws, :proj, :owner, 'project', 'Project B Pipeline', '{}'::jsonb)"
            ),
            {
                "wid": wf_b,
                "tid": tenant.tenant_id,
                "ws": team_ws.workspace_id,
                "proj": proj_b.project_id,
                "owner": lisi.principal_id,
            },
        )
        # Active schedule owned & executed by Li Si
        conn.execute(
            text(
                "INSERT INTO workflow.versions (version_id, tenant_id, workflow_id, version_num, dsl, dsl_hash, created_by) "
                "VALUES (:vid, :tid, :wid, 1, '{}'::jsonb, 'hash1', :owner)"
            ),
            {"vid": f"wfv_{uuid.uuid4().hex[:12]}", "tid": tenant.tenant_id, "wid": wf_b, "owner": lisi.principal_id},
        )
        ver_id = conn.execute(
            text("SELECT version_id FROM workflow.versions WHERE workflow_id = :wid"), {"wid": wf_b}
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO workflow.schedules (schedule_id, tenant_id, workflow_id, version_id, workspace_id, "
                "owner_principal_id, execution_principal_id, name, schedule_type, cron_expr, status) "
                "VALUES (:sid, :tid, :wid, :vid, :ws, :owner, :owner, 'Daily B', 'cron', '0 9 * * *', 'active')"
            ),
            {
                "sid": f"wfs_{uuid.uuid4().hex[:12]}",
                "tid": tenant.tenant_id,
                "wid": wf_b,
                "vid": ver_id,
                "ws": team_ws.workspace_id,
                "owner": lisi.principal_id,
            },
        )

    # Remove Wang from Project B -> Wang (member of Project A only) CANNOT see Project B's KB or Workflow under RLS!
    tenancy.remove_project_member(ctx_lisi, project_id=proj_b.project_id, target_principal_id=wang.principal_id)
    with db.tenant_transaction(ctx_wang) as conn:
        assert conn.execute(text("SELECT space_id FROM knowledge.spaces WHERE space_id = :sid"), {"sid": spc_b}).first() is None
        assert conn.execute(text("SELECT workflow_id FROM workflow.workflows WHERE workflow_id = :wid"), {"wid": wf_b}).first() is None

    # Link Project B's KB to Project A with EMPTY granted_actions -> STILL invisible under RLS!
    link_id = f"lnk_{uuid.uuid4().hex[:16]}"
    with db.tenant_transaction(ctx_wang) as conn:
        conn.execute(
            text(
                "INSERT INTO governance.resource_links (link_id, tenant_id, resource_type, resource_id, target_project_id, granted_actions, created_by) "
                "VALUES (:lid, :tid, 'knowledge_space', :rid, :tproj, ARRAY[]::TEXT[], :by)"
            ),
            {"lid": link_id, "tid": tenant.tenant_id, "rid": spc_b, "tproj": proj_a.project_id, "by": wang.principal_id},
        )
        assert conn.execute(text("SELECT space_id FROM knowledge.spaces WHERE space_id = :sid"), {"sid": spc_b}).first() is None

        # Grant 'read' on the link -> NOW visible to Project A member Wang Wu under RLS!
        conn.execute(
            text("UPDATE governance.resource_links SET granted_actions = ARRAY['read']::TEXT[] WHERE link_id = :lid"),
            {"lid": link_id},
        )
        assert conn.execute(text("SELECT space_id FROM knowledge.spaces WHERE space_id = :sid"), {"sid": spc_b}).scalar_one() == spc_b

    # 6. Project policy monotonic tightening enforced at service + DB RLS
    policies.update_org_policy(ctx_zhang, allow_personal_connectors=False, max_workflow_loop_iterations=5)
    with pytest.raises(AuthorizationError):
        policies.update_project_policy(ctx_lisi, proj_b.project_id, allow_personal_connectors=True)
    saved_pp = policies.update_project_policy(ctx_lisi, proj_b.project_id, allow_personal_connectors=False, max_workflow_loop_iterations=3)
    assert saved_pp.max_workflow_loop_iterations == 3

    # 7. Removing org member Li Si (sole owner of Project B):
    #    - pauses Li Si's active schedule with paused_reason='principal_revoked'
    #    - removes Li Si from Project B
    #    - preserves Project B and flags pending_owner_reassignment = True!
    #    - Org Owner Zhang San can then governance-reassign Project B ownership to Wang Wu
    removal = tenancy.remove_member(ctx_zhang, target_principal_id=lisi.principal_id)
    assert removal["removed"] is True
    assert proj_b.project_id in removal["pending_reassignment_projects"]
    assert removal["paused_schedules"] == 1

    directory_after = tenancy.list_governance_project_directory(ctx_zhang)
    pb_meta = next(d for d in directory_after if d["project_id"] == proj_b.project_id)
    assert pb_meta["pending_owner_reassignment"] is True

    with db.tenant_transaction(ctx_zhang) as conn:
        sched_row = conn.execute(
            text("SELECT status, paused_reason FROM workflow.schedules WHERE workflow_id = :wid"),
            {"wid": wf_b},
        ).mappings().one()
        assert sched_row["status"] == "paused"
        assert sched_row["paused_reason"] == "principal_revoked"

    reassigned = tenancy.governance_reassign_project_owner(
        ctx_zhang, project_id=proj_b.project_id, new_owner_principal_id=wang.principal_id
    )
    assert reassigned.role is ProjectRole.PROJECT_OWNER
    assert tenancy.get_project(ctx_wang, proj_b.project_id).pending_owner_reassignment is False

    # Cleanup test tenant cleanly
    assert tenancy.delete_tenant(ctx_zhang) is True
