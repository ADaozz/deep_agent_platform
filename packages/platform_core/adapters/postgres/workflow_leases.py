"""PostgreSQL persistence for declarative Resource Leases, Desired/Observed States, and Webhook Outbox.

Guarantees:
- Deterministic sorted resource_key acquisition order -> zero cross-batch deadlocks.
- Generation bump ONLY on effective desired_state transitions -> zero redundant external calls.
- FOR UPDATE SKIP LOCKED + lease expiration -> multi-worker safe, crash-recoverable, zero Redis locks.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, text

from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.tenancy import TenantContext
from packages.platform_core.domain.workflow_leases import (
    MergePolicy,
    ReconcileMode,
    ResourceClaimRecord,
    ResourceStateRecord,
    aggregate_resource_claims,
    canonical_state_json,
)


def _to_claim(row: Mapping[str, Any]) -> ResourceClaimRecord:
    return ResourceClaimRecord(
        claim_id=str(row["claim_id"]),
        tenant_id=str(row["tenant_id"]),
        environment=str(row["environment"]),
        resource_type=str(row["resource_type"]),
        resource_key=str(row["resource_key"]),
        owner_workflow_id=str(row["owner_workflow_id"]),
        owner_run_id=str(row["owner_run_id"]),
        owner_node_id=str(row["owner_node_id"]),
        owner_principal_id=str(row["owner_principal_id"]),
        owner_business_key=str(row["owner_business_key"]) if row.get("owner_business_key") is not None else None,
        application_id=str(row["application_id"]) if row.get("application_id") is not None else None,
        deployment_id=str(row["deployment_id"]) if row.get("deployment_id") is not None else None,
        merge_policy=str(row["merge_policy"]),  # type: ignore[arg-type]
        desired_value=dict(row["desired_value"] or {}),
        priority=int(row["priority"] or 100),
        status=str(row["status"]),  # type: ignore[arg-type]
        effective_from=row["effective_from"],
        expires_at=row.get("expires_at"),
        released_at=row.get("released_at"),
        release_reason=str(row["release_reason"]) if row.get("release_reason") is not None else None,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _to_state(row: Mapping[str, Any]) -> ResourceStateRecord:
    return ResourceStateRecord(
        state_id=str(row["state_id"]),
        tenant_id=str(row["tenant_id"]),
        environment=str(row["environment"]),
        resource_type=str(row["resource_type"]),
        resource_key=str(row["resource_key"]),
        merge_policy=str(row["merge_policy"]),  # type: ignore[arg-type]
        desired_state=dict(row["desired_state"] or {}),
        desired_generation=int(row["desired_generation"] or 0),
        observed_state=dict(row["observed_state"] or {}),
        observed_generation=int(row["observed_generation"] or 0),
        active_claim_count=int(row["active_claim_count"] or 0),
        effective_expires_at=row.get("effective_expires_at"),
        reconcile_mode=str(row["reconcile_mode"]),  # type: ignore[arg-type]
        reconcile_config=dict(row["reconcile_config"] or {}),
        reconcile_status=str(row["reconcile_status"]),  # type: ignore[arg-type]
        reconcile_lease_until=row.get("reconcile_lease_until"),
        retry_count=int(row["retry_count"] or 0),
        next_retry_at=row.get("next_retry_at"),
        last_error=str(row["last_error"]) if row.get("last_error") is not None else None,
        last_reconciled_at=row.get("last_reconciled_at"),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _recompute_key_in_tx(
    conn: Connection,
    *,
    tenant_id: str,
    environment: str,
    resource_type: str,
    resource_key: str,
    merge_policy: MergePolicy,
    reconcile_mode: ReconcileMode | None = None,
    reconcile_config: Mapping[str, Any] | None = None,
    now: datetime,
) -> tuple[ResourceStateRecord, bool]:
    """Lock single resource_state row, recompute desired_state from active claims, bump generation ONLY on change."""
    state_id_seed = f"wfrs_{uuid.uuid4().hex[:20]}"
    conn.execute(
        text(
            """
            INSERT INTO workflow.resource_states (
                state_id, tenant_id, environment, resource_type, resource_key,
                merge_policy, reconcile_mode, reconcile_config
            )
            VALUES (:sid, :tid, :env, :rtype, :rkey, :mp, :rmode, CAST(:rcfg AS jsonb))
            ON CONFLICT (tenant_id, environment, resource_type, resource_key) DO NOTHING
            """
        ),
        {
            "sid": state_id_seed,
            "tid": tenant_id,
            "env": environment,
            "rtype": resource_type,
            "rkey": resource_key,
            "mp": merge_policy,
            "rmode": reconcile_mode or "hybrid",
            "rcfg": json.dumps(dict(reconcile_config or {}), ensure_ascii=False),
        },
    )
    st_row = conn.execute(
        text(
            """
            SELECT * FROM workflow.resource_states
            WHERE tenant_id = :tid AND environment = :env
              AND resource_type = :rtype AND resource_key = :rkey
            FOR UPDATE
            """
        ),
        {"tid": tenant_id, "env": environment, "rtype": resource_type, "rkey": resource_key},
    ).mappings().one()
    existing_state = _to_state(st_row)

    active_rows = conn.execute(
        text(
            """
            SELECT * FROM workflow.resource_claims
            WHERE tenant_id = :tid AND environment = :env
              AND resource_type = :rtype AND resource_key = :rkey
              AND status = 'active'
              AND (expires_at IS NULL OR expires_at > :now)
            ORDER BY priority DESC, claim_id ASC
            """
        ),
        {"tid": tenant_id, "env": environment, "rtype": resource_type, "rkey": resource_key, "now": now},
    ).mappings().all()
    active_claims = [_to_claim(r) for r in active_rows]

    effective_policy: MergePolicy = existing_state.merge_policy if not active_claims else merge_policy
    next_desired, active_count, eff_expiry = aggregate_resource_claims(effective_policy, active_claims)
    changed = canonical_state_json(next_desired) != canonical_state_json(existing_state.desired_state)
    next_gen = existing_state.desired_generation + 1 if changed else existing_state.desired_generation
    needs_reconcile = next_gen > existing_state.observed_generation
    next_status = "pending" if needs_reconcile else "synced"

    merged_rcfg = dict(existing_state.reconcile_config)
    if reconcile_config:
        merged_rcfg.update(dict(reconcile_config))

    updated_row = conn.execute(
        text(
            """
            UPDATE workflow.resource_states
            SET merge_policy = :mp,
                desired_state = CAST(:dstate AS jsonb),
                desired_generation = :dgen,
                active_claim_count = :acount,
                effective_expires_at = :eexp,
                reconcile_mode = COALESCE(:rmode, reconcile_mode),
                reconcile_config = CAST(:rcfg AS jsonb),
                reconcile_status = :rstatus,
                retry_count = CASE WHEN :changed THEN 0 ELSE retry_count END,
                next_retry_at = CASE WHEN :changed THEN NULL ELSE next_retry_at END,
                last_error = CASE WHEN :changed THEN NULL ELSE last_error END,
                updated_at = :now
            WHERE tenant_id = :tid AND environment = :env
              AND resource_type = :rtype AND resource_key = :rkey
            RETURNING *
            """
        ),
        {
            "mp": effective_policy,
            "dstate": json.dumps(next_desired, ensure_ascii=False),
            "dgen": next_gen,
            "acount": active_count,
            "eexp": eff_expiry,
            "rmode": reconcile_mode,
            "rcfg": json.dumps(merged_rcfg, ensure_ascii=False),
            "rstatus": next_status,
            "changed": changed,
            "now": now,
            "tid": tenant_id,
            "env": environment,
            "rtype": resource_type,
            "rkey": resource_key,
        },
    ).mappings().one()
    return _to_state(updated_row), changed


class PostgresWorkflowLeaseRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def upsert_claims_and_recompute(
        self,
        ctx: TenantContext,
        *,
        environment: str,
        resource_type: str,
        resource_keys: Sequence[str],
        owner_workflow_id: str,
        owner_run_id: str,
        owner_node_id: str,
        owner_business_key: str | None,
        application_id: str | None,
        deployment_id: str | None,
        merge_policy: MergePolicy,
        desired_value: Mapping[str, Any],
        priority: int,
        expires_at: datetime | None,
        reconcile_mode: ReconcileMode,
        reconcile_config: Mapping[str, Any],
        now: datetime | None = None,
    ) -> list[tuple[ResourceClaimRecord, ResourceStateRecord, bool]]:
        """Atomically declare leases for sorted keys (deadlock-free) and recompute aggregate state."""
        ts = now or datetime.now(UTC)
        sorted_keys = sorted({str(k).strip() for k in resource_keys if str(k).strip()})
        results: list[tuple[ResourceClaimRecord, ResourceStateRecord, bool]] = []
        with self._db.tenant_transaction(ctx) as conn:
            for key in sorted_keys:
                cid = f"wfrc_{uuid.uuid4().hex[:20]}"
                claim_row = conn.execute(
                    text(
                        """
                        INSERT INTO workflow.resource_claims (
                            claim_id, tenant_id, environment, resource_type, resource_key,
                            owner_workflow_id, owner_run_id, owner_node_id, owner_principal_id,
                            owner_business_key, application_id, deployment_id,
                            merge_policy, desired_value, priority, status,
                            effective_from, expires_at, created_at, updated_at
                        )
                        VALUES (
                            :cid, :tid, :env, :rtype, :rkey,
                            :wid, :rid, :nid, :pid,
                            :bkey, :aid, :did,
                            :mp, CAST(:dval AS jsonb), :prio, 'active',
                            :now, :exp, :now, :now
                        )
                        ON CONFLICT (tenant_id, environment, owner_run_id, owner_node_id, resource_type, resource_key)
                        DO UPDATE SET
                            desired_value = EXCLUDED.desired_value,
                            priority = EXCLUDED.priority,
                            merge_policy = EXCLUDED.merge_policy,
                            status = 'active',
                            expires_at = EXCLUDED.expires_at,
                            released_at = NULL,
                            release_reason = NULL,
                            updated_at = EXCLUDED.updated_at
                        RETURNING *
                        """
                    ),
                    {
                        "cid": cid,
                        "tid": ctx.tenant_id,
                        "env": environment,
                        "rtype": resource_type,
                        "rkey": key,
                        "wid": owner_workflow_id,
                        "rid": owner_run_id,
                        "nid": owner_node_id,
                        "pid": ctx.principal_id,
                        "bkey": owner_business_key,
                        "aid": application_id,
                        "did": deployment_id,
                        "mp": merge_policy,
                        "dval": json.dumps(dict(desired_value), ensure_ascii=False),
                        "prio": int(priority),
                        "now": ts,
                        "exp": expires_at,
                    },
                ).mappings().one()
                state_rec, changed = _recompute_key_in_tx(
                    conn,
                    tenant_id=ctx.tenant_id,
                    environment=environment,
                    resource_type=resource_type,
                    resource_key=key,
                    merge_policy=merge_policy,
                    reconcile_mode=reconcile_mode,
                    reconcile_config=reconcile_config,
                    now=ts,
                )
                results.append((_to_claim(claim_row), state_rec, changed))
        return results

    def release_claims_and_recompute(
        self,
        ctx: TenantContext,
        *,
        environment: str,
        resource_type: str | None = None,
        resource_keys: Sequence[str] | None = None,
        owner_run_id: str | None = None,
        claim_ids: Sequence[str] | None = None,
        release_status: str = "released",
        reason: str = "explicit_release",
        now: datetime | None = None,
    ) -> list[tuple[ResourceStateRecord, bool]]:
        """Independently release target claims and recompute ONLY affected keys in sorted order."""
        ts = now or datetime.now(UTC)
        clauses = ["tenant_id = :tid", "environment = :env", "status = 'active'"]
        params: dict[str, Any] = {
            "tid": ctx.tenant_id,
            "env": environment,
            "new_status": "revoked" if release_status == "revoked" else "released",
            "reason": (reason or "explicit_release")[:200],
            "now": ts,
        }
        if resource_type:
            clauses.append("resource_type = :rtype")
            params["rtype"] = resource_type
        if resource_keys:
            clauses.append("resource_key = ANY(:rkeys)")
            params["rkeys"] = sorted({str(k).strip() for k in resource_keys if str(k).strip()})
        if owner_run_id:
            clauses.append("owner_run_id = :orid")
            params["orid"] = owner_run_id
        if claim_ids:
            clauses.append("claim_id = ANY(:cids)")
            params["cids"] = list(claim_ids)

        results: list[tuple[ResourceStateRecord, bool]] = []
        with self._db.tenant_transaction(ctx) as conn:
            updated = conn.execute(
                text(
                    f"""
                    UPDATE workflow.resource_claims
                    SET status = :new_status, released_at = :now, release_reason = :reason, updated_at = :now
                    WHERE {' AND '.join(clauses)}
                    RETURNING resource_type, resource_key, merge_policy
                    """
                ),
                params,
            ).mappings().all()
            affected = sorted(
                {(str(r["resource_type"]), str(r["resource_key"]), str(r["merge_policy"])) for r in updated}
            )
            for rtype, rkey, mpol in affected:
                st, changed = _recompute_key_in_tx(
                    conn,
                    tenant_id=ctx.tenant_id,
                    environment=environment,
                    resource_type=rtype,
                    resource_key=rkey,
                    merge_policy=mpol,  # type: ignore[arg-type]
                    now=ts,
                )
                results.append((st, changed))
        return results

    def sweep_expired_claims(self, now: datetime, *, limit: int = 200) -> list[tuple[ResourceStateRecord, bool]]:
        """Expire all active claims whose expires_at <= now across tenants and recompute affected keys."""
        results: list[tuple[ResourceStateRecord, bool]] = []
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
            expired = conn.execute(
                text(
                    """
                    WITH due AS (
                        SELECT claim_id
                        FROM workflow.resource_claims
                        WHERE status = 'active' AND expires_at IS NOT NULL AND expires_at <= :now
                        ORDER BY expires_at ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT :lim
                    )
                    UPDATE workflow.resource_claims c
                    SET status = 'expired', released_at = :now, release_reason = 'ttl_expired', updated_at = :now
                    FROM due
                    WHERE c.claim_id = due.claim_id
                    RETURNING c.tenant_id, c.environment, c.resource_type, c.resource_key, c.merge_policy
                    """
                ),
                {"now": now, "lim": max(1, min(500, int(limit)))},
            ).mappings().all()
            affected = sorted(
                {
                    (str(r["tenant_id"]), str(r["environment"]), str(r["resource_type"]), str(r["resource_key"]), str(r["merge_policy"]))
                    for r in expired
                }
            )
            for tid, env, rtype, rkey, mpol in affected:
                st, changed = _recompute_key_in_tx(
                    conn,
                    tenant_id=tid,
                    environment=env,
                    resource_type=rtype,
                    resource_key=rkey,
                    merge_policy=mpol,  # type: ignore[arg-type]
                    now=now,
                )
                results.append((st, changed))
        return results

    def claim_pending_reconcile_states(
        self,
        now: datetime,
        *,
        limit: int = 25,
        lease_seconds: int = 60,
        modes: Sequence[str] = ("connector", "hybrid"),
    ) -> list[ResourceStateRecord]:
        """Claim resource_states needing active connector convergence using FOR UPDATE SKIP LOCKED + lease."""
        lease_until = now + timedelta(seconds=max(10, int(lease_seconds)))
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
            rows = conn.execute(
                text(
                    """
                    WITH due AS (
                        SELECT state_id
                        FROM workflow.resource_states
                        WHERE desired_generation > observed_generation
                          AND reconcile_mode = ANY(:modes)
                          AND reconcile_status IN ('pending', 'reconciling')
                          AND (reconcile_lease_until IS NULL OR reconcile_lease_until <= :now)
                          AND (next_retry_at IS NULL OR next_retry_at <= :now)
                        ORDER BY updated_at ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT :lim
                    )
                    UPDATE workflow.resource_states s
                    SET reconcile_status = 'reconciling',
                        reconcile_lease_until = :lease_until,
                        updated_at = :now
                    FROM due
                    WHERE s.state_id = due.state_id
                    RETURNING s.*
                    """
                ),
                {"now": now, "lease_until": lease_until, "modes": list(modes), "lim": max(1, min(100, int(limit)))},
            ).mappings().all()
        return [_to_state(r) for r in rows]

    def complete_reconcile_success(
        self,
        state_id: str,
        *,
        target_generation: int,
        observed_state: Mapping[str, Any],
        now: datetime | None = None,
    ) -> ResourceStateRecord | None:
        """Generation-fenced success commit: advances observed_generation and keeps pending if desired moved ahead."""
        ts = now or datetime.now(UTC)
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
            row = conn.execute(
                text(
                    """
                    UPDATE workflow.resource_states
                    SET observed_state = CASE
                            WHEN :tgen >= observed_generation THEN CAST(:ostate AS jsonb)
                            ELSE observed_state
                        END,
                        observed_generation = GREATEST(observed_generation, :tgen),
                        reconcile_status = CASE
                            WHEN desired_generation <= GREATEST(observed_generation, :tgen) THEN 'synced'
                            ELSE 'pending'
                        END,
                        reconcile_lease_until = NULL,
                        retry_count = 0,
                        next_retry_at = NULL,
                        last_error = NULL,
                        last_reconciled_at = :now,
                        updated_at = :now
                    WHERE state_id = :sid
                    RETURNING *
                    """
                ),
                {
                    "sid": state_id,
                    "tgen": int(target_generation),
                    "ostate": json.dumps(dict(observed_state), ensure_ascii=False),
                    "now": ts,
                },
            ).mappings().first()
        return _to_state(row) if row else None

    def record_reconcile_failure(
        self,
        state_id: str,
        *,
        error_message: str,
        max_retries: int = 5,
        now: datetime | None = None,
    ) -> ResourceStateRecord | None:
        ts = now or datetime.now(UTC)
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
            cur = conn.execute(
                text("SELECT retry_count FROM workflow.resource_states WHERE state_id = :sid FOR UPDATE"),
                {"sid": state_id},
            ).mappings().first()
            if cur is None:
                return None
            next_attempt = int(cur["retry_count"] or 0) + 1
            dead = next_attempt >= max(1, int(max_retries))
            backoff_secs = min(300, 5 * (3 ** min(next_attempt - 1, 4)))
            row = conn.execute(
                text(
                    """
                    UPDATE workflow.resource_states
                    SET retry_count = :rc,
                        reconcile_status = :rstatus,
                        reconcile_lease_until = NULL,
                        next_retry_at = :next_retry,
                        last_error = :err,
                        updated_at = :now
                    WHERE state_id = :sid
                    RETURNING *
                    """
                ),
                {
                    "sid": state_id,
                    "rc": next_attempt,
                    "rstatus": "failed" if dead else "pending",
                    "next_retry": None if dead else (ts + timedelta(seconds=backoff_secs)),
                    "err": (error_message or "reconcile_failed")[:500],
                    "now": ts,
                },
            ).mappings().first()
        return _to_state(row) if row else None

    def list_pending_pull_ack_states(
        self,
        ctx: TenantContext,
        *,
        environment: str,
        resource_type: str | None = None,
        limit: int = 100,
    ) -> list[ResourceStateRecord]:
        clauses = [
            "environment = :env",
            "desired_generation > observed_generation",
            "reconcile_mode IN ('pull_ack', 'hybrid')",
        ]
        params: dict[str, Any] = {"env": environment, "lim": max(1, min(200, int(limit)))}
        if resource_type:
            clauses.append("resource_type = :rtype")
            params["rtype"] = resource_type
        rows = self._db.rows(
            ctx,
            f"""
            SELECT * FROM workflow.resource_states
            WHERE {' AND '.join(clauses)}
            ORDER BY updated_at ASC
            LIMIT :lim
            """,
            **params,
        )
        return [_to_state(r) for r in rows]

    def get_state_by_id(self, ctx: TenantContext, state_id: str) -> ResourceStateRecord | None:
        row = self._db.row(ctx, "SELECT * FROM workflow.resource_states WHERE state_id = :sid", sid=state_id)
        return _to_state(row) if row else None

    def query_resource_states(
        self,
        ctx: TenantContext,
        *,
        environment: str,
        resource_type: str,
        resource_keys: Sequence[str] | None = None,
        limit: int = 200,
    ) -> list[ResourceStateRecord]:
        if resource_keys:
            rows = self._db.rows(
                ctx,
                """
                SELECT * FROM workflow.resource_states
                WHERE environment = :env AND resource_type = :rtype AND resource_key = ANY(:rkeys)
                ORDER BY resource_key ASC
                """,
                env=environment,
                rtype=resource_type,
                rkeys=sorted({str(k).strip() for k in resource_keys if str(k).strip()}),
            )
        else:
            rows = self._db.rows(
                ctx,
                """
                SELECT * FROM workflow.resource_states
                WHERE environment = :env AND resource_type = :rtype
                ORDER BY updated_at DESC
                LIMIT :lim
                """,
                env=environment,
                rtype=resource_type,
                lim=max(1, min(500, int(limit))),
            )
        return [_to_state(r) for r in rows]
