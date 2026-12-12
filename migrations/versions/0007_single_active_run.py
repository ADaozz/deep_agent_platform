"""Reserve the branch before any workspace changes, including across API processes."""

from alembic import op

revision = "0007_single_active_run"
down_revision = "0006_private_chat"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE UNIQUE INDEX one_active_run_per_branch
        ON runtime.runs (tenant_id, branch_id)
        WHERE status NOT IN ('COMPLETED', 'CANCELLED', 'FAILED')
    """)


def downgrade() -> None:
    op.drop_index("one_active_run_per_branch", schema="runtime")
