"""Run with python -m scripts.benchmark_workspace against a disposable dev stack.

Creates a fresh tenant. Includes auth, RLS, query execution and FastAPI serialization,
excluding network, seeding and assertion time. No live inference is required.
"""

import argparse
import statistics
import time

from tests.integration.test_workspace_lists import create_group, create_workflow, measured_get, workspace


def measure(client, db, path, repeats):
    first, queries = measured_get(client, db, path)
    results = []
    for _ in range(repeats):
        start = time.perf_counter()
        response = client.get("/api/v1/" + path).raise_for_status()
        results.append((time.perf_counter() - start) * 1000)
        assert response.json() == first.json()
    print(f"{path}  queries={queries}  median_ms={statistics.median(results):.2f}  "
          f"samples_ms={[round(t, 2) for t in results]}", flush=True)
    return first.json()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--groups", type=int, default=20)
    parser.add_argument("--messages", type=int, default=500)
    parser.add_argument("--workflows", type=int, default=100)
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    print(vars(args))
    with workspace() as (client, db, ctx, ws):
        if args.groups:
            for _ in range(args.groups):
                gid = create_group(client, db, ctx, args.messages)
            groups = measure(client, db, "groups", args.repeats)
            assert len(groups) == args.groups
            if args.messages:
                assert all(g["last_message_preview"].startswith(f"第 {args.messages} 条 消息") for g in groups)
                page = measure(client, db, f"groups/{gid}/messages?limit=20", args.repeats)
                assert len(page) == min(args.messages, 20)
        if args.workflows:
            for _ in range(args.workflows):
                create_workflow(client, db, ctx, ws, 12)
            workflows = measure(client, db, "workflows", args.repeats)
            assert len(workflows) == args.workflows
            assert all(w["latest_run_status"] == "COMPLETED" and w["waiting_human_count"] == 1 for w in workflows)


if __name__ == "__main__":
    main()
