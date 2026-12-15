"""Read a principal's default workspaces without leaking or relaxing tenant scope."""

from alembic import op

revision = "0029_membership_spaces"
down_revision = "0028_drop_tool_approval_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # SET restores the previous tenant on function exit, including on error.
    # The role is the caller's. Each lookup is still subject to the existing RLS policies.
    op.execute("""
        CREATE FUNCTION identity.my_spaces()
        RETURNS TABLE (tenant_id text, role text, tenant_name text, tenant_slug text,
                       is_personal boolean, workspace_id text)
        LANGUAGE plpgsql SECURITY INVOKER
        SET search_path = pg_catalog, pg_temp
        SET app.tenant_id = ''
        AS $$
        DECLARE
            member record;
            actor text := NULLIF(current_setting('app.principal_id', true), '');
        BEGIN
            FOR member IN
                SELECT m.tenant_id FROM identity.memberships m
                WHERE m.principal_id = actor ORDER BY m.created_at, m.tenant_id
            LOOP
                PERFORM set_config('app.tenant_id', member.tenant_id, true);
                RETURN QUERY
                    SELECT t.tenant_id, m.role, t.name, t.slug, t.is_personal,
                           COALESCE((
                               SELECT w.workspace_id FROM identity.workspaces w
                               WHERE w.tenant_id = t.tenant_id
                                 AND (w.kind = 'team' OR w.owner_principal_id = actor)
                               ORDER BY (w.kind = 'personal') DESC, w.created_at, w.workspace_id
                               LIMIT 1
                           ), '')
                    FROM identity.tenants t
                    JOIN identity.memberships m ON m.tenant_id = t.tenant_id AND m.principal_id = actor
                    WHERE t.tenant_id = member.tenant_id;
            END LOOP;
        END $$;
        REVOKE ALL ON FUNCTION identity.my_spaces() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION identity.my_spaces() TO dap_app;
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION identity.my_spaces()")
