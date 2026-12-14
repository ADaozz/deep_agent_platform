"""Phase 0 Runtime Contract Test Suite against real deep-agent-core & Bubblewrap."""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic, sleep
from typing import Any

import pytest
from agent.runtime.contracts import RunEvent
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import BaseTool
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import Field

from packages.contracts.runtime import (
    ContextArchiveRecord,
    PlatformRunStatus,
    PresentationEvent,
    PresentationEventType,
    RuntimeScope,
    SkillPin,
)
from packages.runtime_adapter import (
    PLATFORM_SKILLS_MOUNT_POINT,
    InMemoryExecutionLeaseProvider,
    LeaseConflictError,
    PlatformRunnerFactory,
    PresentationProjector,
    SkillSnapshotError,
    SkillSnapshotMaterializer,
)


class ScriptedChatModel(BaseChatModel):
    """Deterministic BaseChatModel for real AgentRunner contract testing without external LLM calls."""

    responses: list[AIMessage]
    call_index: int = 0
    seen_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted-contract-model"

    def bind_tools(self, tools: Sequence[dict[str, Any] | type | BaseTool], **kwargs: Any) -> ScriptedChatModel:
        del tools, kwargs
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        del stop, run_manager, kwargs
        self.seen_messages.append(list(messages))
        idx = min(self.call_index, len(self.responses) - 1)
        self.call_index += 1
        return ChatResult(generations=[ChatGeneration(message=self.responses[idx])])


class RecordingArchiveSink:
    def __init__(self) -> None:
        self.records: list[ContextArchiveRecord] = []

    def has_archive(self, scope: RuntimeScope, archive_id: str) -> bool:
        return any(r.archive_id == archive_id and r.tenant_id == scope.tenant_id for r in self.records)

    def write_archive(self, record: ContextArchiveRecord) -> None:
        self.records.append(record)


class RecordingEventSink:
    def __init__(self) -> None:
        self.events: list[PresentationEvent] = []

    def emit(self, event: PresentationEvent) -> None:
        self.events.append(event)


def _make_scope(
    tmp_path: Path,
    *,
    tenant_id: str = "tenant_a",
    branch_id: str = "branch_1",
    thread_id: str = "thread_1",
    run_id: str = "run_1",
    permission_mode: str = "allow",
    skill_pins: tuple[SkillPin, ...] = (),
    blocked_tool_patterns: tuple[str, ...] = (),
) -> RuntimeScope:
    return RuntimeScope(
        tenant_id=tenant_id,
        principal_id=f"user_{tenant_id}",
        workspace_id=f"ws_{tenant_id}",
        conversation_id=f"conv_{tenant_id}",
        branch_id=branch_id,
        runtime_thread_id=thread_id,
        run_id=run_id,
        workspace_root=tmp_path / "workspaces" / tenant_id / branch_id,
        sandbox_mode="restricted",
        permission_mode=permission_mode,
        skill_pins=skill_pins,
        blocked_tool_patterns=blocked_tool_patterns,
    )


@pytest.mark.contract
def test_runtime_scope_rejects_tenant_full_access(tmp_path: Path) -> None:
    with pytest.raises(PermissionError, match="full-access"):
        RuntimeScope(
            tenant_id="tenant_a",
            principal_id="user_a",
            workspace_id="ws_a",
            conversation_id="conv_a",
            branch_id="branch_a",
            runtime_thread_id="thread_a",
            run_id="run_a",
            workspace_root=tmp_path / "ws",
            sandbox_mode="full-access",
        )


