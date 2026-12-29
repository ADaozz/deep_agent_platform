"""Add workflow API trigger type, version hash lookup index, and workflow-scoped API keys.

Revision ID: 0040_workflow_business_api_and_keys
Revises: 0039_http_api_connectors_and_basic_auth
Create Date: 2026-12-28
"""

from __future__ import annotations

from alembic import op

revision = "0040_workflow_business_api_and_keys"
down_revision = "0039_http_api_connectors_and_basic_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE workflow.runs
            DROP CONSTRAINT IF EXISTS runs_trigger_type_check;
        ALTER TABLE workflow.runs
            ADD CONSTRAINT runs_trigger_type_check
            CHECK (trigger_type IN ('manual', 'schedule', 'test', 'api'));

        CREATE INDEX IF NOT EXISTS ix_workflow_versions_lookup
            ON workflow.versions (tenant_id, workflow_id, version_num, dsl_hash);

        CREATE TABLE IF NOT EXISTS workflow.api_keys (
            api_key_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workflow_id text NOT NULL REFERENCES workflow.workflows(workflow_id) ON DELETE CASCADE,
            pinned_version_id text NULL REFERENCES workflow.versions(version_id) ON DELETE SET NULL,
            name text NOT NULL,
            key_prefix text NOT NULL,
            key_hash text NOT NULL UNIQUE,
            scopes jsonb NOT NULL DEFAULT '["invoke", "read_run", "respond_review"]'::jsonb,
            created_by text NOT NULL REFERENCES identity.users(principal_id),
            expires_at timestamptz NULL,
            last_used_at timestamptz NULL,
            revoked_at timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE INDEX IF NOT EXISTS ix_workflow_api_keys_wf
            ON workflow.api_keys (tenant_id, workflow_id, created_at DESC);

        ALTER TABLE workflow.api_keys ENABLE ROW LEVEL SECURITY;
        ALTER TABLE workflow.api_keys FORCE ROW LEVEL SECURITY;

        DROP POLICY IF EXISTS workflow_api_keys_tenant ON workflow.api_keys;
        CREATE POLICY workflow_api_keys_tenant ON workflow.api_keys
            USING (
                tenant_id = current_setting('app.tenant_id', true)
                OR current_setting('app.api_key_lookup', true) = 'on'
            )
            WITH CHECK (
                tenant_id = current_setting('app.tenant_id', true)
                OR current_setting('app.api_key_lookup', true) = 'on'
            );

        GRANT SELECT, INSERT, UPDATE, DELETE ON workflow.api_keys TO dap_app;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS workflow.api_keys;
        DROP INDEX IF EXISTS workflow.ix_workflow_versions_lookup;
        ALTER TABLE workflow.runs
            DROP CONSTRAINT IF EXISTS runs_trigger_type_check;
        ALTER TABLE workflow.runs
            ADD CONSTRAINT runs_trigger_type_check
            CHECK (trigger_type IN ('manual', 'schedule', 'test'));
        """
    )
