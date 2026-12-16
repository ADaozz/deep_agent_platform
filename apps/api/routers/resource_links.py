"""Explicit cross-project grants."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, TenantCtxDep
from packages.platform_core.domain.scope import (
    ResourceAction,
    ResourceType,
    serialize_resource_link,
)

router = APIRouter()


class CreateResourceLinkRequest(BaseModel):
    resource_type: ResourceType
    resource_id: str = Field(min_length=1)
    target_project_id: str = Field(min_length=1)
    granted_actions: list[ResourceAction] = Field(default_factory=list)
    pinned_version: str | None = None


class UpdateResourceLinkRequest(BaseModel):
    granted_actions: list[ResourceAction] | None = None
    pinned_version: str | None = None


@router.get("/resource-links")
def list_resource_links(
    ctx: TenantCtxDep,
    container: ContainerDep,
    resource_type: ResourceType | None = None,
    resource_id: str | None = None,
    target_project_id: str | None = None,
) -> list[dict[str, object]]:
    links = container.resource_link_service.list_links(
        ctx,
        resource_type=resource_type,
        resource_id=resource_id,
        target_project_id=target_project_id,
    )
    return [serialize_resource_link(lk) for lk in links]


@router.post("/resource-links", status_code=201)
def create_resource_link(
    body: CreateResourceLinkRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    saved = container.resource_link_service.create_or_update_link(ctx, **body.model_dump())
    return serialize_resource_link(saved)


@router.patch("/resource-links/{link_id}")
def update_resource_link(
    link_id: str,
    body: UpdateResourceLinkRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    saved = container.resource_link_service.update_link(
        ctx, link_id, **body.model_dump(), update_pinned_version="pinned_version" in body.model_fields_set,
    )
    return serialize_resource_link(saved)


@router.delete("/resource-links/{link_id}", status_code=204)
def revoke_resource_link(
    link_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> Response:
    link = None
    try:
        link = container.resource_link_service.get_link(ctx, link_id)
    except Exception:  # noqa: BLE001 - missing/unauthorized link handled by revoke_link below
        link = None
    if not container.resource_link_service.revoke_link(ctx, link_id):
        raise HTTPException(status_code=404, detail="Resource link not found")
    if link is not None and link.resource_type is ResourceType.KNOWLEDGE_SPACE:
        container.memory_service.propagate_revocation(
            ctx, resource_type="knowledge_space", resource_id=link.resource_id
        )
    return Response(status_code=204)
