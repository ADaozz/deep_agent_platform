"""Platform runtime contracts bridging Platform Domain and Core."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from agent.bootstrap.runtime_settings import Settings
    from langchain_core.language_models import BaseChatModel


@dataclass(frozen=True, repr=False)
class RuntimeModel:
    """In-process binding only. Never serialize client or credential-bearing settings."""

    client: BaseChatModel
    settings: Settings | None = None
    model_id: str | None = None


# Check current authority and return the applicable cumulative model-token limit.
ExecutionCheck = Callable[[str | None], int | None]


RUN_FAILURE_MESSAGE = "任务未完成。请核对已执行的操作后再试。"
SESSION_BUDGET_EXHAUSTED = "本轮执行预算已用尽，请缩小任务范围或调整预算后继续。"


class PlatformRunStatus(StrEnum):
    """Canonical platform-level run lifecycle states (Master Prompt Section 6.4)."""

    QUEUED = "QUEUED"
    PREPARING = "PREPARING"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    WAITING_INPUT = "WAITING_INPUT"
    PAUSED = "PAUSED"
    RECOVERING = "RECOVERING"
    CANCELLING = "CANCELLING"
    CLEANUP_PENDING = "CLEANUP_PENDING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class PresentationEventType(StrEnum):
    """Level 0/1 user-facing presentation events streamed over SSE."""

    MESSAGE_DELTA = "MessageDelta"
    THINKING_DELTA = "ThinkingDelta"
    ACTIVITY_SUMMARY_UPDATED = "ActivitySummaryUpdated"
    ARTIFACT_AVAILABLE = "ArtifactAvailable"
    APPROVAL_REQUIRED = "ApprovalRequired"
    HUMAN_INPUT_REQUIRED = "HumanInputRequired"
    BRANCH_UPDATED = "BranchUpdated"
    WORKFLOW_NODE_UPDATED = "WorkflowNodeUpdated"
    RUN_STATE_CHANGED = "RunStateChanged"
    RUN_COMPLETED = "RunCompleted"


@dataclass(frozen=True)
class SkillPin:
    """An authorized, version-pinned skill materialized read-only for a run."""

    skill_id: str
    version: str
    source_dir: Path


@dataclass(frozen=True)
class MemoryPolicy:
    """Per-conversation memory read/write isolation policy."""

    global_read: bool = True
    global_write: bool = True
    archive_recall: bool = True
    project_memory: bool = True
    base_library_search: bool = True

    @property
    def allows_cross_session_recall(self) -> bool:
        """Cross-session long-term memory and historical compaction archive recall."""
        return bool(self.global_read and self.archive_recall)

    @property
    def allows_file_knowledge_search(self) -> bool:
        """Ordinary file knowledge retrieval is strictly independent of global memory toggles."""
        return bool(self.base_library_search)


@dataclass(frozen=True)
class RuntimeScope:
    """Immutable execution identity and isolation scope for a single branch run."""

    tenant_id: str
    principal_id: str
    workspace_id: str
    conversation_id: str
    branch_id: str
    runtime_thread_id: str
    run_id: str
    workspace_root: Path
    sandbox_mode: str = "restricted"
    permission_mode: str = "allow"
    skill_pins: tuple[SkillPin, ...] = ()
    memory_policy: MemoryPolicy = field(default_factory=MemoryPolicy)
    scope_type: str = "personal"
    project_id: str | None = None
    execution_source: str = "chat"
    initiator_principal_id: str | None = None
    agent_id: str | None = None
    parent_run_id: str | None = None
    blocked_tool_patterns: tuple[str, ...] = ()
    allowed_model_ids: tuple[str, ...] | None = None
    execution_role: str = "interactive"
    token_budget: int | None = None

    @property
    def is_coordinator(self) -> bool:
        return self.execution_role == "group_coordinator"

    def __post_init__(self) -> None:
        if self.execution_role not in {"interactive", "group_coordinator", "session_executor"}:
            raise ValueError("Unknown runtime role")
        if self.execution_source == "group" and self.execution_role == "interactive":
            raise ValueError("Group scopes require an explicit coordinator or executor role")
        if self.execution_role != "interactive" and self.execution_source != "group":
            raise ValueError("Group execution roles require group scope")
        if not self.tenant_id or not self.principal_id:
            raise ValueError("RuntimeScope requires non-empty tenant_id and principal_id")
        if not self.runtime_thread_id or not self.branch_id:
            raise ValueError("RuntimeScope requires non-empty branch_id and runtime_thread_id")
        for name in ("tenant_id", "branch_id", "run_id", "runtime_thread_id"):
            value = getattr(self, name)
            if not value or not value.isprintable() or value in {".", ".."} or "/" in value or "\\" in value:
                raise ValueError(f"Invalid {name} in RuntimeScope")
        if self.sandbox_mode != "restricted":
            raise PermissionError("Host full-access sandbox mode is prohibited for tenant scopes")


@dataclass(frozen=True)
class ContextArchiveRecord:
    """Structured record emitted from a committed checkpoint with Core message IDs."""

    archive_id: str
    tenant_id: str
    principal_id: str
    conversation_id: str
    branch_id: str
    runtime_thread_id: str
    source_message_ids: tuple[str, ...]
    checkpoint_ref: str
    summary: str
    constraints: tuple[str, ...] = ()
    decisions: tuple[str, ...] = ()
    artifact_refs: tuple[str, ...] = ()
    parent_archive_ids: tuple[str, ...] = ()
    visibility_scope: str = "private"
    raw_message_count: int = 0
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class PresentationEvent:
    """Versioned, tenant-scoped presentation event for Web UI consumption."""

    event_id: str
    sequence: int
    schema_version: str
    tenant_id: str
    conversation_id: str
    branch_id: str
    run_id: str
    event_type: PresentationEventType
    payload: Mapping[str, Any]
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))


@runtime_checkable
class ExecutionLease(Protocol):
    """Distributed or local exclusive execution lease with fencing token."""

    @property
    def thread_id(self) -> str: ...

    @property
    def fencing_token(self) -> int: ...

    @property
    def released(self) -> bool: ...

    def heartbeat(self) -> bool: ...

    def release(self) -> None: ...


@runtime_checkable
class ExecutionLeaseProvider(Protocol):
    """Acquires exclusive branch/thread execution leases across workers."""

    def try_acquire(self, thread_id: str, *, owner_id: str) -> ExecutionLease | None: ...

    def release(self, lease: ExecutionLease) -> None: ...


@runtime_checkable
class ContextArchiveSink(Protocol):
    """Durable sink receiving structured compaction archives for Base / Context Archive."""

    def has_archive(self, scope: RuntimeScope, archive_id: str) -> bool: ...

    def write_archive(self, record: ContextArchiveRecord) -> None: ...


@runtime_checkable
class RunEventSink(Protocol):
    """Sink for projected PresentationEvents (e.g., SSE / Redis PubSub / DB projection)."""

    def emit(self, event: PresentationEvent) -> None: ...


@runtime_checkable
class SecretProvider(Protocol):
    """Resolves authorized credential references without leaking plaintext to prompts."""

    def resolve_for_run(self, scope: RuntimeScope, secret_refs: Sequence[str]) -> dict[str, str]: ...


@runtime_checkable
class CapabilityResolver(Protocol):
    """Resolves authorized pinned skills, connectors, and model profiles for a scope."""

    def resolve_skills(self, scope: RuntimeScope) -> tuple[SkillPin, ...]: ...


@runtime_checkable
class PolicyProvider(Protocol):
    """Evaluates tenant and workspace execution policies."""

    def validate_scope(self, scope: RuntimeScope) -> None: ...


@runtime_checkable
class WorkspaceSnapshotProvider(Protocol):
    """Creates and resolves branch workspace snapshots (Git worktree or CoW manifest)."""

    def ensure_workspace(self, scope: RuntimeScope) -> Path: ...
