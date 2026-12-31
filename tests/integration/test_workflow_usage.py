"""The workflow list describes published content and observed external runs."""

from datetime import datetime

import pytest
from sqlalchemy import text

from tests.integration.test_workspace_lists import create_workflow, workspace

pytestmark = pytest.mark.integration


def summary(client):
    row, = client.get("/api/v1/workflows").raise_for_status().json()
    return row


def test_template_import_returns_validation_and_list_links_to_the_external_approval(monkeypatch):
    with workspace() as (client, _, ctx, ws):
        response = client.post("/api/v1/workflows/from-template", json={
            "workspace_id": ws, "template_id": "tpl_sequential_approval", "name": "Approval",
        })
        assert response.status_code == 201, response.text
        created = response.json()
        assert created["validation"]["valid"]
        row = summary(client)
        assert (row["workflow_id"], row["name"], row["publication_state"]) == (created["workflow_id"], "Approval", "draft")
        svc = client.app.state.container.workflow_service
        monkeypatch.setattr(svc, "_dispatch_workflow", None)
        wid = row["workflow_id"]
        version = client.post(f"/api/v1/workflows/{wid}/publish").raise_for_status().json()
        app = svc.create_application(ctx, wid, name="OA")
        deployment = svc.create_deployment(ctx, wid, version_id=version["version_id"], environment="prod",
                                           application_ids=[app.application_id])
        _, key = svc.create_api_key(ctx, wid, name="OA", deployment_id=deployment.deployment_id,
                                    application_id=app.application_id, scopes=["invoke"])
        run = client.post(version["endpoint_path"], headers={"X-Workflow-Api-Key": key},
                          json={"title": "申请立项", "reason": "内部申请事由"}).raise_for_status().json()
        row = summary(client)
        usage, = row["external_usage"]
        assert (usage["application_name"], usage["version_ref"], usage["waiting_count"]) == ("OA", version["version_ref"], 1)
        assert usage["active_run_id"] == run["run_id"]
        editor = client.get(f"/api/v1/workflows/{wid}").raise_for_status().json()
        assert editor["published_version_num"] == 1 and editor["external_usage"] == row["external_usage"]
        detail = client.get(f"/api/v1/workflow-runs/{usage['active_run_id']}").raise_for_status().json()
        assert detail["status"] == "WAITING_APPROVAL"
        assert "内部申请事由" not in str(row)


def test_publication_follows_the_current_version_and_ignores_publish_metadata():
    with workspace() as (client, db, ctx, ws):
        wid = create_workflow(client, db, ctx, ws, 1)
        path = f"/api/v1/workflows/{wid}"
        draft = summary(client)
        assert draft["publication_state"] == "draft"
        assert draft["published_version_num"] is None and draft["external_usage"] == []
        v1 = client.post(path + "/publish").raise_for_status().json()
        dsl = v1["dsl"]
        dsl["metadata"]["pinned_skill_versions"] = {"review": "1"}
        client.put(path + "/draft", json={"dsl": dsl}).raise_for_status()
        assert summary(client)["publication_state"] == "published"
        dsl["description"] = "revision"
        client.put(path + "/draft", json={"dsl": dsl}).raise_for_status()
        assert summary(client)["publication_state"] == "changed"
        client.post(path + "/publish").raise_for_status()
        with db.tenant_transaction(ctx) as conn:
            conn.execute(text("UPDATE workflow.workflows SET published_version_id=:vid WHERE workflow_id=:wid"),
                         {"vid": v1["version_id"], "wid": wid})
        row = summary(client)
        assert (row["published_version_num"], row["latest_version_num"], row["publication_state"]) == (1, 2, "changed")
        editor = client.get(path).raise_for_status().json()
        assert editor["published_version_num"] == 1 and editor["publication_state"] == "changed"


