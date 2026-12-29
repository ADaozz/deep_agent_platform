"""Unit tests for HTTP scenario presets, network policy private allowlist, guarded HTTP client, and workflow DSL validation."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from agent.redaction import SecretRef

from packages.platform_core.application.browser_session_service import parse_curl_snippet
from packages.platform_core.application.http_connector_client import (
    diagnose_http_outcome,
    execute_guarded_http_request,
    host_matches_domains,
    normalize_domains,
    parse_http_response,
)
from packages.platform_core.domain.http_scenarios import get_http_scenario, list_http_scenarios
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.network_policy import validate_outbound_http_url
from packages.platform_core.domain.workflows import validate_workflow_dsl


def test_http_scenario_presets_cover_all_required_domains() -> None:
    all_presets = list_http_scenarios()
    ids = {p["scenario_id"] for p in all_presets}
    expected = {
        "xiaohongshu",
        "x_twitter",
        "douyin",
        "web_traffic",
        "ecommerce",
        "maps_reviews",
        "custom_web",
        "github_public",
        "custom_api",
    }
    assert expected.issubset(ids)

    web_ids = {p["scenario_id"] for p in list_http_scenarios(entry_group="web_collect")}
    api_ids = {p["scenario_id"] for p in list_http_scenarios(entry_group="api_request")}
    assert {"xiaohongshu", "x_twitter", "douyin", "ecommerce", "maps_reviews", "web_traffic"}.issubset(web_ids)
    assert {"github_public", "custom_api"}.issubset(api_ids)
    assert get_http_scenario("github_public").recommended_auth_mode == "none"  # type: ignore[union-attr]
    assert get_http_scenario("xiaohongshu").recommended_auth_mode == "browser_session"  # type: ignore[union-attr]


def test_network_policy_private_allowlist_never_allows_cloud_metadata() -> None:
    # Private IP blocked by default
    with pytest.raises(AuthorizationError):
        validate_outbound_http_url("http://10.20.30.40/api/v4/projects", require_resolution=False)

    # Explicitly allowlisted enterprise intranet host / CIDR passes
    ok_url = validate_outbound_http_url(
        "http://10.20.30.40/api/v4/projects",
        require_resolution=False,
        allowed_private_hosts=["10.20.0.0/16"],
    )
    assert ok_url == "http://10.20.30.40/api/v4/projects"

    # Cloud metadata (link-local 169.254.169.254) MUST remain permanently blocked even if listed!
    with pytest.raises(AuthorizationError):
        validate_outbound_http_url(
            "http://169.254.169.254/latest/meta-data/",
            require_resolution=False,
            allowed_private_hosts=["169.254.169.254", "169.254.0.0/16"],
        )


def test_domain_normalization_and_strict_subdomain_matching() -> None:
    assert normalize_domains(["https://API.GitHub.com/v1", "github.com:443"]) == ("api.github.com", "github.com")
    with pytest.raises(ValueError):
        normalize_domains(["*.github.com"])
    with pytest.raises(ValueError):
        normalize_domains([])

    assert host_matches_domains("api.github.com", ["github.com"]) is True
    assert host_matches_domains("github.com", ["github.com"]) is True
    assert host_matches_domains("evilgithub.com", ["github.com"]) is False


def test_parse_http_response_json_and_html_and_spa_diagnosis() -> None:
    parsed_json = parse_http_response('{"stars": 42, "repo": "demo"}', content_type="application/json")
    assert parsed_json["parsed_format"] == "json"
    assert parsed_json["data"] == {"stars": 42, "repo": "demo"}

    html = (
        '<!doctype html><html><head><title>示例笔记</title>'
        '<meta name="description" content="简介文本"/>'
        '<script type="application/ld+json">{"@type":"Article","name":"测试"}</script>'
        "<style>.hidden{display:none}</style></head>"
        "<body><h1>正文标题</h1><p>核心内容段落</p><script>console.log(1)</script></body></html>"
    )
    parsed_html = parse_http_response(html, content_type="text/html; charset=utf-8")
    assert parsed_html["parsed_format"] == "html_text"
    assert parsed_html["title"] == "示例笔记"
    assert parsed_html["meta"]["description"] == "简介文本"
    assert parsed_html["data"]["@type"] == "Article"
    assert "核心内容段落" in parsed_html["text"]
    assert "console.log" not in parsed_html["text"]

    # SPA empty shell detection
    spa_html = "<html><head><title>App</title></head><body><div id='root'></div><script src='/a.js'></script><script src='/b.js'></script></body></html>"
    parsed_spa = parse_http_response(spa_html, content_type="text/html")
    diag_spa = diagnose_http_outcome(
        status_code=200,
        location="",
        content_type="text/html",
        parsed=parsed_spa,
        raw_body=spa_html,
        auth_kind="browser_session",
    )
    assert diag_spa["ok"] is True
    assert diag_spa["diagnosis"] == "spa_shell_detected"
    assert diag_spa["warnings"]

    # Login redirect detection -> session_expired
    diag_redir = diagnose_http_outcome(
        status_code=302,
        location="https://x.com/i/flow/login?next=/home",
        content_type="text/html",
        parsed={"parsed_format": "text", "text": "", "meta": {}},
        raw_body="",
        auth_kind="browser_session",
    )
    assert diag_redir["ok"] is False
    assert diag_redir["session_expired"] is True
    assert diag_redir["diagnosis"] == "session_expired"


def test_parse_curl_snippet_extracts_expanded_safe_headers() -> None:
    curl = (
        "curl 'https://www.xiaohongshu.com/explore' "
        "-H 'Cookie: a1=secret_a1_val; web_session=secret_sess_val' "
        "-H 'Referer: https://www.xiaohongshu.com/' "
        "-H 'Origin: https://www.xiaohongshu.com' "
        "-H 'Accept-Language: zh-CN,zh;q=0.9' "
        "-H 'User-Agent: Mozilla/5.0' "
        "-H 'X-Random-Ignored: foo'"
    )
    cookies, headers = parse_curl_snippet(curl, allowed_domains=["www.xiaohongshu.com"])
    assert len(cookies) == 2
    assert headers["Referer"] == "https://www.xiaohongshu.com/"
    assert headers["Origin"] == "https://www.xiaohongshu.com"
    assert headers["Accept-Language"] == "zh-CN,zh;q=0.9"
    assert "X-Random-Ignored" not in headers


def test_execute_guarded_http_request_blocks_caller_auth_headers_and_redacts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLATFORM_ALLOW_LOOPBACK_TARGETS", "1")
    secret_tok = "glpat-super-secret-998877"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_GET(self) -> None:
            body = json.dumps(
                {
                    "received_auth": self.headers.get("Authorization"),
                    "received_cookie": self.headers.get("Cookie"),
                    "received_token": self.headers.get("PRIVATE-TOKEN"),
                    "received_custom": self.headers.get("X-Trace-Id"),
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        res = execute_guarded_http_request(
            url=f"http://127.0.0.1:{port}/api/v4/projects",
            method="GET",
            caller_headers={
                "Cookie": "smuggled=1",
                "Authorization": "Bearer smuggled",
                "X-Trace-Id": "trace-123",
            },
            auth_headers={"PRIVATE-TOKEN": secret_tok},
            allowed_domains=["127.0.0.1"],
            secret_refs=[SecretRef(name="gitlab.token", value=secret_tok)],
            auth_kind="http_api",
        )
        assert res["ok"] is True
        assert res["status_code"] == 200
        assert res["data"]["received_cookie"] is None
        assert res["data"]["received_auth"] is None
        assert res["data"]["received_custom"] == "trace-123"
        # Echoed secret MUST be redacted!
        assert secret_tok not in res["body"]
        assert "$gitlab.token" in res["body"]

        # Disallowed domain fails closed
        with pytest.raises(AuthorizationError):
            execute_guarded_http_request(
                url=f"http://127.0.0.1:{port}/api/v4/projects",
                allowed_domains=["api.github.com"],
            )
    finally:
        server.shutdown()
        server.server_close()


def test_workflow_dsl_validates_http_request_node_security_invariants() -> None:
    base_nodes = [
        {"id": "in1", "type": "input", "title": "输入"},
        {
            "id": "http1",
            "type": "http_request",
            "title": "采集节点",
            "http_entry_kind": "api_request",
            "http_scenario": "custom_api",
            "http_auth_mode": "connector",
            "http_url": "https://api.example.com/items?token=hardcoded123",
            "http_headers": {"Authorization": "Bearer hardcoded"},
        },
        {"id": "out1", "type": "output", "title": "输出"},
    ]
    dsl_dict = {
        "schema_version": "1.0",
        "name": "HTTP 校验测试",
        "nodes": base_nodes,
        "edges": [
            {"source": "in1", "target": "http1"},
            {"source": "http1", "target": "out1"},
        ],
    }
    _, report = validate_workflow_dsl(dsl_dict)
    codes = {i.code for i in report.issues}
    assert not report.valid
    assert "disabled_node_type" in codes

    # Even legacy public http_request nodes are now hard-blocked per disabled policy
    clean_dsl = {
        "schema_version": "1.0",
        "name": "GitHub 公开数据",
        "inputs": {"repo": {"type": "string", "required": True}},
        "nodes": [
            {"id": "in1", "type": "input", "title": "输入"},
            {
                "id": "http1",
                "type": "http_request",
                "title": "拉取仓库",
                "http_entry_kind": "api_request",
                "http_scenario": "github_public",
                "http_auth_mode": "none",
                "http_method": "GET",
                "http_url": "https://api.github.com/repos/{{inputs.repo}}",
                "http_parse_mode": "json",
            },
            {"id": "out1", "type": "output", "title": "输出"},
        ],
        "edges": [
            {"source": "in1", "target": "http1"},
            {"source": "http1", "target": "out1"},
        ],
    }
    parsed, clean_report = validate_workflow_dsl(clean_dsl)
    assert parsed is not None
    assert not clean_report.valid
    assert any(i.code == "disabled_node_type" for i in clean_report.issues)
