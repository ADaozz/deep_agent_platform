"""Platform SessionStore adapter bridging deep_agent_cli AgentRunner to arbitrary checkpointers."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Any

from agent.sessions.attachments import AttachmentCleanupResult, AttachmentStore
from agent.sessions.contracts import SessionInfo, StopReason
from agent.sessions.images import ImageAttachmentRef

from packages.contracts.runtime import ExecutionLease, ExecutionLeaseProvider
from packages.runtime_adapter.leases import InMemoryExecutionLeaseProvider


class PlatformSessionStoreAdapter:
    """Adapter implementing deep_agent_cli's SessionRepository & AgentRunner store contract.

    Allows injecting any LangGraph checkpointer (e.g., PostgresSaver or InMemorySaver)
    and any ExecutionLeaseProvider (e.g., distributed PostgreSQL/Redis lease) without
    modifying deep_agent_cli's SQLite SessionStore.
    """

    def __init__(
        self,
        *,
        checkpointer: Any,
        state_dir: Path,
        lease_provider: ExecutionLeaseProvider | None = None,
        owner_id: str = "platform-worker",
    ) -> None:
        self.checkpointer = checkpointer
        self.path = state_dir / "platform_session_state"
        self._attachments_dir = state_dir / "attachments"
        self._attachments_dir.mkdir(parents=True, exist_ok=True)
        self.attachment_store = AttachmentStore(self._attachments_dir)
        self._lease_provider = lease_provider or InMemoryExecutionLeaseProvider()
        self._owner_id = owner_id
        self._lock = Lock()
        self._sessions: dict[str, SessionInfo] = {}
        self._metrics: dict[str, list[dict[str, Any]]] = {}
        self._timings: dict[str, dict[str, tuple[float, datetime]]] = {}
        self._active_leases: dict[str, ExecutionLease] = {}

    def create_session(
        self,
        *,
        session_id: str | None = None,
        title: str = "",
        model_id: str | None = None,
        permission_mode: str | None = "ask",
        reasoning_effort: str = "default",
    ) -> SessionInfo:
        now = datetime.now(UTC)
        sid = session_id or f"thread_{now.strftime('%Y%m%d%H%M%S%f')}"
        info = SessionInfo(
            id=sid,
            title=title,
            created_at=now,
            updated_at=now,
            status="active",
            model_id=model_id,
            permission_mode=permission_mode or "ask",
            reasoning_effort=reasoning_effort,
            last_run_status=StopReason.STOP,
        )
        with self._lock:
            self._sessions[sid] = info
        return info

    def get(self, session_id: str) -> SessionInfo | None:
        with self._lock:
            return self._sessions.get(session_id)

    def resolve_prefix(self, prefix: str) -> SessionInfo | None:
        with self._lock:
            matches = [s for sid, s in self._sessions.items() if sid.startswith(prefix)]
            return matches[0] if len(matches) == 1 else None

    def list_sessions(self, *, limit: int = 50) -> list[SessionInfo]:
        with self._lock:
            ordered = sorted(self._sessions.values(), key=lambda s: s.updated_at, reverse=True)
            return ordered[:limit]

    def set_summary_if_empty(self, session_id: str, summary: str) -> bool:
        with self._lock:
            info = self._sessions.get(session_id)
            if info is None or info.summary:
                return False
            self._sessions[session_id] = replace(info, summary=summary, updated_at=datetime.now(UTC))
            return True

    def touch(
        self,
        session_id: str,
        *,
        title: str | None = None,
        model_id: str | None = None,
        permission_mode: str | None = None,
        last_run_status: StopReason | None = None,
        reasoning_effort: str | None = None,
    ) -> None:
        now = datetime.now(UTC)
        with self._lock:
            info = self._sessions.get(session_id)
            if info is None:
                info = SessionInfo(
                    id=session_id,
                    title=title or "",
                    created_at=now,
                    updated_at=now,
                    status="active",
                    model_id=model_id,
                    permission_mode=permission_mode or "ask",
                    reasoning_effort=reasoning_effort or "default",
                    last_run_status=last_run_status or StopReason.STOP,
                )
            else:
                info = replace(
                    info,
                    title=title if title is not None else info.title,
                    updated_at=now,
                    model_id=model_id if model_id is not None else info.model_id,
                    permission_mode=permission_mode if permission_mode is not None else info.permission_mode,
                    reasoning_effort=reasoning_effort if reasoning_effort is not None else info.reasoning_effort,
                    last_run_status=last_run_status if last_run_status is not None else info.last_run_status,
                )
            self._sessions[session_id] = info

    def set_pending_config(
        self,
        session_id: str,
        *,
        model_id: str | None,
        permission_mode: str | None,
        reasoning_effort: str | None = None,
    ) -> None:
        with self._lock:
            info = self._sessions.get(session_id)
            if info is None:
                return
            self._sessions[session_id] = replace(
                info,
                updated_at=datetime.now(UTC),
                pending_model_id=model_id,
                pending_permission_mode=permission_mode,
                pending_reasoning_effort=reasoning_effort,
            )

    def try_acquire_session(self, thread_id: str) -> ExecutionLease | None:
        lease = self._lease_provider.try_acquire(thread_id, owner_id=self._owner_id)
        if lease is not None:
            with self._lock:
                self._active_leases[thread_id] = lease
        return lease

    def wait_acquire_session(
        self,
        thread_id: str,
        *,
        cancelled: Callable[[], bool] | None = None,
    ) -> ExecutionLease | None:
        if cancelled is not None and cancelled():
            return None
        return self.try_acquire_session(thread_id)

    def has_checkpoint(self, thread_id: str) -> bool:
        try:
            tup = self.checkpointer.get_tuple({"configurable": {"thread_id": thread_id}})
            return tup is not None
        except Exception:  # noqa: BLE001
            return False

    def append_model_metrics(self, session_id: str, metrics: dict[str, Any]) -> None:
        with self._lock:
            self._metrics.setdefault(session_id, []).append(dict(metrics))

    def model_metrics_history(self, session_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._metrics.get(session_id, ()))

    def save_turn_timing(
        self,
        session_id: str,
        message_id: str,
        elapsed_seconds: float,
        finished_at: datetime,
    ) -> None:
        with self._lock:
            self._timings.setdefault(session_id, {})[message_id] = (elapsed_seconds, finished_at)

    def turn_timings(self, session_id: str) -> dict[str, tuple[float, datetime]]:
        with self._lock:
            return dict(self._timings.get(session_id, {}))

    def cleanup_attachments(
        self,
        *,
        protected: tuple[ImageAttachmentRef, ...] = (),
        release_runtime_lease: bool = False,
    ) -> AttachmentCleanupResult:
        del protected, release_runtime_lease
        return AttachmentCleanupResult(deleted=0, skipped=0)

    def close(self) -> None:
        with self._lock:
            leases = list(self._active_leases.values())
            self._active_leases.clear()
        for lease in leases:
            lease.release()
