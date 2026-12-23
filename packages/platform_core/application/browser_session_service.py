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
from agent.redaction import SecretRef, redact_diagnostic_text, replace_known_secrets
from websockets.sync.client import connect as ws_connect

from packages.platform_core.application.audit import audit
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
_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")
_COOKIE_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_ALLOWED_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"})
_BLOCKED_CALLER_HEADERS = frozenset({"cookie", "host", "authorization", "proxy-authorization"})
_LOGIN_REDIRECT_RE = re.compile(r"(?i)(?:^|/)(?:login|signin|sign-in|sso|oauth|auth/login|accounts/login)(?:/|$|\?)")
_MAX_RESPONSE_BYTES = 65536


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
    if status_code not in {301, 302, 303, 307, 308} or not location:
        return False
    loc_parsed = urlparse(location.strip())
    return bool(_LOGIN_REDIRECT_RE.search(loc_parsed.path or ""))


def normalize_allowed_domains(domains: Sequence[str]) -> tuple[str, ...]:
    """Normalize and validate explicit domain whitelist (no wildcards, no empty entries)."""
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
    if not out:
        raise ValueError("allowed_domains must contain at least one explicit target domain")
    return tuple(out)


def host_matches_allowed_domains(host: str, allowed_domains: Sequence[str]) -> bool:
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
                elif kl in {"user-agent", "authorization", "x-csrf-token", "x-xsrf-token"}:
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

        clean_method = (method or "GET").strip().upper()
        if clean_method not in _ALLOWED_METHODS:
            raise ValueError(f"Unsupported HTTP method: {clean_method}")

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

        req_headers: dict[str, str] = {}
        has_stored_auth = False
        if user_agent:
            req_headers["User-Agent"] = user_agent
        if isinstance(stored_headers, Mapping):
            for hk, hv in stored_headers.items():
                val = str(hv)
                req_headers[str(hk)] = val
                hkl = str(hk).lower()
                if hkl == "authorization" and val.strip():
                    has_stored_auth = True
                if hkl in {"authorization", "cookie", "x-csrf-token", "x-xsrf-token"} and len(val) >= 4:
                    secret_refs.append(SecretRef(name=f"browser_header.{hk}", value=val))
        if headers:
            for hk, hv in headers.items():
                if str(hk).lower() in _BLOCKED_CALLER_HEADERS:
                    continue  # Never allow caller to override/smuggle Cookie, Host, or Authorization
                req_headers[str(hk)] = str(hv)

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
                "status_code": 401,
                "url": clean_url,
                "message": "浏览器登录态已过期，请重新同步或导入会话。",
            }

        if matched_pairs:
            cookie_hdr = "; ".join(matched_pairs)
            req_headers["Cookie"] = cookie_hdr
            if len(cookie_hdr) >= 4:
                secret_refs.append(SecretRef(name="browser_cookie_header", value=cookie_hdr))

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
            safe_err = redact_diagnostic_text(str(exc), secret_refs)
            raise RuntimeError(f"HTTP session request failed: {safe_err}") from None

        location_hdr = resp_headers_raw.get("location") or resp_headers_raw.get("Location") or ""
        if status_code == 401 or _is_login_redirect(status_code, location_hdr):
            if connection_id and self._connector_service is not None:
                self._connector_service.mark_connection_status(
                    ctx, connection_id, status=ConnectionStatus.EXPIRED
                )
            audit(
                self._audits, ctx, "browser_session.request.expired", "browser_session", credential_id,
                metadata={"target_host": target_host, "status_code": status_code},
                outcome=AuditOutcome.DENY,
            )
            return {
                "ok": False,
                "session_expired": True,
                "status_code": status_code,
                "url": clean_url,
                "message": "浏览器登录态已过期，请重新同步本地 Chrome 登录态。",
            }

        if status_code == 403:
            audit(
                self._audits, ctx, "browser_session.request.forbidden", "browser_session", credential_id,
                metadata={"target_host": target_host, "status_code": status_code},
                outcome=AuditOutcome.DENY,
            )
            return {
                "ok": False,
                "session_expired": False,
                "status_code": status_code,
                "url": clean_url,
                "message": "目标资源拒绝访问（HTTP 403），当前会话仍有效但无该资源权限。",
            }

        # Redact every known cookie/header value from returned response text and headers.
        raw_text = raw_body_bytes.decode(encoding, errors="replace")[:32000]
        redacted_body = replace_known_secrets(raw_text, secret_refs)
        safe_resp_headers = {
            k: replace_known_secrets(v, secret_refs)
            for k, v in resp_headers_raw.items()
            if k.lower() not in {"set-cookie"}
        }
        audit(
            self._audits, ctx, "browser_session.request", "browser_session", credential_id,
            metadata={"method": clean_method, "target_host": target_host, "status_code": status_code},
        )
        return {
            "ok": 200 <= status_code < 400,
            "session_expired": False,
            "status_code": status_code,
            "url": clean_url,
            "content_type": resp_headers_raw.get("content-type", resp_headers_raw.get("Content-Type", "")),
            "headers": safe_resp_headers,
            "body": redacted_body,
        }
