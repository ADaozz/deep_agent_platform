"""Preserve the authorized skill ceiling across dispatch and resume."""
from alembic import op

revision = "0009_run_skill_versions"
down_revision = "0008_turn_revision"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE runtime.runs ADD COLUMN skill_versions jsonb NOT NULL DEFAULT '{}'
        CHECK (jsonb_typeof(skill_versions) = 'object')
    """)


def downgrade() -> None:
    op.drop_column("runs", "skill_versions", schema="runtime")
