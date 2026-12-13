"""Extend org-shared (visibility='tenant') RLS to knowledge.search_index and knowledge.ingestion."""

from __future__ import annotations

from alembic import op

revision = "0021_org_shared_knowledge_rls"
down_revision = "0020_sprint_f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DROP POLICY IF EXISTS private ON knowledge.search_index;
        CREATE POLICY search_index_select ON knowledge.search_index FOR SELECT USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1
                    FROM knowledge.members m
                    JOIN knowledge.spaces s
                      ON s.tenant_id = m.tenant_id
                     AND s.principal_id = m.principal_id
                     AND s.space_id = m.space_id
                    WHERE m.tenant_id = knowledge.search_index.tenant_id
                      AND m.file_id = knowledge.search_index.file_id
                      AND s.visibility = 'tenant'
                )
            )
        );
        CREATE POLICY search_index_insert ON knowledge.search_index FOR INSERT WITH CHECK (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1
                    FROM knowledge.members m
                    JOIN knowledge.spaces s
                      ON s.tenant_id = m.tenant_id
                     AND s.principal_id = m.principal_id
                     AND s.space_id = m.space_id
                    WHERE m.tenant_id = knowledge.search_index.tenant_id
                      AND m.file_id = knowledge.search_index.file_id
                      AND s.visibility = 'tenant'
                )
            )
        );
        CREATE POLICY search_index_delete ON knowledge.search_index FOR DELETE USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND principal_id = current_setting('app.principal_id', true)
        );

        DROP POLICY IF EXISTS private ON knowledge.ingestion;
        CREATE POLICY ingestion_select ON knowledge.ingestion FOR SELECT USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1
                    FROM knowledge.members m
                    JOIN knowledge.spaces s
                      ON s.tenant_id = m.tenant_id
                     AND s.principal_id = m.principal_id
                     AND s.space_id = m.space_id
                    WHERE m.tenant_id = knowledge.ingestion.tenant_id
                      AND m.file_id = knowledge.ingestion.file_id
                      AND s.visibility = 'tenant'
                )
            )
        );
        CREATE POLICY ingestion_write ON knowledge.ingestion FOR ALL USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND principal_id = current_setting('app.principal_id', true)
        ) WITH CHECK (
            tenant_id = current_setting('app.tenant_id', true)
            AND principal_id = current_setting('app.principal_id', true)
        );
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP POLICY IF EXISTS ingestion_select ON knowledge.ingestion;
        DROP POLICY IF EXISTS ingestion_write ON knowledge.ingestion;
        CREATE POLICY private ON knowledge.ingestion USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND principal_id = current_setting('app.principal_id', true)
        );

        DROP POLICY IF EXISTS search_index_select ON knowledge.search_index;
        DROP POLICY IF EXISTS search_index_insert ON knowledge.search_index;
        DROP POLICY IF EXISTS search_index_delete ON knowledge.search_index;
        CREATE POLICY private ON knowledge.search_index USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND principal_id = current_setting('app.principal_id', true)
        );
        """
    )
