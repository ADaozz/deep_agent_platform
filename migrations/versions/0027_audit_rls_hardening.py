"""Additive RLS hardening for ResourceLink source-side ownership & revocation.

Revision ID: 0027_audit_rls_hardening
Revises: 0026_browser_session_connectors
Create Date: 2026-12-15
"""

from __future__ import annotations

from alembic import op

revision = "0027_audit_rls_hardening"
down_revision = "0026_browser_session_connectors"
branch_labels = None
depends_on = None

_TENANT = "current_setting('app.tenant_id', true)"
_PRINCIPAL = "current_setting('app.principal_id', true)"
_IS_ORG_ADMIN_OR_OWNER = (
    "EXISTS (SELECT 1 FROM identity.memberships _m "
    f"WHERE _m.tenant_id = {_TENANT} AND _m.principal_id = {_PRINCIPAL} "
    "AND _m.role IN ('org_owner', 'org_admin'))"
)


def _is_project_member(project_col: str, roles: tuple[str, ...] | None = None) -> str:
    role_clause = ""
    if roles:
        quoted = ", ".join(f"'{r}'" for r in roles)
        role_clause = f" AND _pm.role IN ({quoted})"
    return (
        f"({project_col} IS NOT NULL AND EXISTS ("
        f"SELECT 1 FROM identity.project_members _pm "
        f"WHERE _pm.tenant_id = {_TENANT} "
        f"AND _pm.project_id = {project_col} "
        f"AND _pm.principal_id = {_PRINCIPAL}{role_clause}))"
    )


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE governance.resource_links
            ADD COLUMN IF NOT EXISTS source_project_id TEXT NULL
                REFERENCES identity.projects(project_id) ON DELETE SET NULL;

        CREATE INDEX IF NOT EXISTS idx_governance_resource_links_source_project
            ON governance.resource_links(tenant_id, source_project_id)
            WHERE revoked_at IS NULL AND source_project_id IS NOT NULL;

        -- Backfill source_project_id for any existing project-scoped resource links.
        UPDATE governance.resource_links rl
        SET source_project_id = s.project_id
        FROM knowledge.spaces s
        WHERE rl.resource_type = 'knowledge_space' AND rl.resource_id = s.space_id
          AND rl.source_project_id IS NULL AND s.project_id IS NOT NULL;

        UPDATE governance.resource_links rl
        SET source_project_id = sk.project_id
        FROM capability.skills sk
        WHERE rl.resource_type = 'skill' AND rl.resource_id = sk.skill_id
          AND rl.source_project_id IS NULL AND sk.project_id IS NOT NULL;

        UPDATE governance.resource_links rl
        SET source_project_id = ci.project_id
        FROM capability.connector_installations ci
        WHERE rl.resource_type = 'connector' AND rl.resource_id = ci.installation_id
          AND rl.source_project_id IS NULL AND ci.project_id IS NOT NULL;

        UPDATE governance.resource_links rl
        SET source_project_id = cr.project_id
        FROM capability.credentials cr
        WHERE rl.resource_type = 'credential' AND rl.resource_id = cr.credential_id
          AND rl.source_project_id IS NULL AND cr.project_id IS NOT NULL;

        UPDATE governance.resource_links rl
        SET source_project_id = g.project_id
        FROM collab.groups g
        WHERE rl.resource_type = 'group' AND rl.resource_id = g.group_id
          AND rl.source_project_id IS NULL AND g.project_id IS NOT NULL;

        UPDATE governance.resource_links rl
        SET source_project_id = w.project_id
        FROM workflow.workflows w
        WHERE rl.resource_type = 'workflow' AND rl.resource_id = w.workflow_id
          AND rl.source_project_id IS NULL AND w.project_id IS NOT NULL;
        """
    )

    op.execute(
        f"""
        DROP POLICY IF EXISTS resource_links_select ON governance.resource_links;
        CREATE POLICY resource_links_select ON governance.resource_links FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                created_by = {_PRINCIPAL}
                OR {_is_project_member('governance.resource_links.target_project_id')}
                OR {_is_project_member('governance.resource_links.source_project_id')}
                OR {_IS_ORG_ADMIN_OR_OWNER}
            )
        );

        DROP POLICY IF EXISTS resource_links_update ON governance.resource_links;
        CREATE POLICY resource_links_update ON governance.resource_links FOR UPDATE USING (
            tenant_id = {_TENANT}
            AND (
                created_by = {_PRINCIPAL}
                OR {_is_project_member('governance.resource_links.target_project_id', ('project_owner', 'project_admin'))}
                OR {_is_project_member('governance.resource_links.source_project_id', ('project_owner', 'project_admin'))}
                OR {_IS_ORG_ADMIN_OR_OWNER}
            )
        ) WITH CHECK (
            tenant_id = {_TENANT}
            AND (
                created_by = {_PRINCIPAL}
                OR {_is_project_member('governance.resource_links.target_project_id', ('project_owner', 'project_admin'))}
                OR {_is_project_member('governance.resource_links.source_project_id', ('project_owner', 'project_admin'))}
                OR {_IS_ORG_ADMIN_OR_OWNER}
            )
        );
        """
    )


def downgrade() -> None:
    op.execute(
        f"""
        DROP POLICY IF EXISTS resource_links_select ON governance.resource_links;
        CREATE POLICY resource_links_select ON governance.resource_links FOR SELECT USING (
            tenant_id = {_TENANT}
            AND (
                created_by = {_PRINCIPAL}
                OR {_is_project_member('governance.resource_links.target_project_id')}
                OR {_IS_ORG_ADMIN_OR_OWNER}
            )
        );

        DROP POLICY IF EXISTS resource_links_update ON governance.resource_links;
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

        DROP INDEX IF EXISTS governance.idx_governance_resource_links_source_project;
        ALTER TABLE governance.resource_links DROP COLUMN IF EXISTS source_project_id;
        """
    )
