"""Measure governance and ordinary project directories with real members and tenant RLS."""

import argparse

from sqlalchemy import text

from scripts.benchmark_workspace import measure
from tests.integration.test_workspace_lists import workspace


def seed(db, ctx, ws, projects, members):
    params = {"tid": ctx.tenant_id, "uid": ctx.principal_id, "ws": ws, "size": projects, "others": members - 1}
    with db.tenant_transaction(ctx) as conn:
        conn.execute(text("""
            INSERT INTO identity.users (principal_id, oidc_subject, email, display_name)
            SELECT :tid || '-' || n, :tid || '-' || n, :tid || '-' || n || '@example.org', 'Benchmark ' || n
            FROM generate_series(1, :others) AS n
        """), params)
        conn.execute(text("""
            INSERT INTO identity.memberships (tenant_id, principal_id, role)
            SELECT :tid, :tid || '-' || n, 'member' FROM generate_series(1, :others) AS n
        """), params)
        conn.execute(text("""
            INSERT INTO identity.projects (project_id, tenant_id, workspace_id, name, created_at)
            SELECT :tid || '-p' || n, :tid, :ws, 'Project ' || n, now() + n * interval '1 second'
            FROM generate_series(1, :size) AS n
        """), params)
        conn.execute(text("""
            INSERT INTO identity.project_members (project_id, tenant_id, principal_id, role)
            SELECT project_id, p.tenant_id, principal_id, CASE WHEN principal_id=:uid THEN 'project_owner' ELSE 'viewer' END
            FROM identity.projects p JOIN identity.memberships m ON p.tenant_id = m.tenant_id
            WHERE p.tenant_id = :tid
        """), params)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--projects", type=int, default=200)
    parser.add_argument("--members", type=int, default=100)
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    print(vars(args))
    with workspace() as (client, db, ctx, ws):
        seed(db, ctx, ws, args.projects, args.members)
        directory = measure(client, db, "tenants/projects/directory", args.repeats)
        assert len(directory) == args.projects
        assert all(d["member_count"] == args.members and d["owner_principal_ids"] == [ctx.principal_id] for d in directory)
        visible = measure(client, db, "projects", args.repeats)
        assert len(visible) == len(directory)
        assert all(d["my_role"] == "project_owner" for d in visible)


if __name__ == "__main__":
    main()
