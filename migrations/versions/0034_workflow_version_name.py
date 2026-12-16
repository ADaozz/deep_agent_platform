"""Add editable display name column to workflow.versions.

Revision ID: 0034_workflow_version_name
Revises: 0033_managed_sessions
Create Date: 2026-12-16
"""

from __future__ import annotations

from alembic import op

revision = "0034_workflow_version_name"
down_revision = "0033_managed_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE workflow.versions
            ADD COLUMN IF NOT EXISTS name TEXT NOT NULL DEFAULT '';
        GRANT UPDATE (name) ON workflow.versions TO dap_app;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        REVOKE UPDATE (name) ON workflow.versions FROM dap_app;
        ALTER TABLE workflow.versions
            DROP COLUMN IF EXISTS name;
        """
    )