@pytest.mark.contract
def test_scoped_runner_executes_and_isolates_two_tenants(tmp_path: Path) -> None:
    leases = InMemoryExecutionLeaseProvider()
    factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime", lease_provider=leases)

    scope_a = _make_scope(tmp_path, tenant_id="tenant_a", branch_id="b1", thread_id="t_a", run_id="r_a")
    scope_b = _make_scope(tmp_path, tenant_id="tenant_b", branch_id="b1", thread_id="t_b", run_id="r_b")
    scope_a.workspace_root.mkdir(parents=True, exist_ok=True)
    scope_b.workspace_root.mkdir(parents=True, exist_ok=True)
    (scope_a.workspace_root / "secret_a.txt").write_text("ALPHA_ONLY", encoding="utf-8")
    (scope_b.workspace_root / "secret_b.txt").write_text("BETA_ONLY", encoding="utf-8")

    ws_a = str(scope_a.workspace_root.resolve())
    ws_b = str(scope_b.workspace_root.resolve())
    model_a = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[{"id": "call_read_a", "name": "read_file", "args": {"file_path": f"{ws_a}/secret_a.txt"}}],
            ),
            AIMessage(content="Tenant A verified ALPHA_ONLY"),
        ]
    )
    model_b = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[{"id": "call_ls_b", "name": "ls", "args": {"path": ws_b}}],
            ),
            AIMessage(content="Tenant B verified workspace"),
        ]
    )

    events_a = RecordingEventSink()
    runner_a = factory.create_runner(scope=scope_a, model=model_a, event_sink=events_a)
    runner_b = factory.create_runner(scope=scope_b, model=model_b)

    try:
        # Duplicate lease on same thread_id must fail fast.
        with pytest.raises(LeaseConflictError):
            factory.create_runner(scope=scope_a, model=model_a)

        res_a = runner_a.invoke("Read secret_a.txt")
        res_b = runner_b.invoke("List workspace files")

        assert res_a.status == "completed"
        assert "ALPHA_ONLY" in (res_a.output or "")
        assert runner_a.status is PlatformRunStatus.COMPLETED

        assert res_b.status == "completed"
        assert runner_b.status is PlatformRunStatus.COMPLETED
        # Verify tenant B's tool output saw secret_b.txt and NEVER saw secret_a.txt.
        b_tool_msgs = [m for turn in model_b.seen_messages for m in turn if m.type == "tool"]
        assert any("secret_b.txt" in str(m.content) for m in b_tool_msgs)
        assert not any("secret_a.txt" in str(m.content) for m in b_tool_msgs)

        # Verify PresentationEvents were emitted with clean Level 0/1 payloads.
        assert any(e.event_type is PresentationEventType.RUN_COMPLETED for e in events_a.events)
        assert all(e.tenant_id == "tenant_a" for e in events_a.events)
    finally:
        runner_a.close()
        runner_b.close()


@pytest.mark.contract
def test_read_only_skill_mount_in_bubblewrap_and_symlink_guard(tmp_path: Path) -> None:
    skill_src = tmp_path / "skill_repo" / "demo-skill"
    skill_src.mkdir(parents=True)
    (skill_src / "SKILL.md").write_text("---\nname: demo-skill\ndescription: test\n---\n# Demo\n", encoding="utf-8")

    # Symlink guard must reject symlinks inside skill packages.
    bad_skill = tmp_path / "skill_repo" / "bad-skill"
    bad_skill.mkdir(parents=True)
    (bad_skill / "SKILL.md").write_text("# Bad\n", encoding="utf-8")
    (bad_skill / "escape").symlink_to(tmp_path)
    materializer = SkillSnapshotMaterializer(tmp_path / "snaps")
    with pytest.raises(SkillSnapshotError, match="Symlinks"):
        materializer.materialize(
            run_id="bad_run",
            pins=(SkillPin(skill_id="bad-skill", version="1.0.0", source_dir=bad_skill),),
        )

    # Real Bubblewrap read-only verification for authorized skill pin.
    factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")
    scope = _make_scope(
        tmp_path,
        tenant_id="tenant_skill",
        thread_id="thread_skill",
        run_id="run_skill",
        permission_mode="allow",
        skill_pins=(SkillPin(skill_id="demo-skill", version="1.0.0", source_dir=skill_src),),
    )
    model = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_ro_check",
                        "name": "execute",
                        "args": {
                            "command": (
                                "test ! -e /skills && echo HOST_SKILLS_ABSENT && "
                                f"cat {PLATFORM_SKILLS_MOUNT_POINT}/demo-skill/SKILL.md && "
                                f"(touch {PLATFORM_SKILLS_MOUNT_POINT}/demo-skill/tamper.txt 2>&1 || echo READ_ONLY_ENFORCED)"
                            )
                        },
                    }
                ],
            ),
            AIMessage(content="Skill read-only verified"),
        ]
    )
    runner = factory.create_runner(scope=scope, model=model)
    try:
        result = runner.invoke("Check mounted skill")
        assert result.status == "completed"
        tool_msgs = [m for turn in model.seen_messages for m in turn if m.type == "tool"]
        combined = "\n".join(str(m.content) for m in tool_msgs)
        assert "HOST_SKILLS_ABSENT" in combined
        assert "# Demo" in combined
        assert "READ_ONLY_ENFORCED" in combined
        assert not (skill_src / "tamper.txt").exists()
    finally:
        runner.close()


