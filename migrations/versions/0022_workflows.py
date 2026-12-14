"""Sprint F3: AI-native Workflow DSL, immutable versions, durable runs, node runs, and schedules with PostgreSQL RLS."""

from __future__ import annotations

from alembic import op

revision = "0022_workflows"
down_revision = "0021_org_shared_knowledge_rls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE SCHEMA IF NOT EXISTS workflow;
        GRANT USAGE ON SCHEMA workflow TO dap_app;

        CREATE TABLE workflow.workflows (
            workflow_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workspace_id text NOT NULL REFERENCES identity.workspaces(workspace_id) ON DELETE CASCADE,
            project_id text NULL REFERENCES identity.projects(project_id) ON DELETE SET NULL,
            owner_principal_id text NOT NULL REFERENCES identity.users(principal_id),
            visibility text NOT NULL DEFAULT 'personal' CHECK (visibility IN ('personal', 'tenant')),
            name text NOT NULL,
            description text NOT NULL DEFAULT '',
            draft_dsl jsonb NOT NULL,
            latest_version_num integer NOT NULL DEFAULT 0,
            published_version_id text NULL,
            source_conversation_id text NULL,
            source_branch_id text NULL,
            archived boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_workflows_tenant_ws ON workflow.workflows (tenant_id, workspace_id, archived, updated_at DESC);

        CREATE TABLE workflow.versions (
            version_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workflow_id text NOT NULL REFERENCES workflow.workflows(workflow_id) ON DELETE CASCADE,
            version_num integer NOT NULL,
            dsl jsonb NOT NULL,
            dsl_hash text NOT NULL,
            created_by text NOT NULL REFERENCES identity.users(principal_id),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (workflow_id, version_num)
        );
        CREATE INDEX ix_workflow_versions_wf ON workflow.versions (tenant_id, workflow_id, version_num DESC);

        CREATE TABLE workflow.schedules (
            schedule_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workflow_id text NOT NULL REFERENCES workflow.workflows(workflow_id) ON DELETE CASCADE,
            version_id text NOT NULL REFERENCES workflow.versions(version_id) ON DELETE CASCADE,
            workspace_id text NOT NULL REFERENCES identity.workspaces(workspace_id) ON DELETE CASCADE,
            owner_principal_id text NOT NULL REFERENCES identity.users(principal_id),
            execution_principal_id text NOT NULL REFERENCES identity.users(principal_id),
            name text NOT NULL,
            schedule_type text NOT NULL CHECK (schedule_type IN ('once', 'cron', 'interval')),
            cron_expr text NULL,
            run_at timestamptz NULL,
            timezone text NOT NULL DEFAULT 'Asia/Shanghai',
            inputs jsonb NOT NULL DEFAULT '{}'::jsonb,
            budget_override jsonb NOT NULL DEFAULT '{}'::jsonb,
            status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'cancelled', 'revoked')),
            last_run_id text NULL,
            last_run_at timestamptz NULL,
            next_run_at timestamptz NULL,
            temporal_schedule_id text NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_workflow_schedules_due ON workflow.schedules (status, next_run_at) WHERE status = 'active';
        CREATE INDEX ix_workflow_schedules_wf ON workflow.schedules (tenant_id, workflow_id, created_at DESC);

        CREATE TABLE workflow.runs (
            workflow_run_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workflow_id text NOT NULL REFERENCES workflow.workflows(workflow_id) ON DELETE CASCADE,
            version_id text NULL REFERENCES workflow.versions(version_id) ON DELETE SET NULL,
            workspace_id text NOT NULL REFERENCES identity.workspaces(workspace_id) ON DELETE CASCADE,
            principal_id text NOT NULL REFERENCES identity.users(principal_id),
            trigger_type text NOT NULL DEFAULT 'manual' CHECK (trigger_type IN ('manual', 'schedule', 'test')),
            schedule_id text NULL REFERENCES workflow.schedules(schedule_id) ON DELETE SET NULL,
            status text NOT NULL CHECK (status IN (
                'PENDING', 'READY', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT',
                'COMPLETED', 'FAILED', 'SKIPPED', 'CANCELLING', 'CANCELLED'
            )),
            inputs jsonb NOT NULL DEFAULT '{}'::jsonb,
            outputs jsonb NOT NULL DEFAULT '{}'::jsonb,
            dsl_snapshot jsonb NOT NULL,
            error_message text NULL,
            fencing_token bigint NOT NULL DEFAULT 1,
            temporal_workflow_id text NULL,
            started_at timestamptz NULL,
            completed_at timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_workflow_runs_wf ON workflow.runs (tenant_id, workflow_id, created_at DESC);
        CREATE INDEX ix_workflow_runs_status ON workflow.runs (tenant_id, principal_id, status);

        CREATE TABLE workflow.node_runs (
            node_run_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workflow_run_id text NOT NULL REFERENCES workflow.runs(workflow_run_id) ON DELETE CASCADE,
            node_id text NOT NULL,
            node_type text NOT NULL,
            attempt integer NOT NULL DEFAULT 1,
            status text NOT NULL CHECK (status IN (
                'PENDING', 'READY', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT',
                'COMPLETED', 'FAILED', 'SKIPPED', 'CANCELLING', 'CANCELLED'
            )),
            inputs jsonb NOT NULL DEFAULT '{}'::jsonb,
            output_text text NOT NULL DEFAULT '',
            output_data jsonb NOT NULL DEFAULT '{}'::jsonb,
            artifact_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
            agent_run_id text NULL,
            runtime_thread_id text NULL,
            pending_interaction jsonb NULL,
            error_message text NULL,
            side_effect_committed boolean NOT NULL DEFAULT false,
            started_at timestamptz NULL,
            completed_at timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (workflow_run_id, node_id)
        );
        CREATE INDEX ix_workflow_node_runs_run ON workflow.node_runs (tenant_id, workflow_run_id, created_at ASC);

        -- Enable & FORCE strict tenant RLS on all workflow tables.
        ALTER TABLE workflow.workflows ENABLE ROW LEVEL SECURITY;
        ALTER TABLE workflow.workflows FORCE ROW LEVEL SECURITY;
        CREATE POLICY workflows_select ON workflow.workflows FOR SELECT USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (owner_principal_id = current_setting('app.principal_id', true) OR visibility = 'tenant')
        );
        CREATE POLICY workflows_write ON workflow.workflows FOR ALL USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                owner_principal_id = current_setting('app.principal_id', true)
                OR (visibility = 'tenant' AND EXISTS (
                    SELECT 1 FROM identity.memberships m
                    WHERE m.tenant_id = current_setting('app.tenant_id', true)
                      AND m.principal_id = current_setting('app.principal_id', true)
                      AND m.role = 'org_admin'
                ))
            )
        ) WITH CHECK (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                owner_principal_id = current_setting('app.principal_id', true)
                OR (visibility = 'tenant' AND EXISTS (
                    SELECT 1 FROM identity.memberships m
                    WHERE m.tenant_id = current_setting('app.tenant_id', true)
                      AND m.principal_id = current_setting('app.principal_id', true)
                      AND m.role = 'org_admin'
                ))
            )
        );

        ALTER TABLE workflow.versions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE workflow.versions FORCE ROW LEVEL SECURITY;
        CREATE POLICY workflow_versions_tenant ON workflow.versions
            USING (tenant_id = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true));

        ALTER TABLE workflow.runs ENABLE ROW LEVEL SECURITY;
        ALTER TABLE workflow.runs FORCE ROW LEVEL SECURITY;
        CREATE POLICY workflow_runs_tenant ON workflow.runs
            USING (tenant_id = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true));

        ALTER TABLE workflow.node_runs ENABLE ROW LEVEL SECURITY;
        ALTER TABLE workflow.node_runs FORCE ROW LEVEL SECURITY;
        CREATE POLICY workflow_node_runs_tenant ON workflow.node_runs
            USING (tenant_id = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true));

        ALTER TABLE workflow.schedules ENABLE ROW LEVEL SECURITY;
        ALTER TABLE workflow.schedules FORCE ROW LEVEL SECURITY;
        CREATE POLICY workflow_schedules_tenant ON workflow.schedules
            USING (
                tenant_id = current_setting('app.tenant_id', true)
                OR current_setting('app.system_scheduler', true) = 'on'
            )
            WITH CHECK (
                tenant_id = current_setting('app.tenant_id', true)
                OR current_setting('app.system_scheduler', true) = 'on'
            );

        GRANT SELECT, INSERT, UPDATE, DELETE ON workflow.workflows TO dap_app;
        GRANT SELECT, INSERT ON workflow.versions TO dap_app;
        GRANT SELECT, INSERT, UPDATE ON workflow.runs TO dap_app;
        GRANT SELECT, INSERT, UPDATE ON workflow.node_runs TO dap_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON workflow.schedules TO dap_app;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP TABLE IF EXISTS workflow.node_runs;
        DROP TABLE IF EXISTS workflow.runs;
        DROP TABLE IF EXISTS workflow.schedules;
        DROP TABLE IF EXISTS workflow.versions;
        DROP TABLE IF EXISTS workflow.workflows;
        DROP SCHEMA IF EXISTS workflow;
        """
    )
