"""Domain entities for Conversations, Runs, Library Files, and Versioned Artifacts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from packages.contracts.runtime import MemoryPolicy, PlatformRunStatus
from packages.platform_core.domain.identity import ResourceConflictError

ManagerKind = Literal["user", "group_agent"]
ControlOwner = Literal["user", "agent"]
SessionStatus = Literal["idle", "running", "waiting", "paused", "completed", "cancelled", "failed"]
TriggerSource = Literal["user", "group_message", "group_agent", "schedule", "workflow"]


class RunConflictError(ResourceConflictError):
    """A competing run or command owns the requested branch state."""


class RunCommandType(StrEnum):
    PAUSE = "pause"
    CONTINUE = "continue"
    RETRY = "retry"
    CANCEL = "cancel"
    STEER = "steer"
    FOLLOW_UP = "follow_up"


@dataclass(frozen=True)
class ModelOption:
    model_id: str
    label: str
    provider: str
    description: str = ""
    supports_vision: bool = True


@dataclass(frozen=True)
class FileAttachmentRef:
    file_id: str
    filename: str
    content_type: str
    size_bytes: int


@dataclass(frozen=True)
class Conversation:
    conversation_id: str
    tenant_id: str
    workspace_id: str
    owner_principal_id: str
    title: str
    default_branch_id: str
    model_id: str = "default"
    permission_mode: str = "allow"
    project_id: str | None = None
    memory_policy: MemoryPolicy = field(default_factory=MemoryPolicy)
    status: str = "active"
    group_transcript: bool = False
    manager_kind: ManagerKind = "user"
    manager_group_id: str | None = None
    manager_agent_id: str | None = None
    control_owner: ControlOwner = "user"
    control_principal_id: str | None = None
    trigger_source: TriggerSource = "user"
    execution_policy: Mapping[str, Any] = field(default_factory=dict)
    session_status: SessionStatus = "idle"
    last_summary: str = ""
    control_version: int = 1
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True, kw_only=True)
class ConversationSummary(Conversation):
    has_messages: bool


@dataclass(frozen=True)
class Branch:
    branch_id: str
    conversation_id: str
    tenant_id: str
    name: str
    runtime_thread_id: str
    parent_branch_id: str | None = None
    fork_from_node_id: str | None = None
    head_node_id: str | None = None
    is_default: bool = False
    archived: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class MessageNode:
    node_id: str
    conversation_id: str
    branch_id: str
    tenant_id: str
    role: str
    content: str
    parent_node_id: str | None = None
    attachments: tuple[FileAttachmentRef, ...] = ()
    file_snapshot: Mapping[str, str] | None = None
    source_heads: Mapping[str, str] = field(default_factory=dict)
    run_id: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class GraphNode:
    node_id: str
    branch_id: str
    parent_node_id: str | None
    role: str
    preview: str
    references: Mapping[str, str]
    created_at: datetime | None = None


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    tenant_id: str
    principal_id: str
    conversation_id: str
    branch_id: str
    runtime_thread_id: str
    status: PlatformRunStatus
    model_id: str = "default"
    permission_mode: str = "allow"
    reasoning_effort: str = "default"
    knowledge_space_id: str | None = None
    skill_versions: Mapping[str, str] = field(default_factory=dict)
    prompt_text: str = ""
    output_text: str = ""
    error_message: str | None = None
    pending_interaction: Mapping[str, Any] | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class RunCommand:
    command_id: str
    run_id: str
    tenant_id: str
    principal_id: str
    idempotency_key: str
    command_type: RunCommandType
    payload: Mapping[str, Any] = field(default_factory=dict)
    status: str = "accepted"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    processed_at: datetime | None = None


@dataclass(frozen=True)
class StoredFile:
    file_id: str
    tenant_id: str
    workspace_id: str
    owner_principal_id: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    object_key: str
    source: str = "upload"
    status: str = "ready"
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    project_id: str | None = None


@dataclass(frozen=True)
class ArtifactVersion:
    version_id: str
    artifact_id: str
    tenant_id: str
    version_number: int
    file_id: str
    size_bytes: int
    sha256: str
    object_key: str
    preview_object_key: str | None = None
    preview_content_type: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class Artifact:
    artifact_id: str
    tenant_id: str
    workspace_id: str
    conversation_id: str
    branch_id: str
    run_id: str
    owner_principal_id: str
    filename: str
    relative_path: str
    content_type: str
    latest_version: int = 1
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
