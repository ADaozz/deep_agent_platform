"""Remove the write-only ANN graph for exact, space-scoped lexical candidates.

The 384-dimensional term-hash fallback orders visible rows by distance and
source_id. Its exact top-k (including ties) is not a global approximate ANN
search. Hybrid search_index and memory ANN indexes remain unchanged.
"""

from alembic import op

revision = "0037_exact_lexical_candidates"
down_revision = "0036_attention_center"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS knowledge.idx_knowledge_chunks_embedding_hnsw")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_knowledge_chunks_embedding_hnsw "
            "ON knowledge.chunks USING hnsw (embedding vector_cosine_ops)"
        )
