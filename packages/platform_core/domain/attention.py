"""Domain contracts for the global Attention Center and non-AI activity aggregation."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, Protocol

from packages.platform_core.domain.tenancy import TenantContext

AttentionType = Literal[
    "human_approval",
    "human_choice",
    "human_input",
    "secure_input",
    "connector_auth",
    "execution_failed",
]
AttentionSeverity = Literal["critical", "high", "normal"]
AttentionStatus = Literal["open", "resolved", "dismissed"]
LegacyAttentionKind = Literal["run_failed", "human_input", "approval", "connector_auth"]


@dataclass(frozen=True)
class AttentionItem:
    """Legacy-compatible attention item projection kept for existing consumers & tests."""

    item_id: str
    tenant_id: str
    principal_id: str
    kind: LegacyAttentionKind
    subject: str
    updated_at: datetime
    target: dict[str, str]

    @property
    def dismissible(self) -> bool:
        return self.kind == "run_failed"


@dataclass(frozen=True)
class BlockingAttentionItem:
    """Structured persistent projection of an actionable blocking state."""

    id: str
    tenant_id: str
    dedup_key: str
    type: AttentionType
    reason_code: str
    title: str
    description: str
    severity: AttentionSeverity
    status: AttentionStatus
    version: int
    created_at: datetime
    updated_at: datetime
    org_id: str | None = None
    org_name: str | None = None
    is_personal: bool = False
    project_id: str | None = None
    project_name: str | None = None
    group_id: str | None = None
    group_name: str | None = None
    agent_id: str | None = None
    agent_name: str | None = None
    session_id: str | None = None
    session_title: str | None = None
    branch_id: str | None = None
    branch_name: str | None = None
    run_id: str | None = None
    workflow_id: str | None = None
    workflow_name: str | None = None
    workflow_run_id: str | None = None
    node_id: str | None = None
    node_title: str | None = None
    interaction_id: str | None = None
    installation_id: str | None = None
    assignee_id: str | None = None
    assignee_name: str | None = None
    visibility_scope: Literal["assignee", "group", "workflow_reviewers"] = "assignee"
    eligible_principal_ids: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    resolved_at: datetime | None = None
    resolved_by: str | None = None

    @property
    def dismissible(self) -> bool:
        return self.type == "execution_failed"

    @property
    def legacy_kind(self) -> LegacyAttentionKind:
        if self.type == "execution_failed":
            return "run_failed"
        if self.type == "human_approval":
            return "approval"
        if self.type == "connector_auth":
            return "connector_auth"
        return "human_input"


@dataclass(frozen=True)
class DeliverablePreview:
    artifact_id: str
    filename: str
    content_type: str
    created_at: datetime


@dataclass(frozen=True)
class GroupActivitySummary:
    group_id: str
    group_name: str
    org_id: str
    org_name: str | None = None
    project_id: str | None = None
    project_name: str | None = None
    session_run_count: int = 0
    workflow_run_count: int = 0
    active_agent_count: int = 0
    new_file_count: int = 0
    recent_deliverables: tuple[DeliverablePreview, ...] = ()
    latest_sender_name: str | None = None
    latest_message_excerpt: str | None = None
    last_activity_at: datetime | None = None


@dataclass(frozen=True)
class StandaloneActivityItem:
    kind: Literal["session", "workflow", "deliverable"]
    id: str
    title: str
    org_name: str | None
    project_id: str | None
    project_name: str | None
    status: str
    updated_at: datetime
    conversation_id: str | None = None
    branch_id: str | None = None
    workflow_id: str | None = None
    workflow_run_id: str | None = None


@dataclass(frozen=True)
class ActivityOverview:
    window_hours: int
    active_group_count: int
    session_run_count: int
    workflow_run_count: int
    new_deliverable_count: int
    groups: tuple[GroupActivitySummary, ...] = ()
    recent_items: tuple[StandaloneActivityItem, ...] = ()
    generated_at: datetime | None = None


class AttentionInbox(Protocol):
    def pending(self, ctx: TenantContext) -> list[AttentionItem]: ...
    def dismiss_failure(self, ctx: TenantContext, run_id: str) -> bool: ...


class AttentionRepository(AttentionInbox, Protocol):
    def sync_and_list_open(
        self, ctx: TenantContext, *, record_events: bool = True
    ) -> tuple[list[BlockingAttentionItem], list[dict[str, Any]]]: ...

    def count_open(self, ctx: TenantContext) -> int: ...

    def dismiss_item(self, ctx: TenantContext, item_id_or_key: str) -> bool: ...

    def transfer_assignee(
        self, ctx: TenantContext, item_id: str, new_assignee_id: str
    ) -> BlockingAttentionItem: ...

    def activity_overview(self, ctx: TenantContext, *, window_hours: int = 24) -> ActivityOverview: ...


class AttentionNotifier(Protocol):
    """Inward abstraction so application services never depend on attention concrete adapters."""

    def notify_blocking_change(self, ctx: TenantContext, *, broadcast_tenant: bool = False) -> None: ...
    def notify_activity_changed(self, ctx: TenantContext) -> None: ...
