"""Scoped Multi-Level RBAC, Security Policies, Multi-Project Resource Links, and Audited RLS.

Revision ID: 0025_scoped_rbac_and_policies
Revises: 0024_group_message_reactions
Create Date: 2026-12-14

Strictly additive migration — never modifies published historical migrations (0001–0024).
Every RLS policy touched below is individually audited and rebuilt without blanket
org_admin/org_owner escalation into project business resources or private user records.
"""

from __future__ import annotations

from alembic import op

revision = "0025_scoped_rbac_and_policies"
down_revision = "0024_group_message_reactions"
branch_labels = None
depends_on = None

_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')"
_PRINCIPAL = "NULLIF(current_setting('app.principal_id', true), '')"

_IS_ORG_ADMIN_OR_OWNER = (
    "EXISTS (SELECT 1 FROM identity.memberships m "
    f"WHERE m.tenant_id = {_TENANT} AND m.principal_id = {_PRINCIPAL} "
    "AND m.role IN ('org_owner', 'org_admin'))"
)


def _is_project_member(project_col: str, roles: tuple[str, ...] | None = None) -> str:
    role_clause = ""
    if roles:
        quoted = ", ".join(f"'{r}'" for r in roles)
        role_clause = f" AND pm.role IN ({quoted})"
    return (
        "EXISTS (SELECT 1 FROM identity.project_members pm "
        f"WHERE pm.tenant_id = {_TENANT} AND pm.project_id = {project_col} "
        f"AND pm.principal_id = {_PRINCIPAL}{role_clause})"
    )


def _has_authorized_resource_link(resource_type: str, resource_id_col: str) -> str:
    """Explicit same-tenant multi-project reference with non-empty read/use/discover grant."""
    return (
        "EXISTS ("
        "SELECT 1 FROM governance.resource_links rl "
        "JOIN identity.project_members pm "
        "  ON pm.tenant_id = rl.tenant_id AND pm.project_id = rl.target_project_id "
        f"WHERE rl.tenant_id = {_TENANT} "
        f"  AND rl.resource_type = '{resource_type}' "
        f"  AND rl.resource_id = {resource_id_col} "
        "  AND rl.revoked_at IS NULL "
        f"  AND pm.principal_id = {_PRINCIPAL} "
        "  AND (rl.granted_actions && ARRAY['discover', 'read', 'use', 'edit']::TEXT[])"
        ")"
    )


