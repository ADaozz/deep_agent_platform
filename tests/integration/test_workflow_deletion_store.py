import pytest

from packages.platform_core.adapters.postgres.workflows import PostgresWorkflowRepository
from packages.platform_core.domain.identity import ResourceConflictError, ResourceNotFoundError
from tests.integration.test_workspace_lists import create_workflow, workspace

pytestmark = pytest.mark.integration


def test_delete_checks_visibility_and_revision_and_removes_only_the_selected_workflow():
    with workspace() as (client, db, ctx, ws), workspace() as (_, _, other, _):
        repo = PostgresWorkflowRepository(db)
        wid = create_workflow(client, db, ctx, ws, 0)
        other_id = create_workflow(client, db, ctx, ws, 0)
        original = repo.get_workflow(ctx, wid)
        with pytest.raises(ResourceNotFoundError):
            repo.delete_workflow(other, wid, expected_updated_at=original.updated_at)
        archived = repo.set_workflow_archived(ctx, wid, archived=True)
        with pytest.raises(ResourceConflictError):
            repo.delete_workflow(ctx, wid, expected_updated_at=original.updated_at)
        assert repo.get_workflow(ctx, wid) == archived

        repo.delete_workflow(ctx, wid, expected_updated_at=archived.updated_at)
        assert repo.get_workflow(ctx, wid) is None
        assert repo.get_workflow(ctx, other_id) is not None
        with pytest.raises(ResourceNotFoundError):
            repo.delete_workflow(ctx, wid, expected_updated_at=archived.updated_at)


def test_deleting_a_published_workflow_requires_revoking_keys_and_removes_finished_runs_and_schedule():
    with workspace() as (client, db, ctx, ws):
        repo = PostgresWorkflowRepository(db)
        service = client.app.state.container.workflow_service
        wid = create_workflow(client, db, ctx, ws, 1)
        version = service.publish_workflow(ctx, wid)
        app = service.create_application(ctx, wid, name="OA")
        dep = service.create_deployment(
            ctx, wid, version_id=version.version_id, environment="prod", application_ids=[app.application_id]
        )
        key, _ = service.create_api_key(
            ctx, wid, name="OA", deployment_id=dep.deployment_id, application_id=app.application_id, scopes=["invoke"]
        )
        schedule = service.create_schedule(ctx, wid, name="daily", cron_expr="0 9 * * *")
        db.execute(
            ctx,
            """
            UPDATE workflow.runs SET status='COMPLETED', trigger_type='api', version_id=:vid,
                application_id=:aid, deployment_id=:did, api_key_id=:kid
            WHERE workflow_id=:wid
        """,
            wid=wid,
            vid=version.version_id,
            aid=app.application_id,
            did=dep.deployment_id,
            kid=key.api_key_id,
        )
        revision = repo.get_workflow(ctx, wid).updated_at
        with pytest.raises(ResourceConflictError):
            repo.delete_workflow(ctx, wid, expected_updated_at=revision)
        assert repo.get_run(ctx, wid + "-1").api_key_id == key.api_key_id
        assert repo.get_schedule(ctx, schedule.schedule_id) is not None

        service.revoke_api_key(ctx, wid, key.api_key_id)
        expired, _ = service.create_api_key(ctx, wid, name="expired", pinned_version_id=version.version_id)
        db.execute(ctx, "UPDATE workflow.api_keys SET expires_at=now() WHERE api_key_id=:kid", kid=expired.api_key_id)
        repo.delete_workflow(ctx, wid, expected_updated_at=revision)
        assert repo.get_workflow(ctx, wid) is None
        assert repo.get_version(ctx, version.version_id) is None
        assert repo.get_schedule(ctx, schedule.schedule_id) is None
        assert repo.list_api_keys(ctx, wid) == []
        assert repo.list_deployments(ctx, wid) == []
        assert repo.list_applications(ctx, wid) == []
        assert db.scalar(ctx, "SELECT count(*) FROM workflow.runs WHERE workflow_id=:wid", wid=wid) == 0


