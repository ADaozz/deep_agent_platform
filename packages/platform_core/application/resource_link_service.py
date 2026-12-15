"""Same-tenant multi-project resource reference & explicit authorization link service.

Enforces strict separation between:
- Resource Ownership (source resource scope)
- Resource Reference (linking a resource entity into one or more target projects without copying)
- Resource Authorization (`granted_actions` must be explicitly specified; empty list grants zero access)
"""

from __future__ import annotations

from collections.abc import Iterable

from packages.platform_core.application.audit import audit
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.domain.identity import AuthorizationError, ResourceConflictError, ResourceNotFoundError
from packages.platform_core.domain.ports import AuditRepository
from packages.platform_core.domain.rbac import AuthorizationResolver
from packages.platform_core.domain.scope import (
    ProjectPermission,
    ResourceAction,
    ResourceLink,
    ResourceLinkRepository,
    ResourceScope,
    ResourceType,
    ScopeType,
)
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext

_DISALLOWED_LINK_ACTIONS = frozenset({ResourceAction.REVEAL, ResourceAction.MANAGE, ResourceAction.SHARE})


class UnsupportedLinkType(ValueError):
    """The requested resource has no sharing contract."""


class ResourceLinkService:
    """Manages explicit same-tenant multi-project resource links and their authorization grants."""

    def __init__(
        self,
        *,
        repo: ResourceLinkRepository,
        tenancy: TenancyService,
        audits: AuditRepository | None = None,
    ) -> None:
        self._repo = repo
        self._tenancy = tenancy
        self._audits = audits


    @staticmethod
    def _validate_actions(actions: Iterable[ResourceAction]) -> frozenset[ResourceAction]:
        action_set = frozenset(actions)
        forbidden = action_set & _DISALLOWED_LINK_ACTIONS
        if forbidden:
            names = ", ".join(sorted(a.value for a in forbidden))
            raise AuthorizationError(f"Resource link cannot delegate privileged actions: {names}")
        return action_set

    def source_scope(self, ctx: TenantContext, kind: ResourceType, resource_id: str) -> ResourceScope:
        if kind in (ResourceType.CONVERSATION, ResourceType.MODEL_CONFIG):
            raise UnsupportedLinkType(f"Unsupported resource_type for linking: {kind.value}")
        source = self._repo.get_source(ctx, kind, resource_id)
        if source is None:
            raise ResourceNotFoundError(f"{kind.value} '{resource_id}' not found")
        if source.browser_session:
            raise AuthorizationError(f"Personal browser session {kind.value}s cannot be shared or linked to projects")
        return source.scope

    def _require_target(self, ctx: TenantContext, project_id: str) -> None:
        project = self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.PROJECT_ADMIN)
        AuthorizationResolver.require_project_permission(
            ctx, project_tenant_id=project.tenant_id, membership=self._tenancy.get_project_member(ctx, project_id),
            permission=ProjectPermission.MANAGE_RESOURCES,
        )

    def _authorize_source_share_and_ceiling(
        self,
        ctx: TenantContext,
        *,
        resource_type: ResourceType,
        source_scope: ResourceScope,
        desired_actions: frozenset[ResourceAction],
    ) -> None:
        """Enforce source SHARE permission & grantable ceiling before granting or widening link actions."""
        if source_scope.tenant_id != ctx.tenant_id:
            raise AuthorizationError("Cross-tenant resource linking is prohibited")
        if source_scope.scope_type is ScopeType.PERSONAL and resource_type is ResourceType.CREDENTIAL:
            raise AuthorizationError("Personal credentials cannot be linked or auto-shared to projects")

        # - Organization public resources (except credentials) may be opt-in linked by target project admins
        #   up to {DISCOVER, READ, USE}; granting EDIT requires org_owner/org_admin SHARE authority.
        # - Project, personal, or organization credential resources ALWAYS require source SHARE permission!
        if source_scope.scope_type is ScopeType.ORGANIZATION and resource_type is not ResourceType.CREDENTIAL:
            if not ctx.is_org_admin_or_owner and not desired_actions.issubset(
                {ResourceAction.DISCOVER, ResourceAction.READ, ResourceAction.USE}
            ):
                raise AuthorizationError(
                    "Project admins can only link or widen organization resources up to discover/read/use actions"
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

    def create_or_update_link(
        self,
        ctx: TenantContext,
        *,
        resource_type: ResourceType,
        resource_id: str,
        target_project_id: str,
        granted_actions: Iterable[ResourceAction] = (),
        pinned_version: str | None = None,
    ) -> ResourceLink:
        clean_actions = self._validate_actions(granted_actions)
        self._require_target(ctx, target_project_id)
        source_scope = self.source_scope(ctx, resource_type, resource_id)
        if source_scope.scope_type is ScopeType.PROJECT and source_scope.project_id == target_project_id:
            raise ValueError("Resource already belongs directly to the target project")
        self._authorize_source_share_and_ceiling(
            ctx,
            resource_type=resource_type,
            source_scope=source_scope,
            desired_actions=clean_actions,
        )

        saved = self._repo.upsert_link(
            ctx,
            resource_type=resource_type,
            resource_id=resource_id,
            target_project_id=target_project_id,
            granted_actions=clean_actions,
            pinned_version=pinned_version.strip() if pinned_version and pinned_version.strip() else None,
            source_project_id=source_scope.project_id if source_scope.scope_type is ScopeType.PROJECT else None,
        )
        audit(
            self._audits, ctx, "resource_link.upsert", "resource_link", saved.link_id,
            metadata={
                "resource_type": resource_type.value,
                "resource_id": resource_id,
                "source_project_id": saved.source_project_id,
                "target_project_id": target_project_id,
                "granted_actions": sorted(a.value for a in clean_actions),
                "pinned_version": saved.pinned_version,
            },
        )
        return saved

    def get_link(self, ctx: TenantContext, link_id: str) -> ResourceLink:
        existing = self._repo.get_link(ctx, link_id)
        if existing is None or not existing.is_active:
            raise ResourceNotFoundError(f"Resource link '{link_id}' not found")
        return existing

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
        existing = self.get_link(ctx, link_id)
        self._require_target(ctx, existing.target_project_id)
        clean_actions = self._validate_actions(granted_actions) if granted_actions is not None else None
        if clean_actions and clean_actions - existing.granted_actions:
            try:
                source_scope = self.source_scope(ctx, existing.resource_type, existing.resource_id)
            except ResourceNotFoundError as exc:
                raise AuthorizationError(
                    "Cannot widen permissions on a source resource you are not authorized to share"
                ) from exc
            self._authorize_source_share_and_ceiling(
                ctx, resource_type=existing.resource_type, source_scope=source_scope, desired_actions=clean_actions,
            )
        updated = self._repo.update_link(
            ctx,
            link_id,
            expected_update=existing.updated_at,
            granted_actions=clean_actions,
            pinned_version=pinned_version.strip() if pinned_version and pinned_version.strip() else None,
            update_pinned_version=update_pinned_version,
        )
        if updated is None:
            self.get_link(ctx, link_id)  # Missing or revoked links still produce a not-found response.
            raise ResourceConflictError("Resource link changed during update")
        audit(
            self._audits, ctx, "resource_link.update", "resource_link", link_id,
            metadata={
                "previous_actions": sorted(a.value for a in existing.granted_actions),
                "granted_actions": sorted(a.value for a in updated.granted_actions),
                "pinned_version": updated.pinned_version,
            },
        )
        return updated

    def revoke_link(self, ctx: TenantContext, link_id: str) -> bool:
        existing = self._repo.get_link(ctx, link_id)
        if existing is None or not existing.is_active:
            return False
        try:
            self._tenancy.require_project_access(ctx, existing.target_project_id, minimum_role=ProjectRole.PROJECT_ADMIN)
        except (AuthorizationError, ResourceNotFoundError):
            self._require_source_revocation(ctx, existing)
        revoked = self._repo.revoke_link(ctx, link_id)
        if revoked:
            audit(self._audits, ctx, "resource_link.revoke", "resource_link", link_id)
        return revoked

    def _require_source_revocation(self, ctx: TenantContext, link: ResourceLink) -> None:
        try:
            source = self.source_scope(ctx, link.resource_type, link.resource_id)
            member = self._tenancy.get_project_member(ctx, source.project_id) if source.project_id else None
            AuthorizationResolver.authorize_resource_action(
                ctx, resource_scope=source, resource_type=link.resource_type,
                action=ResourceAction.SHARE, project_membership=member,
            )
        except (AuthorizationError, ResourceNotFoundError, UnsupportedLinkType):
            # The original source project can clean up a link after the resource has disappeared.
            if link.source_project_id:
                self._tenancy.require_project_access(ctx, link.source_project_id, minimum_role=ProjectRole.PROJECT_ADMIN)
                return
            raise AuthorizationError(
                "Revoking a resource link requires target project admin or source resource SHARE permission"
            ) from None
