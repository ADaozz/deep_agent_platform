"""Workflow visibility, atomic initial state and competition between schedulers."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

import pytest
from sqlalchemy import event, text

from packages.platform_core.domain.conversations import RunConflictError
from tests.integration.test_workspace_lists import create_workflow, workspace

pytestmark = pytest.mark.integration


def test_private_workflow_children_follow_parent_visibility():
    with workspace() as (owner, db, ctx, ws), workspace() as (other, _, other_ctx, _):
        owner.post("/api/v1/tenants/members", json={"principal_id": other_ctx.principal_id, "role": "org_admin"}).raise_for_status()
        other.headers["X-Tenant-Id"] = ctx.tenant_id
        wid = create_workflow(owner, db, ctx, ws, 1)
        schedule = owner.post(f"/api/v1/workflows/{wid}/schedules", json={"cron_expr": "0 9 * * *"}).raise_for_status().json()
        sid = schedule["schedule_id"]
        url = f"/api/v1/workflow-runs/{wid}-1"
        assert owner.get(url).status_code == 200
        assert other.get(f"/api/v1/workflows/{wid}").status_code == 404
        assert other.get(url).status_code == 404
        assert other.get("/api/v1/workflow-schedules").raise_for_status().json() == []
        assert other.get(f"/api/v1/workflow-schedules?workflow_id={wid}").status_code == 404
        assert other.patch(f"/api/v1/workflow-schedules/{sid}", json={"status": "paused"}).status_code == 404
        assert other.post(f"{url}/cancel").status_code == 404
        assert other.post(f"{url}/resume", json={"execute_inline": True}).status_code == 404
        assert owner.get(url).json()["status"] == "WAITING_INPUT"


def test_invalid_schedule_never_publishes_a_draft_and_cancel_cannot_be_undone():
    with workspace() as (client, db, ctx, ws):
        wid = create_workflow(client, db, ctx, ws, 0)
        path = f"/api/v1/workflows/{wid}"
        for invalid in ({"cron_expr": "bad"}, {"cron_expr": "0 0 * * *", "schedule_type": "unknown"},
                        {"cron_expr": "0 0 * * *", "timezone": "Does/NotExist"}):
            assert client.post(path + "/schedules", json=invalid).status_code in {400, 422}
            assert not client.get(path).raise_for_status().json()["published_version_id"]
        schedule = client.post(path + "/schedules", json={"cron_expr": "0 9 * * *"}).raise_for_status().json()
        url = "/api/v1/workflow-schedules/" + schedule["schedule_id"]
        assert client.patch(url, json={"status": "cancelled"}).raise_for_status().json()["next_run_at"] is None
        assert client.patch(url, json={"status": "active"}).status_code == 409


def test_start_creates_the_snapshot_and_all_nodes_or_neither(monkeypatch):
    with workspace() as (client, db, ctx, ws):
        svc = client.app.state.container.workflow_service
        wid = create_workflow(client, db, ctx, ws, 0)
        dispatched = []
        monkeypatch.setattr(svc, "_dispatch_workflow", dispatched.append)

        def reject_nodes(_conn, _cursor, statement, *_):
            if "insert into workflow.node_runs" in statement.lower():
                raise RuntimeError("node initialization interrupted")

        event.listen(db.engine, "before_cursor_execute", reject_nodes)
        try:
            with pytest.raises(RuntimeError, match="node initialization interrupted"):
                svc.start_run(ctx, wid, trigger_type="test")
        finally:
            event.remove(db.engine, "before_cursor_execute", reject_nodes)
        assert dispatched == []
        assert svc.list_runs(ctx, wid) == []


def test_two_schedulers_observing_the_same_occurrence_dispatch_once(monkeypatch):
    with workspace() as (client, db, ctx, ws):
        svc = client.app.state.container.workflow_service
        wid = create_workflow(client, db, ctx, ws, 0)
        now = datetime.now(UTC)
        plan = svc.create_schedule(ctx, wid, name="once", schedule_type="once", run_at=now - timedelta(minutes=1))
        ready = Barrier(2, timeout=10)
        dispatched = []

        def same_snapshot(*_args, **_kwargs):
            ready.wait()
            return [plan]

        monkeypatch.setattr(svc._repo, "list_due_schedules", same_snapshot)
        monkeypatch.setattr(svc, "_dispatch_workflow", dispatched.append)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: svc.tick_due_schedules(now=now), range(2)))
        runs = svc.list_runs(ctx, wid)
        assert len(runs) == len(dispatched) == sum(map(len, results)) == 1
        rid = runs[0].workflow_run_id
        assert dispatched[0]["workflow_run_id"] == rid
        assert len(svc.get_run_detail(ctx, rid)[1]) == 2
        with db.tenant_transaction(ctx) as conn:
            state = conn.execute(text("SELECT status,next_run_at,last_run_id FROM workflow.schedules WHERE schedule_id=:id"),
                                 {"id": plan.schedule_id}).one()
        assert state == ("paused", None, rid)


def test_delete_schedule_removes_it_from_active_views_without_removing_history():
    with workspace() as (client, db, ctx, ws):
        wid = create_workflow(client, db, ctx, ws, 0)
        path = f"/api/v1/workflows/{wid}"
        plan = client.post(path + "/schedules", json={"cron_expr": "30 9 * * *"}).raise_for_status().json()
        url = f"/api/v1/workflow-schedules/{plan['schedule_id']}"
        for _ in range(2):
            result = client.delete(url)
            assert result.status_code == 204 and result.content == b""
        assert client.get(path).json()["schedules"] == []
        assert client.get("/api/v1/workflow-schedules").json() == []
        row, = client.get("/api/v1/workflows").json()
        assert row["schedule_status"] == "none" and row["next_run_at"] is None
        with db.tenant_transaction(ctx) as conn:
            status = conn.execute(text("SELECT status FROM workflow.schedules WHERE workflow_id=:wid"), {"wid": wid}).scalar_one()
        assert status == "cancelled"
        assert client.patch(url, json={"name": "stale editor"}).status_code == 409
        # A stale editor that read the active schedule before DELETE cannot revive it.
        repo = client.app.state.container.workflow_service._repo
        with pytest.raises(RunConflictError):
            repo.update_schedule(ctx, plan["schedule_id"], status="active")
        assert repo.get_schedule(ctx, plan["schedule_id"]).status == "cancelled"
