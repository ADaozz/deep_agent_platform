"""Connector Center application service: MCP Definitions, Installations, Connections, OAuth Refresh, and Grants.

Reuses deep-agent-core `agent.mcp.adapter` for MCP protocol transport, tool adaptation, and secret redaction.
Security invariants:
- Untrusted stdio MCP MUST NEVER run in the shared FastAPI API process (`allow_stdio_exec=False`).
- Revoked or expired personal connections MUST fail closed and NEVER fall back to an organization service credential.
- Secrets live only in OpenBao; no plaintext secrets are stored in PostgreSQL or returned to clients.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import math
import os
import re
import secrets
import shutil
import threading
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx
from agent.mcp.adapter import LoadedServer, SyncAsyncBridge, _load, close_client
from agent.mcp.config import MCPServerConfig
from agent.mcp.contracts import external_tool_name, valid_server_name
from agent.redaction import SecretRef

from packages.platform_core.application.audit import audit
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.application.vault_service import CredentialVaultService
from packages.platform_core.domain.audit import AuditOutcome
from packages.platform_core.domain.connectors import (
    ConnectionStatus,
    ConnectorAuthMode,
    ConnectorAuthType,
    ConnectorConnection,
    ConnectorDefinition,
    ConnectorGrant,
    ConnectorInstallation,
    ConnectorRepository,
    ConnectorScope,
    ConnectorTransport,
    SMTPPort,
)
from packages.platform_core.domain.credentials import CredentialScope, CredentialType
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.network_policy import validate_outbound_http_url, validate_outbound_smtp_url
from packages.platform_core.domain.ports import AuditRepository, CredentialVaultPort
from packages.platform_core.domain.rbac import AuthorizationResolver
from packages.platform_core.domain.scope import matches_policy_pattern
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext


def _safe_httpx_client(*, timeout: float = 15.0) -> httpx.Client:
    """Egress-guarded httpx.Client enforcing DNS-rebinding & SSRF checks on every request with redirects disabled."""

    def _check_request(request: httpx.Request) -> None:
        validate_outbound_http_url(
            str(request.url),
            purpose="outbound HTTP request",
            allow_query=True,
            require_resolution=True,
        )

    return httpx.Client(
        timeout=timeout,
        follow_redirects=False,
        event_hooks={"request": [_check_request]},
    )


def _safe_mcp_http_client(**kwargs: Any) -> httpx.AsyncClient:
    """Egress-guarded AsyncClient factory for MCP StreamableHttpTransport (no redirects + SSRF hook)."""

    async def _check_async_request(request: httpx.Request) -> None:
        validate_outbound_http_url(
            str(request.url),
            purpose="MCP outbound HTTP request",
            allow_query=True,
            require_resolution=True,
        )

    client_kwargs = dict(kwargs)
    client_kwargs["follow_redirects"] = False
    client_kwargs.setdefault("trust_env", False)
    existing_hooks = dict(client_kwargs.get("event_hooks") or {})
    req_hooks = list(existing_hooks.get("request") or [])
    req_hooks.insert(0, _check_async_request)
    existing_hooks["request"] = req_hooks
    client_kwargs["event_hooks"] = existing_hooks
    return httpx.AsyncClient(**client_kwargs)


def _parse_expires_in(raw: Any) -> datetime | None:
    """Parse OAuth `expires_in` (seconds as positive int/float/numeric string) safely into UTC expiry."""
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        secs = float(raw)
        if math.isfinite(secs) and secs > 0:
            return datetime.now(UTC) + timedelta(seconds=int(secs))
    except (TypeError, ValueError, OverflowError):
        return None
    return None


logger = logging.getLogger(__name__)

_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]+$")
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_URL_SECRET_RE = re.compile(r"(?i)(token|access_token|api_key|apikey|key|password|secret|bearer)=")
_OAUTH_STATE_RE = re.compile(r"^[A-Za-z0-9_-]{3,128}$")
_OAUTH_STATE_TTL = timedelta(minutes=10)


@dataclass(frozen=True)
class AuthorizedConnectorContext:
    """Live-verified authorization decision for a single user/project/installation."""

    definition: ConnectorDefinition
    installation: ConnectorInstallation
    connection: ConnectorConnection | None
    allowed_remote_tools: tuple[str, ...] | None  # None means all non-denied tools
    tool_policies: dict[str, str]
    max_calls_per_run: int
    credential_id: str | None


@dataclass
class ActiveMCPSession:
    """Open Core MCP client & bridge handle that MUST be closed when the run finishes."""

    installation_id: str
    slug: str
    bridge: SyncAsyncBridge
    loaded: LoadedServer
    _closed: bool = False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.bridge.call(close_client(self.loaded.client), timeout=5.0)
        except Exception as exc:  # noqa: BLE001
            logger.debug("MCP client close ignored: %s", exc)
        try:
            self.bridge.shutdown()
        except Exception as exc:  # noqa: BLE001
            logger.debug("MCP bridge shutdown ignored: %s", exc)


class ConnectorService:
    """Manages Connector Definitions, Installations, Connections (with OAuth refresh), Grants, and Core MCP sessions."""

    def __init__(
        self,
        *,
        repo: ConnectorRepository,
        vault_service: CredentialVaultService,
        vault_port: CredentialVaultPort,
        smtp: SMTPPort | None = None,
        tenancy: TenancyService | None = None,
        audits: AuditRepository | None = None,
        policy_service: Any = None,
        resource_links: Any = None,
        allow_stdio_exec: bool = False,
        connect_timeout: float = 15.0,
        call_timeout: float = 30.0,
    ) -> None:
        self._repo = repo
        self._vault_service = vault_service
        self._vault_port = vault_port
        self._smtp = smtp
        self._tenancy = tenancy
        self._audits = audits
        self._policy_service = policy_service
        self._resource_links = resource_links
        self._browser_session_service: Any = None
        self._allow_stdio_exec = allow_stdio_exec
        self._connect_timeout = connect_timeout
        self._call_timeout = call_timeout
        self._refresh_locks_guard = threading.Lock()
        self._refresh_locks: dict[str, threading.Lock] = {}
        self._attention_notifier: Any = None

    @property
    def smtp(self) -> SMTPPort:
        if self._smtp is None:
            raise RuntimeError("SMTP 服务未配置")
        return self._smtp

    def set_attention_notifier(self, notifier: Any) -> None:
        self._attention_notifier = notifier

    def _notify_attention(self, ctx: TenantContext) -> None:
        notifier = self._attention_notifier
        if notifier is not None:
            notifier.notify_blocking_change(ctx, broadcast_tenant=False)

    def _connection_refresh_lock(self, connection_id: str) -> threading.Lock:
        with self._refresh_locks_guard:
            lock = self._refresh_locks.get(connection_id)
            if lock is None:
                lock = threading.Lock()
                self._refresh_locks[connection_id] = lock
            return lock

    def set_browser_session_service(self, browser_session_service: Any) -> None:
        self._browser_session_service = browser_session_service

    def mark_connection_status(
        self,
        ctx: TenantContext,
        connection_id: str,
        *,
        status: ConnectionStatus,
    ) -> None:
        self._repo.update_connection_status(ctx, connection_id, status=status)
        self._notify_attention(ctx)

    def _effective_policy(self, ctx: TenantContext, project_id: str | None = None) -> Any:
        if self._policy_service is not None:
            return self._policy_service.get_effective_policy(ctx, project_id=project_id)
        from packages.platform_core.domain.scope import SecurityPolicy, merge_policies

        return merge_policies(SecurityPolicy.default_org(ctx.tenant_id))


    @staticmethod
    def _require_org_admin(ctx: TenantContext, message: str) -> None:
        if not ctx.is_org_admin_or_owner:
            raise AuthorizationError(message)

    def _require_project_connector_admin(self, ctx: TenantContext, project_id: str | None) -> str:
        if not project_id or not project_id.strip():
            raise ValueError("Project-scoped connector requires project_id")
        clean_pid = project_id.strip()
        if self._tenancy is not None:
            self._tenancy.require_project_access(ctx, clean_pid, minimum_role=ProjectRole.PROJECT_ADMIN)
        return clean_pid

    # ------------------------------------------------------------------
    # 1. Definitions
    # ------------------------------------------------------------------

    def create_definition(
        self,
        ctx: TenantContext,
        *,
        scope: ConnectorScope,
        project_id: str | None = None,
        slug: str,
        display_name: str,
        description: str = "",
        transport: ConnectorTransport = ConnectorTransport.STREAMABLE_HTTP,
        endpoint_url: str | None = None,
        stdio_command: str | None = None,
        stdio_args: Sequence[str] = (),
        stdio_env_allowlist: Sequence[str] = (),
        auth_type: ConnectorAuthType = ConnectorAuthType.NONE,
        api_key_header: str = "X-API-Key",
        oauth_config: Mapping[str, Any] | None = None,
    ) -> ConnectorDefinition:
        clean_pid: str | None = None
        if (
            transport is ConnectorTransport.HTTP_SESSION
            or auth_type is ConnectorAuthType.BROWSER_SESSION
        ) and scope is not ConnectorScope.PERSONAL:
            raise AuthorizationError(
                "Browser session / HTTP session connectors are strictly restricted to personal scope "
                "and cannot be shared with organizations or projects"
            )
        if scope is ConnectorScope.ORGANIZATION:
            self._require_org_admin(ctx, "Only organization admins or owners can create organization connectors")
        elif scope is ConnectorScope.PROJECT:
            clean_pid = self._require_project_connector_admin(ctx, project_id)
        else:
            eff_policy = self._effective_policy(ctx)
            if not eff_policy.allow_personal_connectors:
                raise AuthorizationError("Personal connectors are disabled by organization security policy")
        clean_slug = slug.strip()
        if not valid_server_name(clean_slug):
            raise ValueError("Connector slug must start with a letter and contain only letters, digits, '_' or '-' (no '__')")
        clean_name = display_name.strip()
        if not clean_name:
            raise ValueError("Display name is required")

        clean_url: str | None = None
        clean_cmd: str | None = None
        clean_args: list[str] = []
        clean_env: list[str] = []
        if transport in {ConnectorTransport.STREAMABLE_HTTP, ConnectorTransport.HTTP_SESSION}:
            clean_url = validate_outbound_http_url(
                endpoint_url or "", purpose="Connector endpoint_url", allow_query=True
            )
            parsed = urlparse(clean_url)
            if _URL_SECRET_RE.search(parsed.query or ""):
                raise ValueError("Do not embed secrets in endpoint_url query parameters; bind a credential instead")
        elif transport is ConnectorTransport.SMTP:
            clean_url = validate_outbound_smtp_url(endpoint_url or "", purpose="SMTP endpoint_url")
        else:
            clean_cmd = (stdio_command or "").strip()
            if not clean_cmd or any(c in clean_cmd for c in "\r\n;&|`$"):
                raise ValueError("stdio connector requires a clean executable command")
            clean_args = [str(a) for a in stdio_args]
            for env_name in stdio_env_allowlist:
                if not _ENV_NAME_RE.fullmatch(env_name):
                    raise ValueError(f"Invalid stdio env variable name: {env_name!r}")
                clean_env.append(env_name)

        clean_header = (api_key_header or "X-API-Key").strip()
        if not _HEADER_NAME_RE.fullmatch(clean_header):
            raise ValueError("Invalid API key header name")

        oauth_cfg = dict(oauth_config or {})
        if auth_type is ConnectorAuthType.OAUTH:
            for req in ("authorize_url", "token_url", "client_id"):
                if not str(oauth_cfg.get(req) or "").strip():
                    raise ValueError(f"OAuth connector requires oauth_config.{req}")
            validate_outbound_http_url(
                str(oauth_cfg["authorize_url"]), purpose="OAuth authorize_url", allow_query=True
            )
            validate_outbound_http_url(
                str(oauth_cfg["token_url"]), purpose="OAuth token_url", allow_query=False
            )

        created = self._repo.create_definition(
            ctx,
            scope=scope,
            project_id=clean_pid,
            slug=clean_slug,
            display_name=clean_name,
            description=description.strip(),
            transport=transport,
            endpoint_url=clean_url,
            stdio_command=clean_cmd,
            stdio_args=clean_args,
            stdio_env_allowlist=clean_env,
            auth_type=auth_type,
            api_key_header=clean_header,
            oauth_config=oauth_cfg,
        )
        audit(
            self._audits, ctx, "connector.definition.create", "connector_definition", created.definition_id,
            metadata={"slug": clean_slug, "transport": transport.value, "scope": scope.value, "project_id": clean_pid},
        )
        return created

    def list_definitions(self, ctx: TenantContext) -> list[ConnectorDefinition]:
        return self._repo.list_definitions(ctx)

    def delete_definition(self, ctx: TenantContext, definition_id: str) -> bool:
        existing = self._repo.get_definition(ctx, definition_id)
        if existing is None:
            return False
        if existing.scope is ConnectorScope.ORGANIZATION:
            self._require_org_admin(ctx, "Only organization admins or owners can delete organization connectors")
        elif existing.scope is ConnectorScope.PROJECT:
            self._require_project_connector_admin(ctx, existing.project_id)
        elif existing.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Cannot delete another user's connector definition")
        deleted = self._repo.delete_definition(ctx, definition_id)
        if deleted:
            audit(self._audits, ctx, "connector.definition.delete", "connector_definition", definition_id)
        return deleted

    # ------------------------------------------------------------------
    # 2. Installations
    # ------------------------------------------------------------------

    def create_installation(
        self,
        ctx: TenantContext,
        *,
        definition_id: str,
        scope: ConnectorScope,
        project_id: str | None = None,
        auth_mode: ConnectorAuthMode | None = None,
        service_credential_id: str | None = None,
    ) -> ConnectorInstallation:
        defn = self._repo.get_definition(ctx, definition_id)
        if defn is None:
            raise ResourceNotFoundError(f"Connector definition '{definition_id}' not found")
        if (
            defn.transport is ConnectorTransport.HTTP_SESSION
            or defn.auth_type is ConnectorAuthType.BROWSER_SESSION
        ) and scope is not ConnectorScope.PERSONAL:
            raise AuthorizationError(
                "Browser session / HTTP session connectors can only be installed in personal scope"
            )
        clean_pid = project_id.strip() if project_id and project_id.strip() else None
        if scope is ConnectorScope.ORGANIZATION:
            self._require_org_admin(ctx, "Only organization admins or owners can install organization connectors")
            if defn.scope is ConnectorScope.PERSONAL:
                raise AuthorizationError("Cannot install a personal connector definition at organization scope")
        elif scope is ConnectorScope.PROJECT:
            clean_pid = self._require_project_connector_admin(ctx, clean_pid)
            if defn.scope is ConnectorScope.PERSONAL:
                raise AuthorizationError("Cannot install a personal connector definition at project scope")
        elif clean_pid and self._tenancy is not None:
            self._tenancy.require_project_access(ctx, clean_pid, minimum_role=ProjectRole.PROJECT_ADMIN)

        if auth_mode is None:
            if defn.auth_type is ConnectorAuthType.NONE:
                eff_mode = ConnectorAuthMode.NONE
            elif scope is ConnectorScope.PERSONAL:
                eff_mode = ConnectorAuthMode.MEMBER_OAUTH if defn.auth_type is ConnectorAuthType.OAUTH else ConnectorAuthMode.PERSONAL_SECRET
            elif service_credential_id:
                eff_mode = ConnectorAuthMode.ORG_SERVICE_IDENTITY
            else:
                eff_mode = ConnectorAuthMode.MEMBER_OAUTH if defn.auth_type is ConnectorAuthType.OAUTH else ConnectorAuthMode.MEMBER_PERSONAL
        else:
            eff_mode = auth_mode

        if eff_mode is ConnectorAuthMode.ORG_SERVICE_IDENTITY:
            if scope is ConnectorScope.ORGANIZATION:
                self._require_org_admin(ctx, "Only organization admins or owners can configure organization service identity")
            elif scope is ConnectorScope.PROJECT:
                self._require_project_connector_admin(ctx, clean_pid)
            else:
                raise AuthorizationError("Personal connector installations cannot use org_service_identity")
            if not service_credential_id:
                raise ValueError("org_service_identity requires service_credential_id")
            self._vault_service.authorize_binding(ctx, service_credential_id)
        elif service_credential_id:
            # Never store a service credential on member-auth installations (defense in depth against fallback).
            raise ValueError("service_credential_id is only permitted for auth_mode=org_service_identity")

        inst = self._repo.create_installation(
            ctx,
            definition_id=definition_id,
            scope=scope,
            project_id=clean_pid,
            auth_mode=eff_mode,
            service_credential_id=service_credential_id if eff_mode is ConnectorAuthMode.ORG_SERVICE_IDENTITY else None,
        )
        audit(
            self._audits, ctx, "connector.installation.create", "connector_installation", inst.installation_id,
            metadata={"definition_id": definition_id, "scope": scope.value, "auth_mode": eff_mode.value},
        )
        return inst

    def list_installations(self, ctx: TenantContext) -> list[dict[str, Any]]:
        defs = {d.definition_id: d for d in self._repo.list_definitions(ctx)}
        conns = {c.installation_id: c for c in self._repo.list_connections(ctx) if c.principal_id == ctx.principal_id}
        out: list[dict[str, Any]] = []
        for inst in self._repo.list_installations(ctx):
            defn = defs.get(inst.definition_id)
            if defn is None:
                continue
            my_conn = conns.get(inst.installation_id)
            out.append(
                {
                    "installation": inst,
                    "definition": defn,
                    "my_connection": my_conn,
                }
            )
        return out

    def update_installation(
        self,
        ctx: TenantContext,
        installation_id: str,
        *,
        enabled: bool | None = None,
        tool_policies: Mapping[str, str] | None = None,
    ) -> ConnectorInstallation:
        inst = self._repo.get_installation(ctx, installation_id)
        if inst is None or inst.revoked_at is not None:
            raise ResourceNotFoundError(f"Connector installation '{installation_id}' not found")
        if inst.scope is ConnectorScope.ORGANIZATION:
            self._require_org_admin(ctx, "Only organization admins or owners can modify organization installations")
        elif inst.scope is ConnectorScope.PROJECT:
            self._require_project_connector_admin(ctx, inst.project_id)
        elif inst.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Cannot modify another user's installation")
        clean_policies: dict[str, str] | None = None
        if tool_policies is not None:
            clean_policies = {}
            for k, v in tool_policies.items():
                if v not in {"allow", "deny"}:
                    raise ValueError(f"Invalid tool policy for {k!r}: {v!r} (expected 'allow' or 'deny')")
                clean_policies[str(k)] = v
        updated = self._repo.update_installation(
            ctx, installation_id, enabled=enabled, tool_policies=clean_policies
        )
        assert updated is not None
        audit(
            self._audits, ctx, "connector.installation.update", "connector_installation", installation_id,
            metadata={"enabled": updated.enabled},
        )
        return updated

    def revoke_installation(self, ctx: TenantContext, installation_id: str) -> bool:
        inst = self._repo.get_installation(ctx, installation_id)
        if inst is None:
            return False
        if inst.scope is ConnectorScope.ORGANIZATION:
            self._require_org_admin(ctx, "Only organization admins or owners can revoke organization installations")
        elif inst.scope is ConnectorScope.PROJECT:
            self._require_project_connector_admin(ctx, inst.project_id)
        elif inst.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Cannot revoke another user's installation")
        revoked = self._repo.revoke_installation(ctx, installation_id)
        if revoked:
            audit(self._audits, ctx, "connector.installation.revoke", "connector_installation", installation_id)
        return revoked

    # ------------------------------------------------------------------
    # 3. Connections & OAuth Authorization / Token Refresh
    # ------------------------------------------------------------------

    def connect_personal(
        self,
        ctx: TenantContext,
        *,
        installation_id: str,
        credential_id: str | None = None,
        secret_payload: Mapping[str, Any] | None = None,
        account_label: str | None = None,
        scopes: Sequence[str] = (),
        token_expires_at: datetime | None = None,
    ) -> ConnectorConnection:
        inst = self._repo.get_installation(ctx, installation_id)
        if inst is None or inst.revoked_at is not None:
            raise ResourceNotFoundError(f"Connector installation '{installation_id}' not found")
        defn = self._repo.get_definition(ctx, inst.definition_id)
        if defn is None:
            raise ResourceNotFoundError("Connector definition unavailable")
        if inst.scope is ConnectorScope.PERSONAL and inst.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Cannot connect to another user's personal installation")

        bound_cred_id = credential_id
        if bound_cred_id:
            self._vault_service.authorize_binding(ctx, bound_cred_id)
        elif secret_payload:
            ctype = (
                CredentialType.OAUTH_TOKEN
                if defn.auth_type is ConnectorAuthType.OAUTH
                else CredentialType.API_KEY
            )
            created_cred = self._vault_service.create_credential(
                ctx,
                name=f"connector:{defn.slug}:{ctx.principal_id[:10]}",
                credential_type=ctype,
                scope=CredentialScope.PERSONAL,
                secret_payload=dict(secret_payload),
            )
            bound_cred_id = created_cred.credential_id
        elif defn.auth_type is not ConnectorAuthType.NONE:
            raise ValueError("Provide either credential_id or secret_payload for authenticated connectors")

        conn = self._repo.upsert_connection(
            ctx,
            installation_id=installation_id,
            credential_id=bound_cred_id,
            status=ConnectionStatus.ACTIVE,
            account_label=account_label,
            scopes=scopes,
            token_expires_at=token_expires_at,
        )
        audit(
            self._audits, ctx, "connector.connection.upsert", "connector_connection", conn.connection_id,
            metadata={"installation_id": installation_id, "account_label": account_label},
        )
        self._notify_attention(ctx)
        return conn

    def list_connections(self, ctx: TenantContext, *, installation_id: str | None = None) -> list[ConnectorConnection]:
        return self._repo.list_connections(ctx, installation_id=installation_id)

    def revoke_connection(self, ctx: TenantContext, connection_id: str) -> bool:
        existing = self._repo.get_connection(ctx, connection_id)
        if existing is None:
            return False
        if existing.principal_id != ctx.principal_id and not ctx.is_org_admin_or_owner:
            raise AuthorizationError("Cannot revoke another user's connector connection")
        revoked = self._repo.revoke_connection(ctx, connection_id)
        if revoked:
            audit(
                self._audits, ctx, "connector.connection.revoke", "connector_connection", connection_id,
                metadata={"installation_id": existing.installation_id},
            )
        return revoked

    def start_oauth(
        self,
        ctx: TenantContext,
        *,
        installation_id: str,
        redirect_uri: str,
    ) -> dict[str, str]:
        inst = self._repo.get_installation(ctx, installation_id)
        if inst is None or inst.revoked_at is not None:
            raise ResourceNotFoundError(f"Connector installation '{installation_id}' not found")
        defn = self._repo.get_definition(ctx, inst.definition_id)
        if defn is None or defn.auth_type is not ConnectorAuthType.OAUTH:
            raise ValueError("Installation does not use OAuth authentication")
        clean_redirect = validate_outbound_http_url(redirect_uri, purpose="OAuth redirect_uri", allow_query=False)
        state = f"oauth_{uuid.uuid4().hex}"
        code_verifier = secrets.token_urlsafe(48)
        code_challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest())
            .rstrip(b"=")
            .decode("ascii")
        )
        self._vault_port.put_secret(
            f"platform/oauth_states/{ctx.tenant_id}/{ctx.principal_id}/{state}",
            {
                "installation_id": installation_id,
                "redirect_uri": clean_redirect,
                "code_verifier": code_verifier,
                "created_at": datetime.now(UTC).isoformat(),
            },
        )
        params = {
            "response_type": "code",
            "client_id": str(defn.oauth_config["client_id"]),
            "redirect_uri": clean_redirect,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        scopes = defn.oauth_config.get("scopes")
        if scopes:
            params["scope"] = " ".join(scopes) if isinstance(scopes, list) else str(scopes)
        auth_url = f"{defn.oauth_config['authorize_url']}?{urlencode(params)}"
        return {"authorize_url": auth_url, "state": state, "code_challenge_method": "S256"}

    def complete_oauth(
        self,
        ctx: TenantContext,
        *,
        installation_id: str,
        code: str,
        redirect_uri: str,
        state: str | None = None,
        account_label: str | None = None,
    ) -> ConnectorConnection:
        inst = self._repo.get_installation(ctx, installation_id)
        if inst is None or inst.revoked_at is not None:
            raise ResourceNotFoundError(f"Connector installation '{installation_id}' not found")
        defn = self._repo.get_definition(ctx, inst.definition_id)
        if defn is None or defn.auth_type is not ConnectorAuthType.OAUTH:
            raise ValueError("Installation does not use OAuth authentication")

        clean_state = (state or "").strip()
        if not clean_state:
            raise AuthorizationError("OAuth state parameter is required")
        if not _OAUTH_STATE_RE.fullmatch(clean_state):
            raise AuthorizationError("Invalid or mismatched OAuth state")
        clean_redirect = validate_outbound_http_url(redirect_uri, purpose="OAuth redirect_uri", allow_query=False)
        state_path = f"platform/oauth_states/{ctx.tenant_id}/{ctx.principal_id}/{clean_state}"
        saved = self._vault_port.get_secret(state_path)
        if (
            saved is None
            or saved.get("installation_id") != installation_id
            or saved.get("redirect_uri") != clean_redirect
        ):
            raise AuthorizationError("Invalid or mismatched OAuth state")
        created_raw = saved.get("created_at")
        self._vault_port.delete_secret(state_path)
        if not isinstance(created_raw, str) or not created_raw.strip():
            raise AuthorizationError("Corrupt OAuth state timestamp")
        try:
            created_at = datetime.fromisoformat(created_raw)
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=UTC)
            if datetime.now(UTC) - created_at > _OAUTH_STATE_TTL:
                raise AuthorizationError("OAuth state has expired; restart authorization")
        except ValueError as exc:
            raise AuthorizationError("Corrupt OAuth state timestamp") from exc

        token_url = validate_outbound_http_url(
            str(defn.oauth_config["token_url"]), purpose="OAuth token_url", allow_query=False
        )
        token_payload: dict[str, str] = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": clean_redirect,
            "client_id": str(defn.oauth_config["client_id"]),
        }
        code_verifier = str(saved.get("code_verifier") or "").strip()
        if code_verifier:
            token_payload["code_verifier"] = code_verifier
        client_secret = self._resolve_oauth_client_secret(ctx, defn)
        if client_secret:
            token_payload["client_secret"] = client_secret

        with _safe_httpx_client(timeout=15.0) as http_client:
            resp = http_client.post(token_url, data=token_payload)
        if resp.status_code >= 400:
            raise AuthorizationError(f"OAuth token exchange failed (HTTP {resp.status_code})")
        tok = resp.json()
        access_token = str(tok.get("access_token") or "").strip()
        if not access_token:
            raise AuthorizationError("OAuth token endpoint did not return access_token")
        expires_at = _parse_expires_in(tok.get("expires_in"))
        scopes = tuple(str(tok.get("scope") or "").split())
        secret_body: dict[str, Any] = {
            "access_token": access_token,
            "token_type": str(tok.get("token_type") or "Bearer"),
        }
        if tok.get("refresh_token"):
            secret_body["refresh_token"] = str(tok["refresh_token"])
        if expires_at is not None:
            secret_body["expires_at"] = expires_at.isoformat()

        conn = self.connect_personal(
            ctx,
            installation_id=installation_id,
            secret_payload=secret_body,
            account_label=account_label or str(tok.get("account_label") or ""),
            scopes=scopes,
            token_expires_at=expires_at,
        )
        audit(
            self._audits, ctx, "connector.oauth.connected", "connector_connection", conn.connection_id,
            metadata={"installation_id": installation_id},
        )
        return conn

    def _resolve_oauth_client_secret(self, ctx: TenantContext, defn: ConnectorDefinition) -> str | None:
        cred_id = defn.oauth_config.get("client_secret_credential_id")
        if not cred_id:
            return None
        try:
            secret = self._vault_service.resolve_for_runtime_use(ctx, str(cred_id))
        except Exception:  # noqa: BLE001
            return None
        val = secret.get("client_secret") or secret.get("secret") or secret.get("api_key")
        return str(val) if val else None

    def _refresh_oauth_if_needed(
        self,
        ctx: TenantContext,
        defn: ConnectorDefinition,
        conn: ConnectorConnection,
        secret: dict[str, Any],
    ) -> dict[str, Any]:
        exp = conn.token_expires_at
        if exp is None and isinstance(secret.get("expires_at"), str):
            try:
                exp = datetime.fromisoformat(secret["expires_at"])
            except ValueError:
                exp = None
        if exp is None:
            return secret
        now = datetime.now(UTC)
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=UTC)
        if exp > now + timedelta(seconds=30):
            return secret

        with self._connection_refresh_lock(conn.connection_id):
            latest_conn = self._repo.get_connection(ctx, conn.connection_id)
            if latest_conn is not None and latest_conn.token_expires_at is not None:
                latest_exp = latest_conn.token_expires_at
                if latest_exp.tzinfo is None:
                    latest_exp = latest_exp.replace(tzinfo=UTC)
                if latest_exp > datetime.now(UTC) + timedelta(seconds=30) and latest_conn.credential_id:
                    return self._vault_service.resolve_for_runtime_use(ctx, latest_conn.credential_id)

            refresh_token = str(secret.get("refresh_token") or "").strip()
            token_url = str(defn.oauth_config.get("token_url") or "").strip()
            if not refresh_token or not token_url or not conn.credential_id:
                self._repo.update_connection_status(ctx, conn.connection_id, status=ConnectionStatus.EXPIRED)
                self._notify_attention(ctx)
                raise AuthorizationError("OAuth token expired and cannot be refreshed; reconnect required")

            payload: dict[str, str] = {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": str(defn.oauth_config.get("client_id") or ""),
            }
            client_secret = self._resolve_oauth_client_secret(ctx, defn)
            if client_secret:
                payload["client_secret"] = client_secret

            try:
                safe_token_url = validate_outbound_http_url(token_url, purpose="OAuth token_url", allow_query=False)
                with _safe_httpx_client(timeout=15.0) as http_client:
                    resp = http_client.post(safe_token_url, data=payload)
                if resp.status_code >= 400:
                    raise RuntimeError(f"HTTP {resp.status_code}")
                tok = resp.json()
                new_access = str(tok.get("access_token") or "").strip()
                if not new_access:
                    raise RuntimeError("Missing access_token in refresh response")
            except Exception as exc:
                self._repo.update_connection_status(ctx, conn.connection_id, status=ConnectionStatus.EXPIRED)
                self._notify_attention(ctx)
                audit(
                    self._audits, ctx, "connector.oauth.refresh", "connector_connection", conn.connection_id,
                    metadata={"error": str(exc)[:160]},
                    outcome=AuditOutcome.DENY,
                )
                raise AuthorizationError("OAuth token refresh failed; reconnect required") from exc

            new_exp = _parse_expires_in(tok.get("expires_in"))
            rotated_secret = {
                **secret,
                "access_token": new_access,
                "refresh_token": str(tok.get("refresh_token") or refresh_token),
                "token_type": str(tok.get("token_type") or secret.get("token_type") or "Bearer"),
            }
            if new_exp is not None:
                rotated_secret["expires_at"] = new_exp.isoformat()
            self._vault_service.rotate_credential(
                ctx,
                conn.credential_id,
                secret_payload={k: str(v) for k, v in rotated_secret.items()},
            )
            self._repo.update_connection_status(
                ctx,
                conn.connection_id,
                status=ConnectionStatus.ACTIVE,
                token_expires_at=new_exp,
            )
            self._notify_attention(ctx)
            audit(
                self._audits, ctx, "connector.oauth.refresh", "connector_connection", conn.connection_id,
                metadata={"installation_id": conn.installation_id},
            )
            return rotated_secret

    # ------------------------------------------------------------------
    # 4. Grants
    # ------------------------------------------------------------------

    def create_grant(
        self,
        ctx: TenantContext,
        *,
        installation_id: str,
        principal_id: str | None = None,
        project_id: str | None = None,
        allowed_tools: Sequence[str] = (),
        tool_policies: Mapping[str, str] | None = None,
        max_calls_per_run: int = 12,
    ) -> ConnectorGrant:
        inst = self._repo.get_installation(ctx, installation_id)
        if inst is None or inst.revoked_at is not None:
            raise ResourceNotFoundError(f"Connector installation '{installation_id}' not found")
        if inst.scope is ConnectorScope.ORGANIZATION:
            self._require_org_admin(ctx, "Only organization admins or owners can manage grants on organization connectors")
        elif inst.scope is ConnectorScope.PROJECT:
            self._require_project_connector_admin(ctx, inst.project_id)
        elif inst.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Cannot manage grants on another user's installation")
        if project_id and self._tenancy is not None:
            self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.PROJECT_ADMIN)
        clean_policies: dict[str, str] = {}
        for k, v in (tool_policies or {}).items():
            if v not in {"allow", "deny"}:
                raise ValueError(f"Invalid tool policy for {k!r}: {v!r} (expected 'allow' or 'deny')")
            clean_policies[str(k)] = v
        if max_calls_per_run < 1 or max_calls_per_run > 200:
            raise ValueError("max_calls_per_run must be between 1 and 200")
        grant = self._repo.create_grant(
            ctx,
            installation_id=installation_id,
            principal_id=principal_id,
            project_id=project_id,
            allowed_tools=allowed_tools,
            tool_policies=clean_policies,
            max_calls_per_run=max_calls_per_run,
        )
        audit(
            self._audits, ctx, "connector.grant.create", "connector_grant", grant.grant_id,
            metadata={"installation_id": installation_id, "principal_id": principal_id},
        )
        return grant

    def list_grants(self, ctx: TenantContext, *, installation_id: str | None = None) -> list[ConnectorGrant]:
        return self._repo.list_grants(ctx, installation_id=installation_id)

    def revoke_grant(self, ctx: TenantContext, grant_id: str) -> bool:
        grant = self._repo.get_grant(ctx, grant_id)
        if grant is None:
            return False
        inst = self._repo.get_installation(ctx, grant.installation_id)
        if inst is None:
            return False
        if inst.scope is ConnectorScope.ORGANIZATION:
            self._require_org_admin(ctx, "Only organization admins or owners can revoke grants on organization connectors")
        elif inst.scope is ConnectorScope.PROJECT:
            self._require_project_connector_admin(ctx, inst.project_id)
        elif inst.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Cannot revoke grant on another user's installation")
        revoked = self._repo.revoke_grant(ctx, grant_id)
        if revoked:
            audit(
                self._audits, ctx, "connector.grant.revoke", "connector_grant", grant_id,
                metadata={"installation_id": grant.installation_id},
            )
        return revoked

    # ------------------------------------------------------------------
    # 5. Live Runtime Authorization (Strict Fail-Closed, No Fallback)
    # ------------------------------------------------------------------

    def active_installation(self, ctx: TenantContext, installation_id: str) -> ConnectorInstallation | None:
        """Live metadata only. Tool use additionally requires a runtime grant."""
        inst = self._repo.get_installation(ctx, installation_id)
        if (
            inst is None or inst.installation_id != installation_id or inst.tenant_id != ctx.tenant_id
            or not inst.enabled or inst.revoked_at is not None or not isinstance(inst.scope, ConnectorScope)
            or (inst.scope is ConnectorScope.PROJECT and not inst.project_id)
        ):
            return None
        return inst

    def authorize_runtime(
        self,
        ctx: TenantContext,
        installation_id: str,
        *,
        project_id: str | None = None,
    ) -> AuthorizedConnectorContext | None:
        """Return live authorization context, or None if unauthorized/revoked/disconnected/blocked by policy."""
        from packages.platform_core.domain.scope import ResourceAction, ResourceType

        inst = self.active_installation(ctx, installation_id)
        if inst is None:
            return None
        defn = self._repo.get_definition(ctx, inst.definition_id)
        if (
            defn is None or defn.tenant_id != ctx.tenant_id or defn.definition_id != inst.definition_id
            or not defn.enabled or defn.deleted_at is not None
        ):
            return None

        # Effective security policy check (org mandatory + project monotonic tightening)
        effective_policy = self._effective_policy(ctx, project_id=project_id or inst.project_id)
        if inst.scope is ConnectorScope.PERSONAL and not effective_policy.allow_personal_connectors:
            return None
        if defn.transport is ConnectorTransport.STDIO and not effective_policy.allow_stdio_mcp:
            return None
        for hint in (defn.slug, defn.display_name, defn.endpoint_url or "", defn.stdio_command or ""):
            if AuthorizationResolver.is_connector_target_blocked(hint, effective_policy):
                return None

        # Installation scope, project RBAC, & multi-project ResourceLink check
        if inst.scope is ConnectorScope.PERSONAL and inst.owner_principal_id != ctx.principal_id:
            return None
        if inst.project_id is not None:
            if not project_id or self._tenancy is None:
                return None
            if inst.project_id != project_id:
                if self._resource_links is None:
                    return None
                links = self._resource_links.list_links(
                    ctx, resource_type=ResourceType.CONNECTOR, resource_id=inst.installation_id,
                    target_project_id=project_id,
                )
                if not any(ResourceAction.USE in link.granted_actions for link in links):
                    return None
            try:
                self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.EDITOR)
            except (AuthorizationError, ResourceNotFoundError):
                return None

        # Resolve grants: if ANY grants (active or revoked) exist for this installation,
        # require an active matching grant so revoking a grant immediately blocks execution!
        all_grants = self._repo.list_grants(ctx, installation_id=installation_id, include_revoked=True)
        allowed_tools: tuple[str, ...] | None = None
        tool_policies: dict[str, str] = dict(inst.tool_policies or {})
        max_calls = 12

        if all_grants is None:
            return None
        if all_grants:
            matching = [
                g
                for g in all_grants
                if g.enabled
                and g.revoked_at is None
                and (g.principal_id is None or g.principal_id == ctx.principal_id)
                and (g.project_id is None or g.project_id == project_id)
            ]
            if not matching:
                return None
            matching.sort(key=lambda g: (g.principal_id is not None, g.project_id is not None), reverse=True)
            chosen = matching[0]
            allowed_tools = chosen.allowed_tools if chosen.allowed_tools else None
            for name, policy in chosen.tool_policies.items():
                if tool_policies.get(name) != "deny":
                    tool_policies[name] = policy
            max_calls = chosen.max_calls_per_run

        # Overlay mandatory effective security policy tool block rules onto cached tools (policy can only tighten!)
        for cached in inst.cached_tools:
            tname = str(cached.get("name") or "")
            rname = str(cached.get("remote_name") or "")
            if tname and AuthorizationResolver.is_tool_blocked(tname, effective_policy):
                tool_policies[tname] = "deny"
            if rname and AuthorizationResolver.is_tool_blocked(rname, effective_policy):
                tool_policies[rname] = "deny"

        # Resolve credential STRICTLY by auth_mode — NEVER fallback from personal auth to org service identity!
        connection: ConnectorConnection | None = None
        credential_id: str | None = None
        if inst.auth_mode is ConnectorAuthMode.NONE:
            if defn.auth_type is not ConnectorAuthType.NONE:
                return None
        elif inst.auth_mode in {
            ConnectorAuthMode.PERSONAL_SECRET,
            ConnectorAuthMode.MEMBER_PERSONAL,
            ConnectorAuthMode.MEMBER_OAUTH,
        }:
            connection = self._repo.get_user_connection(ctx, installation_id)
            if (
                connection is None
                or connection.tenant_id != ctx.tenant_id
                or connection.principal_id != ctx.principal_id
                or connection.installation_id != installation_id
                or connection.revoked_at is not None
                or connection.status is not ConnectionStatus.ACTIVE
            ):
                # CRITICAL INVARIANT: Fail closed! NEVER fall back to service_credential_id!
                return None
            credential_id = connection.credential_id
            if defn.auth_type is not ConnectorAuthType.NONE and not credential_id:
                return None
        elif inst.auth_mode is ConnectorAuthMode.ORG_SERVICE_IDENTITY:
            if not inst.service_credential_id:
                return None
            credential_id = inst.service_credential_id
        else:
            return None

        return AuthorizedConnectorContext(
            definition=defn,
            installation=inst,
            connection=connection,
            allowed_remote_tools=allowed_tools,
            tool_policies=tool_policies,
            max_calls_per_run=max_calls,
            credential_id=credential_id,
        )

    def _resolve_secret_material(
        self,
        ctx: TenantContext,
        auth_ctx: AuthorizedConnectorContext,
    ) -> tuple[dict[str, Any], list[SecretRef]]:
        if not auth_ctx.credential_id:
            return {}, []
        if auth_ctx.installation.auth_mode is ConnectorAuthMode.ORG_SERVICE_IDENTITY:
            meta = self._vault_service.get_credential(ctx, auth_ctx.credential_id)
            allowed_scopes = {CredentialScope.ORGANIZATION}
            if auth_ctx.installation.scope is ConnectorScope.PROJECT:
                allowed_scopes.add(CredentialScope.PROJECT)
            if meta.is_revoked or meta.tenant_id != ctx.tenant_id or meta.scope not in allowed_scopes:
                raise AuthorizationError("Service credential is revoked or invalid for connector scope")
            raw = self._vault_port.get_secret(meta.vault_path)
            if raw is None:
                raise AuthorizationError("Service credential secret missing in OpenBao")
            secret = {str(k): str(v) for k, v in raw.items()}
            audit(
                self._audits, ctx, "connector.service_credential.use", "credential", meta.credential_id,
                metadata={"installation_id": auth_ctx.installation.installation_id},
            )
        else:
            secret = self._vault_service.resolve_for_runtime_use(ctx, auth_ctx.credential_id)
        if auth_ctx.definition.auth_type is ConnectorAuthType.OAUTH and auth_ctx.connection is not None:
            secret = self._refresh_oauth_if_needed(ctx, auth_ctx.definition, auth_ctx.connection, secret)
        refs: list[SecretRef] = []
        for k, v in secret.items():
            if isinstance(v, str) and len(v) >= 4:
                refs.append(SecretRef(name=f"connector.{auth_ctx.definition.slug}.{k}", value=v))
        return secret, refs

    def _build_mcp_transport(
        self,
        defn: ConnectorDefinition,
        secret: Mapping[str, Any],
    ) -> tuple[MCPServerConfig, Any]:
        if defn.transport is ConnectorTransport.STDIO:
            if not self._allow_stdio_exec:
                raise AuthorizationError(
                    "Untrusted stdio MCP servers cannot run inside the shared API process; run via isolated worker sandbox"
                )
            bwrap = shutil.which("bwrap")
            if not bwrap:
                raise AuthorizationError("Bubblewrap (bwrap) is required for isolated stdio MCP execution")
            from fastmcp.client.transports import StdioTransport

            env_map: dict[str, str] = {"PATH": "/usr/local/bin:/usr/bin:/bin"}
            for name in defn.stdio_env_allowlist:
                val = secret.get(name)
                if val is None:
                    raise AuthorizationError(f"Missing required credential value '{name}' for stdio MCP")
                env_map[name] = str(val)
            bwrap_args: list[str] = [
                "--die-with-parent",
                "--unshare-pid",
                "--unshare-ipc",
                "--unshare-uts",
                "--ro-bind", "/usr", "/usr",
                "--ro-bind", "/bin", "/bin",
                "--ro-bind", "/lib", "/lib",
                "--tmpfs", "/tmp",
                "--proc", "/proc",
                "--dev", "/dev",
                "--clearenv",
            ]
            if Path("/lib64").exists():
                bwrap_args.extend(["--ro-bind", "/lib64", "/lib64"])
            for k, v in env_map.items():
                bwrap_args.extend(["--setenv", k, v])
            bwrap_args.extend(["--", defn.stdio_command or "", *defn.stdio_args])
            server_cfg = MCPServerConfig(
                name=defn.slug,
                transport="stdio",
                command=bwrap,
                args=tuple(bwrap_args),
            )
            transport = StdioTransport(command=bwrap, args=bwrap_args, env={}, keep_alive=True, log_file=Path(os.devnull))
            return server_cfg, transport

        from fastmcp.client.auth import BearerAuth
        from fastmcp.client.transports import StreamableHttpTransport

        headers: dict[str, str] = {}
        auth: Any = None
        if defn.auth_type is ConnectorAuthType.API_KEY:
            key = str(secret.get("api_key") or secret.get("key") or secret.get("token") or "").strip()
            if not key:
                raise AuthorizationError("Missing api_key in bound credential")
            headers[defn.api_key_header or "X-API-Key"] = key
        elif defn.auth_type is ConnectorAuthType.BEARER:
            tok = str(secret.get("token") or secret.get("bearer_token") or secret.get("api_key") or "").strip()
            if not tok:
                raise AuthorizationError("Missing bearer token in bound credential")
            auth = BearerAuth(tok)
        elif defn.auth_type is ConnectorAuthType.OAUTH:
            tok = str(secret.get("access_token") or "").strip()
            if not tok:
                raise AuthorizationError("Missing OAuth access_token in bound credential")
            auth = BearerAuth(tok)

        safe_endpoint = validate_outbound_http_url(
            defn.endpoint_url or "", purpose="Connector endpoint_url", allow_query=True
        )
        server_cfg = MCPServerConfig(
            name=defn.slug,
            transport="streamable_http",
            url=safe_endpoint,
        )
        transport = StreamableHttpTransport(
            safe_endpoint,
            headers=headers or None,
            auth=auth,
            httpx_client_factory=_safe_mcp_http_client,
        )
        return server_cfg, transport

    # ------------------------------------------------------------------
    # 6. Core MCP Session Open & Connection Test / Tool Discovery
    # ------------------------------------------------------------------

    def open_mcp_session(
        self,
        ctx: TenantContext,
        auth_ctx: AuthorizedConnectorContext,
    ) -> ActiveMCPSession:
        """Open a live MCP session reusing deep-agent-core `agent.mcp.adapter._load`."""
        secret, secret_refs = self._resolve_secret_material(ctx, auth_ctx)
        server_cfg, transport = self._build_mcp_transport(auth_ctx.definition, secret)
        bridge = SyncAsyncBridge()
        try:
            loaded = bridge.call(
                _load(server_cfg, transport, bridge, self._call_timeout, secret_refs),
                timeout=self._connect_timeout,
            )
            if auth_ctx.connection is not None:
                self._repo.update_connection_status(
                    ctx,
                    auth_ctx.connection.connection_id,
                    status=ConnectionStatus.ACTIVE,
                    touch_used=True,
                )
            return ActiveMCPSession(
                installation_id=auth_ctx.installation.installation_id,
                slug=auth_ctx.definition.slug,
                bridge=bridge,
                loaded=loaded,
            )
        except BaseException:
            bridge.shutdown()
            raise

    def test_installation(
        self,
        ctx: TenantContext,
        installation_id: str,
        *,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Connect to the MCP server, discover tools, cache metadata on installation, and close."""
        inst = self._repo.get_installation(ctx, installation_id)
        if inst is None or inst.revoked_at is not None:
            raise ResourceNotFoundError(f"Connector installation '{installation_id}' not found")
        defn = self._repo.get_definition(ctx, inst.definition_id)
        if defn is None:
            raise ResourceNotFoundError("Connector definition not found")
        if defn.transport is ConnectorTransport.STDIO and not self._allow_stdio_exec:
            raise AuthorizationError(
                "Untrusted stdio MCP cannot be executed inside the shared API process"
            )

        auth_ctx = self.authorize_runtime(ctx, installation_id, project_id=project_id or inst.project_id)
        if auth_ctx is None:
            raise AuthorizationError("Connector is not authorized or user has not connected an account")

        if defn.transport is ConnectorTransport.HTTP_SESSION:
            if self._browser_session_service is None or not auth_ctx.credential_id:
                raise AuthorizationError("Browser session credential is not connected for this HTTP session connector")
            discovered = [
                {
                    "name": external_tool_name(defn.slug, "http_session_get"),
                    "remote_name": "http_session_get",
                    "description": f"使用个人浏览器登录态以 GET 访问 {defn.display_name} 白名单域名接口",
                },
                {
                    "name": external_tool_name(defn.slug, "http_session_request"),
                    "remote_name": "http_session_request",
                    "description": f"使用个人浏览器登录态向 {defn.display_name} 白名单域名发送写入/变更 HTTP 请求",
                },
            ]
            try:
                probe = self._browser_session_service.execute_http_session_request(
                    ctx,
                    credential_id=auth_ctx.credential_id,
                    url=defn.endpoint_url or "",
                    method="GET",
                    connection_id=auth_ctx.connection.connection_id if auth_ctx.connection else None,
                )
            except AuthorizationError:
                raise
            except Exception as exc:  # noqa: BLE001
                err = str(exc)[:240]
                self._repo.record_test_result(ctx, installation_id, status="error", error=err)
                return {"ok": False, "installation_id": installation_id, "error": err, "tools": []}
            if not probe.get("ok"):
                err = str(probe.get("message") or f"HTTP {probe.get('status_code')}")[:240]
                self._repo.record_test_result(ctx, installation_id, status="error", error=err, cached_tools=discovered)
                return {
                    "ok": False,
                    "installation_id": installation_id,
                    "session_expired": bool(probe.get("session_expired")),
                    "status_code": probe.get("status_code"),
                    "error": err,
                    "tools": discovered,
                }
            self._repo.record_test_result(ctx, installation_id, status="ok", error=None, cached_tools=discovered)
            audit(
                self._audits, ctx, "connector.test", "connector_installation", installation_id,
                metadata={"tool_count": len(discovered), "transport": "http_session"},
            )
            return {
                "ok": True,
                "installation_id": installation_id,
                "slug": defn.slug,
                "status_code": probe.get("status_code"),
                "tool_count": len(discovered),
                "tools": discovered,
            }

        if defn.transport is ConnectorTransport.SMTP:
            secret, _secret_refs = self._resolve_secret_material(ctx, auth_ctx)
            username, password = self._extract_smtp_credentials(secret, auth_ctx)
            discovered = [
                {
                    "name": external_tool_name(defn.slug, "send_email"),
                    "remote_name": "send_email",
                    "description": f"通过 {defn.display_name} ({username or defn.endpoint_url}) 发送邮件通知或审批提醒",
                }
            ]
            try:
                probe = self.smtp.verify_smtp_connection(defn.endpoint_url or "", username=username, password=password)
                if not probe.get("ok"):
                    raise RuntimeError("SMTP 连接检查未通过")
            except AuthorizationError:
                raise
            except Exception as exc:  # noqa: BLE001
                err = str(exc).replace(password, "***")[:240] if password else str(exc)[:240]
                self._repo.record_test_result(ctx, installation_id, status="error", error=err, cached_tools=discovered)
                return {"ok": False, "installation_id": installation_id, "error": err, "tools": discovered}
            self._repo.record_test_result(ctx, installation_id, status="ok", error=None, cached_tools=discovered)
            if auth_ctx.connection is not None:
                self._repo.update_connection_status(
                    ctx, auth_ctx.connection.connection_id, status=ConnectionStatus.ACTIVE, touch_used=True
                )
            audit(
                self._audits, ctx, "connector.test", "connector_installation", installation_id,
                metadata={"tool_count": len(discovered), "transport": "smtp"},
            )
            return {
                "ok": True,
                "installation_id": installation_id,
                "slug": defn.slug,
                "account": probe.get("account"),
                "tool_count": len(discovered),
                "tools": discovered,
            }

        try:
            session = self.open_mcp_session(ctx, auth_ctx)
            try:
                discovered: list[dict[str, Any]] = []
                for tool in session.loaded.tools:
                    remote_name = str(getattr(tool, "mcp_remote_name", "") or tool.name)
                    discovered.append(
                        {
                            "name": tool.name,
                            "remote_name": remote_name,
                            "description": (tool.description or "")[:240],
                        }
                    )
            finally:
                session.close()
        except AuthorizationError:
            raise
        except Exception as exc:  # noqa: BLE001 - record remote test failure cleanly
            err = str(exc)[:240]
            self._repo.record_test_result(ctx, installation_id, status="error", error=err)
            audit(
                self._audits, ctx, "connector.test", "connector_installation", installation_id,
                metadata={"error": err},
                outcome=AuditOutcome.DENY,
            )
            return {"ok": False, "installation_id": installation_id, "error": err, "tools": []}

        self._repo.record_test_result(ctx, installation_id, status="ok", error=None, cached_tools=discovered)
        audit(
            self._audits, ctx, "connector.test", "connector_installation", installation_id,
            metadata={"tool_count": len(discovered)},
        )
        return {
            "ok": True,
            "installation_id": installation_id,
            "slug": defn.slug,
            "tool_count": len(discovered),
            "tools": discovered,
        }

    def list_runtime_installations(
        self,
        ctx: TenantContext,
        *,
        project_id: str | None = None,
    ) -> list[AuthorizedConnectorContext]:
        """Return all installations currently live-authorized for this user & project (zero network I/O)."""
        out: list[AuthorizedConnectorContext] = []
        for inst in self._repo.list_installations(ctx):
            auth_ctx = self.authorize_runtime(ctx, inst.installation_id, project_id=project_id)
            if auth_ctx is not None:
                out.append(auth_ctx)
        return out

    @staticmethod
    def _extract_smtp_credentials(secret: Mapping[str, Any], auth_ctx: AuthorizedConnectorContext) -> tuple[str, str]:
        label = auth_ctx.connection.account_label if auth_ctx.connection else None
        username = str(secret.get("username") or secret.get("email") or secret.get("from") or label or "").strip()
        password = str(
            secret.get("password") or secret.get("auth_code") or secret.get("api_key") or secret.get("token") or ""
        ).strip()
        return username, password

    @staticmethod
    def _coerce_recipients(value: Any) -> list[str]:
        if isinstance(value, str):
            return [part.strip() for part in re.split(r"[,;，；\n]+", value) if part.strip()]
        if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
            out: list[str] = []
            for item in value:
                if isinstance(item, str) and item.strip():
                    out.append(item.strip())
            return out
        return []

    @staticmethod
    def filter_tools_for_auth(auth_ctx: AuthorizedConnectorContext) -> list[dict[str, Any]]:
        """Filter cached tool descriptors against grant allowed_tools & tool_policies."""
        allowed_set = set(auth_ctx.allowed_remote_tools) if auth_ctx.allowed_remote_tools is not None else None
        out: list[dict[str, Any]] = []
        for item in auth_ctx.installation.cached_tools:
            remote = str(item.get("remote_name") or item.get("name") or "")
            local = str(item.get("name") or external_tool_name(auth_ctx.definition.slug, remote))
            if not remote:
                continue
            if allowed_set is not None and remote not in allowed_set and local not in allowed_set:
                continue
            if auth_ctx.tool_policies.get(remote) == "deny" or auth_ctx.tool_policies.get(local) == "deny":
                continue
            out.append(
                {
                    "name": local,
                    "remote_name": remote,
                    "description": str(item.get("description") or ""),
                }
            )
        return out

    def invoke_installation_tool(
        self,
        ctx: TenantContext,
        *,
        installation_id: str,
        tool_name: str,
        arguments: Mapping[str, Any] | None = None,
        project_id: str | None = None,
        forbid_personal: bool = False,
        blocked_tool_patterns: frozenset[str] = frozenset(),
    ) -> Any:
        """Use one live decision for caller constraints, grant checks and dispatch."""
        auth_ctx = self.authorize_runtime(ctx, installation_id, project_id=project_id)
        if auth_ctx is None:
            raise AuthorizationError(f"Connector '{installation_id}' is not authorized or connected")
        if forbid_personal and (
            auth_ctx.installation.scope == ConnectorScope.PERSONAL
            or auth_ctx.definition.transport == ConnectorTransport.HTTP_SESSION
            or auth_ctx.definition.auth_type == ConnectorAuthType.BROWSER_SESSION
        ):
            raise AuthorizationError("禁止在组织、项目、群聊或定时工作流中调用个人连接器或个人浏览器会话")
        if auth_ctx.definition.transport is ConnectorTransport.STDIO and not self._allow_stdio_exec:
            raise AuthorizationError("Untrusted stdio MCP cannot be executed in this process")
        effective_policy = self._effective_policy(ctx, project_id=project_id or auth_ctx.installation.project_id)
        blocked = blocked_tool_patterns.union(effective_policy.blocked_tool_patterns)

        def check_names(local: str, remote: str) -> None:
            if auth_ctx.allowed_remote_tools is not None and not {local, remote}.intersection(auth_ctx.allowed_remote_tools):
                raise AuthorizationError(f"Tool '{tool_name}' is not allowed by active connector grant")
            for name in (local, remote):
                if auth_ctx.tool_policies.get(name) == "deny" or matches_policy_pattern(name, blocked):
                    raise AuthorizationError(f"Tool '{tool_name}' is blocked by security policy")

        if auth_ctx.installation.cached_tools:
            aliases = next((
                (t["name"], t["remote_name"]) for t in self.filter_tools_for_auth(auth_ctx)
                if tool_name in (t["name"], t["remote_name"])
            ), None)
            if aliases is None:
                raise AuthorizationError(f"Tool '{tool_name}' is denied or not allowed by active connector policy")
            check_names(*aliases)
        else:
            check_names(external_tool_name(auth_ctx.definition.slug, tool_name), tool_name)

        if auth_ctx.definition.transport is ConnectorTransport.HTTP_SESSION:
            if self._browser_session_service is None or not auth_ctx.credential_id:
                raise AuthorizationError("Browser session credential is not connected or has been revoked")
            args = dict(arguments or {})
            req_url = str(args.get("url") or auth_ctx.definition.endpoint_url or "").strip()
            req_method = "GET" if tool_name.endswith("http_session_get") else str(args.get("method") or "GET").upper()
            result = self._browser_session_service.execute_http_session_request(
                ctx,
                credential_id=auth_ctx.credential_id,
                url=req_url,
                method=req_method,
                headers=args.get("headers") if isinstance(args.get("headers"), Mapping) else None,
                params=args.get("params") if isinstance(args.get("params"), Mapping) else None,
                body=str(args["body"]) if args.get("body") is not None else None,
                json_body=args.get("json_body"),
                connection_id=auth_ctx.connection.connection_id if auth_ctx.connection else None,
            )
            audit(
                self._audits, ctx, "connector.tool.invoke", "connector_installation", installation_id,
                metadata={"tool_name": tool_name, "slug": auth_ctx.definition.slug, "transport": "http_session"},
            )
            return result

        if auth_ctx.definition.transport is ConnectorTransport.SMTP:
            secret, _secret_refs = self._resolve_secret_material(ctx, auth_ctx)
            username, password = self._extract_smtp_credentials(secret, auth_ctx)
            args = dict(arguments or {})
            recipients = self._coerce_recipients(args.get("to")) or self._coerce_recipients(args.get("recipients"))
            cc = self._coerce_recipients(args.get("cc"))
            subject = str(args.get("subject") or args.get("title") or f"【{auth_ctx.definition.display_name}】通知").strip()
            body = str(args.get("body") or args.get("message") or args.get("content") or "").strip()
            extra_lines: list[str] = []
            if args.get("workflow_run_id"):
                extra_lines.append(f"工作流运行 ID：{args['workflow_run_id']}")
            if args.get("node_id"):
                extra_lines.append(f"审批节点：{args['node_id']}")
            raw_atts = args.get("attachments")
            if isinstance(raw_atts, Sequence) and not isinstance(raw_atts, (str, bytes)):
                names = [
                    str(a.get("filename") or a.get("file_id") or "")
                    for a in raw_atts
                    if isinstance(a, Mapping)
                ]
                names = [n for n in names if n]
                if names:
                    extra_lines.append("关联附件：" + "、".join(names))
            if extra_lines:
                body = (f"{body}\n\n---\n" + "\n".join(extra_lines)) if body else "\n".join(extra_lines)
            html_body = str(args["html"]) if args.get("html") else None
            result = self.smtp.send_smtp_email(
                auth_ctx.definition.endpoint_url or "",
                username=username,
                password=password,
                to=recipients or ([username] if username else []),
                cc=cc,
                subject=subject,
                body=body,
                html=html_body,
            )
            if auth_ctx.connection is not None:
                self._repo.update_connection_status(
                    ctx, auth_ctx.connection.connection_id, status=ConnectionStatus.ACTIVE, touch_used=True
                )
            audit(
                self._audits, ctx, "connector.tool.invoke", "connector_installation", installation_id,
                metadata={"tool_name": tool_name, "slug": auth_ctx.definition.slug, "transport": "smtp"},
            )
            return result

        session = self.open_mcp_session(ctx, auth_ctx)
        try:
            target = None
            for t in session.loaded.tools:
                remote_name = str(getattr(t, "mcp_remote_name", "") or t.name)
                if t.name == tool_name or remote_name == tool_name:
                    check_names(t.name, remote_name)
                    target = t
                    break
            if target is None:
                raise ResourceNotFoundError(f"Tool '{tool_name}' not found on connector '{auth_ctx.definition.slug}'")
            result = target.invoke(dict(arguments or {}))
            audit(
                self._audits, ctx, "connector.tool.invoke", "connector_installation", installation_id,
                metadata={"tool_name": tool_name, "slug": auth_ctx.definition.slug},
            )
            return result
        finally:
            session.close()
