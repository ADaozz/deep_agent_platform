"""Domain entities for Global/Project Memory, Versioned Maintenance, Lineage, and Archive Recall."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


class MemoryScope(StrEnum):
    GLOBAL = "global"
    PROJECT = "project"


class MemoryKind(StrEnum):
    PREFERENCE = "preference"
    FACT = "fact"
    DECISION = "decision"
    CONSTRAINT = "constraint"


class MemoryStatus(StrEnum):
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    EXPIRED = "expired"
    DELETED = "deleted"
    REVOKED = "revoked"


@dataclass(frozen=True)
class MemoryItem:
    memory_id: str
    tenant_id: str
    principal_id: str
    scope: MemoryScope
    kind: MemoryKind
    memory_key: str
    content: str
    project_id: str | None = None
    version: int = 1
    status: MemoryStatus = MemoryStatus.ACTIVE
    confidence: float = 1.0
    source_conversation_id: str | None = None
    source_branch_id: str | None = None
    source_run_id: str | None = None
    source_archive_id: str | None = None
    source_file_ids: tuple[str, ...] = ()
    supersedes_memory_id: str | None = None
    expires_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class ArchiveSummaryEntry:
    archive_id: str
    tenant_id: str
    principal_id: str
    conversation_id: str
    branch_id: str
    runtime_thread_id: str
    checkpoint_ref: str
    parent_id: str | None
    project_id: str | None
    source_message_ids: tuple[str, ...]
    summary_text: str
    constraints: tuple[str, ...]
    decisions: tuple[str, ...]
    raw_message_count: int
    created_at: datetime


@dataclass(frozen=True)
class MemoryRecallEntry:
    """Unified authorized recall hit from either long-term memory or compaction archive."""

    key: str  # M1, M2... for long-term memory; A1, A2... for compaction archive
    source_type: str  # "memory" | "archive"
    record_id: str
    scope: str  # "global" | "project" | "branch_archive" | "archive"
    kind: str  # preference | fact | decision | constraint | compaction_archive
    memory_key: str
    content: str
    version: int
    score: float
    conversation_id: str | None = None
    branch_id: str | None = None
    project_id: str | None = None
    checkpoint_ref: str | None = None
    source_file_ids: tuple[str, ...] = ()
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
