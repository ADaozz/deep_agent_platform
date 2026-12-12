"""Private index of committed compactions. Evidence stays in the checkpoint."""

from alembic import op

revision = "0005_context_archives"
down_revision = "0004_run_reasoning_effort"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE runtime.context_archives (
            tenant_id text NOT NULL,
            principal_id text NOT NULL REFERENCES identity.users(principal_id),
            conversation_id text NOT NULL REFERENCES conversation.conversations ON DELETE CASCADE,
            branch_id text NOT NULL REFERENCES conversation.branches ON DELETE CASCADE,
            runtime_thread_id text NOT NULL,
            archive_id text NOT NULL,
            checkpoint_ref text NOT NULL,
            parent_id text,
            source_message_ids text[] NOT NULL,
            created_at timestamptz NOT NULL,
            PRIMARY KEY (tenant_id, principal_id, branch_id, archive_id),
            UNIQUE (tenant_id, runtime_thread_id, checkpoint_ref),
            FOREIGN KEY (tenant_id, principal_id, branch_id, parent_id)
                REFERENCES runtime.context_archives (tenant_id, principal_id, branch_id, archive_id)
        );
        ALTER TABLE runtime.context_archives ENABLE ROW LEVEL SECURITY;
        ALTER TABLE runtime.context_archives FORCE ROW LEVEL SECURITY;
        CREATE POLICY private_archives ON runtime.context_archives
            USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
               AND principal_id = NULLIF(current_setting('app.principal_id', true), '')
               AND EXISTS (
                   SELECT 1 FROM conversation.branches b JOIN conversation.conversations c
                       ON c.conversation_id = b.conversation_id AND c.tenant_id = b.tenant_id
                   WHERE b.tenant_id = context_archives.tenant_id
                     AND b.branch_id = context_archives.branch_id
                     AND b.conversation_id = context_archives.conversation_id
                     AND b.runtime_thread_id = context_archives.runtime_thread_id
                     AND c.owner_principal_id = context_archives.principal_id
               ));
        GRANT SELECT, INSERT ON runtime.context_archives TO dap_app;
    """)


def downgrade() -> None:
    op.drop_table("context_archives", schema="runtime")
