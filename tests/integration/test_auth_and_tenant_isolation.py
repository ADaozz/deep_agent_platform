"""End-to-end tests for local email/password auth and cross-tenant isolation."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from apps.api.composition import build_container
from apps.api.main import create_app


def _auth_headers(token: str, tenant_id: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if tenant_id:
        headers["X-Tenant-Id"] = tenant_id
    return headers


def test_local_register_login_logout_and_cross_tenant_isolation() -> None:
    container = build_container()
    app = create_app(container)
    suffix = uuid.uuid4().hex[:10]
    email_a = f"alice-{suffix}@example.com"
    email_b = f"bob-{suffix}@example.com"
    password = "StrongPassword123!"

    with TestClient(app) as client:
        # 1. Register User A -> 201 + auto-provisioned personal tenant space
        reg_a = client.post(
            "/api/v1/auth/register",
            json={"email": email_a, "password": password, "display_name": "Alice"},
        )
        assert reg_a.status_code == 201, reg_a.text
        token_a = reg_a.json()["access_token"]

        # Duplicate registration must fail with 409
        dup_a = client.post(
            "/api/v1/auth/register",
            json={"email": email_a, "password": password, "display_name": "Alice Dup"},
        )
        assert dup_a.status_code == 409

        # Wrong password must fail with 401
        bad_login = client.post(
            "/api/v1/auth/login",
            json={"email": email_a, "password": "WrongPassword999!"},
        )
        assert bad_login.status_code == 401

        # Correct password login succeeds
        good_login = client.post(
            "/api/v1/auth/login",
            json={"email": email_a, "password": password},
        )
        assert good_login.status_code == 200
        token_a = good_login.json()["access_token"]

        me_a = client.get("/api/v1/me", headers=_auth_headers(token_a))
        assert me_a.status_code == 200
        spaces_a = me_a.json()["memberships"]
        assert len(spaces_a) >= 1
        tenant_a = spaces_a[0]["tenant_id"]
        ws_a = spaces_a[0]["workspace_id"]

        # 2. Register User B -> 201 + separate personal tenant space
        reg_b = client.post(
            "/api/v1/auth/register",
            json={"email": email_b, "password": password, "display_name": "Bob"},
        )
        assert reg_b.status_code == 201, reg_b.text
        token_b = reg_b.json()["access_token"]
        me_b = client.get("/api/v1/me", headers=_auth_headers(token_b))
        assert me_b.status_code == 200
        spaces_b = me_b.json()["memberships"]
        tenant_b = spaces_b[0]["tenant_id"]
        ws_b = spaces_b[0]["workspace_id"]
        assert tenant_a != tenant_b
        assert ws_a != ws_b

        # 3. User A creates conversation, library file, group, and workflow in Tenant A
        conv_a = client.post(
            "/api/v1/conversations",
            headers=_auth_headers(token_a, tenant_a),
            json={"workspace_id": ws_a, "title": f"Secret Conv {suffix}"},
        )
        assert conv_a.status_code == 201, conv_a.text
        conv_a_id = conv_a.json()["conversation_id"]

        file_a = client.post(
            "/api/v1/files/uploads",
            headers=_auth_headers(token_a, tenant_a),
            data={"workspace_id": ws_a},
            files={"file": (f"secret-{suffix}.txt", b"top secret tenant A data", "text/plain")},
        )
        assert file_a.status_code == 201, file_a.text
        file_a_id = file_a.json()["file_id"]

        group_a = client.post(
            "/api/v1/groups",
            headers=_auth_headers(token_a, tenant_a),
            json={"name": f"Secret Group {suffix}"},
        )
        assert group_a.status_code == 201, group_a.text
        group_a_id = group_a.json()["group_id"]

        # 4. Cross-tenant isolation: User B spoofing X-Tenant-Id = tenant_a MUST get 403
        for path in ("/api/v1/conversations", "/api/v1/files", "/api/v1/groups", "/api/v1/workflows"):
            spoof = client.get(path, headers=_auth_headers(token_b, tenant_a))
            assert spoof.status_code == 403, f"Expected 403 for {path}, got {spoof.status_code}"

        # 5. User B in Tenant B sees ZERO resources from Tenant A
        convs_b = client.get("/api/v1/conversations", headers=_auth_headers(token_b, tenant_b))
        assert convs_b.status_code == 200
        assert all(c["conversation_id"] != conv_a_id for c in convs_b.json())

        files_b = client.get("/api/v1/files", headers=_auth_headers(token_b, tenant_b))
        assert files_b.status_code == 200
        assert all(f["file_id"] != file_a_id for f in files_b.json())

        groups_b = client.get("/api/v1/groups", headers=_auth_headers(token_b, tenant_b))
        assert groups_b.status_code == 200
        assert all(g["group_id"] != group_a_id for g in groups_b.json())

        # Direct ID probing by User B against Tenant A's file/conversation/group MUST fail closed (403/404)
        assert client.get(
            f"/api/v1/files/{file_a_id}/content", headers=_auth_headers(token_b, tenant_b),
        ).status_code in {403, 404}
        assert client.delete(
            f"/api/v1/files/{file_a_id}", headers=_auth_headers(token_b, tenant_b),
        ).status_code in {403, 404}
        assert client.get(
            f"/api/v1/groups/{group_a_id}", headers=_auth_headers(token_b, tenant_b),
        ).status_code in {403, 404}

        # 6. Logout endpoint accepts authenticated user and returns 204
        assert client.post("/api/v1/auth/logout", headers=_auth_headers(token_a)).status_code == 204
        assert client.post("/api/v1/auth/logout").status_code == 401
