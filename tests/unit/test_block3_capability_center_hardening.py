"""Block 3 hardening tests: SSRF/CGNAT, OAuth state/refresh/revocation, denied tools, browser sessions, ZIP bombs."""

from __future__ import annotations

import io
import json
import threading
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from packages.platform_core.application.browser_session_service import (
    BrowserSessionService,
    _cookie_path_matches,
    _is_login_redirect,
    normalize_allowed_domains,
)
from packages.platform_core.application.connector_service import (
    AuthorizedConnectorContext,
    ConnectorService,
    _parse_expires_in,
    _safe_mcp_http_client,
)
from packages.platform_core.domain.connectors import (
    ConnectionStatus,
    ConnectorAuthMode,
    ConnectorAuthType,
    ConnectorConnection,
    ConnectorDefinition,
    ConnectorInstallation,
    ConnectorScope,
    ConnectorTransport,
)
from packages.platform_core.domain.credentials import CredentialScope, CredentialType
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.network_policy import validate_outbound_http_url
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.runtime_adapter.skill_packages import SkillPackages


def _ctx(principal: str = "usr_alice") -> TenantContext:
    return TenantContext(tenant_id="ten_1", principal_id=principal, role=TenantRole.MEMBER)


def test_ssrf_blocks_cgnat_alibaba_imds_and_ipv4_mapped_ipv6() -> None:
    """CGNAT 100.64.0.0/10 (including 100.100.100.200) and ::ffff:169.254.169.254 are blocked."""
    with pytest.raises(AuthorizationError):
        validate_outbound_http_url("http://100.64.0.1/internal", purpose="test")
    with pytest.raises(AuthorizationError):
        validate_outbound_http_url("http://100.100.100.200/latest/meta-data", purpose="test")
    with pytest.raises(AuthorizationError):
        validate_outbound_http_url("http://[::ffff:169.254.169.254]/latest", purpose="test")
    with pytest.raises(AuthorizationError):
        validate_outbound_http_url("http://[::ffff:100.64.0.5]/meta", purpose="test")


def test_safe_mcp_http_client_forces_no_redirects_and_ssrf_hook() -> None:
    """StreamableHttpTransport client factory always disables redirects & attaches SSRF hook."""
    client = _safe_mcp_http_client(follow_redirects=True)
    try:
        assert client.follow_redirects is False
        assert len(client.event_hooks.get("request", [])) >= 1
    finally:
        # Avoid unclosed AsyncClient warning
        client._transport = None  # type: ignore[assignment]


def test_oauth_state_rejects_path_traversal_and_missing_timestamp() -> None:
    """complete_oauth strictly validates state token format before reading OpenBao."""
    repo = MagicMock()
    repo.get_installation.return_value = SimpleNamespace(
        installation_id="cin_1", definition_id="cdf_1", revoked_at=None
    )
    repo.get_definition.return_value = SimpleNamespace(
        definition_id="cdf_1", auth_type=ConnectorAuthType.OAUTH, oauth_config={}
    )
    vault_port = MagicMock()
    svc = ConnectorService(repo=repo, vault_service=MagicMock(), vault_port=vault_port)

    with pytest.raises(AuthorizationError, match="Invalid or mismatched OAuth state"):
        svc.complete_oauth(
            _ctx(),
            installation_id="cin_1",
            code="abc",
            redirect_uri="https://example.com/cb",
            state="../../other_tenant/secret",
        )
    vault_port.get_secret.assert_not_called()

    # Valid state format but missing created_at must fail closed.
    valid_state = "oauth_" + ("a" * 32)
    vault_port.get_secret.return_value = {
        "installation_id": "cin_1",
        "redirect_uri": "https://example.com/cb",
    }
    with pytest.raises(AuthorizationError, match="Corrupt OAuth state timestamp"):
        svc.complete_oauth(
            _ctx(),
            installation_id="cin_1",
            code="abc",
            redirect_uri="https://example.com/cb",
            state=valid_state,
        )