def test_unfinished_runs_cannot_be_deleted_even_if_newer_runs_finished():
    with workspace() as (client, db, ctx, ws):
        repo = PostgresWorkflowRepository(db)
        wid = create_workflow(client, db, ctx, ws, 2)
        revision = repo.get_workflow(ctx, wid).updated_at
        for status in ("WAITING_INPUT", "WAITING_APPROVAL", "CANCELLING", "READY", "RUNNING", "PENDING"):
            db.execute(
                ctx, "UPDATE workflow.runs SET status=:status WHERE workflow_run_id=:rid", status=status, rid=wid + "-1"
            )
            with pytest.raises(ResourceConflictError):
                repo.delete_workflow(ctx, wid, expected_updated_at=revision)
            assert len(repo.list_runs(ctx, wid)) == 2

        db.execute(ctx, "UPDATE workflow.runs SET status='CANCELLED' WHERE workflow_run_id=:rid", rid=wid + "-1")
        repo.delete_workflow(ctx, wid, expected_updated_at=revision)
        assert repo.get_workflow(ctx, wid) is None


def test_subworkflow_references_in_drafts_published_versions_and_schedules_protect_the_target():
    with workspace() as (client, db, ctx, ws):
        service = client.app.state.container.workflow_service
        repo = PostgresWorkflowRepository(db)
        child = create_workflow(client, db, ctx, ws, 0)
        service.publish_workflow(ctx, child)
        revision = repo.get_workflow(ctx, child).updated_at
        parent = create_workflow(client, db, ctx, ws, 0)
        draft = repo.get_workflow(ctx, parent).draft_dsl
        call = {"id": "c", "type": "subworkflow", "subworkflow_id": child}
        linked = {
            **draft,
            "nodes": [draft["nodes"][0], call, draft["nodes"][1]],
            "edges": [{"source": "a", "target": "c"}, {"source": "c", "target": "b"}],
        }
        repo.update_workflow_draft(ctx, parent, name=draft["name"], description="", draft_dsl=linked)
        with pytest.raises(ResourceConflictError):
            repo.delete_workflow(ctx, child, expected_updated_at=revision)
        pinned = service.publish_workflow(ctx, parent)
        repo.update_workflow_draft(ctx, parent, name=draft["name"], description="", draft_dsl=draft)
        with pytest.raises(ResourceConflictError):
            repo.delete_workflow(ctx, child, expected_updated_at=revision)

        schedule = service.create_schedule(ctx, parent, name="scheduled version", cron_expr="0 9 * * *")
        service.publish_workflow(ctx, parent)
        with pytest.raises(ResourceConflictError):
            repo.delete_workflow(ctx, child, expected_updated_at=revision)
        repo.update_schedule(ctx, schedule.schedule_id, status="cancelled")
        caller = create_workflow(client, db, ctx, ws, 0)
        upstream = {**call, "subworkflow_id": parent, "subworkflow_version_id": pinned.version_id}
        chain = {**linked, "nodes": [draft["nodes"][0], upstream, draft["nodes"][1]]}
        service.update_draft(ctx, caller, chain)
        service.publish_workflow(ctx, caller)
        service.update_draft(ctx, caller, draft)
        with pytest.raises(ResourceConflictError):
            repo.delete_workflow(ctx, child, expected_updated_at=revision)
        service.publish_workflow(ctx, caller)
        repo.delete_workflow(ctx, child, expected_updated_at=revision)
        assert repo.get_workflow(ctx, child) is None
        assert len(repo.list_versions(ctx, parent)) == 2


