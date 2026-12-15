"""Benchmark the HTTP workflow start path before a worker picks up a run.

Use an isolated test stack. The dispatcher records handoffs without invoking a model.
"""

import itertools
import statistics
import time

from sqlalchemy import event

from tests.integration.test_workspace_lists import workspace


def measure(client, db, ctx, workspace_id, count):
    nodes = [{"id": "source", "type": "input"}]
    nodes.extend({"id": f"n{i}", "type": "llm", "instruction": "摘要"} for i in range(count - 2))
    nodes.append({"id": "out", "type": "output", "instruction": "完成"})
    edges = [{"source": a["id"], "target": b["id"]} for a, b in itertools.pairwise(nodes)]
    dsl = {"name": "启动测试", "budget": {"max_steps": count}, "nodes": nodes, "edges": edges}
    wf = client.post("/api/v1/workflows", json={"workspace_id": workspace_id, "dsl": dsl}).raise_for_status().json()
    service = client.app.state.container.workflow_service
    path = f"/api/v1/workflows/{wf['workflow_id']}"
    published = client.post(path + "/publish")
    assert published.status_code == 201, published.text
    samples = []
    dispatched = []
    service._dispatch_workflow = dispatched.append
    queries = 0

    def counted(*_):
        nonlocal queries
        queries += 1

    for _ in range(8):
        queries = 0
        event.listen(db.engine, "before_cursor_execute", counted)
        try:
            started = time.perf_counter()
            response = client.post(path + "/runs", json={"trigger_type": "manual"}).raise_for_status()
            samples.append((time.perf_counter() - started) * 1000)
        finally:
            event.remove(db.engine, "before_cursor_execute", counted)
        body = response.json()
        assert body["status"] == "PENDING"
        assert dispatched[-1]["workflow_run_id"] == body["workflow_run_id"]
        assert len(body["nodes"]) == count and all(n["status"] == "PENDING" for n in body["nodes"])
        service.cancel_run(ctx, body["workflow_run_id"])
    print(f"nodes={count} queries={queries} median_ms={statistics.median(samples[1:]):.3f}")


if __name__ == "__main__":
    with workspace() as args:
        for size in (2, 20, 50):
            measure(*args, size)