def test_usage_separates_application_environment_and_pinned_version_and_preserves_active_runs():
    with workspace() as (client, db, ctx, ws), workspace() as (reader, _, member, _):
        svc = client.app.state.container.workflow_service
        dsl = {"name": "Approval", "nodes": [{"id": "a", "type": "input"}, {"id": "b", "type": "output"}],
               "edges": [{"source": "a", "target": "b"}]}
        wf, _ = svc.create_workflow(ctx, workspace_id=ws, visibility="tenant", dsl=dsl)
        wid = wf.workflow_id
        oa, erp = [svc.create_application(ctx, wid, name=name).application_id for name in ("OA", "ERP")]
        svc.create_application(ctx, wid, name="Unused")
        v1, v2 = [client.post(f"/api/v1/workflows/{wid}/publish").raise_for_status().json() for _ in range(2)]
        with db.tenant_transaction(ctx) as conn:
            conn.execute(text("""
                INSERT INTO workflow.runs (workflow_run_id, tenant_id, workflow_id, workspace_id, principal_id,
                    version_id, application_id, environment, trigger_type, status, dsl_snapshot, created_at)
                VALUES (:wid || '-' || :n, :tid, :wid, :ws, :pid, :vid, :app, :env, :trigger, :status, '{}',
                        now() + :n * interval '1 second')
            """), [
                {"wid": wid, "tid": ctx.tenant_id, "ws": ws, "pid": ctx.principal_id, "n": n,
                 "vid": version["version_id"], "app": app, "env": env, "trigger": trigger, "status": status}
                for n, (version, app, env, trigger, status) in enumerate([
                    (v1, oa, "prod", "api", "WAITING_APPROVAL"),
                    (v1, oa, "prod", "api", "RUNNING"),
                    (v1, oa, "prod", "api", "COMPLETED"),
                    (v2, oa, "prod", "api", "FAILED"),
                    (v1, oa, "test", "api", "RUNNING"),
                    (v1, erp, "prod", "api", "READY"),
                    (v1, None, "legacy", "api", "COMPLETED"),
                    (v1, oa, "prod", "manual", "RUNNING"),
                ])
            ])
        row = summary(client)
        assert row["active_run_count"] == 5 and row["waiting_human_count"] == 1
        usage = row["external_usage"]
        assert len(usage) == 5
        assert [u["latest_run_id"] for u in usage] == [f"{wid}-{n}" for n in (5, 4, 2, 6, 3)]
        assert {(u["application_name"], u["version_num"], u["environment"]) for u in usage} == {
            ("OA", 1, "prod"), ("OA", 2, "prod"), ("OA", 1, "test"), ("ERP", 1, "prod"), (None, 1, "legacy"),
        }
        first = next(u for u in usage if u["latest_run_id"] == wid + "-2")
        assert datetime.fromisoformat(first.pop("latest_at")).tzinfo is not None
        assert first == {
            "application_id": oa, "application_name": "OA", "environment": "prod",
            "version_id": v1["version_id"], "version_num": 1, "version_ref": v1["version_ref"],
            "run_count": 3, "active_count": 2, "waiting_count": 1, "latest_status": "COMPLETED",
            "latest_run_id": wid + "-2", "active_run_id": wid + "-0",
        }
        assert all(u["active_run_id"] is None for u in usage if u["active_count"] == 0)
        assert reader.get("/api/v1/workflows").raise_for_status().json() == []
        client.post("/api/v1/tenants/members", json={"principal_id": member.principal_id, "role": "member"}).raise_for_status()
        reader.headers["X-Tenant-Id"] = ctx.tenant_id
        create_workflow(client, db, ctx, ws, 1)
        shared = summary(reader)
        assert shared["workflow_id"] == wid and not shared["can_edit"]
        assert len(shared["external_usage"]) == 5
        assert all(u["application_name"] is None for u in shared["external_usage"])
        editor = reader.get(f"/api/v1/workflows/{wid}").raise_for_status().json()
        assert editor["external_usage"] == shared["external_usage"]
