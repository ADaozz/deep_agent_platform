"""PostgreSQL distributed ExecutionLeaseProvider with monotonic fencing tokens & TTL takeover."""

from __future__ import annotations

from sqlalchemy import text

from packages.contracts.runtime import ExecutionLease
from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.tenancy import TenantContext


class PostgresExecutionLease:
    """Distributed lease handle bound to a specific owner_id and fencing_token."""

    def __init__(
        self,
        *,
        provider: PostgresExecutionLeaseProvider,
        thread_id: str,
        owner_id: str,
        fencing_token: int,
    ) -> None:
        self._provider = provider
        self._thread_id = thread_id
        self._owner_id = owner_id
        self._fencing_token = fencing_token
        self._released = False

    @property
    def thread_id(self) -> str:
        return self._thread_id

    @property
    def owner_id(self) -> str:
        return self._owner_id

    @property
    def fencing_token(self) -> int:
        return self._fencing_token

    @property
    def released(self) -> bool:
        return self._released

    def heartbeat(self) -> bool:
        if self._released:
            return False
        alive = self._provider.heartbeat_lease(self)
        if not alive:
            self._released = True
        return alive

    def release(self) -> None:
        if not self._released:
            self._provider.release(self)
            self._released = True


class PostgresExecutionLeaseProvider:
    """RLS-scoped distributed execution lease provider backed by `runtime.run_leases`."""

    def __init__(self, db: PostgresDatabase, ctx: TenantContext, *, ttl_seconds: int = 30) -> None:
        self._db = db
        self._ctx = ctx
        self._ttl_seconds = ttl_seconds

    def try_acquire(self, thread_id: str, *, owner_id: str) -> PostgresExecutionLease | None:
        with self._db.tenant_transaction(self._ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO runtime.run_leases (
                        thread_id, tenant_id, principal_id, owner_id, fencing_token, expires_at, updated_at
                    )
                    VALUES (
                        :tid_thread, :tenant_id, :principal_id, :owner_id, 1,
                        NOW() + make_interval(secs => :ttl), NOW()
                    )
                    ON CONFLICT (tenant_id, thread_id) DO UPDATE
                        SET owner_id = EXCLUDED.owner_id,
                            fencing_token = runtime.run_leases.fencing_token + 1,
                            expires_at = NOW() + make_interval(secs => :ttl),
                            updated_at = NOW()
                        WHERE runtime.run_leases.expires_at <= NOW()
                    RETURNING fencing_token
                    """
                ),
                {
                    "tid_thread": thread_id,
                    "tenant_id": self._ctx.tenant_id,
                    "principal_id": self._ctx.principal_id,
                    "owner_id": owner_id,
                    "ttl": self._ttl_seconds,
                },
            ).first()
        if row is None:
            return None
        return PostgresExecutionLease(
            provider=self,
            thread_id=thread_id,
            owner_id=owner_id,
            fencing_token=int(row[0]),
        )

    def heartbeat_lease(self, lease: PostgresExecutionLease) -> bool:
        with self._db.tenant_transaction(self._ctx) as conn:
            res = conn.execute(
                text(
                    """
                    UPDATE runtime.run_leases
                    SET expires_at = NOW() + make_interval(secs => :ttl),
                        updated_at = NOW()
                    WHERE thread_id = :tid_thread
                      AND owner_id = :owner_id
                      AND fencing_token = :token
                      AND expires_at > NOW()
                    """
                ),
                {
                    "tid_thread": lease.thread_id,
                    "owner_id": lease.owner_id,
                    "token": lease.fencing_token,
                    "ttl": self._ttl_seconds,
                },
            )
        return res.rowcount == 1

    def release(self, lease: ExecutionLease) -> None:
        owner_id = getattr(lease, "owner_id", "")
        with self._db.tenant_transaction(self._ctx) as conn:
            conn.execute(
                text(
                    """
                    UPDATE runtime.run_leases
                    SET expires_at = NOW(), updated_at = NOW()
                    WHERE thread_id = :tid_thread
                      AND owner_id = :owner_id
                      AND fencing_token = :token
                    """
                ),
                {
                    "tid_thread": lease.thread_id,
                    "owner_id": owner_id,
                    "token": lease.fencing_token,
                },
            )