@pytest.mark.contract
def test_autonomous_tool_execution_and_blocked_tool_policy(tmp_path: Path) -> None:
    """Authorized tools execute autonomously without CLI approval prompts; policy-blocked tools fail closed."""
    factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")

    # 1. Authorized tool runs autonomously without waiting_confirmation
    scope = _make_scope(tmp_path, tenant_id="tenant_auto", thread_id="thread_auto", run_id="run_auto")
    model = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_exec_1",
                        "name": "execute",
                        "args": {"command": "printf 'hello autonomous' > autonomous.txt"},
                    }
                ],
            ),
            AIMessage(content="File written autonomously"),
        ]
    )
    runner = factory.create_runner(scope=scope, model=model, checkpointer=InMemorySaver())
    try:
        result = runner.invoke("Create autonomous.txt")
        assert result.status == "completed"
        assert runner.status is PlatformRunStatus.COMPLETED
        assert (scope.workspace_root / "autonomous.txt").read_text() == "hello autonomous"
    finally:
        runner.close()

    # 2. Policy-blocked tool is hidden/rejected directly (no temporary user approval bypass)
    blocked_scope = _make_scope(
        tmp_path,
        tenant_id="tenant_blocked",
        thread_id="thread_blocked",
        run_id="run_blocked",
        blocked_tool_patterns=("execute",),
    )
    blocked_model = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_exec_blocked",
                        "name": "execute",
                        "args": {"command": "printf 'should not run' > forbidden.txt"},
                    }
                ],
            ),
            AIMessage(content="Tool was blocked"),
        ]
    )
    blocked_runner = factory.create_runner(scope=blocked_scope, model=blocked_model, checkpointer=InMemorySaver())
    try:
        blocked_result = blocked_runner.invoke("Attempt forbidden execute")
        assert blocked_result.status == "completed"
        assert not (blocked_scope.workspace_root / "forbidden.txt").exists()
    finally:
        blocked_runner.close()


@pytest.mark.contract
def test_context_archive_sink_receives_chained_records(tmp_path: Path) -> None:
    factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")
    scope = _make_scope(tmp_path, tenant_id="tenant_arch", thread_id="thread_arch", run_id="run_arch")
    sink = RecordingArchiveSink()
    saver = InMemorySaver()
    for index in range(2):
        model = ScriptedChatModel(responses=[AIMessage(content="answer"), AIMessage(content=f"summary #{index}")])
        runner = factory.create_runner(scope=scope, model=model, archive_sink=sink, checkpointer=saver)
        try:
            assert runner.invoke(f"task {index}").status == "completed"
            result = runner.compact_context(force=True)
            assert result.status == "compacted"
            runner.sync_archives()
            assert len(sink.records) == index + 1
            record = sink.records[-1]
            assert record.tenant_id == "tenant_arch"
            assert f"summary #{index}" in record.summary
            assert record.source_message_ids
            checkpoint = saver.get({"configurable": {"thread_id": scope.runtime_thread_id,
                                                     "checkpoint_ns": "", "checkpoint_id": record.checkpoint_ref}})
            assert checkpoint is not None
            assert checkpoint["id"] == record.checkpoint_ref
            state = runner.runner.prepared.graph.get_state({"configurable": {"thread_id": scope.runtime_thread_id,
                                                                             "checkpoint_id": record.checkpoint_ref}})
            assert record.source_message_ids == tuple(m.id for m in state.values["messages"])
        finally:
            runner.close()
    assert sink.records[0].parent_archive_ids == ()
    assert sink.records[1].parent_archive_ids == (sink.records[0].archive_id,)


