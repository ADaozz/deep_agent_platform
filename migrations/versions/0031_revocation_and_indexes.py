"""Harden cross-principal revocation triggers, project-delete revocation, branch_convergences RLS, project slug uniqueness, and vector/GIN indexes."""

from __future__ import annotations

from alembic import op

revision = "0031_revocation_and_indexes"
down_revision = "0030_attention_candidates"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        -- 1. Prevent future revision ID truncation crashes (default Alembic VARCHAR(32) was 1 char from overflow).
        ALTER TABLE IF EXISTS public.alembic_version
            ALTER COLUMN version_num TYPE varchar(128);

        -- 2. Upgrade file-deletion purge/revocation triggers to SECURITY DEFINER so deleting a shared org/project
        --    file purges chunks/ingestion/search_index and revokes ALL principals' derived memories & archives under FORCE RLS.
        CREATE OR REPLACE FUNCTION knowledge.purge_deleted() RETURNS trigger
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
            DELETE FROM knowledge.search_index
             WHERE tenant_id = NEW.tenant_id AND file_id = NEW.file_id;
            DELETE FROM knowledge.ingestion
             WHERE tenant_id = NEW.tenant_id AND file_id = NEW.file_id;
            DELETE FROM knowledge.chunks
             WHERE tenant_id = NEW.tenant_id AND file_id = NEW.file_id;
            DELETE FROM knowledge.members
             WHERE tenant_id = NEW.tenant_id AND file_id = NEW.file_id;
            RETURN NEW;
        END $$;

        CREATE OR REPLACE FUNCTION memory.revoke_deleted_file() RETURNS trigger
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
            UPDATE memory.items m
               SET status = 'revoked', updated_at = now()
             WHERE m.tenant_id = NEW.tenant_id
               AND m.status = 'active'
               AND (
                   NEW.file_id = ANY(m.source_file_ids)
                   OR EXISTS (
                       SELECT 1 FROM memory.lineage l
                       WHERE l.memory_id = m.memory_id
                         AND l.resource_type = 'file'
                         AND l.resource_id = NEW.file_id
                   )
               );
            UPDATE runtime.context_archives a
               SET revoked_at = now()
             WHERE a.tenant_id = NEW.tenant_id
               AND a.revoked_at IS NULL
               AND EXISTS (
                   SELECT 1 FROM conversation.message_nodes mn
                   WHERE mn.tenant_id = a.tenant_id
                     AND mn.conversation_id = a.conversation_id
                     AND (
                         mn.attachments::text LIKE ('%' || NEW.file_id || '%')
                         OR mn.file_snapshot::text LIKE ('%' || NEW.file_id || '%')
                     )
               );
            RETURN NEW;
        END $$;

        -- 3. Atomically revoke project-scoped memories, archives, and conversations BEFORE project deletion so
        --    ON DELETE SET NULL on project_id can NEVER promote deleted project content into global recall.
        CREATE OR REPLACE FUNCTION memory.revoke_deleted_project() RETURNS trigger
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        BEGIN
            UPDATE runtime.context_archives
               SET revoked_at = now()
             WHERE tenant_id = OLD.tenant_id
               AND project_id = OLD.project_id
               AND revoked_at IS NULL;

            UPDATE memory.items m
               SET status = 'revoked', updated_at = now()
             WHERE m.tenant_id = OLD.tenant_id
               AND m.status = 'active'
               AND (
                   m.project_id = OLD.project_id
                   OR EXISTS (
                       SELECT 1 FROM conversation.conversations c
                       WHERE c.tenant_id = OLD.tenant_id
                         AND c.conversation_id = m.source_conversation_id
                         AND c.project_id = OLD.project_id
                   )
               );

            UPDATE conversation.conversations
               SET status = 'deleted', updated_at = now()
             WHERE tenant_id = OLD.tenant_id
               AND project_id = OLD.project_id
               AND status != 'deleted';
            RETURN OLD;
        END $$;

        DROP TRIGGER IF EXISTS revoke_memory_on_project_delete ON identity.projects;
        CREATE TRIGGER revoke_memory_on_project_delete
            BEFORE DELETE ON identity.projects
            FOR EACH ROW
            EXECUTE FUNCTION memory.revoke_deleted_project();

        -- 4. Harden conversation.branch_convergences RLS to enforce conversation owner isolation (matching branches).
        DROP POLICY IF EXISTS branch_convergences_tenant_iso ON conversation.branch_convergences;
        DROP POLICY IF EXISTS branch_convergences_owner_iso ON conversation.branch_convergences;
        CREATE POLICY branch_convergences_owner_iso ON conversation.branch_convergences
            USING (
                tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
                AND EXISTS (
                    SELECT 1 FROM conversation.conversations c
                    WHERE c.conversation_id = branch_convergences.conversation_id
                      AND c.tenant_id = branch_convergences.tenant_id
                      AND c.owner_principal_id = NULLIF(current_setting('app.principal_id', true), '')
                )
            )
            WITH CHECK (
                tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
                AND EXISTS (
                    SELECT 1 FROM conversation.conversations c
                    WHERE c.conversation_id = branch_convergences.conversation_id
                      AND c.tenant_id = branch_convergences.tenant_id
                      AND c.owner_principal_id = NULLIF(current_setting('app.principal_id', true), '')
                )
            );

        -- 5. Include project_id in active skill & connector definition slug uniqueness so multiple projects
        --    within the same tenant can reuse identical slugs independently.
        DROP INDEX IF EXISTS capability.uq_skills_active_slug;
        CREATE UNIQUE INDEX uq_skills_active_slug
            ON capability.skills (
                tenant_id,
                scope,
                (CASE
                    WHEN scope = 'personal' THEN owner_principal_id
                    WHEN scope = 'project' THEN COALESCE(project_id, '')
                    ELSE ''
                END),
                slug
            )
            WHERE deleted_at IS NULL;

        DROP INDEX IF EXISTS capability.uq_connector_defs_slug;
        CREATE UNIQUE INDEX uq_connector_defs_slug
            ON capability.connector_definitions (
                tenant_id,
                scope,
                (CASE
                    WHEN scope = 'personal' THEN owner_principal_id
                    WHEN scope = 'project' THEN COALESCE(project_id, '')
                    ELSE ''
                END),
                slug
            )
            WHERE deleted_at IS NULL;

        -- 6. Vector HNSW + JSONB GIN indexes for fast cold knowledge & memory hybrid retrieval.
        CREATE INDEX IF NOT EXISTS idx_knowledge_search_embedding_hnsw
            ON knowledge.search_index USING hnsw (embedding vector_cosine_ops);
        CREATE INDEX IF NOT EXISTS idx_knowledge_search_freq_gin
            ON knowledge.search_index USING gin (frequencies jsonb_path_ops);
        CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_embedding_hnsw
            ON knowledge.chunks USING hnsw (embedding vector_cosine_ops);
        CREATE INDEX IF NOT EXISTS idx_memory_items_embedding_hnsw
            ON memory.items USING hnsw (embedding vector_cosine_ops)
            WHERE status = 'active' AND embedding IS NOT NULL;
    """)


def downgrade() -> None:
    op.execute("""
        DROP INDEX IF EXISTS memory.idx_memory_items_embedding_hnsw;
        DROP INDEX IF EXISTS knowledge.idx_knowledge_chunks_embedding_hnsw;
        DROP INDEX IF EXISTS knowledge.idx_knowledge_search_freq_gin;
        DROP INDEX IF EXISTS knowledge.idx_knowledge_search_embedding_hnsw;

        DROP INDEX IF EXISTS capability.uq_connector_defs_slug;
        CREATE UNIQUE INDEX uq_connector_defs_slug
            ON capability.connector_definitions (
                tenant_id,
                scope,
                (CASE WHEN scope = 'personal' THEN owner_principal_id ELSE '' END),
                slug
            )
            WHERE deleted_at IS NULL;

        DROP INDEX IF EXISTS capability.uq_skills_active_slug;
        CREATE UNIQUE INDEX uq_skills_active_slug
            ON capability.skills (
                tenant_id,
                scope,
                (CASE WHEN scope = 'personal' THEN owner_principal_id ELSE '' END),
                slug
            )
            WHERE deleted_at IS NULL;

        DROP POLICY IF EXISTS branch_convergences_owner_iso ON conversation.branch_convergences;
        CREATE POLICY branch_convergences_tenant_iso ON conversation.branch_convergences
            USING (tenant_id = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true));

        DROP TRIGGER IF EXISTS revoke_memory_on_project_delete ON identity.projects;
        DROP FUNCTION IF EXISTS memory.revoke_deleted_project();

        CREATE OR REPLACE FUNCTION memory.revoke_deleted_file() RETURNS trigger LANGUAGE plpgsql AS $$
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

        CREATE OR REPLACE FUNCTION knowledge.purge_deleted() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            DELETE FROM knowledge.chunks WHERE file_id=NEW.file_id;
            DELETE FROM knowledge.members WHERE file_id=NEW.file_id;
            RETURN NEW;
        END $$;
    """)
