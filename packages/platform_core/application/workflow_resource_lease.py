"""Declarative Resource Lease & Per-Key Generation-Fenced Reconciler Service.

Solves overlapping multi-source batch resource claims (e.g., overlapping IP ban/unban windows,
temporary IAM grants, maintenance windows, quota reservations) WITHOUT Redis lock nodes:
- Batch decomposition with deterministic key ordering -> zero deadlocks.
- Pure state aggregation -> overlapping claims skip redundant external device calls.
- Independent release & TTL expiration -> never prematurely releases a resource held by another active flow.
- Generation-fenced per-key async reconciliation -> supports BOTH active Connector Tools and Pull-Ack external backends.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext
from packages.platform_core.domain.workflow_execution import node_log
from packages.platform_core.domain.workflow_leases import (
    MergePolicy,
    ReconcileMode,
    ResourceStateRecord,
    is_idempotent_external_convergence_error,
    reconcile_idempotency_key,
)
from packages.platform_core.domain.workflows import (
    WorkflowNodeSpec,
    WorkflowRunRecord,
    resolve_templates,
)

logger = logging.getLogger(__name__)


def _parse_resource_keys(raw_val: Any) -> list[str]:
    if raw_val is None:
        return []
    if isinstance(raw_val, (list, tuple, set)):
        return sorted({str(x).strip() for x in raw_val if str(x).strip()})[:200]
    text_val = str(raw_val).strip()
    if not text_val:
        return []
    if text_val.startswith("["):
        try:
            parsed = json.loads(text_val)
            if isinstance(parsed, list):
                return sorted({str(x).strip() for x in parsed if str(x).strip()})[:200]
        except json.JSONDecodeError:
            pass
    return sorted({p.strip() for p in re.split(r"[\r\n,;]+", text_val) if p.strip()})[:200]


class ResourceLeaseService:
    def __init__(
        self,
        *,
        repo: Any,
        connector_service: Any | None = None,
        resolve_context: Callable[[str, str], TenantContext] | None = None,
    ) -> None:
        self._repo = repo
        self._connectors = connector_service
        self._resolve_context = resolve_context

    def claim_resources(
        self,
        ctx: TenantContext,
        *,
        environment: str,
        resource_type: str,
        resource_keys: Sequence[str],
        owner_workflow_id: str,
        owner_run_id: str,
        owner_node_id: str,
        owner_business_key: str | None = None,
        application_id: str | None = None,
        deployment_id: str | None = None,
        merge_policy: MergePolicy = "presence_union",
        desired_state_label: str = "blocked",
        desired_extra: Mapping[str, Any] | None = None,
        priority: int = 100,
        ttl_seconds: int | None = 86400,
        reconcile_mode: ReconcileMode = "hybrid",
        reconcile_config: Mapping[str, Any] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = now or datetime.now(UTC)
        keys = _parse_resource_keys(list(resource_keys))
        if not keys:
            return {
                "action": "claim",
                "resource_type": resource_type,
                "total": 0,
                "transitioned_count": 0,
                "already_converged_count": 0,
                "items": [],
            }
        expires_at = (ts + timedelta(seconds=int(ttl_seconds))) if ttl_seconds is not None else None
        desired_value = {"state": desired_state_label, **dict(desired_extra or {})}
        rows = self._repo.upsert_claims_and_recompute(
            ctx,
            environment=environment,
            resource_type=resource_type,
            resource_keys=keys,
            owner_workflow_id=owner_workflow_id,
            owner_run_id=owner_run_id,
            owner_node_id=owner_node_id,
            owner_business_key=owner_business_key,
            application_id=application_id,
            deployment_id=deployment_id,
            merge_policy=merge_policy,
            desired_value=desired_value,
            priority=priority,
            expires_at=expires_at,
            reconcile_mode=reconcile_mode,
            reconcile_config=dict(reconcile_config or {}),
            now=ts,
        )
        items: list[dict[str, Any]] = []
        transitioned = 0
        already_synced = 0
        for claim, state, changed in rows:
            needs_reconcile = state.desired_generation > state.observed_generation
            if changed:
                transitioned += 1
            if not needs_reconcile:
                already_synced += 1
            items.append(
                {
                    "claim_id": claim.claim_id,
                    "state_id": state.state_id,
                    "resource_type": state.resource_type,
                    "resource_key": state.resource_key,
                    "desired_state": state.desired_state,
                    "desired_generation": state.desired_generation,
                    "observed_generation": state.observed_generation,
                    "active_claim_count": state.active_claim_count,
                    "expires_at": claim.expires_at.isoformat() if claim.expires_at else None,
                    "effective_expires_at": state.effective_expires_at.isoformat() if state.effective_expires_at else None,
                    "state_changed": changed,
                    "reconcile_status": state.reconcile_status,
                    "idempotency_key": reconcile_idempotency_key(
                        tenant_id=state.tenant_id,
                        environment=state.environment,
                        resource_type=state.resource_type,
                        resource_key=state.resource_key,
                        generation=state.desired_generation,
                    ),
                }
            )
        return {
            "action": "claim",
            "resource_type": resource_type,
            "environment": environment,
            "total": len(items),
            "transitioned_count": transitioned,
            "already_converged_count": already_synced,
            "pending_reconcile_count": len(items) - already_synced,
            "items": items,
        }

    def release_resources(
        self,
        ctx: TenantContext,
        *,
        environment: str,
        resource_type: str | None = None,
        resource_keys: Sequence[str] | None = None,
        owner_run_id: str | None = None,
        claim_ids: Sequence[str] | None = None,
        reason: str = "explicit_release",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        ts = now or datetime.now(UTC)
        rows = self._repo.release_claims_and_recompute(
            ctx,
            environment=environment,
            resource_type=resource_type,
            resource_keys=resource_keys,
            owner_run_id=owner_run_id,
            claim_ids=claim_ids,
            reason=reason,
            now=ts,
        )
        items: list[dict[str, Any]] = []
        transitioned = 0
        kept_by_other = 0
        for state, changed in rows:
            if changed:
                transitioned += 1
            elif state.active_claim_count > 0:
                kept_by_other += 1
            items.append(
                {
                    "state_id": state.state_id,
                    "resource_type": state.resource_type,
                    "resource_key": state.resource_key,
                    "desired_state": state.desired_state,
                    "desired_generation": state.desired_generation,
                    "observed_generation": state.observed_generation,
                    "active_claim_count": state.active_claim_count,
                    "effective_expires_at": state.effective_expires_at.isoformat() if state.effective_expires_at else None,
                    "state_changed": changed,
                    "reconcile_status": state.reconcile_status,
                }
            )
        return {
            "action": "release",
            "environment": environment,
            "affected_count": len(items),
            "transitioned_count": transitioned,
            "kept_active_by_other_claims": kept_by_other,
            "items": items,
        }

    def query_resources(
        self,
        ctx: TenantContext,
        *,
        environment: str,
        resource_type: str,
        resource_keys: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        states = self._repo.query_resource_states(
            ctx,
            environment=environment,
            resource_type=resource_type,
            resource_keys=resource_keys,
        )
        return {
            "action": "query",
            "environment": environment,
            "resource_type": resource_type,
            "count": len(states),
            "items": [self.serialize_state(s) for s in states],
        }

    @staticmethod
    def serialize_state(state: ResourceStateRecord) -> dict[str, Any]:
        return {
            "state_id": state.state_id,
            "environment": state.environment,
            "resource_type": state.resource_type,
            "resource_key": state.resource_key,
            "merge_policy": state.merge_policy,
            "desired_state": state.desired_state,
            "desired_generation": state.desired_generation,
            "observed_state": state.observed_state,
            "observed_generation": state.observed_generation,
            "active_claim_count": state.active_claim_count,
            "effective_expires_at": state.effective_expires_at.isoformat() if state.effective_expires_at else None,
            "reconcile_mode": state.reconcile_mode,
            "reconcile_status": state.reconcile_status,
            "retry_count": state.retry_count,
            "last_error": state.last_error,
            "last_reconciled_at": state.last_reconciled_at.isoformat() if state.last_reconciled_at else None,
            "idempotency_key": reconcile_idempotency_key(
                tenant_id=state.tenant_id,
                environment=state.environment,
                resource_type=state.resource_type,
                resource_key=state.resource_key,
                generation=state.desired_generation,
            ),
        }

    def list_pending_pull_ack(
        self,
        ctx: TenantContext,
        *,
        environment: str,
        resource_type: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        rows = self._repo.list_pending_pull_ack_states(
            ctx, environment=environment, resource_type=resource_type, limit=limit
        )
        return [self.serialize_state(s) for s in rows]

    def ack_external_reconcile(
        self,
        ctx: TenantContext,
        *,
        state_id: str,
        target_generation: int,
        succeeded: bool,
        observed_state: Mapping[str, Any] | None = None,
        error_message: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        existing = self._repo.get_state_by_id(ctx, state_id)
        if existing is None:
            raise ResourceNotFoundError(f"Resource state '{state_id}' not found")
        if existing.tenant_id != ctx.tenant_id:
            raise AuthorizationError("Cross-tenant resource reconcile ack denied")
        if succeeded:
            updated = self._repo.complete_reconcile_success(
                state_id,
                target_generation=target_generation,
                observed_state=dict(observed_state or existing.desired_state),
                now=now,
            )
        else:
            desired_active = bool((existing.desired_state or {}).get("active"))
            if error_message and is_idempotent_external_convergence_error(desired_active, error_message):
                updated = self._repo.complete_reconcile_success(
                    state_id,
                    target_generation=target_generation,
                    observed_state=dict(observed_state or existing.desired_state),
                    now=now,
                )
            else:
                updated = self._repo.record_reconcile_failure(
                    state_id,
                    error_message=error_message or "external_reconcile_failed",
                    now=now,
                )
        if updated is None:
            raise ResourceNotFoundError(f"Resource state '{state_id}' not found")
        return self.serialize_state(updated)

    def sweep_expired_claims(self, *, now: datetime | None = None, limit: int = 200) -> int:
        expired = self._repo.sweep_expired_claims(now or datetime.now(UTC), limit=limit)
        return len(expired)

    def reconcile_pending_states(
        self,
        *,
        now: datetime | None = None,
        limit: int = 25,
        executor: Callable[[ResourceStateRecord, str], Mapping[str, Any]] | None = None,
    ) -> int:
        """Per-key, transaction-external convergence loop for connector/hybrid states."""
        ts = now or datetime.now(UTC)
        claimed = self._repo.claim_pending_reconcile_states(ts, limit=limit, modes=("connector", "hybrid"))
        processed = 0
        for st in claimed:
            cfg = st.reconcile_config or {}
            conn_id = str(cfg.get("connector_id") or "").strip()
            desired_active = bool((st.desired_state or {}).get("active"))
            tool_name = str(
                cfg.get("activate_tool" if desired_active else "deactivate_tool") or ""
            ).strip()
            # In hybrid mode without a configured connector tool, leave for Pull-Ack consumers without failing!
            if executor is None and (not conn_id or not tool_name or self._connectors is None):
                if st.reconcile_mode == "hybrid":
                    continue
                self._repo.record_reconcile_failure(
                    st.state_id,
                    error_message="Connector reconciler missing connector_id or activate/deactivate tool_name",
                    now=ts,
                )
                processed += 1
                continue

            idem_key = reconcile_idempotency_key(
                tenant_id=st.tenant_id,
                environment=st.environment,
                resource_type=st.resource_type,
                resource_key=st.resource_key,
                generation=st.desired_generation,
            )
            try:
                if executor is not None:
                    observed = executor(st, idem_key)
                else:
                    principal_id = str(cfg.get("principal_id") or "").strip()
                    if not principal_id or self._resolve_context is None:
                        raise RuntimeError("Missing principal_id/context resolver for connector reconcile")
                    wctx = self._resolve_context(principal_id, st.tenant_id)
                    args = {
                        "resource_type": st.resource_type,
                        "resource_key": st.resource_key,
                        "desired_state": st.desired_state,
                        "desired_generation": st.desired_generation,
                        "idempotency_key": idem_key,
                    }
                    self._connectors.invoke_installation_tool(
                        wctx,
                        installation_id=conn_id,
                        tool_name=tool_name,
                        arguments=args,
                        project_id=cfg.get("project_id"),
                    )
                    observed = dict(st.desired_state)
                self._repo.complete_reconcile_success(
                    st.state_id,
                    target_generation=st.desired_generation,
                    observed_state=dict(observed or st.desired_state),
                    now=ts,
                )
                processed += 1
            except Exception as exc:  # noqa: BLE001
                err_str = str(exc)
                if is_idempotent_external_convergence_error(desired_active, err_str):
                    self._repo.complete_reconcile_success(
                        st.state_id,
                        target_generation=st.desired_generation,
                        observed_state=dict(st.desired_state),
                        now=ts,
                    )
                else:
                    self._repo.record_reconcile_failure(st.state_id, error_message=err_str, now=ts)
                processed += 1
        return processed

    def execute_workflow_node(
        self,
        ctx: TenantContext,
        *,
        run: WorkflowRunRecord,
        spec: WorkflowNodeSpec,
        context: Mapping[str, Any],
        resolved_inputs: Mapping[str, Any],
        node_logs: list[dict[str, Any]],
    ) -> tuple[str, dict[str, Any], list[str], str | None, dict[str, Any] | None, bool]:
        run_env = getattr(run, "environment", None) or ("debug" if run.trigger_type == "test" else "prod")
        rtype = str(resolve_templates(spec.lease_resource_type or "firewall_ip", context)).strip() or "firewall_ip"
        raw_keys = resolve_templates(spec.lease_keys_source, context) if spec.lease_keys_source else resolved_inputs.get("keys")
        keys = _parse_resource_keys(raw_keys)

        ttl_seconds = spec.lease_ttl_seconds
        if spec.lease_ttl_template and spec.lease_ttl_template.strip():
            resolved_ttl = resolve_templates(spec.lease_ttl_template, context)
            try:
                ttl_seconds = max(1, int(float(str(resolved_ttl).strip())))
            except (TypeError, ValueError):
                pass

        # DEBUG environment strictly isolates from prod/test resource leases (dry-run simulation)
        if run_env == "debug":
            sim = {
                "dry_run": True,
                "environment": "debug",
                "action": spec.lease_action,
                "resource_type": rtype,
                "total": len(keys),
                "keys": keys,
                "ttl_seconds": ttl_seconds,
                "desired_state": spec.lease_desired_state,
                "merge_policy": spec.lease_merge_policy,
            }
            node_logs.append(
                node_log("info", f"[DEBUG 模拟租约] {spec.lease_action} {rtype} × {len(keys)} 项（未写入正式租约表）")
            )
            return (json.dumps(sim, ensure_ascii=False), sim, [], None, None, False)

        if spec.lease_action == "query":
            res = self.query_resources(ctx, environment=run_env, resource_type=rtype, resource_keys=keys or None)
            node_logs.append(node_log("info", f"查询资源状态：{rtype} 共返回 {res['count']} 项"))
            return (json.dumps(res, ensure_ascii=False), res, [], None, None, False)

        if spec.lease_action == "release":
            target_run = str(resolved_inputs.get("target_run_id") or run.workflow_run_id)
            res = self.release_resources(
                ctx,
                environment=run_env,
                resource_type=rtype,
                resource_keys=keys or None,
                owner_run_id=target_run,
                reason=f"workflow_node:{spec.id}",
            )
            node_logs.append(
                node_log(
                    "success",
                    f"已释放租约（影响 {res['affected_count']} 项 · 触发状态变更 {res['transitioned_count']} 项 · 仍被其他流程持有 {res['kept_active_by_other_claims']} 项）",
                )
            )
            return (json.dumps(res, ensure_ascii=False), res, [], None, None, True)

        # Default: claim
        reconcile_cfg: dict[str, Any] = {
            "principal_id": ctx.principal_id,
            "connector_id": spec.connector_id or "",
            "activate_tool": spec.lease_reconcile_tool_activate or spec.tool_name or "",
            "deactivate_tool": spec.lease_reconcile_tool_deactivate or "",
        }
        desired_extra = {k: v for k, v in resolved_inputs.items() if k not in {"keys", "target_run_id"}}
        res = self.claim_resources(
            ctx,
            environment=run_env,
            resource_type=rtype,
            resource_keys=keys,
            owner_workflow_id=run.workflow_id,
            owner_run_id=run.workflow_run_id,
            owner_node_id=spec.id,
            owner_business_key=run.business_key,
            application_id=run.application_id,
            deployment_id=run.deployment_id,
            merge_policy=spec.lease_merge_policy,
            desired_state_label=spec.lease_desired_state or "blocked",
            desired_extra=desired_extra,
            priority=spec.lease_priority,
            ttl_seconds=ttl_seconds,
            reconcile_mode=spec.lease_reconcile_mode,
            reconcile_config=reconcile_cfg,
        )
        # Emit Pull-Ack reconcile commands for external business backends when resources transitioned
        pending_commands = [
            {
                "code": f"RECONCILE_{rtype.upper()}",
                "params": {
                    "state_id": item["state_id"],
                    "resource_type": item["resource_type"],
                    "resource_key": item["resource_key"],
                    "desired_state": item["desired_state"],
                    "desired_generation": item["desired_generation"],
                    "idempotency_key": item["idempotency_key"],
                },
            }
            for item in res["items"]
            if item["reconcile_status"] != "synced"
        ]
        if pending_commands:
            res["_commands"] = pending_commands
        node_logs.append(
            node_log(
                "success",
                f"声明资源租约 {rtype} × {res['total']} 项（状态变化需收敛 {res['transitioned_count']} 项 · 已满足直接跳过 {res['already_converged_count']} 项）",
            )
        )
        return (json.dumps(res, ensure_ascii=False), res, [], None, None, True)
