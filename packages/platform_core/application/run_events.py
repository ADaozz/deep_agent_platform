"""Coalesce model deltas and persist ordered presentation events before fan-out."""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import replace
from threading import Lock
from typing import Any

from packages.contracts.runtime import PresentationEvent, PresentationEventType
from packages.platform_core.domain.ports import RunEventBusPort, RunRepository
from packages.platform_core.domain.tenancy import TenantContext

_DELTA_FLUSH_CHARS = 32
_DELTA_FLUSH_INTERVAL_SEC = 0.06


def serialize_presentation_event(event: PresentationEvent) -> str:
    return json.dumps(
        {
            "event_id": event.event_id,
            "sequence": event.sequence,
            "schema_version": event.schema_version,
            "tenant_id": event.tenant_id,
            "conversation_id": event.conversation_id,
            "branch_id": event.branch_id,
            "run_id": event.run_id,
            "event_type": event.event_type.value,
            "payload": dict(event.payload),
            "timestamp": event.timestamp.isoformat(),
        },
        ensure_ascii=False,
    )


class CoalescingRunEventSink:
    """Persists PresentationEvents to PostgreSQL + Redis PubSub without per-token DB transactions."""

    def __init__(
        self,
        *,
        ctx: TenantContext,
        run_id: str,
        conversation_id: str,
        branch_id: str,
        runs: RunRepository,
        event_bus: RunEventBusPort,
        initial_sequence: int = 0,
        on_activity: Callable[[PresentationEvent], None] | None = None,
    ) -> None:
        self._ctx = ctx
        self._run_id = run_id
        self._conversation_id = conversation_id
        self._branch_id = branch_id
        self._runs = runs
        self._bus = event_bus
        self._seq = initial_sequence
        self._on_activity = on_activity
        self._lock = Lock()
        self._deferred_terminal: PresentationEvent | None = None
        # Deltas from different phases or reasoning rounds can never be coalesced.
        self._kind: PresentationEventType | None = None
        self._round: int | None = None
        self._text = ""
        self._reset = False
        self._last_flush = time.monotonic()

    def _persist_and_publish(self, event: PresentationEvent) -> None:
        numbered = replace(event, sequence=self._seq + 1)
        self._runs.append_event(self._ctx, numbered)
        self._seq = numbered.sequence
        try:
            self._bus.publish_event(self._ctx.tenant_id, self._run_id, serialize_presentation_event(numbered))
        except (ConnectionError, TimeoutError):
            # Subscribers also catch up from the journal on idle ticks.
            logging.getLogger(__name__).warning("Run event persisted but notification unavailable")

        if self._on_activity is not None and numbered.event_type in {
            PresentationEventType.ACTIVITY_SUMMARY_UPDATED, PresentationEventType.HUMAN_INPUT_REQUIRED,
            PresentationEventType.RUN_STATE_CHANGED, PresentationEventType.RUN_COMPLETED,
        }:
            self._on_activity(numbered)

    def _write(self, kind: PresentationEventType, payload: Mapping[str, Any]) -> None:
        self._persist_and_publish(PresentationEvent(
            event_id=f"evt_{uuid.uuid4().hex[:16]}", sequence=0, schema_version="1.0",
            tenant_id=self._ctx.tenant_id, conversation_id=self._conversation_id, branch_id=self._branch_id,
            run_id=self._run_id, event_type=kind, payload=payload,
        ))

    def _flush_locked(self) -> None:
        if self._kind is None:
            return
        payload: dict[str, Any] = {"text": self._text}
        if self._round is not None:
            payload["round"] = self._round
        if self._reset:
            payload["reset"] = True
        self._write(self._kind, payload)
        self._kind = self._round = None
        self._reset = False
        self._text = ""
        self._last_flush = time.monotonic()

    def emit(self, event: PresentationEvent) -> None:
        with self._lock:
            kind, data = event.event_type, event.payload
            if kind not in (PresentationEventType.MESSAGE_DELTA, PresentationEventType.THINKING_DELTA):
                self._flush_locked()
                if kind in (PresentationEventType.RUN_COMPLETED, PresentationEventType.HUMAN_INPUT_REQUIRED):
                    self._deferred_terminal = event  # Artifacts must precede the completion boundary.
                else:
                    self._persist_and_publish(event)
                return

            thinking = kind is PresentationEventType.THINKING_DELTA
            current_round = int(data.get("round") or 1) if thinking else None
            if kind != self._kind or current_round != self._round:
                self._flush_locked()
            chunk = str(data.get("text") or "")
            if data.get("reset"):
                self._text = ""
                self._reset = True
            if chunk or self._reset:
                self._kind, self._round = kind, current_round
                self._text += chunk
                if not chunk or len(self._text) >= _DELTA_FLUSH_CHARS or time.monotonic() - self._last_flush >= _DELTA_FLUSH_INTERVAL_SEC:
                    self._flush_locked()
            if thinking and data.get("done"):
                self._flush_locked()
                done_payload: dict[str, Any] = {"text": "", "round": current_round, "done": True}
                raw_dur = data.get("duration_ms")
                if isinstance(raw_dur, (int, float)) and raw_dur >= 0:
                    done_payload["duration_ms"] = int(raw_dur)
                self._write(kind, done_payload)

    def flush_terminal(self, extra_payload: Mapping[str, Any] | None = None) -> None:
        with self._lock:
            self._flush_locked()
            event = self._deferred_terminal
            if event is not None:
                if extra_payload:
                    event = replace(event, payload={**event.payload, **extra_payload})
                self._persist_and_publish(event)
                self._deferred_terminal = None

    def flush(self) -> None:
        with self._lock:
            self._flush_locked()

    def emit_custom(self, event_type: PresentationEventType, payload: Mapping[str, Any]) -> None:
        with self._lock:
            self._flush_locked()
            self._write(event_type, dict(payload))
