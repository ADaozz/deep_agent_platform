"""Unified guarded HTTP/HTTPS client, smart response parser, and SPA/auth diagnostics.

Shared across:
- `BrowserSessionService` (`http_session` personal Chrome cookies)
- `ConnectorService` (`http_api` standard REST / enterprise APIs)
- `workflow_http_runner` (public no-auth workflow requests & response formatting)

Security invariants:
- SSRF validation via `validate_outbound_http_url(..., allow_query=True, require_resolution=True)`.
- `follow_redirects=False` to prevent cross-domain credential/cookie leakage.
- Caller headers cannot smuggle `Cookie`, `Host`, `Authorization`, or `Proxy-Authorization`.
- All secret values registered as `SecretRef` and scrubbed from body, headers, and errors.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlparse

import httpx
from agent.redaction import SecretRef, redact_diagnostic_text, replace_known_secrets
from bs4 import BeautifulSoup

from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.network_policy import validate_outbound_http_url

ALLOWED_HTTP_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"})
BLOCKED_CALLER_HEADERS = frozenset({"cookie", "host", "authorization", "proxy-authorization"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")
_LOGIN_REDIRECT_RE = re.compile(
    r"(?i)(?:^|/)(?:login|signin|sign-in|sso|oauth|auth/login|accounts/login|passport|i/flow/login|user/login)(?:/|$|\?)"
)
_ANTIBOT_HINT_RE = re.compile(
    r"(?i)(?:captcha|verify\s*human|access\s*denied|cloudflare|waf|人机验证|安全验证|滑块验证|访问受限|频率限制|rate\s*limit)"
)
_MAX_RESPONSE_BYTES = 262_144  # 256 KiB stream read cap
_MAX_TEXT_CHARS = 64_000


def normalize_domains(domains: Sequence[str], *, allow_empty: bool = False) -> tuple[str, ...]:
    """Normalize and validate explicit domain whitelist (no wildcards)."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in domains:
        text = str(raw or "").strip().lower()
        if not text:
            continue
        if "*" in text:
            raise ValueError(f"Wildcard domain is not permitted in allowed_domains: {raw!r}")
        if "://" in text:
            parsed = urlparse(text)
            host = (parsed.hostname or "").strip().lower()
        elif text.startswith("["):
            parsed = urlparse(f"http://{text}")
            host = (parsed.hostname or "").strip().lower()
        elif text == "::1":
            host = "::1"
        else:
            host = text.split("/", 1)[0].split(":", 1)[0].strip().lower()
        host = host.lstrip(".").rstrip(".")
        if not host or (host not in _LOOPBACK_HOSTS and not _DOMAIN_RE.fullmatch(host)):
            raise ValueError(f"Invalid domain in allowed_domains: {raw!r}")
        if host not in seen:
            seen.add(host)
            out.append(host)
    if not out and not allow_empty:
        raise ValueError("allowed_domains must contain at least one explicit target domain")
    return tuple(out)


def host_matches_domains(host: str, allowed_domains: Sequence[str]) -> bool:
    """Strict host/subdomain check: 'api.github.com' matches 'github.com', 'evilgithub.com' does NOT."""
    clean = (host or "").strip().lower().lstrip(".").rstrip(".")
    if not clean:
        return False
    for domain in allowed_domains:
        d = domain.strip().lower().lstrip(".").rstrip(".")
        if not d:
            continue
        if clean == d:
            return True
        if d not in _LOOPBACK_HOSTS and clean.endswith(f".{d}"):
            return True
    return False


def is_login_redirect(status_code: int, location: str) -> bool:
    if status_code not in {301, 302, 303, 307, 308} or not location:
        return False
    loc_parsed = urlparse(location.strip())
    target = f"{loc_parsed.path or ''}?{loc_parsed.query or ''}"
    return bool(_LOGIN_REDIRECT_RE.search(loc_parsed.path or "") or _LOGIN_REDIRECT_RE.search(target))


