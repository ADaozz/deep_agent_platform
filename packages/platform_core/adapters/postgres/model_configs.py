"""Online Model Configuration domain model and PostgreSQL RLS repository."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.tenancy import TenantContext


class ModelScope(StrEnum):
    PERSONAL = "personal"
    ORGANIZATION = "organization"
    PROJECT = "project"


@dataclass(frozen=True)
class ModelConfig:
    config_id: str
    tenant_id: str
    owner_principal_id: str
    scope: ModelScope
    model_id: str
    display_name: str
    provider: str
    model_name: str
    api_format: str
    base_url: str
    project_id: str | None = None
    credential_id: str | None = None
    static_credential_key: str | None = None
    context_window: int = 128000
    input_modalities: tuple[str, ...] = ("text",)
    reasoning_efforts: tuple[str, ...] = ()
    is_default: bool = False
    enabled: bool = True
    last_test_status: str | None = None
    last_tested_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


_COLS = """
    config_id, tenant_id, owner_principal_id, scope, project_id, model_id,
    display_name, provider, model_name, api_format, base_url, credential_id,
    static_credential_key, context_window, input_modalities, reasoning_efforts,
    is_default, enabled, last_test_status, last_tested_at, created_at, updated_at
"""


def _to_config(row: Any) -> ModelConfig:
    return ModelConfig(
        config_id=row["config_id"],
        tenant_id=row["tenant_id"],
        owner_principal_id=row["owner_principal_id"],
        scope=ModelScope(row["scope"]),
        project_id=row["project_id"],
        model_id=row["model_id"],
        display_name=row["display_name"],
        provider=row["provider"],
        model_name=row["model_name"],
        api_format=row["api_format"],
        base_url=row["base_url"],
        credential_id=row["credential_id"],
        static_credential_key=row["static_credential_key"],
        context_window=int(row["context_window"] or 0),
        input_modalities=tuple(row["input_modalities"] or ("text",)),
        reasoning_efforts=tuple(row["reasoning_efforts"] or ()),
        is_default=bool(row["is_default"]),
        enabled=bool(row["enabled"]),
        last_test_status=row["last_test_status"],
        last_tested_at=row["last_tested_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class PostgresModelConfigRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def create(self, ctx: TenantContext, config: ModelConfig) -> ModelConfig:
        with self._db.tenant_transaction(ctx) as conn:
            if config.is_default:
                self._clear_scope_defaults(conn, config.scope, config.project_id, config.owner_principal_id)
            row = conn.execute(
                text(
                    f"""
                    INSERT INTO capability.model_configs (
                        config_id, tenant_id, owner_principal_id, scope, project_id, model_id,
                        display_name, provider, model_name, api_format, base_url, credential_id,
                        static_credential_key, context_window, input_modalities, reasoning_efforts,
                        is_default, enabled
                    ) VALUES (
                        :cid, :tid, :owner, :scope, :pid, :mid,
                        :dname, :prov, :mname, :afmt, :burl, :cred,
                        :skey, :cwin, :mods, :effs,
                        :is_def, :enabled
                    )
                    RETURNING {_COLS}
                    """
                ),
                {
                    "cid": config.config_id or f"mdl_{uuid.uuid4().hex[:20]}",
                    "tid": ctx.tenant_id,
                    "owner": ctx.principal_id,
                    "scope": config.scope.value,
                    "pid": config.project_id,
                    "mid": config.model_id,
                    "dname": config.display_name,
                    "prov": config.provider,
                    "mname": config.model_name,
                    "afmt": config.api_format,
                    "burl": config.base_url,
                    "cred": config.credential_id,
                    "skey": config.static_credential_key,
                    "cwin": config.context_window,
                    "mods": list(config.input_modalities),
                    "effs": list(config.reasoning_efforts),
                    "is_def": config.is_default,
                    "enabled": config.enabled,
                },
            ).mappings().one()
        return _to_config(row)

    @staticmethod
    def _clear_scope_defaults(conn: Any, scope: ModelScope, project_id: str | None, owner_id: str) -> None:
        if scope is ModelScope.PERSONAL:
            conn.execute(
                text("UPDATE capability.model_configs SET is_default = false WHERE scope = 'personal' AND owner_principal_id = :owner"),
                {"owner": owner_id},
            )
        elif scope is ModelScope.PROJECT:
            conn.execute(
                text("UPDATE capability.model_configs SET is_default = false WHERE scope = 'project' AND project_id = :pid"),
                {"pid": project_id},
            )
        else:
            conn.execute(text("UPDATE capability.model_configs SET is_default = false WHERE scope = 'organization'"))

    def get(self, ctx: TenantContext, config_id: str) -> ModelConfig | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"SELECT {_COLS} FROM capability.model_configs WHERE config_id = :cid"),
                {"cid": config_id},
            ).mappings().first()
        return _to_config(row) if row else None

    def list(self, ctx: TenantContext, *, project_id: str | None = None, enabled_only: bool = False) -> list[ModelConfig]:
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if enabled_only:
            clauses.append("enabled = true")
        if project_id is not None:
            clauses.append("(project_id IS NULL OR project_id = :pid)")
            params["pid"] = project_id
        else:
            clauses.append("project_id IS NULL")
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(f"SELECT {_COLS} FROM capability.model_configs {where_sql} ORDER BY is_default DESC, updated_at DESC"),
                params,
            ).mappings().all()
        return [_to_config(r) for r in rows]

    def list_all_visible(self, ctx: TenantContext, *, project_id: str | None = None) -> list[ModelConfig]:
        params: dict[str, Any] = {}
        where = ""
        if project_id is not None:
            where = "WHERE project_id IS NULL OR project_id = :pid"
            params["pid"] = project_id
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(f"SELECT {_COLS} FROM capability.model_configs {where} ORDER BY is_default DESC, updated_at DESC"),
                params,
            ).mappings().all()
        return [_to_config(r) for r in rows]

    def update(self, ctx: TenantContext, config_id: str, patch: dict[str, Any]) -> ModelConfig | None:
        with self._db.tenant_transaction(ctx) as conn:
            cur = conn.execute(
                text(f"SELECT {_COLS} FROM capability.model_configs WHERE config_id = :cid FOR UPDATE"),
                {"cid": config_id},
            ).mappings().first()
            if cur is None:
                return None
            if patch.get("is_default") is True:
                self._clear_scope_defaults(conn, ModelScope(cur["scope"]), cur["project_id"], cur["owner_principal_id"])
            allowed = {
                "display_name",
                "provider",
                "model_name",
                "api_format",
                "base_url",
                "credential_id",
                "context_window",
                "input_modalities",
                "reasoning_efforts",
                "is_default",
                "enabled",
                "last_test_status",
                "last_tested_at",
            }
            sets = ["updated_at = NOW()"]
            params: dict[str, Any] = {"cid": config_id}
            for k, v in patch.items():
                if k in allowed:
                    sets.append(f"{k} = :{k}")
                    params[k] = v
            row = conn.execute(
                text(f"UPDATE capability.model_configs SET {', '.join(sets)} WHERE config_id = :cid RETURNING {_COLS}"),
                params,
            ).mappings().one()
        return _to_config(row)

    def delete(self, ctx: TenantContext, config_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text("DELETE FROM capability.model_configs WHERE config_id = :cid"),
                {"cid": config_id},
            )
            return int(res.rowcount or 0) > 0
