"""Multi-tenant organization, workspace, and project orchestration service (Scoped RBAC)."""

from __future__ import annotations

import re
import uuid
from typing import Any

from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.identity import AuthorizationError, Principal, ResourceNotFoundError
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

    def _audit(
        self,
        ctx: TenantContext,
        *,
        action: str,
        resource_type: str,
        resource_id: str,
        outcome: AuditOutcome = AuditOutcome.ALLOW,
        metadata: dict[str, object] | None = None,
    ) -> None:
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                outcome=outcome,
                metadata=metadata or {},
            ),
        )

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
        personal_ws = Workspace(
            workspace_id=f"ws_{uuid.uuid4().hex[:20]}",
            tenant_id=tenant.tenant_id,
            name="Personal Workspace",
            kind=WorkspaceKind.PERSONAL,
            owner_principal_id=creator.principal_id,
        )
        created = self._tenants.create_tenant_with_admin(tenant, membership, personal_ws)
        ctx = TenantContext(
            tenant_id=created.tenant_id,
            principal_id=creator.principal_id,
            role=TenantRole.ORG_OWNER,
        )
        self._audit(
            ctx,
            action="tenant.create",
            resource_type="tenant",
            resource_id=created.tenant_id,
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
        self._audit(ctx, action="tenant.delete", resource_type="tenant", resource_id=ctx.tenant_id)
        return bool(self._tenants.delete_tenant(ctx))  # type: ignore[attr-defined]

    def add_member(
        self,
        ctx: TenantContext,
        *,
        target_principal_id: str,
        role: TenantRole = TenantRole.MEMBER,
    ) -> tuple[Membership, Workspace]:
        AuthorizationResolver.require_org_permission(ctx, OrgPermission.MANAGE_MEMBERS)
        existing_members = self._tenants.list_members(ctx)
        existing = next((m for m in existing_members if m.principal_id == target_principal_id), None)
        if not AuthorizationResolver.can_assign_org_role(
            ctx,
            target_current_role=existing.role if existing else None,
            desired_role=role,
        ):
            raise AuthorizationError(
                f"Role '{ctx.role.value}' is not authorized to assign organization role '{role.value}'"
            )
        membership = Membership(
            tenant_id=ctx.tenant_id,
            principal_id=target_principal_id,
            role=role,
        )
        personal_ws = Workspace(
            workspace_id=f"ws_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            name="Personal Workspace",
            kind=WorkspaceKind.PERSONAL,
            owner_principal_id=target_principal_id,
        )
        created = self._tenants.add_membership(ctx, membership, personal_ws)
        self._audit(
            ctx,
            action="membership.add",
            resource_type="membership",
            resource_id=f"{ctx.tenant_id}:{target_principal_id}",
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
        existing_members = self._tenants.list_members(ctx)
        existing = next((m for m in existing_members if m.principal_id == target_principal_id), None)
        if existing is None:
            raise ResourceNotFoundError(f"Principal '{target_principal_id}' is not a member of this organization")
        if not AuthorizationResolver.can_assign_org_role(
            ctx,
            target_current_role=existing.role,
            desired_role=role,
        ):
            raise AuthorizationError(
                f"Role '{ctx.role.value}' cannot change '{existing.role.value}' to '{role.value}'"
            )
        updated = self._tenants.update_membership_role(ctx, target_principal_id, role)  # type: ignore[attr-defined]
        self._audit(
            ctx,
            action="membership.update_role",
            resource_type="membership",
            resource_id=f"{ctx.tenant_id}:{target_principal_id}",
            metadata={"previous_role": existing.role.value, "role": role.value},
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
        try:
            new_owner, former = self._tenants.transfer_org_ownership(  # type: ignore[attr-defined]
                ctx,
                from_principal_id=ctx.principal_id,
                to_principal_id=target_principal_id,
                keep_former_as_admin=keep_former_as_admin,
            )
        except LookupError as exc:
            raise ResourceNotFoundError(str(exc)) from exc
        self._audit(
            ctx,
            action="tenant.transfer_ownership",
            resource_type="tenant",
            resource_id=ctx.tenant_id,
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
        # Self-leave is permitted (subject to last-owner guard); removing others requires MANAGE_MEMBERS + hierarchy check
        members = self._tenants.list_members(ctx)
        target = next((m for m in members if m.principal_id == target_principal_id), None)
        if target is None:
            return {"removed": False}

        if target_principal_id != ctx.principal_id:
            AuthorizationResolver.require_org_permission(ctx, OrgPermission.MANAGE_MEMBERS)
            if target.role in {TenantRole.ORG_OWNER, TenantRole.ORG_ADMIN} and ctx.role is not TenantRole.ORG_OWNER:
                raise AuthorizationError("Only an organization owner can remove an organization admin or owner")

        owners = [m for m in members if m.role is TenantRole.ORG_OWNER]
        if target.role is TenantRole.ORG_OWNER and len(owners) <= 1:
            raise ValueError("Cannot remove the last organization owner; transfer ownership first")

        raw = self._tenants.remove_membership(  # type: ignore[attr-defined]
            ctx,
            target_principal_id,
            reassign_projects_to=reassign_projects_to,
        )
        result = raw if isinstance(raw, dict) else {"removed": bool(raw)}
        if result.get("removed"):
            self._audit(
                ctx,
                action="membership.remove",
                resource_type="membership",
                resource_id=f"{ctx.tenant_id}:{target_principal_id}",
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
        self._audit(ctx, action="workspace.create", resource_type="workspace", resource_id=created.workspace_id)
        return created

    def list_workspaces(self, ctx: TenantContext) -> list[Workspace]:
        return self._workspaces.list_workspaces(ctx)

    def get_workspace(self, ctx: TenantContext, workspace_id: str) -> Workspace:
        ws = self._workspaces.get_workspace(ctx, workspace_id)
        if ws is None:
            raise ResourceNotFoundError(f"Workspace '{workspace_id}' not found")
        authorize_workspace_access(ctx, ws, write=False)
        return ws

    # ------------------------------------------------------------------
    # Projects & Project RBAC (Independent of Org Rank)
    # ------------------------------------------------------------------

    def create_project(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str,
        name: str,
        description: str = "",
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
        created = self._projects.create_project(ctx, project, creator_member)
        self._audit(ctx, action="project.create", resource_type="project", resource_id=created.project_id)
        return created

    def list_projects(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        include_archived: bool = False,
    ) -> list[Project]:
        """Return ONLY projects where caller holds an explicit ProjectMember role (org rank != project access)."""
        if workspace_id is not None:
            self.get_workspace(ctx, workspace_id)
        all_projects = self._projects.list_projects(
            ctx, workspace_id=workspace_id, include_archived=include_archived
        )  # type: ignore[call-arg]
        if hasattr(self._projects, "list_project_memberships_for_principal"):
            member_ids = {
                m.project_id
                for m in self._projects.list_project_memberships_for_principal(ctx, ctx.principal_id)  # type: ignore[attr-defined]
            }
            return [proj for proj in all_projects if proj.project_id in member_ids]
        visible: list[Project] = []
        for proj in all_projects:
            if self._projects.get_project_member(ctx, proj.project_id, ctx.principal_id) is not None:
                visible.append(proj)
        return visible

    def list_governance_project_directory(
        self,
        ctx: TenantContext,
        *,
        include_archived: bool = True,
    ) -> list[dict[str, Any]]:
        """Enterprise governance metadata directory for org_owner/org_admin (no implicit business content access)."""
        AuthorizationResolver.require_org_permission(ctx, OrgPermission.GOVERN_PROJECTS)
        all_projects = self._projects.list_projects(ctx, workspace_id=None, include_archived=include_archived)  # type: ignore[call-arg]
        directory: list[dict[str, Any]] = []
        for proj in all_projects:
            members = (
                self._projects.list_project_members(ctx, proj.project_id)  # type: ignore[attr-defined]
                if hasattr(self._projects, "list_project_members")
                else []
            )
            my_membership = next((m for m in members if m.principal_id == ctx.principal_id), None)
            owner_ids = [m.principal_id for m in members if m.role is ProjectRole.PROJECT_OWNER]
            directory.append(
                {
                    "project_id": proj.project_id,
                    "tenant_id": proj.tenant_id,
                    "workspace_id": proj.workspace_id,
                    "name": proj.name,
                    "description": proj.description,
                    "archived": proj.archived,
                    "pending_owner_reassignment": proj.pending_owner_reassignment,
                    "member_count": len(members),
                    "owner_count": len(owner_ids),
                    "owner_principal_ids": owner_ids,
                    "my_project_role": my_membership.role.value if my_membership else None,
                    "created_at": proj.created_at.isoformat(),
                }
            )
        return directory

    def get_my_project_memberships(self, ctx: TenantContext) -> dict[str, ProjectMember]:
        if hasattr(self._projects, "list_project_memberships_for_principal"):
            rows = self._projects.list_project_memberships_for_principal(ctx, ctx.principal_id)  # type: ignore[attr-defined]
            return {m.project_id: m for m in rows}
        out: dict[str, ProjectMember] = {}
        for proj in self._projects.list_projects(ctx):
            m = self._projects.get_project_member(ctx, proj.project_id, ctx.principal_id)
            if m is not None:
                out[proj.project_id] = m
        return out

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
    ) -> Project:
        self.require_project_access(ctx, project_id, minimum_role=ProjectRole.PROJECT_ADMIN)
        clean_name = name.strip() if name is not None else None
        if clean_name is not None and not clean_name:
            raise ValueError("Project name cannot be empty")
        updated = self._projects.update_project(  # type: ignore[attr-defined]
            ctx,
            project_id,
            name=clean_name,
            description=description.strip() if description is not None else None,
            archived=archived,
        )
        if updated is None:
            raise ResourceNotFoundError(f"Project '{project_id}' not found")
        self._audit(
            ctx,
            action="project.archive" if archived is True else "project.update",
            resource_type="project",
            resource_id=project_id,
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
        deleted = bool(self._projects.delete_project(ctx, project_id))  # type: ignore[attr-defined]
        if deleted:
            self._audit(ctx, action="project.delete", resource_type="project", resource_id=project_id)
        return deleted

    def governance_archive_project(self, ctx: TenantContext, project_id: str, *, archived: bool = True) -> Project:
        """Org governance action: emergency archive/unarchive without accessing project business content."""
        AuthorizationResolver.require_org_permission(ctx, OrgPermission.GOVERN_PROJECTS)
        updated = self._projects.update_project(ctx, project_id, archived=archived)  # type: ignore[attr-defined]
        if updated is None:
            raise ResourceNotFoundError(f"Project '{project_id}' not found")
        self._audit(
            ctx,
            action="project.governance_archive" if archived else "project.governance_unarchive",
            resource_type="project",
            resource_id=project_id,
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
        """Org governance handover: assign a new project_owner when original owner departed or pending handover."""
        AuthorizationResolver.require_org_permission(ctx, OrgPermission.GOVERN_PROJECTS)
        project = self._projects.get_project(ctx, project_id)
        if project is None:
            raise ResourceNotFoundError(f"Project '{project_id}' not found")
        org_members = self._tenants.list_members(ctx)
        if not any(m.principal_id == new_owner_principal_id for m in org_members):
            raise ValueError(f"Principal '{new_owner_principal_id}' is not a member of this organization")
        assigned = self._projects.governance_reassign_project_owner(  # type: ignore[attr-defined]
            ctx, project_id, new_owner_principal_id
        )
        self._audit(
            ctx,
            action="project.governance_reassign_owner",
            resource_type="project",
            resource_id=project_id,
            metadata={"new_owner_principal_id": new_owner_principal_id},
        )
        return assigned

    def list_project_members(self, ctx: TenantContext, project_id: str) -> list[ProjectMember]:
        self.require_project_access(ctx, project_id, minimum_role=ProjectRole.VIEWER)
        return self._projects.list_project_members(ctx, project_id)  # type: ignore[attr-defined]

    def update_project_member_role(
        self,
        ctx: TenantContext,
        *,
        project_id: str,
        target_principal_id: str,
        role: ProjectRole,
    ) -> ProjectMember:
        project = self._projects.get_project(ctx, project_id)
        if project is None:
            raise ResourceNotFoundError(f"Project '{project_id}' not found")
        caller = self._projects.get_project_member(ctx, project_id, ctx.principal_id)
        AuthorizationResolver.require_project_permission(
            ctx,
            project_tenant_id=project.tenant_id,
            membership=caller,
            permission=ProjectPermission.MANAGE_MEMBERS,
        )
        target = self._projects.get_project_member(ctx, project_id, target_principal_id)
        if target is None:
            raise ResourceNotFoundError(f"Principal '{target_principal_id}' is not a member of project '{project_id}'")
        if not AuthorizationResolver.can_assign_project_role(
            caller,
            target_current_role=target.role,
            desired_role=role,
        ):
            raise AuthorizationError(
                f"Project role '{caller.role.value if caller else 'none'}' cannot change '{target.role.value}' to '{role.value}'"
            )
        updated = self._projects.update_project_member_role(ctx, project_id, target_principal_id, role)  # type: ignore[attr-defined]
        self._audit(
            ctx,
            action="project.update_member_role",
            resource_type="project",
            resource_id=project_id,
            metadata={
                "target_principal_id": target_principal_id,
                "previous_role": target.role.value,
                "role": role.value,
            },
        )
        return updated

    def transfer_project_ownership(
        self,
        ctx: TenantContext,
        *,
        project_id: str,
        target_principal_id: str,
        keep_former_as_admin: bool = True,
    ) -> tuple[ProjectMember, ProjectMember]:
        project = self._projects.get_project(ctx, project_id)
        if project is None:
            raise ResourceNotFoundError(f"Project '{project_id}' not found")
        caller = self._projects.get_project_member(ctx, project_id, ctx.principal_id)
        AuthorizationResolver.require_project_permission(
            ctx,
            project_tenant_id=project.tenant_id,
            membership=caller,
            permission=ProjectPermission.TRANSFER_OWNERSHIP,
        )
        if target_principal_id == ctx.principal_id:
            raise ValueError("Cannot transfer project ownership to yourself")
        org_members = self._tenants.list_members(ctx)
        if not any(m.principal_id == target_principal_id for m in org_members):
            raise ValueError(f"Target '{target_principal_id}' is not a member of this organization")
        new_owner, former = self._projects.transfer_project_ownership(  # type: ignore[attr-defined]
            ctx,
            project_id,
            from_principal_id=ctx.principal_id,
            to_principal_id=target_principal_id,
            keep_former_as_admin=keep_former_as_admin,
        )
        self._audit(
            ctx,
            action="project.transfer_ownership",
            resource_type="project",
            resource_id=project_id,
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
        project = self._projects.get_project(ctx, project_id)
        if project is None:
            raise ResourceNotFoundError(f"Project '{project_id}' not found")
        caller = self._projects.get_project_member(ctx, project_id, ctx.principal_id)
        target = self._projects.get_project_member(ctx, project_id, target_principal_id)
        if target is None:
            return False
        if target_principal_id != ctx.principal_id:
            AuthorizationResolver.require_project_permission(
                ctx,
                project_tenant_id=project.tenant_id,
                membership=caller,
                permission=ProjectPermission.MANAGE_MEMBERS,
            )
            if target.role is ProjectRole.PROJECT_OWNER and (caller is None or caller.role is not ProjectRole.PROJECT_OWNER):
                raise AuthorizationError("Only a project owner can remove another project owner")
        elif caller is None:
            raise AuthorizationError("Principal is not a member of this project")

        removed = self._projects.remove_project_member(ctx, project_id, target_principal_id)  # type: ignore[attr-defined]
        if removed:
            self._audit(
                ctx,
                action="project.remove_member",
                resource_type="project",
                resource_id=project_id,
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
        project = self._projects.get_project(ctx, project_id)
        if project is None:
            raise ResourceNotFoundError(f"Project '{project_id}' not found")
        caller_member = self._projects.get_project_member(ctx, project.project_id, ctx.principal_id)
        AuthorizationResolver.require_project_permission(
            ctx,
            project_tenant_id=project.tenant_id,
            membership=caller_member,
            permission=ProjectPermission.MANAGE_MEMBERS,
        )
        existing_target = self._projects.get_project_member(ctx, project.project_id, target_principal_id)
        if not AuthorizationResolver.can_assign_project_role(
            caller_member,
            target_current_role=existing_target.role if existing_target else None,
            desired_role=role,
        ):
            raise AuthorizationError(
                f"Project role '{caller_member.role.value if caller_member else 'none'}' cannot assign role '{role.value}'"
            )
        org_members = self._tenants.list_members(ctx)
        if org_members and not any(m.principal_id == target_principal_id for m in org_members):
            raise ValueError(f"Principal '{target_principal_id}' must belong to this organization first")
        member = ProjectMember(
            project_id=project.project_id,
            tenant_id=ctx.tenant_id,
            principal_id=target_principal_id,
            role=role,
        )
        created = self._projects.add_project_member(ctx, member)
        self._audit(
            ctx,
            action="project.add_member",
            resource_type="project",
            resource_id=project.project_id,
            metadata={"target_principal_id": target_principal_id, "role": role.value},
        )
        return created

    def list_audit_events(self, ctx: TenantContext, *, limit: int = 100) -> list[AuditEvent]:
        require_org_admin(ctx, action="audit.list")
        return self._audits.list_events(ctx, limit=limit)