def parse_http_response(
    raw_text: str,
    *,
    content_type: str = "",
    parse_mode: str = "auto",
) -> dict[str, Any]:
    """Deterministically parse JSON or HTML responses into clean downstream workflow fields."""
    mode = (parse_mode or "auto").strip().lower()
    ct = (content_type or "").lower()
    stripped = (raw_text or "").strip()

    result: dict[str, Any] = {
        "data": None,
        "text": raw_text,
        "title": "",
        "meta": {},
        "parsed_format": "text",
    }
    if mode == "raw":
        result["parsed_format"] = "raw"
        return result

    looks_json = (
        mode == "json"
        or "application/json" in ct
        or "+json" in ct
        or (mode == "auto" and stripped.startswith(("{", "[")))
    )
    if looks_json and stripped:
        try:
            parsed_json = json.loads(stripped)
            pretty = json.dumps(parsed_json, ensure_ascii=False, indent=2)
            result["data"] = parsed_json
            result["text"] = pretty[:32000]
            result["parsed_format"] = "json"
            return result
        except json.JSONDecodeError:
            if mode == "json":
                result["parsed_format"] = "text"
                return result

    looks_html = (
        mode == "html_text"
        or "text/html" in ct
        or "application/xhtml" in ct
        or (mode == "auto" and ("<html" in stripped[:512].lower() or "<!doctype html" in stripped[:512].lower()))
    )
    if looks_html and stripped:
        try:
            soup = BeautifulSoup(stripped, "lxml")
        except Exception:  # noqa: BLE001
            soup = BeautifulSoup(stripped, "html.parser")

        title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
        meta: dict[str, Any] = {}
        for tag in soup.find_all("meta"):
            name = str(tag.get("name") or tag.get("property") or "").strip().lower()
            content = str(tag.get("content") or "").strip()
            if name in {"description", "keywords", "og:title", "og:description", "og:url", "og:type"} and content:
                meta[name] = content[:500]

        ld_items: list[Any] = []
        for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
            raw_ld = (script.string or script.get_text() or "").strip()
            if not raw_ld:
                continue
            try:
                ld_items.append(json.loads(raw_ld))
            except json.JSONDecodeError:
                continue
        if ld_items:
            meta["json_ld"] = ld_items[:5]

        script_count = len(soup.find_all("script"))
        for noise in soup(["script", "style", "noscript", "svg", "template"]):
            noise.decompose()

        lines = [ln.strip() for ln in soup.get_text(separator="\n").splitlines() if ln.strip()]
        clean_text = "\n".join(lines)[:32000]
        if title and not clean_text.startswith(title):
            formatted = f"# {title}\n\n{clean_text}" if clean_text else f"# {title}"
        else:
            formatted = clean_text
        result["title"] = title[:300]
        result["meta"] = {**meta, "_script_count": script_count}
        result["text"] = formatted[:32000]
        if ld_items:
            result["data"] = ld_items[0] if len(ld_items) == 1 else ld_items
        result["parsed_format"] = "html_text"
        return result

    return result


