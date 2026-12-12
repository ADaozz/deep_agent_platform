"""Private knowledge collections and rebuildable evidence."""

from alembic import op

revision = "0013_knowledge"
down_revision = "0012_message_references"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
    ALTER TABLE artifact.files DROP CONSTRAINT files_source_check,
        ADD CONSTRAINT files_source_check CHECK (source IN ('upload','artifact','knowledge'));
    CREATE SCHEMA knowledge;
    GRANT USAGE ON SCHEMA knowledge TO dap_app;
    CREATE TABLE knowledge.spaces (
        tenant_id text NOT NULL REFERENCES identity.tenants ON DELETE CASCADE,
        principal_id text NOT NULL REFERENCES identity.users,
        space_id text NOT NULL, name text NOT NULL,
        PRIMARY KEY (tenant_id,principal_id,space_id)
    );
    CREATE TABLE knowledge.members (
        tenant_id text NOT NULL, principal_id text NOT NULL, space_id text NOT NULL,
        file_id text NOT NULL REFERENCES artifact.files ON DELETE CASCADE,
        PRIMARY KEY (tenant_id,principal_id,space_id,file_id),
        FOREIGN KEY (tenant_id,principal_id,space_id) REFERENCES knowledge.spaces ON DELETE CASCADE
    );
    CREATE TABLE knowledge.chunks (
        tenant_id text NOT NULL, principal_id text NOT NULL,
        file_id text NOT NULL REFERENCES artifact.files ON DELETE CASCADE,
        version_id text NOT NULL, ordinal int NOT NULL, location text NOT NULL,
        body text NOT NULL, embedding vector(384) NOT NULL,
        PRIMARY KEY (tenant_id,principal_id,file_id,version_id,ordinal)
    );
    GRANT SELECT,INSERT,DELETE ON ALL TABLES IN SCHEMA knowledge TO dap_app;
    CREATE FUNCTION knowledge.purge_deleted() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        DELETE FROM knowledge.chunks WHERE file_id=NEW.file_id;
        DELETE FROM knowledge.members WHERE file_id=NEW.file_id;
        RETURN NEW;
    END $$;
    CREATE TRIGGER purge_knowledge AFTER UPDATE OF status ON artifact.files
        FOR EACH ROW WHEN (NEW.status='deleted') EXECUTE FUNCTION knowledge.purge_deleted();
    """)
    for table in ("spaces", "members", "chunks"):
        op.execute(f"""
        ALTER TABLE knowledge.{table} ENABLE ROW LEVEL SECURITY;
        ALTER TABLE knowledge.{table} FORCE ROW LEVEL SECURITY;
        CREATE POLICY private ON knowledge.{table} USING (
            tenant_id=current_setting('app.tenant_id',true)
            AND principal_id=current_setting('app.principal_id',true)
        );
        """)


def downgrade():
    # Refuse downgrade while dedicated uploads exist. Never promote private files to Base.
    op.execute("""
    ALTER TABLE artifact.files DROP CONSTRAINT files_source_check,
        ADD CONSTRAINT files_source_check CHECK (source IN ('upload','artifact'));
    DROP TRIGGER purge_knowledge ON artifact.files;
    DROP FUNCTION knowledge.purge_deleted();
    DROP TABLE knowledge.members, knowledge.chunks, knowledge.spaces;
    DROP SCHEMA knowledge;
    """)
