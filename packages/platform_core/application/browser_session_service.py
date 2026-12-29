"""Personal Chrome Browser Session Reuse Service (M5 Standalone Track).

Physical & Security Boundaries:
1. Strictly PERSONAL scope only — NEVER shared automatically to organization or project scopes,
   NEVER grantable to other principals, NEVER linkable via `governance.resource_links`.
2. Explicit user authorization required (`user_confirmed=True`) and strict target domain whitelist
   (`allowed_domains` mandatory; wildcards rejected).
3. Controlled local capture & deployment scope boundary:
   - Deployment Scope: Mode 1 (`sync_from_chrome_cdp`) ONLY applies to local desktop /
     self-hosted single-machine deployments where the API host shares loopback
     (`127.0.0.1` / `localhost` / `[::1]`) with the user's Chrome browser. Server-local CDP
     MUST NEVER be conflated with remote multi-tenant SaaS user browser access (a remote
     API server physically cannot reach an end-user's local browser loopback). Remote SaaS
     users MUST use Mode 2 (`import_session`) or a future client-side companion extension.
   - Mode 1 (`sync_from_chrome_cdp`): connects ONLY to loopback Chrome DevTools Protocol
     (`127.0.0.1` / `localhost` / `[::1]`), fetches cookies via CDP, filters strictly to
     `allowed_domains`, and immediately discards all other cookies in memory. Never reads
     Chrome's raw SQLite database or OS DPAPI/Keyring master keys.
   - Mode 2 (`import_session`): parses `cookie_header`, Chrome DevTools `curl` snippet, or
     Playwright/Chrome `storage_state` JSON, filters strictly to `allowed_domains`, and drops
     unrelated sites. Works identically in both local and remote SaaS deployments.
4. Encrypted storage in user's personal OpenBao path (`tenants/{tid}/principals/{pid}/credentials/{cid}`).
   APIs return ONLY redacted metadata (`allowed_domains`, `cookie_count`, `cookie_names`,
   `synced_at`, `expires_at`) — NEVER cookie values.
5. Runtime execution (`execute_http_session_request`):
   - Re-verifies live personal credential via `vault_service.resolve_for_runtime_use`.
   - Enforces domain whitelist + SSRF validation + `follow_redirects=False` (prevents cross-domain
     cookie exfiltration).
   - Registers every cookie/header value with `agent.redaction.SecretRef` and scrubs outputs & errors.
   - Fails closed on 401/403 and marks linked connector connection `expired` so user re-syncs cleanly.
"""

from __future__ import annotations

import json
import logging
import re
import shlex
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx
from agent.redaction import SecretRef
from websockets.sync.client import connect as ws_connect

from packages.platform_core.application.audit import audit
from packages.platform_core.application.http_connector_client import (
    execute_guarded_http_request,
    host_matches_domains,
    is_login_redirect,
    normalize_domains,
)
from packages.platform_core.application.vault_service import CredentialVaultService
from packages.platform_core.domain.audit import AuditOutcome
from packages.platform_core.domain.connectors import (
    ConnectionStatus,
    ConnectorAuthMode,
    ConnectorAuthType,
    ConnectorScope,
    ConnectorTransport,
)
from packages.platform_core.domain.credentials import CredentialScope, CredentialType
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.network_policy import validate_outbound_http_url
from packages.platform_core.domain.ports import AuditRepository
from packages.platform_core.domain.tenancy import TenantContext

logger = logging.getLogger(__name__)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_COOKIE_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_SAFE_CURL_CONTEXT_HEADERS = frozenset(
    {
        "user-agent",
        "authorization",
        "x-csrf-token",
        "x-xsrf-token",
        "referer",
        "origin",
        "accept",
        "accept-language",
    }
)


def _cookie_path_matches(target_path: str, cookie_path: str) -> bool:
    """RFC 6265 §5.1.4 path-match: '/app' matches '/app' and '/app/x', NOT '/apple'."""
    cpath = cookie_path or "/"
    tpath = target_path or "/"
    if tpath == cpath:
        return True
    if not tpath.startswith(cpath):
        return False
    return cpath.endswith("/") or tpath[len(cpath)] == "/"


def _is_login_redirect(status_code: int, location: str) -> bool:
    return is_login_redirect(status_code, location)


def normalize_allowed_domains(domains: Sequence[str]) -> tuple[str, ...]:
    """Normalize and validate explicit domain whitelist (no wildcards, no empty entries)."""
    return normalize_domains(domains, allow_empty=False)


def host_matches_allowed_domains(host: str, allowed_domains: Sequence[str]) -> bool:
    """Strict host/subdomain check: 'api.github.com' matches 'github.com', 'evilgithub.com' does NOT."""
    return host_matches_domains(host, allowed_domains)


def _validate_loopback_cdp_url(cdp_url: str) -> str:
    clean = (cdp_url or "http://127.0.0.1:9222").strip().rstrip("/")
    parsed = urlparse(clean)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("cdp_url must be a valid local http(s) URL (e.g. http://127.0.0.1:9222)")
    host = parsed.hostname.strip().lower()
    if host not in _LOOPBACK_HOSTS:
        raise AuthorizationError(
            f"Chrome CDP capture is strictly restricted to loopback addresses (got '{host}')"
        )
    return clean


