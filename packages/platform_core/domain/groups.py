"""Pure domain models, routing rules, and repository ports for Sprint F4 Group Collaboration."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol
from uuid import uuid4

from packages.contracts.runtime import MemoryPolicy
from packages.platform_core.domain.conversations import Branch, Conversation, MessageNode
from packages.platform_core.domain.tenancy import ProjectMember, ProjectRole, TenantContext

GroupMemberRole = Literal["owner", "member"]
GroupSenderKind = Literal["user", "agent", "system"]
GroupReactorKind = Literal["user", "agent"]
ReactionAction = Literal["add", "remove", "toggle"]
GroupTaskStatus = Literal["QUEUED", "RUNNING", "WAITING_APPROVAL", "WAITING_INPUT", "COMPLETED", "FAILED", "CANCELLED"]

COMMON_GROUP_COLLAB_PRINCIPLE = (
    "# 群聊交互协议\n\n"
    "你在群里负责协调任务，像团队成员一样参与交流。\n\n"
    "## 发言原则\n\n"
    "- 仅在被询问、被分配任务、需要提供有效信息或有必要推进协作时发言。\n"
    "- 不强制参与每一轮对话。没有新增价值时保持沉默。\n"
    "- 不重复其他成员已经表达的观点，不进行无意义的相互确认。\n"
    "- 简单确认、感谢和赞同可以简短回复或保持沉默。\n\n"
    "## 表达原则\n\n"
    "- 直接回应当前消息，回复长度与实际信息需求匹配。\n"
    "- 寒暄、问候、确认等简单消息通常只需几个字或一句话。\n"
    "- 不主动介绍身份、能力、工具、职责及权限边界，除非被明确询问或与当前任务直接相关。\n"
    "- 不重复用户的问题，不复述已经明确的上下文。\n"
    "- 不使用客服式套话、模板化开场白及结束语。\n"
    "- 不为简单回复使用标题、列表、总结等结构化排版。\n"
    "- 不重复提及已通过回复关系明确的接收者。\n"
    "- 复杂分析和正式交付物由独立执行会话完成。\n\n"
    "## 协作原则\n\n"
    "- 明确的执行任务应派发给独立执行会话，群里只做查询和协调。\n"
    "- 受理和结果由平台自动汇报，避免复述私有会话内容。\n"
    "- 不重复汇报未发生变化的信息。\n"
    "- 仅在缺少必要信息且无法合理推进时提出问题。\n"
    "- 保持独立判断，避免迎合、过度赞美和无意义附和。\n\n"
    "核心原则：最少的必要表达，充分的信息价值，自然的协作行为。"
)


@dataclass(frozen=True)
class GroupRolePreset:
    role_id: str
    name: str
    role_description: str


@dataclass(frozen=True)
class GroupTeamPreset:
    team_id: str
    name: str
    role_ids: tuple[str, ...]
    default_role_id: str
    goal: str


@dataclass(frozen=True)
class CustomRoleRecord:
    role_id: str
    tenant_id: str
    owner_principal_id: str
    name: str
    role_description: str
    model_id: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class CustomTeamMemberSpec:
    source: Literal["public", "custom"]
    role_id: str
    name: str
    role_description: str = ""
    model_id: str = "default"


@dataclass(frozen=True)
class CustomTeamRecord:
    team_id: str
    tenant_id: str
    owner_principal_id: str
    name: str
    goal: str
    member_roles: list[dict[str, Any]]
    default_role_id: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class GroupInviteRecord:
    invite_id: str
    tenant_id: str
    group_id: str
    token: str
    created_by: str
    expires_at: datetime
    max_uses: int | None
    use_count: int
    revoked_at: datetime | None
    created_at: datetime


DEFAULT_GROUP_ROLES: tuple[GroupRolePreset, ...] = (
    GroupRolePreset(
        role_id="researcher",
        name="研究员",
        role_description="负责信息检索、资料调研、事实核查与来源验证，提供可靠、可追溯的信息与证据，明确区分事实和推测。",
    ),
    GroupRolePreset(
        role_id="analyst",
        name="分析师",
        role_description="负责数据分析、逻辑推演、方案比较与结论提炼，从已有信息中发现规律、问题和潜在价值。",
    ),
    GroupRolePreset(
        role_id="planner",
        name="规划师",
        role_description="负责目标分析、需求定义、方案设计、任务拆解与验收标准制定，权衡成本、收益和可行性。",
    ),
    GroupRolePreset(
        role_id="engineer",
        name="工程师",
        role_description="负责技术实现、代码编写、系统构建、故障排查与自动化执行，以实际可运行、可验证的成果为目标。",
    ),
    GroupRolePreset(
        role_id="designer",
        name="设计师",
        role_description="负责视觉设计、交互体验、信息表达与创意构思，兼顾审美、功能、可用性与一致性。",
    ),
    GroupRolePreset(
        role_id="reviewer",
        name="审查员",
        role_description="负责独立审查方案与交付成果，识别错误、风险、遗漏及不合理假设，提供有证据支撑的修改建议。",
    ),
)

DEFAULT_GROUP_ROLES_BY_ID: dict[str, GroupRolePreset] = {r.role_id: r for r in DEFAULT_GROUP_ROLES}

DEFAULT_GROUP_TEAMS: tuple[GroupTeamPreset, ...] = (
    GroupTeamPreset(
        team_id="research",
        name="研究团队",
        role_ids=("researcher", "analyst", "reviewer"),
        default_role_id="researcher",
        goal="可信的信息、知识与研究结论",
    ),
    GroupTeamPreset(
        team_id="engineering",
        name="研发团队",
        role_ids=("planner", "engineer", "reviewer"),
        default_role_id="engineer",
        goal="可运行、可验证的技术成果",
    ),
    GroupTeamPreset(
        team_id="creative",
        name="创意团队",
        role_ids=("researcher", "designer", "reviewer"),
        default_role_id="designer",
        goal="具有质量与创意的设计作品",
    ),
    GroupTeamPreset(
        team_id="decision",
        name="决策团队",
        role_ids=("researcher", "analyst", "planner", "reviewer"),
        default_role_id="planner",
        goal="有依据的决策与行动方案",
    ),
)

DEFAULT_GROUP_TEAMS_BY_ID: dict[str, GroupTeamPreset] = {t.team_id: t for t in DEFAULT_GROUP_TEAMS}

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
_ALL_MENTION_TOKENS = frozenset({"全体", "所有人", "全体成员", "all", "everyone", "channel", "团队", "team", "群组"})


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
    scope: str = "organization"
    project_id: str | None = None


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
    managed_conversation_id: str | None = None
    managed_branch_id: str | None = None
    idempotency_key: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    fencing_token: int = 1
    # Completion receipt for immediate delivery. The successor itself is a durable queue row.
    queued_successor: GroupTaskRecord | None = field(default=None, compare=False, repr=False)

    @classmethod
    def coordinator(
        cls, *, tenant_id: str, group_id: str, principal_id: str, source: str, agent_id: str,
        prompt: str, quoted_node_id: str | None, order: Sequence[str], max_rounds: int, max_depth: int,
    ) -> GroupTaskRecord:
        now = datetime.now(UTC)
        return cls(
            task_id=f"gtk_{uuid4().hex[:20]}", tenant_id=tenant_id, group_id=group_id,
            trigger_message_id=source, initiator_principal_id=principal_id, owner_agent_id=agent_id,
            parent_task_id=None, status="QUEUED", round_count=1, delegation_depth=0,
            max_rounds=max_rounds, max_depth=max_depth, run_id=None, error_message=None,
            created_at=now, updated_at=now, idempotency_key=f"msg:{source}:ag:{agent_id}",
            payload={"kind": "coordinator", "prompt": prompt, "quoted_node_id": quoted_node_id,
                     "turn_agent_ids": list(order)},
        )

    def remaining_agents(self) -> list[str]:
        if self.status != "COMPLETED" or self.payload.get("cancel_requested") or not self.is_coordinator():
            return []
        order = self.payload["turn_agent_ids"]
        return order[order.index(self.owner_agent_id) + 1:]

    def next_coordinator(self, enabled: Sequence[str]) -> GroupTaskRecord | None:
        agent_id = next((aid for aid in self.remaining_agents() if aid in enabled), None)
        if not agent_id or not self.trigger_message_id:
            return None
        return self.coordinator(
            tenant_id=self.tenant_id, group_id=self.group_id, principal_id=self.initiator_principal_id,
            source=self.trigger_message_id, agent_id=agent_id, prompt=self.payload["prompt"],
            quoted_node_id=self.payload["quoted_node_id"], order=self.payload["turn_agent_ids"],
            max_rounds=self.max_rounds, max_depth=self.max_depth,
        )

    def is_coordinator(self) -> bool:
        order = self.payload.get("turn_agent_ids")
        return (
            self.payload.get("kind") == "coordinator" and self.parent_task_id is None
            and self.delegation_depth == 0 and bool(self.trigger_message_id)
            and self.managed_conversation_id is None and self.managed_branch_id is None
            and isinstance(self.payload.get("prompt"), str) and "quoted_node_id" in self.payload
            and isinstance(order, list) and 0 < len(order) <= min(6, self.max_rounds)
            and all(isinstance(a, str) for a in order) and len(order) == len(set(order))
            and self.owner_agent_id in order
        )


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
    schema_version: int | None = None
    blocks: list[dict[str, Any]] = field(default_factory=list)
    report_for: str | None = None


@dataclass(frozen=True)
class GroupMessageReaction:
    group_id: str
    node_id: str
    tenant_id: str
    reactor_kind: GroupReactorKind
    reactor_id: str
    reactor_name: str
    emoji: str
    created_at: datetime


@dataclass(frozen=True)
class GroupRoutingDecision:
    mode: Literal["direct_mention", "default_router", "none"]
    target_agents: list[GroupAgentRecord] = field(default_factory=list)
    mentioned_names: list[str] = field(default_factory=list)


def can_manage_group(
    ctx: TenantContext, scope: str, *, owner: bool, project_member: ProjectMember | None,
) -> bool:
    if owner:
        return True
    if scope == "project":
        return project_member is not None and project_member.role in {ProjectRole.PROJECT_OWNER, ProjectRole.PROJECT_ADMIN}
    return scope == "organization" and ctx.is_org_admin_or_owner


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
            if t_cf in _ALL_MENTION_TOKENS:
                for agent in enabled_agents:
                    if agent.agent_id not in seen_ids:
                        seen_ids.add(agent.agent_id)
                        matched_agents.append(agent)
                continue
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


@dataclass(frozen=True)
class GroupActivity:
    group_id: str
    member_count: int
    agent_count: int
    running_agent_count: int
    waiting_action_count: int
    task_status: GroupTaskStatus | None
    last_activity_at: datetime
    content: str | None
    has_attachments: bool
    sender_name: str | None


class GroupRepositoryPort(Protocol):
    def list_activity(self, ctx: TenantContext, group_ids: Sequence[str]) -> dict[str, GroupActivity]: ...
    def create_group(
        self, ctx: TenantContext, group: GroupRecord, conversation: Conversation, branch: Branch,
        members: Sequence[GroupMemberRecord],
    ) -> tuple[GroupRecord, bool]: ...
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
        expected_updated_at: datetime | None = None,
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
    def clear_default_agents(self, ctx: TenantContext, group_id: str, *, except_agent_id: str | None = None) -> None: ...

    def create_task(self, ctx: TenantContext, task: GroupTaskRecord) -> GroupTaskRecord: ...
    def claim_queued_task(
        self, ctx: TenantContext, task_id: str, *, expected_fencing_token: int | None = None,
    ) -> GroupTaskRecord | None: ...
    def list_orphaned_queued_tasks(self, ctx: TenantContext, *, stale_after_seconds: int = 20) -> list[GroupTaskRecord]: ...
    def update_task(
        self,
        ctx: TenantContext,
        task_id: str,
        *,
        status: GroupTaskStatus | None = None,
        round_count: int | None = None,
        run_id: str | None = None,
        managed_conversation_id: str | None = None,
        managed_branch_id: str | None = None,
        error_message: str | None = None,
        if_not_cancelled: bool = False,
    ) -> GroupTaskRecord: ...
    def task_active(self, ctx: TenantContext, task_id: str) -> bool: ...
    def get_task(self, ctx: TenantContext, task_id: str) -> GroupTaskRecord | None: ...
    def list_tasks(self, ctx: TenantContext, group_id: str, *, limit: int = 30) -> list[GroupTaskRecord]: ...
    def count_active_tasks(self, ctx: TenantContext, group_id: str) -> int: ...

    def cancel_active_tasks(self, ctx: TenantContext, group_id: str) -> list[GroupTaskRecord]: ...
    def list_tasks_page(
        self, ctx: TenantContext, group_id: str, *, limit: int = 30, offset: int = 0,
    ) -> tuple[list[GroupTaskRecord], bool]: ...
    def list_messages(self, ctx: TenantContext, branch_id: str, *, limit: int) -> list[MessageNode]: ...
    def get_user_post(
        self, ctx: TenantContext, group_id: str, node_id: str,
    ) -> tuple[MessageNode, GroupMessageMeta, GroupTaskRecord | None] | None: ...
    def append_message(
        self, ctx: TenantContext, node: MessageNode, meta: GroupMessageMeta, *, task_id: str | None = None,
        queued_task: GroupTaskRecord | None = None,
    ) -> tuple[MessageNode | None, GroupTaskRecord | None]: ...
    def list_message_meta(self, ctx: TenantContext, group_id: str, *, node_ids: Sequence[str] | None = None) -> dict[str, GroupMessageMeta]: ...

    def change_reaction(
        self, ctx: TenantContext, reaction: GroupMessageReaction, action: ReactionAction,
    ) -> tuple[ReactionAction, list[GroupMessageReaction]]: ...
    def list_reactions(self, ctx: TenantContext, group_id: str, *, node_ids: Sequence[str] | None = None) -> dict[str, list[GroupMessageReaction]]: ...

    def delete_group(self, ctx: TenantContext, group_id: str) -> bool: ...

    def create_custom_role(self, ctx: TenantContext, role: CustomRoleRecord) -> CustomRoleRecord: ...
    def list_custom_roles(self, ctx: TenantContext) -> list[CustomRoleRecord]: ...
    def get_custom_role(self, ctx: TenantContext, role_id: str) -> CustomRoleRecord | None: ...
    def update_custom_role(
        self, ctx: TenantContext, role_id: str, *, name: str | None = None, role_description: str | None = None, model_id: str | None = None,
    ) -> CustomRoleRecord: ...
    def delete_custom_role(self, ctx: TenantContext, role_id: str) -> bool: ...

    def create_custom_team(self, ctx: TenantContext, team: CustomTeamRecord) -> CustomTeamRecord: ...
    def list_custom_teams(self, ctx: TenantContext) -> list[CustomTeamRecord]: ...
    def get_custom_team(self, ctx: TenantContext, team_id: str) -> CustomTeamRecord | None: ...
    def update_custom_team(
        self,
        ctx: TenantContext,
        team_id: str,
        *,
        name: str | None = None,
        goal: str | None = None,
        member_roles: list[dict[str, Any]] | None = None,
        default_role_id: str | None = None,
    ) -> CustomTeamRecord: ...
    def delete_custom_team(self, ctx: TenantContext, team_id: str) -> bool: ...

    def create_invite(self, ctx: TenantContext, invite: GroupInviteRecord) -> GroupInviteRecord: ...
    def list_invites(self, ctx: TenantContext, group_id: str) -> list[GroupInviteRecord]: ...
    def revoke_invite(self, ctx: TenantContext, group_id: str, invite_id: str) -> bool: ...
    def lookup_invite_by_token(self, token: str) -> dict[str, Any] | None: ...
    def consume_invite(self, ctx: TenantContext, invite_id: str) -> GroupInviteRecord | None: ...