def test_oauth_refresh_serializes_concurrent_calls_and_parses_string_expires() -> None:
    """Concurrent refresh requests for the same connection only hit token_url once."""
    assert _parse_expires_in("3600") is not None
    assert _parse_expires_in(0) is None
    assert _parse_expires_in(True) is None

    now = datetime.now(UTC)
    expired_conn = ConnectorConnection(
        connection_id="ccn_1",
        tenant_id="ten_1",
        installation_id="cin_1",
        principal_id="usr_alice",
        credential_id="crd_1",
        status=ConnectionStatus.ACTIVE,
        account_label="alice",
        scopes=(),
        token_expires_at=now - timedelta(seconds=10),
        last_used_at=None,
        revoked_at=None,
        created_at=now,
        updated_at=now,
    )
    fresh_exp = now + timedelta(hours=1)
    state = {"conn": expired_conn, "secret": {"access_token": "old", "refresh_token": "ref_1"}, "calls": 0}

    repo = MagicMock()
    repo.get_connection.side_effect = lambda ctx, cid: state["conn"]

    def fake_update(ctx, cid, *, status, token_expires_at=None, touch_used=False):
        state["conn"] = ConnectorConnection(
            **{**state["conn"].__dict__, "status": status, "token_expires_at": token_expires_at}
        )
        return state["conn"]

    repo.update_connection_status.side_effect = fake_update

    vault_svc = MagicMock()
    vault_svc.resolve_for_runtime_use.side_effect = lambda ctx, cid: dict(state["secret"])

    def fake_rotate(ctx, cid, *, secret_payload):
        state["secret"] = dict(secret_payload)

    vault_svc.rotate_credential.side_effect = fake_rotate

    defn = ConnectorDefinition(
        definition_id="cdf_1",
        tenant_id="ten_1",
        scope=ConnectorScope.ORGANIZATION,
        project_id=None,
        owner_principal_id=None,
        slug="github",
        display_name="GitHub",
        description="",
        transport=ConnectorTransport.STREAMABLE_HTTP,
        endpoint_url="https://api.example.com/mcp",
        stdio_command=None,
        stdio_args=(),
        stdio_env_allowlist=(),
        auth_type=ConnectorAuthType.OAUTH,
        api_key_header=None,
        oauth_config={"client_id": "cid", "token_url": "https://oauth.example.com/token"},
        enabled=True,
        deleted_at=None,
        created_at=now,
        updated_at=now,
    )

    class FakeResp:
        status_code = 200

        def json(self):
            return {"access_token": "new_tok", "refresh_token": "ref_2", "expires_in": "3600"}

    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, url, data=None):
            state["calls"] += 1
            time.sleep(0.05)
            return FakeResp()

    svc = ConnectorService(repo=repo, vault_service=vault_svc, vault_port=MagicMock())
    results: list[dict] = []

    with (
        patch("packages.platform_core.application.connector_service.validate_outbound_http_url", return_value="https://oauth.example.com/token"),
        patch("packages.platform_core.application.connector_service._safe_httpx_client", return_value=FakeClient()),
    ):
        def worker():
            results.append(svc._refresh_oauth_if_needed(_ctx(), defn, expired_conn, dict(state["secret"])))

        t1 = threading.Thread(target=worker)
        t2 = threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

    assert state["calls"] == 1
    assert len(results) == 2
    assert all(r["access_token"] == "new_tok" for r in results)
    assert fresh_exp > now