def upgrade() -> None:
    # ------------------------------------------------------------------
    # 1. Identity schema: Owner roles, personal tenant flag, handover flag
    # ------------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE identity.tenants
            ADD COLUMN IF NOT EXISTS is_personal BOOLEAN NOT NULL DEFAULT FALSE;
        UPDATE identity.tenants
        SET is_personal = TRUE
        WHERE slug LIKE 'ws-%' OR slug LIKE 'personal-%';
        """
    )

    op.execute(
        """
        ALTER TABLE identity.memberships
            DROP CONSTRAINT IF EXISTS memberships_role_check;
        ALTER TABLE identity.memberships
            ADD CONSTRAINT memberships_role_check
            CHECK (role IN ('org_owner', 'org_admin', 'member'));

        WITH first_admins AS (
            SELECT DISTINCT ON (tenant_id) tenant_id, principal_id
            FROM identity.memberships
            WHERE role = 'org_admin'
            ORDER BY tenant_id, created_at ASC, principal_id ASC
        )
        UPDATE identity.memberships m
        SET role = 'org_owner'
        FROM first_admins fa
        WHERE m.tenant_id = fa.tenant_id
          AND m.principal_id = fa.principal_id
          AND NOT EXISTS (
              SELECT 1 FROM identity.memberships o
              WHERE o.tenant_id = m.tenant_id AND o.role = 'org_owner'
          );
        """
    )

    op.execute(
        """
        ALTER TABLE identity.projects
            ADD COLUMN IF NOT EXISTS pending_owner_reassignment BOOLEAN NOT NULL DEFAULT FALSE;

        ALTER TABLE identity.project_members
            DROP CONSTRAINT IF EXISTS project_members_role_check;
        ALTER TABLE identity.project_members
            ADD CONSTRAINT project_members_role_check
            CHECK (role IN ('project_owner', 'project_admin', 'editor', 'viewer'));

        WITH first_padmins AS (
            SELECT DISTINCT ON (project_id) project_id, principal_id
            FROM identity.project_members
            WHERE role = 'project_admin'
            ORDER BY project_id, created_at ASC, principal_id ASC
        )
        UPDATE identity.project_members pm
        SET role = 'project_owner'
        FROM first_padmins fp
        WHERE pm.project_id = fp.project_id
          AND pm.principal_id = fp.principal_id
          AND NOT EXISTS (
              SELECT 1 FROM identity.project_members o
              WHERE o.project_id = pm.project_id AND o.role = 'project_owner'
          );
        """
    )

    # ------------------------------------------------------------------
    # 2. Governance tables: governance.policies & governance.resource_links
    # ------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE governance.policies (
            policy_id                      TEXT PRIMARY KEY,
            tenant_id                      TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            scope_type                     TEXT NOT NULL CHECK (scope_type IN ('organization', 'project')),
            project_id                     TEXT NULL REFERENCES identity.projects(project_id) ON DELETE CASCADE,
            allow_member_project_creation  BOOLEAN NOT NULL DEFAULT TRUE,
            allow_personal_connectors      BOOLEAN NOT NULL DEFAULT TRUE,
            allow_stdio_mcp                BOOLEAN NOT NULL DEFAULT FALSE,
            allowed_model_ids              JSONB NOT NULL DEFAULT '[]'::jsonb,
            blocked_tool_patterns          JSONB NOT NULL DEFAULT '[]'::jsonb,
            require_approval_tool_patterns JSONB NOT NULL DEFAULT '[]'::jsonb,
            blocked_connector_targets      JSONB NOT NULL DEFAULT '["prod", "production"]'::jsonb,
            enforce_credential_reveal_ban  BOOLEAN NOT NULL DEFAULT TRUE,
            max_workflow_loop_iterations   INTEGER NOT NULL DEFAULT 8
                CHECK (max_workflow_loop_iterations >= 1 AND max_workflow_loop_iterations <= 50),
            updated_by                     TEXT NULL,
            updated_at                     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT policies_scope_project_check CHECK (
                (scope_type = 'organization' AND project_id IS NULL)
                OR (scope_type = 'project' AND project_id IS NOT NULL)
            ),
            CONSTRAINT policies_reveal_ban_check CHECK (enforce_credential_reveal_ban = TRUE)
        );
        CREATE UNIQUE INDEX uq_governance_policies_scope
            ON governance.policies(tenant_id, scope_type, COALESCE(project_id, ''));
        GRANT SELECT, INSERT, UPDATE, DELETE ON governance.policies TO dap_app;
        ALTER TABLE governance.policies ENABLE ROW LEVEL SECURITY;
        ALTER TABLE governance.policies FORCE ROW LEVEL SECURITY;
        """
    )
    op.execute(
        f"""
        CREATE POLICY policies_select ON governance.policies FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                scope_type = 'organization'
                OR (scope_type = 'project' AND {_is_project_member('governance.policies.project_id')})
            )
        );
        CREATE POLICY policies_insert ON governance.policies FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                (scope_type = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope_type = 'project' AND {_is_project_member('governance.policies.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY policies_update ON governance.policies FOR UPDATE USING (
            tenant_id = {_TENANT}
            AND (
                (scope_type = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope_type = 'project' AND {_is_project_member('governance.policies.project_id', ('project_owner', 'project_admin'))})
            )
        ) WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                (scope_type = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope_type = 'project' AND {_is_project_member('governance.policies.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY policies_delete ON governance.policies FOR DELETE USING (
            tenant_id = {_TENANT}
            AND (
                (scope_type = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope_type = 'project' AND {_is_project_member('governance.policies.project_id', ('project_owner', 'project_admin'))})
            )
        );
        """
    )

    op.execute(
        """
        CREATE TABLE governance.resource_links (
            link_id           TEXT PRIMARY KEY,
            tenant_id         TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            resource_type     TEXT NOT NULL CHECK (
                resource_type IN ('knowledge_space', 'skill', 'connector', 'credential', 'model_config', 'group', 'workflow')
            ),
            resource_id       TEXT NOT NULL,
            target_project_id TEXT NOT NULL REFERENCES identity.projects(project_id) ON DELETE CASCADE,
            granted_actions   TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
            pinned_version    TEXT NULL,
            created_by        TEXT NOT NULL,
            revoked_at        TIMESTAMPTZ NULL,
            created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT resource_links_no_reveal_check CHECK (NOT ('reveal' = ANY(granted_actions)))
        );
        CREATE UNIQUE INDEX uq_governance_resource_links_active
            ON governance.resource_links(tenant_id, resource_type, resource_id, target_project_id)
            WHERE revoked_at IS NULL;
        CREATE INDEX idx_governance_resource_links_lookup
            ON governance.resource_links(tenant_id, resource_type, resource_id)
            WHERE revoked_at IS NULL;
        CREATE INDEX idx_governance_resource_links_project
            ON governance.resource_links(tenant_id, target_project_id)
            WHERE revoked_at IS NULL;
        GRANT SELECT, INSERT, UPDATE, DELETE ON governance.resource_links TO dap_app;
        ALTER TABLE governance.resource_links ENABLE ROW LEVEL SECURITY;
        ALTER TABLE governance.resource_links FORCE ROW LEVEL SECURITY;
        """
    )
    op.execute(
        f"""
        CREATE POLICY resource_links_select ON governance.resource_links FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                created_by = {_PRINCIPAL}
                OR {_is_project_member('governance.resource_links.target_project_id')}
                OR {_IS_ORG_ADMIN_OR_OWNER}
            )
        );
        CREATE POLICY resource_links_insert ON governance.resource_links FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                {_is_project_member('governance.resource_links.target_project_id', ('project_owner', 'project_admin'))}
                OR {_IS_ORG_ADMIN_OR_OWNER}
            )
        );
        CREATE POLICY resource_links_update ON governance.resource_links FOR UPDATE USING (
            tenant_id = {_TENANT}
            AND (
                {_is_project_member('governance.resource_links.target_project_id', ('project_owner', 'project_admin'))}
                OR {_IS_ORG_ADMIN_OR_OWNER}
            )
        ) WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                {_is_project_member('governance.resource_links.target_project_id', ('project_owner', 'project_admin'))}
                OR {_IS_ORG_ADMIN_OR_OWNER}
            )
        );
        CREATE POLICY resource_links_delete ON governance.resource_links FOR DELETE USING (
            tenant_id = {_TENANT}
            AND (
                {_is_project_member('governance.resource_links.target_project_id', ('project_owner', 'project_admin'))}
                OR {_IS_ORG_ADMIN_OR_OWNER}
            )
        );
        """
    )

    # ------------------------------------------------------------------
    # 3. Extend resource tables for unified project scope
    # ------------------------------------------------------------------
    op.execute(
        """
        ALTER TABLE knowledge.spaces
            ADD COLUMN IF NOT EXISTS project_id TEXT NULL REFERENCES identity.projects(project_id) ON DELETE CASCADE;
        ALTER TABLE knowledge.spaces
            DROP CONSTRAINT IF EXISTS spaces_visibility_check;
        ALTER TABLE knowledge.spaces
            ADD CONSTRAINT spaces_visibility_check CHECK (visibility IN ('personal', 'project', 'tenant'));
        ALTER TABLE knowledge.spaces
            ADD CONSTRAINT spaces_project_scope_check CHECK (visibility <> 'project' OR project_id IS NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_knowledge_spaces_project
            ON knowledge.spaces(tenant_id, project_id) WHERE project_id IS NOT NULL;
        """
    )

    op.execute(
        """
        ALTER TABLE capability.skills
            ADD COLUMN IF NOT EXISTS project_id TEXT NULL REFERENCES identity.projects(project_id) ON DELETE CASCADE;
        ALTER TABLE capability.skills
            DROP CONSTRAINT IF EXISTS skills_scope_check;
        ALTER TABLE capability.skills
            ADD CONSTRAINT skills_scope_check CHECK (scope IN ('personal', 'project', 'organization'));
        ALTER TABLE capability.skills
            ADD CONSTRAINT skills_project_scope_check CHECK (scope <> 'project' OR project_id IS NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_capability_skills_project
            ON capability.skills(tenant_id, project_id) WHERE project_id IS NOT NULL;

        ALTER TABLE capability.skill_versions
            ADD COLUMN IF NOT EXISTS project_id TEXT NULL REFERENCES identity.projects(project_id) ON DELETE CASCADE;
        ALTER TABLE capability.skill_versions
            DROP CONSTRAINT IF EXISTS skill_versions_scope_check;
        ALTER TABLE capability.skill_versions
            ADD CONSTRAINT skill_versions_scope_check CHECK (scope IN ('personal', 'project', 'organization'));
        """
    )

    op.execute(
        """
        ALTER TABLE capability.connector_definitions
            ADD COLUMN IF NOT EXISTS project_id TEXT NULL REFERENCES identity.projects(project_id) ON DELETE CASCADE;
        ALTER TABLE capability.connector_definitions
            DROP CONSTRAINT IF EXISTS connector_definitions_scope_check;
        ALTER TABLE capability.connector_definitions
            ADD CONSTRAINT connector_definitions_scope_check CHECK (scope IN ('personal', 'project', 'organization'));
        ALTER TABLE capability.connector_definitions
            ADD CONSTRAINT connector_definitions_project_scope_check CHECK (scope <> 'project' OR project_id IS NOT NULL);

        ALTER TABLE capability.connector_installations
            ADD COLUMN IF NOT EXISTS tool_policies JSONB NOT NULL DEFAULT '{}'::jsonb;
        ALTER TABLE capability.connector_installations
            DROP CONSTRAINT IF EXISTS connector_installations_scope_check;
        ALTER TABLE capability.connector_installations
            ADD CONSTRAINT connector_installations_scope_check CHECK (scope IN ('personal', 'project', 'organization'));
        ALTER TABLE capability.connector_installations
            ADD CONSTRAINT connector_installations_project_scope_check CHECK (scope <> 'project' OR project_id IS NOT NULL);
        """
    )

    op.execute(
        """
        ALTER TABLE workflow.workflows
            DROP CONSTRAINT IF EXISTS workflows_visibility_check;
        ALTER TABLE workflow.workflows
            ADD CONSTRAINT workflows_visibility_check CHECK (visibility IN ('personal', 'project', 'tenant'));
        ALTER TABLE workflow.workflows
            ADD CONSTRAINT workflows_project_scope_check CHECK (visibility <> 'project' OR project_id IS NOT NULL);

        ALTER TABLE workflow.schedules
            ADD COLUMN IF NOT EXISTS paused_reason TEXT NULL;
        """
    )

    op.execute(
        """
        ALTER TABLE collab.groups
            ADD COLUMN IF NOT EXISTS scope TEXT NOT NULL DEFAULT 'organization',
            ADD COLUMN IF NOT EXISTS project_id TEXT NULL REFERENCES identity.projects(project_id) ON DELETE CASCADE;
        ALTER TABLE collab.groups
            ADD CONSTRAINT collab_groups_scope_check CHECK (scope IN ('personal', 'project', 'organization'));
        ALTER TABLE collab.groups
            ADD CONSTRAINT collab_groups_project_scope_check CHECK (scope <> 'project' OR project_id IS NOT NULL);
        CREATE INDEX IF NOT EXISTS idx_collab_groups_project
            ON collab.groups(tenant_id, project_id) WHERE project_id IS NOT NULL;
        """
    )

    # ------------------------------------------------------------------
    # 4. Individually audited RLS policy rebuilds
    # ------------------------------------------------------------------

    # 4a. identity.workspaces: fix historical `m.tenant_id = m.tenant_id` tautology & include org_owner
    op.execute("DROP POLICY IF EXISTS workspaces_insert ON identity.workspaces")
    op.execute(
        f"""
        CREATE POLICY workspaces_insert ON identity.workspaces FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                owner_principal_id = {_PRINCIPAL}
                OR (
                    kind = 'team'
                    AND EXISTS (
                        SELECT 1 FROM identity.memberships m
                        WHERE m.tenant_id = identity.workspaces.tenant_id
                          AND m.principal_id = {_PRINCIPAL}
                          AND m.role IN ('org_owner', 'org_admin')
                    )
                )
            )
        )
        """
    )

    # 4b. knowledge.spaces / members / chunks / ingestion / search_index / project_spaces
    op.execute("DROP POLICY IF EXISTS spaces_select ON knowledge.spaces")
    op.execute("DROP POLICY IF EXISTS spaces_write ON knowledge.spaces")
    op.execute(
        f"""
        CREATE POLICY spaces_select ON knowledge.spaces FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                principal_id = {_PRINCIPAL}
                OR visibility = 'tenant'
                OR (visibility = 'project' AND {_is_project_member('knowledge.spaces.project_id')})
                OR {_has_authorized_resource_link('knowledge_space', 'knowledge.spaces.space_id')}
            )
        );
        CREATE POLICY spaces_insert ON knowledge.spaces FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                (visibility = 'personal' AND principal_id = {_PRINCIPAL})
                OR (visibility = 'tenant' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (visibility = 'project' AND {_is_project_member('knowledge.spaces.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY spaces_update ON knowledge.spaces FOR UPDATE USING (
            tenant_id = {_TENANT}
            AND (
                (visibility = 'personal' AND principal_id = {_PRINCIPAL})
                OR (visibility = 'tenant' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (visibility = 'project' AND {_is_project_member('knowledge.spaces.project_id', ('project_owner', 'project_admin'))})
            )
        ) WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                (visibility = 'personal' AND principal_id = {_PRINCIPAL})
                OR (visibility = 'tenant' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (visibility = 'project' AND {_is_project_member('knowledge.spaces.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY spaces_delete ON knowledge.spaces FOR DELETE USING (
            tenant_id = {_TENANT}
            AND (
                (visibility = 'personal' AND principal_id = {_PRINCIPAL})
                OR (visibility = 'tenant' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (visibility = 'project' AND {_is_project_member('knowledge.spaces.project_id', ('project_owner', 'project_admin'))})
            )
        );
        """
    )

    op.execute("DROP POLICY IF EXISTS members_select ON knowledge.members")
    op.execute("DROP POLICY IF EXISTS members_write ON knowledge.members")
    op.execute(
        f"""
        CREATE POLICY members_select ON knowledge.members FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                principal_id = {_PRINCIPAL}
                OR EXISTS (
                    SELECT 1 FROM knowledge.spaces s
                    WHERE s.tenant_id = knowledge.members.tenant_id
                      AND s.principal_id = knowledge.members.principal_id
                      AND s.space_id = knowledge.members.space_id
                      AND (
                          s.visibility = 'tenant'
                          OR (s.visibility = 'project' AND {_is_project_member('s.project_id')})
                          OR {_has_authorized_resource_link('knowledge_space', 's.space_id')}
                      )
                )
            )
        );
        CREATE POLICY members_insert ON knowledge.members FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                principal_id = {_PRINCIPAL}
                OR EXISTS (
                    SELECT 1 FROM knowledge.spaces s
                    WHERE s.tenant_id = knowledge.members.tenant_id
                      AND s.principal_id = knowledge.members.principal_id
                      AND s.space_id = knowledge.members.space_id
                      AND (
                          (s.visibility = 'tenant' AND {_IS_ORG_ADMIN_OR_OWNER})
                          OR (s.visibility = 'project' AND {_is_project_member('s.project_id', ('project_owner', 'project_admin', 'editor'))})
                      )
                )
            )
        );
        CREATE POLICY members_update ON knowledge.members FOR UPDATE USING (
            tenant_id = {_TENANT}
            AND (
                principal_id = {_PRINCIPAL}
                OR EXISTS (
                    SELECT 1 FROM knowledge.spaces s
                    WHERE s.tenant_id = knowledge.members.tenant_id
                      AND s.principal_id = knowledge.members.principal_id
                      AND s.space_id = knowledge.members.space_id
                      AND (
                          (s.visibility = 'tenant' AND {_IS_ORG_ADMIN_OR_OWNER})
                          OR (s.visibility = 'project' AND {_is_project_member('s.project_id', ('project_owner', 'project_admin', 'editor'))})
                      )
                )
            )
        );
        CREATE POLICY members_delete ON knowledge.members FOR DELETE USING (
            tenant_id = {_TENANT}
            AND (
                principal_id = {_PRINCIPAL}
                OR EXISTS (
                    SELECT 1 FROM knowledge.spaces s
                    WHERE s.tenant_id = knowledge.members.tenant_id
                      AND s.principal_id = knowledge.members.principal_id
                      AND s.space_id = knowledge.members.space_id
                      AND (
                          (s.visibility = 'tenant' AND {_IS_ORG_ADMIN_OR_OWNER})
                          OR (s.visibility = 'project' AND {_is_project_member('s.project_id', ('project_owner', 'project_admin', 'editor'))})
                      )
                )
            )
        );
        """
    )

    op.execute("DROP POLICY IF EXISTS chunks_select ON knowledge.chunks")
    op.execute("DROP POLICY IF EXISTS chunks_write ON knowledge.chunks")
    op.execute(
        f"""
        CREATE POLICY chunks_select ON knowledge.chunks FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                principal_id = {_PRINCIPAL}
                OR EXISTS (
                    SELECT 1 FROM knowledge.members m
                    JOIN knowledge.spaces s
                      ON s.tenant_id = m.tenant_id AND s.principal_id = m.principal_id AND s.space_id = m.space_id
                    WHERE m.tenant_id = knowledge.chunks.tenant_id
                      AND m.file_id = knowledge.chunks.file_id
                      AND (
                          s.visibility = 'tenant'
                          OR (s.visibility = 'project' AND {_is_project_member('s.project_id')})
                          OR {_has_authorized_resource_link('knowledge_space', 's.space_id')}
                      )
                )
            )
        );
        CREATE POLICY chunks_insert ON knowledge.chunks FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                principal_id = {_PRINCIPAL}
                OR EXISTS (
                    SELECT 1 FROM knowledge.members m
                    JOIN knowledge.spaces s
                      ON s.tenant_id = m.tenant_id AND s.principal_id = m.principal_id AND s.space_id = m.space_id
                    WHERE m.tenant_id = knowledge.chunks.tenant_id
                      AND m.file_id = knowledge.chunks.file_id
                      AND (
                          (s.visibility = 'tenant' AND {_IS_ORG_ADMIN_OR_OWNER})
                          OR (s.visibility = 'project' AND {_is_project_member('s.project_id', ('project_owner', 'project_admin', 'editor'))})
                      )
                )
            )
        );
        CREATE POLICY chunks_update ON knowledge.chunks FOR UPDATE USING (
            tenant_id = {_TENANT} AND principal_id = {_PRINCIPAL}
        );
        CREATE POLICY chunks_delete ON knowledge.chunks FOR DELETE USING (
            tenant_id = {_TENANT}
            AND (
                principal_id = {_PRINCIPAL}
                OR EXISTS (
                    SELECT 1 FROM knowledge.members m
                    JOIN knowledge.spaces s
                      ON s.tenant_id = m.tenant_id AND s.principal_id = m.principal_id AND s.space_id = m.space_id
                    WHERE m.tenant_id = knowledge.chunks.tenant_id
                      AND m.file_id = knowledge.chunks.file_id
                      AND (
                          (s.visibility = 'tenant' AND {_IS_ORG_ADMIN_OR_OWNER})
                          OR (s.visibility = 'project' AND {_is_project_member('s.project_id', ('project_owner', 'project_admin', 'editor'))})
                      )
                )
            )
        );
        """
    )

    op.execute("DROP POLICY IF EXISTS ingestion_select ON knowledge.ingestion")
    op.execute("DROP POLICY IF EXISTS ingestion_write ON knowledge.ingestion")
    op.execute(
        f"""
        CREATE POLICY ingestion_select ON knowledge.ingestion FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                principal_id = {_PRINCIPAL}
                OR EXISTS (
                    SELECT 1 FROM knowledge.members m
                    JOIN knowledge.spaces s
                      ON s.tenant_id = m.tenant_id AND s.principal_id = m.principal_id AND s.space_id = m.space_id
                    WHERE m.tenant_id = knowledge.ingestion.tenant_id
                      AND m.file_id = knowledge.ingestion.file_id
                      AND (
                          s.visibility = 'tenant'
                          OR (s.visibility = 'project' AND {_is_project_member('s.project_id')})
                          OR {_has_authorized_resource_link('knowledge_space', 's.space_id')}
                      )
                )
            )
        );
        CREATE POLICY ingestion_insert ON knowledge.ingestion FOR INSERT WITH CHECK (
            tenant_id = {_TENANT} AND principal_id = {_PRINCIPAL}
        );
        CREATE POLICY ingestion_update ON knowledge.ingestion FOR UPDATE USING (
            tenant_id = {_TENANT} AND principal_id = {_PRINCIPAL}
        );
        CREATE POLICY ingestion_delete ON knowledge.ingestion FOR DELETE USING (
            tenant_id = {_TENANT} AND principal_id = {_PRINCIPAL}
        );
        """
    )

    op.execute("DROP POLICY IF EXISTS search_index_select ON knowledge.search_index")
    op.execute("DROP POLICY IF EXISTS search_index_insert ON knowledge.search_index")
    op.execute("DROP POLICY IF EXISTS search_index_delete ON knowledge.search_index")
    op.execute(
        f"""
        CREATE POLICY search_index_select ON knowledge.search_index FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                principal_id = {_PRINCIPAL}
                OR EXISTS (
                    SELECT 1 FROM knowledge.members m
                    JOIN knowledge.spaces s
                      ON s.tenant_id = m.tenant_id AND s.principal_id = m.principal_id AND s.space_id = m.space_id
                    WHERE m.tenant_id = knowledge.search_index.tenant_id
                      AND m.file_id = knowledge.search_index.file_id
                      AND (
                          s.visibility = 'tenant'
                          OR (s.visibility = 'project' AND {_is_project_member('s.project_id')})
                          OR {_has_authorized_resource_link('knowledge_space', 's.space_id')}
                      )
                )
            )
        );
        CREATE POLICY search_index_insert ON knowledge.search_index FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                principal_id = {_PRINCIPAL}
                OR EXISTS (
                    SELECT 1 FROM knowledge.members m
                    JOIN knowledge.spaces s
                      ON s.tenant_id = m.tenant_id AND s.principal_id = m.principal_id AND s.space_id = m.space_id
                    WHERE m.tenant_id = knowledge.search_index.tenant_id
                      AND m.file_id = knowledge.search_index.file_id
                      AND (
                          s.visibility = 'tenant'
                          OR (s.visibility = 'project' AND {_is_project_member('s.project_id', ('project_owner', 'project_admin', 'editor'))})
                      )
                )
            )
        );
        CREATE POLICY search_index_delete ON knowledge.search_index FOR DELETE USING (
            tenant_id = {_TENANT} AND principal_id = {_PRINCIPAL}
        );
        """
    )

    # knowledge.project_spaces: REMOVE blanket non-member org_admin write bypass!
    op.execute("DROP POLICY IF EXISTS project_spaces_select ON knowledge.project_spaces")
    op.execute("DROP POLICY IF EXISTS project_spaces_write ON knowledge.project_spaces")
    op.execute(
        f"""
        CREATE POLICY project_spaces_select ON knowledge.project_spaces FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                principal_id = {_PRINCIPAL}
                OR {_is_project_member('knowledge.project_spaces.project_id')}
            )
        );
        CREATE POLICY project_spaces_insert ON knowledge.project_spaces FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND {_is_project_member('knowledge.project_spaces.project_id', ('project_owner', 'project_admin'))}
        );
        CREATE POLICY project_spaces_delete ON knowledge.project_spaces FOR DELETE USING (
            tenant_id = {_TENANT}
            AND {_is_project_member('knowledge.project_spaces.project_id', ('project_owner', 'project_admin'))}
        );
        """
    )

    # 4c. capability.credentials: tighten project scope isolation (no cross-project or non-member org_admin bypass)
    op.execute("DROP POLICY IF EXISTS credentials_isolation ON capability.credentials")
    op.execute(
        f"""
        CREATE POLICY credentials_select ON capability.credentials FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR scope = 'organization'
                OR (
                    scope = 'project'
                    AND (
                        {_is_project_member('capability.credentials.project_id')}
                        OR EXISTS (
                            SELECT 1 FROM capability.credential_grants g
                            WHERE g.tenant_id = capability.credentials.tenant_id
                              AND g.credential_id = capability.credentials.credential_id
                              AND g.grantee_principal_id = {_PRINCIPAL}
                        )
                        OR {_has_authorized_resource_link('credential', 'capability.credentials.credential_id')}
                    )
                )
            )
        );
        CREATE POLICY credentials_insert ON capability.credentials FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.credentials.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY credentials_update ON capability.credentials FOR UPDATE USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND (owner_principal_id = {_PRINCIPAL} OR {_IS_ORG_ADMIN_OR_OWNER}))
                OR (scope = 'project' AND {_is_project_member('capability.credentials.project_id', ('project_owner', 'project_admin'))})
            )
        ) WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND (owner_principal_id = {_PRINCIPAL} OR {_IS_ORG_ADMIN_OR_OWNER}))
                OR (scope = 'project' AND {_is_project_member('capability.credentials.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY credentials_delete ON capability.credentials FOR DELETE USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND (owner_principal_id = {_PRINCIPAL} OR {_IS_ORG_ADMIN_OR_OWNER}))
                OR (scope = 'project' AND {_is_project_member('capability.credentials.project_id', ('project_owner', 'project_admin'))})
            )
        );
        """
    )

    # 4d. capability.skills & skill_versions: isolate project scope & honor explicit resource_links
    op.execute("DROP POLICY IF EXISTS tenant_scope ON capability.skills")
    op.execute(
        f"""
        CREATE POLICY skills_select ON capability.skills FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR scope = 'organization'
                OR (scope = 'project' AND {_is_project_member('capability.skills.project_id')})
                OR {_has_authorized_resource_link('skill', 'capability.skills.skill_id')}
            )
        );
        CREATE POLICY skills_insert ON capability.skills FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.skills.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY skills_update ON capability.skills FOR UPDATE USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.skills.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY skills_delete ON capability.skills FOR DELETE USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.skills.project_id', ('project_owner', 'project_admin'))})
            )
        );
        """
    )

    op.execute("DROP POLICY IF EXISTS tenant_scope ON capability.skill_versions")
    op.execute(
        f"""
        CREATE POLICY skill_versions_select ON capability.skill_versions FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR scope = 'organization'
                OR (scope = 'project' AND {_is_project_member('capability.skill_versions.project_id')})
                OR {_has_authorized_resource_link('skill', 'capability.skill_versions.skill_id')}
            )
        );
        CREATE POLICY skill_versions_insert ON capability.skill_versions FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.skill_versions.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY skill_versions_update ON capability.skill_versions FOR UPDATE USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.skill_versions.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY skill_versions_delete ON capability.skill_versions FOR DELETE USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.skill_versions.project_id', ('project_owner', 'project_admin'))})
            )
        );
        """
    )

    # 4e. capability.connector_definitions & connector_installations
    op.execute("DROP POLICY IF EXISTS tenant_scope ON capability.connector_installations")
    op.execute(
        f"""
        CREATE POLICY connector_installations_select ON capability.connector_installations FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR scope = 'organization'
                OR (scope = 'project' AND {_is_project_member('capability.connector_installations.project_id')})
                OR {_has_authorized_resource_link('connector', 'capability.connector_installations.installation_id')}
            )
        );
        CREATE POLICY connector_installations_insert ON capability.connector_installations FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.connector_installations.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY connector_installations_update ON capability.connector_installations FOR UPDATE USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.connector_installations.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY connector_installations_delete ON capability.connector_installations FOR DELETE USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.connector_installations.project_id', ('project_owner', 'project_admin'))})
            )
        );
        """
    )

    op.execute("DROP POLICY IF EXISTS tenant_scope ON capability.connector_definitions")
    op.execute(
        f"""
        CREATE POLICY connector_definitions_select ON capability.connector_definitions FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR scope = 'organization'
                OR (scope = 'project' AND {_is_project_member('capability.connector_definitions.project_id')})
                OR {_has_authorized_resource_link('connector', 'capability.connector_definitions.definition_id')}
                OR EXISTS (
                    SELECT 1 FROM capability.connector_installations ci
                    WHERE ci.tenant_id = capability.connector_definitions.tenant_id
                      AND ci.definition_id = capability.connector_definitions.definition_id
                )
            )
        );
        CREATE POLICY connector_definitions_insert ON capability.connector_definitions FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.connector_definitions.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY connector_definitions_update ON capability.connector_definitions FOR UPDATE USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.connector_definitions.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY connector_definitions_delete ON capability.connector_definitions FOR DELETE USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.connector_definitions.project_id', ('project_owner', 'project_admin'))})
            )
        );
        """
    )

    # 4f. capability.model_configs
    op.execute("DROP POLICY IF EXISTS tenant_scope ON capability.model_configs")
    op.execute(
        f"""
        CREATE POLICY model_configs_select ON capability.model_configs FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR scope = 'organization'
                OR (scope = 'project' AND {_is_project_member('capability.model_configs.project_id')})
                OR {_has_authorized_resource_link('model_config', 'capability.model_configs.config_id')}
            )
        );
        CREATE POLICY model_configs_insert ON capability.model_configs FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.model_configs.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY model_configs_update ON capability.model_configs FOR UPDATE USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.model_configs.project_id', ('project_owner', 'project_admin'))})
            )
        );
        CREATE POLICY model_configs_delete ON capability.model_configs FOR DELETE USING (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('capability.model_configs.project_id', ('project_owner', 'project_admin'))})
            )
        );
        """
    )

    # 4g. workflow.workflows: project-level isolation + explicit resource_links, no org_admin bypass on project workflows
    op.execute("DROP POLICY IF EXISTS workflows_select ON workflow.workflows")
    op.execute("DROP POLICY IF EXISTS workflows_write ON workflow.workflows")
    op.execute(
        f"""
        CREATE POLICY workflows_select ON workflow.workflows FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                owner_principal_id = {_PRINCIPAL}
                OR visibility = 'tenant'
                OR (visibility = 'project' AND {_is_project_member('workflow.workflows.project_id')})
                OR {_has_authorized_resource_link('workflow', 'workflow.workflows.workflow_id')}
            )
        );
        CREATE POLICY workflows_insert ON workflow.workflows FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                (visibility = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (visibility = 'tenant' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (visibility = 'project' AND {_is_project_member('workflow.workflows.project_id', ('project_owner', 'project_admin', 'editor'))})
            )
        );
        CREATE POLICY workflows_update ON workflow.workflows FOR UPDATE USING (
            tenant_id = {_TENANT}
            AND (
                (visibility = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (visibility = 'tenant' AND (owner_principal_id = {_PRINCIPAL} OR {_IS_ORG_ADMIN_OR_OWNER}))
                OR (visibility = 'project' AND {_is_project_member('workflow.workflows.project_id', ('project_owner', 'project_admin', 'editor'))})
            )
        ) WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                (visibility = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (visibility = 'tenant' AND (owner_principal_id = {_PRINCIPAL} OR {_IS_ORG_ADMIN_OR_OWNER}))
                OR (visibility = 'project' AND {_is_project_member('workflow.workflows.project_id', ('project_owner', 'project_admin', 'editor'))})
            )
        );
        CREATE POLICY workflows_delete ON workflow.workflows FOR DELETE USING (
            tenant_id = {_TENANT}
            AND (
                (visibility = 'personal' AND owner_principal_id = {_PRINCIPAL})
                OR (visibility = 'tenant' AND (owner_principal_id = {_PRINCIPAL} OR {_IS_ORG_ADMIN_OR_OWNER}))
                OR (visibility = 'project' AND {_is_project_member('workflow.workflows.project_id', ('project_owner', 'project_admin'))})
            )
        );
        """
    )

    # 4h. collab.groups: scope-isolated select & write (personal / project / organization + explicit links)
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON collab.groups")
    op.execute(
        f"""
        CREATE POLICY groups_select ON collab.groups FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                created_by = {_PRINCIPAL}
                OR EXISTS (
                    SELECT 1 FROM collab.group_members gm
                    WHERE gm.tenant_id = collab.groups.tenant_id
                      AND gm.group_id = collab.groups.group_id
                      AND gm.principal_id = {_PRINCIPAL}
                )
                OR scope = 'organization'
                OR (scope = 'project' AND {_is_project_member('collab.groups.project_id')})
                OR {_has_authorized_resource_link('group', 'collab.groups.group_id')}
            )
        );
        CREATE POLICY groups_insert ON collab.groups FOR INSERT WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                (scope = 'personal' AND created_by = {_PRINCIPAL})
                OR (scope = 'organization' AND created_by = {_PRINCIPAL})
                OR (scope = 'project' AND {_is_project_member('collab.groups.project_id', ('project_owner', 'project_admin', 'editor'))})
            )
        );
        CREATE POLICY groups_update ON collab.groups FOR UPDATE USING (
            tenant_id = {_TENANT}
            AND (
                created_by = {_PRINCIPAL}
                OR EXISTS (
                    SELECT 1 FROM collab.group_members gm
                    WHERE gm.tenant_id = collab.groups.tenant_id
                      AND gm.group_id = collab.groups.group_id
                      AND gm.principal_id = {_PRINCIPAL}
                      AND gm.role = 'owner'
                )
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('collab.groups.project_id', ('project_owner', 'project_admin', 'editor'))})
            )
        );
        CREATE POLICY groups_delete ON collab.groups FOR DELETE USING (
            tenant_id = {_TENANT}
            AND (
                created_by = {_PRINCIPAL}
                OR (scope = 'organization' AND {_IS_ORG_ADMIN_OR_OWNER})
                OR (scope = 'project' AND {_is_project_member('collab.groups.project_id', ('project_owner', 'project_admin'))})
            )
        );
        """
    )


