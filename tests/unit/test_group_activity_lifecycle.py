"""Unit tests for Group Activity real trace projection, lifecycle guards, and cross-group isolation."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from packages.contracts.runtime import PlatformRunStatus, PresentationEvent, PresentationEventType
from packages.platform_core.application.group_service import GroupService
from packages.platform_core.domain.groups import (
    GroupAgentRecord,
    GroupMemberRecord,
    GroupMessageMeta,
    GroupRecord,
    GroupTaskRecord,
    GroupTaskStatus,
)
from packages.platform_core.domain.identity import ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole


def _ctx(tenant_id: str = "ten_1", principal_id: str = "usr_alice") -> TenantContext:
    return TenantContext(tenant_id=tenant_id, principal_id=principal_id, role=TenantRole.MEMBER)


class _StubGroupRepo:
    def __init__(self) -> None:
        now = datetime.now(UTC)
        self.groups: dict[str, GroupRecord] = {
            "grp_a": GroupRecord(
                group_id="grp_a",
                tenant_id="ten_1",
                workspace_id="ws_1",
                conversation_id="conv_a",
                default_branch_id="br_a",
                name="群A",
                description="",
                default_agent_id="gag_1",
                knowledge_space_ids=[],
                connector_ids=[],
                max_collab_rounds=4,
                max_concurrency=3,
                max_delegation_depth=2,
                token_budget=120000,
                archived=False,
                created_by="usr_alice",
                created_at=now,
                updated_at=now,
            ),
            "grp_b": GroupRecord(
                group_id="grp_b",
                tenant_id="ten_1",
                workspace_id="ws_1",
                conversation_id="conv_b",
                default_branch_id="br_b",
                name="群B",
                description="",
                default_agent_id=None,
                knowledge_space_ids=[],
                connector_ids=[],
                max_collab_rounds=4,
                max_concurrency=3,
                max_delegation_depth=2,
                token_budget=120000,
                archived=False,
                created_by="usr_alice",
                created_at=now,
                updated_at=now,
            ),
        }
        self.members: dict[tuple[str, str], GroupMemberRecord] = {
            ("grp_a", "usr_alice"): GroupMemberRecord(
                group_id="grp_a",
                tenant_id="ten_1",
                principal_id="usr_alice",
                role="owner",
                display_name="Alice",
                email="alice@example.com",
                joined_at=now,
            ),
            ("grp_b", "usr_alice"): GroupMemberRecord(
                group_id="grp_b",
                tenant_id="ten_1",
                principal_id="usr_alice",
                role="owner",
                display_name="Alice",
                email="alice@example.com",
                joined_at=now,
            ),
        }
        self.agents: dict[str, GroupAgentRecord] = {
            "gag_1": GroupAgentRecord(
                agent_id="gag_1",
                tenant_id="ten_1",
                group_id="grp_a",
                name="研究员",
                avatar="bot",
                role_description="检索与核查",
                model_id="default",
                skill_ids=[],
                connector_ids=[],
                knowledge_space_ids=[],
                max_tokens=60000,
                is_default=True,
                enabled=True,
                created_at=now,
                updated_at=now,
            )
        }
        self.tasks: dict[str, GroupTaskRecord] = {}
        self.meta: dict[str, GroupMessageMeta] = {}

    def get_group(self, _ctx: TenantContext, group_id: str) -> GroupRecord | None:
        return self.groups.get(group_id)

    def get_member(self, _ctx: TenantContext, group_id: str, principal_id: str) -> GroupMemberRecord | None:
        return self.members.get((group_id, principal_id))

    def list_agents(self, _ctx: TenantContext, group_id: str) -> list[GroupAgentRecord]:
        return [a for a in self.agents.values() if a.group_id == group_id]

    def count_active_tasks(self, _ctx: TenantContext, group_id: str) -> int:
        return sum(
            1
            for t in self.tasks.values()
            if t.group_id == group_id and t.status in ("RUNNING", "WAITING_APPROVAL", "WAITING_INPUT")
        )

    def create_task(self, _ctx: TenantContext, task: GroupTaskRecord) -> GroupTaskRecord:
        self.tasks[task.task_id] = task
        return task

    def get_task(self, _ctx: TenantContext, task_id: str) -> GroupTaskRecord | None:
        return self.tasks.get(task_id)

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
        updated = GroupTaskRecord(
            task_id=cur.task_id,
            tenant_id=cur.tenant_id,
            group_id=cur.group_id,
            trigger_message_id=cur.trigger_message_id,
            initiator_principal_id=cur.initiator_principal_id,
            owner_agent_id=cur.owner_agent_id,
            parent_task_id=cur.parent_task_id,
            status=status or cur.status,
            round_count=round_count if round_count is not None else cur.round_count,
            delegation_depth=cur.delegation_depth,
            max_rounds=cur.max_rounds,
            max_depth=cur.max_depth,
            run_id=run_id if run_id is not None else cur.run_id,
            error_message=error_message if error_message is not None else cur.error_message,
            created_at=cur.created_at,
            updated_at=datetime.now(UTC),
        )
        self.tasks[task_id] = updated
        return updated

    def list_tasks_page(
        self, _ctx: TenantContext, group_id: str, *, limit: int = 30, offset: int = 0
    ) -> tuple[list[GroupTaskRecord], bool]:
        all_items = [t for t in self.tasks.values() if t.group_id == group_id]
        active = [t for t in all_items if t.status in ("RUNNING", "WAITING_APPROVAL", "WAITING_INPUT")]
        history = [t for t in all_items if t.status not in ("RUNNING", "WAITING_APPROVAL", "WAITING_INPUT")]
        page_hist = history[offset : offset + limit]
        has_more = len(history) > offset + limit
        return (active + page_hist if offset == 0 else page_hist), has_more

    def list_message_meta(self, _ctx: TenantContext, _group_id: str) -> list[GroupMessageMeta]:
        return list(self.meta.values())

    def list_reactions(self, _ctx: TenantContext, _group_id: str) -> dict[str, list[Any]]:
        return {}

    def put_message_meta(self, _ctx: TenantContext, meta: GroupMessageMeta) -> GroupMessageMeta:
        self.meta[meta.node_id] = meta
        return meta


class _StubAgentRuns:
    def __init__(self) -> None:
        self.run_conv: dict[str, str] = {}
        self.run_events: dict[str, list[PresentationEvent]] = {}
        self.turn_impl: Any = None
        self.appended_messages: list[str] = []

    def list_group_branch_messages(self, _ctx: TenantContext, _branch_id: str, *, limit: int = 200) -> list[Any]:
        return []

    def append_group_message(self, _ctx: TenantContext, **kwargs: Any) -> Any:
        nid = f"msg_{len(self.appended_messages) + 1}"
        self.appended_messages.append(nid)
        return type("Node", (), {"node_id": nid, "branch_id": kwargs["branch_id"], "role": kwargs["role"], "content": kwargs["content"], "created_at": datetime.now(UTC)})()

    def list_group_run_events(
        self, _ctx: TenantContext, run_id: str, *, expected_conversation_id: str
    ) -> list[PresentationEvent]:
        if self.run_conv.get(run_id) != expected_conversation_id:
            return []
        return self.run_events.get(run_id, [])

    def execute_group_agent_turn(
        self,
        ctx: TenantContext,
        *,
        on_run_created: Any = None,
        on_activity_event: Any = None,
        **kwargs: Any,
    ) -> tuple[str, str, list[str], str, str | None]:
        return self.turn_impl(ctx, on_run_created=on_run_created, on_activity_event=on_activity_event, **kwargs)


class _StubAudits:
    def append(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def test_failed_run_not_marked_completed_and_early_run_binding() -> None:
    repo = _StubGroupRepo()
    runs = _StubAgentRuns()
    bound_during_turn: list[str | None] = []

    def _failing_turn(_ctx: TenantContext, *, on_run_created: Any = None, **_kwargs: Any):
        assert on_run_created is not None
        on_run_created("grun_early_1")
        # Verify task.run_id is ALREADY bound before turn completes!
        t = next(iter(repo.tasks.values()))
        bound_during_turn.append(t.run_id)
        return "", "grun_early_1", [], "FAILED", "上游模型超时"

    runs.turn_impl = _failing_turn
    svc = GroupService(repo=repo, tenancy=None, agent_runs=runs, identity=None, audits=_StubAudits())
    ctx = _ctx()
    task, reply = svc._execute_agent_for_group(
        ctx,
        group=repo.groups["grp_a"],
        agent=repo.agents["gag_1"],
        trigger_message_id="m_trigger",
        reply_to_node_id=None,
        prompt="检查日志",
        parent_task_id=None,
        round_count=1,
        delegation_depth=0,
        proactive=False,
    )
    assert bound_during_turn == ["grun_early_1"]
    assert task.status == "FAILED"
    assert task.run_id == "grun_early_1"
    assert task.error_message == "上游模型超时"
    assert reply is None
    assert runs.appended_messages == []


def test_cancelled_task_not_overwritten_by_late_completion() -> None:
    repo = _StubGroupRepo()
    runs = _StubAgentRuns()

    def _turn_cancelled_midflight(_ctx: TenantContext, *, on_run_created: Any = None, **_kwargs: Any):
        on_run_created("grun_cancel_1")
        t = next(iter(repo.tasks.values()))
        # User clicks Stop while turn is running
        repo.update_task(_ctx, t.task_id, status="CANCELLED")
        return "迟到的回复", "grun_cancel_1", [], "COMPLETED", None

    runs.turn_impl = _turn_cancelled_midflight
    svc = GroupService(repo=repo, tenancy=None, agent_runs=runs, identity=None, audits=_StubAudits())
    task, reply = svc._execute_agent_for_group(
        _ctx(),
        group=repo.groups["grp_a"],
        agent=repo.agents["gag_1"],
        trigger_message_id="m_trigger",
        reply_to_node_id=None,
        prompt="分析数据",
        parent_task_id=None,
        round_count=1,
        delegation_depth=0,
        proactive=False,
    )
    assert task.status == "CANCELLED"
    assert reply is None
    assert runs.appended_messages == []


def test_real_trace_projection_and_cross_group_isolation() -> None:
    repo = _StubGroupRepo()
    runs = _StubAgentRuns()
    now = datetime.now(UTC)

    t_a = GroupTaskRecord(
        task_id="gtk_a1",
        tenant_id="ten_1",
        group_id="grp_a",
        trigger_message_id="m1",
        initiator_principal_id="usr_alice",
        owner_agent_id="gag_1",
        parent_task_id=None,
        status="COMPLETED",
        round_count=1,
        delegation_depth=0,
        max_rounds=4,
        max_depth=2,
        run_id="grun_a1",
        error_message=None,
        created_at=now,
        updated_at=now,
    )
    repo.tasks["gtk_a1"] = t_a
    runs.run_conv["grun_a1"] = "conv_a"
    runs.run_events["grun_a1"] = [
        PresentationEvent(
            event_id="evt_1",
            schema_version="1.0",
            tenant_id="ten_1",
            conversation_id="conv_a",
            branch_id="br_a",
            run_id="grun_a1",
            sequence=1,
            event_type=PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
            payload={"step_id": "read_1", "summary": "已阅读 3 个文件", "status": "completed"},
            timestamp=now,
        ),
        PresentationEvent(
            event_id="evt_2",
            schema_version="1.0",
            tenant_id="ten_1",
            conversation_id="conv_a",
            branch_id="br_a",
            run_id="grun_a1",
            sequence=2,
            event_type=PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
            payload={"step_id": "web_1", "summary": "已检索 6 个网页来源", "status": "completed"},
            timestamp=now,
        ),
    ]

    svc = GroupService(repo=repo, tenancy=None, agent_runs=runs, identity=None, audits=_StubAudits())
    ctx = _ctx()

    enriched, has_more = svc.list_tasks_enriched(ctx, "grp_a")
    assert has_more is False
    assert enriched[0]["latest_summary"] == "已检索 6 个网页来源"
    assert enriched[0]["has_trace"] is True

    trace = svc.get_task_trace(ctx, "grp_a", "gtk_a1")
    assert trace["has_trace"] is True
    assert [s["summary"] for s in trace["steps"]] == ["已阅读 3 个文件", "已检索 6 个网页来源"]

    # Cross-group isolation: grp_b MUST NOT be able to read grp_a's task trace!
    with pytest.raises(ResourceNotFoundError):
        svc.get_task_trace(ctx, "grp_b", "gtk_a1")
