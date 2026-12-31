"""Unit tests for Group multi-agent sequential handoff, @全体 routing, silent replies,
per-agent branch lanes, and same-workspace WorkflowCapabilityProvider tools."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from packages.contracts.runtime import RuntimeScope
from packages.platform_core.application.agent_groups import CoordinatorReceipt
from packages.platform_core.application.agent_workflows import WorkflowCapabilityProvider
from packages.platform_core.application.group_service import GroupService
from packages.platform_core.domain.groups import (
    GroupAgentRecord,
    GroupMemberRecord,
    GroupMessageMeta,
    GroupRecord,
    GroupTaskRecord,
    GroupTaskStatus,
    resolve_group_routing,
)
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.platform_core.domain.workflows import WorkflowRunStatus


def _ctx(tenant_id: str = "ten_1", principal_id: str = "usr_alice") -> TenantContext:
    return TenantContext(tenant_id=tenant_id, principal_id=principal_id, role=TenantRole.ORG_ADMIN)


def _agent(agent_id: str, name: str, *, role: str = "", is_default: bool = False, enabled: bool = True) -> GroupAgentRecord:
    now = datetime.now(UTC)
    return GroupAgentRecord(
        agent_id=agent_id,
        tenant_id="ten_1",
        group_id="grp_1",
        name=name,
        avatar="bot",
        role_description=role,
        model_id="default",
        skill_ids=[],
        connector_ids=[],
        knowledge_space_ids=[],
        max_tokens=60000,
        is_default=is_default,
        enabled=enabled,
        created_at=now,
        updated_at=now,
    )


class _MemGroupRepo:
    def __init__(self, agents: list[GroupAgentRecord], *, max_concurrency: int = 2, max_collab_rounds: int = 4) -> None:
        now = datetime.now(UTC)
        self.group = GroupRecord(
            group_id="grp_1",
            tenant_id="ten_1",
            workspace_id="ws_1",
            conversation_id="conv_g1",
            default_branch_id="br_g1",
            name="研发协同群",
            description="",
            default_agent_id=agents[0].agent_id if agents else None,
            knowledge_space_ids=[],
            connector_ids=[],
            max_collab_rounds=max_collab_rounds,
            max_concurrency=max_concurrency,
            max_delegation_depth=2,
            token_budget=120000,
            archived=False,
            created_by="usr_alice",
            created_at=now,
            updated_at=now,
        )
        self.member = GroupMemberRecord(
            group_id="grp_1",
            tenant_id="ten_1",
            principal_id="usr_alice",
            role="owner",
            display_name="Alice",
            email="alice@example.com",
            joined_at=now,
        )
        self.agents = {a.agent_id: a for a in agents}
        self.members: dict[str, GroupMemberRecord] = {"usr_alice": self.member}
        self.tasks: dict[str, GroupTaskRecord] = {}
        self.meta: dict[str, GroupMessageMeta] = {}
        self.messages: list[Any] = []
        self.custom_roles: dict[str, Any] = {}
        self.custom_teams: dict[str, Any] = {}
        self.invites: dict[str, Any] = {}
        self.deleted = False

    def get_group(self, _ctx: TenantContext, group_id: str) -> GroupRecord | None:
        return None if self.deleted else (self.group if group_id == self.group.group_id else None)

    def update_group(self, _ctx: TenantContext, group_id: str, **fields: Any) -> GroupRecord:
        from dataclasses import replace

        allowed = {k: v for k, v in fields.items() if hasattr(self.group, k) and v is not None}
        self.group = replace(self.group, **allowed)
        return self.group

    def delete_group(self, _ctx: TenantContext, group_id: str) -> bool:
        if group_id != self.group.group_id or self.deleted:
            return False
        self.deleted = True
        return True

    def get_member(self, _ctx: TenantContext, group_id: str, principal_id: str) -> GroupMemberRecord | None:
        return self.members.get(principal_id) if group_id == self.group.group_id and not self.deleted else None

    def list_members(self, _ctx: TenantContext, _group_id: str) -> list[GroupMemberRecord]:
        return list(self.members.values())

    def add_member(self, _ctx: TenantContext, member: GroupMemberRecord) -> GroupMemberRecord:
        self.members[member.principal_id] = member
        return member

    def remove_member(self, _ctx: TenantContext, _group_id: str, principal_id: str) -> bool:
        return self.members.pop(principal_id, None) is not None

    def create_agent(self, _ctx: TenantContext, agent: GroupAgentRecord) -> GroupAgentRecord:
        self.agents[agent.agent_id] = agent
        return agent

    def update_agent(self, _ctx: TenantContext, agent_id: str, **fields: Any) -> GroupAgentRecord:
        from dataclasses import replace

        cur = self.agents[agent_id]
        allowed = {k: v for k, v in fields.items() if hasattr(cur, k) and v is not None}
        nxt = replace(cur, **allowed)
        self.agents[agent_id] = nxt
        return nxt

    def clear_default_agents(self, _ctx: TenantContext, _group_id: str, *, except_agent_id: str | None = None) -> None:
        from dataclasses import replace

        for aid, a in list(self.agents.items()):
            if aid != except_agent_id and a.is_default:
                self.agents[aid] = replace(a, is_default=False)

    def cancel_active_tasks(self, _ctx: TenantContext, _group_id: str) -> list[GroupTaskRecord]:
        return []

    def create_custom_role(self, _ctx: TenantContext, role: Any) -> Any:
        self.custom_roles[role.role_id] = role
        return role

    def list_custom_roles(self, _ctx: TenantContext) -> list[Any]:
        return list(self.custom_roles.values())

    def get_custom_role(self, _ctx: TenantContext, role_id: str) -> Any:
        return self.custom_roles.get(role_id)

    def update_custom_role(self, _ctx: TenantContext, role_id: str, **fields: Any) -> Any:
        from dataclasses import replace

        cur = self.custom_roles[role_id]
        allowed = {k: v for k, v in fields.items() if hasattr(cur, k) and v is not None}
        nxt = replace(cur, **allowed)
        self.custom_roles[role_id] = nxt
        return nxt

    def delete_custom_role(self, _ctx: TenantContext, role_id: str) -> bool:
        return self.custom_roles.pop(role_id, None) is not None

    def create_custom_team(self, _ctx: TenantContext, team: Any) -> Any:
        self.custom_teams[team.team_id] = team
        return team

    def list_custom_teams(self, _ctx: TenantContext) -> list[Any]:
        return list(self.custom_teams.values())

    def get_custom_team(self, _ctx: TenantContext, team_id: str) -> Any:
        return self.custom_teams.get(team_id)

    def update_custom_team(self, _ctx: TenantContext, team_id: str, **fields: Any) -> Any:
        from dataclasses import replace

        cur = self.custom_teams[team_id]
        allowed = {k: v for k, v in fields.items() if hasattr(cur, k) and v is not None}
        nxt = replace(cur, **allowed)
        self.custom_teams[team_id] = nxt
        return nxt

    def delete_custom_team(self, _ctx: TenantContext, team_id: str) -> bool:
        return self.custom_teams.pop(team_id, None) is not None

    def create_invite(self, _ctx: TenantContext, invite: Any) -> Any:
        self.invites[invite.invite_id] = invite
        return invite

    def list_invites(self, _ctx: TenantContext, group_id: str) -> list[Any]:
        return [i for i in self.invites.values() if i.group_id == group_id and i.revoked_at is None]

    def revoke_invite(self, _ctx: TenantContext, group_id: str, invite_id: str) -> bool:
        from dataclasses import replace

        inv = self.invites.get(invite_id)
        if not inv or inv.group_id != group_id or inv.revoked_at is not None:
            return False
        self.invites[invite_id] = replace(inv, revoked_at=datetime.now(UTC))
        return True

    def lookup_invite_by_token(self, token: str) -> dict[str, Any] | None:
        inv = next((i for i in self.invites.values() if i.token == token), None)
        if not inv or self.deleted:
            return None
        return {
            "invite": inv,
            "group": self.group,
            "tenant_name": "ACME 组织",
            "is_personal_tenant": False,
            "inviter_name": "Alice",
            "inviter_tenant_role": "org_owner",
            "member_count": len(self.members),
            "agent_count": len(self.agents),
            "member_principal_ids": list(self.members.keys()),
        }

    def consume_invite(self, _ctx: TenantContext, invite_id: str) -> Any:
        from dataclasses import replace

        inv = self.invites.get(invite_id)
        if not inv or inv.revoked_at is not None or inv.expires_at <= datetime.now(UTC):
            return None
        if inv.max_uses is not None and inv.use_count >= inv.max_uses:
            return None
        nxt = replace(inv, use_count=inv.use_count + 1)
        self.invites[invite_id] = nxt
        return nxt

    def list_agents(self, _ctx: TenantContext, _group_id: str) -> list[GroupAgentRecord]:
        return list(self.agents.values())

    def get_agent(self, _ctx: TenantContext, agent_id: str) -> GroupAgentRecord | None:
        return self.agents.get(agent_id)

    def count_active_tasks(self, _ctx: TenantContext, _group_id: str) -> int:
        return sum(1 for t in self.tasks.values() if t.status in ("RUNNING", "WAITING_APPROVAL", "WAITING_INPUT"))

    def create_task(self, _ctx: TenantContext, task: GroupTaskRecord) -> GroupTaskRecord:
        self.tasks[task.task_id] = task
        return task

    def get_task(self, _ctx: TenantContext, task_id: str) -> GroupTaskRecord | None:
        return self.tasks.get(task_id)

    def claim_queued_task(self, _ctx, task_id, *, expected_fencing_token=None):
        task = self.tasks[task_id]
        if task.status != "QUEUED" or expected_fencing_token not in (None, task.fencing_token):
            return None
        claimed = replace(task, status="RUNNING", fencing_token=task.fencing_token + 1)
        self.tasks[task_id] = claimed
        return claimed

    def update_task(
        self,
        _ctx: TenantContext,
        task_id: str,
        *,
        status: GroupTaskStatus | None = None,
        round_count: int | None = None,
        run_id: str | None = None,
        error_message: str | None = None,
        if_not_cancelled: bool = False,
    ) -> GroupTaskRecord:
        cur = self.tasks[task_id]
        if if_not_cancelled and cur.status == "CANCELLED":
            return cur
        updated = replace(
            cur, status=status or cur.status, round_count=round_count if round_count is not None else cur.round_count,
            run_id=run_id or cur.run_id, error_message=error_message or cur.error_message, updated_at=datetime.now(UTC),
        )
        self.tasks[task_id] = updated
        if cur.status == "RUNNING" and status == "COMPLETED":
            successor = updated.next_coordinator([a.agent_id for a in self.agents.values() if a.enabled])
            if successor:
                return replace(updated, queued_successor=self.create_task(_ctx, successor))
        return updated

    def list_message_meta(self, _ctx: TenantContext, _group_id: str, *, node_ids=None) -> dict[str, GroupMessageMeta]:
        return {key: meta for key, meta in self.meta.items() if node_ids is None or key in node_ids}

    def list_reactions(self, _ctx: TenantContext, _group_id: str, *, node_ids=None) -> dict[str, list[Any]]:
        return {}

    def list_messages(self, ctx, branch_id, *, limit):
        return self.messages[-limit:]

    def append_message(self, ctx, node, meta, *, task_id=None, queued_task=None):
        task = self.create_task(ctx, queued_task) if queued_task else None
        if task_id:
            task = self.update_task(ctx, task_id, run_id=node.run_id, status="COMPLETED", if_not_cancelled=True)
            if task.status == "CANCELLED":
                return None, task
        self.meta[node.node_id] = meta
        self.messages.append(node)
        return node, task


class _StubRuns:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.handler: Any = None

    def execute_group_agent_turn(self, ctx: TenantContext, **kwargs: Any) -> tuple[str, str, list[CoordinatorReceipt], str, str | None]:
        self.calls.append(kwargs)
        if self.handler is not None:
            return self.handler(ctx, **kwargs)
        return f"reply from {kwargs['agent'].agent_id}", f"grun_{len(self.calls)}", [], "COMPLETED", None


class _StubEventBus:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def publish_event(self, _tenant_id: str, _channel: str, payload: str) -> None:
        self.events.append(json.loads(payload))


class _StubAudits:
    def append(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def test_broadcast_mentions_route_all_enabled_agents_in_order() -> None:
    agents = [
        _agent("a1", "规划师", role="拆解需求", is_default=False),
        _agent("a2", "工程师", role="编写实现", is_default=True),
        _agent("a3", "审查员", role="风险审查", is_default=False),
        _agent("a4", "停用成员", role="已禁用", enabled=False),
    ]
    for mention in ("@全体 报一下分工", "@团队 同步进度", "@all status"):
        decision = resolve_group_routing(mention, agents)
        assert decision.mode == "direct_mention"
        assert [a.agent_id for a in decision.target_agents] == ["a1", "a2", "a3"]


def test_ordered_mentions_survive_worker_changes_without_duplicate_replies() -> None:
    agents = [
        _agent("a1", "规划师", role="拆解需求"),
        _agent("a2", "工程师", role="编写实现", is_default=True),
        _agent("a3", "审查员", role="风险审查"),
    ]
    repo = _MemGroupRepo(agents, max_concurrency=2, max_collab_rounds=4)
    runs, bus = _StubRuns(), _StubEventBus()
    deliveries = []

    def worker():
        return GroupService(
            repo=repo, tenancy=None, agent_runs=runs, turn=runs.execute_group_agent_turn,
            audits=_StubAudits(), event_bus=bus, dispatch_group=deliveries.append,
        )

    posted = worker().post_message(_ctx(), "grp_1", content="@规划师 @工程师 @审查员 @工程师 依次给出方案")
    assert posted["triggered_agent_ids"] == ["a1", "a2", "a3"]
    assert not runs.calls and len(deliveries) == 1
    for idx, expected in enumerate(posted["triggered_agent_ids"]):
        ref = deliveries[idx]
        token = int(ref["fencing_token"])
        task = worker().execute_queued_task(_ctx(), "grp_1", ref["task_id"], fencing_token=token)
        assert task.status == "COMPLETED" and task.owner_agent_id == expected
        assert task.parent_task_id is None and task.delegation_depth == 0
        assert task.trigger_message_id == posted["message"]["node_id"]
        assert worker().execute_queued_task(_ctx(), "grp_1", ref["task_id"], fencing_token=token) is None
    assert len(deliveries) == 3
    assert [c["agent"].agent_id for c in runs.calls] == ["a1", "a2", "a3"]
    assert "本轮依次发言顺序：规划师 → 工程师 → 审查员，你是第 1/3 位" in runs.calls[0]["agent_instructions"]
    assert "群内其他协作成员：@工程师" in runs.calls[0]["agent_instructions"]
    assert "前序成员（规划师）" in runs.calls[1]["agent_instructions"]
    assert "前序成员（规划师、工程师）" in runs.calls[2]["agent_instructions"]
    assert [m.content for m in repo.messages[1:]] == ["reply from a1", "reply from a2", "reply from a3"]
    events = [e for e in bus.events if e.get("type") == "message_created" and e.get("sender_kind") == "agent"]
    assert [e["node_id"] for e in events] == [m.node_id for m in repo.messages[1:]]


def test_worker_cannot_claim_another_initiators_turn_or_a_session_execution() -> None:
    repo = _MemGroupRepo([_agent("a1", "工程师", is_default=True)])
    runs = _StubRuns()
    svc = GroupService(
        repo=repo, tenancy=None, agent_runs=runs, turn=runs.execute_group_agent_turn,
        audits=_StubAudits(), dispatch_group=lambda ref: None,
    )
    posted = svc.post_message(_ctx(), "grp_1", content="帮我整理资料")
    task_id = posted["tasks"][0]["task_id"]
    task = repo.tasks[task_id]
    for invalid in (
        replace(task, initiator_principal_id="usr_bob"),
        replace(task, parent_task_id="other", delegation_depth=1, payload={"kind": "execution"}),
    ):
        repo.tasks[task_id] = invalid
        assert svc.execute_queued_task(_ctx(), "grp_1", task_id) is None
        assert repo.tasks[task_id].status == "QUEUED"
    assert not runs.calls


def test_only_current_roots_accepted_execution_gets_a_server_acknowledgement() -> None:
    repo = _MemGroupRepo([_agent("a1", "工程师", is_default=True)])
    runs, bus = _StubRuns(), _StubEventBus()
    children = {}

    def dispatch(_ctx, **kwargs):
        root = repo.tasks[kwargs["parent_task_id"]]
        children[root.task_id] = [
            replace(root, task_id="child", parent_task_id=root.task_id, managed_conversation_id="private-session"),
        ]
        return "private-tool-metadata", "grun_1", [], "COMPLETED", None

    store = SimpleNamespace(children=lambda ctx, group_id, root: children.get(root, []))
    svc = GroupService(
        repo=repo, tenancy=None, agent_runs=runs, turn=runs.execute_group_agent_turn, audits=_StubAudits(),
        event_bus=bus, execution_store=store,
    )
    runs.handler = dispatch
    posted = svc.post_message(_ctx(), "grp_1", content="创建审批流")
    first = svc.execute_queued_task(_ctx(), "grp_1", posted["tasks"][0]["task_id"])
    assert first.status == "COMPLETED"
    ack = repo.messages[-1]
    assert ack.content == "已受理 1 项任务。"
    meta = repo.meta[ack.node_id]
    assert meta.reply_to_node_id == posted["message"]["node_id"]
    block, = meta.blocks
    assert block["type"] == "execution_session" and block["task_id"] == "child"
    assert "private-tool-metadata" not in str(bus.events)
    assert "private-session" not in str(bus.events)

    runs.handler = None
    second = svc.post_message(_ctx(), "grp_1", content="你好")
    svc.execute_queued_task(_ctx(), "grp_1", second["tasks"][0]["task_id"])
    assert repo.messages[-1].content == "reply from a1"
    assert not repo.meta[repo.messages[-1].node_id].blocks


def test_status_lookup_never_echoes_model_text_or_private_details_to_the_group() -> None:
    repo = _MemGroupRepo([_agent("a1", "工程师", is_default=True)])
    runs, bus = _StubRuns(), _StubEventBus()
    receipt = CoordinatorReceipt(
        name="inspect_managed_session", ok=True,
        resources=({"type": "conversation", "id": "private-session"},),
    )
    runs.handler = lambda _ctx, **kw: ("完成，private-session", "grun_status", [receipt], "COMPLETED", None)
    svc = GroupService(
        repo=repo, tenancy=None, agent_runs=runs, turn=runs.execute_group_agent_turn,
        audits=_StubAudits(), event_bus=bus,
    )
    projected = []

    def locators(ctx, group, root, receipts):
        projected.extend(receipts)
        return [{"type": "execution_session", "block_id": "safe-block"}]

    svc.blocks.locators = locators
    posted = svc.post_message(_ctx(), "grp_1", content="查进度")
    task = svc.execute_queued_task(_ctx(), "grp_1", posted["tasks"][0]["task_id"])
    assert task.status == "COMPLETED"
    assert repo.messages[-1].content == "已查询执行会话状态。"
    assert "private-session" not in str(repo.messages) + str(bus.events)
    assert projected == [receipt]
    assert repo.meta[repo.messages[-1].node_id].blocks == [{"type": "execution_session", "block_id": "safe-block"}]


def test_trusted_tools_record_only_server_returned_references_and_failed_attempts(tmp_path) -> None:
    from langchain_core.tools import tool

    from packages.platform_core.application.coordinator_tools import CoordinatorTool

    scope = RuntimeScope(
        tenant_id="ten_1", principal_id="usr_alice", workspace_id="ws_1", conversation_id="conv_g1",
        branch_id="br_g1", runtime_thread_id="th_1", run_id="run_1", workspace_root=tmp_path,
        execution_source="group", execution_role="group_coordinator", agent_id="a1",
    )
    receipts = []

    @tool
    def get_workflow_run(workflow_run_id: str) -> str:
        """Read workflow metadata."""
        if workflow_run_id == "revoked":
            raise PermissionError("private-error")
        return json.dumps({
            "workflow_id": "workflow", "workflow_run_id": "trusted-id", "status": "RUNNING", "output": "private",
        })

    operation = CoordinatorTool(scope, get_workflow_run, lambda name: None, on_result=receipts.append)
    operation.invoke({"workflow_run_id": "model-chosen-id"})
    assert receipts[0].ok and receipts[0].name == "get_workflow_run"
    assert receipts[0].resources == ({"type": "workflow_run", "id": "trusted-id", "workflow_id": "workflow"},)
    assert "error" in operation.invoke({"workflow_run_id": "revoked"})
    operation.invoke({})
    assert len(receipts) == 3
    assert all(not item.ok and not item.resources for item in receipts[1:])
    assert "private" not in repr(receipts) and "model-chosen" not in repr(receipts)


def test_only_active_roots_can_dispatch_within_round_depth_and_dependency_limits() -> None:
    from packages.platform_core.domain.conversations import RunConflictError
    from packages.platform_core.domain.group_execution import check_plan

    repo = _MemGroupRepo([_agent("a1", "工程师", is_default=True)])
    runs = _StubRuns()
    svc = GroupService(repo=repo, tenancy=None, agent_runs=runs, turn=runs.execute_group_agent_turn, audits=_StubAudits())
    posted = svc.post_message(_ctx(), "grp_1", content="整理资料")
    root = repo.claim_queued_task(_ctx(), posted["tasks"][0]["task_id"])
    child = replace(
        root, task_id="child", parent_task_id=root.task_id, delegation_depth=1, round_count=2,
        payload={"kind": "execution", "depends_on": [], "token_budget": 100},
    )
    check_plan(repo.group, root, [], child)
    for parent, assignment in (
        (child, replace(child, task_id="recursive", parent_task_id=child.task_id)),
        (replace(root, status="CANCELLED"), child),
        (root, replace(child, delegation_depth=repo.group.max_delegation_depth + 1)),
        (root, replace(child, round_count=repo.group.max_collab_rounds + 1)),
        (root, replace(child, payload={**child.payload, "depends_on": ["another-root-task"]})),
    ):
        with pytest.raises(RunConflictError):
            check_plan(repo.group, parent, [], assignment)


def test_coordinator_output_is_never_published_by_terminal_run_event(tmp_path) -> None:
    from agent.runtime.contracts import RunResult

    from packages.runtime_adapter.event_projector import PresentationProjector

    scope = RuntimeScope(
        tenant_id="ten_1", principal_id="usr_alice", workspace_id="ws_1", conversation_id="conv_g1",
        branch_id="br_g1", runtime_thread_id="th_1", run_id="run_1", workspace_root=tmp_path,
        execution_source="group", execution_role="group_coordinator", agent_id="a1",
    )
    result = RunResult(status="completed", output="private-tool-metadata")
    event = PresentationProjector(scope).on_run_result(result)
    assert event.payload["status"] == "COMPLETED"
    assert "private-tool-metadata" not in str(event.payload)
    executor = PresentationProjector(replace(scope, execution_role="session_executor"))
    assert executor.on_run_result(result).payload["output"] == "private-tool-metadata"


def test_silent_no_reply_does_not_post_synthetic_placeholder() -> None:
    agents = [_agent("a1", "工程师", is_default=True)]
    repo = _MemGroupRepo(agents)
    runs = _StubRuns()
    runs.handler = lambda _ctx, **_kw: ("[NO_REPLY]", "grun_silent", [], "COMPLETED", None)
    svc = GroupService(repo=repo, tenancy=None, agent_runs=runs, turn=runs.execute_group_agent_turn, audits=_StubAudits())

    res = svc.post_message(_ctx(), "grp_1", content="好的收到")
    assert res["tasks"][0]["status"] == "QUEUED" and not runs.calls
    task = svc.execute_queued_task(_ctx(), "grp_1", res["tasks"][0]["task_id"])
    assert task.status == "COMPLETED" and len(runs.calls) == 1
    # Only the user message was appended, zero synthetic "已完成处理。" bubble
    assert len(repo.messages) == 1


def test_workflow_capability_provider_summaries_intervention_and_workspace_isolation() -> None:
    now = datetime.now(UTC)

    class _FakeWorkflow:
        def __init__(self, wid: str, ws: str, name: str) -> None:
            self.workflow_id = wid
            self.workspace_id = ws
            self.name = name
            self.description = "desc"
            self.latest_version_num = 1
            self.published_version_id = "wfv_1"
            self.draft_dsl = {"nodes": [{"id": "n1", "type": "input"}]}

    class _FakeRun:
        def __init__(self, rid: str, wid: str, ws: str, status: WorkflowRunStatus) -> None:
            self.workflow_run_id = rid
            self.workflow_id = wid
            self.workspace_id = ws
            self.status = status
            self.trigger_type = "manual"
            self.error_message = "boom" if status == WorkflowRunStatus.FAILED else None
            self.outputs = {}
            self.started_at = now
            self.completed_at = None
            self.created_at = now

    class _FakeWorkflowService:
        def __init__(self) -> None:
            self.wfs = {
                "wf_same": _FakeWorkflow("wf_same", "ws_1", "同空间研报流"),
                "wf_other": _FakeWorkflow("wf_other", "ws_other", "其他空间流"),
            }
            self.runs = {
                "wfr_1": _FakeRun("wfr_1", "wf_same", "ws_1", WorkflowRunStatus.WAITING_INPUT),
                "wfr_other": _FakeRun("wfr_other", "wf_other", "ws_other", WorkflowRunStatus.FAILED),
            }
            self.reviewed: list[tuple[str, str, bool]] = []
            self.resumed: list[str] = []

        def list_workflow_summaries(self, _ctx: TenantContext, *, workspace_id: str | None = None):
            return [
                {
                    "workflow": wf,
                    "definition_status": "published",
                    "node_count": 1,
                    "trigger_type": "manual",
                    "schedule_status": "none",
                    "cron_expr": None,
                    "latest_run_id": "wfr_1",
                    "latest_run_status": "WAITING_INPUT",
                    "latest_run_at": now.isoformat(),
                    "active_run_count": 1,
                    "waiting_human_count": 1,
                }
                for wf in self.wfs.values()
                if wf.workspace_id == workspace_id
            ]

        def get_workflow(self, _ctx: TenantContext, wid: str):
            return self.wfs[wid]

        def list_runs(self, _ctx: TenantContext, wid: str, *, limit: int = 30):
            return [r for r in self.runs.values() if r.workflow_id == wid][:limit]

        def get_run(self, _ctx: TenantContext, rid: str):
            return self.runs[rid]

        def resume_run(self, _ctx: TenantContext, rid: str, *, retry_failed: bool = True, execute_inline: bool = False):
            del retry_failed, execute_inline
            self.resumed.append(rid)
            r = self.runs[rid]
            r.status = WorkflowRunStatus.RUNNING
            return r

        def respond_human_review(
            self,
            _ctx: TenantContext,
            rid: str,
            node_id: str,
            *,
            approved: bool = True,
            action: str | None = None,
            values: dict[str, Any] | None = None,
            comment: str = "",
            execute_inline: bool = False,
        ):
            del action, values, comment, execute_inline
            self.reviewed.append((rid, node_id, approved))
            r = self.runs[rid]
            r.status = WorkflowRunStatus.COMPLETED
            return r

    wf_svc = _FakeWorkflowService()
    provider = WorkflowCapabilityProvider(
        workflow_service=wf_svc,
        workspace_id="ws_1",
        project_id=None,
        conversation_id="conv_g1",
        branch_id="br_g1",
        resolve_context=lambda _p, _t: _ctx(),
        restrict_to_workspace=True,
        attach_source_conversation=False,
    )
    scope = RuntimeScope(
        tenant_id="ten_1",
        principal_id="usr_alice",
        workspace_id="ws_1",
        conversation_id="conv_g1",
        branch_id="br_g1",
        runtime_thread_id="th_1",
        run_id="run_1",
        workspace_root=Path("/tmp"),
    )
    assert provider.pre_discovery_hint(scope) is None
    tools = {t.name: t for t in provider.build_tools(scope, None)}  # type: ignore[arg-type]

    # 1) discover_workflows returns rich status summary scoped to ws_1 only
    disc = json.loads(tools["discover_workflows"].invoke({"query": ""}))
    assert len(disc["workflows"]) == 1
    assert disc["workflows"][0]["latest_run_status"] == "WAITING_INPUT"
    assert disc["workflows"][0]["waiting_human_count"] == 1

    # 2) Cross-workspace workflow inspect/run access is blocked!
    cross = json.loads(tools["inspect_workflow"].invoke({"workflow_id": "wf_other"}))
    assert cross["status"] == "error"
    cross_run = json.loads(tools["resume_workflow_run"].invoke({"workflow_run_id": "wfr_other"}))
    assert cross_run["status"] == "error"

    # 3) Same-workspace list_workflow_runs, respond_workflow_human_review, resume_workflow_run work!
    runs_resp = json.loads(tools["list_workflow_runs"].invoke({"workflow_id": "wf_same", "limit": 5}))
    assert runs_resp["runs"][0]["workflow_run_id"] == "wfr_1"

    rev_resp = json.loads(
        tools["respond_workflow_human_review"].invoke(
            {"workflow_run_id": "wfr_1", "node_id": "review_1", "approved": True, "comment": "通过"}
        )
    )
    assert rev_resp["status"] == "COMPLETED"
    assert wf_svc.reviewed == [("wfr_1", "review_1", True)]

    res_resp = json.loads(tools["resume_workflow_run"].invoke({"workflow_run_id": "wfr_1", "retry_failed": True}))
    assert res_resp["status"] == "RUNNING"
    assert wf_svc.resumed == ["wfr_1"]


def test_custom_roles_custom_teams_apply_and_crud() -> None:
    repo = _MemGroupRepo([])
    svc = GroupService(
        repo=repo,  # type: ignore[arg-type]
        tenancy=SimpleNamespace(),
        agent_runs=_StubRuns(),
        turn=lambda **_kw: ("", "run_1", [], "th_1", None),
        audits=SimpleNamespace(append=lambda *_a, **_k: None),
    )
    ctx = _ctx()

    # 1. Create a reusable custom role
    custom_role = svc.create_custom_role(ctx, name="法务顾问", role_description="审查合同条款与合规风险")
    assert custom_role.name == "法务顾问"

    # 2. Create a custom team combining self-built custom role + public preset roles
    team = svc.create_custom_team(
        ctx,
        name="法务合规专班",
        goal="合同与合规联合审查",
        member_roles=[
            {"source": "custom", "role_id": custom_role.role_id},
            {"source": "public", "role_id": "researcher"},
            {"source": "public", "role_id": "reviewer"},
        ],
        default_role_id=custom_role.role_id,
    )
    presets = svc.list_presets(ctx)
    assert len(presets["custom_roles"]) == 1
    assert len(presets["custom_teams"]) == 1
    assert presets["custom_teams"][0]["role_names"] == ["法务顾问", "研究员", "审查员"]

    # 3. Apply custom team to group -> creates all 3 agents and sets default responder
    applied = svc.apply_team_preset(ctx, "grp_1", team.team_id)
    assert {a.name for a in applied} == {"法务顾问", "研究员", "审查员"}
    default_agent = next(a for a in applied if a.is_default)
    assert default_agent.name == "法务顾问"

    # 4. Update & delete custom team
    updated = svc.update_custom_team(
        ctx,
        team.team_id,
        name="法务快审组",
        member_roles=[
            {"source": "custom", "role_id": custom_role.role_id},
            {"source": "public", "role_id": "reviewer"},
        ],
    )
    assert updated.name == "法务快审组"
    assert len(updated.member_roles) == 2
    assert svc.delete_custom_team(ctx, team.team_id) is True
    assert svc.list_custom_teams(ctx) == []


def test_group_invite_link_kick_and_creator_only_dissolve() -> None:
    from packages.platform_core.domain.identity import AuthorizationError, Principal
    from packages.platform_core.domain.tenancy import Membership

    repo = _MemGroupRepo([])
    bob_membership = Membership(tenant_id="ten_1", principal_id="usr_bob", role=TenantRole.MEMBER)
    tenancy = SimpleNamespace(
        _tenants=SimpleNamespace(
            get_membership=lambda tid, pid: bob_membership if (tid == "ten_1" and pid == "usr_bob") else None
        )
    )
    svc = GroupService(
        repo=repo,  # type: ignore[arg-type]
        tenancy=tenancy,
        agent_runs=_StubRuns(),
        turn=lambda **_kw: ("", "run_1", [], "th_1", None),
        audits=SimpleNamespace(append=lambda *_a, **_k: None),
    )
    alice_ctx = _ctx()
    bob_principal = Principal(principal_id="usr_bob", email="bob@example.com", display_name="Bob", oidc_subject="sub_bob")

    # 1. Creator generates shareable invite link
    inv = svc.create_invite(alice_ctx, "grp_1")
    # Calling again reuses active invite
    inv_reused = svc.create_invite(alice_ctx, "grp_1")
    assert inv_reused.invite_id == inv.invite_id

    # 2. Bob previews & accepts invite -> becomes a group member
    preview = svc.preview_invite(bob_principal, inv.token)
    assert preview["can_join"] is True
    assert preview["already_member"] is False
    accepted = svc.accept_invite(bob_principal, inv.token)
    assert accepted["joined"] is True
    assert "usr_bob" in repo.members

    # 3. Non-creator (Bob) CANNOT dissolve the group
    bob_ctx = TenantContext(tenant_id="ten_1", principal_id="usr_bob", role=TenantRole.MEMBER)
    with pytest.raises(AuthorizationError):
        svc.dissolve_group(bob_ctx, "grp_1")

    # 4. Creator CANNOT be kicked via remove_member, but CAN kick Bob
    with pytest.raises(ValueError):
        svc.remove_member(alice_ctx, "grp_1", "usr_alice")
    assert svc.remove_member(alice_ctx, "grp_1", "usr_bob") is True
    assert "usr_bob" not in repo.members

    # 5. Creator CAN dissolve the group
    assert svc.dissolve_group(alice_ctx, "grp_1") is True
    assert repo.deleted is True
