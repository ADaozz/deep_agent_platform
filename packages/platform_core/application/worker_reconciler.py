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
    group_tasks_reconciled: int = 0
    workflow_intents_dispatched: int = 0


def reconcile_tenant_runs(
    run_repo: RunRepository,
    ctx: TenantContext,
    *,
    dispatch: Callable[[dict[str, str]], None],
    stale_after_seconds: int = 20,
    group_repo: object | None = None,
    dispatch_group: Callable[[dict[str, str]], None] | None = None,
) -> ReconciliationReport:
    """Reconcile orphaned QUEUED/RECOVERING runs, expired-lease active runs, and orphaned group tasks."""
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

    group_reconciled = 0
    if group_repo is not None:
        if dispatch_group is not None and hasattr(group_repo, "list_orphaned_queued_tasks"):
            for task in group_repo.list_orphaned_queued_tasks(ctx, stale_after_seconds=stale_after_seconds):
                ref = {
                    "tenant": str(task.tenant_id),
                    "principal": str(task.initiator_principal_id),
                    "group_id": str(task.group_id),
                    "task_id": str(task.task_id),
                    "fencing_token": str(task.fencing_token),
                }
                try:
                    dispatch_group(ref)
                    group_reconciled += 1
                except Exception as exc:  # noqa: BLE001 - duplicate workflow ID or transient outage
                    logger.debug(
                        "reconciler.group_redispatch_skipped task_id=%s error=%s",
                        task.task_id,
                        type(exc).__name__,
                    )
        if hasattr(group_repo, "reconcile_orphaned_tasks"):
            group_reconciled += int(group_repo.reconcile_orphaned_tasks(ctx) or 0)

    return ReconciliationReport(
        redispatched=redispatched,
        quarantined=quarantined,
        group_tasks_reconciled=group_reconciled,
    )


def reconcile_all_active_tenants(
    container: object,
    *,
    list_tenant_principals: Callable[[], dict[str, list[str]]],
    stale_after_seconds: int = 20,
) -> ReconciliationReport:
    """Reconcile orphaned runs & group tasks across active (tenant, principal) pairs supplied by composition root."""
    identity = getattr(container, "identity_service", None)
    runs = getattr(container, "runs", None)
    dispatch = getattr(container, "dispatch", None)
    groups = getattr(container, "groups", None)
    dispatch_group = getattr(container, "dispatch_group", None)
    if not all((identity, runs, dispatch)):
        return ReconciliationReport()

    seen_tenant_principals = list_tenant_principals()
    total_redisp = 0
    total_quar = 0
    total_gtasks = 0
    for tid, pids in seen_tenant_principals.items():
        for pid in pids:
            try:
                ctx = identity.worker_context(pid, tid)
                rep = reconcile_tenant_runs(
                    runs,
                    ctx,
                    dispatch=dispatch,
                    stale_after_seconds=stale_after_seconds,
                    group_repo=groups,
                    dispatch_group=dispatch_group,
                )
                total_redisp += rep.redispatched
                total_quar += rep.quarantined
                total_gtasks += rep.group_tasks_reconciled
            except Exception as exc:  # noqa: BLE001
                logger.debug("reconciler.tenant_principal_skipped tenant=%s error=%s", tid, type(exc).__name__)
    wf_dispatched = 0
    wf_svc = getattr(container, "workflow_service", None)
    if wf_svc is not None and hasattr(wf_svc, "reconcile_dispatch_intents"):
        try:
            wf_dispatched = int(wf_svc.reconcile_dispatch_intents() or 0)
        except Exception as exc:  # noqa: BLE001
            logger.debug("reconciler.workflow_intents_failed error=%s", type(exc).__name__)
    return ReconciliationReport(
        redispatched=total_redisp,
        quarantined=total_quar,
        group_tasks_reconciled=total_gtasks,
        workflow_intents_dispatched=wf_dispatched,
    )
