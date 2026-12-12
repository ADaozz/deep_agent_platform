"""Turn-scoped knowledge selection, bounded reads and stable citation identifiers."""

from alembic import op

revision = "0015_run_knowledge"
down_revision = "0014_retrieval"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE runtime.runs
        ADD COLUMN knowledge_space_id text,
        ADD COLUMN knowledge_calls integer NOT NULL DEFAULT 0,
        ADD COLUMN knowledge_sources jsonb NOT NULL DEFAULT '[]'
    """)


def downgrade():
    op.execute("""
        ALTER TABLE runtime.runs DROP COLUMN knowledge_space_id,
        DROP COLUMN knowledge_calls, DROP COLUMN knowledge_sources
    """)
