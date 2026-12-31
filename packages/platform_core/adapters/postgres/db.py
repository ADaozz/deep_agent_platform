"""PostgreSQL 17 connection & fail-closed RLS transaction context manager (connects as `dap_app`)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import Any

from sqlalchemy import Connection, Engine, RowMapping, create_engine, text

from packages.platform_core.domain.tenancy import TenantContext


class PostgresDatabase:
    """SQLAlchemy 2.x database wrapper enforcing `SET LOCAL` RLS variables per transaction."""

    def __init__(self, app_dsn: str) -> None:
        # Prepare repeated statements without preparing one-offs. Never pin user values in a plan.
        args: dict[str, Any] = {"connect_timeout": 5} if app_dsn.startswith("postgresql") else {}
        if app_dsn.startswith("postgresql+psycopg:"):
            args["prepare_threshold"] = 1
        self._engine: Engine = create_engine(
            app_dsn,
            pool_size=20,
            max_overflow=30,
            pool_pre_ping=True,
            pool_recycle=1800,
            pool_timeout=15,
            connect_args=args,
        )

    @property
    def engine(self) -> Engine:
        return self._engine

    def ping(self) -> bool:
        with self.unscoped_transaction() as conn:
            return conn.scalar(text("SELECT 1")) == 1

    def dispose(self) -> None:
        self._engine.dispose()

    def unscoped_transaction(self) -> AbstractContextManager[Connection]:
        """Identity lookup only. RLS-protected tenant rows must stay invisible."""
        return self._transaction("", "")

    def principal_transaction(self, principal_id: str) -> AbstractContextManager[Connection]:
        """List memberships for a server-verified principal before choosing a tenant."""
        if not principal_id or not principal_id.strip():
            raise ValueError("principal_transaction requires non-empty principal_id")
        return self._transaction("", principal_id)

    def tenant_transaction(self, ctx: TenantContext, *, reuse_plan: bool = False) -> AbstractContextManager[Connection]:
        return self._transaction(ctx.tenant_id, ctx.principal_id, reuse_plan)

    def rows(self, ctx: TenantContext, sql: str, /, *, reuse_plan: bool = False, **params: Any) -> list[RowMapping]:
        """Single-statement reads. Use tenant_transaction directly for a unit of work."""
        with self.tenant_transaction(ctx, reuse_plan=reuse_plan) as conn:
            return list(conn.execute(text(sql), params).mappings())

    def row(self, ctx: TenantContext, sql: str, /, **params: Any) -> RowMapping | None:
        with self.tenant_transaction(ctx) as conn:
            return conn.execute(text(sql), params).mappings().one_or_none()

    def required_row(self, ctx: TenantContext, sql: str, /, **params: Any) -> RowMapping:
        with self.tenant_transaction(ctx) as conn:
            return conn.execute(text(sql), params).mappings().one()

    def scalar(self, ctx: TenantContext, sql: str, /, **params: Any) -> Any:
        with self.tenant_transaction(ctx) as conn:
            return conn.scalar(text(sql), params)

    def execute(self, ctx: TenantContext, sql: str, /, **params: Any) -> int:
        with self.tenant_transaction(ctx) as conn:
            return conn.execute(text(sql), params).rowcount

    def raw_scoped_transaction(self, *, tenant_id: str, principal_id: str) -> AbstractContextManager[Connection]:
        """Tenant bootstrap, before a complete TenantContext is available."""
        if not (tenant_id or "").strip() or not (principal_id or "").strip():
            raise ValueError("raw_scoped_transaction requires non-empty tenant_id and principal_id")
        return self._transaction(tenant_id, principal_id)

    @contextmanager
    def _transaction(self, tenant_id: str, principal_id: str, reuse_plan: bool = False) -> Iterator[Connection]:
        # Restrict generic plans to stable reads where expanding nested RLS policies dominates.
        # Estimates for a generic plan can trigger thousands of JIT functions for a tiny page.
        # Keep the planner settings, just like identity, local to this transaction.
        setup = (
            "SELECT set_config('app.tenant_id', :tid, true), "
            "set_config('app.principal_id', :pid, true), "
            "set_config('app.api_key_lookup', 'off', true), "
            "set_config('app.system_scheduler', 'off', true), "
            "set_config('app.invite_lookup', 'off', true)"
        )
        if reuse_plan:
            setup += ", set_config('plan_cache_mode', 'force_generic_plan', true), set_config('jit', 'off', true)"
        with self._engine.begin() as conn:
            conn.execute(text(setup), {"tid": tenant_id, "pid": principal_id})
            yield conn


class PostgresRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db
