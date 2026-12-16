"""Replay durable presentation events and serve explicit trace requests."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import aclosing
from itertools import batched
from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from apps.api.dependencies import ContainerDep, TenantCtxDep
from apps.api.views import public_fields
from packages.contracts.runtime import PlatformRunStatus
from packages.platform_core.application.run_events import serialize_presentation_event
from packages.platform_core.domain.identity import AuthenticationError, AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.run_trace import extract_run_telemetry, project_run_trace

router = APIRouter()
_PAGE_SIZE = 500
_MAX_SEQUENCE = 2**63 - 1

_SSE_TERMINAL_STATES = frozenset(
    {
        PlatformRunStatus.COMPLETED,
        PlatformRunStatus.FAILED,
        PlatformRunStatus.CANCELLED,
        PlatformRunStatus.WAITING_APPROVAL,
        PlatformRunStatus.WAITING_INPUT,
        PlatformRunStatus.PAUSED,
        PlatformRunStatus.CLEANUP_PENDING,
    }
)


@router.get("/runs/{run_id}/trace")
def get_run_trace(run_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    """Return Level-1 chronological execution trace (steps + collapsible thinking rounds) with elapsed duration & usage."""
    run, events = container.agent_run_service.run_trace(ctx, run_id)
    usage, event_duration_ms = extract_run_telemetry(events)
    start_dt = run.started_at or run.created_at
    computed_ms = (
        int(max(0.0, (run.completed_at - start_dt).total_seconds() * 1000))
        if run.completed_at and start_dt
        else None
    )
    duration_ms = computed_ms if computed_ms is not None else event_duration_ms
    items = project_run_trace(events, is_active=run.status not in _SSE_TERMINAL_STATES)

    return public_fields(
        run, "run_id status completed_at",
        started_at=start_dt.isoformat() if start_dt else None,
        duration_ms=duration_ms,
        usage=usage,
        items=items,
    )


async def _stream(ctx: TenantCtxDep, container: ContainerDep, run_id: str, cursor: int) -> AsyncIterator[str]:
    """Redis wakes the reader. Only committed, authorized rows can advance the cursor."""
    yield ": connected\n\n"
    service = container.agent_run_service

    def read(after: int):
        current = container.identity_service.worker_context(ctx.principal_id, ctx.tenant_id)
        return service.run_event_page(current, run_id, after_sequence=after, limit=_PAGE_SIZE)

    async with aclosing(container.event_bus.subscribe_run(ctx.tenant_id, run_id, poll_timeout=1.0)) as notifications:
        idle_ticks = 0
        consecutive_db_errors = 0
        while True:
            try:
                run, page = await run_in_threadpool(read, cursor)
                consecutive_db_errors = 0
            except (AuthenticationError, AuthorizationError, ResourceNotFoundError):
                return
            except Exception:  # noqa: BLE001 - tolerate transient DB blips without abruptly terminating SSE
                consecutive_db_errors += 1
                if consecutive_db_errors >= 5:
                    return
                yield ": keepalive\n\n"
                await notifications.__anext__()
                continue
            # Preserve one frame per event while batching response writes for historical deltas.
            for batch in batched(page, 64):
                yield "".join(
                    f"id: {e.sequence}\nevent: {e.event_type.value}\ndata: {serialize_presentation_event(e)}\n\n"
                    for e in batch
                )
                cursor = batch[-1].sequence
            if len(page) == _PAGE_SIZE:
                continue
            # Only terminate when the run itself is actually in a terminal/paused state (not on a historical PAUSED event during resume!).
            if run.status in _SSE_TERMINAL_STATES:
                return
            async for raw in notifications:
                if raw is None:
                    idle_ticks += 1
                    if idle_ticks % 15 == 0:
                        yield ": keepalive\n\n"
                    # Fallback DB reconciliation every 5s when Redis is quiet/degraded instead of hammering DB every 0.5s.
                    if idle_ticks % 5 == 0:
                        break
                    continue
                try:
                    notice = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(notice, dict) and isinstance(notice.get("sequence"), int) and notice["sequence"] > cursor:
                    idle_ticks = 0
                    break
            else:
                return


@router.get("/runs/{run_id}/events")
def stream_run_events(
    run_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
    after_sequence: Annotated[int, Query(ge=0, le=_MAX_SEQUENCE)] = 0,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    """Resume strictly after the later of the two client cursors."""
    container.agent_run_service.get_run(ctx, run_id)  # Authorize before committing the response headers.
    if last_event_id and last_event_id.isascii() and last_event_id.isdecimal():
        if len(last_event_id) > 19 or int(last_event_id) > _MAX_SEQUENCE:
            raise HTTPException(status_code=422, detail="Invalid event cursor")
        after_sequence = max(after_sequence, int(last_event_id))
    return StreamingResponse(
        _stream(ctx, container, run_id, after_sequence),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )
