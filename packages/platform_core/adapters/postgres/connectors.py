"""PostgreSQL RLS repository for Connector Center (Definitions, Installations, Connections, Grants)."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.tenancy import TenantContext


class ConnectorTransport(StrEnum):
    STREAMABLE_HTTP = "streamable_http"
    STDIO = "stdio"
    HTTP_SESSION = "http_session"


class ConnectorAuthType(StrEnum):
    NONE = "none"
    API_KEY = "api_key"
    BEARER = "bearer"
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
    tool_policies: dict[str, str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.tool_policies is None:
            object.__setattr__(self, "tool_policies", {})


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


_DEF_COLS = (
    "definition_id, tenant_id, owner_principal_id, scope, project_id, slug, display_name, description, "
    "transport, endpoint_url, stdio_command, stdio_args, stdio_env_allowlist, "
    "auth_type, api_key_header, oauth_config, enabled, deleted_at, created_at, updated_at"
)
_INST_COLS = (
    "installation_id, tenant_id, definition_id, owner_principal_id, scope, project_id, "
    "auth_mode, service_credential_id, tool_policies, enabled, revoked_at, cached_tools, "
    "last_tested_at, last_test_status, last_test_error, created_at, updated_at"
)
_CONN_COLS = (
    "connection_id, tenant_id, installation_id, principal_id, credential_id, status, "
    "account_label, scopes, token_expires_at, revoked_at, last_used_at, created_at, updated_at"
)
_GRANT_COLS = (
    "grant_id, tenant_id, installation_id, principal_id, project_id, allowed_tools, "
    "tool_policies, max_calls_per_run, enabled, revoked_at, created_at, updated_at"
)


def _to_def(row: Mapping[str, Any]) -> ConnectorDefinition:
    return ConnectorDefinition(
        definition_id=str(row["definition_id"]),
        tenant_id=str(row["tenant_id"]),
        owner_principal_id=str(row["owner_principal_id"]),
        scope=ConnectorScope(str(row["scope"])),
        project_id=row.get("project_id"),
        slug=str(row["slug"]),
        display_name=str(row["display_name"]),
        description=str(row["description"] or ""),
        transport=ConnectorTransport(str(row["transport"])),
        endpoint_url=row["endpoint_url"],
        stdio_command=row["stdio_command"],
        stdio_args=tuple(row["stdio_args"] or ()),
        stdio_env_allowlist=tuple(row["stdio_env_allowlist"] or ()),
        auth_type=ConnectorAuthType(str(row["auth_type"])),
        api_key_header=str(row["api_key_header"] or "X-API-Key"),
        oauth_config=dict(row["oauth_config"] or {}),
        enabled=bool(row["enabled"]),
        deleted_at=row["deleted_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _to_inst(row: Mapping[str, Any]) -> ConnectorInstallation:
    raw_tools = row["cached_tools"] or []
    return ConnectorInstallation(
        installation_id=str(row["installation_id"]),
        tenant_id=str(row["tenant_id"]),
        definition_id=str(row["definition_id"]),
        owner_principal_id=str(row["owner_principal_id"]),
        scope=ConnectorScope(str(row["scope"])),
        project_id=row["project_id"],
        auth_mode=ConnectorAuthMode(str(row["auth_mode"])),
        service_credential_id=row["service_credential_id"],
        tool_policies={str(k): str(v) for k, v in (row.get("tool_policies") or {}).items()},
        enabled=bool(row["enabled"]),
        revoked_at=row["revoked_at"],
        cached_tools=tuple(dict(t) for t in raw_tools if isinstance(t, Mapping)),
        last_tested_at=row["last_tested_at"],
        last_test_status=row["last_test_status"],
        last_test_error=row["last_test_error"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _to_conn(row: Mapping[str, Any]) -> ConnectorConnection:
    return ConnectorConnection(
        connection_id=str(row["connection_id"]),
        tenant_id=str(row["tenant_id"]),
        installation_id=str(row["installation_id"]),
        principal_id=str(row["principal_id"]),
        credential_id=row["credential_id"],
        status=ConnectionStatus(str(row["status"])),
        account_label=row["account_label"],
        scopes=tuple(row["scopes"] or ()),
        token_expires_at=row["token_expires_at"],
        revoked_at=row["revoked_at"],
        last_used_at=row["last_used_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _to_grant(row: Mapping[str, Any]) -> ConnectorGrant:
    return ConnectorGrant(
        grant_id=str(row["grant_id"]),
        tenant_id=str(row["tenant_id"]),
        installation_id=str(row["installation_id"]),
        principal_id=row["principal_id"],
        project_id=row["project_id"],
        allowed_tools=tuple(row["allowed_tools"] or ()),
        tool_policies={str(k): str(v) for k, v in (row["tool_policies"] or {}).items()},
        max_calls_per_run=int(row["max_calls_per_run"]),
        enabled=bool(row["enabled"]),
        revoked_at=row["revoked_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class PostgresConnectorRepository:
    """RLS-isolated repository for the 4 Connector Center entities."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    # --- Definitions ---

    def create_definition(
        self,
        ctx: TenantContext,
        *,
        scope: ConnectorScope,
        project_id: str | None = None,
        slug: str,
        display_name: str,
        description: str,
        transport: ConnectorTransport,
        endpoint_url: str | None,
        stdio_command: str | None,
        stdio_args: Sequence[str],
        stdio_env_allowlist: Sequence[str],
        auth_type: ConnectorAuthType,
        api_key_header: str,
        oauth_config: Mapping[str, Any],
        enabled: bool = True,
    ) -> ConnectorDefinition:
        def_id = f"cdef_{uuid.uuid4().hex[:20]}"
        clean_pid = project_id.strip() if scope is ConnectorScope.PROJECT and project_id else None
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"""
                    INSERT INTO capability.connector_definitions (
                        definition_id, tenant_id, owner_principal_id, scope, project_id, slug, display_name,
                        description, transport, endpoint_url, stdio_command, stdio_args,
                        stdio_env_allowlist, auth_type, api_key_header, oauth_config, enabled
                    ) VALUES (
                        :did, :tid, :owner, :scope, :pid, :slug, :dname,
                        :desc, :transport, :url, :cmd, :args,
                        :env_allow, :atype, :header, CAST(:oauth AS jsonb), :enabled
                    )
                    RETURNING {_DEF_COLS}
                    """
                ),
                {
                    "did": def_id,
                    "tid": ctx.tenant_id,
                    "owner": ctx.principal_id,
                    "scope": scope.value,
                    "pid": clean_pid,
                    "slug": slug,
                    "dname": display_name,
                    "desc": description,
                    "transport": transport.value,
                    "url": endpoint_url,
                    "cmd": stdio_command,
                    "args": list(stdio_args),
                    "env_allow": list(stdio_env_allowlist),
                    "atype": auth_type.value,
                    "header": api_key_header,
                    "oauth": json.dumps(dict(oauth_config), ensure_ascii=False),
                    "enabled": enabled,
                },
            ).mappings().one()
        return _to_def(row)

    def get_definition(self, ctx: TenantContext, definition_id: str, *, include_deleted: bool = False) -> ConnectorDefinition | None:
        clause = "" if include_deleted else "AND deleted_at IS NULL"
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"SELECT {_DEF_COLS} FROM capability.connector_definitions WHERE definition_id = :did {clause}"),
                {"did": definition_id},
            ).mappings().first()
        return _to_def(row) if row else None

    def list_definitions(self, ctx: TenantContext) -> list[ConnectorDefinition]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    f"SELECT {_DEF_COLS} FROM capability.connector_definitions "
                    "WHERE deleted_at IS NULL ORDER BY scope ASC, updated_at DESC"
                )
            ).mappings().all()
        return [_to_def(r) for r in rows]

    def delete_definition(self, ctx: TenantContext, definition_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text(
                    "UPDATE capability.connector_definitions "
                    "SET deleted_at = NOW(), enabled = false, updated_at = NOW() "
                    "WHERE definition_id = :did AND deleted_at IS NULL"
                ),
                {"did": definition_id},
            )
            return int(res.rowcount or 0) > 0

    # --- Installations ---

    def create_installation(
        self,
        ctx: TenantContext,
        *,
        definition_id: str,
        scope: ConnectorScope,
        project_id: str | None,
        auth_mode: ConnectorAuthMode,
        service_credential_id: str | None,
        enabled: bool = True,
    ) -> ConnectorInstallation:
        inst_id = f"cinst_{uuid.uuid4().hex[:20]}"
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"""
                    INSERT INTO capability.connector_installations (
                        installation_id, tenant_id, definition_id, owner_principal_id, scope,
                        project_id, auth_mode, service_credential_id, enabled
                    ) VALUES (
                        :iid, :tid, :did, :owner, :scope,
                        :pid, :amode, :scred, :enabled
                    )
                    RETURNING {_INST_COLS}
                    """
                ),
                {
                    "iid": inst_id,
                    "tid": ctx.tenant_id,
                    "did": definition_id,
                    "owner": ctx.principal_id,
                    "scope": scope.value,
                    "pid": project_id,
                    "amode": auth_mode.value,
                    "scred": service_credential_id,
                    "enabled": enabled,
                },
            ).mappings().one()
        return _to_inst(row)

    def get_installation(self, ctx: TenantContext, installation_id: str) -> ConnectorInstallation | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"SELECT {_INST_COLS} FROM capability.connector_installations WHERE installation_id = :iid"),
                {"iid": installation_id},
            ).mappings().first()
        return _to_inst(row) if row else None

    def list_installations(self, ctx: TenantContext, *, include_revoked: bool = False) -> list[ConnectorInstallation]:
        clause = "" if include_revoked else "WHERE revoked_at IS NULL"
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(f"SELECT {_INST_COLS} FROM capability.connector_installations {clause} ORDER BY updated_at DESC")
            ).mappings().all()
        return [_to_inst(r) for r in rows]

    def update_installation(
        self,
        ctx: TenantContext,
        installation_id: str,
        *,
        enabled: bool | None = None,
        auth_mode: ConnectorAuthMode | None = None,
        service_credential_id: str | None = None,
        clear_service_credential: bool = False,
        tool_policies: Mapping[str, str] | None = None,
    ) -> ConnectorInstallation | None:
        sets: list[str] = ["updated_at = NOW()"]
        params: dict[str, Any] = {"iid": installation_id}
        if enabled is not None:
            sets.append("enabled = :enabled")
            params["enabled"] = enabled
        if auth_mode is not None:
            sets.append("auth_mode = :amode")
            params["amode"] = auth_mode.value
        if clear_service_credential:
            sets.append("service_credential_id = NULL")
        elif service_credential_id is not None:
            sets.append("service_credential_id = :scred")
            params["scred"] = service_credential_id
        if tool_policies is not None:
            sets.append("tool_policies = CAST(:tpol AS jsonb)")
            params["tpol"] = json.dumps(dict(tool_policies), ensure_ascii=False)
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"UPDATE capability.connector_installations SET {', '.join(sets)} "
                    f"WHERE installation_id = :iid AND revoked_at IS NULL RETURNING {_INST_COLS}"
                ),
                params,
            ).mappings().first()
        return _to_inst(row) if row else None

    def record_test_result(
        self,
        ctx: TenantContext,
        installation_id: str,
        *,
        status: str,
        error: str | None = None,
        cached_tools: Sequence[Mapping[str, Any]] | None = None,
    ) -> ConnectorInstallation | None:
        sets = ["last_tested_at = NOW()", "last_test_status = :status", "last_test_error = :err", "updated_at = NOW()"]
        params: dict[str, Any] = {"iid": installation_id, "status": status, "err": error}
        if cached_tools is not None:
            sets.append("cached_tools = CAST(:tools AS jsonb)")
            params["tools"] = json.dumps([dict(t) for t in cached_tools], ensure_ascii=False)
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"UPDATE capability.connector_installations SET {', '.join(sets)} "
                    f"WHERE installation_id = :iid RETURNING {_INST_COLS}"
                ),
                params,
            ).mappings().first()
        return _to_inst(row) if row else None

    def revoke_installation(self, ctx: TenantContext, installation_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text(
                    "UPDATE capability.connector_installations "
                    "SET enabled = false, revoked_at = NOW(), updated_at = NOW() "
                    "WHERE installation_id = :iid AND revoked_at IS NULL"
                ),
                {"iid": installation_id},
            )
            return int(res.rowcount or 0) > 0

    # --- Connections ---

    def upsert_connection(
        self,
        ctx: TenantContext,
        *,
        installation_id: str,
        credential_id: str | None,
        status: ConnectionStatus = ConnectionStatus.ACTIVE,
        account_label: str | None = None,
        scopes: Sequence[str] = (),
        token_expires_at: datetime | None = None,
    ) -> ConnectorConnection:
        conn_id = f"cconn_{uuid.uuid4().hex[:20]}"
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"""
                    INSERT INTO capability.connector_connections (
                        connection_id, tenant_id, installation_id, principal_id, credential_id,
                        status, account_label, scopes, token_expires_at, revoked_at
                    ) VALUES (
                        :cid, :tid, :iid, :pid, :cred,
                        :status, :label, :scopes, :exp, NULL
                    )
                    ON CONFLICT (installation_id, principal_id) DO UPDATE SET
                        credential_id = EXCLUDED.credential_id,
                        status = EXCLUDED.status,
                        account_label = COALESCE(EXCLUDED.account_label, capability.connector_connections.account_label),
                        scopes = EXCLUDED.scopes,
                        token_expires_at = EXCLUDED.token_expires_at,
                        revoked_at = NULL,
                        updated_at = NOW()
                    RETURNING {_CONN_COLS}
                    """
                ),
                {
                    "cid": conn_id,
                    "tid": ctx.tenant_id,
                    "iid": installation_id,
                    "pid": ctx.principal_id,
                    "cred": credential_id,
                    "status": status.value,
                    "label": account_label,
                    "scopes": list(scopes),
                    "exp": token_expires_at,
                },
            ).mappings().one()
        return _to_conn(row)

    def get_connection(self, ctx: TenantContext, connection_id: str) -> ConnectorConnection | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"SELECT {_CONN_COLS} FROM capability.connector_connections WHERE connection_id = :cid"),
                {"cid": connection_id},
            ).mappings().first()
        return _to_conn(row) if row else None

    def get_user_connection(self, ctx: TenantContext, installation_id: str) -> ConnectorConnection | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"SELECT {_CONN_COLS} FROM capability.connector_connections "
                    "WHERE installation_id = :iid AND principal_id = :pid"
                ),
                {"iid": installation_id, "pid": ctx.principal_id},
            ).mappings().first()
        return _to_conn(row) if row else None

    def list_connections(self, ctx: TenantContext, *, installation_id: str | None = None) -> list[ConnectorConnection]:
        clause = "WHERE installation_id = :iid" if installation_id else ""
        params: dict[str, Any] = {"iid": installation_id} if installation_id else {}
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(f"SELECT {_CONN_COLS} FROM capability.connector_connections {clause} ORDER BY updated_at DESC"),
                params,
            ).mappings().all()
        return [_to_conn(r) for r in rows]

    def update_connection_status(
        self,
        ctx: TenantContext,
        connection_id: str,
        *,
        status: ConnectionStatus,
        token_expires_at: datetime | None = None,
        touch_used: bool = False,
    ) -> ConnectorConnection | None:
        sets = ["status = :status", "updated_at = NOW()"]
        params: dict[str, Any] = {"cid": connection_id, "status": status.value}
        if token_expires_at is not None:
            sets.append("token_expires_at = :exp")
            params["exp"] = token_expires_at
        if touch_used:
            sets.append("last_used_at = NOW()")
        if status is ConnectionStatus.REVOKED:
            sets.append("revoked_at = NOW()")
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"UPDATE capability.connector_connections SET {', '.join(sets)} "
                    f"WHERE connection_id = :cid RETURNING {_CONN_COLS}"
                ),
                params,
            ).mappings().first()
        return _to_conn(row) if row else None

    def revoke_connection(self, ctx: TenantContext, connection_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text(
                    "UPDATE capability.connector_connections "
                    "SET status = 'revoked', revoked_at = NOW(), updated_at = NOW() "
                    "WHERE connection_id = :cid AND revoked_at IS NULL"
                ),
                {"cid": connection_id},
            )
            return int(res.rowcount or 0) > 0

    # --- Grants ---

    def create_grant(
        self,
        ctx: TenantContext,
        *,
        installation_id: str,
        principal_id: str | None,
        project_id: str | None,
        allowed_tools: Sequence[str],
        tool_policies: Mapping[str, str],
        max_calls_per_run: int = 12,
        enabled: bool = True,
    ) -> ConnectorGrant:
        grant_id = f"cgr_{uuid.uuid4().hex[:20]}"
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"""
                    INSERT INTO capability.connector_grants (
                        grant_id, tenant_id, installation_id, principal_id, project_id,
                        allowed_tools, tool_policies, max_calls_per_run, enabled
                    ) VALUES (
                        :gid, :tid, :iid, :pid, :prjid,
                        :atools, CAST(:policies AS jsonb), :maxc, :enabled
                    )
                    RETURNING {_GRANT_COLS}
                    """
                ),
                {
                    "gid": grant_id,
                    "tid": ctx.tenant_id,
                    "iid": installation_id,
                    "pid": principal_id,
                    "prjid": project_id,
                    "atools": list(allowed_tools),
                    "policies": json.dumps(dict(tool_policies), ensure_ascii=False),
                    "maxc": max_calls_per_run,
                    "enabled": enabled,
                },
            ).mappings().one()
        return _to_grant(row)

    def get_grant(self, ctx: TenantContext, grant_id: str) -> ConnectorGrant | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"SELECT {_GRANT_COLS} FROM capability.connector_grants WHERE grant_id = :gid"),
                {"gid": grant_id},
            ).mappings().first()
        return _to_grant(row) if row else None

    def list_grants(
        self,
        ctx: TenantContext,
        *,
        installation_id: str | None = None,
        include_revoked: bool = False,
    ) -> list[ConnectorGrant]:
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if installation_id:
            clauses.append("installation_id = :iid")
            params["iid"] = installation_id
        if not include_revoked:
            clauses.append("revoked_at IS NULL")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(f"SELECT {_GRANT_COLS} FROM capability.connector_grants {where} ORDER BY created_at DESC"),
                params,
            ).mappings().all()
        return [_to_grant(r) for r in rows]

    def revoke_grant(self, ctx: TenantContext, grant_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text(
                    "UPDATE capability.connector_grants "
                    "SET enabled = false, revoked_at = NOW(), updated_at = NOW() "
                    "WHERE grant_id = :gid AND revoked_at IS NULL"
                ),
                {"gid": grant_id},
            )
            return int(res.rowcount or 0) > 0
