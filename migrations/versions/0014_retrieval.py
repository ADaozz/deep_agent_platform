"""Versioned search projections, rebuilt from existing chunks without replacing legacy vectors."""

from alembic import op

revision = "0014_retrieval"
down_revision = "0013_knowledge"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE knowledge.search_index(
        tenant_id text NOT NULL, principal_id text NOT NULL, file_id text NOT NULL,
        version_id text NOT NULL, ordinal int NOT NULL, generation text NOT NULL,
        embedding vector(1024) NOT NULL, frequencies jsonb NOT NULL,
        length int NOT NULL CHECK(length>0),
        PRIMARY KEY(tenant_id,principal_id,generation,file_id,version_id,ordinal),
        FOREIGN KEY(tenant_id,principal_id,file_id,version_id,ordinal)
            REFERENCES knowledge.chunks ON DELETE CASCADE
    );
    ALTER TABLE knowledge.search_index ENABLE ROW LEVEL SECURITY;
    ALTER TABLE knowledge.search_index FORCE ROW LEVEL SECURITY;
    CREATE POLICY private ON knowledge.search_index USING (
        tenant_id=current_setting('app.tenant_id',true)
        AND principal_id=current_setting('app.principal_id',true)
    );
    GRANT SELECT,INSERT,DELETE ON knowledge.search_index TO dap_app;
    """)


def downgrade():
    op.drop_table("search_index", schema="knowledge")
