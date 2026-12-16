"""Server-side tenant & user quota governance service (Stage 5 Production Hardening)."""

from __future__ import annotations

from typing import Any

from packages.platform_core.application.audit import audit
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext


class QuotaExceededError(Exception):
    """Raised when a tenant or user exceeds a configured server-side resource quota (HTTP 429)."""


class QuotaService:
    def __init__(self, *, repo: Any, audits: Any = None) -> None:
        self._repo = repo
        self._audits = audits

    def get_policy(self, ctx: TenantContext, principal_id: str | None = None) -> Any:
        if principal_id and principal_id != ctx.principal_id and not ctx.is_org_admin_or_owner:
            raise AuthorizationError("Viewing another user's quota requires org_owner or org_admin")
        return self._repo.get_effective_policy(ctx, principal_id=principal_id)

    def get_usage(self, ctx: TenantContext) -> Any:
        return self._repo.get_usage(ctx)

    def set_policy(
        self,
        ctx: TenantContext,
        *,
        principal_id: str | None = None,
        max_active_runs: int | None = None,
        max_subagent_concurrency: int | None = None,
        max_workflow_concurrency: int | None = None,
        max_group_concurrency: int | None = None,
        daily_token_budget: int | None = None,
        max_storage_bytes: int | None = None,
        max_knowledge_spaces: int | None = None,
        daily_connector_calls: int | None = None,
    ) -> Any:
        if not ctx.is_org_admin_or_owner:
            raise AuthorizationError("Updating tenant or user quotas requires org_owner or org_admin")
        if hasattr(self._repo, "get_exact_policy"):
            current = self._repo.get_exact_policy(ctx, principal_id=principal_id)
        else:
            current = self._repo.get_effective_policy(ctx, principal_id=principal_id)
        updated = type(current)(
            tenant_id=ctx.tenant_id,
            principal_id=principal_id,
            max_active_runs=max(1, int(max_active_runs)) if max_active_runs is not None else current.max_active_runs,
            max_subagent_concurrency=max(1, int(max_subagent_concurrency))
            if max_subagent_concurrency is not None
            else current.max_subagent_concurrency,
            max_workflow_concurrency=max(1, int(max_workflow_concurrency))
            if max_workflow_concurrency is not None
            else current.max_workflow_concurrency,
            max_group_concurrency=max(1, int(max_group_concurrency))
            if max_group_concurrency is not None
            else current.max_group_concurrency,
            daily_token_budget=max(1000, int(daily_token_budget))
            if daily_token_budget is not None
            else current.daily_token_budget,
            max_storage_bytes=max(1024, int(max_storage_bytes))
            if max_storage_bytes is not None
            else current.max_storage_bytes,
            max_knowledge_spaces=max(1, int(max_knowledge_spaces))
            if max_knowledge_spaces is not None
            else current.max_knowledge_spaces,
            daily_connector_calls=max(1, int(daily_connector_calls))
            if daily_connector_calls is not None
            else current.daily_connector_calls,
        )
        saved = self._repo.upsert_policy(ctx, updated)
        audit(
            self._audits, ctx, "quota.update", "quota", principal_id or ctx.tenant_id,
            metadata={"max_active_runs": saved.max_active_runs, "max_workflow_concurrency": saved.max_workflow_concurrency},
        )
        return saved

    def enforce(self, ctx: TenantContext, resource: str, *, additional_bytes: int = 0) -> None:
        if hasattr(self._repo, "read_locked_policy_and_usage"):
            policy, usage = self._repo.read_locked_policy_and_usage(ctx, resource)
        else:
            policy = self._repo.get_effective_policy(ctx)
            usage = self._repo.get_usage(ctx)
        if resource == "active_runs" and usage.active_runs >= policy.max_active_runs:
            raise QuotaExceededError(f"Active runs quota exceeded ({usage.active_runs}/{policy.max_active_runs})")
        if resource == "workflow_concurrency" and usage.workflow_concurrency >= policy.max_workflow_concurrency:
            raise QuotaExceededError(
                f"Workflow concurrency quota exceeded ({usage.workflow_concurrency}/{policy.max_workflow_concurrency})"
            )
        if resource == "group_concurrency" and usage.group_concurrency >= policy.max_group_concurrency:
            raise QuotaExceededError(
                f"Group collaboration concurrency quota exceeded ({usage.group_concurrency}/{policy.max_group_concurrency})"
            )
        if resource == "storage_bytes" and (usage.storage_bytes + max(0, additional_bytes)) > policy.max_storage_bytes:
            raise QuotaExceededError(
                f"Storage quota exceeded ({usage.storage_bytes + additional_bytes}/{policy.max_storage_bytes} bytes)"
            )
        if resource == "knowledge_spaces" and usage.knowledge_spaces >= policy.max_knowledge_spaces:
            raise QuotaExceededError(
                f"Knowledge space quota exceeded ({usage.knowledge_spaces}/{policy.max_knowledge_spaces})"
            )
