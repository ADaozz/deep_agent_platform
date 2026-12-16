"""Unit regression tests for Block 1: branch convergence auth/atomicity, file pruning, run idempotency & fencing."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from packages.contracts.runtime import PlatformRunStatus
from packages.platform_core.adapters.workspace_files import WorkspaceFiles
from packages.platform_core.application.agent_run_service import AgentRunService
from packages.platform_core.application.branch_convergence import compute_file_merge_plan
from packages.platform_core.domain.conversations import Branch, Conversation, RunCommandType, RunRecord
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole, Workspace, WorkspaceKind


def _ws(pid: str = "usr_a") -> Workspace:
    return Workspace(workspace_id="ws_1", tenant_id="ten_1", kind=WorkspaceKind.PERSONAL, name="Personal", owner_principal_id=pid)


def _ctx(pid: str = "usr_a") -> TenantContext:
    return TenantContext(tenant_id="ten_1", principal_id=pid, role=TenantRole.MEMBER)


def test_reference_mode_never_mutates_file_plan_or_generates_conflicts() -> None:
    planned, conflicts, confirm = compute_file_merge_plan(
        mode="reference",
        target_branch_id="br_target",
        target_snapshot={"files/a.txt": "fil_t"},
        source_snapshots={"br_src": {"files/a.txt": "fil_s", "files/new.txt": "fil_new"}},
    )
    assert planned == {"files/a.txt": "fil_t"}
    assert conflicts == []
    assert confirm is False


def test_workspace_files_write_prune_missing_removes_deleted_files(tmp_path: Path) -> None:
    wf = WorkspaceFiles()
    root = tmp_path / "ws"
    wf.write(root, [("files/keep.txt", b"keep"), ("files/old.txt", b"old")])
    assert (root / "files/old.txt").is_file()

    # Adopt/apply convergence with prune_missing=True removes dropped files from disk
    wf.write(root, [("files/keep.txt", b"keep-v2")], prune_missing=True)
    assert (root / "files/keep.txt").read_bytes() == b"keep-v2"
    assert not (root / "files/old.txt").exists()


def test_commit_convergence_checks_ownership_before_reading_committed_record() -> None:
    convs = MagicMock()
    convs.get_branch.return_value = Branch(
        branch_id="br_target",
        conversation_id="conv_1",
        tenant_id="ten_1",
        name="main",
        is_default=True,
        runtime_thread_id="th_1",
    )
    convs.get_conversation.return_value = Conversation(
        conversation_id="conv_1",
        tenant_id="ten_1",
        workspace_id="ws_1",
        owner_principal_id="usr_owner",
        title="Private",
        default_branch_id="br_target",
    )
    tenancy = MagicMock()
    tenancy.get_workspace.side_effect = AuthorizationError("Workspace denied")

    conv_repo = MagicMock()
    conv_repo.get.return_value = {
        "convergence_id": "cvg_secret",
        "target_branch_id": "br_target",
        "conversation_id": "conv_1",
        "status": "committed",
        "mode": "apply",
        "commit_node_id": "msg_1",
        "source_heads": {"br_s": "msg_s"},
        "file_plan": {"files/secret.docx": "fil_secret"},
    }
    svc = AgentRunService(
        tenancy=tenancy,
        conversations=convs,
        runs=MagicMock(),
        workspaces=MagicMock(),
        file_service=MagicMock(),
        artifact_service=MagicMock(),
        audits=MagicMock(),
        runtime=MagicMock(),
        model_factory=MagicMock(),
        vault=MagicMock(),
        event_bus=MagicMock(),
        dispatch=lambda _ref: None,
        branch_convergences=conv_repo,
    )
    with pytest.raises(AuthorizationError):
        svc.commit_convergence(
            _ctx("usr_attacker"),
            target_branch_id="br_target",
            convergence_id="cvg_secret",
        )
    conv_repo.get.assert_not_called()


def test_start_run_idempotency_key_returns_existing_run_without_duplication() -> None:
    ctx = _ctx("usr_a")
    branch = Branch(
        branch_id="br_1",
        conversation_id="conv_1",
        tenant_id="ten_1",
        name="main",
        is_default=True,
        runtime_thread_id="th_1",
    )
    conv = Conversation(
        conversation_id="conv_1",
        tenant_id="ten_1",
        workspace_id="ws_1",
        owner_principal_id="usr_a",
        title="Test",
        default_branch_id="br_1",
        model_id="demo",
    )
    convs = MagicMock()
    convs.get_branch.return_value = branch
    convs.get_conversation.return_value = conv
    convs.list_branches.return_value = [branch]
    convs.list_messages.return_value = []

    stored_runs: dict[str, RunRecord] = {}
    runs = MagicMock()
    runs.get_run.side_effect = lambda _c, rid: stored_runs.get(rid)

    def _create(_c, r: RunRecord) -> RunRecord:
        stored_runs[r.run_id] = r
        return r

    runs.create_run.side_effect = _create
    files = MagicMock()
    files.materialize_attachments_to_workspace.return_value = ((), set())
    models = MagicMock()
    models.list_models.return_value = [SimpleNamespace(model_id="demo")]
    dispatched: list[dict[str, str]] = []

    workspaces = MagicMock()
    workspaces.get_workspace.return_value = _ws("usr_a")
    tenancy = MagicMock()
    tenancy.get_workspace.return_value = _ws("usr_a")
    svc = AgentRunService(
        tenancy=tenancy,
        conversations=convs,
        runs=runs,
        workspaces=workspaces,
        file_service=files,
        artifact_service=MagicMock(),
        audits=MagicMock(),
        runtime=MagicMock(),
        model_factory=models,
        vault=MagicMock(),
        event_bus=MagicMock(),
        dispatch=dispatched.append,
    )

    r1 = svc.start_run(ctx, branch_id="br_1", prompt="hello", idempotency_key="client-key-1")
    r2 = svc.start_run(ctx, branch_id="br_1", prompt="hello", idempotency_key="client-key-1")
    assert r1.run_id == r2.run_id
    assert len(dispatched) == 1
    assert runs.create_run.call_count == 1


def test_cancel_command_allowed_in_preparing_and_recovering() -> None:
    ctx = _ctx("usr_a")
    conv = Conversation(
        conversation_id="conv_1",
        tenant_id="ten_1",
        workspace_id="ws_1",
        owner_principal_id="usr_a",
        title="Test",
        default_branch_id="br_1",
    )
    convs = MagicMock()
    convs.get_conversation.return_value = conv

    for status in (PlatformRunStatus.PREPARING, PlatformRunStatus.RECOVERING):
        run = RunRecord(
            run_id="run_1",
            tenant_id="ten_1",
            principal_id="usr_a",
            conversation_id="conv_1",
            branch_id="br_1",
            runtime_thread_id="th_1",
            status=status,
            model_id="demo",
        )
        runs = MagicMock()
        runs.get_run.return_value = run
        runs.record_command.side_effect = lambda _c, cmd: (cmd, True)
        runs.update_run_state.return_value = run
        workspaces = MagicMock()
        workspaces.get_workspace.return_value = _ws("usr_a")
        tenancy = MagicMock()
        tenancy.get_workspace.return_value = _ws("usr_a")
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
            dispatch=lambda _r: None,
        )
        cmd = svc.submit_command(ctx, run_id="run_1", command_type=RunCommandType.CANCEL, idempotency_key=f"c-{status.value}")
        assert cmd.command_type is RunCommandType.CANCEL


def test_execute_turn_pre_claim_failure_does_not_strand_preparing_run() -> None:
    """If create_runner succeeds with lease token N but fails BEFORE claim_fencing_token,
    the error handler MUST pass fencing_token=None so the PREPARING run transitions to FAILED."""
    ctx = _ctx("usr_a")
    now = datetime.now(UTC)
    run = RunRecord(
        run_id="run_prep",
        tenant_id="ten_1",
        principal_id="usr_a",
        conversation_id="conv_1",
        branch_id="br_1",
        runtime_thread_id="th_1",
        status=PlatformRunStatus.QUEUED,
        model_id="demo",
        prompt_text="hi",
        created_at=now,
        updated_at=now,
    )
    conv = Conversation(
        conversation_id="conv_1",
        tenant_id="ten_1",
        workspace_id="ws_1",
        owner_principal_id="usr_a",
        title="Test",
        default_branch_id="br_1",
        model_id="demo",
    )
    branch = Branch(
        branch_id="br_1",
        conversation_id="conv_1",
        tenant_id="ten_1",
        name="main",
        is_default=True,
        runtime_thread_id="th_1",
    )
    convs = MagicMock()
    convs.get_conversation.return_value = conv
    convs.list_branches.return_value = [branch]
    runs = MagicMock()
    runs.get_run.return_value = run
    runs.input_message.return_value = SimpleNamespace(
        node_id="msg_1", parent_node_id=None, attachments=(), content="hi", file_snapshot={}
    )
    runs.update_run_state.return_value = run
    runs.append_events.return_value = []
    tenancy = MagicMock()
    tenancy.get_workspace.return_value = _ws("usr_a")
    fake_runner = MagicMock()
    fake_runner.lease = SimpleNamespace(fencing_token=42)
    runtime = MagicMock()
    runtime.workspace.return_value = Path("/tmp/ws_test")
    runtime.can_summarize.return_value = False
    runtime.create_runner.return_value = fake_runner
    files = MagicMock()
    files.workspace.snapshot.side_effect = RuntimeError("disk boom before claim")

    workspaces = MagicMock()
    workspaces.get_workspace.return_value = _ws("usr_a")
    svc = AgentRunService(
        tenancy=tenancy,
        conversations=convs,
        runs=runs,
        workspaces=workspaces,
        file_service=files,
        artifact_service=MagicMock(),
        audits=MagicMock(),
        runtime=runtime,
        model_factory=MagicMock(),
        vault=MagicMock(),
        event_bus=MagicMock(),
        dispatch=lambda _r: None,
    )
    svc.execute_turn(ctx, {"run": "run_prep", "command": "", "revision": run.updated_at.isoformat()}, lambda _r: nullcontext())
    # Last update_run_state call MUST mark FAILED with fencing_token=None (NOT 42!)
    fail_call = runs.update_run_state.call_args_list[-1]
    assert fail_call.kwargs["status"] is PlatformRunStatus.FAILED
    assert fail_call.kwargs["fencing_token"] is None
