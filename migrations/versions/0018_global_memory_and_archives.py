"""Global/project long-term memory, conversation memory policy, searchable archives, and revocation lineage."""

from alembic import op

revision = "0018_global_memory_and_archives"
down_revision = "0017_project_knowledge_spaces"
branch_labels = depends_on = None


def upgrade() -> None:
    op.execute("""
        -- 1. Per-conversation MemoryPolicy switches (default enabled; independent from file knowledge RAG).
        ALTER TABLE conversation.conversations
            ADD COLUMN memory_global_read boolean NOT NULL DEFAULT true,
            ADD COLUMN memory_global_write boolean NOT NULL DEFAULT true,
            ADD COLUMN memory_archive_recall boolean NOT NULL DEFAULT true,
            ADD COLUMN memory_project_enabled boolean NOT NULL DEFAULT true;

        -- 2. Searchable compaction archive projections + revocation support (keeping checkpoint authoritative).
        ALTER TABLE runtime.context_archives
            ADD COLUMN project_id text NULL REFERENCES identity.projects(project_id) ON DELETE SET NULL,
            ADD COLUMN summary_text text NOT NULL DEFAULT '',
            ADD COLUMN constraints jsonb NOT NULL DEFAULT '[]'::jsonb,
            ADD COLUMN decisions jsonb NOT NULL DEFAULT '[]'::jsonb,
            ADD COLUMN raw_message_count integer NOT NULL DEFAULT 0,
            ADD COLUMN revoked_at timestamptz NULL;
        GRANT UPDATE ON runtime.context_archives TO dap_app;
        CREATE INDEX ix_context_archives_recall
            ON runtime.context_archives (tenant_id, principal_id, created_at DESC)
            WHERE revoked_at IS NULL;

        -- 3. Dedicated memory schema with strict tenant + principal RLS (NOBYPASSRLS).
        CREATE SCHEMA memory;
        GRANT USAGE ON SCHEMA memory TO dap_app;

        CREATE TABLE memory.items (
            memory_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            principal_id text NOT NULL REFERENCES identity.users(principal_id),
            scope text NOT NULL CHECK (scope IN ('global', 'project')),
            project_id text NULL REFERENCES identity.projects(project_id) ON DELETE CASCADE,
            kind text NOT NULL CHECK (kind IN ('preference', 'fact', 'decision', 'constraint')),
            memory_key text NOT NULL,
            content text NOT NULL,
            version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            status text NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'superseded', 'expired', 'deleted', 'revoked')),
            confidence real NOT NULL DEFAULT 1.0,
            source_conversation_id text NULL REFERENCES conversation.conversations(conversation_id) ON DELETE SET NULL,
            source_branch_id text NULL REFERENCES conversation.branches(branch_id) ON DELETE SET NULL,
            source_run_id text NULL,
            source_archive_id text NULL,
            source_file_ids text[] NOT NULL DEFAULT ARRAY[]::text[],
            supersedes_memory_id text NULL REFERENCES memory.items(memory_id) ON DELETE SET NULL,
            expires_at timestamptz NULL,
            embedding vector(1024) NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CHECK (
                (scope = 'global' AND project_id IS NULL)
                OR (scope = 'project' AND project_id IS NOT NULL)
            )
        );

        -- Enforce at most one active version per (tenant, principal, scope, project, key).
        CREATE UNIQUE INDEX uq_memory_items_active_key
            ON memory.items (tenant_id, principal_id, scope, COALESCE(project_id, ''), memory_key)
            WHERE status = 'active';
        CREATE INDEX ix_memory_items_lookup
            ON memory.items (tenant_id, principal_id, status, updated_at DESC);
        CREATE INDEX ix_memory_items_project
            ON memory.items (tenant_id, principal_id, project_id)
            WHERE status = 'active' AND project_id IS NOT NULL;

        CREATE TABLE memory.lineage (
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            principal_id text NOT NULL REFERENCES identity.users(principal_id),
            memory_id text NOT NULL REFERENCES memory.items(memory_id) ON DELETE CASCADE,
            resource_type text NOT NULL CHECK (resource_type IN ('conversation', 'branch', 'archive', 'file', 'project')),
            resource_id text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, principal_id, memory_id, resource_type, resource_id)
        );
        CREATE INDEX ix_memory_lineage_resource
            ON memory.lineage (tenant_id, principal_id, resource_type, resource_id);

        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA memory TO dap_app;

        ALTER TABLE memory.items ENABLE ROW LEVEL SECURITY;
        ALTER TABLE memory.items FORCE ROW LEVEL SECURITY;
        CREATE POLICY private ON memory.items USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND principal_id = NULLIF(current_setting('app.principal_id', true), '')
        );

        ALTER TABLE memory.lineage ENABLE ROW LEVEL SECURITY;
        ALTER TABLE memory.lineage FORCE ROW LEVEL SECURITY;
        CREATE POLICY private ON memory.lineage USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND principal_id = NULLIF(current_setting('app.principal_id', true), '')
        );

        -- Propagate file deletion automatically to derived memories under RLS.
        CREATE FUNCTION memory.revoke_deleted_file() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE memory.items m
               SET status = 'revoked', updated_at = now()
             WHERE m.status = 'active'
               AND (
                   NEW.file_id = ANY(m.source_file_ids)
                   OR EXISTS (
                       SELECT 1 FROM memory.lineage l
                       WHERE l.memory_id = m.memory_id
                         AND l.resource_type = 'file'
                         AND l.resource_id = NEW.file_id
                   )
               );
            RETURN NEW;
        END $$;

        CREATE TRIGGER revoke_memory_on_file_delete
            AFTER UPDATE OF status ON artifact.files
            FOR EACH ROW WHEN (NEW.status = 'deleted')
            EXECUTE FUNCTION memory.revoke_deleted_file();
    """)


def downgrade() -> None:
    op.execute("""
        DROP TRIGGER IF EXISTS revoke_memory_on_file_delete ON artifact.files;
        DROP FUNCTION IF EXISTS memory.revoke_deleted_file();
        DROP TABLE IF EXISTS memory.lineage;
        DROP TABLE IF EXISTS memory.items;
        DROP SCHEMA IF EXISTS memory;

        DROP INDEX IF EXISTS runtime.ix_context_archives_recall;
        ALTER TABLE runtime.context_archives
            DROP COLUMN IF EXISTS revoked_at,
            DROP COLUMN IF EXISTS raw_message_count,
            DROP COLUMN IF EXISTS decisions,
            DROP COLUMN IF EXISTS constraints,
            DROP COLUMN IF EXISTS summary_text,
            DROP COLUMN IF EXISTS project_id;

        ALTER TABLE conversation.conversations
            DROP COLUMN IF EXISTS memory_project_enabled,
            DROP COLUMN IF EXISTS memory_archive_recall,
            DROP COLUMN IF EXISTS memory_global_write,
            DROP COLUMN IF EXISTS memory_global_read;
    """)
