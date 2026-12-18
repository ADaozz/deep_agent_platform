"""Fix knowledge search_index GIN opclass for '?' operator and add pg_trgm index on chunks.

Revision ID: 0037_knowledge_retrieval_indexes
Revises: 0036_attention_center
Create Date: 2026-12-18
"""

from __future__ import annotations

from alembic import op

revision = "0037_knowledge_retrieval_indexes"
down_revision = "0036_attention_center"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE EXTENSION IF NOT EXISTS pg_trgm;

        DROP INDEX IF EXISTS knowledge.idx_knowledge_search_freq_gin;
        CREATE INDEX idx_knowledge_search_freq_gin
            ON knowledge.search_index USING gin (frequencies);

        CREATE INDEX IF NOT EXISTS idx_knowledge_chunks_body_trgm
            ON knowledge.chunks USING gin (lower(body) gin_trgm_ops);
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP INDEX IF EXISTS knowledge.idx_knowledge_chunks_body_trgm;
        DROP INDEX IF EXISTS knowledge.idx_knowledge_search_freq_gin;
        CREATE INDEX idx_knowledge_search_freq_gin
            ON knowledge.search_index USING gin (frequencies jsonb_path_ops);
        """
    )
