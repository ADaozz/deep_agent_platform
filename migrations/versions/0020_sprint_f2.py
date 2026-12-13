"""Sprint F2: persistent attention dismissals, org shared knowledge, project lifecycle/files, and branch convergence."""

from alembic import op

revision = "0020_sprint_f2"
down_revision = "0019_capability_center"
branch_labels = depends_on = None


def upgrade() -> None:
    op.execute("""
        -- 1. Persistent L3 attention dismissals (replaces volatile cache-only dismissal).
        CREATE TABLE runtime.attention_dismissals (
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            principal_id text NOT NULL REFERENCES identity.users(principal_id) ON DELETE CASCADE,
            item_id text NOT NULL,
            dismissed_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (tenant_id, principal_id, item_id)
        );
        CREATE INDEX ix_attention_dismissals_lookup
            ON runtime.attention_dismissals (tenant_id, principal_id, dismissed_at DESC);
        ALTER TABLE runtime.attention_dismissals ENABLE ROW LEVEL SECURITY;
        ALTER TABLE runtime.attention_dismissals FORCE ROW LEVEL SECURITY;
        CREATE POLICY attention_dismissals_self ON runtime.attention_dismissals
            USING (
                tenant_id = current_setting('app.tenant_id', true)
                AND principal_id = current_setting('app.principal_id', true)
            )
            WITH CHECK (
                tenant_id = current_setting('app.tenant_id', true)
                AND principal_id = current_setting('app.principal_id', true)
            );
        GRANT SELECT, INSERT, UPDATE, DELETE ON runtime.attention_dismissals TO dap_app;

        -- 2. Organization shared knowledge spaces reusing the existing Knowledge Engine.
        ALTER TABLE knowledge.spaces
            ADD COLUMN visibility text NOT NULL DEFAULT 'personal'
            CHECK (visibility IN ('personal', 'tenant'));
        GRANT UPDATE ON knowledge.spaces TO dap_app;

        DROP POLICY IF EXISTS private ON knowledge.spaces;
        CREATE POLICY spaces_select ON knowledge.spaces FOR SELECT USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR visibility = 'tenant'
            )
        );
        CREATE POLICY spaces_write ON knowledge.spaces FOR ALL USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR (
                    visibility = 'tenant'
                    AND EXISTS (
                        SELECT 1 FROM identity.memberships m
                        WHERE m.tenant_id = current_setting('app.tenant_id', true)
                          AND m.principal_id = current_setting('app.principal_id', true)
                          AND m.role = 'org_admin'
                    )
                )
            )
        ) WITH CHECK (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR (
                    visibility = 'tenant'
                    AND EXISTS (
                        SELECT 1 FROM identity.memberships m
                        WHERE m.tenant_id = current_setting('app.tenant_id', true)
                          AND m.principal_id = current_setting('app.principal_id', true)
                          AND m.role = 'org_admin'
                    )
                )
            )
        );

        DROP POLICY IF EXISTS private ON knowledge.members;
        CREATE POLICY members_select ON knowledge.members FOR SELECT USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1 FROM knowledge.spaces s
                    WHERE s.tenant_id = knowledge.members.tenant_id
                      AND s.principal_id = knowledge.members.principal_id
                      AND s.space_id = knowledge.members.space_id
                      AND s.visibility = 'tenant'
                )
            )
        );
        CREATE POLICY members_write ON knowledge.members FOR ALL USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1 FROM knowledge.spaces s
                    JOIN identity.memberships m
                      ON m.tenant_id = s.tenant_id
                     AND m.principal_id = current_setting('app.principal_id', true)
                     AND m.role = 'org_admin'
                    WHERE s.tenant_id = knowledge.members.tenant_id
                      AND s.principal_id = knowledge.members.principal_id
                      AND s.space_id = knowledge.members.space_id
                      AND s.visibility = 'tenant'
                )
            )
        ) WITH CHECK (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1 FROM knowledge.spaces s
                    JOIN identity.memberships m
                      ON m.tenant_id = s.tenant_id
                     AND m.principal_id = current_setting('app.principal_id', true)
                     AND m.role = 'org_admin'
                    WHERE s.tenant_id = knowledge.members.tenant_id
                      AND s.principal_id = knowledge.members.principal_id
                      AND s.space_id = knowledge.members.space_id
                      AND s.visibility = 'tenant'
                )
            )
        );

        DROP POLICY IF EXISTS private ON knowledge.chunks;
        CREATE POLICY chunks_select ON knowledge.chunks FOR SELECT USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1 FROM knowledge.members m
                    JOIN knowledge.spaces s
                      ON s.tenant_id = m.tenant_id
                     AND s.principal_id = m.principal_id
                     AND s.space_id = m.space_id
                    WHERE m.tenant_id = knowledge.chunks.tenant_id
                      AND m.file_id = knowledge.chunks.file_id
                      AND s.visibility = 'tenant'
                )
            )
        );
        CREATE POLICY chunks_write ON knowledge.chunks FOR ALL USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND principal_id = current_setting('app.principal_id', true)
        ) WITH CHECK (
            tenant_id = current_setting('app.tenant_id', true)
            AND principal_id = current_setting('app.principal_id', true)
        );

        DROP POLICY IF EXISTS private ON knowledge.project_spaces;
        CREATE POLICY project_spaces_select ON knowledge.project_spaces FOR SELECT USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1 FROM knowledge.spaces s
                    WHERE s.tenant_id = knowledge.project_spaces.tenant_id
                      AND s.principal_id = knowledge.project_spaces.principal_id
                      AND s.space_id = knowledge.project_spaces.space_id
                      AND s.visibility = 'tenant'
                )
            )
        );
        CREATE POLICY project_spaces_write ON knowledge.project_spaces FOR ALL USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1 FROM identity.memberships m
                    WHERE m.tenant_id = current_setting('app.tenant_id', true)
                      AND m.principal_id = current_setting('app.principal_id', true)
                      AND m.role = 'org_admin'
                )
            )
        ) WITH CHECK (
            tenant_id = current_setting('app.tenant_id', true)
            AND (
                principal_id = current_setting('app.principal_id', true)
                OR EXISTS (
                    SELECT 1 FROM identity.memberships m
                    WHERE m.tenant_id = current_setting('app.tenant_id', true)
                      AND m.principal_id = current_setting('app.principal_id', true)
                      AND m.role = 'org_admin'
                )
            )
        );

        -- 3. Project archival & member/resource revocation support + project files.
        ALTER TABLE identity.projects
            ADD COLUMN archived boolean NOT NULL DEFAULT false,
            ADD COLUMN archived_at timestamptz NULL,
            ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now();
        GRANT UPDATE ON identity.projects TO dap_app;
        GRANT DELETE ON identity.project_members TO dap_app;
        GRANT DELETE ON identity.memberships TO dap_app;

        ALTER TABLE artifact.files
            ADD COLUMN project_id text NULL REFERENCES identity.projects(project_id) ON DELETE SET NULL;
        CREATE INDEX ix_artifact_files_project
            ON artifact.files (tenant_id, project_id)
            WHERE project_id IS NOT NULL;

        -- 4. Prepare/Commit branch convergence records (Synthesis / Adopt / Apply).
        CREATE TABLE conversation.branch_convergences (
            convergence_id text PRIMARY KEY,
            tenant_id text NOT NULL REFERENCES identity.tenants(tenant_id) ON DELETE CASCADE,
            conversation_id text NOT NULL REFERENCES conversation.conversations(conversation_id) ON DELETE CASCADE,
            target_branch_id text NOT NULL REFERENCES conversation.branches(branch_id) ON DELETE CASCADE,
            mode text NOT NULL CHECK (mode IN ('reference', 'synthesis', 'adopt', 'apply')),
            status text NOT NULL CHECK (status IN ('prepared', 'committed', 'cancelled', 'stale')),
            target_head_node_id text NOT NULL,
            source_heads jsonb NOT NULL DEFAULT '{}'::jsonb,
            file_plan jsonb NOT NULL DEFAULT '{}'::jsonb,
            conflicts jsonb NOT NULL DEFAULT '[]'::jsonb,
            summary text NOT NULL DEFAULT '',
            commit_node_id text NULL,
            created_by text NOT NULL REFERENCES identity.users(principal_id),
            created_at timestamptz NOT NULL DEFAULT now(),
            committed_at timestamptz NULL
        );
        CREATE INDEX ix_branch_convergences_lookup
            ON conversation.branch_convergences (tenant_id, conversation_id, target_branch_id, created_at DESC);
        ALTER TABLE conversation.branch_convergences ENABLE ROW LEVEL SECURITY;
        ALTER TABLE conversation.branch_convergences FORCE ROW LEVEL SECURITY;
        CREATE POLICY branch_convergences_tenant ON conversation.branch_convergences
            USING (tenant_id = current_setting('app.tenant_id', true))
            WITH CHECK (tenant_id = current_setting('app.tenant_id', true));
        GRANT SELECT, INSERT, UPDATE, DELETE ON conversation.branch_convergences TO dap_app;
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE IF EXISTS conversation.branch_convergences;
        DROP INDEX IF EXISTS artifact.ix_artifact_files_project;
        ALTER TABLE artifact.files DROP COLUMN IF EXISTS project_id;
        ALTER TABLE identity.projects
            DROP COLUMN IF EXISTS archived,
            DROP COLUMN IF EXISTS archived_at,
            DROP COLUMN IF EXISTS updated_at;
        DROP POLICY IF EXISTS project_spaces_select ON knowledge.project_spaces;
        DROP POLICY IF EXISTS project_spaces_write ON knowledge.project_spaces;
        CREATE POLICY private ON knowledge.project_spaces USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND principal_id = current_setting('app.principal_id', true)
        );
        DROP POLICY IF EXISTS chunks_select ON knowledge.chunks;
        DROP POLICY IF EXISTS chunks_write ON knowledge.chunks;
        CREATE POLICY private ON knowledge.chunks USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND principal_id = current_setting('app.principal_id', true)
        );
        DROP POLICY IF EXISTS members_select ON knowledge.members;
        DROP POLICY IF EXISTS members_write ON knowledge.members;
        CREATE POLICY private ON knowledge.members USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND principal_id = current_setting('app.principal_id', true)
        );
        DROP POLICY IF EXISTS spaces_select ON knowledge.spaces;
        DROP POLICY IF EXISTS spaces_write ON knowledge.spaces;
        CREATE POLICY private ON knowledge.spaces USING (
            tenant_id = current_setting('app.tenant_id', true)
            AND principal_id = current_setting('app.principal_id', true)
        );
        ALTER TABLE knowledge.spaces DROP COLUMN IF EXISTS visibility;
        DROP TABLE IF EXISTS runtime.attention_dismissals;
    """)
