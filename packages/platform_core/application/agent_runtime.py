"""Runtime boundary consumed by Agent turn orchestration."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

from agent.runtime.contracts import RunResult

from packages.contracts.capabilities import DynamicToolCapabilityProvider
from packages.contracts.runtime import (
    ContextArchiveRecord,
    ExecutionCheck,
    ExecutionLease,
    PlatformRunStatus,
    RunEventSink,
    RuntimeModel,
    RuntimeScope,
)
from packages.platform_core.domain.tenancy import TenantContext


class SummaryStore(Protocol):
    def set_summary_if_empty(self, session_id: str, summary: str) -> bool: ...


class AgentHandle(Protocol):
    scope: RuntimeScope
    lease: ExecutionLease
    session_store: SummaryStore

    @property
    def status(self) -> PlatformRunStatus: ...
    def has_checkpoint(self) -> bool: ...
    def has_resumable_checkpoint(self) -> bool: ...
    def seed_history(self, history: Sequence[tuple[str, str, str]]) -> None: ...
    def invoke(self, text: str) -> RunResult: ...
    def resume_or_invoke(self, text: str) -> RunResult: ...
    def submit_human_input(self, values: dict[str, Any], *, secrets: Mapping[str, Any] | None) -> RunResult: ...
    def continue_run(self) -> RunResult: ...
    def request_cancel(self) -> None: ...
    def request_pause(self) -> None: ...
    def steer(self, text: str) -> None: ...
    def follow_up(self, text: str) -> None: ...
    def close(self) -> None: ...


class AgentRuntime(Protocol):
    def workspace(self, tenant_id: str, branch_id: str) -> Path: ...
    def create_runner(
        self, ctx: TenantContext, scope: RuntimeScope, model: RuntimeModel, *,
        providers: Sequence[DynamicToolCapabilityProvider], event_sink: RunEventSink | None,
        instructions: str = "", on_archive: Callable[[ContextArchiveRecord], None] | None = None,
        on_summary: Callable[[Any], None] | None = None,
        extra_tools: Sequence[Any] | None = None,
        require_active: ExecutionCheck | None = None,
    ) -> AgentHandle: ...

    def fallback_title(self, user_request: str) -> str | None: ...
    def can_summarize(self, model: RuntimeModel) -> bool: ...
    def generate_title(
        self, *, thread_id: str, user_request: str, model_id: str, settings: Any, summary_request: Any,
    ) -> str | None: ...
