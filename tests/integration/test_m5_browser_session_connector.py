"""M5 Integration Test: Personal Chrome Browser Session Reuse (real PostgreSQL 17 RLS + real OpenBao + real CDP/HTTP)."""

from __future__ import annotations

import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from websockets.sync.server import serve as ws_serve

from apps.api.composition import build_container
from apps.api.routers.v1 import _resolve_trusted_resource_scope
from packages.platform_core.adapters.postgres.connectors import (
    ConnectorAuthType,
    ConnectorScope,
    ConnectorTransport,
)
from packages.platform_core.domain.credentials import (
    CredentialPermission,
    CredentialScope,
    CredentialType,
)
from packages.platform_core.domain.identity import AuthorizationError, Principal, ResourceNotFoundError
from packages.platform_core.domain.scope import ResourceType
from packages.platform_core.domain.tenancy import TenantRole


def _start_mock_target_http_server(expected_cookie_value: str) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            cookie = self.headers.get("Cookie", "")
            if self.path == "/api/expired":
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":"session expired"}')
                return
            if f"sid={expected_cookie_value}" in cookie:
                payload = json.dumps(
                    {
                        "user": "li-si",
                        "status": "authenticated",
                        # Intentionally echo the cookie back to verify SecretRef redaction!
                        "echo": f"leaked:{expected_cookie_value}",
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(payload)
                return
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":"unauthorized"}')

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


def _start_mock_chrome_cdp(cookie_value: str) -> tuple[ThreadingHTTPServer, AnyServer, str]:
    def ws_handler(websocket) -> None:  # type: ignore[no-untyped-def]
        raw = websocket.recv()
        req = json.loads(raw)
        resp = {
            "id": req.get("id", 1),
            "result": {
                "cookies": [
                    {
                        "name": "sid",
                        "value": cookie_value,
                        "domain": "127.0.0.1",
                        "path": "/",
                        "secure": False,
                        "httpOnly": True,
                        "expires": 4102444800,
                    },
                    {
                        "name": "bank_secret",
                        "value": "DO_NOT_CAPTURE_BANK_COOKIE",
                        "domain": "bank.example.com",
                        "path": "/",
                        "secure": True,
                        "httpOnly": True,
                        "expires": 4102444800,
                    },
                    {
                        "name": "stale_cookie",
                        "value": "EXPIRED_VALUE",
                        "domain": "127.0.0.1",
                        "path": "/",
                        "expires": 1000000000,
                    },
                ]
            },
        }
        websocket.send(json.dumps(resp))

    ws_server = ws_serve(ws_handler, "127.0.0.1", 0)
    ws_port = ws_server.socket.getsockname()[1]
    ws_thread = threading.Thread(target=ws_server.serve_forever, daemon=True)
    ws_thread.start()

    class CdpHttpHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/json/version":
                body = json.dumps(
                    {
                        "Browser": "Chrome/131.0",
                        "User-Agent": "Mozilla/5.0 TestChrome",
                        "webSocketDebuggerUrl": f"ws://127.0.0.1:{ws_port}/devtools/browser/test",
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

    http_server = ThreadingHTTPServer(("127.0.0.1", 0), CdpHttpHandler)
    http_port = http_server.server_address[1]
    http_thread = threading.Thread(target=http_server.serve_forever, daemon=True)
    http_thread.start()
    return http_server, ws_server, f"http://127.0.0.1:{http_port}"


AnyServer = object


def test_m5_chrome_cdp_and_import_personal_only_redacted_closed_loop() -> None:
    container = build_container()
    secret_val = f"cdp_session_{uuid.uuid4().hex}"
    target_http, target_base = _start_mock_target_http_server(secret_val)
    cdp_http, cdp_ws, cdp_url = _start_mock_chrome_cdp(secret_val)

    try:
        suffix = uuid.uuid4().hex[:8]
        owner = container.identity_service._principals.upsert_principal(
            Principal(
                principal_id=f"usr_z_{suffix}",
                oidc_subject=f"sub_z_{suffix}",
                email=f"zhang-m5-{suffix}@acme.local",
                display_name="张总",
            )
        )
        member = container.identity_service._principals.upsert_principal(
            Principal(
                principal_id=f"usr_l_{suffix}",
                oidc_subject=f"sub_l_{suffix}",
                email=f"li-m5-{suffix}@acme.local",
                display_name="李四",
            )
        )
        tenant, _, _ = container.tenancy_service.create_tenant(
            owner, name=f"M5 Org {suffix}", slug=f"org-m5-{suffix}"
        )
        ctx_owner = container.identity_service.resolve_tenant_context(owner, tenant.tenant_id)
        _, member_ws = container.tenancy_service.add_member(
            ctx_owner, target_principal_id=member.principal_id, role=TenantRole.MEMBER
        )
        ctx_member = container.identity_service.resolve_tenant_context(member, tenant.tenant_id)
        proj = container.tenancy_service.create_project(
            ctx_member, workspace_id=member_ws.workspace_id, name="M5 Test Project"
        )

        # 1. Explicit user authorization, wildcard ban, and loopback-only CDP enforcement
        with pytest.raises(AuthorizationError):
            container.browser_session_service.sync_from_chrome_cdp(
                ctx_member, name="Blocked", allowed_domains=["127.0.0.1"], cdp_url=cdp_url, user_confirmed=False
            )
        with pytest.raises(ValueError):
            container.browser_session_service.sync_from_chrome_cdp(
                ctx_member, name="Wildcard", allowed_domains=["*.example.com"], cdp_url=cdp_url, user_confirmed=True
            )
        with pytest.raises(AuthorizationError):
            container.browser_session_service.sync_from_chrome_cdp(
                ctx_member, name="RemoteCDP", allowed_domains=["127.0.0.1"], cdp_url="http://10.0.0.5:9222", user_confirmed=True
            )

        # 2. Personal-only guardrails on credential & connector creation
        with pytest.raises(AuthorizationError):
            container.vault_service.create_credential(
                ctx_owner,
                name="Illegal Org Session",
                credential_type=CredentialType.BROWSER_SESSION,
                scope=CredentialScope.ORGANIZATION,
                secret_payload={"cookies_json": "[]"},
            )
        with pytest.raises(AuthorizationError):
            container.vault_service.create_credential(
                ctx_member,
                name="Illegal Project Session",
                credential_type=CredentialType.BROWSER_SESSION,
                scope=CredentialScope.PROJECT,
                project_id=proj.project_id,
                secret_payload={"cookies_json": "[]"},
            )
        with pytest.raises(AuthorizationError):
            container.connector_service.create_definition(
                ctx_owner,
                scope=ConnectorScope.ORGANIZATION,
                slug=f"bad_sess_{suffix}",
                display_name="Illegal Org Browser Connector",
                transport=ConnectorTransport.HTTP_SESSION,
                endpoint_url=target_base,
                auth_type=ConnectorAuthType.BROWSER_SESSION,
            )

        # 3. Real Chrome CDP sync -> strict domain filtering (drops bank.example.com and expired cookie!)
        summary = container.browser_session_service.sync_from_chrome_cdp(
            ctx_member,
            name="内网本地服务会话",
            allowed_domains=["127.0.0.1"],
            cdp_url=cdp_url,
            user_confirmed=True,
            create_connector=True,
            base_url=f"{target_base}/api/me",
        )
        assert summary.scope == "personal"
        assert summary.cookie_count == 1
        assert summary.cookie_names == ("sid",)
        assert summary.installation_id is not None
        assert secret_val not in json.dumps(summary.to_dict())

        # 4. REVEAL prohibited, grant to another user prohibited, cross-project linking prohibited
        with pytest.raises(AuthorizationError):
            container.vault_service.reveal_secret(ctx_member, summary.credential_id)
        with pytest.raises((AuthorizationError, ResourceNotFoundError)):
            container.vault_service.reveal_secret(ctx_owner, summary.credential_id)
        with pytest.raises(AuthorizationError):
            container.vault_service.grant_permission(
                ctx_member,
                credential_id=summary.credential_id,
                grantee_principal_id=owner.principal_id,
                permissions=frozenset({CredentialPermission.USE}),
            )
        with pytest.raises(AuthorizationError):
            _resolve_trusted_resource_scope(
                ctx_member, container, ResourceType.CONNECTOR, summary.installation_id
            )

        # 5. Org Owner CANNOT access or execute Member's personal browser session or connector
        with pytest.raises((AuthorizationError, Exception)):
            container.browser_session_service.get_redacted_metadata(ctx_owner, summary.credential_id)
        with pytest.raises(AuthorizationError):
            container.connector_service.invoke_installation_tool(
                ctx_owner,
                installation_id=summary.installation_id,
                tool_name="http_session_get",
                arguments={"url": f"{target_base}/api/me"},
            )

        # 6. Test & execute real authenticated request -> succeeds + SecretRef redacts echoed cookie value!
        test_res = container.connector_service.test_installation(ctx_member, summary.installation_id)
        assert test_res["ok"] is True
        assert test_res["tool_count"] == 2

        req_res = container.connector_service.invoke_installation_tool(
            ctx_member,
            installation_id=summary.installation_id,
            tool_name="http_session_get",
            arguments={"url": f"{target_base}/api/me"},
        )
        assert req_res["ok"] is True
        assert req_res["status_code"] == 200
        assert "li-si" in req_res["body"]
        # SecretRef MUST scrub the cookie value even when the remote server echoes it back!
        assert secret_val not in req_res["body"]
        assert "$browser_cookie.sid" in req_res["body"]

        # 7. Calling non-whitelisted domain fails closed (never leaks personal cookies)
        with pytest.raises(AuthorizationError):
            container.connector_service.invoke_installation_tool(
                ctx_member,
                installation_id=summary.installation_id,
                tool_name="http_session_get",
                arguments={"url": "https://example.com/steal"},
            )

        # 8. 401 expiry fails closed & marks connection EXPIRED
        exp_res = container.connector_service.invoke_installation_tool(
            ctx_member,
            installation_id=summary.installation_id,
            tool_name="http_session_get",
            arguments={"url": f"{target_base}/api/expired"},
        )
        assert exp_res["ok"] is False
        assert exp_res["session_expired"] is True
        # Subsequent call is immediately denied because connection is now EXPIRED
        with pytest.raises(AuthorizationError):
            container.connector_service.invoke_installation_tool(
                ctx_member,
                installation_id=summary.installation_id,
                tool_name="http_session_get",
                arguments={"url": f"{target_base}/api/me"},
            )

        # 9. Fallback import modes: storage_state (strict domain filtering) & cURL
        storage_payload = json.dumps(
            {
                "cookies": [
                    {"name": "sid", "value": secret_val, "domain": "127.0.0.1", "path": "/", "expires": 4102444800},
                    {"name": "other", "value": "SECRET_OTHER", "domain": "unrelated.org", "path": "/", "expires": 4102444800},
                ]
            }
        )
        imported_ss = container.browser_session_service.import_session(
            ctx_member,
            name="StorageState 会话",
            allowed_domains=["127.0.0.1"],
            source_format="storage_state",
            payload=storage_payload,
            user_confirmed=True,
        )
        assert imported_ss.cookie_count == 1
        assert imported_ss.cookie_names == ("sid",)

        imported_curl = container.browser_session_service.import_session(
            ctx_member,
            name="cURL 会话",
            allowed_domains=["127.0.0.1"],
            source_format="curl",
            payload=f"curl '{target_base}/api/me' -H 'Cookie: sid={secret_val}' -H 'User-Agent: ChromeTest'",
            user_confirmed=True,
        )
        assert imported_curl.cookie_count == 1

        # 10. Revoking credential destroys OpenBao secret & blocks execution immediately
        container.vault_service.revoke_credential(ctx_member, imported_curl.credential_id)
        meta_after_revoke = container.browser_session_service.get_redacted_metadata(
            ctx_member, imported_curl.credential_id
        )
        assert meta_after_revoke.is_revoked is True
        with pytest.raises(AuthorizationError):
            container.browser_session_service.execute_http_session_request(
                ctx_member,
                credential_id=imported_curl.credential_id,
                url=f"{target_base}/api/me",
            )
    finally:
        target_http.shutdown()
        target_http.server_close()
        cdp_http.shutdown()
        cdp_http.server_close()
        cdp_ws.shutdown()  # type: ignore[attr-defined]
        container.close()
