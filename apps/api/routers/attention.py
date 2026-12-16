"""Global Attention Center API, real-time SSE push, and non-AI activity aggregation."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from apps.api.dependencies import ContainerDep, TenantCtxDep
from packages.platform_core.application.attention_service import (
    serialize_activity_overview,
    serialize_blocking_item,
)
from packages.platform_core.domain.identity import (
    AuthenticationError,
    AuthorizationError,
    ResourceNotFoundError,
)

router = APIRouter()


class TransferAttentionBody(BaseModel):
    assignee_id: str


@router.get("/attention")
def list_attention_items(ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    """Aggregate persisted blocking items genuinely requiring user intervention (RLS-isolated, deduplicated)."""
    items = container.attention_service.list_items(ctx)
    return [serialize_blocking_item(item, viewer_principal_id=ctx.principal_id) for item in items]


@router.get("/attention/items")
def list_structured_attention_items(ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    items = container.attention_service.list_items(ctx)
    return {
        "items": [serialize_blocking_item(item, viewer_principal_id=ctx.principal_id) for item in items],
        "count": len(items),
        "synced_at": datetime.now(UTC).isoformat(),
    }


@router.get("/attention/count")
def get_attention_count(ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    return {
        "count": container.attention_service.count(ctx),
        "synced_at": datetime.now(UTC).isoformat(),
    }


@router.get("/attention/activity")
def get_attention_activity(
    ctx: TenantCtxDep,
    container: ContainerDep,
    hours: int = Query(default=24, ge=1, le=168),
) -> dict[str, Any]:
    """Pure SQL structured aggregation over recent activity (zero LLM calls)."""
    overview = container.attention_service.activity_overview(ctx, window_hours=hours)
    return serialize_activity_overview(overview)


@router.post("/attention/items/{item_id}/dismiss")
def dismiss_structured_attention_item(item_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    if not container.attention_service.dismiss(ctx, item_id):
        raise ResourceNotFoundError("Failed execution item not found")
    return {"item_id": item_id, "dismissed": True}


@router.post("/attention/items/{item_id}/transfer")
def transfer_attention_item(
    item_id: str,
    body: TransferAttentionBody,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    target = body.assignee_id.strip()
    if not target:
        raise HTTPException(status_code=422, detail="assignee_id is required")
    updated = container.attention_service.transfer(ctx, item_id, target)
    return serialize_blocking_item(updated, viewer_principal_id=ctx.principal_id)


@router.get("/attention/events")
def stream_attention_events(ctx: TenantCtxDep, container: ContainerDep) -> StreamingResponse:
    """Real-time SSE stream for Attention Center blocking items & activity invalidation."""

    def load_snapshot() -> tuple[list[dict[str, Any]], dict[str, int]]:
        current = container.identity_service.worker_context(ctx.principal_id, ctx.tenant_id)
        items = container.attention_service.list_items(current)
        serialized = [serialize_blocking_item(it, viewer_principal_id=current.principal_id) for it in items]
        versions = {it["id"]: int(it.get("version") or 1) for it in serialized}
        return serialized, versions

    async def _gen() -> AsyncIterator[str]:
        try:
            initial_items, known_versions = await run_in_threadpool(load_snapshot)
        except (AuthenticationError, AuthorizationError, ResourceNotFoundError):
            return
        yield (
            "event: attention.snapshot\n"
            f"data: {json.dumps({'event_type': 'attention.snapshot', 'items': initial_items, 'count': len(initial_items)}, ensure_ascii=False)}\n\n"
        )

        sub = container.event_bus.subscribe_attention(ctx.tenant_id, ctx.principal_id, poll_timeout=15.0)
        async with aclosing(sub) as notifications:
            idle_ticks = 0
            async for raw in notifications:
                if raw is not None:
                    try:
                        evt = json.loads(raw)
                    except ValueError:
                        evt = {}
                    ev_type = str(evt.get("event_type") or "")
                    if ev_type == "activity.invalidated":
                        yield f"event: activity.invalidated\ndata: {json.dumps(evt, ensure_ascii=False)}\n\n"
                        continue
                    # Always reconcile against PostgreSQL under caller's live RLS before pushing blocking deltas!
                    try:
                        current_items, next_versions = await run_in_threadpool(load_snapshot)
                    except (AuthenticationError, AuthorizationError, ResourceNotFoundError):
                        return
                    for id_, ver in list(known_versions.items()):
                        if id_ not in next_versions:
                            yield (
                                "event: attention.resolved\n"
                                f"data: {json.dumps({'event_type': 'attention.resolved', 'item_id': id_}, ensure_ascii=False)}\n\n"
                            )
                    for item in current_items:
                        prev_ver = known_versions.get(item["id"])
                        if prev_ver is None:
                            push_type = "attention.transferred" if ev_type == "attention.transferred" else "attention.created"
                            yield f"event: {push_type}\ndata: {json.dumps({'event_type': push_type, 'item': item}, ensure_ascii=False)}\n\n"
                        elif prev_ver != item.get("version"):
                            push_type = "attention.transferred" if ev_type == "attention.transferred" else "attention.updated"
                            yield f"event: {push_type}\ndata: {json.dumps({'event_type': push_type, 'item': item}, ensure_ascii=False)}\n\n"
                    known_versions = next_versions
                    idle_ticks = 0
                    continue

                idle_ticks += 1
                yield ": keepalive\n\n"
                if idle_ticks % 2 == 0:
                    try:
                        current_items, next_versions = await run_in_threadpool(load_snapshot)
                    except (AuthenticationError, AuthorizationError, ResourceNotFoundError):
                        return
                    if next_versions != known_versions:
                        known_versions = next_versions
                        yield (
                            "event: attention.snapshot\n"
                            f"data: {json.dumps({'event_type': 'attention.snapshot', 'items': current_items, 'count': len(current_items)}, ensure_ascii=False)}\n\n"
                        )

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@router.post("/attention/{item_id:path}/dismiss", status_code=204)
def dismiss_attention_item(item_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    """Persistently dismiss a dismissible failed-execution item (`run:...`, `wfr:...`, or `att_...`)."""
    if not item_id.startswith(("run:", "wfr:", "att_")):
        raise HTTPException(status_code=400, detail="Only failed run notifications can be dismissed")
    if not container.attention_service.dismiss(ctx, item_id):
        raise ResourceNotFoundError("Failed run not found")
    return Response(status_code=204)
