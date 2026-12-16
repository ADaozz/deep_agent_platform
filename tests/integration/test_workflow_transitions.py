"""Final-state checks for work delivered in parallel, twice, or after a cancellation."""

from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise
from threading import Event

import pytest
from sqlalchemy import event

from packages.platform_core.domain.conversations import RunConflictError
from tests.integration.test_workspace_lists import workspace

pytestmark = pytest.mark.integration


def start(client, ctx, ws, nodes, *, edges=None, **config):
    if edges is None:
        edges = [{"source": a["id"], "target": b["id"]} for a, b in pairwise(nodes)]
    dsl = {"name": "状态变更", "nodes": nodes, "edges": edges, "budget": {"max_steps": len(nodes)}, **config}
    service = client.app.state.container.workflow_service
    wf, report = service.create_workflow(ctx, workspace_id=ws, dsl=dsl)
    assert report.valid, report
    dispatched = []
    service._dispatch_workflow = dispatched.append
    run = service.start_run(ctx, wf.workflow_id, trigger_type="test")
    return service, run.workflow_run_id, dispatched


def test_terminal_runs_cannot_be_resurrected_by_a_late_activity_or_resume():
    with workspace() as (client, _, ctx, ws):
        svc, rid, dispatched = start(client, ctx, ws, [{"id": "a", "type": "input"}])
        svc.cancel_run(ctx, rid)
        assert svc.fail_run(ctx, rid, "late").status == "CANCELLED"
        assert svc.cancel_run(ctx, rid).status == "CANCELLED"
        assert client.post(f"/api/v1/workflow-runs/{rid}/resume", json={}).status_code == 409
        assert svc.execute_workflow_run(ctx, rid).status == "CANCELLED"
        assert len(dispatched) == 1

        svc, rid, _ = start(client, ctx, ws, [{"id": "a", "type": "input"}])
        svc.fail_run(ctx, rid, "worker lost")
        assert svc.plan_next_wave(ctx, rid)["action"] == "stop"
        assert svc.execute_single_node(ctx, rid, "a")["status"] == "FAILED"
        assert svc.get_run(ctx, rid).status == "FAILED"


def test_cancel_uses_bounded_statements_and_rolls_back_parent_and_nodes_together():
    with workspace() as (client, db, ctx, ws):
        nodes = [{"id": f"n{i}", "type": "parallel" if i else "input"} for i in range(50)]
        svc, rid, _ = start(client, ctx, ws, nodes)

        def stop_at_parent(_conn, _cursor, sql, *_):
            if "update workflow.runs" in sql.lower():
                raise RuntimeError("interrupt transition")

        event.listen(db.engine, "before_cursor_execute", stop_at_parent)
        try:
            with pytest.raises(RuntimeError, match="interrupt transition"):
                svc.cancel_run(ctx, rid)
        finally:
            event.remove(db.engine, "before_cursor_execute", stop_at_parent)
        run, rows = svc.get_run_detail(ctx, rid)
        assert run.status == "PENDING" and {r.status for r in rows} == {"PENDING"}
        queries = []

        def record(_conn, _cursor, sql, *_):
            queries.append(sql)

        event.listen(db.engine, "before_cursor_execute", record)
        try:
            assert svc.cancel_run(ctx, rid).status == "CANCELLED"
        finally:
            event.remove(db.engine, "before_cursor_execute", record)
        assert len(queries) < 15
        run, rows = svc.get_run_detail(ctx, rid)
        assert len(rows) == 50 and all(r.status == run.status == "CANCELLED" for r in rows)


def test_cancel_once_reconciles_blockers_and_activity_before_and_after_start():
    from unittest.mock import Mock

    with workspace() as (client, _, ctx, ws):
        svc, rid, _ = start(client, ctx, ws, [{"id": "a", "type": "input"}])
        notifier = Mock()
        svc.set_attention_notifier(notifier)
        svc.cancel_run(ctx, rid)
        svc.cancel_run(ctx, rid)
        notifier.notify_activity_changed.assert_called_once_with(ctx)
        notifier.notify_blocking_change.assert_called_once_with(ctx, broadcast_tenant=True)

        svc, rid, _ = start(client, ctx, ws, [{"id": "a", "type": "input"}])
        svc.plan_next_wave(ctx, rid, advance_controls=False)
        notifier.reset_mock()
        svc.cancel_run(ctx, rid)
        notifier.notify_activity_changed.assert_called_once_with(ctx)
        notifier.notify_blocking_change.assert_called_once_with(ctx, broadcast_tenant=True)


def test_duplicate_delivery_during_a_blocked_node_and_cancel_while_its_body_runs(monkeypatch):
    with workspace() as (client, _, ctx, ws):
        svc, rid, _ = start(client, ctx, ws, [{"id": "a", "type": "input", "state_updates": {"count": 1}}],
                            state_schema={"count": {"type": "number", "default": 0}})
        assert svc.plan_next_wave(ctx, rid)["ready_nodes"] == ["a"]
        entered, release = Event(), Event()
        calls = []

        def block(*_args, **_kwargs):
            calls.append("body")
            entered.set()
            if len(calls) == 1:
                assert release.wait(timeout=8)
            return "done", {}, [], None, None, False

        monkeypatch.setattr(svc, "_run_node_body", block)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(svc.execute_single_node, ctx, rid, "a")
            try:
                assert entered.wait(timeout=5)
                again = pool.submit(svc.execute_single_node, ctx, rid, "a").result(timeout=3)
                assert calls == ["body"]
                assert again["status"] == "RUNNING"
                assert svc.plan_next_wave(ctx, rid)["action"] == "wait"
                assert svc.get_run(ctx, rid).status == "RUNNING"
                assert svc.cancel_run(ctx, rid).status == "CANCELLED"
            finally:
                release.set()
            assert first.result(timeout=5)["status"] == "CANCELLED"
        run, [node] = svc.get_run_detail(ctx, rid)
        assert run.status == node.status == "CANCELLED"
        assert node.output_text == "" and not run.outputs and node.attempt == 1


