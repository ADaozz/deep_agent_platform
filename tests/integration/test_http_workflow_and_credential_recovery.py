"""Integration tests for HTTP API connectors, preflight checks, workflow `http_request`, and WAITING_INPUT credential recovery.

Uses real PostgreSQL 17 (RLS + Alembic 0039) + real OpenBao + real loopback HTTP & Chrome CDP mock servers.
"""

from __future__ import annotations

import base64
import json
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from websockets.sync.server import serve as ws_serve

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.platform_core.domain.connectors import (
    ConnectorAuthMode,
    ConnectorAuthType,
    ConnectorScope,
    ConnectorTransport,
)
from packages.platform_core.domain.credentials import CredentialScope, CredentialType
from packages.platform_core.domain.identity import AuthorizationError, Principal
from packages.platform_core.domain.tenancy import TenantRole
from packages.platform_core.domain.workflows import WorkflowRunStatus
from tests.integration.test_knowledge import login


def _start_mock_api_and_session_server(
    state: dict[str, str],
) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path.startswith("/api/v4/projects"):
                tok = self.headers.get("PRIVATE-TOKEN", "")
                if tok == state["gitlab_token"]:
                    body = json.dumps(
                        {
                            "project": "core-backend",
                            "visibility": "internal",
                            "echo_secret": tok,
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":"invalid_private_token"}')
                return

            if self.path.startswith("/basic/status"):
                expected = "Basic " + base64.b64encode(
                    f"{state['basic_user']}:{state['basic_pass']}".encode()
                ).decode("ascii")
                if self.headers.get("Authorization") == expected:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"ok": True, "echo": state["basic_pass"]}).encode("utf-8"))
                    return
                self.send_response(401)
                self.end_headers()
                return

            if self.path.startswith("/social/feed"):
                cookie = self.headers.get("Cookie", "")
                if f"sid={state['valid_cookie']}" in cookie:
                    html = (
                        f"<!doctype html><html><head><title>社媒精选</title></head>"
                        f"<body><article><h1>热门趋势分析</h1><p>今日高互动内容汇总 {state['valid_cookie']}</p></article></body></html>"
                    ).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(html)
                    return
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":"cookie expired"}')
                return

            if self.path.startswith("/public/repo"):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"repo": "deep-agent-platform", "stars": 999}).encode("utf-8"))
                return

            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:
            state["post_hits"] = str(int(state.get("post_hits", "0")) + 1)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"written":true}')

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


