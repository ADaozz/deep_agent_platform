"""Multi-tenant organization, workspace, and project orchestration service."""

from __future__ import annotations

import re
import uuid

from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.identity import Principal, ResourceNotFoundError
from packages.platform_core.domain.ports import (
    AuditRepository,
    ProjectRepository,
    TenantRepository,
    WorkspaceRepository,
)
from packages.platform_core.domain.rbac import (
    authorize_project_action,
    authorize_workspace_access,
    require_org_admin,
)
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
    """Coordinates tenant creation, membership management, workspaces, projects, and auditing."""

    def __init__(
        self,
        *,
        tenants: TenantRepository,
        workspaces: WorkspaceRepository,
        projects: ProjectRepository,
        audits: AuditRepository,
    ) -> None:
        self._tenants = tenants
        self._workspaces = workspaces
        self._projects = projects
        self._audits = audits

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

    def create_tenant(self, creator: Principal, *, name: str, slug: str) -> tuple[Tenant, TenantContext, Workspace]:
        clean_slug = slug.strip().lower()
        if not _SLUG_RE.match(clean_slug):
            raise ValueError(f"Invalid tenant slug: {slug!r}")
        tenant = Tenant(
            tenant_id=f"ten_{uuid.uuid4().hex[:20]}",
            slug=clean_slug,
            name=name.strip(),
        )
        membership = Membership(
            tenant_id=tenant.tenant_id,
            principal_id=creator.principal_id,
            role=TenantRole.ORG_ADMIN,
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
            role=TenantRole.ORG_ADMIN,
        )
        self._audit(ctx, action="tenant.create", resource_type="tenant", resource_id=created.tenant_id)
        return created, ctx, personal_ws

    def add_member(
        self,
        ctx: TenantContext,
        *,
        target_principal_id: str,
        role: TenantRole = TenantRole.MEMBER,
    ) -> tuple[Membership, Workspace]:
        require_org_admin(ctx, action="membership.add")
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

    def get_tenant(self, ctx: TenantContext) -> Tenant | None:
        return self._tenants.get_tenant(ctx)

    def list_members(self, ctx: TenantContext) -> list[Membership]:
        return self._tenants.list_members(ctx)

    def remove_member(self, ctx: TenantContext, *, target_principal_id: str) -> bool:
        require_org_admin(ctx, action="membership.remove")
        members = self._tenants.list_members(ctx)
        admins = [m for m in members if m.role is TenantRole.ORG_ADMIN]
        if len(admins) <= 1 and any(m.principal_id == target_principal_id for m in admins):
            raise ValueError("Cannot remove the last organization admin")
        removed = self._tenants.remove_membership(ctx, target_principal_id)  # type: ignore[attr-defined]
        if removed:
            self._audit(
                ctx,
                action="membership.remove",
                resource_type="membership",
                resource_id=f"{ctx.tenant_id}:{target_principal_id}",
            )
        return removed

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

    def create_project(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str,
        name: str,
        description: str = "",
    ) -> Project:
        ws = self.get_workspace(ctx, workspace_id)
        authorize_workspace_access(ctx, ws, write=True)
        project = Project(
            project_id=f"prj_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            workspace_id=ws.workspace_id,
            name=name.strip(),
            description=description.strip(),
        )
        creator_member = ProjectMember(
            project_id=project.project_id,
            tenant_id=ctx.tenant_id,
            principal_id=ctx.principal_id,
            role=ProjectRole.PROJECT_ADMIN,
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
        if workspace_id is not None:
            self.get_workspace(ctx, workspace_id)
        all_projects = self._projects.list_projects(ctx, workspace_id=workspace_id, include_archived=include_archived)  # type: ignore[call-arg]
        if ctx.role is TenantRole.ORG_ADMIN:
            return all_projects
        visible: list[Project] = []
        for proj in all_projects:
            if self._projects.get_project_member(ctx, proj.project_id, ctx.principal_id) is not None:
                visible.append(proj)
        return visible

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

    def list_project_members(self, ctx: TenantContext, project_id: str) -> list[ProjectMember]:
        self.require_project_access(ctx, project_id, minimum_role=ProjectRole.VIEWER)
        return self._projects.list_project_members(ctx, project_id)  # type: ignore[attr-defined]

    def remove_project_member(
        self,
        ctx: TenantContext,
        *,
        project_id: str,
        target_principal_id: str,
    ) -> bool:
        self.require_project_access(ctx, project_id, minimum_role=ProjectRole.PROJECT_ADMIN)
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
    ) -> Project:
        project = self._projects.get_project(ctx, project_id)
        if project is None:
            raise ResourceNotFoundError(f"Project '{project_id}' not found")
        ws = self.get_workspace(ctx, project.workspace_id)
        authorize_workspace_access(ctx, ws, write=False)
        member = self._projects.get_project_member(ctx, project.project_id, ctx.principal_id)
        authorize_project_action(
            ctx,
            project_tenant_id=project.tenant_id,
            membership=member,
            minimum_role=minimum_role,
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
        authorize_project_action(
            ctx,
            project_tenant_id=project.tenant_id,
            membership=caller_member,
            minimum_role=ProjectRole.PROJECT_ADMIN,
        )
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
