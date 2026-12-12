"""File references visible at the moment a conversation node was committed."""
from alembic import op

revision = "0010_message_files"
down_revision = "0009_run_skill_versions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE conversation.message_nodes ADD COLUMN file_snapshot jsonb
        CHECK (jsonb_typeof(file_snapshot) = 'object')
    """)


def downgrade() -> None:
    op.drop_column("message_nodes", "file_snapshot", schema="conversation")
