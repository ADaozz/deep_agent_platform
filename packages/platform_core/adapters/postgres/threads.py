"""Tenant-scoped PostgreSQL persistence for threads."""

from __future__ import annotations

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.domain.tenancy import (
    TenantContext,
)


class PostgresRuntimeThreadRegistry(PostgresRepository):
    def register_thread(
        self,
        ctx: TenantContext,
        *,
        runtime_thread_id: str,
        scoped_thread_key: str,
        visibility: str = "private",
    ) -> None:
        self._db.execute(ctx, """
            INSERT INTO runtime.runtime_threads (
                runtime_thread_id, tenant_id, principal_id, scoped_thread_key, visibility
            )
            VALUES (:rtid, :tid, :pid, :skey, :vis)
            ON CONFLICT DO NOTHING
        """, rtid=runtime_thread_id, tid=ctx.tenant_id, pid=ctx.principal_id, skey=scoped_thread_key, vis=visibility)

    def resolve_scoped_thread_key(self, ctx: TenantContext, runtime_thread_id: str) -> str | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    "SELECT scoped_thread_key FROM runtime.runtime_threads WHERE runtime_thread_id = :rtid"
                ),
                {"rtid": runtime_thread_id},
            ).first()
        return str(row[0]) if row else None