@pytest.mark.parametrize("conflicting", [False, True])
def test_runner_ignores_cli_home(tmp_path, monkeypatch, conflicting):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    cli = home / ".deep-agent"
    if conflicting:
        cli.mkdir()
        (cli / "skills").write_text("invalid directory")
        (cli / "config.yaml").write_text("[invalid")
        (cli / "mcp.json").write_text("[invalid")
    factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")
    runner = factory.create_runner(scope=_make_scope(tmp_path), model=ScriptedChatModel(responses=[AIMessage(content="ok")]))
    try:
        assert runner.invoke("hello").status == "completed"
        with pytest.raises(PermissionError):
            runner.runner.prepared.backend.apply_sandbox_mode("full-access")
    finally:
        runner.close()
    assert cli.exists() == conflicting


@pytest.mark.contract
def test_presentation_projector_enforces_attention_management(tmp_path: Path) -> None:
    scope = _make_scope(tmp_path)
    projector = PresentationProjector(scope)

    # Internal noise must be suppressed; reasoning routes ONLY to THINKING_DELTA (never Level 0 MESSAGE_DELTA).
    assert projector.on_event(RunEvent(type="context_compaction")) is None
    assert projector.on_event(RunEvent(type="model_metrics", result={"tokens": 43280})) is None
    thinking_evt = projector.on_delta("thinking", "private chain of thought")
    assert thinking_evt is not None
    assert thinking_evt.event_type is PresentationEventType.THINKING_DELTA
    assert all(e.event_type is not PresentationEventType.MESSAGE_DELTA for e in projector.events)

    # Tool events must project to clean single-line summaries without raw args/stdout.
    started = projector.on_event(
        RunEvent(type="tool_started", name="execute", arguments={"command": "cat /etc/passwd"})
    )
    assert started is not None
    assert started.event_type is PresentationEventType.ACTIVITY_SUMMARY_UPDATED
    assert "/etc/passwd" not in str(started.payload)
    assert "execute" not in str(started.payload)

    completed_fail = projector.on_event(
        RunEvent(type="tool_completed", name="execute", result={"exit_code": 1, "stdout": "SECRET_RAW"}, is_error=True)
    )
    assert completed_fail is not None
    assert "SECRET_RAW" not in str(completed_fail.payload)
    assert "未成功" in completed_fail.payload["summary"]

    # Consecutive reads aggregate count.
    r1 = projector.on_event(RunEvent(type="tool_completed", name="read_file", result={"status": "ok"}))
    r2 = projector.on_event(RunEvent(type="tool_completed", name="read_file", result={"status": "ok"}))
    assert r1 is not None and "1" in r1.payload["summary"]
    assert r2 is not None and "2" in r2.payload["summary"]


@pytest.mark.contract
def test_pause_and_resume(tmp_path: Path) -> None:
    factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")
    runner = factory.create_runner(
        scope=_make_scope(tmp_path), model=ScriptedChatModel(responses=[AIMessage(content="resumed")])
    )
    try:
        runner.request_pause()
        assert runner.invoke("start").status == "paused"
        assert runner.status is PlatformRunStatus.PAUSED
        assert runner.continue_run().output == "resumed"
        assert runner.status is PlatformRunStatus.COMPLETED
    finally:
        runner.close()


@pytest.mark.contract
def test_cancel_active_command(tmp_path: Path) -> None:
    scope = _make_scope(tmp_path)
    factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")
    call = {"id": "slow", "name": "execute", "args": {"command": "touch started && sleep 15"}}
    model = ScriptedChatModel(responses=[AIMessage(content="", tool_calls=[call]), AIMessage(content="done")])
    runner = factory.create_runner(scope=scope, model=model)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(runner.invoke, "start")
            deadline = monotonic() + 8
            try:
                while not (scope.workspace_root / "started").exists():
                    assert monotonic() < deadline and not result.done()
                    sleep(0.02)
            finally:
                runner.request_cancel()
            assert result.result(timeout=5).status == "cancelled"
            assert runner.status is PlatformRunStatus.CANCELLED
    finally:
        runner.close()


