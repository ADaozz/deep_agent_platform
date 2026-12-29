"""Domain records and persistence contracts for connectors."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol

from packages.platform_core.domain.tenancy import TenantContext

CONNECTOR_CAPABILITY_PREFIX = "connector."


class ConnectorTransport(StrEnum):
    STREAMABLE_HTTP = "streamable_http"
    STDIO = "stdio"
    HTTP_SESSION = "http_session"
    HTTP_API = "http_api"
    SMTP = "smtp"


class ConnectorAuthType(StrEnum):
    NONE = "none"
    API_KEY = "api_key"
    BEARER = "bearer"
    BASIC = "basic"
    OAUTH = "oauth"
    BROWSER_SESSION = "browser_session"


class ConnectorScope(StrEnum):
    PERSONAL = "personal"
    PROJECT = "project"
    ORGANIZATION = "organization"


class ConnectorAuthMode(StrEnum):
    NONE = "none"
    PERSONAL_SECRET = "personal_secret"
    MEMBER_PERSONAL = "member_personal"
    MEMBER_OAUTH = "member_oauth"
    ORG_SERVICE_IDENTITY = "org_service_identity"


class ConnectionStatus(StrEnum):
    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"
    ERROR = "error"


@dataclass(frozen=True)
class ConnectorDefinition:
    definition_id: str
    tenant_id: str
    owner_principal_id: str
    scope: ConnectorScope
    slug: str
    display_name: str
    description: str
    transport: ConnectorTransport
    endpoint_url: str | None
    stdio_command: str | None
    stdio_args: tuple[str, ...]
    stdio_env_allowlist: tuple[str, ...]
    auth_type: ConnectorAuthType
    api_key_header: str
    oauth_config: dict[str, Any]
    enabled: bool
    deleted_at: datetime | None
    created_at: datetime
    updated_at: datetime
    project_id: str | None = None

    @property
    def http_config(self) -> dict[str, Any]:
        """Structured non-secret HTTP configuration stored alongside connector metadata."""
        cfg = self.oauth_config if isinstance(self.oauth_config, Mapping) else {}
        raw_domains = cfg.get("allowed_domains")
        allowed_domains = (
            [str(d).strip().lower() for d in raw_domains if str(d).strip()]
            if isinstance(raw_domains, (list, tuple))
            else []
        )
        raw_headers = cfg.get("default_headers")
        default_headers = (
            {str(k): str(v) for k, v in raw_headers.items() if str(k).strip()}
            if isinstance(raw_headers, Mapping)
            else {}
        )
        return {
            "allowed_domains": allowed_domains,
            "probe_url": str(cfg.get("probe_url") or "").strip() or None,
            "probe_method": str(cfg.get("probe_method") or "GET").strip().upper() or "GET",
            "default_headers": default_headers,
            "scenario_id": str(cfg.get("scenario_id") or "").strip() or None,
        }


@dataclass(frozen=True)
class ConnectorInstallation:
    installation_id: str
    tenant_id: str
    definition_id: str
    owner_principal_id: str
    scope: ConnectorScope
    project_id: str | None
    auth_mode: ConnectorAuthMode
    service_credential_id: str | None
    enabled: bool
    revoked_at: datetime | None
    cached_tools: tuple[dict[str, Any], ...]
    last_tested_at: datetime | None
    last_test_status: str | None
    last_test_error: str | None
    created_at: datetime
    updated_at: datetime
    tool_policies: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ConnectorConnection:
    connection_id: str
    tenant_id: str
    installation_id: str
    principal_id: str
    credential_id: str | None
    status: ConnectionStatus
    account_label: str | None
    scopes: tuple[str, ...]
    token_expires_at: datetime | None
    revoked_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class ConnectorGrant:
    grant_id: str
    tenant_id: str
    installation_id: str
    principal_id: str | None
    project_id: str | None
    allowed_tools: tuple[str, ...]
    tool_policies: dict[str, str]
    max_calls_per_run: int
    enabled: bool
    revoked_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ConnectorRepository(Protocol):
    def create_definition(
        self, ctx: TenantContext, *, scope: ConnectorScope, project_id: str | None = ..., slug: str,
        display_name: str, description: str, transport: ConnectorTransport, endpoint_url: str | None,
        stdio_command: str | None, stdio_args: Sequence[str], stdio_env_allowlist: Sequence[str],
        auth_type: ConnectorAuthType, api_key_header: str, oauth_config: Mapping[str, Any], enabled: bool = ...,
    ) -> ConnectorDefinition: ...
    def get_definition(
        self, ctx: TenantContext, definition_id: str, *, include_deleted: bool = ...,
    ) -> ConnectorDefinition | None: ...
    def list_definitions(self, ctx: TenantContext) -> list[ConnectorDefinition]: ...
    def delete_definition(self, ctx: TenantContext, definition_id: str) -> bool: ...
    def create_installation(
        self, ctx: TenantContext, *, definition_id: str, scope: ConnectorScope, project_id: str | None,
        auth_mode: ConnectorAuthMode, service_credential_id: str | None, enabled: bool = ...,
    ) -> ConnectorInstallation: ...
    def get_installation(self, ctx: TenantContext, installation_id: str) -> ConnectorInstallation | None: ...
    def list_installations(
        self, ctx: TenantContext, *, include_revoked: bool = ...,
    ) -> list[ConnectorInstallation]: ...
    def update_installation(
        self, ctx: TenantContext, installation_id: str, *, enabled: bool | None = ...,
        auth_mode: ConnectorAuthMode | None = ..., service_credential_id: str | None = ...,
        clear_service_credential: bool = ..., tool_policies: Mapping[str, str] | None = ...,
    ) -> ConnectorInstallation | None: ...
    def record_test_result(
        self, ctx: TenantContext, installation_id: str, *, status: str, error: str | None = ...,
        cached_tools: Sequence[Mapping[str, Any]] | None = ...,
    ) -> ConnectorInstallation | None: ...
    def revoke_installation(self, ctx: TenantContext, installation_id: str) -> bool: ...
    def upsert_connection(
        self, ctx: TenantContext, *, installation_id: str, credential_id: str | None,
        status: ConnectionStatus = ..., account_label: str | None = ..., scopes: Sequence[str] = ...,
        token_expires_at: datetime | None = ...,
    ) -> ConnectorConnection: ...
    def get_connection(self, ctx: TenantContext, connection_id: str) -> ConnectorConnection | None: ...
    def get_user_connection(self, ctx: TenantContext, installation_id: str) -> ConnectorConnection | None: ...
    def list_connections(
        self, ctx: TenantContext, *, installation_id: str | None = ...,
    ) -> list[ConnectorConnection]: ...
    def update_connection_status(
        self, ctx: TenantContext, connection_id: str, *, status: ConnectionStatus,
        token_expires_at: datetime | None = ..., touch_used: bool = ...,
    ) -> ConnectorConnection | None: ...
    def revoke_connection(self, ctx: TenantContext, connection_id: str) -> bool: ...
    def create_grant(
        self, ctx: TenantContext, *, installation_id: str, principal_id: str | None, project_id: str | None,
        allowed_tools: Sequence[str], tool_policies: Mapping[str, str], max_calls_per_run: int = ...,
        enabled: bool = ...,
    ) -> ConnectorGrant: ...
    def get_grant(self, ctx: TenantContext, grant_id: str) -> ConnectorGrant | None: ...
    def list_grants(
        self, ctx: TenantContext, *, installation_id: str | None = ..., include_revoked: bool = ...,
    ) -> list[ConnectorGrant]: ...
    def revoke_grant(self, ctx: TenantContext, grant_id: str) -> bool: ...
