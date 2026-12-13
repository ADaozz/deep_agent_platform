"""Global & Project Memory management, authorized recall, and revocation API (`/api/v1/memories`)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, TenantCtxDep
from packages.contracts.runtime import MemoryPolicy
from packages.platform_core.domain.memory import MemoryItem, MemoryKind, MemoryScope

router = APIRouter(prefix="/api/v1/memories", tags=["memory"])


def _serialize_memory(item: MemoryItem) -> dict[str, Any]:
    return {
        "memory_id": item.memory_id,
        "scope": item.scope.value,
        "project_id": item.project_id,
        "kind": item.kind.value,
        "memory_key": item.memory_key,
        "content": item.content,
        "version": item.version,
        "status": item.status.value,
        "confidence": item.confidence,
        "source_conversation_id": item.source_conversation_id,
        "source_branch_id": item.source_branch_id,
        "source_run_id": item.source_run_id,
        "source_archive_id": item.source_archive_id,
        "source_file_ids": list(item.source_file_ids),
        "supersedes_memory_id": item.supersedes_memory_id,
        "expires_at": item.expires_at.isoformat() if item.expires_at else None,
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
    }


class UpsertMemoryRequest(BaseModel):
    scope: MemoryScope = MemoryScope.GLOBAL
    kind: MemoryKind = MemoryKind.FACT
    memory_key: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=4000)
    project_id: str | None = None
    source_conversation_id: str | None = None
    source_branch_id: str | None = None
    source_file_ids: list[str] = Field(default_factory=list)
    expires_at: datetime | None = None


class EditMemoryRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    kind: MemoryKind | None = None
    expires_at: datetime | None = None
    update_expires: bool = False


class SearchMemoryRequest(BaseModel):
    query: str = Field(min_length=1, max_length=512)
    branch_id: str | None = None
    project_id: str | None = None
    include_archives: bool = True
    exact: bool = False
    global_read: bool = True
    archive_recall: bool = True
    project_memory: bool = True
    limit: int = Field(default=8, ge=1, le=20)


class PropagateRevocationRequest(BaseModel):
    resource_type: str = Field(pattern="^(conversation|branch|archive|file|project)$")
    resource_id: str = Field(min_length=1, max_length=128)


@router.get("")
def list_memories(
    ctx: TenantCtxDep,
    container: ContainerDep,
    scope: MemoryScope | None = None,
    project_id: str | None = None,
    q: str = "",
    include_inactive: bool = False,
    limit: int = 100,
) -> list[dict[str, Any]]:
    items = container.memory_service.list_memories(
        ctx,
        scope=scope,
        project_id=project_id,
        query=q,
        include_inactive=include_inactive,
        limit=min(max(limit, 1), 200),
    )
    return [_serialize_memory(item) for item in items]


@router.post("", status_code=201)
def upsert_memory(
    body: UpsertMemoryRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    item, outcome = container.memory_service.upsert_memory(
        ctx,
        scope=body.scope,
        kind=body.kind,
        memory_key=body.memory_key,
        content=body.content,
        project_id=body.project_id,
        source_conversation_id=body.source_conversation_id,
        source_branch_id=body.source_branch_id,
        source_file_ids=body.source_file_ids,
        expires_at=body.expires_at,
    )
    return {**_serialize_memory(item), "outcome": outcome}


@router.patch("/{memory_id}")
def edit_memory(
    memory_id: str,
    body: EditMemoryRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    updated = container.memory_service.edit_memory(
        ctx,
        memory_id,
        content=body.content,
        kind=body.kind,
        expires_at=body.expires_at,
        update_expires=body.update_expires,
    )
    return _serialize_memory(updated)


@router.delete("/{memory_id}", status_code=204)
def delete_memory(memory_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    if not container.memory_service.delete_memory(ctx, memory_id):
        raise HTTPException(status_code=404, detail="Memory not found")
    return Response(status_code=204)


@router.post("/search")
def search_memories(
    body: SearchMemoryRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> list[dict[str, Any]]:
    policy = MemoryPolicy(
        global_read=body.global_read,
        global_write=False,
        archive_recall=body.archive_recall,
        project_memory=body.project_memory,
        base_library_search=True,
    )
    hits = container.memory_service.recall(
        ctx,
        query=body.query,
        policy=policy,
        branch_id=body.branch_id,
        project_id=body.project_id,
        include_archives=body.include_archives,
        exact=body.exact,
        limit=body.limit,
    )
    return [
        {
            "key": h.key,
            "source_type": h.source_type,
            "record_id": h.record_id,
            "scope": h.scope,
            "kind": h.kind,
            "memory_key": h.memory_key,
            "content": h.content,
            "version": h.version,
            "score": h.score,
            "conversation_id": h.conversation_id,
            "branch_id": h.branch_id,
            "project_id": h.project_id,
            "checkpoint_ref": h.checkpoint_ref,
            "updated_at": h.updated_at.isoformat(),
        }
        for h in hits
    ]


@router.get("/conversations/search")
def search_conversation_index(
    q: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
    project_id: str | None = None,
    exclude_conversation_id: str | None = None,
    limit: int = 6,
) -> list[dict[str, Any]]:
    policy = MemoryPolicy(
        global_read=True,
        global_write=False,
        archive_recall=False,
        project_memory=True,
        base_library_search=True,
    )
    hits = container.memory_service.search_conversations(
        ctx,
        query=q,
        policy=policy,
        project_id=project_id,
        exclude_conversation_id=exclude_conversation_id,
        limit=min(max(limit, 1), 20),
    )
    return [
        {
            "key": h.key,
            "node_id": h.record_id,
            "conversation_id": h.conversation_id,
            "branch_id": h.branch_id,
            "project_id": h.project_id,
            "title": h.memory_key,
            "role": h.kind.removeprefix("conversation_"),
            "content": h.content,
            "score": h.score,
            "created_at": h.updated_at.isoformat(),
        }
        for h in hits
    ]


@router.post("/revoke")
def propagate_revocation(
    body: PropagateRevocationRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, int]:
    return container.memory_service.propagate_revocation(
        ctx,
        resource_type=body.resource_type,
        resource_id=body.resource_id,
    )
