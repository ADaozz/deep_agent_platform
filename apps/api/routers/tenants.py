"""Membership and workspace operations."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from apps.api.dependencies import ContainerDep, PrincipalDep, TenantCtxDep
from apps.api.views import public_fields
from packages.platform_core.domain.tenancy import TenantRole

router = APIRouter()


class CreateTenantRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(min_length=2, max_length=64)


class AddMemberRequest(BaseModel):
    principal_id: str | None = Field(default=None, min_length=1)
    email: str | None = Field(default=None, min_length=3, max_length=254)
    role: TenantRole = TenantRole.MEMBER


class UpdateMemberRoleRequest(BaseModel):
    role: TenantRole


class CreateWorkspaceRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)


@router.post("/tenants", status_code=201)
def create_tenant(
    body: CreateTenantRequest,
    principal: PrincipalDep,
    container: ContainerDep,
) -> dict[str, object]:
    tenant, _ctx, personal_ws = container.tenancy_service.create_tenant(principal, **body.model_dump())
    return public_fields(tenant, "tenant_id slug name", personal_workspace_id=personal_ws.workspace_id)


@router.post("/tenants/members", status_code=201)
def add_member(
    body: AddMemberRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    target_pid = (body.principal_id or "").strip()
    if not target_pid and not body.email:
        raise HTTPException(status_code=400, detail="Provide principal_id or email")
    membership, personal_ws = container.tenancy_service.add_member(
        ctx, target_principal_id=target_pid, email=body.email or "", role=body.role,
    )
    return public_fields(membership, "tenant_id principal_id role", personal_workspace_id=personal_ws.workspace_id)


@router.get("/tenants/members")
def list_members(ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, str]]:
    return [
        {"tenant_id": m.tenant_id, "principal_id": m.principal_id, "role": m.role.value,
         "display_name": m.display_name, "email": m.email}
        for m in container.tenancy_service.list_members(ctx)
    ]


@router.patch("/tenants/members/{principal_id}")
def update_member_role(
    principal_id: str,
    body: UpdateMemberRoleRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, str]:
    updated = container.tenancy_service.update_member_role(
        ctx, target_principal_id=principal_id, role=body.role
    )
    return public_fields(updated, "tenant_id principal_id role")


@router.delete("/tenants/current", status_code=204)
def delete_current_tenant(ctx: TenantCtxDep, container: ContainerDep) -> Response:
    deleted = container.tenancy_service.delete_tenant(ctx)
    if not deleted:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return Response(status_code=204)


@router.delete("/tenants/members/{principal_id}", status_code=204)
def remove_member(
    principal_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
    reassign_projects_to: str | None = None,
) -> Response:
    result = container.tenancy_service.remove_member(
        ctx,
        target_principal_id=principal_id,
        reassign_projects_to=reassign_projects_to,
    )
    if not result.get("removed"):
        raise HTTPException(status_code=404, detail="Member not found")
    container.memory_service.propagate_member_revocation(ctx, target_principal_id=principal_id)
    return Response(status_code=204)


@router.get("/workspaces")
def list_workspaces(ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, str]]:
    return [
        public_fields(w, "workspace_id tenant_id name kind owner_principal_id")
        for w in container.tenancy_service.list_workspaces(ctx)
    ]


@router.post("/workspaces", status_code=201)
def create_team_workspace(
    body: CreateWorkspaceRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, str]:
    ws = container.tenancy_service.create_team_workspace(ctx, name=body.name)
    return public_fields(ws, "workspace_id tenant_id name kind owner_principal_id")


@router.put("/workspaces/{workspace_id}/files/{relative_path:path}", status_code=201)
async def upload_workspace_file(
    workspace_id: str,
    relative_path: str,
    request: Request,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    data = await request.body()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file payload")
    content_type = request.headers.get("content-type", "application/octet-stream")
    key = await run_in_threadpool(
        container.storage_service.upload_file, ctx,
        workspace_id=workspace_id,
        relative_path=relative_path,
        data=data,
        content_type=content_type,
    )
    return {"object_key": key, "size": len(data)}


@router.get("/workspaces/{workspace_id}/files/{relative_path:path}")
def download_workspace_file(
    workspace_id: str,
    relative_path: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> Response:
    data = container.storage_service.download_file(ctx, workspace_id=workspace_id, relative_path=relative_path)
    return Response(content=data, media_type="application/octet-stream")