def test_blocked_skip_and_parallel_review_rejection_leave_no_waiting_or_runnable_nodes():
    with workspace() as (client, _, ctx, ws):
        nodes = [{"id": "a", "type": "input"}, {"id": "b", "type": "human_review", "review_prompt": "签收"},
                 {"id": "c", "type": "human_review", "review_prompt": "确认"}, {"id": "d", "type": "merge"}]
        edges = [{"source": f, "target": t} for f, t in ("ab", "ac", "bd", "cd")]
        service = client.app.state.container.workflow_service
        dsl = {"name": "并行审核", "nodes": nodes, "edges": edges}
        wf, report = service.create_workflow(ctx, workspace_id=ws, dsl=dsl)
        assert report.valid
        service.publish_workflow(ctx, wf.workflow_id)
        run = service.start_run(ctx, wf.workflow_id, trigger_type="manual", execute_inline=True)
        assert run.status == "WAITING_APPROVAL"
        path = f"/api/v1/workflow-runs/{run.workflow_run_id}/nodes/"
        for action in ("skip", "other"):
            result = client.post(path + "b/respond", json={"action": action, "execute_inline": True})
            assert result.status_code in {409, 422}
        rejected = client.post(path + "b/respond", json={"approved": False}).raise_for_status().json()
        assert rejected["status"] == "CANCELLED"
        assert client.post(path + "c/respond", json={"approved": True}).status_code == 409
        run, items = service.get_run_detail(ctx, run.workflow_run_id)
        assert run.status == "CANCELLED"
        assert [n.status for n in items if n.node_id != "a"] == ["CANCELLED"] * 3
        assert not any(n.pending_interaction for n in items)


def test_retry_starts_a_new_generation_and_discards_old_worker_failures():
    with workspace() as (client, _, ctx, ws):
        svc, rid, dispatched = start(client, ctx, ws, [{"id": "a", "type": "input"}])
        svc.fail_run(ctx, rid, "worker interrupted")
        old = svc.get_run(ctx, rid).fencing_token
        resumed = svc.resume_run(ctx, rid)
        assert resumed.fencing_token > old
        assert int(dispatched[-1]["fencing_token"]) == resumed.fencing_token
        svc.fail_run(ctx, rid, "old failure", fencing_token=old)
        assert svc.plan_next_wave(ctx, rid, fencing_token=old)["action"] == "stop"
        assert svc.get_run(ctx, rid).status == "RUNNING"
        with pytest.raises(RunConflictError):
            svc.resume_run(ctx, rid)
        assert svc.execute_workflow_run(ctx, rid).status == "COMPLETED"
        assert len(dispatched) == 2


def test_parallel_node_completion_preserves_every_state_append():
    with workspace() as (client, _, ctx, ws):
        branches = [f"child{i}" for i in range(4)]
        nodes = [{"id": "entry", "type": "input"}]
        nodes.extend({"id": name, "type": "parallel", "state_updates": {"seen": name}} for name in branches)
        svc, rid, _ = start(client, ctx, ws, nodes, edges=[{"source": "entry", "target": n} for n in branches],
                            state_schema={"seen": {"type": "list", "default": [], "reducer": "append"}})
        assert svc.plan_next_wave(ctx, rid)["ready_nodes"] == ["entry"]
        svc.execute_single_node(ctx, rid, "entry")
        assert set(svc.plan_next_wave(ctx, rid)["ready_nodes"]) == set(branches)
        with ThreadPoolExecutor(max_workers=len(branches)) as pool:
            finished = list(pool.map(lambda n: svc.execute_single_node(ctx, rid, n), branches))
        assert {item["status"] for item in finished} == {"COMPLETED"}
        assert svc.plan_next_wave(ctx, rid)["action"] == "complete"
        stored = svc.get_run(ctx, rid)
        assert sorted(stored.outputs["state"]["seen"]) == branches
        assert svc.plan_next_wave(ctx, rid)["action"] == "complete"
        assert svc.get_run(ctx, rid) == stored


def test_execution_uses_loop_edges_from_snapshot_even_when_draft_was_replaced():
    with workspace() as (client, _, ctx, ws):
        nodes = [{"id": "a", "type": "input"}, {"id": "b", "type": "parallel"}]
        edges = [{"source": "a", "target": "b"},
                 {"id": "repeat", "source": "b", "target": "a", "edge_kind": "loop_back", "max_iterations": 3}]
        svc, rid, _ = start(client, ctx, ws, nodes, edges=edges)
        wid = svc.get_run(ctx, rid).workflow_id
        svc.update_draft(ctx, wid, {"name": "新草稿", "nodes": nodes, "edges": edges[:1]})
        client.app.state.container.policy_service.update_org_policy(ctx, max_workflow_loop_iterations=1)
        completed = svc.execute_workflow_run(ctx, rid)
        assert completed.status == "COMPLETED"
        assert completed.outputs["loop_counts"] == {"repeat": 1}
