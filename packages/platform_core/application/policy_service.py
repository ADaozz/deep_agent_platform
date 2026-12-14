"""Organization and Project security policy service enforcing monotonic downward tightening."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from packages.platform_core.adapters.postgres.policies import PostgresPolicyRepository
from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.ports import AuditRepository, ProjectRepository
from packages.platform_core.domain.rbac import AuthorizationResolver
from packages.platform_core.domain.scope import (
    EffectivePolicy,
    OrgPermission,
    ProjectPermission,
    ScopeType,
    SecurityPolicy,
    merge_policies,
    validate_project_policy_override,
)
from packages.platform_core.domain.tenancy import TenantContext


class PolicyService:
    """Manages mandatory organization security policies and project-level tightening overrides."""

    def __init__(
        self,
        *,
        repo: PostgresPolicyRepository,
        projects: ProjectRepository,
        audits: AuditRepository | None = None,
    ) -> None:
        self._repo = repo
        self._projects = projects
        self._audits = audits

    def _audit(
        self,
        ctx: TenantContext,
        *,
        action: str,
        resource_id: str,
        metadata: dict[str, object] | None = None,
    ) -> None:
        if self._audits is None:
            return
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action=action,
                resource_type="security_policy",
                resource_id=resource_id,
                outcome=AuditOutcome.ALLOW,
                metadata=metadata or {},
            ),
        )

    def get_org_policy(self, ctx: TenantContext) -> SecurityPolicy:
        return self._repo.get_org_policy(ctx) or SecurityPolicy.default_org(ctx.tenant_id)

    def get_project_policy(self, ctx: TenantContext, project_id: str) -> SecurityPolicy | None:
        member = self._projects.get_project_member(ctx, project_id, ctx.principal_id)
        if member is None:
            raise AuthorizationError("Reading project security policy requires explicit project membership")
        return self._repo.get_project_policy(ctx, project_id)

    def get_effective_policy(self, ctx: TenantContext, *, project_id: str | None = None) -> EffectivePolicy:
        org_policy = self.get_org_policy(ctx)
        proj_policy: SecurityPolicy | None = None
        if project_id:
            member = self._projects.get_project_member(ctx, project_id, ctx.principal_id)
            if member is not None:
                proj_policy = self._repo.get_project_policy(ctx, project_id)
        return merge_policies(org_policy, proj_policy)

    def update_org_policy(
        self,
        ctx: TenantContext,
        *,
        allow_member_project_creation: bool | None = None,
        allow_personal_connectors: bool | None = None,
        allow_stdio_mcp: bool | None = None,
        allowed_model_ids: Sequence[str] | None = None,
        blocked_tool_patterns: Sequence[str] | None = None,
        require_approval_tool_patterns: Sequence[str] | None = None,
        blocked_connector_targets: Sequence[str] | None = None,
        max_workflow_loop_iterations: int | None = None,
    ) -> SecurityPolicy:
        AuthorizationResolver.require_org_permission(ctx, OrgPermission.MANAGE_ORG_POLICIES)
        current = self.get_org_policy(ctx)
        next_policy = SecurityPolicy(
            policy_id=current.policy_id,
            tenant_id=ctx.tenant_id,
            scope_type=ScopeType.ORGANIZATION,
            project_id=None,
            allow_member_project_creation=(
                current.allow_member_project_creation
                if allow_member_project_creation is None
                else bool(allow_member_project_creation)
            ),
            allow_personal_connectors=(
                current.allow_personal_connectors
                if allow_personal_connectors is None
                else bool(allow_personal_connectors)
            ),
            allow_stdio_mcp=(
                current.allow_stdio_mcp if allow_stdio_mcp is None else bool(allow_stdio_mcp)
            ),
            allowed_model_ids=(
                current.allowed_model_ids
                if allowed_model_ids is None
                else tuple(str(x).strip() for x in allowed_model_ids if str(x).strip())
            ),
            blocked_tool_patterns=(
                current.blocked_tool_patterns
                if blocked_tool_patterns is None
                else tuple(str(x).strip() for x in blocked_tool_patterns if str(x).strip())
            ),
            require_approval_tool_patterns=(
                current.require_approval_tool_patterns
                if require_approval_tool_patterns is None
                else tuple(str(x).strip() for x in require_approval_tool_patterns if str(x).strip())
            ),
            blocked_connector_targets=(
                current.blocked_connector_targets
                if blocked_connector_targets is None
                else tuple(str(x).strip() for x in blocked_connector_targets if str(x).strip())
            ),
            enforce_credential_reveal_ban=True,
            max_workflow_loop_iterations=(
                current.max_workflow_loop_iterations
                if max_workflow_loop_iterations is None
                else max(1, min(50, int(max_workflow_loop_iterations)))
            ),
            updated_by=ctx.principal_id,
        )
        saved = self._repo.upsert_policy(ctx, next_policy)
        self._audit(ctx, action="policy.org.update", resource_id=saved.policy_id)
        return saved

    def update_project_policy(
        self,
        ctx: TenantContext,
        project_id: str,
        *,
        allow_personal_connectors: bool | None = None,
        allow_stdio_mcp: bool | None = None,
        allowed_model_ids: Sequence[str] | None = None,
        blocked_tool_patterns: Sequence[str] | None = None,
        require_approval_tool_patterns: Sequence[str] | None = None,
        blocked_connector_targets: Sequence[str] | None = None,
        max_workflow_loop_iterations: int | None = None,
    ) -> SecurityPolicy:
        project = self._projects.get_project(ctx, project_id)
        if project is None:
            raise AuthorizationError(f"Project '{project_id}' not found or inaccessible")
        member = self._projects.get_project_member(ctx, project_id, ctx.principal_id)
        AuthorizationResolver.require_project_permission(
            ctx,
            project_tenant_id=project.tenant_id,
            membership=member,
            permission=ProjectPermission.MANAGE_POLICIES,
        )
        org_policy = self.get_org_policy(ctx)
        current = self._repo.get_project_policy(ctx, project_id)
        base = current or SecurityPolicy(
            tenant_id=ctx.tenant_id,
            scope_type=ScopeType.PROJECT,
            project_id=project_id,
            allow_member_project_creation=org_policy.allow_member_project_creation,
            allow_personal_connectors=org_policy.allow_personal_connectors,
            allow_stdio_mcp=org_policy.allow_stdio_mcp,
            allowed_model_ids=org_policy.allowed_model_ids,
            blocked_tool_patterns=(),
            require_approval_tool_patterns=(),
            blocked_connector_targets=(),
            enforce_credential_reveal_ban=True,
            max_workflow_loop_iterations=org_policy.max_workflow_loop_iterations,
        )
        candidate = SecurityPolicy(
            policy_id=base.policy_id,
            tenant_id=ctx.tenant_id,
            scope_type=ScopeType.PROJECT,
            project_id=project_id,
            allow_member_project_creation=org_policy.allow_member_project_creation,
            allow_personal_connectors=(
                base.allow_personal_connectors
                if allow_personal_connectors is None
                else bool(allow_personal_connectors)
            ),
            allow_stdio_mcp=(
                base.allow_stdio_mcp if allow_stdio_mcp is None else bool(allow_stdio_mcp)
            ),
            allowed_model_ids=(
                base.allowed_model_ids
                if allowed_model_ids is None
                else tuple(str(x).strip() for x in allowed_model_ids if str(x).strip())
            ),
            blocked_tool_patterns=(
                base.blocked_tool_patterns
                if blocked_tool_patterns is None
                else tuple(str(x).strip() for x in blocked_tool_patterns if str(x).strip())
            ),
            require_approval_tool_patterns=(
                base.require_approval_tool_patterns
                if require_approval_tool_patterns is None
                else tuple(str(x).strip() for x in require_approval_tool_patterns if str(x).strip())
            ),
            blocked_connector_targets=(
                base.blocked_connector_targets
                if blocked_connector_targets is None
                else tuple(str(x).strip() for x in blocked_connector_targets if str(x).strip())
            ),
            enforce_credential_reveal_ban=True,
            max_workflow_loop_iterations=(
                base.max_workflow_loop_iterations
                if max_workflow_loop_iterations is None
                else max(1, min(50, int(max_workflow_loop_iterations)))
            ),
            updated_by=ctx.principal_id,
        )
        try:
            validate_project_policy_override(org_policy, candidate)
        except PermissionError as exc:
            raise AuthorizationError(str(exc)) from exc
        saved = self._repo.upsert_policy(ctx, candidate)
        self._audit(
            ctx,
            action="policy.project.update",
            resource_id=saved.policy_id,
            metadata={"project_id": project_id},
        )
        return saved