def diagnose_http_outcome(
    *,
    status_code: int,
    location: str,
    content_type: str,
    parsed: Mapping[str, Any],
    raw_body: str,
    auth_kind: str = "none",  # "browser_session" | "http_api" | "none"
) -> dict[str, Any]:
    """Classify HTTP outcome into actionable diagnostics (expiry, forbidden/anti-bot, SPA shell, error)."""
    warnings: list[str] = []
    if status_code == 401 or is_login_redirect(status_code, location):
        if auth_kind == "browser_session":
            return {
                "ok": False,
                "session_expired": True,
                "auth_expired": True,
                "diagnosis": "session_expired",
                "warnings": warnings,
                "message": "Chrome 登录态已过期或未登录目标站点，请重新登录后刷新登录态。",
            }
        return {
            "ok": False,
            "session_expired": False,
            "auth_expired": True,
            "diagnosis": "auth_failed",
            "warnings": warnings,
            "message": f"目标接口认证失败（HTTP {status_code}），请检查或更新 API 凭证。",
        }

    if status_code == 403:
        antibot = bool(_ANTIBOT_HINT_RE.search(raw_body[:4000]))
        msg = (
            "目标站点返回访问受限/风控验证（HTTP 403），请确认账号状态、刷新登录态或改用官方接口。"
            if antibot
            else "目标资源拒绝访问（HTTP 403），当前凭证可能无该资源权限或触发频控。"
        )
        return {
            "ok": False,
            "session_expired": False,
            "auth_expired": False,
            "diagnosis": "forbidden_or_antibot",
            "warnings": [msg],
            "message": msg,
        }

    if status_code == 429:
        msg = "目标接口触发频率限制（HTTP 429），可绑定访问令牌提升配额或稍后重试。"
        return {
            "ok": False,
            "session_expired": False,
            "auth_expired": False,
            "diagnosis": "rate_limited",
            "warnings": [msg],
            "message": msg,
        }

    if status_code >= 400:
        return {
            "ok": False,
            "session_expired": False,
            "auth_expired": False,
            "diagnosis": "http_error",
            "warnings": warnings,
            "message": f"目标服务返回异常状态（HTTP {status_code}）。",
        }

    # 2xx / 3xx non-login response: check for empty JS SPA shell or soft anti-bot page.
    parsed_fmt = str(parsed.get("parsed_format") or "")
    meta = parsed.get("meta") if isinstance(parsed.get("meta"), Mapping) else {}
    script_count = int(meta.get("_script_count") or 0)
    visible_text = str(parsed.get("text") or "").strip()
    has_structured = parsed.get("data") is not None

    if parsed_fmt == "html_text" and not has_structured:
        if _ANTIBOT_HINT_RE.search(visible_text[:2000]) and len(visible_text) < 400:
            msg = "页面疑似返回人机验证或风控提示，建议检查目标站点登录状态或切换为数据接口地址。"
            warnings.append(msg)
            return {
                "ok": True,
                "session_expired": False,
                "auth_expired": False,
                "diagnosis": "forbidden_or_antibot",
                "warnings": warnings,
                "message": msg,
            }
        if len(visible_text) < 80 and script_count >= 2:
            msg = (
                "检测到目标页面依赖前端 JS 动态渲染（纯 HTTP 仅获取到页面壳体）。"
                "建议改填实际 JSON 数据接口地址，或在 Chrome DevTools Network 面板复制 cURL 同步请求头。"
            )
            warnings.append(msg)
            return {
                "ok": True,
                "session_expired": False,
                "auth_expired": False,
                "diagnosis": "spa_shell_detected",
                "warnings": warnings,
                "message": msg,
            }

    return {
        "ok": True,
        "session_expired": False,
        "auth_expired": False,
        "diagnosis": "ok",
        "warnings": warnings,
        "message": "",
    }


