"""Parallel AI Streamable HTTP MCP adapter for web_search and web_fetch."""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Mapping
from contextlib import suppress
from typing import Annotated, Any
from urllib.parse import urlsplit

import httpx
from agent.runtime.cancellation import get_cancel_context
from langchain_core.tools import BaseTool, StructuredTool, ToolException
from pydantic import Field

DEFAULT_PARALLEL_MCP_URL = "https://mcp.parallel.ai/mcp"
MCP_PROTOCOL_VERSION = "2025-03-26"
WEB_TIMEOUT_SECONDS = 30.0
MAX_WEB_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_RATE_LIMIT_RETRIES = 1
MAX_RETRY_WAIT_SECONDS = 3.0
MAX_EXCERPT_CHARS_PER_RESULT = 1800
MAX_TOTAL_TEXT_CHARS = 24000


def _validate_http_url(url: str) -> str:
    cleaned = (url or "").strip()
    try:
        parsed = urlsplit(cleaned)
        valid = (
            bool(cleaned)
            and len(cleaned) <= 8192
            and parsed.scheme in {"http", "https"}
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and not any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned)
        )
        _ = parsed.port
    except ValueError:
        valid = False
    if not valid:
        raise ToolException("web_fetch 仅支持有效的 HTTP/HTTPS 公开网页地址（不能包含凭证或空白控制字符）。")
    return cleaned


class _ClientCancelAdapter:
    __slots__ = ("_client",)

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def cancel_execution(self) -> None:
        with suppress(Exception):
            self._client.close()