@pytest.mark.contract
def test_same_run_id_never_replaces_existing_snapshot(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    manifest = source / "SKILL.md"
    manifest.write_text("first")
    snapshots = SkillSnapshotMaterializer(tmp_path / "snapshots")
    pins = (SkillPin("demo", "1", source),)
    first, _ = snapshots.materialize(run_id="shared", pins=pins)
    manifest.write_text("second")
    second, _ = snapshots.materialize(run_id="shared", pins=(SkillPin("demo", "2", source),))
    assert first and second and first != second
    assert (first / "demo/SKILL.md").read_text() == "first"
    assert (second / "demo/SKILL.md").read_text() == "second"


@pytest.mark.parametrize("bad_id", ["", ".", "..", "../other", "/tmp/outside", "a/b", "bad\n"])
def test_scope_rejects_unsafe_path_components(tmp_path: Path, bad_id: str) -> None:
    with pytest.raises(ValueError):
        _make_scope(tmp_path, branch_id=bad_id)
    with pytest.raises(ValueError):
        _make_scope(tmp_path, tenant_id=bad_id)


def test_close_retains_lease_until_runtime_confirms_cleanup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")
    scope = _make_scope(tmp_path)
    model = ScriptedChatModel(responses=[])
    runner = factory.create_runner(scope=scope, model=model)

    def incomplete() -> None:
        raise RuntimeError("still active")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(runner.runner, "close", incomplete)
            with pytest.raises(RuntimeError, match="still active"):
                runner.close()
            assert runner.status is PlatformRunStatus.CLEANUP_PENDING
            assert runner.lease.heartbeat()
            with pytest.raises(LeaseConflictError):
                factory.create_runner(scope=scope, model=model)
    finally:
        runner.close()
    assert runner.lease.released


def test_presentation_never_echoes_failure_details_or_guesses_subagent_success(tmp_path: Path) -> None:
    from agent.runtime.contracts import RunResult

    projector = PresentationProjector(scope=_make_scope(tmp_path))
    failed = projector.on_run_result(RunResult(status="failed", error="private-provider-response"))
    assert "private-provider-response" not in str(failed.payload)
    unknown = projector.on_event(RunEvent(type="subagent_finished", result={}))
    assert unknown and "已完成" not in unknown.payload["summary"]
    assert "private" not in str(projector.on_event(RunEvent(
        type="subagent_finished", result={"status": "private"}
    )).payload)


@pytest.mark.contract
async def test_async_compaction_projects_only_committed_state_and_retries_without_replay(tmp_path):
    from agent.context.manager import SUMMARIZATION_EVENT_KEY

    class InterruptedSink(RecordingArchiveSink):
        attempts = 0

        def write_archive(self, record):
            self.attempts += 1
            if self.attempts == 1:
                raise OSError("index unavailable")
            super().write_archive(record)

    sink = InterruptedSink()
    scope = _make_scope(tmp_path)
    factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")
    model = ScriptedChatModel(responses=[AIMessage(content="answer"), AIMessage(content="async summary")])
    runner = factory.create_runner(scope=scope, model=model, archive_sink=sink)
    try:
        assert runner.invoke("first constraint").status == "completed"
        graph = runner.runner.prepared.graph
        config = {"configurable": {"thread_id": scope.runtime_thread_id}}
        state = await graph.aget_state(config)
        outcome = await runner.runner.prepared.context_manager.acompact(
            raw_messages=state.values["messages"], force=True,
        )
        assert outcome.status == "compacted"
        runner.sync_archives()
        assert sink.attempts == 0
        saved = await graph.aupdate_state(config, {SUMMARIZATION_EVENT_KEY: outcome.event})
        with pytest.raises(OSError, match="index unavailable"):
            runner.sync_archives()
        calls = model.call_index
        runner.sync_archives()
        runner.sync_archives()
        assert model.call_index == calls
        assert len(sink.records) == 1
        assert sink.records[0].checkpoint_ref == saved["configurable"]["checkpoint_id"]
        assert "async summary" in sink.records[0].summary
    finally:
        runner.close()
