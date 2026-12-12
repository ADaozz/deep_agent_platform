"""Progress belongs to an immutable document version, outside the publication transaction."""

from alembic import op

revision = "0016_document_indexing"
down_revision = "0015_run_knowledge"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE knowledge.ingestion (
          tenant_id text NOT NULL, principal_id text NOT NULL,
          file_id text NOT NULL REFERENCES artifact.files ON DELETE CASCADE,
          version_id text NOT NULL, state text NOT NULL,
          chunks integer NOT NULL DEFAULT 0, updated_at timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY(tenant_id,principal_id,file_id,version_id)
        );
        ALTER TABLE knowledge.ingestion ENABLE ROW LEVEL SECURITY;
        ALTER TABLE knowledge.ingestion FORCE ROW LEVEL SECURITY;
        CREATE POLICY private ON knowledge.ingestion USING (
          tenant_id=current_setting('app.tenant_id',true) AND principal_id=current_setting('app.principal_id',true)
        );
        GRANT SELECT, INSERT, UPDATE ON knowledge.ingestion TO dap_app;
    """)


def downgrade():
    op.drop_table("ingestion", schema="knowledge")
