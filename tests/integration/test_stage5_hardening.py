"""Stage 5 Production Hardening tests: Server-Side Quotas, OTel Redaction & Video Sandbox Isolation."""

from __future__ import annotations

import uuid

import pytest
from agent.tools.video import _wrap_bwrap_unshare_net
from fastapi.testclient import TestClient

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.platform_core.application.quota_service import QuotaExceededError
from packages.platform_core.telemetry import redact_sensitive_mapping, traced_operation


def _login(client: TestClient, *, email: str, display_name: str) -> dict[str, str]:
    tok = client.post("/api/v1/auth/dev-token", json={"email": email, "display_name": display_name}).json()["access_token"]
    client.headers["Authorization"] = f"Bearer {tok}"
    me = client.get("/api/v1/me").json()
    if me["memberships"]:
        tid = me["memberships"][0]["tenant_id"]
        client.headers["X-Tenant-Id"] = tid
        ws = client.get("/api/v1/workspaces").json()[0]["workspace_id"]
    else:
        t = client.post("/api/v1/tenants", json={"name": f"{display_name} Personal", "slug": f"p-{uuid.uuid4().hex[:8]}"}).json()
        tid = t["tenant_id"]
        ws = t["personal_workspace_id"]
        client.headers["X-Tenant-Id"] = tid
    return {"principal_id": me["principal_id"], "tenant_id": tid, "workspace_id": ws}


def test_otel_telemetry_redacts_secrets_and_binds_correlation() -> None:
    cleaned = redact_sensitive_mapping(
        {
            "api_key": "sk-secret1234567890abcdef",
            "note": "Authorization: Bearer supersecretvalue123456",
            "safe_count": 3,
        }
    )
    assert cleaned["api_key"] == "[REDACTED]"
    assert "supersecretvalue" not in cleaned["note"]
    assert cleaned["safe_count"] == 3

    with traced_operation("test.op", tenant_id="ten_1", run_id="run_1", workflow_run_id="wfr_1", group_id="grp_1") as corr:
        assert corr["tenant_id"] == "ten_1"
        assert corr["run_id"] == "run_1"
        assert corr["workflow_run_id"] == "wfr_1"
        assert corr["group_id"] == "grp_1"


def test_local_video_bwrap_unshare_net_wrapper(tmp_path) -> None:
    fake_video = tmp_path / "clip.mp4"
    fake_video.write_bytes(b"")
    wrapped = _wrap_bwrap_unshare_net(["ffmpeg", "-i", str(fake_video)], rw_dir=tmp_path, ro_input=fake_video)
    assert "--unshare-net" in wrapped
    assert "--ro-bind" in wrapped
    assert str(fake_video.resolve()) in wrapped


@pytest.mark.integration
def test_server_side_quotas_rbac_usage_and_enforcement() -> None:
    container = build_container(PlatformSettings(knowledge_model_id=None))
    app = create_app(container)
    try:
        with TestClient(app) as admin, TestClient(app) as member:
            a = _login(admin, email=f"q_admin_{uuid.uuid4().hex[:8]}@example.com", display_name="Admin")
            m = _login(member, email=f"q_member_{uuid.uuid4().hex[:8]}@example.com", display_name="Member")
            assert admin.post("/api/v1/tenants/members", json={"principal_id": m["principal_id"], "role": "member"}).status_code == 201
            member.headers["X-Tenant-Id"] = a["tenant_id"]

            # Default policy & usage
            q0 = admin.get("/api/v1/quotas")
            assert q0.status_code == 200
            assert q0.json()["max_active_runs"] >= 1
            usage = admin.get("/api/v1/quotas/usage")
            assert usage.status_code == 200
            assert "usage" in usage.json() and "limits" in usage.json()

            # Non-admin CANNOT raise quotas (403 Forbidden)
            denied = member.put("/api/v1/quotas", json={"max_knowledge_spaces": 999})
            assert denied.status_code == 403

            # Admin sets tight quota max_knowledge_spaces=1 and creates 1 space -> enforce raises QuotaExceededError!
            upd = admin.put("/api/v1/quotas", json={"max_knowledge_spaces": 1, "max_storage_bytes": 1024})
            assert upd.status_code == 200
            assert upd.json()["max_knowledge_spaces"] == 1
            assert admin.post("/api/v1/knowledge/spaces", json={"name": "QSpace"}).status_code == 201

            ctx = container.identity_service.worker_context(a["principal_id"], a["tenant_id"])
            with pytest.raises(QuotaExceededError):
                container.quota_service.enforce(ctx, "knowledge_spaces")
            with pytest.raises(QuotaExceededError):
                container.quota_service.enforce(ctx, "storage_bytes", additional_bytes=2048)
    finally:
        container.close()
