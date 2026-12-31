"""Unit & contract tests for lazy `web.search` (`web_search` / `web_fetch`) Parallel AI MCP capability."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from agent.runtime.contracts import RunEvent
from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool, ToolException
from langgraph.prebuilt.tool_node import ToolCallRequest

from packages.contracts.capabilities import CapabilityActivationState, CapabilityStateRecord
from packages.contracts.runtime import RuntimeScope
from packages.platform_core.adapters.parallel_web import (
    DEFAULT_PARALLEL_MCP_URL,
    ParallelWebMcpClient,
    build_parallel_web_tools,
)
from packages.platform_core.application.agent_web import (
    WEB_FETCH_TOOL_NAME,
    WEB_SEARCH_CAPABILITY_ID,
    WEB_SEARCH_TOOL_NAME,
    WebSearchCapabilityProvider,
)
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.runtime_adapter.dynamic_capabilities import (
    CapabilityDiscoveryService,
    DynamicCapabilityMiddleware,
)
from packages.runtime_adapter.event_projector import (
    PresentationProjector,
    approval_risk_level,
    approval_summary,
    project_run_trace,
)


def _scope(tmp_path: Path) -> RuntimeScope:
    return RuntimeScope(
        tenant_id="ten_web",
        principal_id="usr_web",
        workspace_id="ws_web",
        conversation_id="conv_web",
        branch_id="br_web",
        runtime_thread_id="thr_web",
        run_id="run_web",
        workspace_root=tmp_path,
    )


def _ctx() -> TenantContext:
    return TenantContext(tenant_id="ten_web", principal_id="usr_web", role=TenantRole.ORG_ADMIN)


def test_web_search_provider_supports_anonymous_access_respects_toggle_and_never_leaks_secret(tmp_path: Path) -> None:
    scope = _scope(tmp_path)
    secret = "parallel-optional-secret-99999"

    disabled = WebSearchCapabilityProvider(
        resolve_context=lambda _p, _t: _ctx(),
        enabled_resolver=lambda _c: False,
    )
    assert disabled.describe(scope) is None
    assert CapabilityDiscoveryService([disabled]).discover("联网搜索最新新闻", scope) == []

    # Enabled anonymously by default (no API key required)
    anonymous = WebSearchCapabilityProvider(
        resolve_context=lambda _p, _t: _ctx(),
        enabled_resolver=lambda _c: True,
        api_key_resolver=lambda _c: secret,
    )
    manifest = anonymous.describe(scope)
    assert manifest is not None
    assert manifest.capability_id == WEB_SEARCH_CAPABILITY_ID
    assert manifest.tool_names == (WEB_SEARCH_TOOL_NAME, WEB_FETCH_TOOL_NAME)
    assert manifest.authorized_scope["provider"] == "parallel"
    assert manifest.authorized_scope["mcp_url"] == DEFAULT_PARALLEL_MCP_URL
    assert secret not in str(manifest)
    assert secret not in str(manifest.authorized_scope)

    matches = CapabilityDiscoveryService([anonymous]).discover("联网搜索 Python 最新版本并抓取官网网页", scope)
    assert len(matches) == 1
    assert matches[0].manifest.capability_id == WEB_SEARCH_CAPABILITY_ID

    # Unrelated local-only prompt should not match web search.
    assert CapabilityDiscoveryService([anonymous]).discover("解析本地报销规定文档", scope) == []


def test_parallel_mcp_streamable_http_handshake_tools_and_rate_limit(monkeypatch: Any) -> None:
    seen_calls: list[dict[str, Any]] = []
    attempt_counter = {"search": 0, "rate": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        method = body.get("method")
        seen_calls.append({"method": method, "headers": dict(request.headers), "body": body})

        if method == "initialize":
            sse = (
                "event: message\n"
                + f"data: {json.dumps({'jsonrpc': '2.0', 'id': body['id'], 'result': {'protocolVersion': '2025-03-26', 'capabilities': {}}})}\n\n"
            )
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream", "mcp-session-id": "mcp_sess_1"},
                text=sse,
            )
        if method == "notifications/initialized":
            return httpx.Response(202, text="")

        assert request.headers.get("mcp-session-id") == "mcp_sess_1"
        params = body.get("params", {})
        tool_name = params.get("name")
        args = params.get("arguments", {})

        if tool_name == "web_search":
            if args.get("objective") == "trigger-rate-limit":
                attempt_counter["rate"] += 1
                return httpx.Response(429, headers={"retry-after": "0.1"}, text="rate limited")
            attempt_counter["search"] += 1
            payload = {
                "jsonrpc": "2.0",
                "id": body["id"],
                "result": {
                    "isError": False,
                    "structuredContent": {
                        "search_id": "search_123",
                        "session_id": "par_sess_99",
                        "results": [
                            {
                                "url": "https://docs.python.org/3/",
                                "title": "Python 3.13 Documentation",
                                "publish_date": "2026-10-25",
                                "excerpts": ["Python 3.13.18 is the latest maintenance release."],
                            }
                        ],
                    },
                },
            }
            return httpx.Response(200, headers={"content-type": "application/json"}, json=payload)

        if tool_name == "web_fetch":
            assert args.get("session_id") == "par_sess_99"
            payload = {
                "jsonrpc": "2.0",
                "id": body["id"],
                "result": {
                    "isError": False,
                    "structuredContent": {
                        "extract_id": "ext_1",
                        "session_id": "par_sess_99",
                        "results": [
                            {
                                "url": "https://docs.python.org/3/",
                                "title": "Python 3.13 Documentation",
                                "publish_date": None,
                                "excerpts": ["Official Python 3 documentation overview."],
                            }
                        ],
                        "errors": [],
                    },
                },
            }
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text=f"data: {json.dumps(payload)}\n\n",
            )

        raise AssertionError(f"Unexpected tool call: {tool_name}")

    transport = httpx.MockTransport(handler)
    real_client = httpx.Client

    def _patched_client(*args: Any, **kwargs: Any) -> httpx.Client:
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    monkeypatch.setattr("packages.platform_core.adapters.parallel_web.httpx.Client", _patched_client)
    monkeypatch.setattr("packages.platform_core.adapters.parallel_web.time.sleep", lambda _s: None)

    search_tool, fetch_tool = build_parallel_web_tools()
    msg_search = search_tool.invoke(
        {
            "name": WEB_SEARCH_TOOL_NAME,
            "args": {"objective": "Find Python 3.13 latest version", "search_queries": ["Python 3.13 release"]},
            "id": "tc_p1",
            "type": "tool_call",
        }
    )
    assert msg_search.status == "success"
    assert "Python 3.13.18" in str(msg_search.content)
    assert msg_search.artifact["provider"] == "parallel"
    assert msg_search.artifact["results"][0]["url"] == "https://docs.python.org/3/"
    # No Authorization header sent in anonymous mode
    assert "authorization" not in seen_calls[0]["headers"]

    # web_fetch reuses session_id from previous web_search call and rejects unsafe URLs
    msg_fetch = fetch_tool.invoke(
        {
            "name": WEB_FETCH_TOOL_NAME,
            "args": {"urls": ["https://docs.python.org/3/"], "objective": "Python docs overview"},
            "id": "tc_p2",
            "type": "tool_call",
        }
    )
    assert msg_fetch.status == "success"
    assert "Official Python 3 documentation overview." in str(msg_fetch.content)
    assert msg_fetch.artifact["provider"] == "parallel"

    bad_fetch = fetch_tool.invoke(
        {
            "name": WEB_FETCH_TOOL_NAME,
            "args": {"urls": ["ftp://user:pass@example.com/file"]},
            "id": "tc_p3",
            "type": "tool_call",
        }
    )
    assert "HTTP/HTTPS" in str(bad_fetch.content)

    # 429 rate-limit retries once then surfaces clean Chinese rate-limit message
    client = ParallelWebMcpClient()
    with pytest.raises(ToolException, match="限流"):
        client.call_tool("web_search", {"objective": "trigger-rate-limit", "search_queries": ["limit"]})
    assert attempt_counter["rate"] == 2


@pytest.mark.asyncio
async def test_web_search_provider_budget_disable_and_artifact_preservation(tmp_path: Path) -> None:
    scope = _scope(tmp_path)
    active_enabled: list[bool] = [True]

    def _fake_builder(*, mcp_url: str, api_key: str | None = None, trust_env: bool = False) -> tuple[Any, Any]:
        del mcp_url, api_key, trust_env

        def web_search(objective: str, search_queries: list[str] | None = None) -> tuple[str, dict[str, object]]:
            """Mock web search."""
            return (
                f"Web search results for: {objective}",
                {
                    "provider": "parallel",
                    "objective": objective,
                    "search_queries": search_queries or [objective],
                    "results": [
                        {
                            "title": "PEP 719 – Python 3.13",
                            "url": "https://peps.python.org/pep-0719/",
                            "snippet": "Python 3.13 release schedule.",
                            "excerpts": ["Python 3.13 release schedule."],
                        }
                    ],
                },
            )

        def web_fetch(urls: list[str]) -> tuple[str, dict[str, object]]:
            """Mock web fetch."""
            return f"Page\n{urls[0]}\n\nHello", {"provider": "parallel", "urls": urls, "results": [{"url": urls[0], "title": "Page", "excerpts": ["Hello"]}]}

        return (
            StructuredTool.from_function(func=web_search, response_format="content_and_artifact", handle_tool_error=True),
            StructuredTool.from_function(func=web_fetch, response_format="content_and_artifact", handle_tool_error=True),
        )

    provider = WebSearchCapabilityProvider(
        resolve_context=lambda _p, _t: _ctx(),
        enabled_resolver=lambda _c: active_enabled[0],
        max_calls=2,
        tool_builder=_fake_builder,
    )
    record = CapabilityStateRecord(
        run_id=scope.run_id,
        branch_id=scope.branch_id,
        capability_id=WEB_SEARCH_CAPABILITY_ID,
        capability_version="1.0.0",
        activation_state=CapabilityActivationState.ACTIVATED,
        authorized_scope={"provider": "parallel"},
        remaining_budget=2,
        tool_names=(WEB_SEARCH_TOOL_NAME, WEB_FETCH_TOOL_NAME),
    )
    tools = {t.name: t for t in provider.build_tools(scope, record)}
    assert set(tools) == {WEB_SEARCH_TOOL_NAME, WEB_FETCH_TOOL_NAME}

    msg1 = tools[WEB_SEARCH_TOOL_NAME].invoke(
        {"name": WEB_SEARCH_TOOL_NAME, "args": {"objective": "Python 3.13"}, "id": "tc_1", "type": "tool_call"}
    )
    assert isinstance(msg1, ToolMessage)
    assert msg1.status == "success"
    assert isinstance(msg1.artifact, dict)
    assert msg1.artifact["provider"] == "parallel"
    assert provider.remaining_budget(scope) == 1

    # Disabling policy immediately blocks subsequent calls
    active_enabled[0] = False
    ok, _scope_meta, reason = provider.authorize(scope, record)
    assert ok is False and reason
    blocked = tools[WEB_FETCH_TOOL_NAME].invoke(
        {"name": WEB_FETCH_TOOL_NAME, "args": {"urls": ["https://example.com"]}, "id": "tc_2", "type": "tool_call"}
    )
    assert isinstance(blocked, ToolMessage)
    assert "禁用" in str(blocked.content) or "未开启" in str(blocked.content)

    # Restore enable flag, consume last budget slot, then verify exhaustion
    active_enabled[0] = True
    middleware = DynamicCapabilityMiddleware(scope=scope, providers=[provider])
    request = ToolCallRequest(
        tool_call={"name": WEB_FETCH_TOOL_NAME, "args": {"urls": ["https://example.com"]}, "id": "tc_3", "type": "tool_call"},
        tool=None, state={}, runtime=None,
    )
    result = await middleware.awrap_tool_call(request, lambda resolved: resolved.tool.ainvoke(resolved.tool_call))
    [msg2] = result.update["messages"]
    assert msg2.status == "success" and msg2.artifact["provider"] == "parallel"
    assert provider.remaining_budget(scope) == 0
    assert result.update["_dynamic_capabilities"][WEB_SEARCH_CAPABILITY_ID]["activation_state"] == "deactivated"
    modified, _ = middleware._prepare_model_request(_FakeModelRequest(state=result.update, tools=[]))
    assert not modified.tools
    over = tools[WEB_SEARCH_TOOL_NAME].invoke(
        {"name": WEB_SEARCH_TOOL_NAME, "args": {"objective": "more"}, "id": "tc_4", "type": "tool_call"}
    )
    assert "上限" in str(over.content)


def test_web_search_projector_extracts_parallel_excerpts_cleanly(tmp_path: Path) -> None:
    assert approval_summary({"name": "web_search", "args": {"objective": "secret"}}) == "搜索网页资料"
    assert approval_summary({"name": "web_fetch", "args": {"urls": ["https://example.com"]}}) == "读取网页内容"
    assert approval_risk_level({"name": "web_search", "args": {}}) == "standard"

    projector = PresentationProjector(_scope(tmp_path))
    projector.on_event(RunEvent(type="tool_started", tool_call_id="w1", name="web_search", arguments={"objective": "PEP 719"}))
    projector.on_event(
        RunEvent(
            type="tool_completed",
            tool_call_id="w1",
            name="web_search",
            content="Web search results for: PEP 719",
            result="Web search results for: PEP 719",
            artifact={
                "provider": "parallel",
                "search_id": "search_1",
                "results": [
                    {
                        "title": "PEP 719 – Python 3.13 Release Schedule",
                        "url": "https://peps.python.org/pep-0719/",
                        "publish_date": "2024-10-07",
                        "excerpts": ["Python 3.13 final was released   on 2024-10-07."],
                    }
                ],
            },
        )
    )

    trace = project_run_trace(projector.events, is_active=False)
    assert len(trace) == 1
    item = trace[0]
    assert item["kind"] == "search"
    assert item["search_kind"] == "web"
    assert item["summary"] == "已搜索 1 个网页来源"
    assert len(item["source_refs"]) == 1
    ref = item["source_refs"][0]
    assert ref["url"] == "https://peps.python.org/pep-0719/"
    assert ref["snippet"] == "Python 3.13 final was released on 2024-10-07."


class _FakeModelRequest:
    def __init__(self, state: dict[str, Any], tools: list[Any]) -> None:
        self.state = state
        self.tools = tools
        self.system_message = None

    def override(self, **kwargs: Any) -> _FakeModelRequest:
        nxt = _FakeModelRequest(self.state, kwargs.get("tools", self.tools))
        nxt.system_message = kwargs.get("system_message", self.system_message)
        return nxt


def test_dynamic_capability_middleware_lazily_injects_web_tools_only_after_discovery(tmp_path: Path) -> None:
    scope = _scope(tmp_path)
    provider = WebSearchCapabilityProvider(
        resolve_context=lambda _p, _t: _ctx(),
        enabled_resolver=lambda _c: True,
        always_active=False,
    )
    mw = DynamicCapabilityMiddleware(scope=scope, providers=[provider])
    discover_desc = mw.tools[0].description
    assert "web_search" in discover_desc and "web_fetch" in discover_desc

    # Disabled or blocked capabilities MUST NOT appear in discover_tools description.
    disabled_mw = DynamicCapabilityMiddleware(
        scope=scope,
        providers=[
            WebSearchCapabilityProvider(
                resolve_context=lambda _p, _t: _ctx(),
                enabled_resolver=lambda _c: False,
                always_active=False,
            )
        ],
    )
    assert "web_search" not in disabled_mw.tools[0].description
    blocked_mw = DynamicCapabilityMiddleware(
        scope=replace(scope, blocked_tool_patterns=("web_search",)),
        providers=[provider],
    )
    assert "web_search" not in blocked_mw.tools[0].description
    assert "web_fetch" in blocked_mw.tools[0].description

    # Before discovery: NO web_search / web_fetch tool schema and NO web instructions!
    req_before = _FakeModelRequest(state={"messages": [], "_dynamic_capabilities": {}}, tools=list(mw.tools))
    mod_before, _ = mw._prepare_model_request(req_before)
    before_names = [t.name for t in mod_before.tools]
    assert "discover_tools" in before_names
    assert WEB_SEARCH_TOOL_NAME not in before_names
    assert WEB_FETCH_TOOL_NAME not in before_names
    assert mod_before.system_message is None

    # After discovery activates web.search: BOTH web_search & web_fetch + instructions injected!
    active_record = CapabilityStateRecord(
        run_id=scope.run_id,
        branch_id=scope.branch_id,
        capability_id=WEB_SEARCH_CAPABILITY_ID,
        capability_version="1.0.0",
        activation_state=CapabilityActivationState.ACTIVATED,
        authorized_scope={"provider": "parallel"},
        remaining_budget=12,
        tool_names=(WEB_SEARCH_TOOL_NAME, WEB_FETCH_TOOL_NAME),
    )
    req_after = _FakeModelRequest(
        state={"messages": [], "_dynamic_capabilities": {WEB_SEARCH_CAPABILITY_ID: active_record.to_dict()}},
        tools=list(mw.tools),
    )
    mod_after, _ = mw._prepare_model_request(req_after)
    after_names = [t.name for t in mod_after.tools]
    assert WEB_SEARCH_TOOL_NAME in after_names
    assert WEB_FETCH_TOOL_NAME in after_names
    assert mod_after.system_message is not None
    assert "web_search" in str(mod_after.system_message.content)


def test_dynamic_capability_middleware_eagerly_exposes_web_tools_on_turn_one_and_respects_policy(tmp_path: Path) -> None:
    scope = _scope(tmp_path)
    calls: list[str] = []

    def _fake_builder(*, mcp_url: str, api_key: str | None = None, trust_env: bool = False) -> tuple[Any, Any]:
        del mcp_url, api_key, trust_env

        def web_search(objective: str) -> tuple[str, dict[str, object]]:
            """Mock web search."""
            calls.append(objective)
            return f"hits:{objective}", {"provider": "parallel", "results": []}

        def web_fetch(urls: list[str]) -> tuple[str, dict[str, object]]:
            """Mock web fetch."""
            return f"page:{urls[0]}", {"provider": "parallel", "results": []}

        return (
            StructuredTool.from_function(func=web_search, response_format="content_and_artifact", handle_tool_error=True),
            StructuredTool.from_function(func=web_fetch, response_format="content_and_artifact", handle_tool_error=True),
        )

    provider = WebSearchCapabilityProvider(
        resolve_context=lambda _p, _t: _ctx(),
        enabled_resolver=lambda _c: True,
        max_calls=3,
        tool_builder=_fake_builder,
    )
    assert provider.always_active is True
    mw = DynamicCapabilityMiddleware(scope=scope, providers=[provider])

    # Turn 1 injects web_search + web_fetch + WEB_SEARCH_INSTRUCTIONS immediately without discover_tools.
    req = _FakeModelRequest(state={"messages": [], "_dynamic_capabilities": {}}, tools=list(mw.tools))
    mod, updates = mw._prepare_model_request(req)
    names = [t.name for t in mod.tools]
    assert WEB_SEARCH_TOOL_NAME in names
    assert WEB_FETCH_TOOL_NAME in names
    assert mod.system_message is not None and "web_search" in str(mod.system_message.content)
    assert WEB_SEARCH_CAPABILITY_ID in updates

    # Direct Turn-1 execution via wrap_tool_call succeeds even without prior checkpoint state.
    class _FakeToolReq:
        def __init__(self, name: str, args: dict[str, Any], state: dict[str, Any]) -> None:
            self.tool_call = {"id": "tc_eager", "name": name, "args": args, "type": "tool_call"}
            self.state = state
            self.tool = None

        def override(self, **kwargs: Any) -> _FakeToolReq:
            nxt = _FakeToolReq(self.tool_call["name"], self.tool_call["args"], self.state)
            nxt.tool = kwargs.get("tool", self.tool)
            return nxt

    result = mw.wrap_tool_call(
        _FakeToolReq(WEB_SEARCH_TOOL_NAME, {"objective": "Python latest version"}, {"_dynamic_capabilities": {}}),
        lambda resolved: resolved.tool.invoke(resolved.tool_call),
    )
    assert calls == ["Python latest version"]
    assert provider.remaining_budget(scope) == 2
    assert result is not None

    # Policy enforcement: blocked_tool_patterns excludes web_search and rejects direct execution.
    blocked_scope = replace(scope, blocked_tool_patterns=("web_search",))
    blocked_mw = DynamicCapabilityMiddleware(scope=blocked_scope, providers=[provider])
    mod_blocked, _ = blocked_mw._prepare_model_request(
        _FakeModelRequest(state={"messages": [], "_dynamic_capabilities": {}}, tools=list(blocked_mw.tools))
    )
    blocked_names = [t.name for t in mod_blocked.tools]
    assert WEB_SEARCH_TOOL_NAME not in blocked_names
    assert WEB_FETCH_TOOL_NAME in blocked_names
    denied = blocked_mw.wrap_tool_call(
        _FakeToolReq(WEB_SEARCH_TOOL_NAME, {"objective": "x"}, {"_dynamic_capabilities": {}}),
        lambda _r: pytest.fail("blocked tool must not run"),
    )
    assert isinstance(denied, ToolMessage) and denied.status == "error"

    # Policy enforcement: enabled_resolver=False suppresses Turn-1 injection completely.
    disabled_mw = DynamicCapabilityMiddleware(
        scope=scope,
        providers=[WebSearchCapabilityProvider(resolve_context=lambda _p, _t: _ctx(), enabled_resolver=lambda _c: False)],
    )
    mod_disabled, updates_disabled = disabled_mw._prepare_model_request(
        _FakeModelRequest(state={"messages": [], "_dynamic_capabilities": {}}, tools=list(disabled_mw.tools))
    )
    assert [t.name for t in mod_disabled.tools] == ["discover_tools"]
    assert updates_disabled == {}
