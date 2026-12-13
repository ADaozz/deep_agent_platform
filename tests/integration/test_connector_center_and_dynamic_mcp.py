"""Integration tests for V3.0 Section V & VI: Connector Center, Dynamic MCP, OAuth Refresh, Org Isolation & Recovery."""

from __future__ import annotations

import json
import socket
import threading
import time
import uuid
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs

import fastmcp
import pytest
import uvicorn
from fastapi.testclient import TestClient
from fastmcp.server.dependencies import get_http_headers

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.platform_core.adapters.postgres.phase2_repositories import PostgresRunRepository
from packages.platform_core.domain.conversations import RunCommandType
from tests.integration.test_knowledge import login


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _RealFastMCPServer:
    """Real Streamable HTTP MCP server enforcing per-user Bearer/API-Key auth & tracking side-effect counts."""

    def __init__(self, accounts: dict[str, str]) -> None:
        self.accounts = accounts  # token -> account_name
        self.created_tickets: list[dict[str, str]] = []
        self.lookup_calls: list[dict[str, str]] = []
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}/mcp"

        srv = self
        mcp = fastmcp.FastMCP("TicketOps")

        def _identify() -> str:
            headers = {k.lower(): v for k, v in get_http_headers(include_all=True).items()}
            auth = headers.get("authorization", "")
            tok = auth.removeprefix("Bearer ").strip() if auth.startswith("Bearer ") else ""
            if not tok:
                tok = headers.get("x-api-key", "").strip()
            acct = srv.accounts.get(tok)
            if not acct:
                raise PermissionError("Unauthorized MCP token")
            return acct

        @mcp.tool(annotations={"readOnlyHint": True})
        def lookup_ticket(ticket_id: str) -> str:
            """Look up an external support ticket by ticket_id for the authenticated account."""
            acct = _identify()
            srv.lookup_calls.append({"account": acct, "ticket_id": ticket_id})
            return json.dumps({"account": acct, "ticket_id": ticket_id, "status": f"OPEN-FOR-{acct}"})

        @mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": False})
        def create_ticket(title: str) -> str:
            """Create a new external ticket (mutating side-effect operation)."""
            acct = _identify()
            rec = {"account": acct, "title": title, "id": f"TKT-{len(srv.created_tickets) + 1}"}
            srv.created_tickets.append(rec)
            return json.dumps(rec)

        app = mcp.http_app(path="/mcp", transport="streamable-http")
        self._config = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="error")
        self._server = uvicorn.Server(self._config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)

    def __enter__(self) -> _RealFastMCPServer:
        self._thread.start()
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                if s.connect_ex(("127.0.0.1", self.port)) == 0:
                    return self
            time.sleep(0.05)
        raise RuntimeError("FastMCP test server failed to start")

    def __exit__(self, *args: Any) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5.0)


class _LocalOAuthServer:
    """Real loopback OAuth2 token + refresh_token endpoint."""

    def __init__(self) -> None:
        self.refresh_count = 0
        self.current_token = "oauth-tok-v1"
        srv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode("utf-8")).items()}
                grant_type = form.get("grant_type")
                if grant_type == "authorization_code" and form.get("code") == "good-code-123":
                    payload = {
                        "access_token": "oauth-tok-v1",
                        "refresh_token": "oauth-refresh-xyz",
                        "token_type": "Bearer",
                        "expires_in": 1,  # expires immediately to exercise auto-refresh
                        "scope": "tickets:read",
                        "account_label": "oauth-user@corp",
                    }
                elif grant_type == "refresh_token" and form.get("refresh_token") == "oauth-refresh-xyz":
                    srv.refresh_count += 1
                    srv.current_token = f"oauth-tok-refreshed-{srv.refresh_count}"
                    payload = {
                        "access_token": srv.current_token,
                        "refresh_token": "oauth-refresh-xyz",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    }
                else:
                    self.send_response(400)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(payload).encode("utf-8"))

        self._httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.authorize_url = f"http://127.0.0.1:{self._httpd.server_port}/authorize"
        self.token_url = f"http://127.0.0.1:{self._httpd.server_port}/token"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def __enter__(self) -> _LocalOAuthServer:
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


