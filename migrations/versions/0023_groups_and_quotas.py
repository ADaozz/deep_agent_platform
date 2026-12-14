"""Group collaboration (Sprint F4) & tenant/user governance quotas.

Revision ID: 0023_groups_and_quotas
Revises: 0022_workflows
Create Date: 2026-12-14
"""

from __future__ import annotations

from alembic import op

revision = "0023_groups_and_quotas"
down_revision = "0022_workflows"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS collab")
    op.execute("CREATE SCHEMA IF NOT EXISTS governance")

    # 1. Organization Groups (reuses conversation.conversations & conversation.branches)
    op.execute(
        """
        CREATE TABLE collab.groups (
            group_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workspace_id TEXT NOT NULL REFERENCES identity.workspaces(workspace_id) ON DELETE CASCADE,
            conversation_id TEXT NOT NULL REFERENCES conversation.conversations(conversation_id) ON DELETE CASCADE,
            default_branch_id TEXT NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            default_agent_id TEXT,
            knowledge_space_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            connector_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            max_collab_rounds INTEGER NOT NULL DEFAULT 4,
            max_concurrency INTEGER NOT NULL DEFAULT 2,
            max_delegation_depth INTEGER NOT NULL DEFAULT 2,
            token_budget INTEGER NOT NULL DEFAULT 120000,
            archived BOOLEAN NOT NULL DEFAULT false,
            created_by TEXT NOT NULL REFERENCES identity.users(principal_id) ON DELETE CASCADE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute("CREATE INDEX idx_collab_groups_tenant ON collab.groups(tenant_id, archived, updated_at DESC)")

    # 2. Human Group Members
    op.execute(
        """
        CREATE TABLE collab.group_members (
            group_id TEXT NOT NULL REFERENCES collab.groups(group_id) ON DELETE CASCADE,
            tenant_id TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            principal_id TEXT NOT NULL REFERENCES identity.users(principal_id) ON DELETE CASCADE,
            role TEXT NOT NULL DEFAULT 'member',
            joined_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (group_id, principal_id)
        )
        """
    )
    op.execute("CREATE INDEX idx_collab_group_members_principal ON collab.group_members(tenant_id, principal_id)")

    # 3. Persistent Agent Members (config profiles over unified Core AgentRunner)
    op.execute(
        """
        CREATE TABLE collab.group_agents (
            agent_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            group_id TEXT NOT NULL REFERENCES collab.groups(group_id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            avatar TEXT NOT NULL DEFAULT 'bot',
            role_description TEXT NOT NULL DEFAULT '',
            model_id TEXT NOT NULL DEFAULT 'default',
            skill_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            connector_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            knowledge_space_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
            memory_policy JSONB NOT NULL DEFAULT '{"global_read": false, "global_write": false, "archive_recall": false, "project_memory": false, "base_library_search": false}'::jsonb,
            max_tokens INTEGER NOT NULL DEFAULT 60000,
            is_default BOOLEAN NOT NULL DEFAULT false,
            enabled BOOLEAN NOT NULL DEFAULT true,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute("CREATE INDEX idx_collab_group_agents_group ON collab.group_agents(tenant_id, group_id, enabled)")

    # 4. Group Tasks (ownership, bounded rounds, concurrency & delegation depth)
    op.execute(
        """
        CREATE TABLE collab.group_tasks (
            task_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            group_id TEXT NOT NULL REFERENCES collab.groups(group_id) ON DELETE CASCADE,
            trigger_message_id TEXT,
            initiator_principal_id TEXT NOT NULL REFERENCES identity.users(principal_id) ON DELETE CASCADE,
            owner_agent_id TEXT REFERENCES collab.group_agents(agent_id) ON DELETE SET NULL,
            parent_task_id TEXT REFERENCES collab.group_tasks(task_id) ON DELETE SET NULL,
            status TEXT NOT NULL DEFAULT 'RUNNING',
            round_count INTEGER NOT NULL DEFAULT 1,
            delegation_depth INTEGER NOT NULL DEFAULT 0,
            max_rounds INTEGER NOT NULL DEFAULT 4,
            max_depth INTEGER NOT NULL DEFAULT 2,
            run_id TEXT,
            error_message TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute("CREATE INDEX idx_collab_group_tasks_group ON collab.group_tasks(tenant_id, group_id, created_at DESC)")

    # 5. Message Sender & Reply Metadata mapped 1:1 to conversation.message_nodes
    op.execute(
        """
        CREATE TABLE collab.message_meta (
            node_id TEXT PRIMARY KEY REFERENCES conversation.message_nodes(node_id) ON DELETE CASCADE,
            tenant_id TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            group_id TEXT NOT NULL REFERENCES collab.groups(group_id) ON DELETE CASCADE,
            sender_kind TEXT NOT NULL,
            sender_id TEXT NOT NULL,
            sender_name TEXT NOT NULL,
            sender_avatar TEXT NOT NULL DEFAULT '',
            reply_to_node_id TEXT,
            mentions JSONB NOT NULL DEFAULT '[]'::jsonb,
            proactive BOOLEAN NOT NULL DEFAULT false,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute("CREATE INDEX idx_collab_message_meta_group ON collab.message_meta(tenant_id, group_id, created_at)")

    # 6. Governance Quotas (tenant-level & per-user server-side enforcement)
    op.execute(
        """
        CREATE TABLE governance.quotas (
            quota_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            principal_id TEXT REFERENCES identity.users(principal_id) ON DELETE CASCADE,
            max_active_runs INTEGER NOT NULL DEFAULT 8,
            max_subagent_concurrency INTEGER NOT NULL DEFAULT 4,
            max_workflow_concurrency INTEGER NOT NULL DEFAULT 6,
            max_group_concurrency INTEGER NOT NULL DEFAULT 4,
            daily_token_budget INTEGER NOT NULL DEFAULT 2000000,
            max_storage_bytes BIGINT NOT NULL DEFAULT 2147483648,
            max_knowledge_spaces INTEGER NOT NULL DEFAULT 25,
            daily_connector_calls INTEGER NOT NULL DEFAULT 500,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX idx_governance_quotas_scope ON governance.quotas(tenant_id, COALESCE(principal_id, ''))"
    )

    # Enable & FORCE RLS on every new table + grant dap_app privileges
    op.execute("GRANT USAGE ON SCHEMA collab TO dap_app")
    op.execute("GRANT USAGE ON SCHEMA governance TO dap_app")
    for fq_table in (
        "collab.groups",
        "collab.group_members",
        "collab.group_agents",
        "collab.group_tasks",
        "collab.message_meta",
        "governance.quotas",
    ):
        op.execute(f"ALTER TABLE {fq_table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {fq_table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {fq_table}
            USING (tenant_id = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true))
            """
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {fq_table} TO dap_app")

    # Extend restrictive `chat_owner` policy on `conversation.conversations` so active group members
    # share the group's backing conversation/branches/message_nodes (1-on-1 chats remain strictly owner-only,
    # and removing a member from `collab.group_members` immediately revokes PostgreSQL RLS access!).
    op.execute("DROP POLICY IF EXISTS chat_owner ON conversation.conversations")
    op.execute(
        """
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
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS chat_owner ON conversation.conversations")
    op.execute(
        """
        CREATE POLICY chat_owner ON conversation.conversations AS RESTRICTIVE
        USING (owner_principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        """
    )
    for fq_table in (
        "governance.quotas",
        "collab.message_meta",
        "collab.group_tasks",
        "collab.group_agents",
        "collab.group_members",
        "collab.groups",
    ):
        op.execute(f"DROP TABLE IF EXISTS {fq_table} CASCADE")
    op.execute("DROP SCHEMA IF EXISTS governance CASCADE")
    op.execute("DROP SCHEMA IF EXISTS collab CASCADE")
