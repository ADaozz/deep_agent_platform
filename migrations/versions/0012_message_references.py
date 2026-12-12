"""Immutable secondary edges on private conversation nodes."""
from alembic import op

revision = "0012_message_references"
down_revision = "0011_branch_archive"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE conversation.message_nodes ADD COLUMN source_heads jsonb NOT NULL DEFAULT '{}'
        CHECK (jsonb_typeof(source_heads) = 'object')
    """)


def downgrade() -> None:
    op.drop_column("message_nodes", "source_heads", schema="conversation")
