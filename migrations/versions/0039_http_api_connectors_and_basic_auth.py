"""Add http_api connector transport and basic auth_type for REST/enterprise HTTP connectors.

Revision ID: 0039_http_api_connectors_and_basic_auth
Revises: 0038_local_auth_credentials
Create Date: 2026-12-28

Strictly additive migration preserving the personal-only constraint on
`http_session` / `browser_session` connectors while enabling `http_api`
across personal, project, and organization scopes.
"""

from __future__ import annotations

from alembic import op

revision = "0039_http_api_connectors_and_basic_auth"
down_revision = "0038_local_auth_credentials"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE capability.connector_definitions
            DROP CONSTRAINT IF EXISTS connector_definitions_transport_check;
        ALTER TABLE capability.connector_definitions
            ADD CONSTRAINT connector_definitions_transport_check
            CHECK (transport IN ('streamable_http', 'stdio', 'http_session', 'http_api', 'smtp'));

        ALTER TABLE capability.connector_definitions
            DROP CONSTRAINT IF EXISTS connector_definitions_auth_type_check;
        ALTER TABLE capability.connector_definitions
            ADD CONSTRAINT connector_definitions_auth_type_check
            CHECK (auth_type IN ('none', 'api_key', 'bearer', 'basic', 'oauth', 'browser_session'));
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM capability.connector_definitions
         WHERE transport = 'http_api' OR auth_type = 'basic';
        ALTER TABLE capability.connector_definitions
            DROP CONSTRAINT IF EXISTS connector_definitions_auth_type_check;
        ALTER TABLE capability.connector_definitions
            ADD CONSTRAINT connector_definitions_auth_type_check
            CHECK (auth_type IN ('none', 'api_key', 'bearer', 'oauth', 'browser_session'));
        ALTER TABLE capability.connector_definitions
            DROP CONSTRAINT IF EXISTS connector_definitions_transport_check;
        ALTER TABLE capability.connector_definitions
            ADD CONSTRAINT connector_definitions_transport_check
            CHECK (transport IN ('streamable_http', 'stdio', 'http_session', 'smtp'));
        """
    )
