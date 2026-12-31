import pytest
from sqlalchemy import text

from tests.integration.test_workspace_lists import create_workflow, workspace

pytestmark = pytest.mark.integration


def _audit(db, ctx, wid):
    with db.tenant_transaction(ctx) as conn:
        return conn.execute(
            text("""
            SELECT principal_id, outcome FROM audit.audit_events
            WHERE action='workflow.delete' AND resource_id=:wid ORDER BY created_at
        """),
            {"wid": wid},
        ).all()


def test_delete_confirms_the_exact_revision_and_removes_even_an_archived_workflow():
    with workspace() as (client, db, ctx, ws):
        wid = create_workflow(client, db, ctx, ws, 0)
        path = f"/api/v1/workflows/{wid}"
        original = client.get(path).raise_for_status().json()
        assert client.delete(path).status_code == 422
        assert client.delete(path, params={"expected_updated_at": "2026-01-02T03:04:05"}).status_code == 422
        assert original["can_delete"]
        client.post(path + "/archive", json={"archived": True}).raise_for_status()
        (archived,) = client.get("/api/v1/workflows?include_archived=true").raise_for_status().json()
        assert archived["can_delete"] and archived["archived"]
        stale = client.delete(path, params={"expected_updated_at": original["updated_at"]})
        assert stale.status_code == 409
        assert client.get(path).raise_for_status().json()["archived"]
        params = {"expected_updated_at": archived["updated_at"]}
        response = client.delete(path, params=params)
        assert response.status_code == 204 and not response.content
        assert client.get(path).status_code == 404
        assert client.get("/api/v1/workflows?include_archived=true").raise_for_status().json() == []
        assert client.delete(path, params=params).status_code == 404
        assert _audit(db, ctx, wid).count((ctx.principal_id, "allow")) == 1


def test_delete_requires_current_project_admin_rights_even_when_the_user_can_edit():
    with workspace() as (owner, db, ctx, ws), workspace() as (other, _, user, _):
        project = owner.post("/api/v1/projects", json={"name": "采购", "workspace_id": ws}).raise_for_status().json()
        pid = project["project_id"]
        wf = (
            owner.post(
                "/api/v1/workflows",
                json={
                    "visibility": "project",
                    "workspace_id": ws,
                    "project_id": pid,
                    "dsl": {
                        "name": "项目流程",
                        "nodes": [{"id": "a", "type": "input"}, {"id": "b", "type": "output"}],
                        "edges": [{"source": "a", "target": "b"}],
                    },
                },
            )
            .raise_for_status()
            .json()
        )
        wid = wf["workflow_id"]
        path = f"/api/v1/workflows/{wid}"
        params = {"expected_updated_at": wf["updated_at"]}
        assert other.delete(path, params=params).status_code == 404
        owner.post(
            "/api/v1/tenants/members", json={"principal_id": user.principal_id, "role": "member"}
        ).raise_for_status()
        other.headers["X-Tenant-Id"] = ctx.tenant_id
        members = f"/api/v1/projects/{pid}/members"
        owner.post(members, json={"principal_id": user.principal_id, "role": "project_admin"}).raise_for_status()
        assert other.get(path).raise_for_status().json()["can_delete"]
        owner.patch(f"{members}/{user.principal_id}", json={"role": "editor"}).raise_for_status()
        (row,) = other.get("/api/v1/workflows").raise_for_status().json()
        assert row["can_edit"] and not row["can_delete"]
        assert not other.get(path).raise_for_status().json()["can_delete"]
        assert other.delete(path, params=params).status_code == 403
        assert (user.principal_id, "deny") in _audit(db, ctx, wid)
        assert owner.delete(path, params=params).status_code == 204


def test_delete_protects_a_different_members_private_dependency_without_disclosing_it():
    with workspace() as (owner, _, ctx, ws), workspace() as (other, _, user, _):
        membership = (
            owner.post(
                "/api/v1/tenants/members",
                json={
                    "principal_id": user.principal_id,
                    "role": "member",
                },
            )
            .raise_for_status()
            .json()
        )
        other.headers["X-Tenant-Id"] = ctx.tenant_id
        start = {"id": "a", "type": "input"}
        end = {"id": "b", "type": "output"}
        shared = (
            owner.post(
                "/api/v1/workflows",
                json={
                    "workspace_id": ws,
                    "visibility": "tenant",
                    "dsl": {"name": "组织审批", "nodes": [start, end], "edges": [{"source": "a", "target": "b"}]},
                },
            )
            .raise_for_status()
            .json()
        )
        path = f"/api/v1/workflows/{shared['workflow_id']}"
        owner.post(path + "/publish").raise_for_status()
        private = (
            other.post(
                "/api/v1/workflows",
                json={
                    "workspace_id": membership["personal_workspace_id"],
                    "dsl": {
                        "name": "私人父流程",
                        "nodes": [
                            start,
                            {"id": "c", "type": "subworkflow", "subworkflow_id": shared["workflow_id"]},
                            end,
                        ],
                        "edges": [{"source": "a", "target": "c"}, {"source": "c", "target": "b"}],
                    },
                },
            )
            .raise_for_status()
            .json()
        )
        private_path = f"/api/v1/workflows/{private['workflow_id']}"
        assert owner.get(private_path).status_code == 404
        params = {"expected_updated_at": owner.get(path).raise_for_status().json()["updated_at"]}
        for published in (False, True):
            if published:
                other.post(private_path + "/publish").raise_for_status()
            blocked = owner.delete(path, params=params)
            assert blocked.status_code == 409
            assert private["workflow_id"] not in blocked.text and private["name"] not in blocked.text
        assert other.get(private_path).status_code == 200


def test_delete_preserves_a_waiting_approval_and_its_external_entry(monkeypatch):
    with workspace() as (client, db, ctx, ws):
        svc = client.app.state.container.workflow_service
        monkeypatch.setattr(svc, "_dispatch_workflow", None)
        workflow = (
            client.post(
                "/api/v1/workflows/from-template",
                json={
                    "workspace_id": ws,
                    "template_id": "tpl_sequential_approval",
                    "name": "采购审批",
                },
            )
            .raise_for_status()
            .json()
        )
        wid = workflow["workflow_id"]
        path = f"/api/v1/workflows/{wid}"
        version = client.post(path + "/publish").raise_for_status().json()
        app = svc.create_application(ctx, wid, name="OA")
        deployment = svc.create_deployment(
            ctx, wid, version_id=version["version_id"], environment="prod", application_ids=[app.application_id]
        )
        key, secret = svc.create_api_key(
            ctx,
            wid,
            name="OA",
            deployment_id=deployment.deployment_id,
            application_id=app.application_id,
            scopes=["invoke"],
        )

        def delete():
            detail = client.get(path).raise_for_status().json()
            return client.delete(path, params={"expected_updated_at": detail["updated_at"]})

        assert delete().status_code == 409
        run = (
            client.post(
                version["endpoint_path"],
                headers={"X-Workflow-Api-Key": secret},
                json={"title": "采购显示器", "reason": "隔离验证"},
            )
            .raise_for_status()
            .json()
        )
        svc.revoke_api_key(ctx, wid, key.api_key_id)
        assert delete().status_code == 409
        detail = client.get(f"/api/v1/workflow-runs/{run['run_id']}").raise_for_status().json()
        assert detail["status"] == "WAITING_APPROVAL"
        assert all(outcome != "allow" for _, outcome in _audit(db, ctx, wid))
