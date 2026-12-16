"""Add native SMTP email transport to connector definitions.

Revision ID: 0032_smtp_connector_transport
Revises: 0031_revocation_and_indexes
Create Date: 2026-12-15
"""

from __future__ import annotations

from alembic import op

revision = "0032_smtp_connector_transport"
down_revision = "0031_revocation_and_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE capability.connector_definitions
            DROP CONSTRAINT IF EXISTS connector_definitions_transport_check;
        ALTER TABLE capability.connector_definitions
            ADD CONSTRAINT connector_definitions_transport_check
            CHECK (transport IN ('streamable_http', 'stdio', 'http_session', 'smtp'));
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM capability.connector_definitions WHERE transport = 'smtp';
        ALTER TABLE capability.connector_definitions
            DROP CONSTRAINT IF EXISTS connector_definitions_transport_check;
        ALTER TABLE capability.connector_definitions
            ADD CONSTRAINT connector_definitions_transport_check
            CHECK (transport IN ('streamable_http', 'stdio', 'http_session'));
        """
    )
