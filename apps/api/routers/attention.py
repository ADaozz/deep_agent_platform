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


def _sse(event_type: str, **payload: Any) -> str:
    data = json.dumps({"event_type": event_type, **payload}, ensure_ascii=False)
    return f"event: {event_type}\ndata: {data}\n\n"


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
            items, known = await run_in_threadpool(load_snapshot)
            yield _sse("attention.snapshot", items=items, count=len(items))

            sub = container.event_bus.subscribe_attention(ctx.tenant_id, ctx.principal_id, poll_timeout=15.0)
            async with aclosing(sub) as notifications:
                idle_ticks = 0
                async for raw in notifications:
                    transferred = False
                    if raw is None:
                        idle_ticks += 1
                        yield ": keepalive\n\n"
                        if idle_ticks % 2:
                            continue
                    else:
                        try:
                            notice = json.loads(raw)
                        except ValueError:
                            notice = None
                        if isinstance(notice, dict):
                            if notice.get("event_type") == "activity.invalidated":
                                yield _sse("activity.invalidated", tenant_id=ctx.tenant_id, timestamp=notice.get("timestamp"))
                                continue
                            transferred = notice.get("event_type") == "attention.transferred"
                        idle_ticks = 0

                    # Redis only wakes us. Never use its payload as authorization or item data.
                    items, versions = await run_in_threadpool(load_snapshot)
                    if raw is None:
                        if versions != known:
                            yield _sse("attention.snapshot", items=items, count=len(items))
                    else:
                        # One write per reconciliation, with a complete SSE frame per change.
                        frames = [_sse("attention.resolved", item_id=uid) for uid in known if uid not in versions]
                        for item in items:
                            previous = known.get(item["id"])
                            if previous is not None and previous == item.get("version"):
                                continue
                            kind = "attention.created" if previous is None else "attention.updated"
                            frames.append(_sse("attention.transferred" if transferred else kind, item=item))
                        if frames:
                            yield "".join(frames)
                    known = versions
        except (AuthenticationError, AuthorizationError, ResourceNotFoundError):
            return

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
