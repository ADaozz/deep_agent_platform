"""Time workflow cancellation and local execution on an isolated stack without invoking a model."""

import argparse
import itertools
from statistics import median
from time import perf_counter

from sqlalchemy import event

from tests.integration.test_workspace_lists import workspace


def measure(client, db, ctx, ws, size, repeats):
    nodes = [{"id": "entry", "type": "input"}]
    nodes.extend({"id": f"step{i}", "type": "parallel"} for i in range(1, size))
    edges = [{"source": a["id"], "target": b["id"]} for a, b in itertools.pairwise(nodes)]
    dsl = {"name": "状态写入", "nodes": nodes, "edges": edges, "budget": {"max_steps": size}}
    service = client.app.state.container.workflow_service
    service._dispatch_workflow = lambda _: None
    wf, report = service.create_workflow(ctx, workspace_id=ws, dsl=dsl)
    assert report.valid, report
    queries = 0

    def count(*_):
        nonlocal queries
        queries += 1

    for action in ("cancel", "inline"):
        samples = []
        operate = service.cancel_run if action == "cancel" else service.execute_workflow_run
        expected = "CANCELLED" if action == "cancel" else "COMPLETED"
        for _ in range(repeats + 1):
            rid = service.start_run(ctx, wf.workflow_id, trigger_type="test").workflow_run_id
            queries = 0
            event.listen(db.engine, "before_cursor_execute", count)
            try:
                started = perf_counter()
                result = operate(ctx, rid)
                samples.append((perf_counter() - started) * 1000)
            finally:
                event.remove(db.engine, "before_cursor_execute", count)
            stored, records = service.get_run_detail(ctx, rid)
            assert stored.status == result.status == expected and len(records) == size
            assert all(n.status == expected and n.attempt == int(action == "inline") for n in records)
            if action == "inline":
                assert set(stored.outputs["nodes"]) == {n["id"] for n in nodes}
        print(f"{action} nodes={size} queries={queries} median_ms={median(samples[1:]):.2f} cold_ms={samples[0]:.2f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--sizes", nargs="+", type=int, default=[2, 20, 50])
    options = parser.parse_args()
    with workspace() as args:
        for size in options.sizes:
            measure(*args, size, options.repeats)