def _extract_snippet(item: Mapping[str, Any]) -> str:
    candidates: list[str] = []
    for key in ("snippet", "summary", "description"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            candidates.append(val.strip())
            break
    if not candidates:
        excerpts = item.get("excerpts")
        if isinstance(excerpts, list):
            for ex in excerpts:
                if isinstance(ex, str) and ex.strip():
                    candidates.append(ex.strip())
                    break
    if not candidates and isinstance(item.get("full_content"), str) and item["full_content"].strip():
        candidates.append(item["full_content"].strip())
    if not candidates:
        return ""
    collapsed = re.sub(r"\s+", " ", candidates[0]).strip()
    return collapsed[:320]


def _truncate_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return f"{text[: max(0, limit - 1)].rstrip()}…"


def _is_rate_limit_message(text: str) -> bool:
    lower = text.lower()
    return "429" in lower or "rate limit" in lower or "too many requests" in lower


class ParallelWebMcpClient:
    """Thread-safe Streamable HTTP MCP client for Parallel AI's web tools."""

    def __init__(
        self,
        *,
        mcp_url: str = DEFAULT_PARALLEL_MCP_URL,
        api_key: str | None = None,
        trust_env: bool = False,
        timeout: float = WEB_TIMEOUT_SECONDS,
    ) -> None:
        self._mcp_url = (mcp_url or DEFAULT_PARALLEL_MCP_URL).strip()
        self._api_key = (api_key or "").strip() or None
        self._trust_env = trust_env
        self._timeout = timeout
        self._lock = threading.Lock()
        self._mcp_session_id: str | None = None
        self._parallel_session_id: str | None = None
        self._req_id = 0

    @property
    def parallel_session_id(self) -> str | None:
        return self._parallel_session_id

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
        }
        if self._mcp_session_id:
            headers["Mcp-Session-Id"] = self._mcp_session_id
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    @staticmethod
    def _parse_mcp_response(resp: httpx.Response, *, expected_id: int) -> dict[str, Any]:
        if len(resp.content) > MAX_WEB_RESPONSE_BYTES:
            raise ToolException(f"Parallel 联网检索失败：响应体积超过 {MAX_WEB_RESPONSE_BYTES} 字节限制。")
        ct = (resp.headers.get("content-type") or "").lower()
        if "text/event-stream" in ct:
            messages: list[dict[str, Any]] = []
            for raw_line in resp.text.splitlines():
                if not raw_line.startswith("data:"):
                    continue
                payload = raw_line[5:].strip()
                if not payload or payload == "[DONE]":
                    continue
                try:
                    parsed = json.loads(payload)
                except ValueError:
                    continue
                if isinstance(parsed, dict):
                    messages.append(parsed)
            for msg in messages:
                if msg.get("id") == expected_id:
                    return msg
            for msg in reversed(messages):
                if "result" in msg or "error" in msg:
                    return msg
            raise ToolException("Parallel 联网检索失败：未收到有效的 MCP 响应消息。")
        try:
            data = resp.json()
        except ValueError:
            raise ToolException("Parallel 联网检索失败：响应格式无效。") from None
        if not isinstance(data, dict):
            raise ToolException("Parallel 联网检索失败：响应格式无效。")
        return data

    def _initialize_session(self, client: httpx.Client) -> None:
        self._mcp_session_id = None
        init_id = self._next_id()
        resp = client.post(
            self._mcp_url,
            headers=self._headers(),
            json={
                "jsonrpc": "2.0",
                "id": init_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "deep-agent-platform", "version": "0.1.0"},
                },
            },
        )
        resp.raise_for_status()
        sid = (resp.headers.get("mcp-session-id") or "").strip()
        if sid:
            self._mcp_session_id = sid
        msg = self._parse_mcp_response(resp, expected_id=init_id)
        if "error" in msg:
            err_msg = msg["error"].get("message") if isinstance(msg["error"], Mapping) else str(msg["error"])
            raise ToolException(f"Parallel MCP 初始化失败：{err_msg}")
        with suppress(httpx.HTTPError):
            client.post(
                self._mcp_url,
                headers=self._headers(),
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )

    @staticmethod
    def _wait_for_retry(resp: httpx.Response, cancel_ctx: Any) -> None:
        raw_retry = (resp.headers.get("retry-after") or "").strip()
        delay = 1.0
        if raw_retry:
            try:
                delay = float(raw_retry)
            except ValueError:
                delay = 1.0
        delay = max(0.2, min(delay, MAX_RETRY_WAIT_SECONDS))
        deadline = time.monotonic() + delay
        while time.monotonic() < deadline:
            if cancel_ctx is not None and cancel_ctx.cancelled:
                raise ToolException("联网检索已取消。")
            time.sleep(min(0.2, max(0.0, deadline - time.monotonic())))

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        cancel_ctx = get_cancel_context()
        if cancel_ctx is not None and cancel_ctx.cancelled:
            raise ToolException("联网检索已取消。")

        with self._lock:
            try:
                with httpx.Client(
                    timeout=self._timeout,
                    follow_redirects=False,
                    trust_env=self._trust_env,
                ) as client:
                    adapter = _ClientCancelAdapter(client)
                    if cancel_ctx is not None:
                        cancel_ctx.register_process(adapter)
                    try:
                        rate_retries = 0
                        session_retried = False
                        while True:
                            if self._mcp_session_id is None:
                                self._initialize_session(client)
                            req_id = self._next_id()
                            resp = client.post(
                                self._mcp_url,
                                headers=self._headers(),
                                json={
                                    "jsonrpc": "2.0",
                                    "id": req_id,
                                    "method": "tools/call",
                                    "params": {"name": tool_name, "arguments": arguments},
                                },
                            )
                            if resp.status_code in {400, 404} and not session_retried and self._mcp_session_id is not None:
                                session_retried = True
                                self._mcp_session_id = None
                                continue
                            if resp.status_code in {429, 503}:
                                if rate_retries < MAX_RATE_LIMIT_RETRIES:
                                    rate_retries += 1
                                    self._wait_for_retry(resp, cancel_ctx)
                                    continue
                                raise ToolException("Parallel 联网搜索当前触发匿名限流，请稍后重试或减少并发查询。")
                            resp.raise_for_status()
                            sid = (resp.headers.get("mcp-session-id") or "").strip()
                            if sid:
                                self._mcp_session_id = sid
                            msg = self._parse_mcp_response(resp, expected_id=req_id)
                            break
                    finally:
                        if cancel_ctx is not None:
                            cancel_ctx.clear_process(adapter)
            except ToolException:
                raise
            except httpx.TimeoutException:
                raise ToolException(f"Parallel {tool_name} 请求超时（>{int(self._timeout)}s）。") from None
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status in {429, 503}:
                    raise ToolException("Parallel 联网搜索当前触发匿名限流，请稍后重试或减少并发查询。") from None
                raise ToolException(f"Parallel {tool_name} 调用失败（HTTP {status}）。") from None
            except httpx.RequestError as exc:
                if cancel_ctx is not None and cancel_ctx.cancelled:
                    raise ToolException("联网检索已取消。") from None
                raise ToolException(f"Parallel {tool_name} 网络请求失败（{type(exc).__name__}）。") from None

        if "error" in msg:
            err = msg["error"]
            err_text = str(err.get("message") if isinstance(err, Mapping) else err)
            if _is_rate_limit_message(err_text):
                raise ToolException("Parallel 联网搜索当前触发匿名限流，请稍后重试或减少并发查询。")
            raise ToolException(f"Parallel {tool_name} 返回错误：{err_text[:200]}")

        result = msg.get("result")
        if not isinstance(result, Mapping):
            raise ToolException(f"Parallel {tool_name} 响应结构无效。")

        if result.get("isError"):
            content_list = result.get("content")
            err_detail = ""
            if isinstance(content_list, list) and content_list:
                first = content_list[0]
                err_detail = str(first.get("text") if isinstance(first, Mapping) else first)
            if _is_rate_limit_message(err_detail):
                raise ToolException("Parallel 联网搜索当前触发匿名限流，请稍后重试或减少并发查询。")
            raise ToolException(f"Parallel {tool_name} 执行失败：{err_detail[:240] or '未知错误'}")

        data = result.get("structuredContent")
        if not isinstance(data, Mapping):
            content_list = result.get("content")
            if isinstance(content_list, list) and content_list and isinstance(content_list[0], Mapping):
                raw_text = content_list[0].get("text")
                if isinstance(raw_text, str):
                    try:
                        parsed = json.loads(raw_text)
                        if isinstance(parsed, Mapping):
                            data = parsed
                    except ValueError:
                        data = None
        if not isinstance(data, Mapping):
            raise ToolException(f"Parallel {tool_name} 未返回结构化结果。")

        psid = data.get("session_id")
        if isinstance(psid, str) and psid.strip():
            self._parallel_session_id = psid.strip()
        return dict(data)


