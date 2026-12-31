"""Keep scoped group project creation receipts across edits and project deletion."""

from alembic import op

revision = "0045_project_creation"
down_revision = "0044_group_blocks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE identity.project_creation_requests (
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            principal_id text NOT NULL REFERENCES identity.users(principal_id) ON DELETE CASCADE,
            workspace_id text NOT NULL REFERENCES identity.workspaces(workspace_id) ON DELETE CASCADE,
            group_id text NOT NULL REFERENCES collab.groups(group_id) ON DELETE CASCADE,
            key_digest text NOT NULL,
            request_fingerprint text NOT NULL,
            project_id text NOT NULL,
            PRIMARY KEY (tenant_id, principal_id, workspace_id, group_id, key_digest)
        );
        ALTER TABLE identity.project_creation_requests ENABLE ROW LEVEL SECURITY;
        ALTER TABLE identity.project_creation_requests FORCE ROW LEVEL SECURITY;
        CREATE POLICY project_creation_owner ON identity.project_creation_requests USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND principal_id = NULLIF(current_setting('app.principal_id', true), '')
        );
        GRANT SELECT, INSERT ON identity.project_creation_requests TO dap_app;
    """)


def downgrade() -> None:
    op.execute("DROP TABLE identity.project_creation_requests")
