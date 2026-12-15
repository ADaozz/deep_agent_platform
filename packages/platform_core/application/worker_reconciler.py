"""Temporal dispatch reconciliation, stale-lease quarantine, and Worker snapshot cleanup."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from packages.platform_core.domain.ports import RunRepository
from packages.platform_core.domain.tenancy import TenantContext

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReconciliationReport:
    redispatched: int = 0
    quarantined: int = 0
    snapshots_cleaned: int = 0


def reconcile_tenant_runs(
    run_repo: RunRepository,
    ctx: TenantContext,
    *,
    dispatch: Callable[[dict[str, str]], None],
    stale_after_seconds: int = 20,
) -> ReconciliationReport:
    """Reconcile orphaned QUEUED/RECOVERING runs and expired-lease PREPARING/RUNNING runs for one tenant."""
    redispatched = 0
    quarantined = 0
    orphans, expired_active = run_repo.list_reconciliation_candidates(
        ctx,
        stale_after_seconds=stale_after_seconds,
    )

    for row in orphans:
        ref = {
            "run": str(row["run_id"]),
            "tenant": str(row["tenant_id"]),
            "principal": str(row["principal_id"]),
            "revision": row["updated_at"].isoformat(),
            "command": str(row["pending_cmd"] or ""),
        }
        try:
            dispatch(ref)
            redispatched += 1
        except Exception as exc:  # noqa: BLE001 - duplicate workflow ID or transient Temporal outage
            logger.debug("reconciler.redispatch_skipped run_id=%s error=%s", row["run_id"], type(exc).__name__)
            continue

    for row in expired_active:
        rev = row["turn_revision"] or row["updated_at"]
        if run_repo.quarantine(ctx, str(row["run_id"]), rev.isoformat()):
            quarantined += 1

    return ReconciliationReport(redispatched=redispatched, quarantined=quarantined)
