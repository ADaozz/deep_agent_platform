"""Persist versioned, server-issued group block descriptors alongside the shared message."""

from alembic import op

revision = "0044_group_blocks"
down_revision = "0043_group_execution"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE collab.message_meta
            ADD COLUMN schema_version smallint,
            ADD COLUMN blocks jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(blocks) = 'array'),
            ADD COLUMN report_for text;
        CREATE UNIQUE INDEX group_report_once ON collab.message_meta (tenant_id, group_id, report_for)
            WHERE report_for IS NOT NULL;
    """)


def downgrade() -> None:
    op.execute("""
        DROP INDEX collab.group_report_once;
        ALTER TABLE collab.message_meta DROP COLUMN blocks, DROP COLUMN schema_version, DROP COLUMN report_for;
    """)