def _normalize_cookie_record(
    raw: Mapping[str, Any],
    *,
    allowed_domains: Sequence[str],
    now_ts: float,
) -> dict[str, Any] | None:
    name = str(raw.get("name") or "").strip()
    value = str(raw.get("value") or "")
    raw_domain = str(raw.get("domain") or "").strip().lower()
    host_only = bool(raw.get("hostOnly")) if "hostOnly" in raw else not raw_domain.startswith(".")
    domain = raw_domain.lstrip(".")
    if not name or not _COOKIE_NAME_RE.fullmatch(name) or not domain:
        return None
    if not host_matches_allowed_domains(domain, allowed_domains):
        return None
    expires_raw = raw.get("expires")
    expires: float | None = None
    if isinstance(expires_raw, (int, float)) and expires_raw > 0:
        if float(expires_raw) <= now_ts:
            return None  # Drop already expired cookies
        expires = float(expires_raw)
    return {
        "name": name,
        "value": value,
        "domain": domain,
        "hostOnly": host_only,
        "path": str(raw.get("path") or "/"),
        "secure": bool(raw.get("secure", False)),
        "httpOnly": bool(raw.get("httpOnly", False)),
        "expires": expires,
    }


def parse_cookie_header(
    raw_header: str,
    *,
    allowed_domains: Sequence[str],
) -> list[dict[str, Any]]:
    """Parse a raw Cookie header string into domain-scoped cookie records."""
    text = (raw_header or "").strip()
    if text.lower().startswith("cookie:"):
        text = text.split(":", 1)[1].strip()
    primary_domain = allowed_domains[0]
    cookies: list[dict[str, Any]] = []
    for part in text.split(";"):
        piece = part.strip()
        if "=" not in piece:
            continue
        name, value = piece.split("=", 1)
        name = name.strip()
        value = value.strip()
        if not name or not _COOKIE_NAME_RE.fullmatch(name):
            continue
        cookies.append(
            {
                "name": name,
                "value": value,
                "domain": primary_domain,
                "path": "/",
                "secure": primary_domain not in _LOOPBACK_HOSTS,
                "httpOnly": True,
                "expires": None,
            }
        )
    if not cookies:
        raise ValueError("No valid cookies found in cookie_header input")
    return cookies


