"""Unit tests for in-place failed run retry, checkpoint resume priority, and safe failure summaries."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from agent.runtime.contracts import RunResult

from packages.contracts.runtime import PlatformRunStatus, PresentationEventType, RuntimeScope
from packages.platform_core.application.agent_run_service import AgentRunService, _safe_failure_message
from packages.platform_core.domain.conversations import (
    Branch,
    Conversation,
    RunCommand,
    RunCommandType,
    RunConflictError,
    RunRecord,
)
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole, Workspace, WorkspaceKind
from packages.runtime_adapter.runner_factory import ScopedAgentRunner


def _ctx(pid: str = "usr_a") -> TenantContext:
    return TenantContext(tenant_id="ten_1", principal_id=pid, role=TenantRole.MEMBER)


def _ws(pid: str = "usr_a") -> Workspace:
    return Workspace(
        workspace_id="ws_1",
        tenant_id="ten_1",
        kind=WorkspaceKind.PERSONAL,
        name="Personal",
        owner_principal_id=pid,
    )


def _make_service(
    *,
    run: RunRecord,
    conv: Conversation | None = None,
    last_seq: int = 3,
    record_command_side_effect=None,
    reopen_return: RunRecord | None = None,
    dispatched: list[dict[str, str]] | None = None,
) -> tuple[AgentRunService, MagicMock, MagicMock]:
    convs = MagicMock()
    convs.get_conversation.return_value = conv or Conversation(
        conversation_id=run.conversation_id,
        tenant_id="ten_1",
        workspace_id="ws_1",
        owner_principal_id=run.principal_id,
        title="AI 新闻检索",
        default_branch_id=run.branch_id,
        model_id="demo",
    )
    convs.list_branches.return_value = [
        Branch(
            branch_id=run.branch_id,
            conversation_id=run.conversation_id,
            tenant_id="ten_1",
            name="main",
            is_default=True,
            runtime_thread_id=run.runtime_thread_id,
        )
    ]
    runs = MagicMock()
    runs.get_run.return_value = run
    runs.get_last_sequence.return_value = last_seq
    if record_command_side_effect is not None:
        runs.record_command.side_effect = record_command_side_effect
    else:
        runs.record_command.side_effect = lambda _c, cmd: (cmd, True)
    runs.reopen_failed_run.return_value = reopen_return or RunRecord(
        run_id=run.run_id,
        tenant_id=run.tenant_id,
        principal_id=run.principal_id,
        conversation_id=run.conversation_id,
        branch_id=run.branch_id,
        runtime_thread_id=run.runtime_thread_id,
        status=PlatformRunStatus.RECOVERING,
        model_id=run.model_id,
        prompt_text=run.prompt_text,
        created_at=run.created_at,
        started_at=run.started_at,
        completed_at=None,
        updated_at=datetime.now(UTC),
    )
    tenancy = MagicMock()
    tenancy.get_workspace.return_value = _ws(run.principal_id)
    workspaces = MagicMock()
    workspaces.get_workspace.return_value = _ws(run.principal_id)
    sink_list = dispatched if dispatched is not None else []
    svc = AgentRunService(
        tenancy=tenancy,
        conversations=convs,
        runs=runs,
        workspaces=workspaces,
        file_service=MagicMock(),
        artifact_service=MagicMock(),
        audits=MagicMock(),
        runtime=MagicMock(),
        model_factory=MagicMock(),
        vault=MagicMock(),
        event_bus=MagicMock(),
        dispatch=lambda ref: sink_list.append(ref),
    )
    return svc, runs, convs


def test_retry_run_reopens_failed_run_without_duplicating_user_message() -> None:
    now = datetime.now(UTC)
    failed_run = RunRecord(
        run_id="run_fail_1",
        tenant_id="ten_1",
        principal_id="usr_a",
        conversation_id="conv_1",
        branch_id="br_1",
        runtime_thread_id="th_1",
        status=PlatformRunStatus.FAILED,
        model_id="demo",
        prompt_text="帮我查一下最近几天的ai新闻",
        error_message="凭证服务暂不可用",
        created_at=now,
        completed_at=now,
        updated_at=now,
    )
    dispatched: list[dict[str, str]] = []
    svc, runs, convs = _make_service(run=failed_run, last_seq=4, dispatched=dispatched)
    notifier = MagicMock()
    svc.set_attention_notifier(notifier)

    resumed, resume_after_seq = svc.retry_run(_ctx("usr_a"), run_id="run_fail_1", idempotency_key="retry-k1")

    assert resumed.run_id == "run_fail_1"
    assert resumed.status is PlatformRunStatus.RECOVERING
    assert resume_after_seq == 4
    convs.append_message.assert_not_called()
    runs.create_run.assert_not_called()
    runs.reopen_failed_run.assert_called_once()
    assert len(dispatched) == 1
    assert dispatched[0]["run"] == "run_fail_1"
    assert dispatched[0]["command"]
    appended_evt = runs.append_event.call_args.args[1]
    assert appended_evt.sequence == 5
    assert appended_evt.event_type is PresentationEventType.RUN_STATE_CHANGED
    assert appended_evt.payload == {"status": "RECOVERING", "retry": True}
    notifier.notify_blocking_change.assert_called_once()


def test_retry_run_is_idempotent_on_duplicate_key_and_rejects_non_failed_run() -> None:
    now = datetime.now(UTC)
    recovering_run = RunRecord(
        run_id="run_rec_1",
        tenant_id="ten_1",
        principal_id="usr_a",
        conversation_id="conv_1",
        branch_id="br_1",
        runtime_thread_id="th_1",
        status=PlatformRunStatus.RECOVERING,
        model_id="demo",
        created_at=now,
        updated_at=now,
    )
    existing_cmd = RunCommand(
        command_id="cmd_existing",
        run_id="run_rec_1",
        tenant_id="ten_1",
        principal_id="usr_a",
        idempotency_key="same-retry-key",
        command_type=RunCommandType.RETRY,
    )
    dispatched: list[dict[str, str]] = []
    svc, runs, _ = _make_service(
        run=recovering_run,
        last_seq=5,
        record_command_side_effect=lambda _c, _cmd: (existing_cmd, False),
        dispatched=dispatched,
    )
    same_run, seq = svc.retry_run(_ctx("usr_a"), run_id="run_rec_1", idempotency_key="same-retry-key")
    assert same_run.run_id == "run_rec_1"
    assert seq == 5
    assert dispatched == []
    runs.reopen_failed_run.assert_not_called()

    # Different idempotency key on non-FAILED run MUST reject cleanly.
    svc2, runs2, _ = _make_service(run=recovering_run)
    with pytest.raises(RunConflictError, match="Only failed runs"):
        svc2.retry_run(_ctx("usr_a"), run_id="run_rec_1", idempotency_key="another-key")
    runs2.mark_command_processed.assert_called_once()


def test_execute_turn_with_retry_command_prefers_resume_or_invoke() -> None:
    now = datetime.now(UTC)
    run = RunRecord(
        run_id="run_retry_exec",
        tenant_id="ten_1",
        principal_id="usr_a",
        conversation_id="conv_1",
        branch_id="br_1",
        runtime_thread_id="th_1",
        status=PlatformRunStatus.RECOVERING,
        model_id="demo",
        prompt_text="总结今天AI新闻",
        created_at=now,
        updated_at=now,
    )
    svc, runs, convs = _make_service(run=run)
    runs.get_command.return_value = RunCommand(
        command_id="cmd_retry_1",
        run_id="run_retry_exec",
        tenant_id="ten_1",
        principal_id="usr_a",
        idempotency_key="k-retry",
        command_type=RunCommandType.RETRY,
    )
    runs.input_message.return_value = SimpleNamespace(
        node_id="msg_u1",
        parent_node_id=None,
        attachments=(),
        content="总结今天AI新闻",
        file_snapshot={},
    )
    runs.update_run_state.return_value = run
    convs.list_messages.return_value = [SimpleNamespace(node_id="msg_u1", file_snapshot={})]
    files = MagicMock()
    files.workspace.snapshot.return_value = {}
    artifacts = MagicMock()
    artifacts.capture_workspace_deliverables.return_value = []
    svc._files = files
    svc._artifacts = artifacts
    svc._runtime.workspace.return_value = Path("/tmp/ws_retry_test")
    svc._runtime.can_summarize.return_value = False
    svc._models.list_models.return_value = [SimpleNamespace(model_id="demo")]
    model_obj = SimpleNamespace(
        model_id="demo",
        settings=SimpleNamespace(agent_instructions="", llm_profiles=(), subagents=SimpleNamespace(model=None)),
        client=MagicMock(),
    )
    svc._models.get_model.return_value = model_obj

    fake_runner = MagicMock()
    fake_runner.lease = SimpleNamespace(fencing_token=7, heartbeat=lambda: True)
    fake_runner.status = PlatformRunStatus.COMPLETED
    fake_runner.resume_or_invoke.return_value = RunResult(status="completed", output="已完成汇总")
    svc._runtime.create_runner.return_value = fake_runner

    svc.execute_turn(
        _ctx("usr_a"),
        {"run": "run_retry_exec", "command": "cmd_retry_1", "revision": run.updated_at.isoformat()},
        lambda _r: nullcontext(),
    )

    fake_runner.resume_or_invoke.assert_called_once_with("总结今天AI新闻")
    fake_runner.invoke.assert_not_called()
    # Assistant message appended, user message never duplicated.
    assert convs.append_message.call_count == 1
    assert convs.append_message.call_args.args[1].role == "assistant"


def test_scoped_agent_runner_resume_or_invoke_resumes_checkpoint_when_pending() -> None:
    scope = RuntimeScope(
        tenant_id="ten_1",
        principal_id="usr_a",
        workspace_id="ws_1",
        conversation_id="conv_1",
        branch_id="br_1",
        runtime_thread_id="th_1",
        run_id="run_1",
        workspace_root=Path("/tmp/ws_chk"),
    )
    runner = MagicMock()
    runner.thread_id = "th_1"
    runner._resume_context = None
    runner.current_interrupt.return_value = None
    runner.prepared.graph.get_state.return_value = SimpleNamespace(next=("model",))
    runner._stream.return_value = RunResult(status="completed", output="resumed output")
    session_store = MagicMock()
    lease = MagicMock()
    projector = MagicMock()

    scoped = ScopedAgentRunner(
        scope=scope,
        runner=runner,
        session_store=session_store,
        lease=lease,
        projector=projector,
    )
    res = scoped.resume_or_invoke("原始问题")

    assert res.output == "resumed output"
    runner._stream.assert_called_once()
    assert runner._stream.call_args.args[0] is None
    runner.invoke.assert_not_called()


def test_scoped_agent_runner_resume_or_invoke_falls_back_to_invoke_without_checkpoint() -> None:
    scope = RuntimeScope(
        tenant_id="ten_1",
        principal_id="usr_a",
        workspace_id="ws_1",
        conversation_id="conv_1",
        branch_id="br_1",
        runtime_thread_id="th_2",
        run_id="run_2",
        workspace_root=Path("/tmp/ws_no_chk"),
    )
    runner = MagicMock()
    runner.prepared.graph.get_state.return_value = None
    runner.invoke.return_value = RunResult(status="completed", output="fresh output")
    scoped = ScopedAgentRunner(
        scope=scope,
        runner=runner,
        session_store=MagicMock(),
        lease=MagicMock(),
        projector=MagicMock(),
    )
    res = scoped.resume_or_invoke("原始问题")

    assert res.output == "fresh output"
    runner.invoke.assert_called_once()
    assert runner.invoke.call_args.args[0] == "原始问题"


def test_safe_failure_message_categorizes_without_leaking_secrets() -> None:
    assert "凭证服务" in _safe_failure_message(RuntimeError("OpenBao http://127.0.0.1:28200 sealed=true 503"))
    assert "鉴权失败" in _safe_failure_message(RuntimeError("401 Unauthorized invalid api_key=sk-secret"))
    assert "权限" in _safe_failure_message(AuthorizationError("secret path denied"))
    assert "超时" in _safe_failure_message(TimeoutError("gateway timed out"))
    msg = _safe_failure_message(RuntimeError("Traceback https://internal-secret/token=abc"))
    assert "internal-secret" not in msg and "token=abc" not in msg
