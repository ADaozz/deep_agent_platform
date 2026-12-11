"""PostgreSQL 17 connection & fail-closed RLS transaction context manager (connects as `dap_app`)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, Engine, create_engine, text

from packages.platform_core.domain.tenancy import TenantContext


class PostgresDatabase:
    """SQLAlchemy 2.x database wrapper enforcing `SET LOCAL` RLS variables per transaction."""

    def __init__(self, app_dsn: str) -> None:
        self._engine: Engine = create_engine(app_dsn, pool_pre_ping=True, future=True)

    @property
    def engine(self) -> Engine:
        return self._engine

    def dispose(self) -> None:
        self._engine.dispose()

    @contextmanager
    def unscoped_transaction(self) -> Iterator[Connection]:
        """Transaction with NO tenant/principal RLS vars set.

        Used ONLY for `identity.users` lookup/upsert during OIDC auth.
        Every RLS-protected table returns zero rows in this mode (fail-closed).
        """
        with self._engine.begin() as conn:
            conn.execute(text("SELECT set_config('app.tenant_id', '', true), set_config('app.principal_id', '', true)"))
            yield conn

    @contextmanager
    def principal_transaction(self, principal_id: str) -> Iterator[Connection]:
        """Transaction scoped solely to a server-verified principal_id (for listing own memberships)."""
        if not principal_id or not principal_id.strip():
            raise ValueError("principal_transaction requires non-empty principal_id")
        with self._engine.begin() as conn:
            conn.execute(
                text("SELECT set_config('app.tenant_id', '', true), set_config('app.principal_id', :pid, true)"),
                {"pid": principal_id},
            )
            yield conn

    @contextmanager
    def tenant_transaction(self, ctx: TenantContext) -> Iterator[Connection]:
        """Transaction scoped to a server-verified TenantContext (sets both app.tenant_id & app.principal_id)."""
        with self._engine.begin() as conn:
            conn.execute(
                text("SELECT set_config('app.tenant_id', :tid, true), set_config('app.principal_id', :pid, true)"),
                {"tid": ctx.tenant_id, "pid": ctx.principal_id},
            )
            yield conn

    @contextmanager
    def raw_scoped_transaction(self, *, tenant_id: str, principal_id: str) -> Iterator[Connection]:
        """Low-level transaction for initial tenant bootstrap (sets both RLS vars before INSERT)."""
        if not tenant_id or not principal_id:
            raise ValueError("raw_scoped_transaction requires non-empty tenant_id and principal_id")
        with self._engine.begin() as conn:
            conn.execute(
                text("SELECT set_config('app.tenant_id', :tid, true), set_config('app.principal_id', :pid, true)"),
                {"tid": tenant_id, "pid": principal_id},
            )
            yield conn
