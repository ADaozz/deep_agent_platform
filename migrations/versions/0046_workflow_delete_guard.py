"""Guard deletion against dependencies in workflows invisible to the deleting user."""

from alembic import op

revision = "0046_workflow_delete_guard"
down_revision = "0045_project_creation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION workflow.guard_workflow_delete() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp
        AS $$
        BEGIN
            IF EXISTS (
                WITH RECURSIVE pinned(version_id) AS (
                    SELECT published_version_id FROM workflow.workflows
                    WHERE tenant_id=OLD.tenant_id AND NOT archived
                    UNION ALL
                    SELECT version_id FROM workflow.schedules
                    WHERE tenant_id=OLD.tenant_id AND status IN ('active', 'paused')
                    UNION ALL
                    SELECT version_id FROM workflow.deployments
                    WHERE tenant_id=OLD.tenant_id AND status IN ('active', 'paused')
                    UNION ALL
                    SELECT pinned_version_id FROM workflow.api_keys
                    WHERE tenant_id=OLD.tenant_id AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())
                ), roots(dsl) AS (
                    SELECT draft_dsl FROM workflow.workflows
                    WHERE tenant_id=OLD.tenant_id AND workflow_id<>OLD.workflow_id AND NOT archived
                    UNION ALL
                    SELECT dsl FROM workflow.versions
                    WHERE tenant_id=OLD.tenant_id AND workflow_id<>OLD.workflow_id AND version_id IN (SELECT * FROM pinned)
                    UNION ALL
                    SELECT dsl_snapshot FROM workflow.runs
                    WHERE tenant_id=OLD.tenant_id AND workflow_id<>OLD.workflow_id
                      AND status NOT IN ('COMPLETED', 'FAILED', 'SKIPPED', 'CANCELLED')
                ), calls(target, version_id) AS (
                    SELECT btrim(n->>'subworkflow_id'), n->>'subworkflow_version_id'
                    FROM roots CROSS JOIN LATERAL jsonb_array_elements(dsl->'nodes') n
                    WHERE n->>'type'='subworkflow' OR (n->>'type'='for_each' AND n->>'for_each_mode'='subworkflow')
                    UNION
                    SELECT btrim(n->>'subworkflow_id'), n->>'subworkflow_version_id'
                    FROM calls c
                    JOIN workflow.versions v ON v.tenant_id=OLD.tenant_id AND v.workflow_id=c.target
                                            AND v.version_id=c.version_id
                    CROSS JOIN LATERAL jsonb_array_elements(v.dsl->'nodes') n
                    WHERE n->>'type'='subworkflow' OR (n->>'type'='for_each' AND n->>'for_each_mode'='subworkflow')
                )
                SELECT 1 FROM calls WHERE target=OLD.workflow_id
            ) THEN
                RAISE foreign_key_violation USING CONSTRAINT = 'workflow_caller', MESSAGE = 'workflow is referenced';
            END IF;
            RETURN OLD;
        END $$;
        REVOKE ALL ON FUNCTION workflow.guard_workflow_delete() FROM PUBLIC;
        CREATE TRIGGER guard_workflow_delete BEFORE DELETE ON workflow.workflows
        FOR EACH ROW WHEN (pg_trigger_depth() = 0) EXECUTE FUNCTION workflow.guard_workflow_delete();
    """)


def downgrade() -> None:
    op.execute("""
        DROP TRIGGER guard_workflow_delete ON workflow.workflows;
        DROP FUNCTION workflow.guard_workflow_delete();
    """)
