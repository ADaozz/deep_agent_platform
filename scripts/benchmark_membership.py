"""Measure the first signed-in account request as membership count grows."""

from uuid import uuid4

from scripts.benchmark_workspace import measure
from tests.integration.test_workspace_lists import workspace


def main():
    with workspace() as (client, db, ctx, ws):
        spaces = {ctx.tenant_id: ws}
        for count in (1, 10, 50):
            while len(spaces) < count:
                tenant = client.post("/api/v1/tenants", json={
                    "name": f"基准组织 {len(spaces)}", "slug": f"bench-{uuid4().hex[:12]}",
                }).raise_for_status().json()
                spaces[tenant["tenant_id"]] = tenant["personal_workspace_id"]
            print(f"memberships={count}", flush=True)
            profile = measure(client, db, "me", 9)
            assert {m["tenant_id"]: m["workspace_id"] for m in profile["memberships"]} == spaces


if __name__ == "__main__":
    main()
