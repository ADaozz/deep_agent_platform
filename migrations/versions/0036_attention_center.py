"""Unified global Attention Center table and strict RLS isolation.

Revision ID: 0036_attention_center
Revises: 0035_group_custom_teams_and_invites
Create Date: 2026-12-16
"""

from __future__ import annotations

from alembic import op

revision = "0036_attention_center"
down_revision = "0035_group_custom_teams_and_invites"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS runtime.attention_items (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            dedup_key TEXT NOT NULL,
            org_id TEXT NULL,
            project_id TEXT NULL,
            group_id TEXT NULL,
            agent_id TEXT NULL,
            session_id TEXT NULL,
            branch_id TEXT NULL,
            run_id TEXT NULL,
            workflow_id TEXT NULL,
            workflow_run_id TEXT NULL,
            node_id TEXT NULL,
            interaction_id TEXT NULL,
            installation_id TEXT NULL,
            assignee_id TEXT NULL REFERENCES identity.users(principal_id) ON DELETE SET NULL,
            visibility_scope TEXT NOT NULL DEFAULT 'assignee'
                CHECK (visibility_scope IN ('assignee', 'group', 'workflow_reviewers')),
            eligible_principal_ids TEXT[] NOT NULL DEFAULT '{}',
            type TEXT NOT NULL
                CHECK (type IN (
                    'human_approval',
                    'human_choice',
                    'human_input',
                    'secure_input',
                    'connector_auth',
                    'execution_failed'
                )),
            reason_code TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            severity TEXT NOT NULL DEFAULT 'normal'
                CHECK (severity IN ('critical', 'high', 'normal')),
            status TEXT NOT NULL DEFAULT 'open'
                CHECK (status IN ('open', 'resolved', 'dismissed')),
            version INTEGER NOT NULL DEFAULT 1,
            metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            resolved_at TIMESTAMPTZ NULL,
            resolved_by TEXT NULL REFERENCES identity.users(principal_id) ON DELETE SET NULL
        );

        CREATE UNIQUE INDEX IF NOT EXISTS uq_attention_items_dedup
            ON runtime.attention_items (tenant_id, dedup_key);
        CREATE INDEX IF NOT EXISTS idx_attention_items_open_tenant
            ON runtime.attention_items (tenant_id, status, updated_at DESC)
            WHERE status = 'open';
        CREATE INDEX IF NOT EXISTS idx_attention_items_open_assignee
            ON runtime.attention_items (tenant_id, assignee_id, status, updated_at DESC)
            WHERE status = 'open';
        CREATE INDEX IF NOT EXISTS idx_attention_items_open_run
            ON runtime.attention_items (tenant_id, run_id)
            WHERE status = 'open' AND run_id IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_attention_items_open_wfr
            ON runtime.attention_items (tenant_id, workflow_run_id)
            WHERE status = 'open' AND workflow_run_id IS NOT NULL;

        ALTER TABLE runtime.attention_items ENABLE ROW LEVEL SECURITY;
        ALTER TABLE runtime.attention_items FORCE ROW LEVEL SECURITY;

        DROP POLICY IF EXISTS attention_items_select ON runtime.attention_items;
        CREATE POLICY attention_items_select ON runtime.attention_items FOR SELECT USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (
                assignee_id = NULLIF(current_setting('app.principal_id', true), '')
                OR NULLIF(current_setting('app.principal_id', true), '') = ANY(eligible_principal_ids)
                OR (
                    visibility_scope = 'group'
                    AND group_id IS NOT NULL
                    AND EXISTS (
                        SELECT 1 FROM collab.group_members gm
                        WHERE gm.tenant_id = attention_items.tenant_id
                          AND gm.group_id = attention_items.group_id
                          AND gm.principal_id = NULLIF(current_setting('app.principal_id', true), '')
                    )
                )
                OR (
                    visibility_scope = 'workflow_reviewers'
                    AND cardinality(eligible_principal_ids) = 0
                    AND workflow_id IS NOT NULL
                    AND EXISTS (
                        SELECT 1 FROM workflow.workflows w
                        WHERE w.tenant_id = attention_items.tenant_id
                          AND w.workflow_id = attention_items.workflow_id
                    )
                )
            )
        );

        DROP POLICY IF EXISTS attention_items_insert ON runtime.attention_items;
        CREATE POLICY attention_items_insert ON runtime.attention_items FOR INSERT
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

        DROP POLICY IF EXISTS attention_items_update ON runtime.attention_items;
        CREATE POLICY attention_items_update ON runtime.attention_items FOR UPDATE
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

        DROP POLICY IF EXISTS attention_items_delete ON runtime.attention_items;
        CREATE POLICY attention_items_delete ON runtime.attention_items FOR DELETE
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));

        GRANT SELECT, INSERT, UPDATE, DELETE ON runtime.attention_items TO dap_app;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP POLICY IF EXISTS attention_items_delete ON runtime.attention_items;
        DROP POLICY IF EXISTS attention_items_update ON runtime.attention_items;
        DROP POLICY IF EXISTS attention_items_insert ON runtime.attention_items;
        DROP POLICY IF EXISTS attention_items_select ON runtime.attention_items;
        DROP TABLE IF EXISTS runtime.attention_items;
        """
    )
