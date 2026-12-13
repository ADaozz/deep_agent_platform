"""Unit & contract tests for lazy `web.search` (`web_search` / `web_fetch`) dynamic capability."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agent.runtime.contracts import RunEvent
from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool

from packages.contracts.capabilities import CapabilityActivationState, CapabilityStateRecord
from packages.contracts.runtime import RuntimeScope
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


def test_web_search_provider_hidden_without_api_key_and_never_leaks_secret(tmp_path: Path) -> None:
    scope = _scope(tmp_path)
    secret = "sk-test-secret-never-leak-99999"

    disabled = WebSearchCapabilityProvider(
        resolve_context=lambda _p, _t: _ctx(),
        api_key_resolver=lambda _c: None,
    )
    assert disabled.describe(scope) is None
    assert CapabilityDiscoveryService([disabled]).discover("联网搜索最新新闻", scope) == []

    enabled = WebSearchCapabilityProvider(
        resolve_context=lambda _p, _t: _ctx(),
        api_key_resolver=lambda _c: secret,
    )
    manifest = enabled.describe(scope)
    assert manifest is not None
    assert manifest.capability_id == WEB_SEARCH_CAPABILITY_ID
    assert manifest.tool_names == (WEB_SEARCH_TOOL_NAME, WEB_FETCH_TOOL_NAME)
    assert secret not in str(manifest)
    assert secret not in str(manifest.authorized_scope)

    matches = CapabilityDiscoveryService([enabled]).discover("联网搜索 Python 最新版本并抓取官网网页", scope)
    assert len(matches) == 1
    assert matches[0].manifest.capability_id == WEB_SEARCH_CAPABILITY_ID

    # Unrelated local-only prompt should not match web search.
    assert CapabilityDiscoveryService([enabled]).discover("解析本地报销规定文档", scope) == []


def test_web_search_provider_budget_revocation_and_artifact_preservation(tmp_path: Path, monkeypatch: Any) -> None:
    scope = _scope(tmp_path)
    active_key: list[str | None] = ["sk-live-key"]

    def _fake_search(api_key: str, *, trust_env: bool = False) -> Any:
        del api_key, trust_env

        def web_search(query: str) -> tuple[str, dict[str, object]]:
            """Mock web search."""
            return (
                f"Web search results for: {query}",
                {
                    "provider": "deepseek",
                    "query": query,
                    "results": [
                        {
                            "title": "PEP 719 – Python 3.13",
                            "url": "https://peps.python.org/pep-0719/",
                            "site_icon": "https://cdn.deepseek.com/site-icons/python.org",
                            "rerank_score": 2.4,
                            "authority": 4,
                            "summary": "Python 3.13 release schedule.",
                        }
                    ],
                },
            )

        return StructuredTool.from_function(
            func=web_search,
            response_format="content_and_artifact",
            handle_tool_error=True,
        )

    def _fake_fetch(api_key: str, *, trust_env: bool = False) -> Any:
        del api_key, trust_env

        def web_fetch(url: str) -> tuple[str, dict[str, object]]:
            """Mock web fetch."""
            return f"Page\n{url}\n\nHello", {"provider": "deepseek", "url": url, "title": "Page"}

        return StructuredTool.from_function(
            func=web_fetch,
            response_format="content_and_artifact",
            handle_tool_error=True,
        )

    monkeypatch.setattr("packages.platform_core.application.agent_web.build_web_search_tool", _fake_search)
    monkeypatch.setattr("packages.platform_core.application.agent_web.build_web_fetch_tool", _fake_fetch)

    provider = WebSearchCapabilityProvider(
        resolve_context=lambda _p, _t: _ctx(),
        api_key_resolver=lambda _c: active_key[0],
        max_calls=2,
    )
    record = CapabilityStateRecord(
        run_id=scope.run_id,
        branch_id=scope.branch_id,
        capability_id=WEB_SEARCH_CAPABILITY_ID,
        capability_version="1.0.0",
        activation_state=CapabilityActivationState.ACTIVATED,
        authorized_scope={"provider": "deepseek"},
        remaining_budget=2,
        tool_names=(WEB_SEARCH_TOOL_NAME, WEB_FETCH_TOOL_NAME),
    )
    tools = {t.name: t for t in provider.build_tools(scope, record)}
    assert set(tools) == {WEB_SEARCH_TOOL_NAME, WEB_FETCH_TOOL_NAME}

    # Call 1 succeeds and preserves artifact for PresentationProjector
    msg1 = tools[WEB_SEARCH_TOOL_NAME].invoke(
        {"name": WEB_SEARCH_TOOL_NAME, "args": {"query": "Python 3.13"}, "id": "tc_1", "type": "tool_call"}
    )
    assert isinstance(msg1, ToolMessage)
    assert msg1.status == "success"
    assert isinstance(msg1.artifact, dict)
    assert msg1.artifact["results"][0]["site_icon"] == "https://cdn.deepseek.com/site-icons/python.org"
    assert provider.remaining_budget(scope) == 1

    # Revoking key immediately blocks subsequent calls
    active_key[0] = None
    ok, _scope_meta, reason = provider.authorize(scope, record)
    assert ok is False and reason
    blocked = tools[WEB_FETCH_TOOL_NAME].invoke(
        {"name": WEB_FETCH_TOOL_NAME, "args": {"url": "https://example.com"}, "id": "tc_2", "type": "tool_call"}
    )
    assert isinstance(blocked, ToolMessage)
    assert "密钥" in str(blocked.content) or "撤销" in str(blocked.content)

    # Restore key, consume last budget slot, then verify exhaustion
    active_key[0] = "sk-live-key"
    msg2 = tools[WEB_FETCH_TOOL_NAME].invoke(
        {"name": WEB_FETCH_TOOL_NAME, "args": {"url": "https://example.com"}, "id": "tc_3", "type": "tool_call"}
    )
    assert msg2.status == "success"
    assert provider.remaining_budget(scope) == 0
    ok2, _, _ = provider.authorize(scope, record)
    assert ok2 is False
    over = tools[WEB_SEARCH_TOOL_NAME].invoke(
        {"name": WEB_SEARCH_TOOL_NAME, "args": {"query": "more"}, "id": "tc_4", "type": "tool_call"}
    )
    assert "上限" in str(over.content)


def test_web_search_projector_extracts_deepseek_favicons_without_leaking_scores(tmp_path: Path) -> None:
    assert approval_summary({"name": "web_search", "args": {"query": "secret"}}) == "搜索网页资料"
    assert approval_summary({"name": "web_fetch", "args": {"url": "https://example.com"}}) == "读取网页内容"
    assert approval_risk_level({"name": "web_search", "args": {}}) == "standard"

    projector = PresentationProjector(_scope(tmp_path))
    projector.on_event(RunEvent(type="tool_started", tool_call_id="w1", name="web_search", arguments={"query": "PEP 719"}))
    projector.on_event(
        RunEvent(
            type="tool_completed",
            tool_call_id="w1",
            name="web_search",
            content="Web search results for: PEP 719",
            result="Web search results for: PEP 719",
            artifact={
                "provider": "deepseek",
                "query": "PEP 719",
                "results": [
                    {
                        "title": "PEP 719 – Python 3.13 Release Schedule",
                        "url": "https://peps.python.org/pep-0719/",
                        "site_icon": "https://cdn.deepseek.com/site-icons/python.org",
                        "rerank_score": 2.11,
                        "authority": 4,
                        "summary": "Python 3.13 final was released on 2024-10-07.",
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
    assert ref["favicon"] == "https://cdn.deepseek.com/site-icons/python.org"
    assert "rerank_score" not in str(item)
    assert "authority" not in str(item)


def test_dynamic_capability_middleware_lazily_injects_web_tools_only_after_discovery(tmp_path: Path) -> None:
    scope = _scope(tmp_path)
    provider = WebSearchCapabilityProvider(
        resolve_context=lambda _p, _t: _ctx(),
        api_key_resolver=lambda _c: "sk-lazy-test",
    )
    mw = DynamicCapabilityMiddleware(scope=scope, providers=[provider])

    class _FakeRequest:
        def __init__(self, state: dict[str, Any], tools: list[Any]) -> None:
            self.state = state
            self.tools = tools
            self.system_message = None

        def override(self, **kwargs: Any) -> _FakeRequest:
            nxt = _FakeRequest(self.state, kwargs.get("tools", self.tools))
            nxt.system_message = kwargs.get("system_message", self.system_message)
            return nxt

    # Before discovery: NO web_search / web_fetch tool schema and NO web instructions!
    req_before = _FakeRequest(state={"messages": [], "_dynamic_capabilities": {}}, tools=list(mw.tools))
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
        authorized_scope={"provider": "deepseek"},
        remaining_budget=12,
        tool_names=(WEB_SEARCH_TOOL_NAME, WEB_FETCH_TOOL_NAME),
    )
    req_after = _FakeRequest(
        state={"messages": [], "_dynamic_capabilities": {WEB_SEARCH_CAPABILITY_ID: active_record.to_dict()}},
        tools=list(mw.tools),
    )
    mod_after, _ = mw._prepare_model_request(req_after)
    after_names = [t.name for t in mod_after.tools]
    assert WEB_SEARCH_TOOL_NAME in after_names
    assert WEB_FETCH_TOOL_NAME in after_names
    assert mod_after.system_message is not None
    assert "web_search" in str(mod_after.system_message.content)
