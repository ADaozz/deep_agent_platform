"""Add generic declarative resource leases, per-key desired/observed state reconciler,
and transactional webhook outbox with application callback settings.

Revision ID: 0042_workflow_resource_leases_and_outbox
Revises: 0041_workflow_deployments_tasks_events_isolation
Create Date: 2026-12-30
"""

from __future__ import annotations

from alembic import op

revision = "0042_workflow_resource_leases_and_outbox"
down_revision = "0041_workflow_deployments_tasks_events_isolation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        -- 1. Extend workflow.applications with optional Outbox Webhook callback configuration
        ALTER TABLE workflow.applications
            ADD COLUMN IF NOT EXISTS callback_url text NULL,
            ADD COLUMN IF NOT EXISTS callback_secret text NULL,
            ADD COLUMN IF NOT EXISTS callback_enabled boolean NOT NULL DEFAULT false,
            ADD COLUMN IF NOT EXISTS outbound_allow_hosts jsonb NOT NULL DEFAULT '[]'::jsonb;

        -- 2. Declarative Resource Claims / Leases (multi-source, overlapping TTL, independent release)
        CREATE TABLE IF NOT EXISTS workflow.resource_claims (
            claim_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            environment text NOT NULL CHECK (environment IN ('debug', 'test', 'prod', 'legacy')),
            resource_type text NOT NULL,
            resource_key text NOT NULL,
            owner_workflow_id text NOT NULL,
            owner_run_id text NOT NULL,
            owner_node_id text NOT NULL,
            owner_principal_id text NOT NULL,
            owner_business_key text NULL,
            application_id text NULL,
            deployment_id text NULL,
            merge_policy text NOT NULL DEFAULT 'presence_union'
                CHECK (merge_policy IN ('presence_union', 'highest_priority', 'numeric_sum')),
            desired_value jsonb NOT NULL DEFAULT '{}'::jsonb,
            priority integer NOT NULL DEFAULT 100,
            status text NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'released', 'expired', 'revoked')),
            effective_from timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NULL,
            released_at timestamptz NULL,
            release_reason text NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, environment, owner_run_id, owner_node_id, resource_type, resource_key)
        );
        CREATE INDEX IF NOT EXISTS ix_workflow_resource_claims_key_active
            ON workflow.resource_claims (tenant_id, environment, resource_type, resource_key, status);
        CREATE INDEX IF NOT EXISTS ix_workflow_resource_claims_expiry
            ON workflow.resource_claims (expires_at ASC)
            WHERE status = 'active' AND expires_at IS NOT NULL;
        CREATE INDEX IF NOT EXISTS ix_workflow_resource_claims_owner
            ON workflow.resource_claims (tenant_id, owner_run_id, status);

        -- 3. Per-Resource-Key Aggregated Desired vs Observed State (Generation-Fenced Reconciler)
        CREATE TABLE IF NOT EXISTS workflow.resource_states (
            state_id text NOT NULL UNIQUE,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            environment text NOT NULL CHECK (environment IN ('debug', 'test', 'prod', 'legacy')),
            resource_type text NOT NULL,
            resource_key text NOT NULL,
            merge_policy text NOT NULL DEFAULT 'presence_union'
                CHECK (merge_policy IN ('presence_union', 'highest_priority', 'numeric_sum')),
            desired_state jsonb NOT NULL DEFAULT '{"active": false, "state": "released", "claim_count": 0}'::jsonb,
            desired_generation bigint NOT NULL DEFAULT 0,
            observed_state jsonb NOT NULL DEFAULT '{"active": false, "state": "released", "claim_count": 0}'::jsonb,
            observed_generation bigint NOT NULL DEFAULT 0,
            active_claim_count integer NOT NULL DEFAULT 0,
            effective_expires_at timestamptz NULL,
            reconcile_mode text NOT NULL DEFAULT 'hybrid'
                CHECK (reconcile_mode IN ('connector', 'pull_ack', 'hybrid')),
            reconcile_config jsonb NOT NULL DEFAULT '{}'::jsonb,
            reconcile_status text NOT NULL DEFAULT 'synced'
                CHECK (reconcile_status IN ('synced', 'pending', 'reconciling', 'failed')),
            reconcile_lease_until timestamptz NULL,
            retry_count integer NOT NULL DEFAULT 0,
            next_retry_at timestamptz NULL,
            last_error text NULL,
            last_reconciled_at timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, environment, resource_type, resource_key)
        );
        CREATE INDEX IF NOT EXISTS ix_workflow_resource_states_pending
            ON workflow.resource_states (reconcile_status, next_retry_at, reconcile_lease_until)
            WHERE desired_generation > observed_generation;
        CREATE INDEX IF NOT EXISTS ix_workflow_resource_states_pull
            ON workflow.resource_states (tenant_id, environment, resource_type, reconcile_status)
            WHERE desired_generation > observed_generation;

        -- 4. Transactional Webhook Outbox (HMAC-SHA256, backoff retry, DLQ, manual replay)
        CREATE TABLE IF NOT EXISTS workflow.webhook_outbox (
            outbox_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workflow_id text NOT NULL,
            workflow_run_id text NULL,
            application_id text NOT NULL,
            deployment_id text NULL,
            environment text NOT NULL CHECK (environment IN ('debug', 'test', 'prod', 'legacy')),
            event_id text NOT NULL,
            event_type text NOT NULL,
            target_url text NOT NULL,
            payload jsonb NOT NULL DEFAULT '{}'::jsonb,
            status text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'retrying', 'delivered', 'dead')),
            attempts integer NOT NULL DEFAULT 0,
            max_attempts integer NOT NULL DEFAULT 5,
            next_attempt_at timestamptz NOT NULL DEFAULT now(),
            last_status_code integer NULL,
            last_error text NULL,
            delivered_at timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, application_id, event_id)
        );
        CREATE INDEX IF NOT EXISTS ix_workflow_webhook_outbox_due
            ON workflow.webhook_outbox (status, next_attempt_at ASC)
            WHERE status IN ('pending', 'retrying');

        -- 5. Enable & Force RLS + Grants for dap_app (with system_scheduler visibility for background sweepers)
        DO $$
        DECLARE
            tbl text;
        BEGIN
            FOREACH tbl IN ARRAY ARRAY[
                'workflow.resource_claims',
                'workflow.resource_states',
                'workflow.webhook_outbox'
            ]
            LOOP
                EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', tbl);
                EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', tbl);
                EXECUTE format('DROP POLICY IF EXISTS tenant_or_scheduler ON %s', tbl);
                EXECUTE format(
                    'CREATE POLICY tenant_or_scheduler ON %s '
                    'USING (tenant_id = NULLIF(current_setting(''app.tenant_id'', true), '''') '
                    'OR current_setting(''app.system_scheduler'', true) = ''on'') '
                    'WITH CHECK (tenant_id = NULLIF(current_setting(''app.tenant_id'', true), '''') '
                    'OR current_setting(''app.system_scheduler'', true) = ''on'')',
                    tbl
                );
                EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %s TO dap_app', tbl);
            END LOOP;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS workflow.webhook_outbox;
        DROP TABLE IF EXISTS workflow.resource_states;
        DROP TABLE IF EXISTS workflow.resource_claims;

        ALTER TABLE workflow.applications
            DROP COLUMN IF EXISTS outbound_allow_hosts,
            DROP COLUMN IF EXISTS callback_enabled,
            DROP COLUMN IF EXISTS callback_secret,
            DROP COLUMN IF EXISTS callback_url;
        """
    )
