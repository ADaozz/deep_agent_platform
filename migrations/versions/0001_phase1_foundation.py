"""Phase 1 Multi-Tenant Platform Foundation with strict PostgreSQL RLS.

Revision ID: 0001_phase1_foundation
Revises: None
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0001_phase1_foundation"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector;")
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto;")

    # Ensure schemas exist.
    for schema in ("identity", "runtime", "capability", "audit"):
        op.execute(f"CREATE SCHEMA IF NOT EXISTS {schema};")
        op.execute(f"GRANT USAGE ON SCHEMA {schema} TO dap_app;")

    # -------------------------------------------------------------------------
    # identity schema
    # -------------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE identity.users (
            principal_id   TEXT PRIMARY KEY,
            oidc_subject   TEXT NOT NULL UNIQUE,
            email          TEXT NOT NULL,
            display_name   TEXT NOT NULL,
            is_active      BOOLEAN NOT NULL DEFAULT TRUE,
            created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE TABLE identity.tenants (
            tenant_id      TEXT PRIMARY KEY,
            slug           TEXT NOT NULL UNIQUE,
            name           TEXT NOT NULL,
            status         TEXT NOT NULL DEFAULT 'active',
            created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );

        CREATE TABLE identity.memberships (
            tenant_id      TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            principal_id   TEXT NOT NULL REFERENCES identity.users(principal_id) ON DELETE CASCADE,
            role           TEXT NOT NULL CHECK (role IN ('org_admin', 'member')),
            created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (tenant_id, principal_id)
        );
        CREATE INDEX idx_memberships_principal ON identity.memberships(principal_id);

        CREATE TABLE identity.workspaces (
            workspace_id       TEXT PRIMARY KEY,
            tenant_id          TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            name               TEXT NOT NULL,
            kind               TEXT NOT NULL CHECK (kind IN ('personal', 'team')),
            owner_principal_id TEXT NOT NULL REFERENCES identity.users(principal_id),
            created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX idx_workspaces_tenant ON identity.workspaces(tenant_id);

        CREATE TABLE identity.projects (
            project_id     TEXT PRIMARY KEY,
            tenant_id      TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workspace_id   TEXT NOT NULL REFERENCES identity.workspaces(workspace_id) ON DELETE CASCADE,
            name           TEXT NOT NULL,
            description    TEXT NOT NULL DEFAULT '',
            created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX idx_projects_tenant_ws ON identity.projects(tenant_id, workspace_id);

        CREATE TABLE identity.project_members (
            project_id     TEXT NOT NULL REFERENCES identity.projects(project_id) ON DELETE CASCADE,
            tenant_id      TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            principal_id   TEXT NOT NULL REFERENCES identity.users(principal_id) ON DELETE CASCADE,
            role           TEXT NOT NULL CHECK (role IN ('project_admin', 'editor', 'viewer')),
            created_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (project_id, principal_id)
        );
        CREATE INDEX idx_project_members_tenant ON identity.project_members(tenant_id, principal_id);
        """
    )

    # -------------------------------------------------------------------------
    # runtime schema (checkpoints ownership, distributed leases, auto approvals)
    # -------------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE runtime.runtime_threads (
            runtime_thread_id TEXT PRIMARY KEY,
            tenant_id         TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            principal_id      TEXT NOT NULL REFERENCES identity.users(principal_id),
            scoped_thread_key TEXT NOT NULL UNIQUE,
            visibility        TEXT NOT NULL DEFAULT 'private' CHECK (visibility IN ('private', 'team')),
            created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX idx_runtime_threads_tenant ON runtime.runtime_threads(tenant_id);

        CREATE TABLE runtime.run_leases (
            thread_id      TEXT PRIMARY KEY,
            tenant_id      TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            principal_id   TEXT NOT NULL REFERENCES identity.users(principal_id),
            owner_id       TEXT NOT NULL,
            fencing_token  BIGINT NOT NULL DEFAULT 1,
            expires_at     TIMESTAMPTZ NOT NULL,
            updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX idx_run_leases_tenant ON runtime.run_leases(tenant_id);

        CREATE TABLE runtime.auto_approvals (
            call_key           TEXT PRIMARY KEY,
            tenant_id          TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            thread_id          TEXT NOT NULL,
            decision           TEXT NOT NULL,
            reason             TEXT NOT NULL,
            execution          TEXT NOT NULL DEFAULT 'pending',
            policy_fingerprint TEXT,
            created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX idx_auto_approvals_tenant_thread ON runtime.auto_approvals(tenant_id, thread_id);
        """
    )

    # -------------------------------------------------------------------------
    # capability schema (credential metadata + grants — zero plaintext in PG)
    # -------------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE capability.credentials (
            credential_id      TEXT PRIMARY KEY,
            tenant_id          TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            owner_principal_id TEXT NOT NULL REFERENCES identity.users(principal_id),
            name               TEXT NOT NULL,
            credential_type    TEXT NOT NULL,
            scope              TEXT NOT NULL CHECK (scope IN ('personal', 'project', 'organization')),
            vault_path         TEXT NOT NULL UNIQUE,
            project_id         TEXT NULL REFERENCES identity.projects(project_id) ON DELETE SET NULL,
            revoked_at         TIMESTAMPTZ NULL,
            created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX idx_credentials_tenant ON capability.credentials(tenant_id);

        CREATE TABLE capability.credential_grants (
            grant_id             TEXT PRIMARY KEY,
            tenant_id            TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            credential_id        TEXT NOT NULL REFERENCES capability.credentials(credential_id) ON DELETE CASCADE,
            grantee_principal_id TEXT NOT NULL REFERENCES identity.users(principal_id) ON DELETE CASCADE,
            permissions          TEXT[] NOT NULL,
            created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (credential_id, grantee_principal_id)
        );
        CREATE INDEX idx_credential_grants_tenant ON capability.credential_grants(tenant_id, credential_id);
        """
    )

    # -------------------------------------------------------------------------
    # audit schema (append-only for dap_app)
    # -------------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE audit.audit_events (
            audit_id      TEXT PRIMARY KEY,
            tenant_id     TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            principal_id  TEXT NOT NULL REFERENCES identity.users(principal_id),
            action        TEXT NOT NULL,
            resource_type TEXT NOT NULL,
            resource_id   TEXT NOT NULL,
            outcome       TEXT NOT NULL CHECK (outcome IN ('allow', 'deny', 'error')),
            metadata      JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX idx_audit_events_tenant_created ON audit.audit_events(tenant_id, created_at DESC);
        """
    )

    # -------------------------------------------------------------------------
    # Role grants for dap_app (NOBYPASSRLS)
    # -------------------------------------------------------------------------
    op.execute(
        """
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA identity TO dap_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA runtime TO dap_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA capability TO dap_app;
        GRANT SELECT, INSERT ON audit.audit_events TO dap_app;
        REVOKE UPDATE, DELETE, TRUNCATE ON audit.audit_events FROM dap_app;
        """
    )

    # -------------------------------------------------------------------------
    # Row-Level Security (ENABLE + FORCE) on ALL tenant-scoped tables
    # -------------------------------------------------------------------------
    rls_sql = """
    -- Helper expressions use NULLIF(current_setting(..., true), '') so unset vars fail closed (NULL -> false).

    -- identity.tenants
    ALTER TABLE identity.tenants ENABLE ROW LEVEL SECURITY;
    ALTER TABLE identity.tenants FORCE ROW LEVEL SECURITY;
    CREATE POLICY tenants_isolation ON identity.tenants
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

    -- identity.memberships: visible within active tenant OR own memberships during auth resolution
    ALTER TABLE identity.memberships ENABLE ROW LEVEL SECURITY;
    ALTER TABLE identity.memberships FORCE ROW LEVEL SECURITY;
    CREATE POLICY memberships_select ON identity.memberships FOR SELECT
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            OR principal_id = NULLIF(current_setting('app.principal_id', true), '')
        );
    CREATE POLICY memberships_write ON identity.memberships FOR ALL
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

    -- identity.workspaces: personal workspaces strictly private to owner_principal_id
    ALTER TABLE identity.workspaces ENABLE ROW LEVEL SECURITY;
    ALTER TABLE identity.workspaces FORCE ROW LEVEL SECURITY;
    CREATE POLICY workspaces_select ON identity.workspaces FOR SELECT
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (kind = 'team' OR owner_principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        );
    CREATE POLICY workspaces_insert ON identity.workspaces FOR INSERT
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (
                owner_principal_id = NULLIF(current_setting('app.principal_id', true), '')
                OR EXISTS (
                    SELECT 1 FROM identity.memberships m
                    WHERE m.tenant_id = tenant_id
                      AND m.principal_id = NULLIF(current_setting('app.principal_id', true), '')
                      AND m.role = 'org_admin'
                )
            )
        );
    CREATE POLICY workspaces_update_delete ON identity.workspaces FOR UPDATE
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (kind = 'team' OR owner_principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (kind = 'team' OR owner_principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        );
    CREATE POLICY workspaces_delete ON identity.workspaces FOR DELETE
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (kind = 'team' OR owner_principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        );

    -- identity.projects
    ALTER TABLE identity.projects ENABLE ROW LEVEL SECURITY;
    ALTER TABLE identity.projects FORCE ROW LEVEL SECURITY;
    CREATE POLICY projects_isolation ON identity.projects
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

    -- identity.project_members
    ALTER TABLE identity.project_members ENABLE ROW LEVEL SECURITY;
    ALTER TABLE identity.project_members FORCE ROW LEVEL SECURITY;
    CREATE POLICY project_members_isolation ON identity.project_members
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

    -- runtime.runtime_threads
    ALTER TABLE runtime.runtime_threads ENABLE ROW LEVEL SECURITY;
    ALTER TABLE runtime.runtime_threads FORCE ROW LEVEL SECURITY;
    CREATE POLICY runtime_threads_isolation ON runtime.runtime_threads
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (visibility = 'team' OR principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND principal_id = NULLIF(current_setting('app.principal_id', true), '')
        );

    -- runtime.run_leases
    ALTER TABLE runtime.run_leases ENABLE ROW LEVEL SECURITY;
    ALTER TABLE runtime.run_leases FORCE ROW LEVEL SECURITY;
    CREATE POLICY run_leases_isolation ON runtime.run_leases
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

    -- runtime.auto_approvals
    ALTER TABLE runtime.auto_approvals ENABLE ROW LEVEL SECURITY;
    ALTER TABLE runtime.auto_approvals FORCE ROW LEVEL SECURITY;
    CREATE POLICY auto_approvals_isolation ON runtime.auto_approvals
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

    -- capability.credentials: personal credentials strictly private to owner_principal_id
    ALTER TABLE capability.credentials ENABLE ROW LEVEL SECURITY;
    ALTER TABLE capability.credentials FORCE ROW LEVEL SECURITY;
    CREATE POLICY credentials_isolation ON capability.credentials
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (scope <> 'personal' OR owner_principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (scope <> 'personal' OR owner_principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        );

    -- capability.credential_grants
    ALTER TABLE capability.credential_grants ENABLE ROW LEVEL SECURITY;
    ALTER TABLE capability.credential_grants FORCE ROW LEVEL SECURITY;
    CREATE POLICY credential_grants_isolation ON capability.credential_grants
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

    -- audit.audit_events
    ALTER TABLE audit.audit_events ENABLE ROW LEVEL SECURITY;
    ALTER TABLE audit.audit_events FORCE ROW LEVEL SECURITY;
    CREATE POLICY audit_events_isolation ON audit.audit_events
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
    """
    op.execute(rls_sql)


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS audit CASCADE;")
    op.execute("DROP SCHEMA IF EXISTS capability CASCADE;")
    op.execute("DROP SCHEMA IF EXISTS runtime CASCADE;")
    op.execute("DROP SCHEMA IF EXISTS identity CASCADE;")