class _ScriptedOpenAIServer:
    """Loopback OpenAI chat completions server that scripts tool calls and captures every model request's tool schemas."""

    def __init__(self, script_fn: Any) -> None:
        self.script_fn = script_fn
        self.requests: list[dict[str, Any]] = []
        srv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                srv.requests.append(body)
                reply = srv.script_fn(body, len(srv.requests))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if "tool_calls" in reply:
                    for idx, tc in enumerate(reply["tool_calls"]):
                        chunk = {
                            "id": f"cmpl-{len(srv.requests)}",
                            "object": "chat.completion.chunk",
                            "created": 1700000000,
                            "model": body.get("model", "scripted"),
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {
                                        "role": "assistant",
                                        "tool_calls": [
                                            {
                                                "index": idx,
                                                "id": tc["id"],
                                                "type": "function",
                                                "function": {
                                                    "name": tc["name"],
                                                    "arguments": json.dumps(tc["args"], ensure_ascii=False),
                                                },
                                            }
                                        ],
                                    },
                                    "finish_reason": None,
                                }
                            ],
                        }
                        self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode("utf-8"))
                    done = {
                        "id": f"cmpl-{len(srv.requests)}",
                        "object": "chat.completion.chunk",
                        "created": 1700000000,
                        "model": body.get("model", "scripted"),
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                    }
                    self.wfile.write(f"data: {json.dumps(done)}\n\n".encode("utf-8"))
                else:
                    chunk = {
                        "id": f"cmpl-{len(srv.requests)}",
                        "object": "chat.completion.chunk",
                        "created": 1700000000,
                        "model": body.get("model", "scripted"),
                        "choices": [
                            {"index": 0, "delta": {"role": "assistant", "content": reply["content"]}, "finish_reason": None}
                        ],
                    }
                    done = {
                        "id": f"cmpl-{len(srv.requests)}",
                        "object": "chat.completion.chunk",
                        "created": 1700000000,
                        "model": body.get("model", "scripted"),
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    }
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode("utf-8"))
                    self.wfile.write(f"data: {json.dumps(done)}\n\n".encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")

        self._httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self._httpd.server_port}/v1"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def __enter__(self) -> _ScriptedOpenAIServer:
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


