"""Coordinator delivery, shutdown and recovery against the real PostgreSQL queue."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

import pytest

from packages.contracts.runtime import PlatformRunStatus
from packages.platform_core.domain.conversations import RunCommandType, RunConflictError, RunRecord
from packages.platform_core.domain.tenancy import ProjectRole
from tests.integration import test_group_execution

team = test_group_execution.team

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("reply", ["@旁观者 请接手", "[NO_REPLY]"])
def test_ordered_turn_survives_crash_after_completion_before_dispatch(team, monkeypatch, reply):
    c, ctx, gid = team.container, team.ctx, team.group.group_id
    groups = c.group_service
    groups.add_agent(ctx, gid, name="旁观者")
    posted = groups.post_message(ctx, gid, content="@统筹 @文档 请依次回复", idempotency_key="ordered")
    assert posted["triggered_agent_ids"] == [team.bot, team.executor]
    first = posted["tasks"][0]["task_id"]

    class WorkerStopped(BaseException):
        pass

    def interrupt(task):
        if task.status == "COMPLETED":
            raise WorkerStopped

    monkeypatch.setattr(groups, "_turn", lambda *a, **kw: (reply, None, [], "COMPLETED", None))
    monkeypatch.setattr(groups, "_notify_task", interrupt)
    with pytest.raises(WorkerStopped):
        groups.execute_queued_task(ctx, gid, first)
    assert c.groups.get_task(ctx, first).status == "COMPLETED"
    with pytest.raises(RunConflictError):
        groups.post_message(team.peer, gid, content="抢占名额")
    c.db.execute(ctx, "UPDATE collab.group_tasks SET updated_at=now()-interval '1 hour' WHERE group_id=:gid", gid=gid)
    successor, = c.groups.list_orphaned_queued_tasks(ctx)
    assert successor.owner_agent_id == team.executor
    assert successor.trigger_message_id == posted["message"]["node_id"]
    assert groups.execute_queued_task(ctx, gid, first) is None
    assert c.groups.list_orphaned_queued_tasks(ctx) == []


def test_recovered_acknowledgement_hands_off_once_to_next_enabled_agent(team):
    c, ctx, gid = team.container, team.ctx, team.group.group_id
    groups = c.group_service
    paused = groups.add_agent(ctx, gid, name="审核")
    post = groups.post_message(ctx, gid, content="@统筹 @审核 @文档 请依次处理")
    root = post["tasks"][0]["task_id"]
    assert c.groups.claim_queued_task(ctx, root)
    replace(team, root=root).dispatch("accepted")
    c.db.execute(ctx, "UPDATE collab.group_tasks SET updated_at=now()-interval '1 hour' WHERE task_id=:tid", tid=root)
    assert c.groups.reconcile_orphaned_tasks(ctx) == 1
    assert c.groups.get_task(ctx, root).payload["dispatch_pending"]
    with pytest.raises(RunConflictError):
        groups.post_message(team.peer, gid, content="抢占受理中的名额")

    c.groups.update_agent(ctx, paused.agent_id, enabled=False)
    groups.executions.reconcile(ctx)
    groups.executions.reconcile(ctx)
    assert c.groups.update_task(ctx, root, status="COMPLETED").queued_successor is None
    successor, = [t for t in c.groups.list_tasks(ctx, gid) if t.status == "QUEUED"]
    assert successor.owner_agent_id == team.executor
    assert successor.trigger_message_id == post["message"]["node_id"]
    assert set(successor.payload) == {"kind", "prompt", "quoted_node_id", "turn_agent_ids"}
    c.groups.cancel_active_tasks(ctx, gid)
    assert groups.execute_queued_task(ctx, gid, successor.task_id) is None


def test_duplicate_post_commits_one_human_node_and_one_coordinator(team):
    c, ctx, gid = team.container, team.ctx, team.group.group_id
    groups = c.group_service
    deliveries = []
    groups._dispatch_group = deliveries.append
    barrier = Barrier(2)

    def post(_):
        barrier.wait(timeout=5)
        return groups.post_message(ctx, gid, content="再来一份", idempotency_key="retry")

    with ThreadPoolExecutor(2) as pool:
        first, again = pool.map(post, range(2))
    assert first["message"] == again["message"]
    assert first["tasks"] == again["tasks"] and len(first["tasks"]) == len(deliveries) == 1
    with pytest.raises(RunConflictError):
        groups.post_message(ctx, gid, content="不同内容", idempotency_key="retry")
    with pytest.raises(RunConflictError):
        groups.post_message(ctx, gid, content="已达并发限制")
    assert len(groups.list_messages(ctx, gid)) == 2
    tid = first["tasks"][0]["task_id"]
    task = c.groups.get_task(ctx, tid)
    assert c.groups.claim_queued_task(team.peer, tid) is None
    assert c.groups.claim_queued_task(ctx, tid, expected_fencing_token=0) is None
    with pytest.raises(RunConflictError):
        c.groups.create_task(ctx, replace(task, payload={}))
    c.db.execute(ctx, "UPDATE collab.group_tasks SET payload='{}', updated_at=now()-interval '1 hour' WHERE task_id=:tid", tid=tid)
    assert c.groups.claim_queued_task(ctx, tid) is None
    assert c.groups.list_orphaned_queued_tasks(ctx) == []


def test_group_stop_fences_own_plan_and_commands_only_own_run(team):
    c, ctx, gid = team.container, team.ctx, team.group.group_id
    groups = c.group_service
    active = team.dispatch("A")
    waiting = team.dispatch("B", depends_on_task_ids=[active["task_id"]])
    run_id = active["run_id"]
    c.runs.update_run_state(ctx, run_id, status=PlatformRunStatus.RUNNING)
    peer = groups.post_message(team.peer, gid, content="另一位成员")["tasks"][0]["task_id"]
    current = c.agent_run_service.takeover_conversation(
        ctx, active["conversation_id"], expected_version=active["control_version"],
    )
    groups.stop_active_tasks(ctx, gid)
    assert c.groups.get_task(team.peer, peer).status == "QUEUED"
    assert c.groups.get_task(ctx, team.root).status == "CANCELLED"
    assert c.groups.get_task(ctx, waiting["task_id"]).status == "CANCELLED"
    assert c.groups.get_task(ctx, active["task_id"]).status == "RUNNING"
    groups.stop_active_tasks(ctx, gid)
    command, = c.runs.controls(ctx, run_id)
    assert command.command_type == RunCommandType.CANCEL
    assert command.payload["_control_version"] == current.control_version
    assert c.runs.get_run(ctx, run_id).completed_at is None
    assert len(team.deliveries) == 1


def test_stop_after_acknowledgement_finds_assignment_waiting_on_workflow(team):
    c, ctx, gid = team.container, team.ctx, team.group.group_id
    active = team.dispatch("workflow", expected_output="workflow_run")
    c.groups.update_task(ctx, team.root, status="COMPLETED")
    c.runs.update_run_state(ctx, active["run_id"], status=PlatformRunStatus.COMPLETED, completed=True)

    stopped = c.groups.cancel_active_tasks(ctx, gid)
    assert active["task_id"] in {t.task_id for t in stopped if t.status == "RUNNING"}
    root = c.groups.get_task(ctx, team.root)
    assert root.status == "COMPLETED" and root.payload.get("cancel_requested") is True
    assert root.payload["report_pending"] is True
    assert c.runs.get_run(ctx, active["run_id"]).status == PlatformRunStatus.COMPLETED


@pytest.mark.parametrize("scope", ["group", "self", "organization", "project"])
def test_revoking_membership_releases_only_that_members_assignments(team, scope):
    c, ctx, peer = team.container, team.ctx, team.peer
    groups, tenancy, pid = c.group_service, c.tenancy_service, peer.principal_id
    workspace = tenancy.create_team_workspace(ctx, name="协作空间")
    project = tenancy.create_project(ctx, workspace_id=workspace.workspace_id, name="项目权限")
    tenancy.add_project_member(ctx, project_id=project.project_id, target_principal_id=pid, role=ProjectRole.EDITOR)
    group = groups.create_group(ctx, name="项目群", project_id=project.project_id, member_principal_ids=[pid])
    gid = group.group_id
    bot = groups.add_agent(ctx, gid, name="统筹", role_description="派发", is_default=True)
    executor = groups.add_agent(ctx, gid, name="文档", role_description="整理")
    own = groups.post_message(ctx, gid, content="另一位成员")["tasks"][0]["task_id"]
    peer_root = groups.post_message(peer, gid, content="成员任务")["tasks"][0]["task_id"]
    assert c.groups.claim_queued_task(peer, peer_root)
    member = replace(team, ctx=peer, root=peer_root, group=group, bot=bot.agent_id, executor=executor.agent_id)
    active = member.dispatch("active")
    waiting = member.dispatch("dependent", depends_on_task_ids=[active["task_id"]])
    assert active["run_id"] and waiting["run_id"] is None

    if scope == "project":
        assert tenancy.remove_project_member(ctx, project_id=project.project_id, target_principal_id=pid)
    else:
        if scope == "organization":
            assert tenancy.remove_member(ctx, target_principal_id=pid)["removed"]
            tenancy.add_member(ctx, target_principal_id=pid)
        else:
            assert groups.remove_member(peer if scope == "self" else ctx, gid, pid)
        assert c.runs.get_run(peer, active["run_id"]) is None
    if scope in {"organization", "project"}:
        tenancy.add_project_member(ctx, project_id=project.project_id, target_principal_id=pid, role=ProjectRole.EDITOR)
    if scope != "project":
        groups.invite_member(ctx, gid, principal_id=pid)

    root = c.groups.get_task(peer, peer_root)
    assert root.status == "CANCELLED" and not root.payload.get("report_pending")
    assert c.groups.get_task(peer, active["task_id"]).status == "CANCELLED"
    assert c.groups.get_task(peer, waiting["task_id"]).status == "CANCELLED"
    assert c.groups.get_task(ctx, own).status == "QUEUED"
    assert groups.executions.reconcile(peer) == 0
    assert len(team.deliveries) == 1


def test_completed_run_crash_does_not_replay_accepted_assignment(team):
    c, ctx, gid = team.container, team.ctx, team.group.group_id
    groups = c.group_service
    assignment = team.dispatch("durable")
    branch = groups._turn._branch(ctx, team.group, team.bot, team.root)
    other = groups._turn._branch(team.peer, team.group, team.bot, team.root)
    assert branch.branch_id != other.branch_id and branch.runtime_thread_id != other.runtime_thread_id
    run = c.runs.create_run(ctx, RunRecord(
        run_id="grun_" + team.root, tenant_id=ctx.tenant_id, principal_id=ctx.principal_id,
        conversation_id=team.group.conversation_id, branch_id=branch.branch_id, runtime_thread_id=branch.runtime_thread_id,
        status=PlatformRunStatus.RUNNING, model_id="gpt-6.3-astra", permission_mode="allow",
        reasoning_effort="quick", prompt_text="统筹",
    ))
    c.groups.update_task(ctx, team.root, run_id=run.run_id)
    c.runs.update_run_state(ctx, run.run_id, status=PlatformRunStatus.COMPLETED, completed=True)
    c.db.execute(ctx, "UPDATE collab.group_tasks SET updated_at=now()-interval '1 hour' WHERE task_id=:tid", tid=team.root)
    assert c.groups.reconcile_orphaned_tasks(ctx) == 1
    assert c.groups.reconcile_orphaned_tasks(ctx) == 0
    assert groups.execute_queued_task(ctx, gid, team.root) is None
    assert c.groups.get_task(ctx, team.root).status == "COMPLETED"
    assert c.groups.get_task(ctx, assignment["task_id"]).status == "RUNNING"
    assert c.groups.list_orphaned_queued_tasks(ctx) == []
    assert len(team.deliveries) == 1
    groups.executions.reconcile(ctx)
    groups.executions.reconcile(ctx)
    user, acknowledgement = groups.list_messages(ctx, gid)
    assert acknowledgement["reply_to_node_id"] == user["node_id"]
    block, = acknowledgement["blocks"]
    assert block["type"] == "execution_session" and block["resource"]["id"] == assignment["conversation_id"]
    assert len(team.deliveries) == 1


def test_queued_assignment_can_be_cancelled_without_fabricating_a_run(team):
    c, ctx, gid = team.container, team.ctx, team.group.group_id
    groups = c.group_service
    first = team.dispatch("first")
    waiting = team.dispatch("next", depends_on_task_ids=[first["task_id"]])
    args = {"as_agent": False, "expected_version": waiting["control_version"], "expected_run_id": None,
            "idempotency_key": "cancel-before-run"}
    with pytest.raises(RunConflictError):
        groups.instruct_managed_session(ctx, gid, waiting["conversation_id"], instruction="跳过依赖", **args)
    result = groups.control_managed_session(ctx, gid, waiting["conversation_id"], action="cancel",
                                            expected_task_id=waiting["task_id"], **args)
    assert result["status"] == "CANCELLED" and result["run_id"] is None
    assert c.groups.get_task(ctx, waiting["task_id"]).status == "CANCELLED"
    assert len(team.deliveries) == 1
