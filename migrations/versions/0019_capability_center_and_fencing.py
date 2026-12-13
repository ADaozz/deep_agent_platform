"""Capability Center schema (Models, Credentials rotation, Skills, Connectors) and Run Fencing Tokens."""

from alembic import op

revision = "0019_capability_center"
down_revision = "0018_global_memory_and_archives"
branch_labels = depends_on = None


def upgrade() -> None:
    op.execute("""
        -- 1. Critical-path fencing tokens & persisted dynamic connector budgets on runtime.runs.
        ALTER TABLE runtime.runs
            ADD COLUMN fencing_token bigint NOT NULL DEFAULT 0,
            ADD COLUMN connector_calls jsonb NOT NULL DEFAULT '{}'::jsonb;

        -- 2. Credential rotation metadata & grant deletion rights.
        ALTER TABLE capability.credentials
            ADD COLUMN version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
            ADD COLUMN rotated_at timestamptz NULL,
            ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now();
        GRANT DELETE ON capability.credential_grants TO dap_app;

        -- 3. Online Model Configurations (personal / organization / project default).
        CREATE TABLE capability.model_configs (
            config_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            owner_principal_id text NOT NULL REFERENCES identity.users(principal_id),
            scope text NOT NULL CHECK (scope IN ('personal', 'organization', 'project')),
            project_id text NULL REFERENCES identity.projects(project_id) ON DELETE CASCADE,
            model_id text NOT NULL,
            display_name text NOT NULL,
            provider text NOT NULL DEFAULT 'openai_compatible',
            model_name text NOT NULL,
            api_format text NOT NULL DEFAULT 'chat_completions'
                CHECK (api_format IN ('responses', 'chat_completions')),
            base_url text NOT NULL,
            credential_id text NULL REFERENCES capability.credentials(credential_id) ON DELETE SET NULL,
            static_credential_key text NULL,
            context_window integer NOT NULL DEFAULT 128000 CHECK (context_window >= 0),
            input_modalities text[] NOT NULL DEFAULT ARRAY['text']::text[],
            reasoning_efforts text[] NOT NULL DEFAULT ARRAY[]::text[],
            is_default boolean NOT NULL DEFAULT false,
            enabled boolean NOT NULL DEFAULT true,
            last_test_status text NULL,
            last_tested_at timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CHECK (
                (scope = 'project' AND project_id IS NOT NULL)
                OR (scope IN ('personal', 'organization') AND project_id IS NULL)
            )
        );
        CREATE UNIQUE INDEX uq_model_configs_scope_id
            ON capability.model_configs (
                tenant_id,
                scope,
                COALESCE(project_id, ''),
                (CASE WHEN scope = 'personal' THEN owner_principal_id ELSE '' END),
                model_id
            );
        CREATE INDEX ix_model_configs_tenant
            ON capability.model_configs (tenant_id, enabled, updated_at DESC);

        -- 4. Skill Center (agentskills.io spec + immutable version archives + project bindings).
        CREATE TABLE capability.skills (
            skill_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            owner_principal_id text NOT NULL REFERENCES identity.users(principal_id),
            scope text NOT NULL CHECK (scope IN ('personal', 'organization')),
            slug text NOT NULL,
            name text NOT NULL,
            description text NOT NULL,
            license text NULL,
            compatibility text NULL,
            allowed_tools text[] NOT NULL DEFAULT ARRAY[]::text[],
            metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
            active_version text NOT NULL,
            enabled boolean NOT NULL DEFAULT true,
            deleted_at timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE UNIQUE INDEX uq_skills_active_slug
            ON capability.skills (
                tenant_id,
                scope,
                (CASE WHEN scope = 'personal' THEN owner_principal_id ELSE '' END),
                slug
            )
            WHERE deleted_at IS NULL;

        CREATE TABLE capability.skill_versions (
            skill_id text NOT NULL REFERENCES capability.skills(skill_id) ON DELETE CASCADE,
            version_sha256 text NOT NULL,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            owner_principal_id text NOT NULL REFERENCES identity.users(principal_id),
            scope text NOT NULL CHECK (scope IN ('personal', 'organization')),
            source_type text NOT NULL CHECK (source_type IN ('upload', 'zip', 'git')),
            source_ref text NULL,
            archive_object_key text NOT NULL,
            size_bytes bigint NOT NULL DEFAULT 0,
            file_list jsonb NOT NULL DEFAULT '[]'::jsonb,
            frontmatter jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (skill_id, version_sha256)
        );

        CREATE TABLE capability.project_skills (
            project_id text NOT NULL REFERENCES identity.projects(project_id) ON DELETE CASCADE,
            skill_id text NOT NULL REFERENCES capability.skills(skill_id) ON DELETE CASCADE,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            pinned_version text NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (project_id, skill_id)
        );

        -- 5. Connector Center (Definition / Installation / Connection / Grant).
        CREATE TABLE capability.connector_definitions (
            definition_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            owner_principal_id text NOT NULL REFERENCES identity.users(principal_id),
            scope text NOT NULL CHECK (scope IN ('personal', 'organization')),
            slug text NOT NULL,
            display_name text NOT NULL,
            description text NOT NULL DEFAULT '',
            transport text NOT NULL CHECK (transport IN ('streamable_http', 'stdio')),
            endpoint_url text NULL,
            stdio_command text NULL,
            stdio_args text[] NOT NULL DEFAULT ARRAY[]::text[],
            stdio_env_allowlist text[] NOT NULL DEFAULT ARRAY[]::text[],
            auth_type text NOT NULL DEFAULT 'none'
                CHECK (auth_type IN ('none', 'api_key', 'bearer', 'oauth')),
            api_key_header text NOT NULL DEFAULT 'X-API-Key',
            oauth_config jsonb NOT NULL DEFAULT '{}'::jsonb,
            enabled boolean NOT NULL DEFAULT true,
            deleted_at timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE UNIQUE INDEX uq_connector_defs_slug
            ON capability.connector_definitions (
                tenant_id,
                scope,
                (CASE WHEN scope = 'personal' THEN owner_principal_id ELSE '' END),
                slug
            )
            WHERE deleted_at IS NULL;

        CREATE TABLE capability.connector_installations (
            installation_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            definition_id text NOT NULL REFERENCES capability.connector_definitions(definition_id) ON DELETE CASCADE,
            owner_principal_id text NOT NULL REFERENCES identity.users(principal_id),
            scope text NOT NULL CHECK (scope IN ('personal', 'organization')),
            project_id text NULL REFERENCES identity.projects(project_id) ON DELETE CASCADE,
            auth_mode text NOT NULL DEFAULT 'none'
                CHECK (auth_mode IN ('none', 'personal_secret', 'member_personal', 'member_oauth', 'org_service_identity')),
            service_credential_id text NULL REFERENCES capability.credentials(credential_id) ON DELETE SET NULL,
            cached_tools jsonb NOT NULL DEFAULT '[]'::jsonb,
            last_tested_at timestamptz NULL,
            last_test_status text NULL,
            last_test_error text NULL,
            enabled boolean NOT NULL DEFAULT true,
            revoked_at timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE capability.connector_connections (
            connection_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            installation_id text NOT NULL REFERENCES capability.connector_installations(installation_id) ON DELETE CASCADE,
            principal_id text NOT NULL REFERENCES identity.users(principal_id),
            credential_id text NULL REFERENCES capability.credentials(credential_id) ON DELETE SET NULL,
            status text NOT NULL DEFAULT 'active'
                CHECK (status IN ('active', 'expired', 'revoked', 'error')),
            account_label text NULL,
            scopes text[] NOT NULL DEFAULT ARRAY[]::text[],
            token_expires_at timestamptz NULL,
            last_used_at timestamptz NULL,
            revoked_at timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (installation_id, principal_id)
        );

        CREATE TABLE capability.connector_grants (
            grant_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            installation_id text NOT NULL REFERENCES capability.connector_installations(installation_id) ON DELETE CASCADE,
            principal_id text NULL REFERENCES identity.users(principal_id),
            project_id text NULL REFERENCES identity.projects(project_id) ON DELETE CASCADE,
            allowed_tools text[] NOT NULL DEFAULT ARRAY[]::text[],
            tool_policies jsonb NOT NULL DEFAULT '{}'::jsonb,
            max_calls_per_run integer NOT NULL DEFAULT 12 CHECK (max_calls_per_run > 0),
            enabled boolean NOT NULL DEFAULT true,
            revoked_at timestamptz NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        );

        -- 6. Grants & Strict RLS (NOBYPASSRLS) on all new capability tables.
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA capability TO dap_app;

        ALTER TABLE capability.model_configs ENABLE ROW LEVEL SECURITY;
        ALTER TABLE capability.model_configs FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON capability.model_configs USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (scope <> 'personal' OR owner_principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        );

        ALTER TABLE capability.skills ENABLE ROW LEVEL SECURITY;
        ALTER TABLE capability.skills FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON capability.skills USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (scope <> 'personal' OR owner_principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        );

        ALTER TABLE capability.skill_versions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE capability.skill_versions FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON capability.skill_versions USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (scope <> 'personal' OR owner_principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        );

        ALTER TABLE capability.project_skills ENABLE ROW LEVEL SECURITY;
        ALTER TABLE capability.project_skills FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON capability.project_skills USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
        );

        ALTER TABLE capability.connector_definitions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE capability.connector_definitions FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON capability.connector_definitions USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (scope <> 'personal' OR owner_principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        );

        ALTER TABLE capability.connector_installations ENABLE ROW LEVEL SECURITY;
        ALTER TABLE capability.connector_installations FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON capability.connector_installations USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND (scope <> 'personal' OR owner_principal_id = NULLIF(current_setting('app.principal_id', true), ''))
        );

        ALTER TABLE capability.connector_connections ENABLE ROW LEVEL SECURITY;
        ALTER TABLE capability.connector_connections FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON capability.connector_connections USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
            AND principal_id = NULLIF(current_setting('app.principal_id', true), '')
        );

        ALTER TABLE capability.connector_grants ENABLE ROW LEVEL SECURITY;
        ALTER TABLE capability.connector_grants FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_scope ON capability.connector_grants USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')
        );
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE IF EXISTS capability.connector_grants;
        DROP TABLE IF EXISTS capability.connector_connections;
        DROP TABLE IF EXISTS capability.connector_installations;
        DROP TABLE IF EXISTS capability.connector_definitions;
        DROP TABLE IF EXISTS capability.project_skills;
        DROP TABLE IF EXISTS capability.skill_versions;
        DROP TABLE IF EXISTS capability.skills;
        DROP TABLE IF EXISTS capability.model_configs;

        ALTER TABLE capability.credentials
            DROP COLUMN IF EXISTS updated_at,
            DROP COLUMN IF EXISTS rotated_at,
            DROP COLUMN IF EXISTS version;

        ALTER TABLE runtime.runs
            DROP COLUMN IF EXISTS connector_calls,
            DROP COLUMN IF EXISTS fencing_token;
    """)
