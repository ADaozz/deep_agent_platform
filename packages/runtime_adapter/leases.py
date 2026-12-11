"""Exclusive branch/thread execution lease provider with fencing tokens."""

from __future__ import annotations

from threading import Lock


class LeaseConflictError(RuntimeError):
    """Raised when a runtime thread is already leased by another active runner."""


class InMemoryExecutionLease:
    """Thread-safe exclusive lease satisfying both ExecutionLease and deep_agent_cli SessionLease."""

    def __init__(
        self,
        thread_id: str,
        owner_id: str,
        fencing_token: int,
        provider: InMemoryExecutionLeaseProvider,
    ) -> None:
        self._thread_id = thread_id
        self._owner_id = owner_id
        self._fencing_token = fencing_token
        self._provider = provider
        self._released = False

    @property
    def thread_id(self) -> str:
        return self._thread_id

    @property
    def owner_id(self) -> str:
        return self._owner_id

    @property
    def fencing_token(self) -> int:
        return self._fencing_token

    @property
    def released(self) -> bool:
        return self._released

    def heartbeat(self) -> bool:
        return self._provider.is_owner(self)

    def release(self) -> None:
        if not self._released:
            self._provider.release(self)
            self._released = True


class InMemoryExecutionLeaseProvider:
    """In-process lease provider with monotonic fencing tokens (Phase 0 / unit testing).

    Phase 1 replaces this with a PostgreSQL/Redis distributed lease provider implementing
    the same ExecutionLeaseProvider protocol.
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._counter = 0
        self._active: dict[str, InMemoryExecutionLease] = {}

    def try_acquire(self, thread_id: str, *, owner_id: str) -> InMemoryExecutionLease | None:
        with self._lock:
            existing = self._active.get(thread_id)
            if existing is not None and not existing.released:
                return None
            self._counter += 1
            lease = InMemoryExecutionLease(thread_id, owner_id, self._counter, self)
            self._active[thread_id] = lease
            return lease

    def is_owner(self, lease: InMemoryExecutionLease) -> bool:
        with self._lock:
            return self._active.get(lease.thread_id) is lease and not lease.released

    def release(self, lease: InMemoryExecutionLease) -> None:
        with self._lock:
            if self._active.get(lease.thread_id) is lease:
                del self._active[lease.thread_id]
            lease._released = True
