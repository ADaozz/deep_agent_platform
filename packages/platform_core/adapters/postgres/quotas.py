"""PostgreSQL RLS-enforced repository adapter for tenant & user governance quotas."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.domain.tenancy import TenantContext


@dataclass(frozen=True)
class QuotaPolicy:
    tenant_id: str
    principal_id: str | None = None
    max_active_runs: int = 8
    max_subagent_concurrency: int = 4
    max_workflow_concurrency: int = 6
    max_group_concurrency: int = 4
    daily_token_budget: int = 2_000_000
    max_storage_bytes: int = 2 * 1024 * 1024 * 1024
    max_knowledge_spaces: int = 25
    daily_connector_calls: int = 500


@dataclass(frozen=True)
class QuotaUsageSnapshot:
    active_runs: int
    workflow_concurrency: int
    group_concurrency: int
    storage_bytes: int
    knowledge_spaces: int


def _row_to_policy(row: Any) -> QuotaPolicy:
    return QuotaPolicy(
        tenant_id=row["tenant_id"],
        principal_id=row["principal_id"],
        max_active_runs=int(row["max_active_runs"]),
        max_subagent_concurrency=int(row["max_subagent_concurrency"]),
        max_workflow_concurrency=int(row["max_workflow_concurrency"]),
        max_group_concurrency=int(row["max_group_concurrency"]),
        daily_token_budget=int(row["daily_token_budget"]),
        max_storage_bytes=int(row["max_storage_bytes"]),
        max_knowledge_spaces=int(row["max_knowledge_spaces"]),
        daily_connector_calls=int(row["daily_connector_calls"]),
    )


class PostgresQuotaRepository(PostgresRepository):
    def get_effective_policy(self, ctx: TenantContext, principal_id: str | None = None) -> QuotaPolicy:
        pid = principal_id or ctx.principal_id
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    SELECT * FROM governance.quotas
                    WHERE tenant_id = :tid AND (principal_id = :pid OR principal_id IS NULL)
                    ORDER BY (principal_id IS NOT NULL) DESC
                    LIMIT 1
                    """
                ),
                {"tid": ctx.tenant_id, "pid": pid},
            ).mappings().first()
            if row is None:
                return QuotaPolicy(tenant_id=ctx.tenant_id, principal_id=None)
            return _row_to_policy(row)

    def get_exact_policy(self, ctx: TenantContext, principal_id: str | None = None) -> QuotaPolicy:
        """Read the exact tenant-default (principal_id IS NULL) or principal-specific quota row without fallback."""
        with self._db.tenant_transaction(ctx) as conn:
            if principal_id is None:
                row = conn.execute(
                    text("SELECT * FROM governance.quotas WHERE tenant_id = :tid AND principal_id IS NULL LIMIT 1"),
                    {"tid": ctx.tenant_id},
                ).mappings().first()
            else:
                row = conn.execute(
                    text("SELECT * FROM governance.quotas WHERE tenant_id = :tid AND principal_id = :pid LIMIT 1"),
                    {"tid": ctx.tenant_id, "pid": principal_id},
                ).mappings().first()
            if row is None:
                return QuotaPolicy(tenant_id=ctx.tenant_id, principal_id=principal_id)
            return _row_to_policy(row)

    def upsert_policy(self, ctx: TenantContext, policy: QuotaPolicy) -> QuotaPolicy:
        with self._db.tenant_transaction(ctx) as conn:
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('quota_policy:' || :tid || ':' || COALESCE(:pid, '')))"),
                {"tid": ctx.tenant_id, "pid": policy.principal_id},
            )
            existing = conn.execute(
                text(
                    """
                    SELECT quota_id FROM governance.quotas
                    WHERE tenant_id = :tid AND COALESCE(principal_id, '') = COALESCE(:pid, '')
                    """
                ),
                {"tid": ctx.tenant_id, "pid": policy.principal_id},
            ).mappings().first()
            if existing is None:
                row = conn.execute(
                    text(
                        """
                        INSERT INTO governance.quotas (
                            quota_id, tenant_id, principal_id,
                            max_active_runs, max_subagent_concurrency, max_workflow_concurrency,
                            max_group_concurrency, daily_token_budget, max_storage_bytes,
                            max_knowledge_spaces, daily_connector_calls
                        ) VALUES (
                            :qid, :tid, :pid, :mar, :msc, :mwc, :mgc, :dtb, :msb, :mks, :dcc
                        )
                        RETURNING *
                        """
                    ),
                    {
                        "qid": f"qta_{uuid.uuid4().hex[:20]}",
                        "tid": ctx.tenant_id,
                        "pid": policy.principal_id,
                        "mar": policy.max_active_runs,
                        "msc": policy.max_subagent_concurrency,
                        "mwc": policy.max_workflow_concurrency,
                        "mgc": policy.max_group_concurrency,
                        "dtb": policy.daily_token_budget,
                        "msb": policy.max_storage_bytes,
                        "mks": policy.max_knowledge_spaces,
                        "dcc": policy.daily_connector_calls,
                    },
                ).mappings().one()
            else:
                row = conn.execute(
                    text(
                        """
                        UPDATE governance.quotas
                        SET max_active_runs = :mar,
                            max_subagent_concurrency = :msc,
                            max_workflow_concurrency = :mwc,
                            max_group_concurrency = :mgc,
                            daily_token_budget = :dtb,
                            max_storage_bytes = :msb,
                            max_knowledge_spaces = :mks,
                            daily_connector_calls = :dcc,
                            updated_at = NOW()
                        WHERE quota_id = :qid
                        RETURNING *
                        """
                    ),
                    {
                        "qid": existing["quota_id"],
                        "mar": policy.max_active_runs,
                        "msc": policy.max_subagent_concurrency,
                        "mwc": policy.max_workflow_concurrency,
                        "mgc": policy.max_group_concurrency,
                        "dtb": policy.daily_token_budget,
                        "msb": policy.max_storage_bytes,
                        "mks": policy.max_knowledge_spaces,
                        "dcc": policy.daily_connector_calls,
                    },
                ).mappings().one()
            return _row_to_policy(row)

    def _read_usage_conn(self, conn: Any) -> QuotaUsageSnapshot:
        active_runs = int(
            conn.execute(
                text(
                    "SELECT COUNT(*) FROM runtime.runs "
                    "WHERE status IN ('QUEUED', 'PREPARING', 'RUNNING', 'RECOVERING', 'WAITING_APPROVAL', 'WAITING_INPUT', 'PAUSED')"
                )
            ).scalar_one()
            or 0
        )
        wf_runs = int(
            conn.execute(
                text(
                    "SELECT COUNT(*) FROM workflow.runs "
                    "WHERE status IN ('PENDING', 'READY', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT', 'PAUSED')"
                )
            ).scalar_one()
            or 0
        )
        grp_tasks = int(
            conn.execute(
                text("SELECT COUNT(*) FROM collab.group_tasks WHERE status IN ('RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT')")
            ).scalar_one()
            or 0
        )
        storage_bytes = int(
            conn.execute(
                text("SELECT COALESCE(SUM(size_bytes), 0) FROM artifact.files WHERE status = 'ready'")
            ).scalar_one()
            or 0
        )
        kb_spaces = int(
            conn.execute(text("SELECT COUNT(*) FROM knowledge.spaces")).scalar_one() or 0
        )
        return QuotaUsageSnapshot(
            active_runs=active_runs,
            workflow_concurrency=wf_runs,
            group_concurrency=grp_tasks,
            storage_bytes=storage_bytes,
            knowledge_spaces=kb_spaces,
        )

    def get_usage(self, ctx: TenantContext) -> QuotaUsageSnapshot:
        with self._db.tenant_transaction(ctx) as conn:
            return self._read_usage_conn(conn)

    def read_locked_policy_and_usage(self, ctx: TenantContext, resource: str) -> tuple[QuotaPolicy, QuotaUsageSnapshot]:
        """Atomically serialize quota checks per (tenant, resource) using a transaction-scoped advisory lock."""
        with self._db.tenant_transaction(ctx) as conn:
            conn.execute(
                text("SELECT pg_advisory_xact_lock(hashtext('quota:' || :tid || ':' || :res))"),
                {"tid": ctx.tenant_id, "res": resource},
            )
            row = conn.execute(
                text(
                    """
                    SELECT * FROM governance.quotas
                    WHERE tenant_id = :tid AND (principal_id = :pid OR principal_id IS NULL)
                    ORDER BY (principal_id IS NOT NULL) DESC
                    LIMIT 1
                    """
                ),
                {"tid": ctx.tenant_id, "pid": ctx.principal_id},
            ).mappings().first()
            policy = _row_to_policy(row) if row is not None else QuotaPolicy(tenant_id=ctx.tenant_id, principal_id=None)
            usage = self._read_usage_conn(conn)
            return policy, usage