def _start_mutable_mock_cdp(state: dict[str, str]) -> tuple[ThreadingHTTPServer, object, str]:
    def ws_handler(websocket) -> None:  # type: ignore[no-untyped-def]
        raw = websocket.recv()
        req = json.loads(raw)
        resp = {
            "id": req.get("id", 1),
            "result": {
                "cookies": [
                    {
                        "name": "sid",
                        "value": state["cdp_cookie"],
                        "domain": "127.0.0.1",
                        "path": "/",
                        "secure": False,
                        "httpOnly": True,
                        "expires": 4102444800,
                    }
                ]
            },
        }
        websocket.send(json.dumps(resp))

    ws_server = ws_serve(ws_handler, "127.0.0.1", 0)
    ws_port = ws_server.socket.getsockname()[1]
    threading.Thread(target=ws_server.serve_forever, daemon=True).start()

    class CdpHttpHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            if self.path == "/json/version":
                body = json.dumps(
                    {
                        "Browser": "Chrome/132.0",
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
    threading.Thread(target=http_server.serve_forever, daemon=True).start()
    return http_server, ws_server, f"http://127.0.0.1:{http_port}"


def test_http_api_preflight_and_workflow_credential_recovery_end_to_end() -> None:
    container = build_container(PlatformSettings(allow_server_chrome_cdp=True))
    suffix = uuid.uuid4().hex[:8]
    old_cookie = f"expired_sid_{uuid.uuid4().hex}"
    fresh_cookie = f"fresh_sid_{uuid.uuid4().hex}"
    gitlab_tok = f"glpat_secret_{uuid.uuid4().hex}"
    basic_pass = f"basic_pw_{uuid.uuid4().hex}"

    server_state = {
        "gitlab_token": gitlab_tok,
        "basic_user": "ci-bot",
        "basic_pass": basic_pass,
        "valid_cookie": fresh_cookie,
        "cdp_cookie": old_cookie,
        "post_hits": "0",
    }
    target_http, target_base = _start_mock_api_and_session_server(server_state)
    cdp_http, cdp_ws, cdp_url = _start_mutable_mock_cdp(server_state)

    try:
        owner = container.identity_service._principals.upsert_principal(
            Principal(
                principal_id=f"usr_ho_{suffix}",
                oidc_subject=f"sub_ho_{suffix}",
                email=f"owner-http-{suffix}@acme.local",
                display_name="管理员",
            )
        )
        member = container.identity_service._principals.upsert_principal(
            Principal(
                principal_id=f"usr_hm_{suffix}",
                oidc_subject=f"sub_hm_{suffix}",
                email=f"member-http-{suffix}@acme.local",
                display_name="业务成员",
            )
        )
        tenant, _owner_ws, _ = container.tenancy_service.create_tenant(
            owner, name=f"HTTP Org {suffix}", slug=f"org-http-{suffix}"
        )
        ctx_owner = container.identity_service.resolve_tenant_context(owner, tenant.tenant_id)
        _, member_ws = container.tenancy_service.add_member(
            ctx_owner, target_principal_id=member.principal_id, role=TenantRole.MEMBER
        )
        ctx_member = container.identity_service.resolve_tenant_context(member, tenant.tenant_id)

        # 1. Organization-shared HTTP API connector with custom PRIVATE-TOKEN header (enterprise GitLab ready)
        svc_cred = container.vault_service.create_credential(
            ctx_owner,
            name="内网 GitLab Service Token",
            credential_type=CredentialType.API_KEY,
            scope=CredentialScope.ORGANIZATION,
            secret_payload={"api_key": gitlab_tok},
        )
        gitlab_def = container.connector_service.create_definition(
            ctx_owner,
            scope=ConnectorScope.ORGANIZATION,
            slug=f"gitlab_api_{suffix}",
            display_name="内网 GitLab API",
            description="组织共享 GitLab API 连接器",
            transport=ConnectorTransport.HTTP_API,
            endpoint_url=f"{target_base}/api/v4/projects",
            auth_type=ConnectorAuthType.API_KEY,
            api_key_header="PRIVATE-TOKEN",
            oauth_config={"allowed_domains": ["127.0.0.1"], "probe_url": f"{target_base}/api/v4/projects"},
        )
        gitlab_inst = container.connector_service.create_installation(
            ctx_owner,
            definition_id=gitlab_def.definition_id,
            scope=ConnectorScope.ORGANIZATION,
            auth_mode=ConnectorAuthMode.ORG_SERVICE_IDENTITY,
            service_credential_id=svc_cred.credential_id,
        )
        gitlab_test = container.connector_service.test_installation(ctx_member, gitlab_inst.installation_id)
        assert gitlab_test["ok"] is True
        assert gitlab_test["status_code"] == 200

        gitlab_call = container.connector_service.invoke_installation_tool(
            ctx_member,
            installation_id=gitlab_inst.installation_id,
            tool_name="http_api_get",
            arguments={"url": f"{target_base}/api/v4/projects"},
        )
        assert gitlab_call["ok"] is True
        assert gitlab_call["data"]["project"] == "core-backend"
        assert gitlab_tok not in gitlab_call["body"]

        # Verify credential binding projection surfaces the organization service connector!
        bindings = container.connector_service.list_credential_bindings(ctx_owner)
        assert svc_cred.credential_id in bindings
        assert bindings[svc_cred.credential_id][0]["installation_id"] == gitlab_inst.installation_id

        # 2. Personal Basic-auth HTTP API connector
        basic_def = container.connector_service.create_definition(
            ctx_member,
            scope=ConnectorScope.PERSONAL,
            slug=f"basic_api_{suffix}",
            display_name="Basic 认证接口",
            transport=ConnectorTransport.HTTP_API,
            endpoint_url=f"{target_base}/basic/status",
            auth_type=ConnectorAuthType.BASIC,
            oauth_config={"allowed_domains": ["127.0.0.1"]},
        )
        basic_inst = container.connector_service.create_installation(
            ctx_member,
            definition_id=basic_def.definition_id,
            scope=ConnectorScope.PERSONAL,
            auth_mode=ConnectorAuthMode.PERSONAL_SECRET,
        )
        container.connector_service.connect_personal(
            ctx_member,
            installation_id=basic_inst.installation_id,
            secret_payload={"username": "ci-bot", "password": basic_pass},
            account_label="ci-bot",
        )
        basic_res = container.connector_service.invoke_installation_tool(
            ctx_member,
            installation_id=basic_inst.installation_id,
            tool_name="http_api_get",
            arguments={"url": f"{target_base}/basic/status"},
        )
        assert basic_res["ok"] is True
        assert basic_pass not in basic_res["body"]

        # 3. Preflight checks: missing_connector & public_ready
        pf_missing = container.connector_service.preflight_http_access(
            ctx_member,
            scenario_id="xiaohongshu",
            workflow_visibility="personal",
            run_live_test=False,
        )
        assert pf_missing["status"] == "missing_connector"
        assert pf_missing["recommended_action"] == "add_credential"

        pf_public = container.connector_service.preflight_http_access(
            ctx_member,
            scenario_id="github_public",
            workflow_visibility="personal",
            run_live_test=False,
        )
        assert pf_public["status"] == "public_ready"
        assert pf_public["recommended_action"] == "none"

        # 4. Sync personal Chrome session (initially with expired/old cookie -> will trigger 401 at runtime!)
        sess_summary = container.browser_session_service.sync_from_chrome_cdp(
            ctx_member,
            name="个人社媒 Chrome 会话",
            allowed_domains=["127.0.0.1"],
            cdp_url=cdp_url,
            user_confirmed=True,
            create_connector=True,
            base_url=f"{target_base}/social/feed",
        )
        assert sess_summary.installation_id is not None

        # Shared org workflow preflight MUST reject/isolate personal Chrome session!
        pf_shared = container.connector_service.preflight_http_access(
            ctx_member,
            connector_id=sess_summary.installation_id,
            workflow_visibility="tenant",
            run_live_test=False,
        )
        assert pf_shared["status"] == "forbidden"
        assert any(
            c["installation_id"] == sess_summary.installation_id
            for c in pf_shared["scope_restricted_candidates"]
        )

        # Shared org workflow validation MUST reject binding personal Chrome session!
        bad_shared_dsl = {
            "schema_version": "1.0",
            "name": "非法绑定个人会话的组织流程",
            "nodes": [
                {"id": "in1", "type": "input", "title": "输入"},
                {
                    "id": "http1",
                    "type": "http_request",
                    "title": "社媒抓取",
                    "http_entry_kind": "web_collect",
                    "http_auth_mode": "connector",
                    "connector_id": sess_summary.installation_id,
                    "http_url": f"{target_base}/social/feed",
                },
                {"id": "out1", "type": "output", "title": "输出"},
            ],
            "edges": [{"source": "in1", "target": "http1"}, {"source": "http1", "target": "out1"}],
        }
        _, shared_report = container.workflow_service.validate_dsl(ctx_owner, bad_shared_dsl, visibility="tenant")
        assert not shared_report.valid
        assert any(i.code == "unauthorized_connector" for i in shared_report.issues)

        # 5. Personal workflow: upstream code node -> http_request (Chrome session) -> output
        wf_dsl = {
            "schema_version": "1.0",
            "name": "社媒采集与凭证恢复闭环测试",
            "nodes": [
                {"id": "in1", "type": "input", "title": "输入"},
                {
                    "id": "prep1",
                    "type": "code",
                    "title": "准备参数",
                    "code": "def main(inputs, nodes, state):\n    return {'output': 'prepared', 'tag': 'daily'}\n",
                },
                {
                    "id": "fetch1",
                    "type": "http_request",
                    "title": "采集社媒页",
                    "http_entry_kind": "web_collect",
                    "http_scenario": "custom_web",
                    "http_auth_mode": "connector",
                    "connector_id": sess_summary.installation_id,
                    "http_method": "GET",
                    "http_url": f"{target_base}/social/feed",
                    "http_parse_mode": "html_text",
                },
                {
                    "id": "out1",
                    "type": "output",
                    "title": "汇总结果",
                    "artifact_type": "text",
                    "instruction": "{{nodes.prep1.tag}} | {{nodes.fetch1.title}} | {{nodes.fetch1.text}}",
                },
            ],
            "edges": [
                {"source": "in1", "target": "prep1"},
                {"source": "prep1", "target": "fetch1"},
                {"source": "fetch1", "target": "out1"},
            ],
        }
        wf, report = container.workflow_service.create_workflow(
            ctx_member,
            workspace_id=member_ws.workspace_id,
            visibility="personal",
            dsl=wf_dsl,
        )
        assert report.valid

        # Start run -> upstream `prep1` completes, `fetch1` hits 401 -> pauses in WAITING_INPUT (credential_recovery)!
        run = container.workflow_service.start_run(
            ctx_member, wf.workflow_id, trigger_type="manual", execute_inline=True
        )
        run_after_pause, nodes_after_pause = container.workflow_service.get_run_detail(ctx_member, run.workflow_run_id)
        by_id = {n.node_id: n for n in nodes_after_pause}
        assert run_after_pause.status == WorkflowRunStatus.WAITING_INPUT
        assert by_id["prep1"].status == WorkflowRunStatus.COMPLETED
        assert by_id["prep1"].attempt == 1
        assert by_id["fetch1"].status == WorkflowRunStatus.WAITING_INPUT
        assert by_id["fetch1"].pending_interaction is not None
        assert by_id["fetch1"].pending_interaction["kind"] == "credential_recovery"
        assert by_id["fetch1"].pending_interaction["reason"] == "session_expired"
        assert by_id["out1"].status == WorkflowRunStatus.PENDING

        # Attention Center MUST project a critical `connector_auth` item for this paused workflow!
        open_items, _ = container.attention.sync_and_list_open(ctx_member, record_events=False)
        recovery_att = [i for i in open_items if i.reason_code == "workflow_credential_recovery" and i.workflow_run_id == run.workflow_run_id]
        assert len(recovery_att) == 1
        assert recovery_att[0].type == "connector_auth"
        assert recovery_att[0].severity == "critical"
        assert recovery_att[0].installation_id == sess_summary.installation_id

        # Recovering BEFORE refreshing Chrome session MUST fail (connection is expired & probe fails)!
        with pytest.raises((AuthorizationError, ValueError)):
            container.workflow_service.recover_node_credential(
                ctx_member, run.workflow_run_id, "fetch1", execute_inline=True
            )

        # Simulate user re-logging in Chrome -> refresh session in-place (rotates credential & reactivates connection!)
        server_state["cdp_cookie"] = fresh_cookie
        refreshed = container.browser_session_service.refresh_session_from_cdp(
            ctx_member,
            credential_id=sess_summary.credential_id,
            installation_id=sess_summary.installation_id,
            cdp_url=cdp_url,
            user_confirmed=True,
        )
        assert refreshed.credential_id == sess_summary.credential_id
        assert refreshed.cookie_count == 1

        # Now recover in-place -> live probe passes -> resumes ONLY `fetch1` & `out1` without re-running `prep1`!
        rec_res = container.workflow_service.recover_node_credential(
            ctx_member, run.workflow_run_id, "fetch1", execute_inline=True
        )
        assert rec_res["test_result"]["ok"] is True

        run_done, nodes_done = container.workflow_service.get_run_detail(ctx_member, run.workflow_run_id)
        done_by_id = {n.node_id: n for n in nodes_done}
        assert run_done.status == WorkflowRunStatus.COMPLETED
        assert done_by_id["prep1"].attempt == 1  # Upstream completed node NOT re-executed!
        assert done_by_id["fetch1"].status == WorkflowRunStatus.COMPLETED
        assert done_by_id["fetch1"].output_data["title"] == "社媒精选"
        assert "热门趋势分析" in done_by_id["fetch1"].output_text
        assert fresh_cookie not in done_by_id["fetch1"].output_text  # SecretRef redacted!
        assert done_by_id["out1"].status == WorkflowRunStatus.COMPLETED
        assert "daily | 社媒精选" in done_by_id["out1"].output_text

        # 6. Public no-auth request + dry-run POST guard in test mode
        pub_wf_dsl = {
            "schema_version": "1.0",
            "name": "公开接口与写操作试运行拦截",
            "nodes": [
                {"id": "in1", "type": "input", "title": "输入"},
                {
                    "id": "get_pub",
                    "type": "http_request",
                    "title": "公开拉取",
                    "http_entry_kind": "api_request",
                    "http_scenario": "github_public",
                    "http_auth_mode": "none",
                    "http_method": "GET",
                    "http_url": f"{target_base}/public/repo",
                    "http_parse_mode": "json",
                },
                {
                    "id": "post_write",
                    "type": "http_request",
                    "title": "写入回调",
                    "http_entry_kind": "api_request",
                    "http_scenario": "custom_api",
                    "http_auth_mode": "none",
                    "http_method": "POST",
                    "http_url": f"{target_base}/write",
                    "http_body_type": "json",
                    "http_body": '{"repo": "{{nodes.get_pub.data.repo}}"}',
                },
                {"id": "out1", "type": "output", "title": "输出"},
            ],
            "edges": [
                {"source": "in1", "target": "get_pub"},
                {"source": "get_pub", "target": "post_write"},
                {"source": "post_write", "target": "out1"},
            ],
        }
        pub_wf, pub_rep = container.workflow_service.create_workflow(
            ctx_member, workspace_id=member_ws.workspace_id, visibility="personal", dsl=pub_wf_dsl
        )
        assert pub_rep.valid
        test_run = container.workflow_service.start_run(
            ctx_member, pub_wf.workflow_id, trigger_type="test", execute_inline=True
        )
        _, test_nodes = container.workflow_service.get_run_detail(ctx_member, test_run.workflow_run_id)
        t_by_id = {n.node_id: n for n in test_nodes}
        assert t_by_id["get_pub"].status == WorkflowRunStatus.COMPLETED
        assert t_by_id["get_pub"].output_data["data"]["stars"] == 999
        assert t_by_id["post_write"].status == WorkflowRunStatus.COMPLETED
        assert t_by_id["post_write"].output_data["dry_run"] is True
        assert server_state["post_hits"] == "0"  # POST was safely intercepted in test mode!
    finally:
        target_http.shutdown()
        target_http.server_close()
        cdp_http.shutdown()
        cdp_http.server_close()
        cdp_ws.shutdown()  # type: ignore[attr-defined]
        container.close()


def test_http_rest_api_endpoints_end_to_end() -> None:
    """Verify all new HTTP REST endpoints via FastAPI TestClient against real PostgreSQL + OpenBao."""
    fresh_cookie = f"api_fresh_{uuid.uuid4().hex}"
    old_cookie = f"api_old_{uuid.uuid4().hex}"
    state = {
        "gitlab_token": "tok_unused",
        "basic_user": "u",
        "basic_pass": "p",
        "valid_cookie": fresh_cookie,
        "cdp_cookie": old_cookie,
        "post_hits": "0",
    }
    target_http, target_base = _start_mock_api_and_session_server(state)
    cdp_http, cdp_ws, cdp_url = _start_mutable_mock_cdp(state)
    container = build_container(PlatformSettings(allow_server_chrome_cdp=True, enable_dev_auth=True))
    app = create_app(container=container)

    try:
        with TestClient(app) as client:
            ws_id = login(client)

            # 1. GET /connectors/http-scenarios
            r_sc = client.get("/api/v1/connectors/http-scenarios")
            assert r_sc.status_code == 200, r_sc.text
            sc_ids = {item["scenario_id"] for item in r_sc.json()}
            assert {"xiaohongshu", "x_twitter", "douyin", "github_public", "custom_api"}.issubset(sc_ids)

            # 2. GET /credentials/browser-session/cdp-status
            r_cdp = client.get("/api/v1/credentials/browser-session/cdp-status", params={"cdp_url": cdp_url})
            assert r_cdp.status_code == 200, r_cdp.text
            assert r_cdp.json()["reachable"] is True

            # 3. Sync expired Chrome session via REST -> verify /credentials returns enriched browser_meta + bindings
            r_sync = client.post(
                "/api/v1/credentials/browser-session/sync-cdp",
                json={
                    "name": "REST 社媒会话",
                    "allowed_domains": ["127.0.0.1"],
                    "cdp_url": cdp_url,
                    "user_confirmed": True,
                    "create_connector": True,
                    "base_url": f"{target_base}/social/feed",
                },
            )
            assert r_sync.status_code == 201, r_sync.text
            synced = r_sync.json()
            cred_id = synced["credential_id"]
            inst_id = synced["installation_id"]

            r_creds = client.get("/api/v1/credentials")
            assert r_creds.status_code == 200
            matched_cred = next(c for c in r_creds.json() if c["credential_id"] == cred_id)
            assert matched_cred["browser_meta"]["cookie_count"] == 1
            assert len(matched_cred["bindings"]) == 1
            assert matched_cred["bindings"][0]["installation_id"] == inst_id

            # 4. POST /connectors/http-preflight detects session_expired via live probe
            r_pf = client.post(
                "/api/v1/connectors/http-preflight",
                json={"connector_id": inst_id, "workflow_visibility": "personal", "run_live_test": True},
            )
            assert r_pf.status_code == 200, r_pf.text
            assert r_pf.json()["status"] == "session_expired"
            assert r_pf.json()["recommended_action"] == "refresh_chrome_session"

            # 5. Create workflow & start run -> pauses in WAITING_INPUT -> refresh via REST -> recover-credential via REST!
            r_wf = client.post(
                "/api/v1/workflows",
                json={
                    "workspace_id": ws_id,
                    "visibility": "personal",
                    "dsl": {
                        "schema_version": "1.0",
                        "name": "REST HTTP 恢复测试",
                        "nodes": [
                            {"id": "in1", "type": "input", "title": "输入"},
                            {
                                "id": "http1",
                                "type": "http_request",
                                "title": "社媒接口",
                                "http_entry_kind": "web_collect",
                                "http_auth_mode": "connector",
                                "connector_id": inst_id,
                                "http_url": f"{target_base}/social/feed",
                                "http_parse_mode": "html_text",
                            },
                            {"id": "out1", "type": "output", "title": "输出", "artifact_type": "text"},
                        ],
                        "edges": [
                            {"source": "in1", "target": "http1"},
                            {"source": "http1", "target": "out1"},
                        ],
                    },
                },
            )
            assert r_wf.status_code == 201, r_wf.text
            wf_id = r_wf.json()["workflow_id"]

            r_run = client.post(
                f"/api/v1/workflows/{wf_id}/runs",
                json={"trigger_type": "manual", "execute_inline": True},
            )
            assert r_run.status_code == 201, r_run.text
            run_data = r_run.json()
            assert run_data["status"] == "WAITING_INPUT"
            run_id = run_data["workflow_run_id"]

            # Refresh Chrome session via POST /credentials/browser-session/refresh
            state["cdp_cookie"] = fresh_cookie
            r_ref = client.post(
                "/api/v1/credentials/browser-session/refresh",
                json={
                    "mode": "cdp",
                    "credential_id": cred_id,
                    "installation_id": inst_id,
                    "cdp_url": cdp_url,
                    "user_confirmed": True,
                    "run_test": True,
                },
            )
            assert r_ref.status_code == 200, r_ref.text
            assert r_ref.json()["test_result"]["ok"] is True

            # Resume paused node via POST /workflow-runs/{run_id}/nodes/http1/recover-credential
            r_rec = client.post(
                f"/api/v1/workflow-runs/{run_id}/nodes/http1/recover-credential",
                json={"connector_id": inst_id, "execute_inline": True},
            )
            assert r_rec.status_code == 200, r_rec.text
            rec_body = r_rec.json()
            assert rec_body["status"] == "COMPLETED"
            http_node = next(n for n in rec_body["nodes"] if n["node_id"] == "http1")
            assert http_node["metrics"]["http_status"] == 200
            assert fresh_cookie not in http_node["output_text"]
    finally:
        target_http.shutdown()
        target_http.server_close()
        cdp_http.shutdown()
        cdp_http.server_close()
        cdp_ws.shutdown()  # type: ignore[attr-defined]
        container.close()