def _normalize_parallel_results(raw_results: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_results, list):
        return []
    normalized: list[dict[str, Any]] = []
    for item in raw_results:
        if not isinstance(item, Mapping):
            continue
        url = str(item.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        title = str(item.get("title") or url).strip()
        publish_date = item.get("publish_date")
        excerpts = [
            str(ex).strip()
            for ex in (item.get("excerpts") if isinstance(item.get("excerpts"), list) else ())
            if isinstance(ex, str) and ex.strip()
        ]
        full_content = item.get("full_content")
        entry: dict[str, Any] = {
            "title": title,
            "url": url,
            "publish_date": publish_date if isinstance(publish_date, str) and publish_date.strip() else None,
            "snippet": _extract_snippet(item),
            "excerpts": excerpts,
        }
        if isinstance(full_content, str) and full_content.strip():
            entry["full_content"] = full_content.strip()
        normalized.append(entry)
    return normalized


def build_parallel_web_tools(
    *,
    mcp_url: str = DEFAULT_PARALLEL_MCP_URL,
    api_key: str | None = None,
    trust_env: bool = False,
) -> tuple[BaseTool, BaseTool]:
    """Build Parallel AI MCP-backed `web_search` and `web_fetch` tools sharing one session."""
    client = ParallelWebMcpClient(mcp_url=mcp_url, api_key=api_key, trust_env=trust_env)

    def web_search(
        objective: Annotated[
            str,
            Field(
                min_length=1,
                max_length=500,
                description="Natural-language description of what to find, including preferred sources or freshness.",
            ),
        ],
        search_queries: Annotated[
            list[str] | None,
            Field(
                default=None,
                description="1-5 concise keyword search queries (3-6 words each; bare site:domain allowed). Defaults to objective if omitted.",
            ),
        ] = None,
    ) -> tuple[str, dict[str, object]]:
        """Use web_search to discover relevant public webpages, dates, and excerpts."""
        clean_obj = objective.strip()
        if not clean_obj:
            raise ToolException("web_search 的 objective 不能为空。")
        queries = [q.strip() for q in (search_queries or []) if isinstance(q, str) and q.strip()][:5]
        if not queries:
            queries = [clean_obj[:120]]

        payload: dict[str, Any] = {"objective": clean_obj, "search_queries": queries}
        if client.parallel_session_id:
            payload["session_id"] = client.parallel_session_id

        data = client.call_tool("web_search", payload)
        normalized = _normalize_parallel_results(data.get("results"))
        artifact: dict[str, object] = {
            "provider": "parallel",
            "objective": clean_obj,
            "search_queries": queries,
            "search_id": data.get("search_id"),
            "results": normalized,
        }
        if not normalized:
            return f"No web results found for: {clean_obj}", artifact

        lines = [f"Web search results for: {clean_obj}", f"{len(normalized)} results"]
        used_chars = sum(len(x) for x in lines)
        for idx, entry in enumerate(normalized, 1):
            block = ["", f"{idx}. {entry['title']}", f"   URL: {entry['url']}"]
            if entry.get("publish_date"):
                block.append(f"   Published: {entry['publish_date']}")
            excerpts = entry.get("excerpts") or ([] if not entry.get("snippet") else [entry["snippet"]])
            excerpt_text = "\n   ".join(excerpts)
            if excerpt_text:
                block.append(f"   {_truncate_text(excerpt_text, MAX_EXCERPT_CHARS_PER_RESULT)}")
            chunk = "\n".join(block)
            if used_chars + len(chunk) > MAX_TOTAL_TEXT_CHARS:
                break
            lines.extend(block)
            used_chars += len(chunk)
        return "\n".join(lines), artifact

    def web_fetch(
        urls: Annotated[
            list[str],
            Field(min_length=1, max_length=10, description="List of 1-10 valid HTTP/HTTPS URLs to fetch."),
        ],
        objective: Annotated[
            str | None,
            Field(default=None, max_length=200, description="Optional focus description for extracting relevant excerpts."),
        ] = None,
        search_queries: Annotated[
            list[str] | None,
            Field(default=None, description="Optional keyword queries to focus extracted excerpts."),
        ] = None,
        full_content: Annotated[
            bool,
            Field(default=False, description="Set true only when full page Markdown is needed instead of focused excerpts."),
        ] = False,
    ) -> tuple[str, dict[str, object]]:
        """Use web_fetch to retrieve known HTTP/HTTPS webpages and extract clean Markdown/excerpts."""
        validated_urls = [_validate_http_url(u) for u in urls]
        payload: dict[str, Any] = {
            "urls": validated_urls,
            "full_content": bool(full_content),
            "allow_live_fetch": True,
        }
        if objective and objective.strip():
            payload["objective"] = objective.strip()[:200]
        clean_queries = [q.strip() for q in (search_queries or []) if isinstance(q, str) and q.strip()][:5]
        if clean_queries:
            payload["search_queries"] = clean_queries
        if client.parallel_session_id:
            payload["session_id"] = client.parallel_session_id

        data = client.call_tool("web_fetch", payload)
        normalized = _normalize_parallel_results(data.get("results"))
        if not normalized and isinstance(data.get("errors"), list) and data["errors"]:
            first_err = data["errors"][0]
            msg = str(first_err.get("error_type") if isinstance(first_err, Mapping) else first_err)
            raise ToolException(f"web_fetch 未能抓取指定网页：{msg}")

        artifact: dict[str, object] = {
            "provider": "parallel",
            "extract_id": data.get("extract_id"),
            "urls": validated_urls,
            "results": normalized,
        }
        if not normalized:
            return f"No readable webpage content returned for: {', '.join(validated_urls)}", artifact

        sections: list[str] = []
        used_chars = 0
        for entry in normalized:
            heading = f"{entry['title']}\n{entry['url']}" if entry["title"] != entry["url"] else entry["url"]
            body = entry.get("full_content") or "\n\n".join(entry.get("excerpts") or ()) or entry.get("snippet") or ""
            section = f"{heading}\n\n{body}".strip()
            remaining = MAX_TOTAL_TEXT_CHARS - used_chars
            if remaining <= 0:
                break
            if len(section) > remaining:
                section = _truncate_text(section, remaining)
            sections.append(section)
            used_chars += len(section) + 2
        return "\n\n---\n\n".join(sections), artifact

    search_tool = StructuredTool.from_function(
        func=web_search,
        name="web_search",
        description=(
            "Search the public web for up-to-date facts, latest software versions, news, documentation, "
            "and official pages. Always prefer web_search over running curl/wget/python scripts via execute "
            "for internet lookups."
        ),
        response_format="content_and_artifact",
        handle_tool_error=True,
        handle_validation_error=True,
    )
    fetch_tool = StructuredTool.from_function(
        func=web_fetch,
        name="web_fetch",
        description=(
            "Retrieve known HTTP/HTTPS webpages and extract clean Markdown or focused excerpts. "
            "Always prefer web_fetch over curl/wget via execute when reading public webpages."
        ),
        response_format="content_and_artifact",
        handle_tool_error=True,
        handle_validation_error=True,
    )
    return search_tool, fetch_tool
