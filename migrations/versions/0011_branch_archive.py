"""Archive branches without changing ancestry or deleting messages."""
from alembic import op

revision = "0011_branch_archive"
down_revision = "0010_message_files"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE conversation.branches ADD COLUMN archived boolean NOT NULL DEFAULT false,
        ADD CONSTRAINT main_branch_active CHECK (NOT (is_default AND archived))
    """)


def downgrade() -> None:
    op.drop_column("branches", "archived", schema="conversation")