def downgrade() -> None:
    # Restore collab.groups policy and drop columns
    op.execute("DROP POLICY IF EXISTS groups_select ON collab.groups")
    op.execute("DROP POLICY IF EXISTS groups_insert ON collab.groups")
    op.execute("DROP POLICY IF EXISTS groups_update ON collab.groups")
    op.execute("DROP POLICY IF EXISTS groups_delete ON collab.groups")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON collab.groups
            USING (tenant_id = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true));
        ALTER TABLE collab.groups DROP CONSTRAINT IF EXISTS collab_groups_project_scope_check;
        ALTER TABLE collab.groups DROP CONSTRAINT IF EXISTS collab_groups_scope_check;
        ALTER TABLE collab.groups DROP COLUMN IF EXISTS project_id;
        ALTER TABLE collab.groups DROP COLUMN IF EXISTS scope;
        """
    )

    # Restore workflow.workflows & schedules
    op.execute("DROP POLICY IF EXISTS workflows_select ON workflow.workflows")
    op.execute("DROP POLICY IF EXISTS workflows_insert ON workflow.workflows")
    op.execute("DROP POLICY IF EXISTS workflows_update ON workflow.workflows")
    op.execute("DROP POLICY IF EXISTS workflows_delete ON workflow.workflows")
    op.execute(
        """
        UPDATE workflow.workflows SET visibility = 'personal' WHERE visibility = 'project';
        ALTER TABLE workflow.workflows DROP CONSTRAINT IF EXISTS workflows_project_scope_check;
        ALTER TABLE workflow.workflows DROP CONSTRAINT IF EXISTS workflows_visibility_check;
        ALTER TABLE workflow.workflows ADD CONSTRAINT workflows_visibility_check CHECK (visibility IN ('personal', 'tenant'));
        ALTER TABLE workflow.schedules DROP COLUMN IF EXISTS paused_reason;
        CREATE POLICY workflows_select ON workflow.workflows FOR SELECT USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (owner_principal_id = current_setting('app.principal_id', true) OR visibility = 'tenant')
        );
        CREATE POLICY workflows_write ON workflow.workflows FOR ALL USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                owner_principal_id = current_setting('app.principal_id', true)
                OR (visibility = 'tenant' AND EXISTS (
                    SELECT 1 FROM identity.memberships m
                    WHERE m.tenant_id = current_setting('app.tenant_id', true)
                      AND m.principal_id = current_setting('app.principal_id', true)
                      AND m.role = 'org_admin'
                ))
            )
        );
        """
    )

    # Restore capability tables
    for tbl in ("model_configs", "connector_definitions", "connector_installations", "skill_versions", "skills"):
        for act in ("select", "insert", "update", "delete"):
            op.execute(f"DROP POLICY IF EXISTS {tbl}_{act} ON capability.{tbl}")
        op.execute(
            f"""
            CREATE POLICY tenant_scope ON capability.{tbl} USING (
                tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
                AND (scope <> 'personal' OR owner_principal_id = NULLIF(current_setting('app.principal_id', true), ''))
            );
            """
        )

    op.execute("DROP POLICY IF EXISTS credentials_select ON capability.credentials")
    op.execute("DROP POLICY IF EXISTS credentials_insert ON capability.credentials")
    op.execute("DROP POLICY IF EXISTS credentials_update ON capability.credentials")
    op.execute("DROP POLICY IF EXISTS credentials_delete ON capability.credentials")
    op.execute(
        """
        CREATE POLICY credentials_isolation ON capability.credentials USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (scope <> 'personal' OR owner_principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        ) WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (scope <> 'personal' OR owner_principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        );
        """
    )

    op.execute(
        """
        UPDATE capability.connector_installations SET scope = 'personal' WHERE scope = 'project';
        ALTER TABLE capability.connector_installations DROP CONSTRAINT IF EXISTS connector_installations_project_scope_check;
        ALTER TABLE capability.connector_installations DROP CONSTRAINT IF EXISTS connector_installations_scope_check;
        ALTER TABLE capability.connector_installations ADD CONSTRAINT connector_installations_scope_check CHECK (scope IN ('personal', 'organization'));
        ALTER TABLE capability.connector_installations DROP COLUMN IF EXISTS tool_policies;

        UPDATE capability.connector_definitions SET scope = 'personal' WHERE scope = 'project';
        ALTER TABLE capability.connector_definitions DROP CONSTRAINT IF EXISTS connector_definitions_project_scope_check;
        ALTER TABLE capability.connector_definitions DROP CONSTRAINT IF EXISTS connector_definitions_scope_check;
        ALTER TABLE capability.connector_definitions ADD CONSTRAINT connector_definitions_scope_check CHECK (scope IN ('personal', 'organization'));
        ALTER TABLE capability.connector_definitions DROP COLUMN IF EXISTS project_id;

        UPDATE capability.skill_versions SET scope = 'personal' WHERE scope = 'project';
        ALTER TABLE capability.skill_versions DROP CONSTRAINT IF EXISTS skill_versions_scope_check;
        ALTER TABLE capability.skill_versions ADD CONSTRAINT skill_versions_scope_check CHECK (scope IN ('personal', 'organization'));
        ALTER TABLE capability.skill_versions DROP COLUMN IF EXISTS project_id;

        UPDATE capability.skills SET scope = 'personal' WHERE scope = 'project';
        ALTER TABLE capability.skills DROP CONSTRAINT IF EXISTS skills_project_scope_check;
        ALTER TABLE capability.skills DROP CONSTRAINT IF EXISTS skills_scope_check;
        ALTER TABLE capability.skills ADD CONSTRAINT skills_scope_check CHECK (scope IN ('personal', 'organization'));
        ALTER TABLE capability.skills DROP COLUMN IF EXISTS project_id;
        """
    )

    # Restore knowledge tables and their pre-0025 (0020/0021) RLS policies so downgrade never locks out queries
    for tbl, pols in (
        ("project_spaces", ("project_spaces_select", "project_spaces_insert", "project_spaces_delete")),
        ("search_index", ("search_index_select", "search_index_insert", "search_index_delete")),
        ("ingestion", ("ingestion_select", "ingestion_insert", "ingestion_update", "ingestion_delete")),
        ("chunks", ("chunks_select", "chunks_insert", "chunks_update", "chunks_delete")),
        ("members", ("members_select", "members_insert", "members_update", "members_delete")),
        ("spaces", ("spaces_select", "spaces_insert", "spaces_update", "spaces_delete")),
    ):
        for p in pols:
            op.execute(f"DROP POLICY IF EXISTS {p} ON knowledge.{tbl}")

    op.execute(
        """
        UPDATE knowledge.spaces SET visibility = 'personal' WHERE visibility = 'project';
        ALTER TABLE knowledge.spaces DROP CONSTRAINT IF EXISTS spaces_project_scope_check;
        ALTER TABLE knowledge.spaces DROP CONSTRAINT IF EXISTS spaces_visibility_check;
        ALTER TABLE knowledge.spaces ADD CONSTRAINT spaces_visibility_check CHECK (visibility IN ('personal', 'tenant'));
        ALTER TABLE knowledge.spaces DROP COLUMN IF EXISTS project_id;

        CREATE POLICY spaces_select ON knowledge.spaces FOR SELECT USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (principal_id = current_setting('app.principal_id', true) OR visibility = 'tenant')
        );
        CREATE POLICY spaces_write ON knowledge.spaces FOR ALL USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR (visibility = 'tenant' AND EXISTS (
                    SELECT 1 FROM identity.memberships m
                    WHERE m.tenant_id = current_setting('app.tenant_id', true)
                      AND m.principal_id = current_setting('app.principal_id', true)
                      AND m.role = 'org_admin'
                ))
            )
        ) WITH CHECK (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR (visibility = 'tenant' AND EXISTS (
                    SELECT 1 FROM identity.memberships m
                    WHERE m.tenant_id = current_setting('app.tenant_id', true)
                      AND m.principal_id = current_setting('app.principal_id', true)
                      AND m.role = 'org_admin'
                ))
            )
        );

        CREATE POLICY members_select ON knowledge.members FOR SELECT USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1 FROM knowledge.spaces s
                    WHERE s.tenant_id = knowledge.members.tenant_id
                      AND s.principal_id = knowledge.members.principal_id
                      AND s.space_id = knowledge.members.space_id
                      AND s.visibility = 'tenant'
                )
            )
        );
        CREATE POLICY members_write ON knowledge.members FOR ALL USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1 FROM knowledge.spaces s
                    JOIN identity.memberships m
                      ON m.tenant_id = s.tenant_id
                     AND m.principal_id = current_setting('app.principal_id', true)
                     AND m.role = 'org_admin'
                    WHERE s.tenant_id = knowledge.members.tenant_id
                      AND s.principal_id = knowledge.members.principal_id
                      AND s.space_id = knowledge.members.space_id
                      AND s.visibility = 'tenant'
                )
            )
        );

        CREATE POLICY chunks_select ON knowledge.chunks FOR SELECT USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1 FROM knowledge.members m
                    JOIN knowledge.spaces s
                      ON s.tenant_id = m.tenant_id AND s.principal_id = m.principal_id AND s.space_id = m.space_id
                    WHERE m.tenant_id = knowledge.chunks.tenant_id
                      AND m.file_id = knowledge.chunks.file_id
                      AND s.visibility = 'tenant'
                )
            )
        );
        CREATE POLICY chunks_write ON knowledge.chunks FOR ALL USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND principal_id = current_setting('app.principal_id', true)
        );

        CREATE POLICY project_spaces_select ON knowledge.project_spaces FOR SELECT USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1 FROM knowledge.spaces s
                    WHERE s.tenant_id = knowledge.project_spaces.tenant_id
                      AND s.principal_id = knowledge.project_spaces.principal_id
                      AND s.space_id = knowledge.project_spaces.space_id
                      AND s.visibility = 'tenant'
                )
            )
        );
        CREATE POLICY project_spaces_write ON knowledge.project_spaces FOR ALL USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1 FROM identity.memberships m
                    WHERE m.tenant_id = current_setting('app.tenant_id', true)
                      AND m.principal_id = current_setting('app.principal_id', true)
                      AND m.role = 'org_admin'
                )
            )
        );

        CREATE POLICY search_index_select ON knowledge.search_index FOR SELECT USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1 FROM knowledge.members m
                    JOIN knowledge.spaces s
                      ON s.tenant_id = m.tenant_id AND s.principal_id = m.principal_id AND s.space_id = m.space_id
                    WHERE m.tenant_id = knowledge.search_index.tenant_id
                      AND m.file_id = knowledge.search_index.file_id
                      AND s.visibility = 'tenant'
                )
            )
        );
        CREATE POLICY search_index_insert ON knowledge.search_index FOR INSERT WITH CHECK (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1 FROM knowledge.members m
                    JOIN knowledge.spaces s
                      ON s.tenant_id = m.tenant_id AND s.principal_id = m.principal_id AND s.space_id = m.space_id
                    WHERE m.tenant_id = knowledge.search_index.tenant_id
                      AND m.file_id = knowledge.search_index.file_id
                      AND s.visibility = 'tenant'
                )
            )
        );
        CREATE POLICY search_index_delete ON knowledge.search_index FOR DELETE USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND principal_id = current_setting('app.principal_id', true)
        );

        CREATE POLICY ingestion_select ON knowledge.ingestion FOR SELECT USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1 FROM knowledge.members m
                    JOIN knowledge.spaces s
                      ON s.tenant_id = m.tenant_id AND s.principal_id = m.principal_id AND s.space_id = m.space_id
                    WHERE m.tenant_id = knowledge.ingestion.tenant_id
                      AND m.file_id = knowledge.ingestion.file_id
                      AND s.visibility = 'tenant'
                )
            )
        );
        CREATE POLICY ingestion_write ON knowledge.ingestion FOR ALL USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND principal_id = current_setting('app.principal_id', true)
        );
        """
    )

    op.execute("DROP TABLE IF EXISTS governance.resource_links")
    op.execute("DROP TABLE IF EXISTS governance.policies")

    # Restore role constraints
    op.execute(
        """
        UPDATE identity.project_members SET role = 'project_admin' WHERE role = 'project_owner';
        ALTER TABLE identity.project_members DROP CONSTRAINT IF EXISTS project_members_role_check;
        ALTER TABLE identity.project_members ADD CONSTRAINT project_members_role_check CHECK (role IN ('project_admin', 'editor', 'viewer'));
        ALTER TABLE identity.projects DROP COLUMN IF EXISTS pending_owner_reassignment;

        UPDATE identity.memberships SET role = 'org_admin' WHERE role = 'org_owner';
        ALTER TABLE identity.memberships DROP CONSTRAINT IF EXISTS memberships_role_check;
        ALTER TABLE identity.memberships ADD CONSTRAINT memberships_role_check CHECK (role IN ('org_admin', 'member'));
        ALTER TABLE identity.tenants DROP COLUMN IF EXISTS is_personal;
        """
    )
