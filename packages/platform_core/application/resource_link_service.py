"""Same-tenant multi-project resource reference & explicit authorization link service.

Enforces strict separation between:
- Resource Ownership (source resource scope)
- Resource Reference (linking a resource entity into one or more target projects without copying)
- Resource Authorization (`granted_actions` must be explicitly specified; empty list grants zero access)
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from packages.platform_core.adapters.postgres.resource_links import PostgresResourceLinkRepository
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.ports import AuditRepository
from packages.platform_core.domain.rbac import AuthorizationResolver
from packages.platform_core.domain.scope import (
    ProjectPermission,
    ResourceAction,
    ResourceLink,
    ResourceScope,
    ResourceType,
    ScopeType,
)
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext

_DISALLOWED_LINK_ACTIONS = frozenset({ResourceAction.REVEAL, ResourceAction.MANAGE, ResourceAction.SHARE})
_NON_LINKABLE_TYPES = frozenset({ResourceType.CONVERSATION})


class ResourceLinkService:
    """Manages explicit same-tenant multi-project resource links and their authorization grants."""

    def __init__(
        self,
        *,
        repo: PostgresResourceLinkRepository,
        tenancy: TenancyService,
        audits: AuditRepository | None = None,
    ) -> None:
        self._repo = repo
        self._tenancy = tenancy
        self._audits = audits

    def _audit(
        self,
        ctx: TenantContext,
        *,
        action: str,
        link_id: str,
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
                resource_type="resource_link",
                resource_id=link_id,
                outcome=AuditOutcome.ALLOW,
                metadata=metadata or {},
            ),
        )

    @staticmethod
    def _validate_actions(actions: Iterable[ResourceAction]) -> frozenset[ResourceAction]:
        action_set = frozenset(actions)
        forbidden = action_set & _DISALLOWED_LINK_ACTIONS
        if forbidden:
            names = ", ".join(sorted(a.value for a in forbidden))
            raise AuthorizationError(f"Resource link cannot delegate privileged actions: {names}")
        return action_set

    def create_or_update_link(
        self,
        ctx: TenantContext,
        *,
        resource_type: ResourceType,
        resource_id: str,
        source_scope: ResourceScope,
        target_project_id: str,
        granted_actions: Iterable[ResourceAction] = (),
        pinned_version: str | None = None,
    ) -> ResourceLink:
        """Create or update a multi-project resource reference link.

        Caller MUST:
        1. Be allowed to share/reference the source resource (owner/project admin/org admin;
           org public resources may also be referenced by target project admins for DISCOVER/READ/USE).
        2. Hold ProjectPermission.MANAGE_RESOURCES on target_project_id.
        3. Never link personal conversations or personal credentials into shared projects.
        """
        if resource_type in _NON_LINKABLE_TYPES:
            raise AuthorizationError(f"Resource type '{resource_type.value}' cannot be linked across projects")
        if source_scope.tenant_id != ctx.tenant_id:
            raise AuthorizationError("Cross-tenant resource linking is prohibited")
        if source_scope.scope_type is ScopeType.PERSONAL and resource_type is ResourceType.CREDENTIAL:
            raise AuthorizationError("Personal credentials cannot be linked or auto-shared to projects")
        if source_scope.scope_type is ScopeType.PROJECT and source_scope.project_id == target_project_id:
            raise ValueError("Resource already belongs directly to the target project")

        clean_actions = self._validate_actions(granted_actions)

        # Target project check: caller must be project_owner or project_admin on target_project_id
        target_proj = self._tenancy.require_project_access(
            ctx, target_project_id, minimum_role=ProjectRole.PROJECT_ADMIN
        )
        target_member = self._tenancy.get_project_member(ctx, target_proj.project_id, ctx.principal_id)
        AuthorizationResolver.require_project_permission(
            ctx,
            project_tenant_id=target_proj.tenant_id,
            membership=target_member,
            permission=ProjectPermission.MANAGE_RESOURCES,
        )

        # Source resource check:
        # - Organization public resources (except credentials) can be opt-in referenced by target project admin for DISCOVER/READ/USE
        # - Project or personal resources require caller to hold SHARE permission on the source resource!
        if source_scope.scope_type is ScopeType.ORGANIZATION and resource_type is not ResourceType.CREDENTIAL:
            if not ctx.is_org_admin_or_owner and not clean_actions.issubset(
                {ResourceAction.DISCOVER, ResourceAction.READ, ResourceAction.USE}
            ):
                raise AuthorizationError(
                    "Project admins can only opt-in link organization resources with discover/read/use actions"
                )
        else:
            source_pm = (
                self._tenancy.get_project_member(ctx, source_scope.project_id, ctx.principal_id)
                if source_scope.scope_type is ScopeType.PROJECT and source_scope.project_id
                else None
            )
            AuthorizationResolver.authorize_resource_action(
                ctx,
                resource_scope=source_scope,
                resource_type=resource_type,
                action=ResourceAction.SHARE,
                project_membership=source_pm,
            )

        saved = self._repo.upsert_link(
            ctx,
            resource_type=resource_type,
            resource_id=resource_id,
            target_project_id=target_project_id,
            granted_actions=clean_actions,
            pinned_version=pinned_version.strip() if pinned_version and pinned_version.strip() else None,
        )
        self._audit(
            ctx,
            action="resource_link.upsert",
            link_id=saved.link_id,
            metadata={
                "resource_type": resource_type.value,
                "resource_id": resource_id,
                "target_project_id": target_project_id,
                "granted_actions": sorted(a.value for a in clean_actions),
                "pinned_version": saved.pinned_version,
            },
        )
        return saved

    def list_links(
        self,
        ctx: TenantContext,
        *,
        resource_type: ResourceType | None = None,
        resource_id: str | None = None,
        target_project_id: str | None = None,
    ) -> list[ResourceLink]:
        if target_project_id is not None:
            self._tenancy.require_project_access(ctx, target_project_id, minimum_role=ProjectRole.VIEWER)
        return self._repo.list_links(
            ctx,
            resource_type=resource_type,
            resource_id=resource_id,
            target_project_id=target_project_id,
        )

    def update_link(
        self,
        ctx: TenantContext,
        link_id: str,
        *,
        granted_actions: Iterable[ResourceAction] | None = None,
        pinned_version: str | None = None,
        update_pinned_version: bool = False,
    ) -> ResourceLink:
        existing = self._repo.get_link(ctx, link_id)
        if existing is None or not existing.is_active:
            raise ResourceNotFoundError(f"Resource link '{link_id}' not found")
        self._tenancy.require_project_access(
            ctx, existing.target_project_id, minimum_role=ProjectRole.PROJECT_ADMIN
        )
        clean_actions = self._validate_actions(granted_actions) if granted_actions is not None else None
        updated = self._repo.update_link(
            ctx,
            link_id,
            granted_actions=clean_actions,
            pinned_version=pinned_version.strip() if pinned_version and pinned_version.strip() else None,
            update_pinned_version=update_pinned_version,
        )
        if updated is None:
            raise ResourceNotFoundError(f"Resource link '{link_id}' not found")
        self._audit(
            ctx,
            action="resource_link.update",
            link_id=link_id,
            metadata={
                "granted_actions": sorted(a.value for a in updated.granted_actions),
                "pinned_version": updated.pinned_version,
            },
        )
        return updated

    def revoke_link(self, ctx: TenantContext, link_id: str) -> bool:
        existing = self._repo.get_link(ctx, link_id)
        if existing is None or not existing.is_active:
            return False
        self._tenancy.require_project_access(
            ctx, existing.target_project_id, minimum_role=ProjectRole.PROJECT_ADMIN
        )
        revoked = self._repo.revoke_link(ctx, link_id)
        if revoked:
            self._audit(ctx, action="resource_link.revoke", link_id=link_id)
        return revoked
