"""Add user custom roles, custom teams, and shareable group invite links.

Revision ID: 0035_group_custom_teams_and_invites
Revises: 0034_workflow_version_name
Create Date: 2026-12-16
"""

from __future__ import annotations

from alembic import op

revision = "0035_group_custom_teams_and_invites"
down_revision = "0034_workflow_version_name"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS collab.custom_roles (
            role_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            owner_principal_id TEXT NOT NULL REFERENCES identity.users(principal_id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            role_description TEXT NOT NULL DEFAULT '',
            model_id TEXT NOT NULL DEFAULT 'default',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS idx_collab_custom_roles_owner
            ON collab.custom_roles (tenant_id, owner_principal_id, updated_at DESC);

        ALTER TABLE collab.custom_roles ENABLE ROW LEVEL SECURITY;
        ALTER TABLE collab.custom_roles FORCE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS custom_roles_owner ON collab.custom_roles;
        CREATE POLICY custom_roles_owner ON collab.custom_roles
            USING (
                tenant_id = current_setting('app.tenant_id', true)
                AND owner_principal_id = current_setting('app.principal_id', true)
            )
            WITH CHECK (
                tenant_id = current_setting('app.tenant_id', true)
                AND owner_principal_id = current_setting('app.principal_id', true)
            );
        GRANT SELECT, INSERT, UPDATE, DELETE ON collab.custom_roles TO dap_app;

        CREATE TABLE IF NOT EXISTS collab.custom_teams (
            team_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            owner_principal_id TEXT NOT NULL REFERENCES identity.users(principal_id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            goal TEXT NOT NULL DEFAULT '',
            member_roles JSONB NOT NULL DEFAULT '[]'::jsonb,
            default_role_id TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS idx_collab_custom_teams_owner
            ON collab.custom_teams (tenant_id, owner_principal_id, updated_at DESC);

        ALTER TABLE collab.custom_teams ENABLE ROW LEVEL SECURITY;
        ALTER TABLE collab.custom_teams FORCE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS custom_teams_owner ON collab.custom_teams;
        CREATE POLICY custom_teams_owner ON collab.custom_teams
            USING (
                tenant_id = current_setting('app.tenant_id', true)
                AND owner_principal_id = current_setting('app.principal_id', true)
            )
            WITH CHECK (
                tenant_id = current_setting('app.tenant_id', true)
                AND owner_principal_id = current_setting('app.principal_id', true)
            );
        GRANT SELECT, INSERT, UPDATE, DELETE ON collab.custom_teams TO dap_app;

        CREATE TABLE IF NOT EXISTS collab.group_invites (
            invite_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            group_id TEXT NOT NULL REFERENCES collab.groups(group_id) ON DELETE CASCADE,
            token TEXT NOT NULL UNIQUE,
            created_by TEXT NOT NULL REFERENCES identity.users(principal_id) ON DELETE CASCADE,
            expires_at TIMESTAMPTZ NOT NULL,
            max_uses INTEGER NULL,
            use_count INTEGER NOT NULL DEFAULT 0,
            revoked_at TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS idx_collab_group_invites_group
            ON collab.group_invites (tenant_id, group_id, created_at DESC);

        ALTER TABLE collab.group_invites ENABLE ROW LEVEL SECURITY;
        ALTER TABLE collab.group_invites FORCE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS group_invites_tenant ON collab.group_invites;
        CREATE POLICY group_invites_tenant ON collab.group_invites
            USING (
                tenant_id = current_setting('app.tenant_id', true)
                OR current_setting('app.invite_lookup', true) = 'on'
            )
            WITH CHECK (
                tenant_id = current_setting('app.tenant_id', true)
                OR current_setting('app.invite_lookup', true) = 'on'
            );
        GRANT SELECT, INSERT, UPDATE, DELETE ON collab.group_invites TO dap_app;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS collab.group_invites;
        DROP TABLE IF EXISTS collab.custom_teams;
        DROP TABLE IF EXISTS collab.custom_roles;
        """
    )
