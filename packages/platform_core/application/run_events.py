"""Coalesce model deltas and persist ordered presentation events before fan-out."""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import replace
from threading import Lock
from typing import Any

from agent.redaction import REDACTED, strip_control_sequences
from agent.tools.human_input import normalize_interaction_request

from packages.contracts.runtime import RUN_FAILURE_MESSAGE, PlatformRunStatus, PresentationEvent, PresentationEventType
from packages.platform_core.domain.ports import RunEventBusPort, RunRepository
from packages.platform_core.domain.tenancy import TenantContext

_DELTA_FLUSH_CHARS = 32
_DELTA_FLUSH_INTERVAL_SEC = 0.06

_HIDDEN_REASONING = re.compile(r"<(think|thinking|reasoning)\b[^>]*>.*?(?:</\1\s*>|\Z)", re.IGNORECASE | re.DOTALL)
_CREDENTIAL = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)"
    r"|\b(?:bearer|authorization\s*:\s*(?:basic|bearer))\s+[A-Za-z0-9._~+/=-]+"
    r"|://[^\s/:@]+:[^\s/@]+@"
    r"|\b(?:sk-|gh[pousr]_|glpat-|xox[baprs]-)[A-Za-z0-9_-]{8,}|\bAKIA[A-Z0-9]{16}\b"
    r"|\b(?:[a-z][a-z0-9_]*_)?(?:password|passwd|passphrase|(?:client[_-]?)?secret|api[_-]?key|(?:access[_-]?|refresh[_-]?)?token)"
    r"""["']?\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\s,;&]+)""",
    re.IGNORECASE,
)


def private_execution_text(value: str) -> str:
    """Process only complete messages so split tokens cannot bypass redaction."""
    text = _HIDDEN_REASONING.sub("", strip_control_sequences(value))
    return _CREDENTIAL.sub(REDACTED, text)


def private_execution_prompt(value: Mapping[str, Any]) -> dict[str, Any]:
    """Rebuild the Core interaction contract without submitted values or raw tool arguments."""
    prompt = normalize_interaction_request(
        reason=value.get("reason", ""), question=value.get("question", ""), title=value.get("title"),
        interaction_type=value.get("interactionType"), fields=value.get("fields"),
        recommendation=value.get("recommendation"), impact=value.get("impact"),
        interaction_id=value.get("interactionId"), source=value.get("source", "agent_input"),
    )

    def clean(data: Any) -> Any:
        if isinstance(data, dict):
            return {k: clean(v) for k, v in data.items()}
        if isinstance(data, list):
            return [clean(v) for v in data]
        return private_execution_text(data) if isinstance(data, str) else data

    return clean(prompt)


def private_execution_activity(*, active: bool, failed: bool) -> dict[str, Any]:
    return {
        "phase": "recovering" if failed else "executing",
        "active": active,
        "summary": "正在执行任务" if active else "操作未成功" if failed else "已完成一步操作",
    }


def _private_payload(event: PresentationEvent, role: str) -> dict[str, Any] | None:
    kind, data = event.event_type, event.payload
    if kind in (PresentationEventType.RUN_STATE_CHANGED, PresentationEventType.RUN_COMPLETED):
        status = PlatformRunStatus(data["status"])
        if kind is PresentationEventType.RUN_STATE_CHANGED:
            return {"status": status.value}
        show_output = role == "session_executor" and status is PlatformRunStatus.COMPLETED
        payload: dict[str, Any] = {
            "status": status.value,
            "output": private_execution_text(data.get("output") or "") if show_output else "",
            "error": RUN_FAILURE_MESSAGE if status is PlatformRunStatus.FAILED else None,
        }
        if isinstance(data.get("duration_ms"), int):
            payload["duration_ms"] = data["duration_ms"]
        return payload
    if role != "session_executor":
        return None
    if kind is PresentationEventType.ACTIVITY_SUMMARY_UPDATED:
        return private_execution_activity(active=bool(data.get("active")), failed=data.get("phase") == "recovering")
    if kind is PresentationEventType.ARTIFACT_AVAILABLE:
        keys = ("artifact_id", "filename", "content_type", "version_number", "size_bytes", "has_preview")
        return {k: private_execution_text(data[k]) if isinstance(data[k], str) else data[k] for k in keys if k in data}
    if kind is PresentationEventType.HUMAN_INPUT_REQUIRED:
        payload = {"status": PlatformRunStatus.WAITING_INPUT.value}
        pending = data.get("pending_interaction") or data
        if pending.get("kind") == "connector_auth":
            payload["pending_interaction"] = {
                k: pending[k] for k in ("kind", "installation_id", "interaction_id")
            }
        elif pending.get("kind") == "human_input":
            payload.update(kind="human_input", prompt=private_execution_prompt(pending.get("prompt") or {}))
        return payload
    return None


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
        execution_role: str = "interactive",
    ) -> None:
        self._ctx = ctx
        self._run_id = run_id
        self._conversation_id = conversation_id
        self._branch_id = branch_id
        self._runs = runs
        self._bus = event_bus
        self._seq = initial_sequence
        self._on_activity = on_activity
        self._execution_role = execution_role
        self._lock = Lock()
        self._deferred_terminal: PresentationEvent | None = None
        # Deltas from different phases or reasoning rounds can never be coalesced.
        self._kind: PresentationEventType | None = None
        self._round: int | None = None
        self._text = ""
        self._reset = False
        self._last_flush = time.monotonic()

    def set_execution_role(self, execution_role: str) -> None:
        """Bind a managed role once the worker has loaded the authorized conversation."""
        if self._execution_role != "interactive" or execution_role != "session_executor":
            raise ValueError("Invalid managed execution role")
        self._execution_role = execution_role

    def _persist_and_publish(self, event: PresentationEvent) -> None:
        if self._execution_role != "interactive":
            payload = _private_payload(event, self._execution_role)
            if payload is None:
                return
            event = replace(event, payload=payload)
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
            if self._execution_role != "interactive" and kind in (
                PresentationEventType.MESSAGE_DELTA, PresentationEventType.THINKING_DELTA,
            ):
                return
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
