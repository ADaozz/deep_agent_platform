"""Database-backed authorization and transaction boundaries for member directories."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from packages.platform_core.adapters.postgres.tenants import PostgresTenantRepository
from packages.platform_core.domain.tenancy import Membership, TenantRole, Workspace, WorkspaceKind
from tests.integration.test_knowledge import login
from tests.integration.test_workspace_lists import measured_get, workspace

pytestmark = pytest.mark.integration


def test_me_returns_only_real_memberships_and_reads_them_in_one_round_trip():
    with workspace() as (client, db, ctx, ws):
        initial, single = measured_get(client, db, "me")
        assert initial.json()["memberships"][0]["workspace_id"] == ws
        expected = {ctx.tenant_id: ws}
        for _ in range(5):
            row = client.post("/api/v1/tenants", json={
                "name": "测试组织", "slug": "org-" + uuid4().hex[:10],
            }).raise_for_status().json()
            expected[row["tenant_id"]] = row["personal_workspace_id"]
        client.headers["X-Tenant-Id"] = "not-a-membership"
        result, multiple = measured_get(client, db, "me")
        assert {m["tenant_id"]: m["workspace_id"] for m in result.json()["memberships"]} == expected
        assert multiple == single
        assert client.get("/api/v1/workspaces").status_code == 403


def test_membership_directory_preserves_invoker_scope_and_requires_identity():
    with workspace() as (_, db, ctx, ws):
        with db.unscoped_transaction() as conn:
            assert conn.execute(text("SELECT * FROM identity.my_spaces()")).all() == []
            assert not conn.scalar(text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user"))
            assert not conn.scalar(text("SELECT prosecdef FROM pg_proc WHERE oid='identity.my_spaces()'::regprocedure"))
        with db.principal_transaction(ctx.principal_id) as conn:
            assert conn.scalar(text("SELECT workspace_id FROM identity.my_spaces()")) == ws
            assert conn.scalar(text("SELECT count(*) FROM identity.workspaces")) == 0
            assert not conn.scalar(text("SELECT current_setting('app.tenant_id', true)"))
        with db.tenant_transaction(ctx) as conn:
            assert conn.scalar(text("SELECT tenant_id FROM identity.my_spaces()")) == ctx.tenant_id
            assert conn.scalar(text("SELECT current_setting('app.tenant_id')")) == ctx.tenant_id


def test_repeated_invitation_returns_the_existing_workspace_and_never_demotes_last_owner():
    with workspace() as (client, _, ctx, ws):
        url = "/api/v1/tenants/members"
        body = {"principal_id": ctx.principal_id, "role": "org_owner"}
        assert client.post(url, json=body).raise_for_status().json()["personal_workspace_id"] == ws
        assert client.post(url, json={**body, "role": "member"}).status_code == 422
        assert client.get("/api/v1/me").json()["memberships"][0]["role"] == "org_owner"


def test_invitation_authorization_precedes_lookup_and_removed_user_loses_directory_entry():
    with workspace() as (client, _, owner, _):
        headers = dict(client.headers)
        login(client)
        member = client.get("/api/v1/me").raise_for_status().json()
        client.headers["X-Tenant-Id"] = owner.tenant_id
        url = "/api/v1/tenants/members"
        added = client.post(url, headers=headers, json={"email": member["email"].upper()}).raise_for_status().json()
        entries = client.get("/api/v1/me").json()["memberships"]
        assert len(entries) == 2
        assert entries[-1]["workspace_id"] == added["personal_workspace_id"]
        assert {m["email"] for m in client.get(url).json()} >= {member["email"]}
        assert client.post(url, json={"email": "absent@example.org"}).status_code == 403
        assert client.post(url, headers=headers, json={"principal_id": "unknown"}).status_code == 404
        assert client.delete(url + "/" + member["principal_id"], headers=headers).status_code == 204
        assert client.get("/api/v1/me").json()["memberships"] == entries[:1]
        assert client.get(url).status_code == 403


def test_membership_and_private_workspace_commit_together_even_after_simultaneous_invites():
    with workspace() as (client, db, ctx, ws):
        login(client)
        pid = client.get("/api/v1/me").json()["principal_id"]
        repo = PostgresTenantRepository(db)
        membership = Membership(ctx.tenant_id, pid, TenantRole.MEMBER)

        def invite(workspace_id):
            return repo.add_membership(ctx, membership, Workspace(
                workspace_id, ctx.tenant_id, "Private", WorkspaceKind.PERSONAL, pid
            ))[1].workspace_id

        with pytest.raises(IntegrityError):
            invite(ws)  # The private workspace insert conflicts with the owner's existing key.
        assert repo.get_membership(ctx.tenant_id, pid) is None
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(invite, (uuid4().hex for _ in range(6))))
        assert len(set(results)) == 1
        assert results[0] in {m["workspace_id"] for m in client.get("/api/v1/me").json()["memberships"]}


def create_project(client, ws):
    return client.post("/api/v1/projects", json={"workspace_id": ws, "name": "成员契约"}).raise_for_status().json()["project_id"]


def test_governance_directory_batches_owners_and_never_leaks_nonmember_contents():
    with workspace() as (client, db, ctx, ws):
        headers = dict(client.headers)
        first = create_project(client, ws)
        path = "tenants/projects/directory"
        _, one = measured_get(client, db, path)
        for _ in range(6):
            create_project(client, ws)
        login(client)
        pid = client.get("/api/v1/me").json()["principal_id"]
        client.post("/api/v1/tenants/members", headers=headers, json={"principal_id": pid, "role": "org_admin"}).raise_for_status()
        client.post(f"/api/v1/projects/{first}/members", headers=headers,
                    json={"principal_id": pid, "role": "project_owner"}).raise_for_status()
        client.headers["X-Tenant-Id"] = ctx.tenant_id
        directory, many = measured_get(client, db, path)
        rows = directory.json()
        assert len(rows) == 7
        assert rows[0]["owner_principal_ids"] == [ctx.principal_id, pid]
        assert rows[0]["owner_count"] == rows[0]["member_count"] == 2
        assert rows[0]["my_project_role"] == "project_owner"
        assert rows[1]["my_project_role"] is None
        assert [p["project_id"] for p in client.get("/api/v1/projects").json()] == [first]
        assert client.get(f"/api/v1/projects/{rows[1]['project_id']}").status_code == 403
        assert many <= one + 1


def test_posting_an_existing_project_member_obeys_the_same_last_owner_guard_as_patch():
    with workspace() as (client, _, ctx, ws):
        project = create_project(client, ws)
        path = f"/api/v1/projects/{project}/members"
        assert client.post(path, json={"principal_id": ctx.principal_id, "role": "viewer"}).status_code == 422
        assert client.patch(f"{path}/{ctx.principal_id}", json={"role": "viewer"}).status_code == 422
        assert client.delete(f"{path}/{ctx.principal_id}").status_code == 422
        assert client.get(path).json()[0]["role"] == "project_owner"
