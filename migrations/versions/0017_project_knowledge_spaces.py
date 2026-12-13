"""Bind private knowledge spaces explicitly to projects for default Dynamic Agent scope."""

from alembic import op

revision = "0017_project_knowledge_spaces"
down_revision = "0016_document_indexing"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE knowledge.project_spaces (
            tenant_id text NOT NULL REFERENCES identity.tenants ON DELETE CASCADE,
            principal_id text NOT NULL REFERENCES identity.users,
            project_id text NOT NULL REFERENCES identity.projects(project_id) ON DELETE CASCADE,
            space_id text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, principal_id, project_id, space_id),
            FOREIGN KEY (tenant_id, principal_id, space_id)
                REFERENCES knowledge.spaces(tenant_id, principal_id, space_id) ON DELETE CASCADE
        );
        CREATE INDEX ix_knowledge_project_spaces_lookup
            ON knowledge.project_spaces (tenant_id, principal_id, project_id);
        ALTER TABLE knowledge.project_spaces ENABLE ROW LEVEL SECURITY;
        ALTER TABLE knowledge.project_spaces FORCE ROW LEVEL SECURITY;
        CREATE POLICY private ON knowledge.project_spaces USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND principal_id = current_setting('app.principal_id', true)
        );
        GRANT SELECT, INSERT, DELETE ON knowledge.project_spaces TO dap_app;
    """)


def downgrade():
    op.drop_table("project_spaces", schema="knowledge")