def parse_curl_snippet(
    curl_text: str,
    *,
    allowed_domains: Sequence[str],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Extract cookies and safe optional headers from Chrome DevTools 'Copy as cURL'."""
    cleaned = re.sub(r"\\\r?\n", " ", (curl_text or "").strip())
    try:
        tokens = shlex.split(cleaned)
    except ValueError as exc:
        raise ValueError(f"Malformed cURL snippet: {exc}") from exc

    cookie_strings: list[str] = []
    extra_headers: dict[str, str] = {}
    detected_host: str | None = None

    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in {"-H", "--header"} and i + 1 < len(tokens):
            hdr = tokens[i + 1]
            if ":" in hdr:
                k, v = hdr.split(":", 1)
                kl = k.strip().lower()
                val = v.strip()
                if kl == "cookie":
                    cookie_strings.append(val)
                elif kl in _SAFE_CURL_CONTEXT_HEADERS:
                    extra_headers[k.strip()] = val
            i += 2
            continue
        if tok in {"-b", "--cookie"} and i + 1 < len(tokens):
            cookie_strings.append(tokens[i + 1].strip())
            i += 2
            continue
        if tok.startswith(("http://", "https://")):
            parsed = urlparse(tok)
            if parsed.hostname:
                detected_host = parsed.hostname.strip().lower()
        i += 1

    if detected_host and not host_matches_allowed_domains(detected_host, allowed_domains):
        raise AuthorizationError(
            f"cURL target host '{detected_host}' does not match allowed_domains {list(allowed_domains)}"
        )

    domain_for_cookies = detected_host or allowed_domains[0]
    cookies: list[dict[str, Any]] = []
    for cs in cookie_strings:
        cookies.extend(parse_cookie_header(cs, allowed_domains=[domain_for_cookies]))
    if not cookies and "Authorization" not in extra_headers and "authorization" not in {
        k.lower() for k in extra_headers
    }:
        raise ValueError("No Cookie or Authorization header found in cURL snippet")
    return cookies, extra_headers


def parse_storage_state(
    raw_json: str,
    *,
    allowed_domains: Sequence[str],
    now_ts: float | None = None,
) -> list[dict[str, Any]]:
    """Parse Playwright/Chrome storageState JSON and strictly filter to allowed_domains."""
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid storage_state JSON: {exc}") from exc
    if not isinstance(parsed, Mapping):
        raise ValueError("storage_state JSON must be an object containing a 'cookies' array")  # noqa: TRY004
    raw_cookies = parsed.get("cookies")
    if not isinstance(raw_cookies, list):
        raise ValueError("storage_state JSON must include a 'cookies' list")  # noqa: TRY004
    now = now_ts if now_ts is not None else datetime.now(UTC).timestamp()
    filtered: list[dict[str, Any]] = []
    for item in raw_cookies:
        if not isinstance(item, Mapping):
            continue
        rec = _normalize_cookie_record(item, allowed_domains=allowed_domains, now_ts=now)
        if rec is not None:
            filtered.append(rec)
    if not filtered:
        raise ValueError(
            f"No active cookies matched allowed_domains {list(allowed_domains)} in storage_state"
        )
    return filtered


def fetch_chrome_cdp_cookies(
    cdp_url: str,
    *,
    allowed_domains: Sequence[str],
    timeout: float = 5.0,
) -> tuple[list[dict[str, Any]], str | None]:
    """Connect to a local loopback Chrome CDP endpoint and capture ONLY whitelisted domain cookies."""
    base_url = _validate_loopback_cdp_url(cdp_url)
    with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
        ver_resp = client.get(f"{base_url}/json/version")
        ver_resp.raise_for_status()
        ver_data = ver_resp.json()
        ws_url = str(ver_data.get("webSocketDebuggerUrl") or "").strip()
        user_agent = str(ver_data.get("User-Agent") or "").strip() or None
        if not ws_url:
            targets_resp = client.get(f"{base_url}/json/list")
            targets_resp.raise_for_status()
            targets = targets_resp.json()
            for t in targets if isinstance(targets, list) else []:
                if isinstance(t, Mapping) and t.get("webSocketDebuggerUrl"):
                    ws_url = str(t["webSocketDebuggerUrl"])
                    break

    if not ws_url:
        raise RuntimeError(
            "Unable to locate Chrome DevTools WebSocket URL; ensure Chrome was started with "
            "--remote-debugging-port=9222"
        )

    ws_parsed = urlparse(ws_url)
    if (ws_parsed.hostname or "").strip().lower() not in _LOOPBACK_HOSTS:
        raise AuthorizationError("Chrome CDP WebSocket URL must remain on loopback")

    raw_cookies: list[Mapping[str, Any]] = []
    with ws_connect(ws_url, open_timeout=timeout, close_timeout=2.0) as ws:
        for req_id, method in ((1, "Storage.getCookies"), (2, "Network.getAllCookies")):
            ws.send(json.dumps({"id": req_id, "method": method, "params": {}}))
            reply_raw = ws.recv(timeout=timeout)
            reply = json.loads(reply_raw) if isinstance(reply_raw, str) else {}
            if isinstance(reply, Mapping) and "result" in reply:
                cookies_list = reply["result"].get("cookies")
                if isinstance(cookies_list, list):
                    raw_cookies = [c for c in cookies_list if isinstance(c, Mapping)]
                    break

    now_ts = datetime.now(UTC).timestamp()
    filtered: list[dict[str, Any]] = []
    for item in raw_cookies:
        rec = _normalize_cookie_record(item, allowed_domains=allowed_domains, now_ts=now_ts)
        if rec is not None:
            filtered.append(rec)

    if not filtered:
        raise ValueError(
            f"No active Chrome cookies matched allowed_domains {list(allowed_domains)}. "
            "Please log in to the target site in Chrome first."
        )
    return filtered, user_agent


@dataclass(frozen=True)
class BrowserSessionSummary:
    credential_id: str
    name: str
    scope: str
    allowed_domains: tuple[str, ...]
    cookie_count: int
    cookie_names: tuple[str, ...]
    source: str
    synced_at: str
    expires_at: str | None
    is_revoked: bool
    installation_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "credential_id": self.credential_id,
            "name": self.name,
            "scope": self.scope,
            "allowed_domains": list(self.allowed_domains),
            "cookie_count": self.cookie_count,
            "cookie_names": list(self.cookie_names),
            "source": self.source,
            "synced_at": self.synced_at,
            "expires_at": self.expires_at,
            "is_revoked": self.is_revoked,
            "installation_id": self.installation_id,
        }


class BrowserSessionService:
    """Manages personal-only Chrome login session sync, encrypted OpenBao storage, and redacted runtime HTTP calls."""

    def __init__(
        self,
        *,
        vault_service: CredentialVaultService,
        connector_service: Any = None,
        audits: AuditRepository | None = None,
        allow_chrome_cdp: bool = False,
    ) -> None:
        self._vault_service = vault_service
        self._connector_service = connector_service
        self._audits = audits
        self._allow_chrome_cdp = allow_chrome_cdp

    def set_connector_service(self, connector_service: Any) -> None:
        self._connector_service = connector_service


    @staticmethod
    def _compute_earliest_expiry(cookies: Sequence[Mapping[str, Any]]) -> str | None:
        expiries = [
            float(c["expires"])
            for c in cookies
            if isinstance(c.get("expires"), (int, float)) and float(c["expires"]) > 0
        ]
        if not expiries:
            return None
        return datetime.fromtimestamp(min(expiries), tz=UTC).isoformat()

    def _store_personal_session(
        self,
        ctx: TenantContext,
        *,
        name: str,
        allowed_domains: tuple[str, ...],
        cookies: list[dict[str, Any]],
        extra_headers: dict[str, str],
        source: str,
        user_agent: str | None = None,
        create_connector: bool = False,
        connector_slug: str | None = None,
        base_url: str | None = None,
    ) -> BrowserSessionSummary:
        target_url: str | None = None
        if create_connector and self._connector_service is not None:
            target_url = (base_url or f"https://{allowed_domains[0]}").strip()
            parsed = urlparse(target_url)
            if not host_matches_allowed_domains(parsed.hostname or "", allowed_domains):
                raise AuthorizationError(
                    f"Connector base_url host '{parsed.hostname}' must be within allowed_domains"
                )

        synced_at = datetime.now(UTC).isoformat()
        expires_at = self._compute_earliest_expiry(cookies)
        secret_payload = {
            "allowed_domains_json": json.dumps(list(allowed_domains)),
            "cookies_json": json.dumps(cookies),
            "headers_json": json.dumps(extra_headers),
            "source": source,
            "synced_at": synced_at,
            "expires_at": expires_at or "",
            "user_agent": user_agent or "",
        }
        cred = self._vault_service.create_credential(
            ctx,
            name=name.strip() or f"Chrome 会话 · {allowed_domains[0]}",
            credential_type=CredentialType.BROWSER_SESSION,
            scope=CredentialScope.PERSONAL,
            secret_payload=secret_payload,
        )

        installation_id: str | None = None
        if create_connector and self._connector_service is not None and target_url is not None:
            slug = (
                (connector_slug or "").strip()
                or f"browser_{re.sub(r'[^a-z0-9]+', '_', allowed_domains[0]).strip('_')[:18]}_{uuid.uuid4().hex[:4]}"
            )
            if not slug[0].isalpha():
                slug = f"b_{slug}"
            defn = self._connector_service.create_definition(
                ctx,
                scope=ConnectorScope.PERSONAL,
                slug=slug,
                display_name=name.strip() or f"Chrome · {allowed_domains[0]}",
                description=f"个人浏览器登录态连接器（白名单域名：{', '.join(allowed_domains)}）",
                transport=ConnectorTransport.HTTP_SESSION,
                endpoint_url=target_url,
                auth_type=ConnectorAuthType.BROWSER_SESSION,
                oauth_config={"allowed_domains": list(allowed_domains)},
            )
            inst = self._connector_service.create_installation(
                ctx,
                definition_id=defn.definition_id,
                scope=ConnectorScope.PERSONAL,
                auth_mode=ConnectorAuthMode.PERSONAL_SECRET,
            )
            self._connector_service.connect_personal(
                ctx,
                installation_id=inst.installation_id,
                credential_id=cred.credential_id,
                account_label=f"Chrome · {allowed_domains[0]}",
                scopes=list(allowed_domains),
            )
            installation_id = inst.installation_id

        cookie_names = tuple(dict.fromkeys(str(c["name"]) for c in cookies))
        audit(
            self._audits, ctx, f"browser_session.{source}", "browser_session", cred.credential_id,
            metadata={
                "allowed_domains": list(allowed_domains),
                "cookie_count": len(cookies),
                "installation_id": installation_id,
            },
        )
        return BrowserSessionSummary(
            credential_id=cred.credential_id,
            name=cred.name,
            scope=cred.scope.value,
            allowed_domains=allowed_domains,
            cookie_count=len(cookies),
            cookie_names=cookie_names,
            source=source,
            synced_at=synced_at,
            expires_at=expires_at,
            is_revoked=cred.is_revoked,
            installation_id=installation_id,
        )

    def sync_from_chrome_cdp(
        self,
        ctx: TenantContext,
        *,
        name: str,
        allowed_domains: Sequence[str],
        cdp_url: str = "http://127.0.0.1:9222",
        user_confirmed: bool = False,
        create_connector: bool = False,
        connector_slug: str | None = None,
        base_url: str | None = None,
    ) -> BrowserSessionSummary:
        if not self._allow_chrome_cdp:
            raise AuthorizationError(
                "Server-side Chrome CDP cookie sync is disabled; use client-side session import instead"
            )
        if not user_confirmed:
            raise AuthorizationError("Explicit user authorization (user_confirmed=true) is required before syncing Chrome cookies")
        domains = normalize_allowed_domains(allowed_domains)
        cookies, user_agent = fetch_chrome_cdp_cookies(cdp_url, allowed_domains=domains)
        return self._store_personal_session(
            ctx,
            name=name,
            allowed_domains=domains,
            cookies=cookies,
            extra_headers={},
            source="sync_cdp",
            user_agent=user_agent,
            create_connector=create_connector,
            connector_slug=connector_slug,
            base_url=base_url,
        )

    def import_session(
        self,
        ctx: TenantContext,
        *,
        name: str,
        allowed_domains: Sequence[str],
        source_format: str,
        payload: str,
        user_confirmed: bool = False,
        create_connector: bool = False,
        connector_slug: str | None = None,
        base_url: str | None = None,
    ) -> BrowserSessionSummary:
        if not user_confirmed:
            raise AuthorizationError("Explicit user authorization (user_confirmed=true) is required before importing browser sessions")
        domains = normalize_allowed_domains(allowed_domains)
        fmt = (source_format or "").strip().lower()
        extra_headers: dict[str, str] = {}
        if fmt == "cookie_header":
            cookies = parse_cookie_header(payload, allowed_domains=domains)
        elif fmt == "curl":
            cookies, extra_headers = parse_curl_snippet(payload, allowed_domains=domains)
        elif fmt == "storage_state":
            cookies = parse_storage_state(payload, allowed_domains=domains)
        else:
            raise ValueError("source_format must be 'cookie_header', 'curl', or 'storage_state'")

        return self._store_personal_session(
            ctx,
            name=name,
            allowed_domains=domains,
            cookies=cookies,
            extra_headers=extra_headers,
            source=f"import_{fmt}",
            create_connector=create_connector,
            connector_slug=connector_slug,
            base_url=base_url,
        )

    def probe_cdp_status(self, cdp_url: str = "http://127.0.0.1:9222", *, timeout: float = 2.0) -> dict[str, Any]:
        """Inspect whether local loopback Chrome CDP sync is enabled and currently reachable."""
        if not self._allow_chrome_cdp:
            return {
                "enabled": False,
                "reachable": False,
                "cdp_url": cdp_url,
                "browser": None,
                "hint": "服务端未启用本机 Chrome CDP 同步（DAP_ALLOW_SERVER_CHROME_CDP=false），可使用「粘贴 Cookie / Copy as cURL」模式。",
            }
        try:
            base_url = _validate_loopback_cdp_url(cdp_url)
        except Exception as exc:  # noqa: BLE001
            return {
                "enabled": True,
                "reachable": False,
                "cdp_url": cdp_url,
                "browser": None,
                "hint": str(exc),
            }
        try:
            with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as client:
                resp = client.get(f"{base_url}/json/version")
                resp.raise_for_status()
                ver = resp.json()
            return {
                "enabled": True,
                "reachable": True,
                "cdp_url": base_url,
                "browser": str(ver.get("Browser") or "Chrome"),
                "hint": "已检测到本地 Chrome 调试端口，可直接一键同步登录态。",
            }
        except Exception:  # noqa: BLE001
            return {
                "enabled": True,
                "reachable": False,
                "cdp_url": base_url,
                "browser": None,
                "hint": "未连接到本机 Chrome CDP（需使用 --remote-debugging-port=9222 启动），您也可以直接粘贴 Copy as cURL 或 Cookie 导入。",
            }

    def _resolve_refresh_target(
        self,
        ctx: TenantContext,
        *,
        credential_id: str | None,
        installation_id: str | None,
        allowed_domains: Sequence[str] | None,
    ) -> tuple[str | None, str | None, tuple[str, ...]]:
        """Resolve personal target credential_id / installation_id and effective allowed_domains."""
        resolved_cred_id = (credential_id or "").strip() or None
        resolved_inst_id = (installation_id or "").strip() or None
        existing_domains: list[str] = []

        if resolved_inst_id and self._connector_service is not None:
            inst = self._connector_service._repo.get_installation(ctx, resolved_inst_id)
            if inst is None or inst.revoked_at is not None:
                raise AuthorizationError(f"Connector installation '{resolved_inst_id}' not found")
            if inst.scope is not ConnectorScope.PERSONAL or inst.owner_principal_id != ctx.principal_id:
                raise AuthorizationError("Personal browser session connector belongs exclusively to its owner")
            defn = self._connector_service._repo.get_definition(ctx, inst.definition_id)
            if defn is None or defn.transport is not ConnectorTransport.HTTP_SESSION:
                raise ValueError("Target connector is not an http_session browser connector")
            if defn.http_config.get("allowed_domains"):
                existing_domains.extend(defn.http_config["allowed_domains"])
            elif defn.endpoint_url:
                host = urlparse(defn.endpoint_url).hostname
                if host:
                    existing_domains.append(host)
            my_conn = self._connector_service._repo.get_user_connection(ctx, resolved_inst_id)
            if my_conn is not None and my_conn.credential_id and not resolved_cred_id:
                resolved_cred_id = my_conn.credential_id

        if resolved_cred_id:
            meta = self._vault_service.get_credential(ctx, resolved_cred_id)
            if meta.credential_type is not CredentialType.BROWSER_SESSION:
                raise ValueError(f"Credential '{resolved_cred_id}' is not a browser_session credential")
            if meta.scope is not CredentialScope.PERSONAL or meta.owner_principal_id != ctx.principal_id:
                raise AuthorizationError("Personal browser session credential belongs exclusively to its owner")
            if meta.is_revoked:
                if resolved_inst_id:
                    resolved_cred_id = None  # Will create a fresh personal credential & re-bind to installation
                else:
                    raise AuthorizationError("Cannot refresh a revoked browser session credential")
            elif not existing_domains:
                secret = self._vault_service.resolve_for_runtime_use(ctx, resolved_cred_id)
                existing_domains.extend(json.loads(secret.get("allowed_domains_json") or "[]"))

        if not resolved_cred_id and not resolved_inst_id:
            raise ValueError("Either credential_id or installation_id is required to refresh a browser session")

        eff_domains = normalize_allowed_domains(allowed_domains if allowed_domains else existing_domains)
        return resolved_cred_id, resolved_inst_id, eff_domains

    def _rotate_personal_session(
        self,
        ctx: TenantContext,
        *,
        credential_id: str | None,
        installation_id: str | None,
        allowed_domains: tuple[str, ...],
        cookies: list[dict[str, Any]],
        extra_headers: dict[str, str],
        source: str,
        user_agent: str | None = None,
    ) -> BrowserSessionSummary:
        synced_at = datetime.now(UTC).isoformat()
        expires_at = self._compute_earliest_expiry(cookies)
        secret_payload = {
            "allowed_domains_json": json.dumps(list(allowed_domains)),
            "cookies_json": json.dumps(cookies),
            "headers_json": json.dumps(extra_headers),
            "source": source,
            "synced_at": synced_at,
            "expires_at": expires_at or "",
            "user_agent": user_agent or "",
        }
        if credential_id:
            cred = self._vault_service.rotate_credential(ctx, credential_id, secret_payload=secret_payload)
            if self._connector_service is not None and hasattr(
                self._connector_service, "reactivate_connections_for_credential"
            ):
                self._connector_service.reactivate_connections_for_credential(
                    ctx,
                    cred.credential_id,
                    installation_id=installation_id,
                    scopes=list(allowed_domains),
                )
        else:
            cred = self._vault_service.create_credential(
                ctx,
                name=f"Chrome 会话 · {allowed_domains[0]}",
                credential_type=CredentialType.BROWSER_SESSION,
                scope=CredentialScope.PERSONAL,
                secret_payload=secret_payload,
            )
            if installation_id and self._connector_service is not None:
                self._connector_service.connect_personal(
                    ctx,
                    installation_id=installation_id,
                    credential_id=cred.credential_id,
                    account_label=f"Chrome · {allowed_domains[0]}",
                    scopes=list(allowed_domains),
                )

        cookie_names = tuple(dict.fromkeys(str(c["name"]) for c in cookies))
        audit(
            self._audits,
            ctx,
            f"browser_session.refresh_{source}",
            "browser_session",
            cred.credential_id,
            metadata={
                "allowed_domains": list(allowed_domains),
                "cookie_count": len(cookies),
                "installation_id": installation_id,
                "version": cred.version,
            },
        )
        return BrowserSessionSummary(
            credential_id=cred.credential_id,
            name=cred.name,
            scope=cred.scope.value,
            allowed_domains=allowed_domains,
            cookie_count=len(cookies),
            cookie_names=cookie_names,
            source=source,
            synced_at=synced_at,
            expires_at=expires_at,
            is_revoked=cred.is_revoked,
            installation_id=installation_id,
        )

    def refresh_session_from_cdp(
        self,
        ctx: TenantContext,
        *,
        credential_id: str | None = None,
        installation_id: str | None = None,
        allowed_domains: Sequence[str] | None = None,
        cdp_url: str = "http://127.0.0.1:9222",
        user_confirmed: bool = False,
    ) -> BrowserSessionSummary:
        """In-place refresh of an existing personal browser session from local Chrome CDP."""
        if not self._allow_chrome_cdp:
            raise AuthorizationError(
                "Server-side Chrome CDP cookie sync is disabled; use client-side session import instead"
            )
        if not user_confirmed:
            raise AuthorizationError("Explicit user authorization (user_confirmed=true) is required before syncing Chrome cookies")
        cred_id, inst_id, domains = self._resolve_refresh_target(
            ctx, credential_id=credential_id, installation_id=installation_id, allowed_domains=allowed_domains
        )
        cookies, user_agent = fetch_chrome_cdp_cookies(cdp_url, allowed_domains=domains)
        return self._rotate_personal_session(
            ctx,
            credential_id=cred_id,
            installation_id=inst_id,
            allowed_domains=domains,
            cookies=cookies,
            extra_headers={},
            source="sync_cdp",
            user_agent=user_agent,
        )

    def refresh_session_from_import(
        self,
        ctx: TenantContext,
        *,
        credential_id: str | None = None,
        installation_id: str | None = None,
        allowed_domains: Sequence[str] | None = None,
        source_format: str,
        payload: str,
        user_confirmed: bool = False,
    ) -> BrowserSessionSummary:
        """In-place refresh of an existing personal browser session via Cookie / cURL / StorageState import."""
        if not user_confirmed:
            raise AuthorizationError("Explicit user authorization (user_confirmed=true) is required before importing browser sessions")
        cred_id, inst_id, domains = self._resolve_refresh_target(
            ctx, credential_id=credential_id, installation_id=installation_id, allowed_domains=allowed_domains
        )
        fmt = (source_format or "").strip().lower()
        extra_headers: dict[str, str] = {}
        if fmt == "cookie_header":
            cookies = parse_cookie_header(payload, allowed_domains=domains)
        elif fmt == "curl":
            cookies, extra_headers = parse_curl_snippet(payload, allowed_domains=domains)
        elif fmt == "storage_state":
            cookies = parse_storage_state(payload, allowed_domains=domains)
        else:
            raise ValueError("source_format must be 'cookie_header', 'curl', or 'storage_state'")
        return self._rotate_personal_session(
            ctx,
            credential_id=cred_id,
            installation_id=inst_id,
            allowed_domains=domains,
            cookies=cookies,
            extra_headers=extra_headers,
            source=f"import_{fmt}",
        )

    def list_personal_session_summaries(self, ctx: TenantContext) -> dict[str, dict[str, Any]]:
        """Batch return redacted non-secret metadata for the caller's personal browser sessions."""
        out: dict[str, dict[str, Any]] = {}
        for meta in self._vault_service.list_credentials(ctx, scope=CredentialScope.PERSONAL):
            if meta.credential_type is not CredentialType.BROWSER_SESSION or meta.owner_principal_id != ctx.principal_id:
                continue
            try:
                summary = self.get_redacted_metadata(ctx, meta.credential_id)
                out[meta.credential_id] = summary.to_dict()
            except Exception as exc:  # noqa: BLE001
                logger.debug("browser_session.summary_skipped: %s", exc)
        return out

    def get_redacted_metadata(self, ctx: TenantContext, credential_id: str) -> BrowserSessionSummary:
        """Return safe non-secret metadata for a personal browser_session credential (NEVER cookie values)."""
        meta = self._vault_service.get_credential(ctx, credential_id)
        if meta.credential_type is not CredentialType.BROWSER_SESSION:
            raise ValueError(f"Credential '{credential_id}' is not a browser_session credential")
        if meta.scope is not CredentialScope.PERSONAL or meta.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Personal browser session metadata belongs exclusively to its owner")
        if meta.is_revoked:
            return BrowserSessionSummary(
                credential_id=meta.credential_id,
                name=meta.name,
                scope=meta.scope.value,
                allowed_domains=(),
                cookie_count=0,
                cookie_names=(),
                source="revoked",
                synced_at=meta.updated_at.isoformat(),
                expires_at=None,
                is_revoked=True,
            )
        secret = self._vault_service.resolve_for_runtime_use(ctx, credential_id)
        domains = tuple(json.loads(secret.get("allowed_domains_json") or "[]"))
        cookies = json.loads(secret.get("cookies_json") or "[]")
        cookie_names = tuple(dict.fromkeys(str(c.get("name") or "") for c in cookies if isinstance(c, Mapping) and c.get("name")))
        return BrowserSessionSummary(
            credential_id=meta.credential_id,
            name=meta.name,
            scope=meta.scope.value,
            allowed_domains=domains,
            cookie_count=len(cookies),
            cookie_names=cookie_names,
            source=str(secret.get("source") or "browser_session"),
            synced_at=str(secret.get("synced_at") or meta.updated_at.isoformat()),
            expires_at=str(secret.get("expires_at") or "") or None,
            is_revoked=False,
        )

    def execute_http_session_request(
        self,
        ctx: TenantContext,
        *,
        credential_id: str,
        url: str,
        method: str = "GET",
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        body: str | None = None,
        json_body: Any = None,
        timeout: float = 15.0,
        connection_id: str | None = None,
        parse_mode: str = "auto",
    ) -> dict[str, Any]:
        """Execute an authenticated HTTP request using a personal browser session credential with strict domain & redaction guards."""
        meta = self._vault_service.get_credential(ctx, credential_id)
        if meta.credential_type is not CredentialType.BROWSER_SESSION:
            raise ValueError(f"Credential '{credential_id}' is not a browser_session credential")
        if meta.scope is not CredentialScope.PERSONAL or meta.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Personal browser session can only be executed by its owner")

        secret = self._vault_service.resolve_for_runtime_use(ctx, credential_id)
        allowed_domains = normalize_allowed_domains(json.loads(secret.get("allowed_domains_json") or "[]"))
        cookies_raw = json.loads(secret.get("cookies_json") or "[]")
        stored_headers = json.loads(secret.get("headers_json") or "{}")
        user_agent = str(secret.get("user_agent") or "").strip()

        clean_url = validate_outbound_http_url(
            url, purpose="HTTP session request URL", allow_query=True, require_resolution=True
        )
        parsed = urlparse(clean_url)
        target_host = (parsed.hostname or "").strip().lower()
        target_path = parsed.path or "/"
        is_https = parsed.scheme == "https"

        if not host_matches_allowed_domains(target_host, allowed_domains):
            audit(
                self._audits, ctx, "browser_session.request.denied_domain", "browser_session", credential_id,
                metadata={"target_host": target_host, "allowed_domains": list(allowed_domains)},
                outcome=AuditOutcome.DENY,
            )
            raise AuthorizationError(
                f"Target host '{target_host}' is outside browser session allowed_domains {list(allowed_domains)}"
            )

        # Build SecretRefs for sensitive cookie/header values (len >= 4 avoids corrupting ordinary digits/flags).
        secret_refs: list[SecretRef] = []
        matched_pairs: list[str] = []
        now_ts = datetime.now(UTC).timestamp()
        had_cookies = bool(isinstance(cookies_raw, list) and len(cookies_raw) > 0)
        expired_cookie_count = 0

        # Pre-flight session expiry check from stored metadata.
        stored_exp_raw = str(secret.get("expires_at") or "").strip()
        session_known_expired = False
        if stored_exp_raw:
            try:
                exp_dt = datetime.fromisoformat(stored_exp_raw)
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=UTC)
                if exp_dt.timestamp() <= now_ts:
                    session_known_expired = True
            except ValueError:
                pass

        for c in cookies_raw if isinstance(cookies_raw, list) else []:
            if not isinstance(c, Mapping):
                continue
            cname = str(c.get("name") or "")
            cval = str(c.get("value") or "")
            cdom = str(c.get("domain") or "").strip().lower().lstrip(".")
            chost_only = bool(c.get("hostOnly", False))
            cpath = str(c.get("path") or "/")
            csec = bool(c.get("secure", False))
            cexp = c.get("expires")
            if len(cval) >= 4:
                secret_refs.append(SecretRef(name=f"browser_cookie.{cname}", value=cval))
            if isinstance(cexp, (int, float)) and cexp > 0 and float(cexp) <= now_ts:
                expired_cookie_count += 1
                continue
            if csec and not is_https and target_host not in _LOOPBACK_HOSTS:
                continue
            if chost_only:
                if target_host != cdom:
                    continue
            elif not host_matches_allowed_domains(target_host, [cdom]):
                continue
            if not _cookie_path_matches(target_path, cpath):
                continue
            matched_pairs.append(f"{cname}={cval}")

        auth_headers: dict[str, str] = {}
        has_stored_auth = False
        if user_agent:
            auth_headers["User-Agent"] = user_agent
        if isinstance(stored_headers, Mapping):
            for hk, hv in stored_headers.items():
                val = str(hv)
                auth_headers[str(hk)] = val
                hkl = str(hk).lower()
                if hkl == "authorization" and val.strip():
                    has_stored_auth = True
                if hkl in {"authorization", "cookie", "x-csrf-token", "x-xsrf-token"} and len(val) >= 4:
                    secret_refs.append(SecretRef(name=f"browser_header.{hk}", value=val))

        # Fail closed before outbound I/O if stored session/cookies have already expired.
        if (session_known_expired and not matched_pairs and not has_stored_auth) or (
            had_cookies and expired_cookie_count > 0 and not matched_pairs and not has_stored_auth
        ):
            if connection_id and self._connector_service is not None:
                self._connector_service.mark_connection_status(
                    ctx, connection_id, status=ConnectionStatus.EXPIRED
                )
            audit(
                self._audits, ctx, "browser_session.request.expired", "browser_session", credential_id,
                metadata={"target_host": target_host, "reason": "cookies_expired"},
                outcome=AuditOutcome.DENY,
            )
            return {
                "ok": False,
                "session_expired": True,
                "auth_expired": True,
                "diagnosis": "session_expired",
                "status_code": 401,
                "url": clean_url,
                "message": "浏览器登录态已过期，请重新同步或导入会话。",
            }

        if matched_pairs:
            cookie_hdr = "; ".join(matched_pairs)
            auth_headers["Cookie"] = cookie_hdr
            if len(cookie_hdr) >= 4:
                secret_refs.append(SecretRef(name="browser_cookie_header", value=cookie_hdr))

        res = execute_guarded_http_request(
            url=clean_url,
            method=method,
            caller_headers=headers,
            auth_headers=auth_headers,
            params=params,
            body=body,
            json_body=json_body,
            timeout=timeout,
            allowed_domains=allowed_domains,
            secret_refs=secret_refs,
            parse_mode=parse_mode,
            auth_kind="browser_session",
            purpose="HTTP session request URL",
        )

        status_code = int(res.get("status_code") or 0)
        if res.get("session_expired"):
            if connection_id and self._connector_service is not None:
                self._connector_service.mark_connection_status(
                    ctx, connection_id, status=ConnectionStatus.EXPIRED
                )
            audit(
                self._audits, ctx, "browser_session.request.expired", "browser_session", credential_id,
                metadata={"target_host": target_host, "status_code": status_code},
                outcome=AuditOutcome.DENY,
            )
            return res

        if status_code == 403:
            audit(
                self._audits, ctx, "browser_session.request.forbidden", "browser_session", credential_id,
                metadata={"target_host": target_host, "status_code": status_code},
                outcome=AuditOutcome.DENY,
            )
            return res

        audit(
            self._audits, ctx, "browser_session.request", "browser_session", credential_id,
            metadata={"method": res.get("method"), "target_host": target_host, "status_code": status_code},
        )
        return res
