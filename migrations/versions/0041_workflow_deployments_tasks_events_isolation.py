"""Add workflow deployments, applications, environment isolation, idempotency, dispatch intents,
approval tasks, side-effect ledger, and monotonic gap-free domain event streams.

Revision ID: 0041_workflow_deployments_tasks_events_isolation
Revises: 0040_workflow_business_api_and_keys
Create Date: 2026-12-29
"""

from __future__ import annotations

from alembic import op

revision = "0041_workflow_deployments_tasks_events_isolation"
down_revision = "0040_workflow_business_api_and_keys"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        -- 1. Environment-level connector/policy configuration on workflows
        ALTER TABLE workflow.workflows
            ADD COLUMN IF NOT EXISTS environment_configs jsonb NOT NULL DEFAULT '{}'::jsonb;

        -- 2. Business applications bound to a workflow & tenant/workspace/project boundary
        CREATE TABLE IF NOT EXISTS workflow.applications (
            application_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workspace_id text NOT NULL REFERENCES identity.workspaces(workspace_id) ON DELETE CASCADE,
            project_id text NULL REFERENCES identity.projects(project_id) ON DELETE SET NULL,
            workflow_id text NOT NULL REFERENCES workflow.workflows(workflow_id) ON DELETE CASCADE,
            name text NOT NULL,
            description text NOT NULL DEFAULT '',
            status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
            created_by text NOT NULL REFERENCES identity.users(principal_id),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, workflow_id, name)
        );
        CREATE INDEX IF NOT EXISTS ix_workflow_applications_wf
            ON workflow.applications (tenant_id, workflow_id, created_at DESC);

        -- 3. Immutable version deployments per environment (TEST / PROD)
        CREATE TABLE IF NOT EXISTS workflow.deployments (
            deployment_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workspace_id text NOT NULL REFERENCES identity.workspaces(workspace_id) ON DELETE CASCADE,
            project_id text NULL REFERENCES identity.projects(project_id) ON DELETE SET NULL,
            workflow_id text NOT NULL REFERENCES workflow.workflows(workflow_id) ON DELETE CASCADE,
            version_id text NOT NULL REFERENCES workflow.versions(version_id) ON DELETE RESTRICT,
            environment text NOT NULL CHECK (environment IN ('test', 'prod')),
            status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'retired')),
            connector_config_version integer NOT NULL DEFAULT 1,
            connector_bindings jsonb NOT NULL DEFAULT '{}'::jsonb,
            execution_policy jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_by text NOT NULL REFERENCES identity.users(principal_id),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS ix_workflow_deployments_wf_env
            ON workflow.deployments (tenant_id, workflow_id, environment, status, created_at DESC);
        CREATE INDEX IF NOT EXISTS ix_workflow_deployments_ver
            ON workflow.deployments (tenant_id, workflow_id, version_id, environment);

        -- 4. Many-to-many authorization binding between deployments and business applications
        CREATE TABLE IF NOT EXISTS workflow.deployment_applications (
            deployment_id text NOT NULL REFERENCES workflow.deployments(deployment_id) ON DELETE CASCADE,
            application_id text NOT NULL REFERENCES workflow.applications(application_id) ON DELETE CASCADE,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            allowed_scopes jsonb NOT NULL DEFAULT '["invoke", "read_run", "read_events"]'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (deployment_id, application_id)
        );
        CREATE INDEX IF NOT EXISTS ix_workflow_dep_apps_app
            ON workflow.deployment_applications (tenant_id, application_id, deployment_id);

        -- 5. Extend workflow.api_keys with strict deployment/application/environment bindings
        ALTER TABLE workflow.api_keys
            ADD COLUMN IF NOT EXISTS deployment_id text NULL REFERENCES workflow.deployments(deployment_id) ON DELETE RESTRICT,
            ADD COLUMN IF NOT EXISTS application_id text NULL REFERENCES workflow.applications(application_id) ON DELETE RESTRICT,
            ADD COLUMN IF NOT EXISTS environment text NULL CHECK (environment IS NULL OR environment IN ('test', 'prod')),
            ADD COLUMN IF NOT EXISTS key_kind text NOT NULL DEFAULT 'legacy' CHECK (key_kind IN ('legacy', 'deployment')),
            ADD COLUMN IF NOT EXISTS rotated_from_key_id text NULL REFERENCES workflow.api_keys(api_key_id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS allowed_delegated_approvers jsonb NULL;

        ALTER TABLE workflow.api_keys
            ALTER COLUMN scopes SET DEFAULT '["invoke", "read_run"]'::jsonb;

        -- Prevent deleting a version from silently widening a pinned API key into a wildcard
        ALTER TABLE workflow.api_keys
            DROP CONSTRAINT IF EXISTS api_keys_pinned_version_id_fkey;
        ALTER TABLE workflow.api_keys
            ADD CONSTRAINT api_keys_pinned_version_id_fkey
            FOREIGN KEY (pinned_version_id) REFERENCES workflow.versions(version_id) ON DELETE RESTRICT;

        CREATE INDEX IF NOT EXISTS ix_workflow_api_keys_dep_app
            ON workflow.api_keys (tenant_id, workflow_id, deployment_id, application_id, revoked_at);

        -- Tighten workflow.api_keys RLS: app.api_key_lookup='on' is strictly SELECT-only;
        -- INSERT/UPDATE/DELETE always require verified app.tenant_id!
        DROP POLICY IF EXISTS workflow_api_keys_tenant ON workflow.api_keys;
        DROP POLICY IF EXISTS workflow_api_keys_select ON workflow.api_keys;
        DROP POLICY IF EXISTS workflow_api_keys_insert ON workflow.api_keys;
        DROP POLICY IF EXISTS workflow_api_keys_update ON workflow.api_keys;
        DROP POLICY IF EXISTS workflow_api_keys_delete ON workflow.api_keys;

        CREATE POLICY workflow_api_keys_select ON workflow.api_keys
            FOR SELECT
            USING (
                tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
                OR current_setting('app.api_key_lookup', true) = 'on'
            );
        CREATE POLICY workflow_api_keys_insert ON workflow.api_keys
            FOR INSERT
            WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
        CREATE POLICY workflow_api_keys_update ON workflow.api_keys
            FOR UPDATE
            USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
            WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
        CREATE POLICY workflow_api_keys_delete ON workflow.api_keys
            FOR DELETE
            USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

        -- 6. Extend workflow.runs with environment, deployment, application, business_key, revision
        ALTER TABLE workflow.runs
            ADD COLUMN IF NOT EXISTS environment text NOT NULL DEFAULT 'legacy'
                CHECK (environment IN ('debug', 'test', 'prod', 'legacy')),
            ADD COLUMN IF NOT EXISTS deployment_id text NULL REFERENCES workflow.deployments(deployment_id) ON DELETE RESTRICT,
            ADD COLUMN IF NOT EXISTS application_id text NULL REFERENCES workflow.applications(application_id) ON DELETE RESTRICT,
            ADD COLUMN IF NOT EXISTS api_key_id text NULL REFERENCES workflow.api_keys(api_key_id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS business_key text NULL,
            ADD COLUMN IF NOT EXISTS revision bigint NOT NULL DEFAULT 1,
            ADD COLUMN IF NOT EXISTS caller_principal_type text NOT NULL DEFAULT 'user'
                CHECK (caller_principal_type IN ('user', 'application', 'schedule', 'system'));

        -- Conservative backfill: only test-trigger runs are reliably 'debug';
        -- historical manual/schedule/api runs stay isolated as 'legacy' (never silently exposed to new deployment keys).
        UPDATE workflow.runs
        SET environment = 'debug'
        WHERE trigger_type = 'test' AND environment = 'legacy';

        -- Prevent version deletion from silently nulling workflow.runs.version_id
        ALTER TABLE workflow.runs
            DROP CONSTRAINT IF EXISTS runs_version_id_fkey;
        ALTER TABLE workflow.runs
            ADD CONSTRAINT runs_version_id_fkey
            FOREIGN KEY (version_id) REFERENCES workflow.versions(version_id) ON DELETE RESTRICT;

        CREATE INDEX IF NOT EXISTS ix_workflow_runs_scope
            ON workflow.runs (tenant_id, workflow_id, environment, deployment_id, application_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS ix_workflow_runs_bkey
            ON workflow.runs (tenant_id, workflow_id, environment, business_key)
            WHERE business_key IS NOT NULL;
        CREATE INDEX IF NOT EXISTS ix_workflow_runs_reconcile
            ON workflow.runs (status, updated_at)
            WHERE status IN ('PENDING', 'READY', 'RUNNING');

        -- 7. Extend workflow.schedules with explicit environment & deployment_id
        ALTER TABLE workflow.schedules
            ADD COLUMN IF NOT EXISTS environment text NOT NULL DEFAULT 'prod'
                CHECK (environment IN ('test', 'prod')),
            ADD COLUMN IF NOT EXISTS deployment_id text NULL REFERENCES workflow.deployments(deployment_id) ON DELETE SET NULL;

        -- 8. Durable Idempotency Records (scoped unique constraint + request fingerprint)
        CREATE TABLE IF NOT EXISTS workflow.idempotency_records (
            idempotency_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workflow_id text NOT NULL REFERENCES workflow.workflows(workflow_id) ON DELETE CASCADE,
            deployment_id text NOT NULL DEFAULT '',
            application_id text NOT NULL DEFAULT '',
            environment text NOT NULL CHECK (environment IN ('debug', 'test', 'prod', 'legacy')),
            operation text NOT NULL,
            idempotency_key text NOT NULL,
            request_fingerprint text NOT NULL,
            resource_id text NOT NULL,
            response_status integer NOT NULL DEFAULT 202,
            response_payload jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (tenant_id, workflow_id, deployment_id, application_id, environment, operation, idempotency_key)
        );
        CREATE INDEX IF NOT EXISTS ix_workflow_idempotency_lookup
            ON workflow.idempotency_records (tenant_id, workflow_id, operation, idempotency_key);

        -- 9. Durable Dispatch Intents (transactional outbox swept by worker reconciler on crash)
        CREATE TABLE IF NOT EXISTS workflow.dispatch_intents (
            intent_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workflow_id text NOT NULL REFERENCES workflow.workflows(workflow_id) ON DELETE CASCADE,
            workflow_run_id text NOT NULL REFERENCES workflow.runs(workflow_run_id) ON DELETE CASCADE,
            principal_id text NOT NULL,
            fencing_token bigint NOT NULL,
            run_revision bigint NOT NULL,
            reason text NOT NULL DEFAULT 'start',
            status text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'dispatched', 'completed', 'cancelled', 'failed')),
            attempts integer NOT NULL DEFAULT 0,
            next_attempt_at timestamptz NOT NULL DEFAULT now(),
            dispatched_at timestamptz NULL,
            last_error text NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (workflow_run_id, fencing_token, reason)
        );
        CREATE INDEX IF NOT EXISTS ix_workflow_dispatch_intents_due
            ON workflow.dispatch_intents (status, next_attempt_at)
            WHERE status = 'pending';

        -- 10. Side-Effect Ledger (stable external write deduplication & reconciliation)
        CREATE TABLE IF NOT EXISTS workflow.side_effect_ledger (
            side_effect_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workflow_run_id text NOT NULL REFERENCES workflow.runs(workflow_run_id) ON DELETE CASCADE,
            node_id text NOT NULL,
            attempt integer NOT NULL,
            environment text NOT NULL CHECK (environment IN ('debug', 'test', 'prod', 'legacy')),
            operation_key text NOT NULL,
            status text NOT NULL DEFAULT 'prepared'
                CHECK (status IN ('prepared', 'committed', 'reconciled', 'failed')),
            external_ref text NULL,
            result_summary jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS ix_workflow_side_effect_run
            ON workflow.side_effect_ledger (tenant_id, workflow_run_id, node_id, attempt);

        -- 11. Per-Activation Immutable Approval Tasks (distinguishes loop re-entry & parallel gates)
        CREATE TABLE IF NOT EXISTS workflow.approval_tasks (
            task_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workflow_id text NOT NULL REFERENCES workflow.workflows(workflow_id) ON DELETE CASCADE,
            workflow_run_id text NOT NULL REFERENCES workflow.runs(workflow_run_id) ON DELETE CASCADE,
            environment text NOT NULL CHECK (environment IN ('debug', 'test', 'prod', 'legacy')),
            deployment_id text NULL REFERENCES workflow.deployments(deployment_id) ON DELETE RESTRICT,
            application_id text NULL REFERENCES workflow.applications(application_id) ON DELETE RESTRICT,
            node_id text NOT NULL,
            activation_seq integer NOT NULL,
            run_revision bigint NOT NULL DEFAULT 1,
            revision bigint NOT NULL DEFAULT 1,
            status text NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'approved', 'rejected', 'skipped', 'cancelled', 'expired')),
            title text NOT NULL DEFAULT '',
            prompt text NOT NULL DEFAULT '',
            allowed_actions jsonb NOT NULL DEFAULT '["approve", "reject"]'::jsonb,
            candidate_principal_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
            candidate_roles jsonb NOT NULL DEFAULT '[]'::jsonb,
            review_fields jsonb NOT NULL DEFAULT '[]'::jsonb,
            decision text NULL,
            decided_by_actor_type text NULL,
            decided_by_principal_id text NULL,
            decided_by_label text NULL,
            decided_by_api_key_id text NULL,
            comment text NULL,
            values jsonb NOT NULL DEFAULT '{}'::jsonb,
            attachment_file_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
            idempotency_key text NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            decided_at timestamptz NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (workflow_run_id, node_id, activation_seq)
        );
        CREATE INDEX IF NOT EXISTS ix_workflow_approval_tasks_scope
            ON workflow.approval_tasks (tenant_id, workflow_id, environment, deployment_id, application_id, status, created_at DESC);
        CREATE INDEX IF NOT EXISTS ix_workflow_approval_tasks_run
            ON workflow.approval_tasks (tenant_id, workflow_run_id, created_at ASC);

        -- 12. Monotonic Gap-Free Domain Event Streams (row-locked counter per authorization scope)
        CREATE TABLE IF NOT EXISTS workflow.event_streams (
            stream_key text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workflow_id text NOT NULL REFERENCES workflow.workflows(workflow_id) ON DELETE CASCADE,
            deployment_id text NOT NULL DEFAULT '',
            application_id text NOT NULL DEFAULT '',
            environment text NOT NULL CHECK (environment IN ('debug', 'test', 'prod', 'legacy')),
            last_seq bigint NOT NULL DEFAULT 0,
            min_available_seq bigint NOT NULL DEFAULT 1,
            retention_days integer NOT NULL DEFAULT 30,
            updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS ix_workflow_event_streams_scope
            ON workflow.event_streams (tenant_id, workflow_id, deployment_id, application_id, environment);

        CREATE TABLE IF NOT EXISTS workflow.domain_events (
            event_id text PRIMARY KEY,
            stream_key text NOT NULL REFERENCES workflow.event_streams(stream_key) ON DELETE CASCADE,
            stream_seq bigint NOT NULL,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workflow_id text NOT NULL REFERENCES workflow.workflows(workflow_id) ON DELETE CASCADE,
            deployment_id text NOT NULL DEFAULT '',
            application_id text NOT NULL DEFAULT '',
            environment text NOT NULL CHECK (environment IN ('debug', 'test', 'prod', 'legacy')),
            version_id text NULL,
            workflow_run_id text NOT NULL REFERENCES workflow.runs(workflow_run_id) ON DELETE CASCADE,
            business_key text NULL,
            run_revision bigint NOT NULL DEFAULT 1,
            event_type text NOT NULL,
            contract_version text NOT NULL DEFAULT '1.0',
            payload jsonb NOT NULL DEFAULT '{}'::jsonb,
            dedup_key text NULL,
            occurred_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (stream_key, stream_seq),
            UNIQUE (stream_key, dedup_key)
        );
        CREATE INDEX IF NOT EXISTS ix_workflow_domain_events_stream
            ON workflow.domain_events (tenant_id, stream_key, stream_seq ASC);
        CREATE INDEX IF NOT EXISTS ix_workflow_domain_events_run
            ON workflow.domain_events (tenant_id, workflow_run_id, stream_seq ASC);

        -- Enable & Force RLS + Grants for dap_app on all new tables
        DO $$
        DECLARE
            tbl text;
        BEGIN
            FOREACH tbl IN ARRAY ARRAY[
                'workflow.applications',
                'workflow.deployments',
                'workflow.deployment_applications',
                'workflow.idempotency_records',
                'workflow.side_effect_ledger',
                'workflow.approval_tasks',
                'workflow.event_streams',
                'workflow.domain_events'
            ]
            LOOP
                EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', tbl);
                EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', tbl);
                EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %s', tbl);
                EXECUTE format(
                    'CREATE POLICY tenant_isolation ON %s USING (tenant_id = NULLIF(current_setting(''app.tenant_id'', true), '''')) WITH CHECK (tenant_id = NULLIF(current_setting(''app.tenant_id'', true), ''''))',
                    tbl
                );
                EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON %s TO dap_app', tbl);
            END LOOP;
        END $$;

        -- Dispatch intents need system_scheduler visibility so the background reconciler can sweep orphaned runs
        ALTER TABLE workflow.dispatch_intents ENABLE ROW LEVEL SECURITY;
        ALTER TABLE workflow.dispatch_intents FORCE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS workflow_dispatch_intents_tenant ON workflow.dispatch_intents;
        CREATE POLICY workflow_dispatch_intents_tenant ON workflow.dispatch_intents
            USING (
                tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
                OR current_setting('app.system_scheduler', true) = 'on'
            )
            WITH CHECK (
                tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
                OR current_setting('app.system_scheduler', true) = 'on'
            );
        GRANT SELECT, INSERT, UPDATE, DELETE ON workflow.dispatch_intents TO dap_app;
        """
    )


def downgrade() -> None:
    # Safe rollback: drops newly added tables/columns while keeping strict RLS on workflow.api_keys
    # (rollback MUST NOT re-open cross-tenant writes via app.api_key_lookup).
    op.execute(
        """
        DROP TABLE IF EXISTS workflow.domain_events;
        DROP TABLE IF EXISTS workflow.event_streams;
        DROP TABLE IF EXISTS workflow.approval_tasks;
        DROP TABLE IF EXISTS workflow.side_effect_ledger;
        DROP TABLE IF EXISTS workflow.dispatch_intents;
        DROP TABLE IF EXISTS workflow.idempotency_records;

        ALTER TABLE workflow.schedules
            DROP COLUMN IF EXISTS deployment_id,
            DROP COLUMN IF EXISTS environment;

        DROP INDEX IF EXISTS workflow.ix_workflow_runs_reconcile;
        DROP INDEX IF EXISTS workflow.ix_workflow_runs_bkey;
        DROP INDEX IF EXISTS workflow.ix_workflow_runs_scope;
        ALTER TABLE workflow.runs
            DROP COLUMN IF EXISTS caller_principal_type,
            DROP COLUMN IF EXISTS revision,
            DROP COLUMN IF EXISTS business_key,
            DROP COLUMN IF EXISTS api_key_id,
            DROP COLUMN IF EXISTS application_id,
            DROP COLUMN IF EXISTS deployment_id,
            DROP COLUMN IF EXISTS environment;

        DROP INDEX IF EXISTS workflow.ix_workflow_api_keys_dep_app;
        ALTER TABLE workflow.api_keys
            DROP COLUMN IF EXISTS allowed_delegated_approvers,
            DROP COLUMN IF EXISTS rotated_from_key_id,
            DROP COLUMN IF EXISTS key_kind,
            DROP COLUMN IF EXISTS environment,
            DROP COLUMN IF EXISTS application_id,
            DROP COLUMN IF EXISTS deployment_id;

        DROP TABLE IF EXISTS workflow.deployment_applications;
        DROP TABLE IF EXISTS workflow.deployments;
        DROP TABLE IF EXISTS workflow.applications;

        ALTER TABLE workflow.workflows
            DROP COLUMN IF EXISTS environment_configs;
        """
    )
