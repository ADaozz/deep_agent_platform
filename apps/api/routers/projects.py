"""Project directory, members and attached files."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, TenantCtxDep
from apps.api.views import public_fields
from packages.platform_core.domain.tenancy import ProjectRole

router = APIRouter()


class CreateProjectRequest(BaseModel):
    workspace_id: str = Field(min_length=1)
    name: str = Field(min_length=1, max_length=120)
    description: str = ""


class UpdateProjectRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    archived: bool | None = None


class AddProjectMemberRequest(BaseModel):
    principal_id: str = Field(min_length=1)
    role: ProjectRole = ProjectRole.VIEWER


class UpdateProjectMemberRoleRequest(BaseModel):
    role: ProjectRole


@router.post("/projects", status_code=201)
def create_project(
    body: CreateProjectRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, str]:
    prj = container.tenancy_service.create_project(ctx, **body.model_dump())
    return public_fields(prj, "project_id tenant_id workspace_id name")


@router.get("/projects")
def list_projects(
    ctx: TenantCtxDep,
    container: ContainerDep,
    workspace_id: str | None = None,
    include_archived: bool = False,
) -> list[dict[str, object]]:
    return [
        public_fields(
            p,
            "project_id tenant_id workspace_id name description archived pending_owner_reassignment "
            "my_role",
        )
        for p in container.tenancy_service.list_projects(
            ctx, workspace_id=workspace_id, include_archived=include_archived
        )
    ]


@router.get("/projects/{project_id}")
def get_project(
    project_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    p = container.tenancy_service.get_project(ctx, project_id)
    pm = container.tenancy_service.get_project_member(ctx, project_id, ctx.principal_id)
    return public_fields(
        p, "project_id tenant_id workspace_id name description archived pending_owner_reassignment",
        my_role=pm.role.value if pm else None,
    )


@router.patch("/projects/{project_id}")
def update_project(
    project_id: str,
    body: UpdateProjectRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    p = container.tenancy_service.update_project(ctx, project_id, **body.model_dump())
    return public_fields(p, "project_id tenant_id workspace_id name description archived pending_owner_reassignment")


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(
    project_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> Response:
    # Revoke all project-scoped memories & archives for every member BEFORE deleting the project
    # so ON DELETE SET NULL on project_id can never promote project archives into global recall.
    members = container.tenancy_service.list_project_members(ctx, project_id)
    deleted = container.tenancy_service.delete_project(ctx, project_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Project not found")
    seen_pids: set[str] = set()
    for m in members:
        if m.principal_id in seen_pids:
            continue
        seen_pids.add(m.principal_id)
        container.memory_service.propagate_member_revocation(
            ctx, target_principal_id=m.principal_id, project_id=project_id
        )
    if ctx.principal_id not in seen_pids:
        container.memory_service.propagate_revocation(ctx, resource_type="project", resource_id=project_id)
    return Response(status_code=204)


@router.get("/projects/{project_id}/members")
def list_project_members(
    project_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> list[dict[str, str]]:
    return [
        {"project_id": m.project_id, "principal_id": m.principal_id, "role": m.role.value,
         "display_name": m.display_name, "email": m.email}
        for m in container.tenancy_service.list_project_members(ctx, project_id)
    ]


@router.post("/projects/{project_id}/members", status_code=201)
def add_project_member(
    project_id: str,
    body: AddProjectMemberRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, str]:
    member = container.tenancy_service.add_project_member(
        ctx, project_id=project_id, target_principal_id=body.principal_id, role=body.role
    )
    return public_fields(member, "project_id principal_id role")


@router.patch("/projects/{project_id}/members/{principal_id}")
def update_project_member_role(
    project_id: str,
    principal_id: str,
    body: UpdateProjectMemberRoleRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, str]:
    updated = container.tenancy_service.update_project_member_role(
        ctx, project_id=project_id, target_principal_id=principal_id, role=body.role
    )
    return public_fields(updated, "project_id principal_id role")


@router.delete("/projects/{project_id}/members/{principal_id}", status_code=204)
def remove_project_member(
    project_id: str,
    principal_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> Response:
    removed = container.tenancy_service.remove_project_member(
        ctx, project_id=project_id, target_principal_id=principal_id
    )
    if not removed:
        raise HTTPException(status_code=404, detail="Project member not found")
    container.memory_service.propagate_member_revocation(
        ctx, target_principal_id=principal_id, project_id=project_id
    )
    return Response(status_code=204)


@router.get("/projects/{project_id}/files")
def list_project_files(
    project_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> list[dict[str, object]]:
    return [
        public_fields(item, "file_id workspace_id filename content_type size_bytes source created_at")
        for item in container.file_service.list_project_files(ctx, project_id)
    ]


def _set_file(ctx: TenantCtxDep, container: ContainerDep, project_id: str, file_id: str, *, attach: bool) -> Response:
    if container.file_service.set_project_file(ctx, project_id, file_id, attach=attach):
        container.memory_service.propagate_revocation(ctx, resource_type="file", resource_id=file_id)
    return Response(status_code=204)


@router.put("/projects/{project_id}/files/{file_id}", status_code=204)
def attach_project_file(project_id: str, file_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    return _set_file(ctx, container, project_id, file_id, attach=True)


@router.delete("/projects/{project_id}/files/{file_id}", status_code=204)
def detach_project_file(project_id: str, file_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    return _set_file(ctx, container, project_id, file_id, attach=False)
