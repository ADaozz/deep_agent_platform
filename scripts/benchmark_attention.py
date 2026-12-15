"""Measure a user's attention feed against a long, mostly settled run history."""

import argparse

from sqlalchemy import text

from scripts.benchmark_workspace import measure
from tests.integration.test_workspace_lists import workspace


def seed(client, db, ctx, ws, count):
    conversation = client.post("/api/v1/conversations", json={"workspace_id": ws}).raise_for_status().json()
    with db.tenant_transaction(ctx) as conn:
        conn.execute(text("""
            INSERT INTO runtime.runs (
                run_id, tenant_id, principal_id, conversation_id, branch_id, runtime_thread_id, status, created_at
            )
            SELECT b.branch_id || '-run-' || n, b.tenant_id, :actor, b.conversation_id, b.branch_id, b.runtime_thread_id,
                   CASE WHEN n IN (1, :size) THEN 'FAILED' ELSE 'COMPLETED' END,
                   now() - (:size - n) * interval '1 minute'
            FROM conversation.branches b CROSS JOIN generate_series(1, :size) n WHERE b.branch_id = :branch
        """), {"branch": conversation["default_branch_id"], "size": count, "actor": ctx.principal_id})
    return f"{conversation['default_branch_id']}-run-{count}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=50_000)
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    print(vars(args))
    with workspace() as (client, db, ctx, ws):
        run_id = seed(client, db, ctx, ws, args.count)
        item, = measure(client, db, "attention", args.repeats)
        assert item["run_id"] == run_id and item["dismissible"] is True
        client.post(f"/api/v1/attention/run:{run_id}/dismiss").raise_for_status()
        assert client.get("/api/v1/attention").raise_for_status().json() == []


if __name__ == "__main__":
    main()
