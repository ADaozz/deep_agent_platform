"""A private retry must never reopen a settled group assignment."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from packages.contracts.runtime import PlatformRunStatus
from packages.platform_core.domain.conversations import RunConflictError
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from tests.integration import test_group_execution

team = test_group_execution.team
pytestmark = pytest.mark.integration


def test_takeover_retries_once_as_a_private_turn_and_preserves_the_report(team, tmp_path):
    c, ctx = team.container, team.ctx
    service = c.agent_run_service
    work = team.dispatch("safe")
    test_group_execution._seal(team)
    test_group_execution._finish(team, work, PlatformRunStatus.FAILED)
    original = service.get_run(ctx, work["run_id"])
    task = c.groups.get_task(ctx, work["task_id"])
    assert task.status == "FAILED"
    report = c.group_service.list_messages(ctx, team.group.group_id)
    with pytest.raises(RunConflictError):
        service.retry_run(ctx, run_id=original.run_id, expected_version=1)
    conv = service.takeover_conversation(ctx, original.conversation_id, expected_version=1)
    with pytest.raises(RunConflictError):
        service.retry_run(ctx, run_id=original.run_id, expected_version=1)
    with pytest.raises((AuthorizationError, ResourceNotFoundError)):
        service.retry_run(team.peer, run_id=original.run_id, expected_version=conv.control_version)

    def retry(key):
        return service.retry_run(ctx, run_id=original.run_id, expected_version=conv.control_version, idempotency_key=key)

    with ThreadPoolExecutor(2) as pool:
        (fresh, seq), (again, replay_seq) = pool.map(retry, ["retry", "retry"])
    assert fresh.run_id != original.run_id
    assert fresh.run_id == again.run_id and seq == replay_seq == 0
    assert fresh.status == PlatformRunStatus.QUEUED and fresh.branch_id == original.branch_id
    assert fresh.prompt_text == original.prompt_text and fresh.skill_versions == original.skill_versions
    assert [item["run"] for item in team.deliveries] == [original.run_id, fresh.run_id]
    assert c.runs.input_message(ctx, fresh.run_id).parent_node_id == c.runs.input_message(ctx, original.run_id).node_id
    assert c.group_service.execution_store.for_run(ctx, fresh.run_id) is None
    running = c.runs.update_run_state(ctx, fresh.run_id, status=PlatformRunStatus.RUNNING)
    _, branches = service.get_conversation(ctx, original.conversation_id)
    _, _, require_active = service.executor_tools(ctx, running, conv, branches[0], tmp_path, ())
    require_active("read_file")
    test_group_execution._finish(team, {"conversation_id": fresh.conversation_id, "run_id": fresh.run_id},
                                 PlatformRunStatus.COMPLETED, output="私下完成")
    with pytest.raises(RunConflictError):
        retry("stale")
    assert service.get_run(ctx, original.run_id) == original
    assert c.groups.get_task(ctx, task.task_id) == task
    assert c.group_service.list_messages(ctx, team.group.group_id) == report


def test_started_or_unknown_operations_require_new_instructions(team, tmp_path):
    c, ctx = team.container, team.ctx
    service = c.agent_run_service
    work = team.dispatch("ambiguous")
    run = c.runs.update_run_state(ctx, work["run_id"], status=PlatformRunStatus.RUNNING)
    conv, branches = service.get_conversation(ctx, run.conversation_id)
    _, _, require_active = service.executor_tools(ctx, run, conv, branches[0], tmp_path, ())
    require_active("write_file")
    test_group_execution._seal(team)
    test_group_execution._finish(team, work, PlatformRunStatus.FAILED)
    taken = service.takeover_conversation(ctx, run.conversation_id, expected_version=1)
    with pytest.raises(RunConflictError, match="核实"):
        service.retry_run(ctx, run_id=run.run_id, expected_version=taken.control_version)
    assert c.groups.get_task(ctx, work["task_id"]).payload["operations_started"] is True
    c.db.execute(ctx, "UPDATE collab.group_tasks SET payload=payload-'operations_started' WHERE task_id=:task",
                 task=work["task_id"])
    with pytest.raises(RunConflictError, match="核实"):
        service.retry_run(ctx, run_id=run.run_id, expected_version=taken.control_version)
    assert service.get_run(ctx, run.run_id).status == PlatformRunStatus.FAILED
    assert len(team.deliveries) == 1


def test_private_retry_cannot_drop_a_draft_only_constraint(team):
    service = team.container.agent_run_service
    work = team.dispatch("draft", draft_only=True)
    test_group_execution._seal(team)
    test_group_execution._finish(team, work, PlatformRunStatus.FAILED)
    taken = service.takeover_conversation(team.ctx, work["conversation_id"], expected_version=1)
    with pytest.raises(RunConflictError, match="新指令"):
        service.retry_run(team.ctx, run_id=work["run_id"], expected_version=taken.control_version)
    assert len(team.deliveries) == 1
