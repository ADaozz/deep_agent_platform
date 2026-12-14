"""Pure domain models, routing rules, and repository ports for Sprint F4 Group Collaboration."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from packages.contracts.runtime import MemoryPolicy
from packages.platform_core.domain.tenancy import TenantContext

GroupMemberRole = Literal["owner", "member"]
GroupSenderKind = Literal["user", "agent", "system"]
GroupTaskStatus = Literal["RUNNING", "WAITING_APPROVAL", "WAITING_INPUT", "COMPLETED", "FAILED", "CANCELLED"]

# Strict Fail-Closed Privacy Policy for ALL Group Agent executions (Section 11):
# Group Agents NEVER access any member's personal memory, personal Base files,
# personal archive recall, or personal project memory.
GROUP_SAFE_MEMORY_POLICY = MemoryPolicy(
    global_read=False,
    global_write=False,
    archive_recall=False,
    project_memory=False,
    base_library_search=False,
)

_MENTION_RE = re.compile(r"@([A-Za-z0-9_\u4e00-\u9fff-]+)")


@dataclass(frozen=True)
class GroupRecord:
    group_id: str
    tenant_id: str
    workspace_id: str
    conversation_id: str
    default_branch_id: str
    name: str
    description: str
    default_agent_id: str | None
    knowledge_space_ids: list[str]
    connector_ids: list[str]
    max_collab_rounds: int
    max_concurrency: int
    max_delegation_depth: int
    token_budget: int
    archived: bool
    created_by: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class GroupMemberRecord:
    group_id: str
    tenant_id: str
    principal_id: str
    role: GroupMemberRole
    joined_at: datetime
    display_name: str = ""
    email: str = ""


@dataclass(frozen=True)
class GroupAgentRecord:
    agent_id: str
    tenant_id: str
    group_id: str
    name: str
    avatar: str
    role_description: str
    model_id: str
    skill_ids: list[str]
    connector_ids: list[str]
    knowledge_space_ids: list[str]
    max_tokens: int
    is_default: bool
    enabled: bool
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class GroupTaskRecord:
    task_id: str
    tenant_id: str
    group_id: str
    trigger_message_id: str | None
    initiator_principal_id: str
    owner_agent_id: str | None
    parent_task_id: str | None
    status: GroupTaskStatus
    round_count: int
    delegation_depth: int
    max_rounds: int
    max_depth: int
    run_id: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class GroupMessageMeta:
    node_id: str
    tenant_id: str
    group_id: str
    sender_kind: GroupSenderKind
    sender_id: str
    sender_name: str
    sender_avatar: str
    reply_to_node_id: str | None
    mentions: list[str]
    proactive: bool
    created_at: datetime


@dataclass(frozen=True)
class GroupRoutingDecision:
    mode: Literal["direct_mention", "default_router", "none"]
    target_agents: list[GroupAgentRecord] = field(default_factory=list)
    mentioned_names: list[str] = field(default_factory=list)


def extract_mentions(text: str) -> list[str]:
    """Return unique ordered @mention tokens from user or agent text."""
    seen: set[str] = set()
    out: list[str] = []
    for match in _MENTION_RE.findall(text or ""):
        clean = match.strip()
        key = clean.casefold()
        if clean and key not in seen:
            seen.add(key)
            out.append(clean)
    return out


def resolve_group_routing(
    text: str,
    agents: Sequence[GroupAgentRecord],
    members: Sequence[GroupMemberRecord] = (),
    *,
    default_agent_id: str | None = None,
) -> GroupRoutingDecision:
    """Deterministic, low-noise group agent scheduler (Section 10.1).

    Rules:
    1. Direct Mention (`@AgentName`): wake ONLY the explicitly mentioned enabled agent(s).
    2. Human-only Mention (`@Alice` without mentioning any Agent): wake NO agents so humans can chat freely.
    3. Unmentioned message: wake ONLY the single default agent (if one is configured & enabled),
       NEVER wake all agents simultaneously.
    """
    enabled_agents = [a for a in agents if a.enabled]
    if not enabled_agents:
        return GroupRoutingDecision(mode="none")

    mentions = extract_mentions(text)
    if mentions:
        matched_agents: list[GroupAgentRecord] = []
        seen_ids: set[str] = set()
        for token in mentions:
            t_cf = token.casefold()
            for agent in enabled_agents:
                if agent.agent_id in seen_ids:
                    continue
                if agent.name.casefold() == t_cf or agent.name.replace(" ", "").casefold() == t_cf:
                    seen_ids.add(agent.agent_id)
                    matched_agents.append(agent)
        if matched_agents:
            return GroupRoutingDecision(mode="direct_mention", target_agents=matched_agents, mentioned_names=mentions)

        # If the user explicitly mentioned another human member (e.g. "@Bob 你看一下"), keep agents quiet!
        human_names = {
            (m.display_name or "").replace(" ", "").casefold()
            for m in members
            if m.display_name
        }
        human_emails = {(m.email or "").split("@", 1)[0].casefold() for m in members if m.email}
        if any(tok.casefold() in human_names or tok.casefold() in human_emails for tok in mentions):
            return GroupRoutingDecision(mode="none", target_agents=[], mentioned_names=mentions)

    # No explicit mention: route to at most ONE default agent if configured.
    default_agent = next((a for a in enabled_agents if a.agent_id == default_agent_id), None)
    if default_agent is None:
        default_agent = next((a for a in enabled_agents if a.is_default), None)
    if default_agent is not None:
        return GroupRoutingDecision(mode="default_router", target_agents=[default_agent], mentioned_names=mentions)
    return GroupRoutingDecision(mode="none", target_agents=[], mentioned_names=mentions)


class GroupRepositoryPort(Protocol):
    def create_group(self, ctx: TenantContext, group: GroupRecord) -> GroupRecord: ...
    def get_group(self, ctx: TenantContext, group_id: str) -> GroupRecord | None: ...
    def list_groups_for_principal(self, ctx: TenantContext, *, include_archived: bool = False) -> list[GroupRecord]: ...
    def update_group(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        default_agent_id: str | None = None,
        clear_default_agent: bool = False,
        knowledge_space_ids: list[str] | None = None,
        connector_ids: list[str] | None = None,
        max_collab_rounds: int | None = None,
        max_concurrency: int | None = None,
        max_delegation_depth: int | None = None,
        token_budget: int | None = None,
        archived: bool | None = None,
    ) -> GroupRecord: ...

    def add_member(self, ctx: TenantContext, member: GroupMemberRecord) -> GroupMemberRecord: ...
    def remove_member(self, ctx: TenantContext, group_id: str, principal_id: str) -> bool: ...
    def get_member(self, ctx: TenantContext, group_id: str, principal_id: str) -> GroupMemberRecord | None: ...
    def list_members(self, ctx: TenantContext, group_id: str) -> list[GroupMemberRecord]: ...

    def create_agent(self, ctx: TenantContext, agent: GroupAgentRecord) -> GroupAgentRecord: ...
    def get_agent(self, ctx: TenantContext, agent_id: str) -> GroupAgentRecord | None: ...
    def list_agents(self, ctx: TenantContext, group_id: str) -> list[GroupAgentRecord]: ...
    def update_agent(
        self,
        ctx: TenantContext,
        agent_id: str,
        *,
        name: str | None = None,
        avatar: str | None = None,
        role_description: str | None = None,
        model_id: str | None = None,
        skill_ids: list[str] | None = None,
        connector_ids: list[str] | None = None,
        knowledge_space_ids: list[str] | None = None,
        max_tokens: int | None = None,
        is_default: bool | None = None,
        enabled: bool | None = None,
    ) -> GroupAgentRecord: ...
    def delete_agent(self, ctx: TenantContext, agent_id: str) -> bool: ...

    def create_task(self, ctx: TenantContext, task: GroupTaskRecord) -> GroupTaskRecord: ...
    def update_task(
        self,
        ctx: TenantContext,
        task_id: str,
        *,
        status: GroupTaskStatus | None = None,
        round_count: int | None = None,
        run_id: str | None = None,
        error_message: str | None = None,
    ) -> GroupTaskRecord: ...
    def get_task(self, ctx: TenantContext, task_id: str) -> GroupTaskRecord | None: ...
    def list_tasks(self, ctx: TenantContext, group_id: str, *, limit: int = 30) -> list[GroupTaskRecord]: ...
    def count_active_tasks(self, ctx: TenantContext, group_id: str) -> int: ...

    def put_message_meta(self, ctx: TenantContext, meta: GroupMessageMeta) -> GroupMessageMeta: ...
    def list_message_meta(self, ctx: TenantContext, group_id: str) -> dict[str, GroupMessageMeta]: ...