def execute_guarded_http_request(
    *,
    url: str,
    method: str = "GET",
    caller_headers: Mapping[str, str] | None = None,
    auth_headers: Mapping[str, str] | None = None,
    params: Mapping[str, Any] | None = None,
    body: str | None = None,
    json_body: Any = None,
    timeout: float = 15.0,
    allowed_domains: Sequence[str] | None = None,
    allowed_private_hosts: Sequence[str] | None = None,
    secret_refs: Sequence[SecretRef] = (),
    parse_mode: str = "auto",
    auth_kind: str = "none",
    purpose: str = "HTTP request URL",
) -> dict[str, Any]:
    """Execute a single egress-guarded, redacted HTTP/HTTPS request with smart parsing & diagnosis."""
    clean_method = (method or "GET").strip().upper()
    if clean_method not in ALLOWED_HTTP_METHODS:
        raise ValueError(f"Unsupported HTTP method: {clean_method}")

    clean_url = validate_outbound_http_url(
        url,
        purpose=purpose,
        allow_query=True,
        require_resolution=True,
        allowed_private_hosts=allowed_private_hosts,
    )
    parsed_url = urlparse(clean_url)
    target_host = (parsed_url.hostname or "").strip().lower()

    if allowed_domains and not host_matches_domains(target_host, allowed_domains):
        raise AuthorizationError(
            f"Target host '{target_host}' is outside allowed_domains {list(allowed_domains)}"
        )

    req_headers: dict[str, str] = {}
    if auth_headers:
        for hk, hv in auth_headers.items():
            req_headers[str(hk)] = str(hv)
    if caller_headers:
        for hk, hv in caller_headers.items():
            if str(hk).strip().lower() in BLOCKED_CALLER_HEADERS:
                continue
            req_headers[str(hk)] = str(hv)

    started = time.perf_counter()
    try:
        with (
            httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client,
            client.stream(
                clean_method,
                clean_url,
                headers=req_headers,
                params=dict(params) if params else None,
                content=body.encode("utf-8") if body is not None else None,
                json=json_body,
            ) as resp,
        ):
            status_code = resp.status_code
            resp_headers_raw = dict(resp.headers.items())
            chunks: list[bytes] = []
            total_bytes = 0
            for chunk in resp.iter_bytes():
                if not chunk:
                    continue
                remaining = _MAX_RESPONSE_BYTES - total_bytes
                if remaining <= 0:
                    break
                chunks.append(chunk[:remaining])
                total_bytes += min(len(chunk), remaining)
                if total_bytes >= _MAX_RESPONSE_BYTES:
                    break
            raw_body_bytes = b"".join(chunks)
            encoding = resp.encoding or "utf-8"
    except Exception as exc:  # noqa: BLE001
        safe_err = redact_diagnostic_text(str(exc), list(secret_refs))
        raise RuntimeError(f"HTTP request failed: {safe_err}") from None

    latency_ms = max(0, round((time.perf_counter() - started) * 1000))
    content_type = resp_headers_raw.get("content-type", resp_headers_raw.get("Content-Type", ""))
    location_hdr = resp_headers_raw.get("location") or resp_headers_raw.get("Location") or ""

    raw_text = raw_body_bytes.decode(encoding, errors="replace")[:_MAX_TEXT_CHARS]
    refs_list = list(secret_refs)
    redacted_body = replace_known_secrets(raw_text, refs_list)
    safe_resp_headers = {
        k: replace_known_secrets(v, refs_list)
        for k, v in resp_headers_raw.items()
        if k.lower() != "set-cookie"
    }

    parsed = parse_http_response(redacted_body, content_type=content_type, parse_mode=parse_mode)
    diag = diagnose_http_outcome(
        status_code=status_code,
        location=location_hdr,
        content_type=content_type,
        parsed=parsed,
        raw_body=redacted_body,
        auth_kind=auth_kind,
    )
    public_meta = {k: v for k, v in (parsed.get("meta") or {}).items() if not str(k).startswith("_")}

    return {
        "ok": diag["ok"],
        "session_expired": diag["session_expired"],
        "auth_expired": diag["auth_expired"],
        "diagnosis": diag["diagnosis"],
        "warnings": diag["warnings"],
        "message": diag["message"],
        "status_code": status_code,
        "url": clean_url,
        "method": clean_method,
        "latency_ms": latency_ms,
        "response_bytes": total_bytes,
        "content_type": content_type,
        "headers": safe_resp_headers,
        "body": redacted_body[:32000],
        "text": str(parsed.get("text") or "")[:32000],
        "data": parsed.get("data"),
        "title": str(parsed.get("title") or ""),
        "meta": public_meta,
        "parsed_format": parsed.get("parsed_format", "text"),
    }
