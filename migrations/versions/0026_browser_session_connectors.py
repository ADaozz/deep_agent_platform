"""Add personal-only Browser Session credentials and HTTP_SESSION connectors (M5).

Revision ID: 0026_browser_session_connectors
Revises: 0025_scoped_rbac_and_policies
Create Date: 2026-12-14

Strictly additive migration enforcing at the PostgreSQL constraint layer that:
- `browser_session` credentials can NEVER exist in `organization` or `project` scope.
- `http_session` transport / `browser_session` auth connector definitions can NEVER exist
  in `organization` or `project` scope.
"""

from __future__ import annotations

from alembic import op

revision = "0026_browser_session_connectors"
down_revision = "0025_scoped_rbac_and_policies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE capability.credentials
            DROP CONSTRAINT IF EXISTS credentials_browser_session_personal_only_check;
        ALTER TABLE capability.credentials
            ADD CONSTRAINT credentials_browser_session_personal_only_check
            CHECK (credential_type <> 'browser_session' OR scope = 'personal');

        ALTER TABLE capability.connector_definitions
            DROP CONSTRAINT IF EXISTS connector_definitions_transport_check;
        ALTER TABLE capability.connector_definitions
            ADD CONSTRAINT connector_definitions_transport_check
            CHECK (transport IN ('streamable_http', 'stdio', 'http_session'));

        ALTER TABLE capability.connector_definitions
            DROP CONSTRAINT IF EXISTS connector_definitions_auth_type_check;
        ALTER TABLE capability.connector_definitions
            ADD CONSTRAINT connector_definitions_auth_type_check
            CHECK (auth_type IN ('none', 'api_key', 'bearer', 'oauth', 'browser_session'));

        ALTER TABLE capability.connector_definitions
            DROP CONSTRAINT IF EXISTS connector_definitions_browser_session_personal_only_check;
        ALTER TABLE capability.connector_definitions
            ADD CONSTRAINT connector_definitions_browser_session_personal_only_check
            CHECK (
                (auth_type <> 'browser_session' AND transport <> 'http_session')
                OR scope = 'personal'
            );
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM capability.connector_definitions
         WHERE auth_type = 'browser_session' OR transport = 'http_session';
        DELETE FROM capability.credentials
         WHERE credential_type = 'browser_session';
        ALTER TABLE capability.connector_definitions
            DROP CONSTRAINT IF EXISTS connector_definitions_browser_session_personal_only_check;
        ALTER TABLE capability.connector_definitions
            DROP CONSTRAINT IF EXISTS connector_definitions_auth_type_check;
        ALTER TABLE capability.connector_definitions
            ADD CONSTRAINT connector_definitions_auth_type_check
            CHECK (auth_type IN ('none', 'api_key', 'bearer', 'oauth'));
        ALTER TABLE capability.connector_definitions
            DROP CONSTRAINT IF EXISTS connector_definitions_transport_check;
        ALTER TABLE capability.connector_definitions
            ADD CONSTRAINT connector_definitions_transport_check
            CHECK (transport IN ('streamable_http', 'stdio'));
        ALTER TABLE capability.credentials
            DROP CONSTRAINT IF EXISTS credentials_browser_session_personal_only_check;
        """
    )