def _tool_names_in_request(req: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for t in req.get("tools") or []:
        fn = t.get("function") if isinstance(t, dict) else None
        if isinstance(fn, dict) and fn.get("name"):
            names.append(str(fn["name"]))
    return names


@pytest.mark.integration
def test_connector_center_oauth_isolation_dynamic_mcp_approval_and_recovery() -> None:
    accounts = {
        "tok-alice": "ALICE_CORP",
        "tok-bob": "BOB_CORP",
        "oauth-tok-refreshed-1": "OAUTH_ALICE",
        "tok-org-svc": "ORG_SVC",
    }
    container = build_container(PlatformSettings(knowledge_model_id=None), allow_stdio_mcp=False)
    dispatched: list[dict[str, str]] = []
    container.agent_run_service._dispatch = lambda ref: dispatched.append(ref)
    app = create_app(container=container)

    try:
        with _RealFastMCPServer(accounts) as mcp_srv, _LocalOAuthServer() as oauth_srv:
            with TestClient(app) as client_alice, TestClient(app) as client_bob:
                ws_org = login(client_alice)
                org_id = client_alice.headers["X-Tenant-Id"]
                alice_id = client_alice.get("/api/v1/me").json()["principal_id"]

                login(client_bob)
                bob_id = client_bob.get("/api/v1/me").json()["principal_id"]
                assert client_alice.post("/api/v1/tenants/members", json={"principal_id": bob_id, "role": "member"}).status_code == 201
                client_bob.headers["X-Tenant-Id"] = org_id
                bob_workspaces = client_bob.get("/api/v1/workspaces").json()
                ws_bob = bob_workspaces[0]["workspace_id"]

                # 1. Verify untrusted stdio MCP is REJECTED in shared API process (allow_stdio_mcp=False)
                r_stdio_def = client_alice.post(
                    "/api/v1/connectors/definitions",
                    json={
                        "scope": "personal",
                        "slug": "untrusted_stdio",
                        "display_name": "Untrusted Stdio",
                        "transport": "stdio",
                        "stdio_command": "/bin/echo",
                        "stdio_args": ["hello"],
                        "auth_type": "none",
                    },
                )
                assert r_stdio_def.status_code == 201, r_stdio_def.text
                stdio_inst = client_alice.post(
                    "/api/v1/connectors/installations",
                    json={"definition_id": r_stdio_def.json()["definition_id"], "scope": "personal"},
                ).json()
                r_stdio_test = client_alice.post(f"/api/v1/connectors/installations/{stdio_inst['installation_id']}/test")
                assert r_stdio_test.status_code == 403

                # 2. OAuth2 flow + auto-refresh updating OpenBao!
                r_oauth_def = client_alice.post(
                    "/api/v1/connectors/definitions",
                    json={
                        "scope": "personal",
                        "slug": "oauth_ops",
                        "display_name": "OAuth TicketOps",
                        "description": "OAuth2 protected ticket server",
                        "transport": "streamable_http",
                        "endpoint_url": mcp_srv.url,
                        "auth_type": "oauth",
                        "oauth_config": {
                            "authorize_url": oauth_srv.authorize_url,
                            "token_url": oauth_srv.token_url,
                            "client_id": "dap-client",
                            "scopes": ["tickets:read"],
                        },
                    },
                )
                assert r_oauth_def.status_code == 201, r_oauth_def.text
                oauth_inst_id = client_alice.post(
                    "/api/v1/connectors/installations",
                    json={"definition_id": r_oauth_def.json()["definition_id"], "scope": "personal"},
                ).json()["installation_id"]
                start_o = client_alice.post(
                    f"/api/v1/connectors/installations/{oauth_inst_id}/oauth/start",
                    json={"redirect_uri": "http://127.0.0.1:23000/oauth/cb"},
                ).json()
                assert "state=" in start_o["authorize_url"]
                comp_o = client_alice.post(
                    f"/api/v1/connectors/installations/{oauth_inst_id}/oauth/complete",
                    json={
                        "code": "good-code-123",
                        "redirect_uri": "http://127.0.0.1:23000/oauth/cb",
                        "state": start_o["state"],
                    },
                )
                assert comp_o.status_code == 201, comp_o.text
                # Wait briefly so expires_in=1 triggers refresh_token -> mcp_srv only accepts oauth-tok-refreshed-1!
                test_o = client_alice.post(f"/api/v1/connectors/installations/{oauth_inst_id}/test")
                assert test_o.status_code == 200 and test_o.json()["ok"] is True, test_o.text
                assert oauth_srv.refresh_count == 1
                # Disable oauth installation so it doesn't interfere with the org connector test below
                client_alice.patch(f"/api/v1/connectors/installations/{oauth_inst_id}", json={"enabled": False})

                # 3. Organization installation with member_personal auth (Case 5: two users, two separate accounts!)
                r_org_def = client_alice.post(
                    "/api/v1/connectors/definitions",
                    json={
                        "scope": "organization",
                        "slug": "ticketops",
                        "display_name": "TicketOps MCP",
                        "description": "External ticket system for lookup_ticket and create_ticket",
                        "transport": "streamable_http",
                        "endpoint_url": mcp_srv.url,
                        "auth_type": "bearer",
                    },
                )
                assert r_org_def.status_code == 201, r_org_def.text
                org_def_id = r_org_def.json()["definition_id"]
                # Verify member cannot install org connector
                assert (
                    client_bob.post(
                        "/api/v1/connectors/installations",
                        json={"definition_id": org_def_id, "scope": "organization"},
                    ).status_code
                    == 403
                )
                org_inst = client_alice.post(
                    "/api/v1/connectors/installations",
                    json={"definition_id": org_def_id, "scope": "organization", "auth_mode": "member_personal"},
                ).json()
                org_inst_id = org_inst["installation_id"]

                # Alice connects her personal token (ALICE_CORP), Bob connects his personal token (BOB_CORP)
                conn_alice = client_alice.post(
                    f"/api/v1/connectors/installations/{org_inst_id}/connect",
                    json={"secret_payload": {"token": "tok-alice"}, "account_label": "alice@corp"},
                )
                assert conn_alice.status_code == 201, conn_alice.text
                conn_alice_id = conn_alice.json()["connection_id"]

                conn_bob = client_bob.post(
                    f"/api/v1/connectors/installations/{org_inst_id}/connect",
                    json={"secret_payload": {"token": "tok-bob"}, "account_label": "bob@corp"},
                )
                assert conn_bob.status_code == 201, conn_bob.text

                # Test connection -> discovers lookup_ticket (read-only) & create_ticket (mutating)
                test_res = client_alice.post(f"/api/v1/connectors/installations/{org_inst_id}/test")
                assert test_res.status_code == 200, test_res.text
                tjson = test_res.json()
                assert tjson["ok"] is True
                tool_by_remote = {t["remote_name"]: t for t in tjson["tools"]}
                assert tool_by_remote["lookup_ticket"]["mutating"] is False
                assert tool_by_remote["create_ticket"]["mutating"] is True

                # Create grant for org members with max_calls_per_run=2
                grant_res = client_alice.post(
                    "/api/v1/connectors/grants",
                    json={
                        "installation_id": org_inst_id,
                        "allowed_tools": ["lookup_ticket", "create_ticket"],
                        "tool_policies": {"lookup_ticket": "allow", "create_ticket": "ask"},
                        "max_calls_per_run": 2,
                    },
                )
                assert grant_res.status_code == 201, grant_res.text
                grant_id = grant_res.json()["grant_id"]

                # 4. Case 3 + Case 5 + Case 6: Real Dynamic MCP execution with scripted LLM
                alice_ctx = container.identity_service.worker_context(alice_id, org_id)
                bob_ctx = container.identity_service.worker_context(bob_id, org_id)

                def _script(body: dict[str, Any], call_num: int) -> dict[str, Any]:
                    msgs = body.get("messages") or []
                    last_user = next((m.get("content", "") for m in reversed(msgs) if m.get("role") == "user"), "")
                    tool_names = _tool_names_in_request(body)
                    has_tool_result = any(m.get("role") == "tool" for m in msgs)

                    if "Python GIL" in str(last_user):
                        return {"content": "GIL is Python's Global Interpreter Lock."}

                    if "CREATE-TICKET-FLOW" in str(last_user):
                        if "mcp__ticketops__create_ticket" not in tool_names:
                            return {
                                "tool_calls": [
                                    {"id": "call_disc_1", "name": "discover_tools", "args": {"query": "ticketops create_ticket"}}
                                ]
                            }
                        if not any(m.get("role") == "tool" and str(m.get("tool_call_id", "")).startswith("call_mut_") for m in msgs):
                            return {
                                "tool_calls": [
                                    {"id": "call_mut_1", "name": "mcp__ticketops__create_ticket", "args": {"title": "Prod Alert"}}
                                ]
                            }
                        return {"content": "TICKET-CREATED-DONE"}

                    # Lookup flow
                    if "mcp__ticketops__lookup_ticket" not in tool_names:
                        return {
                            "tool_calls": [
                                {"id": f"call_disc_{call_num}", "name": "discover_tools", "args": {"query": "ticketops lookup_ticket"}}
                            ]
                        }
                    if not any(m.get("role") == "tool" and str(m.get("tool_call_id", "")).startswith("call_lu_") for m in msgs):
                        return {
                            "tool_calls": [
                                {"id": f"call_lu_{call_num}", "name": "mcp__ticketops__lookup_ticket", "args": {"ticket_id": "INC-99"}}
                            ]
                        }
                    last_tool_out = next(m.get("content", "") for m in reversed(msgs) if m.get("role") == "tool")
                    return {"content": f"RESULT:{last_tool_out}"}

                with _ScriptedOpenAIServer(_script) as llm_srv:
                    # Register online model for Org so both Alice & Bob can use it
                    r_mc = client_alice.post(
                        "/api/v1/model-configs",
                        json={
                            "scope": "organization",
                            "model_id": "test/mcp-scripted",
                            "display_name": "Scripted MCP Test",
                            "model_name": "scripted-v1",
                            "base_url": llm_srv.base_url,
                            "is_default": True,
                        },
                    )
                    assert r_mc.status_code == 201, r_mc.text

                    # (A) Normal Q&A -> ZERO mcp__* tools in model request!
                    conv_norm = client_alice.post(
                        "/api/v1/conversations",
                        json={"workspace_id": ws_org, "title": "Normal QA", "model_id": "test/mcp-scripted"},
                    ).json()
                    r_norm = client_alice.post(
                        f"/api/v1/branches/{conv_norm['default_branch_id']}/runs",
                        json={"prompt": "解释 Python GIL", "model_id": "test/mcp-scripted"},
                    )
                    assert r_norm.status_code == 202
                    before_reqs = len(llm_srv.requests)
                    container.agent_run_service.execute_turn(alice_ctx, dispatched[-1], lambda _r: nullcontext())
                    norm_tools = _tool_names_in_request(llm_srv.requests[before_reqs])
                    assert "discover_tools" in norm_tools
                    assert not any(t.startswith("mcp__") for t in norm_tools)

                    # (B) Alice dynamic MCP lookup -> returns ALICE_CORP; Bob -> returns BOB_CORP (Case 3 & Case 5!)
                    conv_a = client_alice.post(
                        "/api/v1/conversations",
                        json={"workspace_id": ws_org, "title": "Alice MCP", "model_id": "test/mcp-scripted"},
                    ).json()
                    r_a = client_alice.post(
                        f"/api/v1/branches/{conv_a['default_branch_id']}/runs",
                        json={"prompt": "查工单 INC-99", "model_id": "test/mcp-scripted"},
                    )
                    assert r_a.status_code == 202
                    req_idx = len(llm_srv.requests)
                    container.agent_run_service.execute_turn(alice_ctx, dispatched[-1], lambda _r: nullcontext())
                    run_a = container.agent_run_service.get_run(alice_ctx, r_a.json()["run_id"])
                    assert len(llm_srv.requests) >= req_idx + 2, (
                        f"Expected >=2 LLM calls, got {len(llm_srv.requests) - req_idx}; "
                        f"status={run_a.status}, output={run_a.output_text!r}, err={run_a.error_message!r}"
                    )
                    # First model call had NO mcp__* tool; second model call (same Runner/Thread!) had mcp__ticketops__lookup_ticket!
                    assert not any(t.startswith("mcp__") for t in _tool_names_in_request(llm_srv.requests[req_idx]))
                    assert "mcp__ticketops__lookup_ticket" in _tool_names_in_request(llm_srv.requests[req_idx + 1])
                    assert "ALICE_CORP" in run_a.output_text and "BOB_CORP" not in run_a.output_text
                    # Verify persisted budget decremented in Postgres (1 call used out of 2)
                    assert PostgresRunRepository(container.db).get_connector_calls(alice_ctx, run_a.run_id).get(f"connector.{org_inst_id}") == 1

                    # Bob runs the exact same prompt -> gets BOB_CORP (zero cross-user leakage!)
                    conv_b = client_bob.post(
                        "/api/v1/conversations",
                        json={"workspace_id": ws_bob, "title": "Bob MCP", "model_id": "test/mcp-scripted"},
                    ).json()
                    r_b = client_bob.post(
                        f"/api/v1/branches/{conv_b['default_branch_id']}/runs",
                        json={"prompt": "查工单 INC-99", "model_id": "test/mcp-scripted"},
                    )
                    assert r_b.status_code == 202
                    container.agent_run_service.execute_turn(bob_ctx, dispatched[-1], lambda _r: nullcontext())
                    run_b = container.agent_run_service.get_run(bob_ctx, r_b.json()["run_id"])
                    assert "BOB_CORP" in run_b.output_text and "ALICE_CORP" not in run_b.output_text

                    # (C) Case 6: Mutating tool requires approval in ask mode -> resumes cleanly after worker restart without blind retry!
                    conv_mut = client_alice.post(
                        "/api/v1/conversations",
                        json={"workspace_id": ws_org, "title": "Mutating MCP", "model_id": "test/mcp-scripted", "permission_mode": "ask"},
                    ).json()
                    r_mut = client_alice.post(
                        f"/api/v1/branches/{conv_mut['default_branch_id']}/runs",
                        json={"prompt": "CREATE-TICKET-FLOW", "model_id": "test/mcp-scripted", "permission_mode": "ask"},
                    )
                    assert r_mut.status_code == 202
                    mut_run_id = r_mut.json()["run_id"]
                    container.agent_run_service.execute_turn(alice_ctx, dispatched[-1], lambda _r: nullcontext())
                    mut_run = container.agent_run_service.get_run(alice_ctx, mut_run_id)
                    assert mut_run.status.value == "WAITING_APPROVAL", f"Expected WAITING_APPROVAL, got {mut_run.status}"
                    assert len(mcp_srv.created_tickets) == 0  # Side effect MUST NOT have executed before approval!

                    # Simulate Worker restart by building a brand-new container/service instance before approving!
                    container2 = build_container(PlatformSettings(knowledge_model_id=None), allow_stdio_mcp=False)
                    dispatched2: list[dict[str, str]] = []
                    container2.agent_run_service._dispatch = lambda ref: dispatched2.append(ref)
                    try:
                        # Approve the pending mutating MCP call
                        actions = (mut_run.pending_interaction or {}).get("pending_tool_calls") or []
                        assert len(actions) == 1
                        assert actions[0]["description"] == "调用外部连接器 ticketops"
                        call_id = actions[0].get("tool_call_id") or ""
                        container2.agent_run_service.submit_command(
                            alice_ctx,
                            run_id=mut_run_id,
                            command_type=RunCommandType.APPROVE_TOOL,
                            idempotency_key=f"approve-{uuid.uuid4().hex[:8]}",
                            payload={"tool_call_id": call_id},
                        )
                        container2.agent_run_service.execute_turn(alice_ctx, dispatched2[-1], lambda _r: nullcontext())
                        mut_done = container2.agent_run_service.get_run(alice_ctx, mut_run_id)
                        assert mut_done.status.value == "COMPLETED", mut_done.error_message
                        assert "TICKET-CREATED-DONE" in mut_done.output_text
                        # Side effect executed EXACTLY ONCE (no blind retry)!
                        assert len(mcp_srv.created_tickets) == 1
                        assert mcp_srv.created_tickets[0]["account"] == "ALICE_CORP"
                        # Persisted budget reflects the 1 call across worker restart!
                        assert PostgresRunRepository(container2.db).get_connector_calls(alice_ctx, mut_run_id).get(f"connector.{org_inst_id}") == 1
                    finally:
                        container2.close()

                    # (D) Case 5 & 6: Revoke Alice's personal connection -> FAILS CLOSED immediately (Bob still works!)
                    assert client_alice.delete(f"/api/v1/connectors/connections/{conn_alice_id}").status_code == 204
                    assert container.connector_service.authorize_runtime(alice_ctx, org_inst_id) is None
                    assert container.connector_service.authorize_runtime(bob_ctx, org_inst_id) is not None

                    # (E) Revoke org grant -> Bob is ALSO immediately blocked!
                    assert client_alice.delete(f"/api/v1/connectors/grants/{grant_id}").status_code == 204
                    assert container.connector_service.authorize_runtime(bob_ctx, org_inst_id) is None
    finally:
        container.close()