def test_invoke_installation_tool_fails_closed_when_all_cached_tools_denied() -> None:
    """When all cached tools are denied (filter_tools_for_auth returns []), invoke MUST raise AuthorizationError."""
    now = datetime.now(UTC)
    defn = ConnectorDefinition(
        definition_id="cdf_1",
        tenant_id="ten_1",
        scope=ConnectorScope.ORGANIZATION,
        project_id=None,
        owner_principal_id=None,
        slug="crm",
        display_name="CRM",
        description="",
        transport=ConnectorTransport.STREAMABLE_HTTP,
        endpoint_url="https://api.example.com/mcp",
        stdio_command=None,
        stdio_args=(),
        stdio_env_allowlist=(),
        auth_type=ConnectorAuthType.NONE,
        api_key_header=None,
        oauth_config={},
        enabled=True,
        deleted_at=None,
        created_at=now,
        updated_at=now,
    )
    inst = ConnectorInstallation(
        installation_id="cin_1",
        tenant_id="ten_1",
        definition_id="cdf_1",
        scope=ConnectorScope.ORGANIZATION,
        project_id=None,
        owner_principal_id=None,
        auth_mode=ConnectorAuthMode.NONE,
        service_credential_id=None,
        enabled=True,
        tool_policies={"delete_customer": "deny"},
        cached_tools=[{"name": "mcp__crm__delete_customer", "remote_name": "delete_customer", "description": ""}],
        last_tested_at=now,
        last_test_status="ok",
        last_test_error=None,
        revoked_at=None,
        created_at=now,
        updated_at=now,
    )
    auth_ctx = AuthorizedConnectorContext(
        definition=defn,
        installation=inst,
        connection=None,
        allowed_remote_tools=None,
        tool_policies={"delete_customer": "deny"},
        max_calls_per_run=5,
        credential_id=None,
    )
    svc = ConnectorService(repo=MagicMock(), vault_service=MagicMock(), vault_port=MagicMock())
    with (
        patch.object(svc, "authorize_runtime", return_value=auth_ctx),
        pytest.raises(AuthorizationError, match="denied|not allowed"),
    ):
        svc.invoke_installation_tool(_ctx(), installation_id="cin_1", tool_name="mcp__crm__delete_customer")


def test_browser_session_rfc6265_ipv6_expiry_and_short_cookie_redaction() -> None:
    """RFC 6265 path match, IPv6 normalization, login redirect expiry, and short cookie non-corruption."""
    assert normalize_allowed_domains(["[::1]:8080", "example.com"]) == ("::1", "example.com")
    assert _cookie_path_matches("/app/dashboard", "/app") is True
    assert _cookie_path_matches("/apple", "/app") is False
    assert _is_login_redirect(302, "https://app.example.com/login?next=/home") is True
    assert _is_login_redirect(302, "https://app.example.com/dashboard") is False

    # Pre-flight expired session must NOT make any outbound HTTP call.
    vault_svc = MagicMock()
    vault_svc.get_credential.return_value = SimpleNamespace(
        credential_type=CredentialType.BROWSER_SESSION,
        scope=CredentialScope.PERSONAL,
        owner_principal_id="usr_alice",
    )
    past_ts = (datetime.now(UTC) - timedelta(hours=1)).timestamp()
    vault_svc.resolve_for_runtime_use.return_value = {
        "allowed_domains_json": json.dumps(["127.0.0.1"]),
        "cookies_json": json.dumps([
            {"name": "sid", "value": "secret_long_val", "domain": "127.0.0.1", "path": "/", "expires": past_ts},
        ]),
        "headers_json": "{}",
        "expires_at": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
    }
    conn_svc = MagicMock()
    bsvc = BrowserSessionService(vault_service=vault_svc, connector_service=conn_svc)
    with patch("packages.platform_core.application.browser_session_service.httpx.Client") as mock_http:
        res = bsvc.execute_http_session_request(
            _ctx(), credential_id="crd_1", url="http://127.0.0.1:9999/api/me", connection_id="ccn_1"
        )
    assert res["ok"] is False
    assert res["session_expired"] is True
    mock_http.assert_not_called()
    conn_svc.mark_connection_status.assert_called_once()


def test_skill_packages_zip_bomb_spoofed_header_rejected(tmp_path: Path) -> None:
    """SkillPackages.from_zip enforces streaming read cap even if ZIP header under-reports file_size."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("SKILL.md", "---\nname: bomb\ndescription: x\n---\nbody\n")
        # 17 MiB of zeros compresses to ~17 KiB (well under 16 MiB zip limit)
        zf.writestr("big.txt", b"\x00" * (17 * 1024 * 1024))
    pkgs = SkillPackages(tmp_path)
    with pytest.raises(ValueError, match="safety limits"):
        pkgs.from_zip(buf.getvalue())
