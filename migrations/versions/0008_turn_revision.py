"""Bind failure recovery to exactly one claimed execution."""
from alembic import op

revision = "0008_turn_revision"
down_revision = "0007_single_active_run"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE runtime.runs ADD COLUMN turn_revision timestamptz")


def downgrade() -> None:
    op.drop_column("runs", "turn_revision", schema="runtime")
