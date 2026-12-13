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

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.adapters.postgres.phase2_repositories import PostgresRunRepository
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
    db: PostgresDatabase,
    ctx: TenantContext,
    *,
    dispatch: Callable[[dict[str, str]], None],
    stale_after_seconds: int = 20,
) -> ReconciliationReport:
    """Reconcile orphaned QUEUED/RECOVERING runs and expired-lease PREPARING/RUNNING runs for one tenant."""
    redispatched = 0
    quarantined = 0
    run_repo = PostgresRunRepository(db)

    with db.tenant_transaction(ctx) as conn:
        orphans = conn.execute(
            text(
                """
                SELECT r.run_id, r.tenant_id, r.principal_id, r.updated_at,
                       (SELECT c.command_id FROM runtime.run_commands c
                        WHERE c.run_id = r.run_id AND c.status = 'accepted'
                          AND c.command_type IN ('approve_tool', 'reject_tool', 'decide_tools', 'continue')
                        ORDER BY c.created_at DESC LIMIT 1) AS pending_cmd
                FROM runtime.runs r
                LEFT JOIN runtime.run_leases l
                  ON l.tenant_id = r.tenant_id AND l.thread_id = r.runtime_thread_id
                WHERE r.status IN ('QUEUED', 'RECOVERING')
                  AND r.completed_at IS NULL
                  AND r.updated_at <= NOW() - make_interval(secs => :stale)
                  AND (l.expires_at IS NULL OR l.expires_at <= NOW())
                ORDER BY r.updated_at ASC
                LIMIT 20
                """
            ),
            {"stale": stale_after_seconds},
        ).mappings().all()

        expired_active = conn.execute(
            text(
                """
                SELECT r.run_id, r.turn_revision, r.updated_at
                FROM runtime.runs r
                LEFT JOIN runtime.run_leases l
                  ON l.tenant_id = r.tenant_id AND l.thread_id = r.runtime_thread_id
                WHERE r.status IN ('PREPARING', 'RUNNING')
                  AND r.completed_at IS NULL
                  AND r.updated_at <= NOW() - make_interval(secs => :stale)
                  AND (l.expires_at IS NULL OR l.expires_at <= NOW())
                ORDER BY r.updated_at ASC
                LIMIT 20
                """
            ),
            {"stale": stale_after_seconds},
        ).mappings().all()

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
