"""Defensive security regression suite covering H-1..H-4, M-1, L-1, L-2."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from apps.api.composition import PlatformContainer, build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.platform_core.application.workflow_code_runner import execute_safe_python_code
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole


@pytest.fixture(scope="module")
def sec_env() -> tuple[PlatformContainer, TestClient]:
    container = build_container(PlatformSettings(enable_dev_auth=False, allow_server_chrome_cdp=False))
    app = create_app(container)
    with TestClient(app) as client:
        yield container, client


def _h(token: str, tenant_id: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if tenant_id:
        headers["X-Tenant-Id"] = tenant_id
    return headers


def _register(client: TestClient, prefix: str, name: str, password: str = "StrongPass123!") -> dict[str, Any]:
    email = f"{prefix}-{uuid.uuid4().hex[:8]}@sec.local"
    r = client.post("/api/v1/auth/register", json={"email": email, "password": password, "display_name": name})
    assert r.status_code == 201, r.text
    token = r.json()["access_token"]
    me = client.get("/api/v1/me", headers=_h(token)).json()
    return {
        "email": email,
        "password": password,
        "token": token,
        "principal_id": me["principal_id"],
        "tenant_id": me["memberships"][0]["tenant_id"],
        "workspace_id": me["memberships"][0]["workspace_id"],
        "cookies": dict(r.cookies),
    }


def test_h1_project_group_invite_blocks_external_user_and_atomic_max_uses(
    sec_env: tuple[PlatformContainer, TestClient],
) -> None:
    _, client = sec_env
    owner = _register(client, "h1-owner", "OrgOwner")
    ext1 = _register(client, "h1-ext1", "External1")
    ext2 = _register(client, "h1-ext2", "External2")

    org = client.post(
        "/api/v1/tenants",
        headers=_h(owner["token"]),
        json={"name": "Sec Org", "slug": f"secorg-{uuid.uuid4().hex[:8]}"},
    ).json()
    org_id = org["tenant_id"]
    org_ws = org["personal_workspace_id"]

    # Create a project + project-scoped group + invite link
    proj = client.post(
        "/api/v1/projects",
        headers=_h(owner["token"], org_id),
        json={"workspace_id": org_ws, "name": "Secret Project"},
    ).json()
    pgrp = client.post(
        "/api/v1/groups",
        headers=_h(owner["token"], org_id),
        json={"name": "Project Group", "scope": "project", "project_id": proj["project_id"]},
    )
    assert pgrp.status_code == 201, pgrp.text
    pinv = client.post(
        f"/api/v1/groups/{pgrp.json()['group_id']}/invites",
        headers=_h(owner["token"], org_id),
        json={"expires_in_hours": 24, "max_uses": 5},
    ).json()

    # External non-tenant user MUST NOT bypass project membership check
    prev = client.get(f"/api/v1/groups/invites/{pinv['token']}", headers=_h(ext1["token"]))
    assert prev.status_code == 200
    assert prev.json()["can_join"] is False
    acc = client.post(f"/api/v1/groups/invites/{pinv['token']}/accept", headers=_h(ext1["token"]))
    assert acc.status_code == 403

    # Verify external user was NOT added to the org
    ext1_me = client.get("/api/v1/me", headers=_h(ext1["token"])).json()
    assert all(m["tenant_id"] != org_id for m in ext1_me["memberships"])

    # Org-scoped group with max_uses=1: second user fails and is NOT leaked into org membership
    ogrp = client.post(
        "/api/v1/groups",
        headers=_h(owner["token"], org_id),
        json={"name": "Org Group", "scope": "organization"},
    ).json()
    oinv = client.post(
        f"/api/v1/groups/{ogrp['group_id']}/invites",
        headers=_h(owner["token"], org_id),
        json={"expires_in_hours": 24, "max_uses": 1},
    ).json()

    assert client.post(f"/api/v1/groups/invites/{oinv['token']}/accept", headers=_h(ext1["token"])).status_code == 200
    assert client.post(f"/api/v1/groups/invites/{oinv['token']}/accept", headers=_h(ext2["token"])).status_code in (400, 422)
    ext2_me = client.get("/api/v1/me", headers=_h(ext2["token"])).json()
    assert all(m["tenant_id"] != org_id for m in ext2_me["memberships"])


def test_h2_workflow_code_node_runs_in_bwrap_sandbox_with_memory_limit() -> None:
    # Deterministic safe code succeeds inside bwrap
    text, data = execute_safe_python_code(
        "import math\ndef main(inputs, nodes, state):\n    return {'output': str(math.isqrt(inputs['n']))}\n",
        inputs={"n": 256},
        nodes={},
        state={},
    )
    assert text == "16" and data["output"] == "16"

    # Memory cap (RLIMIT_AS) stops excessive allocation instead of OOMing host
    with pytest.raises(RuntimeError):
        execute_safe_python_code(
            "def main(inputs, nodes, state):\n    blob = bytearray(600 * 1024 * 1024)\n    return {'len': len(blob)}\n",
            inputs={},
            nodes={},
            state={},
        )


def test_h3_dev_token_disabled_and_high_entropy_secret(sec_env: tuple[PlatformContainer, TestClient]) -> None:
    container, client = sec_env
    # When enable_dev_auth=False, /auth/dev-token is not mounted (404)
    assert client.post("/api/v1/auth/dev-token", json={"email": "dev@deep-agent.local"}).status_code == 404
    secret = container.settings.resolved_oidc_hmac_secret()
    assert secret is not None and len(secret) >= 32
    assert secret != "dap-local-dev-oidc-hmac-secret-change-in-prod"


def test_h4_server_chrome_cdp_disabled_by_default(sec_env: tuple[PlatformContainer, TestClient]) -> None:
    container, client = sec_env
    user = _register(client, "h4-user", "CDPUser")
    ctx = TenantContext(tenant_id=user["tenant_id"], principal_id=user["principal_id"], role=TenantRole.ORG_OWNER)
    with pytest.raises(AuthorizationError):
        container.browser_session_service.sync_from_chrome_cdp(
            ctx,
            name="test",
            allowed_domains=["example.com"],
            cdp_url="http://127.0.0.1:9222",
            user_confirmed=True,
        )


def test_m1_l2_logout_revokes_jti_refresh_rotates_cookie_and_login_rate_limits(
    sec_env: tuple[PlatformContainer, TestClient],
) -> None:
    _, client = sec_env
    user = _register(client, "m1-user", "SessionUser")

    # Login sets HttpOnly SameSite=Lax refresh cookie
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": user["email"], "password": user["password"]},
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["expires_in"] == 3600
    set_cookie = login_resp.headers.get("set-cookie", "").lower()
    assert "dap_refresh_token=" in set_cookie and "httponly" in set_cookie and "samesite=lax" in set_cookie
    old_rt = login_resp.cookies.get("dap_refresh_token")
    assert old_rt

    # Refresh rotates refresh token (one-time use)
    ref_resp = client.post("/api/v1/auth/refresh", cookies={"dap_refresh_token": old_rt})
    assert ref_resp.status_code == 200, ref_resp.text
    new_access = ref_resp.json()["access_token"]
    new_rt = ref_resp.cookies.get("dap_refresh_token")
    assert new_rt and new_rt != old_rt

    # Replaying old rotated refresh token MUST fail with 401
    replay = client.post("/api/v1/auth/refresh", cookies={"dap_refresh_token": old_rt})
    assert replay.status_code == 401

    # Logout revokes current access token jti AND refresh cookie
    out_resp = client.post(
        "/api/v1/auth/logout",
        headers=_h(new_access),
        cookies={"dap_refresh_token": new_rt},
    )
    assert out_resp.status_code == 204
    assert client.get("/api/v1/me", headers=_h(new_access)).status_code == 401
    assert client.post("/api/v1/auth/refresh", cookies={"dap_refresh_token": new_rt}).status_code == 401

    # Login brute-force rate limit triggers 429 after 10 failed attempts for same account
    victim = _register(client, "m1-victim", "Victim")
    statuses = []
    for _ in range(11):
        r = client.post("/api/v1/auth/login", json={"email": victim["email"], "password": "WrongPassword!"})
        statuses.append(r.status_code)
    assert statuses[:10] == [401] * 10
    assert statuses[10] == 429


def test_l1_cors_uses_explicit_allowlists(sec_env: tuple[PlatformContainer, TestClient]) -> None:
    _, client = sec_env
    preflight = client.options(
        "/api/v1/me",
        headers={
            "Origin": "http://127.0.0.1:23000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization, X-Tenant-Id",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == "http://127.0.0.1:23000"
    assert preflight.headers.get("access-control-allow-methods") != "*"
    assert preflight.headers.get("access-control-allow-headers") != "*"
