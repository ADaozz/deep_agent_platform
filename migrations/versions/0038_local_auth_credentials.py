"""Add password_hash column and lower(email) index on identity.users for local email/password auth.

Revision ID: 0038_local_auth_credentials
Revises: 0037_knowledge_retrieval_indexes
Create Date: 2026-12-23
"""

from __future__ import annotations

from alembic import op

revision = "0038_local_auth_credentials"
down_revision = "0037_knowledge_retrieval_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE identity.users
            ADD COLUMN IF NOT EXISTS password_hash TEXT NULL;

        CREATE UNIQUE INDEX IF NOT EXISTS idx_identity_users_lower_email_password
            ON identity.users (lower(email))
            WHERE password_hash IS NOT NULL;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP INDEX IF EXISTS identity.idx_identity_users_lower_email_password;
        ALTER TABLE identity.users
            DROP COLUMN IF EXISTS password_hash;
        """
    )