def test_webhooks_and_resource_claims_must_settle_before_deletion():
    with workspace() as (client, db, ctx, ws):
        repo = PostgresWorkflowRepository(db)
        wid = create_workflow(client, db, ctx, ws, 0)
        revision = repo.get_workflow(ctx, wid).updated_at
        db.execute(
            ctx,
            """
            INSERT INTO workflow.webhook_outbox
                (outbox_id, tenant_id, workflow_id, application_id, environment, event_id, event_type,
                 target_url, next_attempt_at)
            VALUES (:wid, :tid, :wid, 'test', 'test', :wid, 'test', 'https://example.invalid', now() + interval '1 year')
        """,
            wid=wid,
            tid=ctx.tenant_id,
        )
        with pytest.raises(ResourceConflictError):
            repo.delete_workflow(ctx, wid, expected_updated_at=revision)
        db.execute(ctx, "UPDATE workflow.webhook_outbox SET status='retrying' WHERE workflow_id=:wid", wid=wid)
        with pytest.raises(ResourceConflictError):
            repo.delete_workflow(ctx, wid, expected_updated_at=revision)
        db.execute(ctx, "UPDATE workflow.webhook_outbox SET status='dead' WHERE workflow_id=:wid", wid=wid)
        with pytest.raises(ResourceConflictError, match="回调"):
            repo.delete_workflow(ctx, wid, expected_updated_at=revision)
        assert db.scalar(ctx, "SELECT status FROM workflow.webhook_outbox WHERE workflow_id=:wid", wid=wid) == "dead"
        db.execute(ctx, "UPDATE workflow.webhook_outbox SET status='delivered' WHERE workflow_id=:wid", wid=wid)

        db.execute(
            ctx,
            """
            INSERT INTO workflow.resource_claims
                (claim_id, tenant_id, environment, resource_type, resource_key, owner_workflow_id,
                 owner_run_id, owner_node_id, owner_principal_id)
            VALUES (:wid, :tid, 'test', 'test', :wid, :wid, :wid, 'a', :pid)
        """,
            wid=wid,
            tid=ctx.tenant_id,
            pid=ctx.principal_id,
        )
        with pytest.raises(ResourceConflictError):
            repo.delete_workflow(ctx, wid, expected_updated_at=revision)
        assert (
            db.scalar(ctx, "SELECT status FROM workflow.webhook_outbox WHERE workflow_id=:wid", wid=wid) == "delivered"
        )
        db.execute(ctx, "UPDATE workflow.resource_claims SET status='released' WHERE owner_workflow_id=:wid", wid=wid)
        repo.delete_workflow(ctx, wid, expected_updated_at=revision)
        assert db.scalar(ctx, "SELECT count(*) FROM workflow.webhook_outbox WHERE workflow_id=:wid", wid=wid) == 0
        assert (
            db.scalar(ctx, "SELECT count(*) FROM workflow.resource_claims WHERE owner_workflow_id=:wid", wid=wid) == 0
        )


def test_revoking_a_project_link_allows_deletion():
    with workspace() as (client, db, ctx, ws):
        repo = PostgresWorkflowRepository(db)
        wid = create_workflow(client, db, ctx, ws, 0)
        revision = repo.get_workflow(ctx, wid).updated_at
        project = client.post("/api/v1/projects", json={"workspace_id": ws, "name": "Target"}).raise_for_status().json()
        db.execute(
            ctx,
            """
            INSERT INTO governance.resource_links
                (link_id, tenant_id, resource_type, resource_id, target_project_id, created_by)
            VALUES (:wid, :tid, 'workflow', :wid, :project, :pid)
        """,
            wid=wid,
            tid=ctx.tenant_id,
            project=project["project_id"],
            pid=ctx.principal_id,
        )
        with pytest.raises(ResourceConflictError):
            repo.delete_workflow(ctx, wid, expected_updated_at=revision)
        db.execute(ctx, "UPDATE governance.resource_links SET revoked_at=now() WHERE link_id=:wid", wid=wid)
        repo.delete_workflow(ctx, wid, expected_updated_at=revision)
        assert repo.get_workflow(ctx, wid) is None


def test_a_foreign_key_conflict_preserves_both_workflows_and_their_run_history():
    with workspace() as (client, db, ctx, ws):
        repo = PostgresWorkflowRepository(db)
        wid = create_workflow(client, db, ctx, ws, 1)
        other = create_workflow(client, db, ctx, ws, 1)
        version = client.app.state.container.workflow_service.publish_workflow(ctx, wid)
        db.execute(
            ctx,
            """
            UPDATE workflow.runs SET status='COMPLETED', version_id=:vid WHERE workflow_id IN (:wid, :other)
        """,
            vid=version.version_id,
            wid=wid,
            other=other,
        )
        revision = repo.get_workflow(ctx, wid).updated_at
        with pytest.raises(ResourceConflictError):
            repo.delete_workflow(ctx, wid, expected_updated_at=revision)
        assert repo.get_run(ctx, wid + "-1").version_id == version.version_id
        assert repo.get_run(ctx, other + "-1").version_id == version.version_id
