"""Multi-tenant organization, workspace, and project orchestration service (Scoped RBAC)."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime
from typing import Any

from packages.platform_core.application.audit import audit
from packages.platform_core.domain.audit import AuditEvent
from packages.platform_core.domain.identity import (
    AuthorizationError,
    Principal,
    ResourceConflictError,
    ResourceNotFoundError,
)
from packages.platform_core.domain.ports import (
    AuditRepository,
    ProjectRepository,
    TenantRepository,
    WorkspaceRepository,
)
from packages.platform_core.domain.rbac import (
    AuthorizationResolver,
    authorize_project_action,
    authorize_workspace_access,
    require_org_admin,
)
from packages.platform_core.domain.scope import OrgPermission, ProjectPermission, SecurityPolicy
from packages.platform_core.domain.tenancy import (
    MemberProject,
    Membership,
    Project,
    ProjectMember,
    ProjectRole,
    Tenant,
    TenantContext,
    TenantRole,
    Workspace,
    WorkspaceKind,
)

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


def _personal_workspace(tenant_id: str, principal_id: str) -> Workspace:
    return Workspace(
        workspace_id=f"ws_{uuid.uuid4().hex[:20]}", tenant_id=tenant_id, name="Personal Workspace",
        kind=WorkspaceKind.PERSONAL, owner_principal_id=principal_id,
    )


class TenancyService:
    """Coordinates tenant lifecycle, scoped RBAC memberships, workspaces, projects, governance handover, and auditing."""

    def __init__(
        self,
        *,
        tenants: TenantRepository,
        workspaces: WorkspaceRepository,
        projects: ProjectRepository,
        audits: AuditRepository,
        policy_service: Any = None,
    ) -> None:
        self._tenants = tenants
        self._workspaces = workspaces
        self._projects = projects
        self._audits = audits
        self._policy_service = policy_service

    def set_policy_service(self, policy_service: Any) -> None:
        self._policy_service = policy_service

    def _get_org_policy(self, ctx: TenantContext) -> SecurityPolicy:
        if self._policy_service is not None:
            return self._policy_service.get_org_policy(ctx)
        return SecurityPolicy.default_org(ctx.tenant_id)


    # ------------------------------------------------------------------
    # Organization (Tenant) Lifecycle & Org RBAC
    # ------------------------------------------------------------------

    def create_tenant(
        self,
        creator: Principal,
        *,
        name: str,
        slug: str,
        is_personal: bool = False,
    ) -> tuple[Tenant, TenantContext, Workspace]:
        clean_slug = slug.strip().lower()
        if not _SLUG_RE.match(clean_slug):
            raise ValueError(f"Invalid tenant slug: {slug!r}")
        inferred_personal = bool(is_personal or clean_slug.startswith(("ws-", "personal-")))
        tenant = Tenant(
            tenant_id=f"ten_{uuid.uuid4().hex[:20]}",
            slug=clean_slug,
            name=name.strip(),
            is_personal=inferred_personal,
        )
        membership = Membership(
            tenant_id=tenant.tenant_id,
            principal_id=creator.principal_id,
            role=TenantRole.ORG_OWNER,
        )
        personal_ws = _personal_workspace(tenant.tenant_id, creator.principal_id)
        team_ws = None if inferred_personal else Workspace(
            workspace_id=f"ws_{uuid.uuid4().hex[:20]}", tenant_id=tenant.tenant_id,
            name=tenant.name, kind=WorkspaceKind.TEAM, owner_principal_id=creator.principal_id,
        )
        created = self._tenants.create_tenant_with_admin(tenant, membership, personal_ws, team_ws)
        ctx = TenantContext(
            tenant_id=created.tenant_id,
            principal_id=creator.principal_id,
            role=TenantRole.ORG_OWNER,
        )
        audit(
            self._audits, ctx, "tenant.create", "tenant", created.tenant_id,
            metadata={"is_personal": inferred_personal},
        )
        return created, ctx, personal_ws

    def delete_tenant(self, ctx: TenantContext) -> bool:
        AuthorizationResolver.require_org_permission(ctx, OrgPermission.DELETE_ORG)
        tenant = self._tenants.get_tenant(ctx)
        if tenant is None:
            return False
        if tenant.is_personal:
            raise ValueError("Cannot delete a personal account space")
        audit(self._audits, ctx, "tenant.delete", "tenant", ctx.tenant_id)
        return self._tenants.delete_tenant(ctx)

    def add_member(
        self, ctx: TenantContext, *, target_principal_id: str = "", email: str = "",
        role: TenantRole = TenantRole.MEMBER,
    ) -> tuple[Membership, Workspace]:
        AuthorizationResolver.require_org_permission(ctx, OrgPermission.MANAGE_MEMBERS)
        if not target_principal_id:
            target_principal_id = self._tenants.resolve_invitee(ctx, email.strip().lower()) or ""
            if not target_principal_id:
                raise ResourceNotFoundError("User not found")
        created, personal_ws = self._tenants.add_membership(
            ctx, Membership(ctx.tenant_id, target_principal_id, role),
            _personal_workspace(ctx.tenant_id, target_principal_id),
        )
        audit(
            self._audits, ctx, "membership.add", "membership", f"{ctx.tenant_id}:{target_principal_id}",
            metadata={"role": role.value},
        )
        return created, personal_ws

    def update_member_role(
        self,
        ctx: TenantContext,
        *,
        target_principal_id: str,
        role: TenantRole,
    ) -> Membership:
        AuthorizationResolver.require_org_permission(ctx, OrgPermission.MANAGE_MEMBERS)
        updated, previous = self._tenants.update_membership_role(ctx, target_principal_id, role)
        audit(
            self._audits, ctx, "membership.update_role", "membership", f"{ctx.tenant_id}:{target_principal_id}",
            metadata={"previous_role": previous.value, "role": role.value},
        )
        return updated

    def transfer_org_ownership(
        self,
        ctx: TenantContext,
        *,
        target_principal_id: str,
        keep_former_as_admin: bool = True,
    ) -> tuple[Membership, Membership]:
        AuthorizationResolver.require_org_permission(ctx, OrgPermission.TRANSFER_OWNERSHIP)
        if target_principal_id == ctx.principal_id:
            raise ValueError("Cannot transfer ownership to yourself")
        new_owner, former = self._tenants.transfer_org_ownership(
            ctx, to_principal_id=target_principal_id, keep_former_as_admin=keep_former_as_admin,
        )
        audit(
            self._audits, ctx, "tenant.transfer_ownership", "tenant", ctx.tenant_id,
            metadata={
                "from_principal_id": ctx.principal_id,
                "to_principal_id": target_principal_id,
                "keep_former_as_admin": keep_former_as_admin,
            },
        )
        return new_owner, former

    def get_tenant(self, ctx: TenantContext) -> Tenant | None:
        return self._tenants.get_tenant(ctx)

    def list_members(self, ctx: TenantContext) -> list[Membership]:
        return self._tenants.list_members(ctx)

    def remove_member(
        self,
        ctx: TenantContext,
        *,
        target_principal_id: str,
        reassign_projects_to: str | None = None,
    ) -> dict[str, Any]:
        result = self._tenants.remove_membership(
            ctx, target_principal_id, reassign_projects_to=reassign_projects_to,
        )
        if result.get("removed"):
            audit(
                self._audits, ctx, "membership.remove", "membership", f"{ctx.tenant_id}:{target_principal_id}",
                metadata={
                    "reassigned_projects": result.get("reassigned_projects", []),
                    "pending_reassignment_projects": result.get("pending_reassignment_projects", []),
                    "paused_schedules": result.get("paused_schedules", 0),
                    "cancelled_runs": result.get("cancelled_runs", 0),
                },
            )
        return result

    # ------------------------------------------------------------------
    # Workspaces
    # ------------------------------------------------------------------

    def create_team_workspace(self, ctx: TenantContext, *, name: str) -> Workspace:
        require_org_admin(ctx, action="workspace.create_team")
        ws = Workspace(
            workspace_id=f"ws_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            name=name.strip(),
            kind=WorkspaceKind.TEAM,
            owner_principal_id=ctx.principal_id,
        )
        created = self._workspaces.create_workspace(ctx, ws)
        audit(self._audits, ctx, "workspace.create", "workspace", created.workspace_id)
        return created

    def list_workspaces(self, ctx: TenantContext) -> list[Workspace]:
        return self._workspaces.list_workspaces(ctx)

    def get_workspace(self, ctx: TenantContext, workspace_id: str, *, write: bool = False) -> Workspace:
        ws = self._workspaces.get_workspace(ctx, workspace_id)
        if ws is None:
            raise ResourceNotFoundError(f"Workspace '{workspace_id}' not found")
        authorize_workspace_access(ctx, ws, write=write)
        return ws

    # ------------------------------------------------------------------
    # Projects & Project RBAC (Independent of Org Rank)
    # ------------------------------------------------------------------

    def can_create_project(self, ctx: TenantContext) -> bool:
        return AuthorizationResolver.has_org_permission(
            ctx, OrgPermission.CREATE_PROJECT, org_policy=self._get_org_policy(ctx),
        )

    def create_project(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str,
        name: str,
        description: str = "",
        group_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> Project:
        ws = self.get_workspace(ctx, workspace_id)
        # Ordinary org members CAN create projects if organization policy allows it;
        # personal workspace stays strictly private to its owner.
        if ws.kind is WorkspaceKind.PERSONAL and ws.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Cannot create a project inside another user's personal workspace")
        org_policy = self._get_org_policy(ctx)
        AuthorizationResolver.require_org_permission(ctx, OrgPermission.CREATE_PROJECT, org_policy=org_policy)

        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Project name cannot be empty")
        project = Project(
            project_id=f"prj_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            workspace_id=ws.workspace_id,
            name=clean_name,
            description=description.strip(),
        )
        creator_member = ProjectMember(
            project_id=project.project_id,
            tenant_id=ctx.tenant_id,
            principal_id=ctx.principal_id,
            role=ProjectRole.PROJECT_OWNER,
        )
        if group_id is not None or idempotency_key is not None:
            key = (idempotency_key or "").strip()
            if not group_id or not key:
                raise ValueError("Group project creation requires a group and idempotency key")
            payload = json.dumps([project.name, project.description]).encode()
            created, inserted = self._projects.create_project_once(
                ctx, project, creator_member, group_id=group_id, key_digest=hashlib.sha256(key.encode()).hexdigest(),
                creation_fingerprint=hashlib.sha256(payload).hexdigest(),
            )
            if not inserted:
                return created
        else:
            created = self._projects.create_project(ctx, project, creator_member)
        audit(self._audits, ctx, "project.create", "project", created.project_id)
        return created

    def list_projects(
        self, ctx: TenantContext, *, workspace_id: str | None = None, include_archived: bool = False,
    ) -> list[MemberProject]:
        """Business access requires explicit membership even for organization owners."""
        if workspace_id is not None:
            self.get_workspace(ctx, workspace_id)
        return self._projects.list_member_projects(ctx, workspace_id=workspace_id, include_archived=include_archived)

    def list_governance_project_directory(
        self, ctx: TenantContext, *, include_archived: bool = True,
    ) -> list[dict[str, Any]]:
        AuthorizationResolver.require_org_permission(ctx, OrgPermission.GOVERN_PROJECTS)
        return self._projects.project_directory(ctx, include_archived=include_archived)

    def get_project_member(self, ctx: TenantContext, project_id: str, principal_id: str | None = None) -> ProjectMember | None:
        return self._projects.get_project_member(ctx, project_id, principal_id or ctx.principal_id)

    def update_project(
        self,
        ctx: TenantContext,
        project_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        archived: bool | None = None,
        expected_updated_at: datetime | None = None,
    ) -> Project:
        project = self.require_project_access(ctx, project_id, minimum_role=ProjectRole.PROJECT_ADMIN)
        if expected_updated_at is not None:
            if archived is not None or (name is None and description is None) or expected_updated_at.tzinfo is None:
                raise ValueError("A versioned update requires project metadata and an aware timestamp")
            if project.archived or project.updated_at != expected_updated_at:
                raise ResourceConflictError("Project changed")
        clean_name = name.strip() if name is not None else None
        if clean_name is not None and not clean_name:
            raise ValueError("Project name cannot be empty")
        updated = self._projects.update_project(
            ctx,
            project_id,
            name=clean_name,
            description=description.strip() if description is not None else None,
            archived=archived,
            expected_updated_at=expected_updated_at,
        )
        if updated is None and expected_updated_at is not None:
            raise ResourceConflictError("Project changed")
        if updated is None:
            raise ResourceNotFoundError(f"Project '{project_id}' not found")
        audit(
            self._audits, ctx, "project.archive" if archived is True else "project.update", "project", project_id,
            metadata={"archived": archived} if archived is not None else {},
        )
        return updated

    def delete_project(self, ctx: TenantContext, project_id: str) -> bool:
        """Permanently delete a project (strictly requires project_owner; distinct from archive)."""
        project = self._projects.get_project(ctx, project_id)
        if project is None:
            return False
        member = self._projects.get_project_member(ctx, project_id, ctx.principal_id)
        AuthorizationResolver.require_project_permission(
            ctx,
            project_tenant_id=project.tenant_id,
            membership=member,
            permission=ProjectPermission.DELETE_PROJECT,
        )
        deleted = bool(self._projects.delete_project(ctx, project_id))
        if deleted:
            audit(self._audits, ctx, "project.delete", "project", project_id)
        return deleted

    def governance_archive_project(self, ctx: TenantContext, project_id: str, *, archived: bool = True) -> Project:
        """Org governance action: emergency archive/unarchive without accessing project business content."""
        AuthorizationResolver.require_org_permission(ctx, OrgPermission.GOVERN_PROJECTS)
        updated = self._projects.update_project(ctx, project_id, archived=archived)
        if updated is None:
            raise ResourceNotFoundError(f"Project '{project_id}' not found")
        audit(
            self._audits, ctx, "project.governance_archive" if archived else "project.governance_unarchive", "project", project_id,
            metadata={"archived": archived},
        )
        return updated

    def governance_reassign_project_owner(
        self,
        ctx: TenantContext,
        *,
        project_id: str,
        new_owner_principal_id: str,
    ) -> ProjectMember:
        AuthorizationResolver.require_org_permission(ctx, OrgPermission.GOVERN_PROJECTS)
        assigned = self._projects.governance_reassign_project_owner(ctx, project_id, new_owner_principal_id)
        audit(
            self._audits, ctx, "project.governance_reassign_owner", "project", project_id,
            metadata={"new_owner_principal_id": new_owner_principal_id},
        )
        return assigned

    def list_project_members(self, ctx: TenantContext, project_id: str) -> list[ProjectMember]:
        self.require_project_access(ctx, project_id, minimum_role=ProjectRole.VIEWER)
        return self._projects.list_project_members(ctx, project_id)

    def update_project_member_role(
        self,
        ctx: TenantContext,
        *,
        project_id: str,
        target_principal_id: str,
        role: ProjectRole,
    ) -> ProjectMember:
        return self._save_member(ctx, project_id, target_principal_id, role, update_only=True)

    def transfer_project_ownership(
        self,
        ctx: TenantContext,
        *,
        project_id: str,
        target_principal_id: str,
        keep_former_as_admin: bool = True,
    ) -> tuple[ProjectMember, ProjectMember]:
        new_owner, former = self._projects.transfer_project_ownership(
            ctx, project_id, to_principal_id=target_principal_id, keep_former_as_admin=keep_former_as_admin,
        )
        audit(
            self._audits, ctx, "project.transfer_ownership", "project", project_id,
            metadata={
                "from_principal_id": ctx.principal_id,
                "to_principal_id": target_principal_id,
                "keep_former_as_admin": keep_former_as_admin,
            },
        )
        return new_owner, former

    def remove_project_member(
        self,
        ctx: TenantContext,
        *,
        project_id: str,
        target_principal_id: str,
    ) -> bool:
        removed = self._projects.remove_project_member(ctx, project_id, target_principal_id)
        if removed:
            audit(
                self._audits, ctx, "project.remove_member", "project", project_id,
                metadata={"target_principal_id": target_principal_id},
            )
        return removed

    def require_project_access(
        self,
        ctx: TenantContext,
        project_id: str,
        *,
        minimum_role: ProjectRole = ProjectRole.VIEWER,
        allow_org_governance: bool = False,
    ) -> Project:
        project = self._projects.get_project(ctx, project_id)
        if project is None:
            raise ResourceNotFoundError(f"Project '{project_id}' not found")
        member = self._projects.get_project_member(ctx, project.project_id, ctx.principal_id)
        authorize_project_action(
            ctx,
            project_tenant_id=project.tenant_id,
            membership=member,
            minimum_role=minimum_role,
            allow_org_governance=allow_org_governance,
        )
        return project

    def get_project(self, ctx: TenantContext, project_id: str) -> Project:
        return self.require_project_access(ctx, project_id, minimum_role=ProjectRole.VIEWER)

    def add_project_member(
        self,
        ctx: TenantContext,
        *,
        project_id: str,
        target_principal_id: str,
        role: ProjectRole,
    ) -> ProjectMember:
        return self._save_member(ctx, project_id, target_principal_id, role, update_only=False)

    def _save_member(
        self, ctx: TenantContext, project_id: str, target_id: str, role: ProjectRole, *, update_only: bool,
    ) -> ProjectMember:
        member = ProjectMember(project_id, ctx.tenant_id, target_id, role)
        saved, previous = self._projects.save_project_member(ctx, member, update_only=update_only)
        metadata = {"target_principal_id": target_id, "role": role.value}
        if previous is not None:
            metadata["previous_role"] = previous.value
        audit(
            self._audits, ctx, "project.update_member_role" if update_only else "project.add_member", "project", project_id,
            metadata=metadata,
        )
        return saved

    def list_audit_events(self, ctx: TenantContext, *, limit: int = 100) -> list[AuditEvent]:
        require_org_admin(ctx, action="audit.list")
        return self._audits.list_events(ctx, limit=limit)
