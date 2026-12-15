"""Keep the attention feed independent of completed run history."""

from alembic import op

revision = "0030_attention_candidates"
down_revision = "0029_membership_spaces"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE INDEX idx_attention_candidates ON runtime.runs (tenant_id, principal_id, updated_at DESC)
        WHERE status IN ('WAITING_INPUT', 'FAILED')
    """)


def downgrade() -> None:
    op.execute("DROP INDEX runtime.idx_attention_candidates")
