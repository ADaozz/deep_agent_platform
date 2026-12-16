"""Role-managed Agent sessions, async durable group task dispatch, and group-scoped RLS.

Revision ID: 0033_managed_sessions
Revises: 0032_smtp_connector_transport
Create Date: 2026-12-16
"""

from __future__ import annotations

from alembic import op

revision = "0033_managed_sessions"
down_revision = "0032_smtp_connector_transport"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        -- 1. Extend conversation.conversations for role-managed sessions (reusing Conversation/Branch/Run).
        ALTER TABLE conversation.conversations
            ADD COLUMN IF NOT EXISTS manager_kind TEXT NOT NULL DEFAULT 'user',
            ADD COLUMN IF NOT EXISTS manager_group_id TEXT REFERENCES collab.groups(group_id) ON DELETE CASCADE,
            ADD COLUMN IF NOT EXISTS manager_agent_id TEXT REFERENCES collab.group_agents(agent_id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS control_owner TEXT NOT NULL DEFAULT 'user',
            ADD COLUMN IF NOT EXISTS control_principal_id TEXT REFERENCES identity.users(principal_id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS trigger_source TEXT NOT NULL DEFAULT 'user',
            ADD COLUMN IF NOT EXISTS execution_policy JSONB NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN IF NOT EXISTS session_status TEXT NOT NULL DEFAULT 'idle',
            ADD COLUMN IF NOT EXISTS last_summary TEXT NOT NULL DEFAULT '',
            ADD COLUMN IF NOT EXISTS control_version INTEGER NOT NULL DEFAULT 1;

        ALTER TABLE conversation.conversations
            DROP CONSTRAINT IF EXISTS conversations_manager_kind_check,
            DROP CONSTRAINT IF EXISTS conversations_control_owner_check,
            DROP CONSTRAINT IF EXISTS conversations_trigger_source_check,
            DROP CONSTRAINT IF EXISTS conversations_session_status_check,
            DROP CONSTRAINT IF EXISTS conversations_manager_group_consistency;

        ALTER TABLE conversation.conversations
            ADD CONSTRAINT conversations_manager_kind_check
                CHECK (manager_kind IN ('user', 'group_agent')),
            ADD CONSTRAINT conversations_control_owner_check
                CHECK (control_owner IN ('user', 'agent')),
            ADD CONSTRAINT conversations_trigger_source_check
                CHECK (trigger_source IN ('user', 'group_message', 'group_agent', 'schedule', 'workflow')),
            ADD CONSTRAINT conversations_session_status_check
                CHECK (session_status IN ('idle', 'running', 'waiting', 'paused', 'completed', 'cancelled', 'failed')),
            ADD CONSTRAINT conversations_manager_group_consistency
                CHECK (
                    (manager_kind = 'user' AND manager_group_id IS NULL)
                    OR (manager_kind = 'group_agent' AND manager_group_id IS NOT NULL)
                );

        CREATE INDEX IF NOT EXISTS idx_conversations_managed_group
            ON conversation.conversations (tenant_id, manager_group_id, manager_agent_id, updated_at DESC)
            WHERE manager_kind = 'group_agent' AND status != 'deleted';

        -- 2. Extend collab.group_tasks for durable async dispatch, idempotency, fencing, and managed session linkage.
        ALTER TABLE collab.group_tasks
            ADD COLUMN IF NOT EXISTS managed_conversation_id TEXT REFERENCES conversation.conversations(conversation_id) ON DELETE SET NULL,
            ADD COLUMN IF NOT EXISTS managed_branch_id TEXT,
            ADD COLUMN IF NOT EXISTS idempotency_key TEXT,
            ADD COLUMN IF NOT EXISTS payload JSONB NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN IF NOT EXISTS fencing_token INTEGER NOT NULL DEFAULT 1;

        CREATE UNIQUE INDEX IF NOT EXISTS uq_group_tasks_idem
            ON collab.group_tasks (tenant_id, group_id, idempotency_key)
            WHERE idempotency_key IS NOT NULL;

        CREATE INDEX IF NOT EXISTS idx_group_tasks_queued_reconcile
            ON collab.group_tasks (tenant_id, status, updated_at)
            WHERE status IN ('QUEUED', 'RUNNING');

        -- 3. Allow group-scoped checkpoint threads in runtime.runtime_threads.
        ALTER TABLE runtime.runtime_threads
            DROP CONSTRAINT IF EXISTS runtime_threads_visibility_check;
        ALTER TABLE runtime.runtime_threads
            ADD CONSTRAINT runtime_threads_visibility_check
            CHECK (visibility IN ('private', 'team', 'group'));

        -- 4. Update RLS policies (ENABLE + FORCE RLS remain enforced):
        --    - Private user conversations remain strictly owner-only.
        --    - Group-managed sessions require LIVE membership in collab.group_members (revoking a member
        --      immediately revokes access even if that member originally created the session).
        DROP POLICY IF EXISTS chat_owner ON conversation.conversations;
        CREATE POLICY chat_owner ON conversation.conversations AS RESTRICTIVE
        USING (
            (
                manager_kind = 'user'
                AND (
                    owner_principal_id = NULLIF(current_setting('app.principal_id', true), '')
                    OR EXISTS (
                        SELECT 1
                        FROM collab.groups g
                        JOIN collab.group_members gm ON gm.group_id = g.group_id
                        WHERE g.conversation_id = conversations.conversation_id
                          AND gm.principal_id = NULLIF(current_setting('app.principal_id', true), '')
                    )
                )
            )
            OR (
                manager_kind = 'group_agent'
                AND EXISTS (
                    SELECT 1
                    FROM collab.group_members gm
                    WHERE gm.group_id = conversations.manager_group_id
                      AND gm.principal_id = NULLIF(current_setting('app.principal_id', true), '')
                )
            )
        );

        DROP POLICY IF EXISTS chat_owner ON runtime.runs;
        CREATE POLICY chat_owner ON runtime.runs AS RESTRICTIVE
        USING (
            EXISTS (
                SELECT 1
                FROM conversation.branches b
                JOIN conversation.conversations c
                  ON c.conversation_id = b.conversation_id AND c.tenant_id = b.tenant_id
                WHERE b.branch_id = runs.branch_id
                  AND b.conversation_id = runs.conversation_id
                  AND b.runtime_thread_id = runs.runtime_thread_id
                  AND (
                      (
                          c.manager_kind = 'user'
                          AND (
                              runs.principal_id = NULLIF(current_setting('app.principal_id', true), '')
                              OR EXISTS (
                                  SELECT 1
                                  FROM collab.groups g
                                  JOIN collab.group_members gm ON gm.group_id = g.group_id
                                  WHERE g.conversation_id = c.conversation_id
                                    AND gm.principal_id = NULLIF(current_setting('app.principal_id', true), '')
                              )
                          )
                      )
                      OR (
                          c.manager_kind = 'group_agent'
                          AND EXISTS (
                              SELECT 1
                              FROM collab.group_members gm
                              WHERE gm.group_id = c.manager_group_id
                                AND gm.principal_id = NULLIF(current_setting('app.principal_id', true), '')
                          )
                      )
                  )
            )
        );

        DROP POLICY IF EXISTS chat_owner ON runtime.run_commands;
        CREATE POLICY chat_owner ON runtime.run_commands AS RESTRICTIVE
        USING (
            EXISTS (
                SELECT 1 FROM runtime.runs r WHERE r.run_id = run_commands.run_id
            )
        )
        WITH CHECK (
            principal_id = NULLIF(current_setting('app.principal_id', true), '')
            AND EXISTS (
                SELECT 1 FROM runtime.runs r WHERE r.run_id = run_commands.run_id
            )
        );

        DROP POLICY IF EXISTS runtime_threads_isolation ON runtime.runtime_threads;
        CREATE POLICY runtime_threads_isolation ON runtime.runtime_threads
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (
                visibility = 'team'
                OR (visibility = 'private' AND principal_id = NULLIF(current_setting('app.principal_id', true), ''))
                OR (
                    visibility = 'group'
                    AND EXISTS (
                        SELECT 1
                        FROM conversation.branches b
                        JOIN conversation.conversations c
                          ON c.conversation_id = b.conversation_id AND c.tenant_id = b.tenant_id
                        WHERE b.runtime_thread_id = runtime_threads.runtime_thread_id
                          AND b.tenant_id = runtime_threads.tenant_id
                          AND (
                              (
                                  c.manager_kind = 'group_agent'
                                  AND EXISTS (
                                      SELECT 1 FROM collab.group_members gm
                                      WHERE gm.group_id = c.manager_group_id
                                        AND gm.principal_id = NULLIF(current_setting('app.principal_id', true), '')
                                  )
                              )
                              OR EXISTS (
                                  SELECT 1
                                  FROM collab.groups g
                                  JOIN collab.group_members gm ON gm.group_id = g.group_id
                                  WHERE g.conversation_id = c.conversation_id
                                    AND gm.principal_id = NULLIF(current_setting('app.principal_id', true), '')
                              )
                          )
                    )
                )
            )
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND principal_id = NULLIF(current_setting('app.principal_id', true), '')
            AND visibility IN ('private', 'team', 'group')
        );
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP POLICY IF EXISTS runtime_threads_isolation ON runtime.runtime_threads;
        CREATE POLICY runtime_threads_isolation ON runtime.runtime_threads
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (visibility = 'team' OR principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND principal_id = NULLIF(current_setting('app.principal_id', true), '')
        );

        DROP POLICY IF EXISTS chat_owner ON runtime.run_commands;
        CREATE POLICY chat_owner ON runtime.run_commands AS RESTRICTIVE
        USING (
            principal_id = NULLIF(current_setting('app.principal_id', true), '')
            AND EXISTS (SELECT 1 FROM runtime.runs r WHERE r.run_id = run_commands.run_id)
        );

        DROP POLICY IF EXISTS chat_owner ON runtime.runs;
        CREATE POLICY chat_owner ON runtime.runs AS RESTRICTIVE
        USING (
            principal_id = NULLIF(current_setting('app.principal_id', true), '')
            AND EXISTS (
                SELECT 1 FROM conversation.branches b
                WHERE b.branch_id = runs.branch_id
                  AND b.conversation_id = runs.conversation_id
                  AND b.runtime_thread_id = runs.runtime_thread_id
            )
        );

        DROP POLICY IF EXISTS chat_owner ON conversation.conversations;
        CREATE POLICY chat_owner ON conversation.conversations AS RESTRICTIVE
        USING (
            owner_principal_id = NULLIF(current_setting('app.principal_id', true), '')
            OR EXISTS (
                SELECT 1
                FROM collab.groups g
                JOIN collab.group_members gm ON gm.group_id = g.group_id
                WHERE g.conversation_id = conversations.conversation_id
                  AND gm.principal_id = NULLIF(current_setting('app.principal_id', true), '')
            )
        );

        UPDATE runtime.runtime_threads SET visibility = 'private' WHERE visibility = 'group';
        ALTER TABLE runtime.runtime_threads
            DROP CONSTRAINT IF EXISTS runtime_threads_visibility_check;
        ALTER TABLE runtime.runtime_threads
            ADD CONSTRAINT runtime_threads_visibility_check
            CHECK (visibility IN ('private', 'team'));

        DROP INDEX IF EXISTS collab.idx_group_tasks_queued_reconcile;
        DROP INDEX IF EXISTS collab.uq_group_tasks_idem;
        ALTER TABLE collab.group_tasks
            DROP COLUMN IF EXISTS fencing_token,
            DROP COLUMN IF EXISTS payload,
            DROP COLUMN IF EXISTS idempotency_key,
            DROP COLUMN IF EXISTS managed_branch_id,
            DROP COLUMN IF EXISTS managed_conversation_id;

        DROP INDEX IF EXISTS conversation.idx_conversations_managed_group;
        ALTER TABLE conversation.conversations
            DROP CONSTRAINT IF EXISTS conversations_manager_group_consistency,
            DROP CONSTRAINT IF EXISTS conversations_session_status_check,
            DROP CONSTRAINT IF EXISTS conversations_trigger_source_check,
            DROP CONSTRAINT IF EXISTS conversations_control_owner_check,
            DROP CONSTRAINT IF EXISTS conversations_manager_kind_check;
        ALTER TABLE conversation.conversations
            DROP COLUMN IF EXISTS control_version,
            DROP COLUMN IF EXISTS last_summary,
            DROP COLUMN IF EXISTS session_status,
            DROP COLUMN IF EXISTS execution_policy,
            DROP COLUMN IF EXISTS trigger_source,
            DROP COLUMN IF EXISTS control_principal_id,
            DROP COLUMN IF EXISTS control_owner,
            DROP COLUMN IF EXISTS manager_agent_id,
            DROP COLUMN IF EXISTS manager_group_id,
            DROP COLUMN IF EXISTS manager_kind;
        """
    )
