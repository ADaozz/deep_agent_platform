"""Phase 2 Web Agent, Conversations, Runs, SSE Events, Files Library & Artifacts with strict RLS.

Revision ID: 0003_phase2_web_agent_artifact
Revises: 0002_composite_runtime_pks
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_phase2_web_agent_artifact"
down_revision: str | Sequence[str] | None = "0002_composite_runtime_pks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for schema in ("conversation", "artifact"):
        op.execute(f"CREATE SCHEMA IF NOT EXISTS {schema};")
        op.execute(f"GRANT USAGE ON SCHEMA {schema} TO dap_app;")

    # -------------------------------------------------------------------------
    # conversation schema (DAG-ready for Phase 3 while powering Phase 2 chat)
    # -------------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE conversation.conversations (
            conversation_id    TEXT PRIMARY KEY,
            tenant_id          TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workspace_id       TEXT NOT NULL REFERENCES identity.workspaces(workspace_id) ON DELETE CASCADE,
            project_id         TEXT NULL REFERENCES identity.projects(project_id) ON DELETE SET NULL,
            owner_principal_id TEXT NOT NULL REFERENCES identity.users(principal_id),
            title              TEXT NOT NULL DEFAULT 'New Conversation',
            default_branch_id  TEXT NOT NULL,
            model_id           TEXT NOT NULL DEFAULT 'default',
            permission_mode    TEXT NOT NULL DEFAULT 'ask' CHECK (permission_mode IN ('ask', 'auto', 'allow')),
            status             TEXT NOT NULL DEFAULT 'active',
            created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX idx_conversations_tenant_ws ON conversation.conversations(tenant_id, workspace_id, updated_at DESC);

        CREATE TABLE conversation.branches (
            branch_id         TEXT PRIMARY KEY,
            conversation_id   TEXT NOT NULL REFERENCES conversation.conversations(conversation_id) ON DELETE CASCADE,
            tenant_id         TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            name              TEXT NOT NULL DEFAULT 'main',
            runtime_thread_id TEXT NOT NULL UNIQUE,
            parent_branch_id  TEXT NULL REFERENCES conversation.branches(branch_id) ON DELETE SET NULL,
            fork_from_node_id TEXT NULL,
            head_node_id      TEXT NULL,
            is_default        BOOLEAN NOT NULL DEFAULT FALSE,
            created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX idx_branches_conv ON conversation.branches(tenant_id, conversation_id);

        CREATE TABLE conversation.message_nodes (
            node_id         TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL REFERENCES conversation.conversations(conversation_id) ON DELETE CASCADE,
            branch_id       TEXT NOT NULL REFERENCES conversation.branches(branch_id) ON DELETE CASCADE,
            tenant_id       TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            parent_node_id  TEXT NULL REFERENCES conversation.message_nodes(node_id) ON DELETE SET NULL,
            role            TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
            content         TEXT NOT NULL DEFAULT '',
            attachments     JSONB NOT NULL DEFAULT '[]'::jsonb,
            run_id          TEXT NULL,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX idx_message_nodes_branch ON conversation.message_nodes(tenant_id, branch_id, created_at ASC);
        """
    )

    # -------------------------------------------------------------------------
    # runtime schema extensions: runs, durable presentation run_events, run_commands
    # -------------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE runtime.runs (
            run_id              TEXT PRIMARY KEY,
            tenant_id           TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            principal_id        TEXT NOT NULL REFERENCES identity.users(principal_id),
            conversation_id     TEXT NOT NULL REFERENCES conversation.conversations(conversation_id) ON DELETE CASCADE,
            branch_id           TEXT NOT NULL REFERENCES conversation.branches(branch_id) ON DELETE CASCADE,
            runtime_thread_id   TEXT NOT NULL,
            status              TEXT NOT NULL,
            model_id            TEXT NOT NULL DEFAULT 'default',
            permission_mode     TEXT NOT NULL DEFAULT 'ask',
            prompt_text         TEXT NOT NULL DEFAULT '',
            output_text         TEXT NOT NULL DEFAULT '',
            error_message       TEXT NULL,
            pending_interaction JSONB NULL,
            created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            started_at          TIMESTAMPTZ NULL,
            completed_at        TIMESTAMPTZ NULL,
            updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX idx_runs_tenant_branch ON runtime.runs(tenant_id, branch_id, created_at DESC);

        CREATE TABLE runtime.run_events (
            event_id        TEXT PRIMARY KEY,
            sequence        BIGINT NOT NULL,
            run_id          TEXT NOT NULL REFERENCES runtime.runs(run_id) ON DELETE CASCADE,
            tenant_id       TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            conversation_id TEXT NOT NULL,
            branch_id       TEXT NOT NULL,
            schema_version  TEXT NOT NULL DEFAULT '1.0',
            event_type      TEXT NOT NULL,
            payload         JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (run_id, sequence)
        );
        CREATE INDEX idx_run_events_run_seq ON runtime.run_events(tenant_id, run_id, sequence ASC);

        CREATE TABLE runtime.run_commands (
            command_id      TEXT PRIMARY KEY,
            run_id          TEXT NOT NULL REFERENCES runtime.runs(run_id) ON DELETE CASCADE,
            tenant_id       TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            principal_id    TEXT NOT NULL REFERENCES identity.users(principal_id),
            idempotency_key TEXT NOT NULL,
            command_type    TEXT NOT NULL,
            payload         JSONB NOT NULL DEFAULT '{}'::jsonb,
            status          TEXT NOT NULL DEFAULT 'accepted',
            created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            processed_at    TIMESTAMPTZ NULL,
            UNIQUE (run_id, idempotency_key)
        );
        CREATE INDEX idx_run_commands_run ON runtime.run_commands(tenant_id, run_id, created_at ASC);
        """
    )

    # -------------------------------------------------------------------------
    # artifact schema: shared Library files + versioned Artifacts
    # -------------------------------------------------------------------------
    op.execute(
        """
        CREATE TABLE artifact.files (
            file_id            TEXT PRIMARY KEY,
            tenant_id          TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workspace_id       TEXT NOT NULL REFERENCES identity.workspaces(workspace_id) ON DELETE CASCADE,
            owner_principal_id TEXT NOT NULL REFERENCES identity.users(principal_id),
            filename           TEXT NOT NULL,
            content_type       TEXT NOT NULL DEFAULT 'application/octet-stream',
            size_bytes         BIGINT NOT NULL,
            sha256             TEXT NOT NULL,
            object_key         TEXT NOT NULL UNIQUE,
            source             TEXT NOT NULL DEFAULT 'upload' CHECK (source IN ('upload', 'artifact')),
            status             TEXT NOT NULL DEFAULT 'ready' CHECK (status IN ('ready', 'deleted')),
            created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        CREATE INDEX idx_files_tenant_ws ON artifact.files(tenant_id, workspace_id, created_at DESC);

        CREATE TABLE artifact.artifacts (
            artifact_id        TEXT PRIMARY KEY,
            tenant_id          TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            workspace_id       TEXT NOT NULL REFERENCES identity.workspaces(workspace_id) ON DELETE CASCADE,
            conversation_id    TEXT NOT NULL REFERENCES conversation.conversations(conversation_id) ON DELETE CASCADE,
            branch_id          TEXT NOT NULL REFERENCES conversation.branches(branch_id) ON DELETE CASCADE,
            run_id             TEXT NOT NULL REFERENCES runtime.runs(run_id) ON DELETE CASCADE,
            owner_principal_id TEXT NOT NULL REFERENCES identity.users(principal_id),
            filename           TEXT NOT NULL,
            relative_path      TEXT NOT NULL,
            content_type       TEXT NOT NULL DEFAULT 'application/octet-stream',
            latest_version     INT NOT NULL DEFAULT 1,
            created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (branch_id, relative_path)
        );
        CREATE INDEX idx_artifacts_conv ON artifact.artifacts(tenant_id, conversation_id, updated_at DESC);

        CREATE TABLE artifact.artifact_versions (
            version_id           TEXT PRIMARY KEY,
            artifact_id          TEXT NOT NULL REFERENCES artifact.artifacts(artifact_id) ON DELETE CASCADE,
            tenant_id            TEXT NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            version_number       INT NOT NULL,
            file_id              TEXT NOT NULL REFERENCES artifact.files(file_id),
            size_bytes           BIGINT NOT NULL,
            sha256               TEXT NOT NULL,
            object_key           TEXT NOT NULL,
            preview_object_key   TEXT NULL,
            preview_content_type TEXT NULL,
            created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (artifact_id, version_number)
        );
        CREATE INDEX idx_artifact_versions_art ON artifact.artifact_versions(tenant_id, artifact_id, version_number DESC);
        """
    )

    # Grants for dap_app (NOBYPASSRLS)
    op.execute(
        """
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA conversation TO dap_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA runtime TO dap_app;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA artifact TO dap_app;
        """
    )

    # Enable + Force RLS on every new tenant-scoped table
    rls_tables = [
        ("conversation", "conversations"),
        ("conversation", "branches"),
        ("conversation", "message_nodes"),
        ("runtime", "runs"),
        ("runtime", "run_events"),
        ("runtime", "run_commands"),
        ("artifact", "files"),
        ("artifact", "artifacts"),
        ("artifact", "artifact_versions"),
    ]
    for schema, table in rls_tables:
        op.execute(
            f"""
            ALTER TABLE {schema}.{table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE {schema}.{table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY {table}_isolation ON {schema}.{table}
                USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''))
                WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), ''));
            """
        )


def downgrade() -> None:
    op.execute("DROP SCHEMA IF EXISTS artifact CASCADE;")
    op.execute("DROP TABLE IF EXISTS runtime.run_commands CASCADE;")
    op.execute("DROP TABLE IF EXISTS runtime.run_events CASCADE;")
    op.execute("DROP TABLE IF EXISTS runtime.runs CASCADE;")
    op.execute("DROP SCHEMA IF EXISTS conversation CASCADE;")
