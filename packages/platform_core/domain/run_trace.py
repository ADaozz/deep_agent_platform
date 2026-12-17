"""Chronological trace projection, shared by group activity and explicit run detail."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

from packages.contracts.runtime import PresentationEvent, PresentationEventType


def merge_search_sources(
    existing: Sequence[Mapping[str, Any]],
    incoming: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in (*existing, *incoming):
        sid = str(item.get("id") or "")
        if not sid or sid in seen:
            continue
        seen.add(sid)
        merged.append(dict(item))
        if len(merged) >= 20:
            break
    return merged


def completion_metrics(payload: object, *, elapsed_ms: float | None = None) -> dict[str, Any]:
    """Only expose valid completion fields. Zero duration is meaningful."""
    values = payload if isinstance(payload, Mapping) else {}
    result = {}
    duration = values.get("duration_ms")
    if not (type(duration) in (int, float) and 0 <= duration < math.inf):
        duration = max(0, elapsed_ms) if elapsed_ms is not None and math.isfinite(elapsed_ms) else None
    if duration is not None:
        result["duration_ms"] = int(duration)
    if isinstance(values.get("usage"), Mapping):
        result["usage"] = dict(values["usage"])
    return result


def extract_run_telemetry(events: Sequence[PresentationEvent]) -> tuple[dict[str, int] | None, int | None]:
    """Extract persisted token usage and duration_ms from RunCompleted PresentationEvent."""
    for evt in reversed(events):
        if evt.event_type is PresentationEventType.RUN_COMPLETED:
            metrics = completion_metrics(evt.payload)
            return metrics.get("usage"), metrics.get("duration_ms")
    return None, None


def _non_negative(value: Any, default: int = 0) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return default


def _finish(entry: dict[str, Any], event: PresentationEvent) -> None:
    duration = event.payload.get("duration_ms")
    start = entry["_started"]
    if isinstance(duration, (int, float)) and duration >= 0:
        entry["duration_ms"] = _non_negative(duration)
    elif event.timestamp and start and event.timestamp > start:
        elapsed = int((event.timestamp - start).total_seconds() * 1000)
        if elapsed:
            entry["duration_ms"] = elapsed


def _update_search(entry: dict[str, Any], payload: Mapping[str, Any], summary: str, *, legacy: bool) -> None:
    active = bool(payload.get("active"))
    status = str(payload.get("status") or ("searching" if active else "done"))
    count = _non_negative(payload.get("source_count"))
    if legacy:
        # Older persisted summaries have neither typed search results nor ids.
        match = re.search(r"\d+", summary)
        count = _non_negative(match.group()) if match else 0
        if not active:
            status = "error" if "未成功" in summary else "cancelled" if "取消" in summary else "done"
    incoming = payload.get("source_refs")
    if isinstance(incoming, list):
        refs = [ref for ref in incoming if isinstance(ref, Mapping)]
        entry["source_refs"] = merge_search_sources(entry["source_refs"], refs)
        count = max(count, len(refs))
    # An empty parallel search must not erase an earlier positive result.
    if count or not entry["source_count"] or status in {"error", "cancelled"}:
        entry["summary"] = summary
    entry["source_count"] = max(entry["source_count"], count, len(entry["source_refs"]))
    entry["status"] = status
    entry["active"] = active


def project_run_trace(events: Sequence[PresentationEvent], *, is_active: bool = False) -> list[dict[str, Any]]:
    """Index the first occurrence of each item and apply later updates in stream order."""
    items: list[dict[str, Any]] = []
    rounds: dict[int, dict[str, Any]] = {}
    searches: dict[str, dict[str, Any]] = {}
    steps: dict[str, dict[str, Any]] = {}
    pending: dict[str, list[dict[str, Any]]] = {}

    def add(kind: str, event: PresentationEvent, **fields: Any) -> dict[str, Any]:
        item = {"kind": kind, "sequence": event.sequence, "_started": event.timestamp, **fields}
        items.append(item)
        return item

    def close_open_thinking(event: PresentationEvent, *, keep: dict[str, Any] | None = None) -> None:
        for entry in rounds.values():
            if entry is not keep and entry.get("active"):
                entry["active"] = False
                _finish(entry, event)

    for event in events:
        payload = event.payload
        if event.event_type is PresentationEventType.RUN_STATE_CHANGED:
            status = str(payload.get("status") or "").upper()
            if status in {"PAUSED", "FAILED", "CANCELLED", "COMPLETED"}:
                close_open_thinking(event)
            continue

        if event.event_type is PresentationEventType.THINKING_DELTA:
            number = _non_negative(payload.get("round")) or 1
            text = str(payload.get("text") or "")
            reset = bool(payload.get("reset"))
            done = bool(payload.get("done"))
            existing = rounds.get(number)
            if reset:
                if existing is None:
                    close_open_thinking(event)
                    entry = rounds[number] = add("thinking", event, round=number, text=[], active=True)
                else:
                    close_open_thinking(event, keep=existing)
                    entry = existing
                entry["text"].clear()
                entry["_started"] = event.timestamp
                entry.pop("duration_ms", None)
                entry["active"] = True
            elif existing is not None and existing.get("active"):
                entry = existing
            else:
                if not text:
                    continue
                close_open_thinking(event)
                entry = rounds[number] = add("thinking", event, round=number, text=[], active=True)
            if text:
                entry["text"].append(text)
                entry["active"] = True
            if done:
                entry["active"] = False
                _finish(entry, event)
            continue

        if event.event_type is not PresentationEventType.ACTIVITY_SUMMARY_UPDATED:
            continue
        summary = str(payload.get("summary") or "").strip()
        if not summary:
            continue
        phase = str(payload.get("phase") or "")
        active = bool(payload.get("active"))
        if active:
            close_open_thinking(event)
        search_id = str(payload.get("search_id") or "").strip()
        step_id = str(payload.get("step_id") or "").strip()
        if search_id or (not step_id and phase == "searching"):
            legacy = not search_id
            kind = str(payload.get("search_kind") or "file")
            if legacy:
                kind = "web" if "网页" in summary else "file"
                prefix = f"legacy_srch_{kind}_"
                last_id = items[-1].get("search_id", "") if items else ""
                search_id = last_id if last_id.startswith(prefix) else f"{prefix}{event.sequence}"
            entry = searches.get(search_id)
            if entry is None:
                entry = searches[search_id] = add(
                    "search",
                    event,
                    search_id=search_id,
                    search_kind=kind,
                    phase=phase or "searching",
                    source_refs=[],
                    source_count=0,
                )
            _update_search(entry, payload, summary, legacy=legacy)
        else:
            if step_id:
                entry = steps.get(step_id)
                if entry is None:
                    entry = steps[step_id] = add("step", event, step_id=step_id)
                tool = str(payload.get("tool_name") or "").strip()
                if tool:
                    entry["tool_name"] = tool
            else:
                # Legacy tools lack step ids. Pair completions with the latest open step in their phase.
                stack = pending.setdefault(phase, [])
                last = items[-1] if items else {}
                if not active and stack:
                    entry = stack.pop()
                elif (
                    last.get("kind") == "step"
                    and not last.get("step_id")
                    and last["summary"] == summary
                    and last["phase"] == phase
                ):
                    entry = last
                else:
                    entry = add("step", event)
                if active and not entry.get("active"):
                    stack.append(entry)
            entry["summary"] = summary
            entry["phase"] = phase or entry.get("phase", "")
            entry["active"] = active
            for key in ("file_diffs", "commands"):
                values = payload.get(key)
                if isinstance(values, list) and (values or key in entry):
                    entry[key] = [dict(value) for value in values if isinstance(value, Mapping)]
        if not active:
            _finish(entry, event)

    result = []
    for item in items:
        del item["_started"]
        if item["kind"] == "thinking":
            item["text"] = "".join(item["text"])
            if not item["text"].strip():
                continue
        if not is_active:
            item["active"] = False
            if item.get("status") == "searching":
                item["status"] = "done"
        result.append(item)
    return result
