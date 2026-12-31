"""Pure domain primitives for declarative resource leases, desired-state aggregation, and generation fencing."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

MergePolicy = Literal["presence_union", "highest_priority", "numeric_sum"]
ClaimStatus = Literal["active", "released", "expired", "revoked"]
ReconcileMode = Literal["connector", "pull_ack", "hybrid"]
ReconcileStatus = Literal["synced", "pending", "reconciling", "failed"]


@dataclass(frozen=True)
class ResourceClaimRecord:
    claim_id: str
    tenant_id: str
    environment: str
    resource_type: str
    resource_key: str
    owner_workflow_id: str
    owner_run_id: str
    owner_node_id: str
    owner_principal_id: str
    owner_business_key: str | None
    application_id: str | None
    deployment_id: str | None
    merge_policy: MergePolicy
    desired_value: dict[str, Any]
    priority: int
    status: ClaimStatus
    effective_from: datetime
    expires_at: datetime | None
    released_at: datetime | None
    release_reason: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class ResourceStateRecord:
    state_id: str
    tenant_id: str
    environment: str
    resource_type: str
    resource_key: str
    merge_policy: MergePolicy
    desired_state: dict[str, Any]
    desired_generation: int
    observed_state: dict[str, Any]
    observed_generation: int
    active_claim_count: int
    effective_expires_at: datetime | None
    reconcile_mode: ReconcileMode
    reconcile_config: dict[str, Any]
    reconcile_status: ReconcileStatus
    reconcile_lease_until: datetime | None
    retry_count: int
    next_retry_at: datetime | None
    last_error: str | None
    last_reconciled_at: datetime | None
    created_at: datetime
    updated_at: datetime


def canonical_state_json(state: Mapping[str, Any]) -> str:
    """Stable canonical representation used to detect whether effective desired_state truly changed."""
    return json.dumps(dict(state), sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def aggregate_resource_claims(
    merge_policy: MergePolicy,
    active_claims: Sequence[ResourceClaimRecord],
) -> tuple[dict[str, Any], int, datetime | None]:
    """Pure, deterministic desired-state reducer over all ACTIVE claims for a single resource_key.

    Returns (desired_state, active_claim_count, effective_expires_at).
    Note: `claim_count` is deliberately EXCLUDED from `desired_state` for `presence_union` and
    `highest_priority` so overlapping claims that keep the same effective state do NOT bump
    `desired_generation` or trigger redundant downstream device calls!
    """
    active = [c for c in active_claims if c.status == "active"]
    count = len(active)
    if count == 0:
        if merge_policy == "numeric_sum":
            return {"active": False, "state": "released", "total": 0.0}, 0, None
        return {"active": False, "state": "released"}, 0, None

    # Effective expiry: None (permanent) dominates finite expiries; otherwise max(expires_at)
    if any(c.expires_at is None for c in active):
        effective_expiry = None
    else:
        effective_expiry = max(c.expires_at for c in active if c.expires_at is not None)

    if merge_policy == "numeric_sum":
        total = 0.0
        for claim in active:
            raw_amt = claim.desired_value.get("amount", claim.desired_value.get("quantity", 1))
            try:
                total += float(raw_amt)
            except (TypeError, ValueError):
                total += 1.0
        total = round(total, 6)
        return {"active": total > 0, "state": "reserved" if total > 0 else "released", "total": total}, count, effective_expiry

    if merge_policy == "highest_priority":
        winner = sorted(active, key=lambda c: (-int(c.priority), c.claim_id))[0]
        target_state = str(winner.desired_value.get("state") or "active")
        payload = {k: v for k, v in winner.desired_value.items() if k != "state"}
        out: dict[str, Any] = {"active": True, "state": target_state}
        if payload:
            out["value"] = payload
        return out, count, effective_expiry

    # Default: presence_union (e.g. IP ban, temp IAM permission, firewall whitelist)
    ordered = sorted(active, key=lambda c: (-int(c.priority), c.claim_id))
    target_state = str(ordered[0].desired_value.get("state") or "active")
    return {"active": True, "state": target_state}, count, effective_expiry


def reconcile_idempotency_key(
    *,
    tenant_id: str,
    environment: str,
    resource_type: str,
    resource_key: str,
    generation: int,
) -> str:
    raw = f"{tenant_id}|{environment}|{resource_type}|{resource_key}|g{int(generation)}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return f"wfrl_{digest}_g{int(generation)}"


def is_idempotent_external_convergence_error(desired_active: bool, error_message: str) -> bool:
    """Recognize benign idempotent device responses (AlreadyExists on activate, NotFound on release)."""
    msg = (error_message or "").lower()
    if desired_active:
        return any(
            marker in msg
            for marker in ("already exists", "already blocked", "already banned", "duplicate", "已存在", "已封禁")
        )
    return any(
        marker in msg
        for marker in ("not found", "does not exist", "already unblocked", "already removed", "不存在", "已解封")
    )
