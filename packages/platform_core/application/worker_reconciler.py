"""Temporal dispatch reconciliation, stale-lease quarantine, and Worker snapshot cleanup."""

from __future__ import annotations

import fcntl
import logging
import os
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from packages.platform_core.domain.tenancy import TenantContext
from packages.runtime_adapter.skills_mount import snapshot_lock_path

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReconciliationReport:
    redispatched: int = 0
    quarantined: int = 0
    snapshots_cleaned: int = 0


def cleanup_stale_snapshots(runtime_data_dir: Path, *, max_age_seconds: float = 3600.0) -> int:
    """Remove orphaned per-run read-only skill snapshot temp directories older than max_age_seconds.

    Never deletes a snapshot currently locked by an active ScopedAgentRunner (OS-level flock).
    """
    snap_dir = runtime_data_dir / "skill_snapshots"
    if not snap_dir.is_dir():
        return 0
    now = time.time()
    removed = 0
    for child in snap_dir.iterdir():
        if not child.is_dir() or not child.name.startswith("run-"):
            continue
        lock_file = snapshot_lock_path(child)
        try:
            age = now - child.stat().st_mtime
            if age < max_age_seconds:
                continue
            with lock_file.open("a+b") as handle:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    # Active runner holds this snapshot lock; never delete.
                    continue
                try:
                    shutil.rmtree(child, ignore_errors=True)
                    removed += 1
                finally:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            try:
                os.unlink(lock_file)
            except OSError:
                pass
        except OSError:
            continue
    return removed


def reconcile_tenant_runs(
    db: Any,
    ctx: TenantContext,
    *,
    dispatch: Callable[[dict[str, str]], None],
    stale_after_seconds: int = 20,
    run_repo: Any | None = None,
) -> ReconciliationReport:
    """Reconcile orphaned QUEUED/RECOVERING runs and expired-lease PREPARING/RUNNING runs for one tenant."""
    redispatched = 0
    quarantined = 0
    if run_repo is None:
        from packages.platform_core.adapters.postgres.phase2_repositories import PostgresRunRepository

        run_repo = PostgresRunRepository(db)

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
