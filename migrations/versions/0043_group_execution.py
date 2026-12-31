"""Scope new managed sessions to their initiator and index durable execution tasks."""

from alembic import op

revision = "0043_group_execution"
down_revision = "0042_workflow_resource_leases_and_outbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE POLICY execution_owner ON conversation.conversations AS RESTRICTIVE USING (
            manager_kind <> 'group_agent'
            OR (owner_principal_id = NULLIF(current_setting('app.principal_id', true), '')
                AND owner_principal_id = execution_policy->>'initiator_principal_id')
        );
        CREATE INDEX group_execution_root ON collab.group_tasks
            (tenant_id, group_id, parent_task_id, created_at) WHERE payload->>'kind' = 'execution';
        CREATE INDEX group_execution_session ON collab.group_tasks
            (tenant_id, managed_conversation_id, created_at DESC) WHERE payload->>'kind' = 'execution';
        CREATE UNIQUE INDEX group_execution_run ON collab.group_tasks (tenant_id, run_id)
            WHERE payload->>'kind' = 'execution' AND run_id IS NOT NULL;
        CREATE INDEX group_execution_pending ON collab.group_tasks (tenant_id, initiator_principal_id, updated_at)
            WHERE payload->>'report_pending' = 'true';
    """)


def downgrade() -> None:
    op.execute("""
        DROP INDEX collab.group_execution_pending;
        DROP INDEX collab.group_execution_run;
        DROP INDEX collab.group_execution_session;
        DROP INDEX collab.group_execution_root;
        DROP POLICY execution_owner ON conversation.conversations;
    """)
