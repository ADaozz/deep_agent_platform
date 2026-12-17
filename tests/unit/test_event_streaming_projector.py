"""Unit tests for cumulative-to-incremental streaming projection, thinking rounds, and sink coalescing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agent.runtime.contracts import RunEvent, RunResult

from packages.contracts.runtime import (
    PlatformRunStatus,
    PresentationEvent,
    PresentationEventType,
    RuntimeScope,
)
from packages.platform_core.application.run_events import CoalescingRunEventSink
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.runtime_adapter.event_projector import PresentationProjector, project_run_trace


def _scope(tmp_path: Path) -> RuntimeScope:
    return RuntimeScope(
        tenant_id="ten_stream",
        principal_id="usr_stream",
        workspace_id="ws_stream",
        conversation_id="conv_stream",
        branch_id="br_stream",
        runtime_thread_id="thr_stream",
        run_id="run_stream",
        workspace_root=tmp_path / "ws",
    )


def test_projector_converts_cumulative_reasoning_and_assistant_deltas(tmp_path: Path) -> None:
    projector = PresentationProjector(_scope(tmp_path))

    projector.on_event(RunEvent(type="assistant_started"))
    e1 = projector.on_delta("reasoning", "先分析")
    e2 = projector.on_delta("reasoning", "先分析用户问题")
    e3 = projector.on_delta("assistant", "Python ")
    e4 = projector.on_delta("assistant", "Python GIL 是全局解释器锁。")
    projector.on_event(RunEvent(type="assistant_completed", content="Python GIL 是全局解释器锁。", result={"thinking": "先分析用户问题"}))
    projector.on_run_result(RunResult(status="completed", output="Python GIL 是全局解释器锁。"))

    assert e1 is not None and e1.event_type is PresentationEventType.THINKING_DELTA
    assert e1.payload == {"text": "先分析", "round": 1}
    assert e2 is not None and e2.event_type is PresentationEventType.THINKING_DELTA
    assert e2.payload == {"text": "用户问题", "round": 1}
    assert e3 is not None and e3.event_type is PresentationEventType.MESSAGE_DELTA
    assert e3.payload == {"text": "Python "}
    assert e4 is not None and e4.event_type is PresentationEventType.MESSAGE_DELTA
    assert e4.payload == {"text": "GIL 是全局解释器锁。"}

    thinking_events = [e for e in projector.events if e.event_type is PresentationEventType.THINKING_DELTA]
    assert "".join(str(e.payload.get("text") or "") for e in thinking_events) == "先分析用户问题"
    assert any(e.payload.get("done") is True and e.payload.get("round") == 1 for e in thinking_events)

    message_events = [e for e in projector.events if e.event_type is PresentationEventType.MESSAGE_DELTA]
    assert "".join(str(e.payload.get("text") or "") for e in message_events) == "Python GIL 是全局解释器锁。"

    # Chronological trace contains the thinking round without empty steps (with duration_ms).
    trace = project_run_trace(projector.events, is_active=False)
    assert len(trace) == 1
    assert trace[0]["kind"] == "thinking"
    assert trace[0]["round"] == 1
    assert trace[0]["sequence"] == e1.sequence
    assert trace[0]["text"] == "先分析用户问题"
    assert trace[0]["active"] is False
    assert isinstance(trace[0]["duration_ms"], int) and trace[0]["duration_ms"] >= 0


def test_projector_handles_multi_turn_tools_and_chronological_trace(tmp_path: Path) -> None:
    projector = PresentationProjector(_scope(tmp_path))

    # Turn 1: reasoning -> preamble -> hidden discover_tools -> search_knowledge
    projector.on_event(RunEvent(type="assistant_started"))
    projector.on_delta("reasoning", "需要查规范")
    projector.on_delta("assistant", "我先查一下资料。")
    projector.on_event(RunEvent(type="assistant_completed"))
    assert projector.on_event(RunEvent(type="tool_started", name="discover_tools")) is None
    assert projector.on_event(RunEvent(type="tool_completed", name="discover_tools", result={"ok": True})) is None
    projector.on_event(RunEvent(type="tool_started", name="search_knowledge"))
    projector.on_event(
        RunEvent(type="tool_completed", name="search_knowledge", result={"evidence": [{"k": 1}, {"k": 2}]})
    )

    # Turn 2: second reasoning round -> final answer (resets preamble)
    projector.on_event(RunEvent(type="assistant_started"))
    projector.on_delta("reasoning", "杭州上限为 600 元")
    final_delta = projector.on_delta("assistant", "杭州住宿费上限为 600 元/晚。")
    projector.on_event(RunEvent(type="assistant_completed"))

    assert final_delta is not None
    assert final_delta.payload == {"text": "杭州住宿费上限为 600 元/晚。", "reset": True}

    # Active search step updates in place on completion so 1 search = 1 crisp trace item.
    trace = project_run_trace(projector.events, is_active=False)
    assert [(item["kind"], item.get("summary") or item.get("text")) for item in trace] == [
        ("thinking", "需要查规范"),
        ("search", "已找到 2 条相关依据"),
        ("thinking", "杭州上限为 600 元"),
    ]
    assert trace[1]["search_kind"] == "file"
    assert trace[1]["status"] == "done"
    assert trace[1]["source_count"] == 2
    assert all(not item["active"] for item in trace)


def test_projector_aggregates_consecutive_searches_and_distinguishes_kinds(tmp_path: Path) -> None:
    projector = PresentationProjector(_scope(tmp_path))

    # Consecutive file searches aggregate under the same search_id and deduplicate sources.
    projector.on_event(RunEvent(type="tool_started", name="search_knowledge"))
    projector.on_event(
        RunEvent(
            type="tool_completed",
            name="search_knowledge",
            result={
                "evidence": [
                    {"file_id": "f1", "filename": "差旅规范.docx", "location": "段落 2", "text": "杭州上限 480 元"},
                ]
            },
        )
    )
    projector.on_event(RunEvent(type="tool_started", name="search_knowledge"))
    projector.on_event(
        RunEvent(
            type="tool_completed",
            name="search_knowledge",
            result={
                "evidence": [
                    {"file_id": "f1", "filename": "差旅规范.docx", "location": "段落 2", "text": "杭州上限 480 元"},
                    {"file_id": "f2", "filename": "财务补充.pdf", "location": "第 3 页", "text": "例外条款"},
                ]
            },
        )
    )
    # Ordinary read_file and memory search MUST NOT be classified as search kind.
    projector.on_event(RunEvent(type="tool_started", name="read_file"))
    projector.on_event(RunEvent(type="tool_completed", name="read_file", result={"ok": True}))
    projector.on_event(RunEvent(type="tool_started", name="search_memory"))
    projector.on_event(RunEvent(type="tool_completed", name="search_memory", result={"evidence": [{"k": 1}]}))

    # Web search uses search_kind="web" with sanitized URLs.
    projector.on_event(RunEvent(type="tool_started", name="web_search"))
    projector.on_event(
        RunEvent(
            type="tool_completed",
            name="web_search",
            result={"results": [{"title": "Rare UI Docs", "url": "https://www.rareui.com/components/websearch"}]},
        )
    )

    trace = project_run_trace(projector.events, is_active=False)
    assert [t["kind"] for t in trace] == ["search", "step", "step", "search"]
    assert trace[0]["search_kind"] == "file"
    assert trace[0]["source_count"] == 2
    assert len(trace[0]["source_refs"]) == 2
    assert trace[1]["phase"] == "reading"
    assert trace[2]["phase"] == "memory"
    assert trace[3]["search_kind"] == "web"
    assert trace[3]["source_count"] == 1
    assert trace[3]["source_refs"][0]["url"] == "https://www.rareui.com/components/websearch"


def test_projector_tracks_per_tool_steps_edit_diffs_and_token_usage(tmp_path: Path) -> None:
    from agent.runtime.contracts import RunResult

    from packages.runtime_adapter.event_projector import extract_run_telemetry

    projector = PresentationProjector(_scope(tmp_path))
    projector.on_event(RunEvent(type="assistant_started"))
    projector.on_event(
        RunEvent(
            type="model_metrics",
            result={"input_tokens": 500, "output_tokens": 120, "reasoning_tokens": 40},
        )
    )
    # Duplicate raw usage on the same turn MUST NOT double-count.
    projector.on_event(RunEvent(type="usage", result={"input_tokens": 500, "output_tokens": 120}))

    # Two distinct tool calls (read_file + edit_file) -> 1-to-1 trace steps with exact diff counts.
    projector.on_event(
        RunEvent(type="tool_started", tool_call_id="tc_1", name="read_file", arguments={"file_path": "/app/main.py"})
    )
    projector.on_event(RunEvent(type="tool_completed", tool_call_id="tc_1", name="read_file", result={"ok": True}))

    projector.on_event(
        RunEvent(
            type="tool_started",
            tool_call_id="tc_2",
            name="edit_file",
            arguments={
                "file_path": "/app/main.py",
                "old_string": "a = 1\nb = 2\n",
                "new_string": "a = 1\nb = 20\nc = 30\nd = 40\n",
            },
        )
    )
    projector.on_event(
        RunEvent(
            type="tool_completed",
            tool_call_id="tc_2",
            name="edit_file",
            result={"ok": True},
            artifact={"edit_start_lines": [14]},
        )
    )

    projector.on_event(RunEvent(type="assistant_started"))
    projector.on_event(RunEvent(type="model_metrics", result={"input_tokens": 600, "output_tokens": 80}))
    projector.on_run_result(RunResult(status="completed", output="done"))

    trace = project_run_trace(projector.events, is_active=False)
    assert len(trace) == 2
    assert trace[0]["step_id"] == "tc_1"
    assert trace[0]["summary"] == "已阅读 main.py"
    assert isinstance(trace[0]["duration_ms"], int) and trace[0]["duration_ms"] >= 0
    assert trace[1]["step_id"] == "tc_2"
    assert len(trace[1]["file_diffs"]) == 1
    diff_item = trace[1]["file_diffs"][0]
    assert (diff_item["filename"], diff_item["added"], diff_item["removed"]) == ("main.py", 3, 1)
    # Reuses Core's edit_start_lines (14) for real 1-based line numbers in expandable diff!
    assert diff_item["lines"][0]["old_line"] == 14
    assert any(ln["type"] == "del" and ln["old_line"] == 15 and ln["text"] == "b = 2" for ln in diff_item["lines"])
    assert any(ln["type"] == "add" and ln["new_line"] == 15 and ln["text"] == "b = 20" for ln in diff_item["lines"])

    usage, duration_ms = extract_run_telemetry(projector.events)
    assert usage == {"input_tokens": 1100, "output_tokens": 200, "total_tokens": 1300, "reasoning_tokens": 40}
    assert duration_ms is not None and duration_ms >= 0


def test_projector_handles_retry_reset_and_ignores_duplicate_core_delta_events(tmp_path: Path) -> None:
    projector = PresentationProjector(_scope(tmp_path))

    projector.on_event(RunEvent(type="assistant_started"))
    assert projector.on_event(RunEvent(type="thinking_delta", content="raw")) is None
    assert projector.on_event(RunEvent(type="assistant_delta", content="raw")) is None
    projector.on_delta("reasoning", "草稿思路")
    projector.on_delta("assistant", "错误半句")
    # Simulated retry reset from StreamDeltaCallback.on_retry
    r_reset = projector.on_delta("reasoning", "")
    a_reset = projector.on_delta("assistant", "")
    projector.on_delta("reasoning", "重试思路")
    projector.on_delta("assistant", "重试回答")

    assert r_reset is not None and r_reset.payload == {"text": "", "round": 1, "reset": True}
    assert a_reset is not None and a_reset.payload == {"text": "", "reset": True}

    trace = project_run_trace(projector.events, is_active=True)
    assert len(trace) == 1
    assert trace[0]["kind"] == "thinking"
    assert trace[0]["round"] == 1
    assert trace[0]["text"] == "重试思路"
    assert trace[0]["active"] is False
    assert isinstance(trace[0]["duration_ms"], int) and trace[0]["duration_ms"] >= 0


def test_coalescing_sink_orders_thinking_and_message_deltas(tmp_path: Path) -> None:
    persisted: list[PresentationEvent] = []
    published: list[str] = []

    class _FakeRuns:
        def append_event(self, ctx: Any, event: PresentationEvent) -> None:
            persisted.append(event)

    class _FakeBus:
        def publish_event(self, tenant_id: str, run_id: str, data: str) -> None:
            published.append(data)

    ctx = TenantContext(tenant_id="ten_stream", principal_id="usr_stream", role=TenantRole.ORG_ADMIN)
    sink = CoalescingRunEventSink(
        ctx=ctx,
        run_id="run_stream",
        conversation_id="conv_stream",
        branch_id="br_stream",
        runs=_FakeRuns(),  # type: ignore[arg-type]
        event_bus=_FakeBus(),  # type: ignore[arg-type]
    )
    projector = PresentationProjector(_scope(tmp_path), sink=sink)
    projector.on_event(RunEvent(type="assistant_started"))
    projector.on_delta("reasoning", "一")
    projector.on_delta("reasoning", "一二三")
    projector.on_delta("assistant", "答")
    projector.on_delta("assistant", "答案在此")
    projector.on_run_result(RunResult(status="completed", output="答案在此"))
    sink.flush_terminal()

    types = [e.event_type for e in persisted]
    assert types == [
        PresentationEventType.THINKING_DELTA,
        PresentationEventType.THINKING_DELTA,
        PresentationEventType.MESSAGE_DELTA,
        PresentationEventType.RUN_COMPLETED,
    ]
    assert persisted[0].payload == {"text": "一二三", "round": 1}
    assert persisted[1].payload["text"] == ""
    assert persisted[1].payload["round"] == 1
    assert persisted[1].payload["done"] is True
    assert isinstance(persisted[1].payload["duration_ms"], int) and persisted[1].payload["duration_ms"] >= 0
    assert persisted[2].payload == {"text": "答案在此"}
    assert [e.sequence for e in persisted] == [1, 2, 3, 4]
    assert len(published) == 4
    assert persisted[-1].payload["status"] == PlatformRunStatus.COMPLETED.value


def test_project_run_trace_upgrades_legacy_search_events_to_unified_search_capsules() -> None:
    def _evt(seq: int, etype: PresentationEventType, payload: dict[str, Any]) -> PresentationEvent:
        return PresentationEvent(
            event_id=f"evt_{seq}",
            sequence=seq,
            schema_version="1.0",
            tenant_id="ten_legacy",
            conversation_id="conv_legacy",
            branch_id="br_legacy",
            run_id="run_legacy",
            event_type=etype,
            payload=payload,
        )

    events = [
        _evt(10, PresentationEventType.ACTIVITY_SUMMARY_UPDATED, {"phase": "searching", "active": True, "summary": "正在检索相关资料"}),
        _evt(11, PresentationEventType.ACTIVITY_SUMMARY_UPDATED, {"phase": "searching", "active": True, "summary": "正在检索相关资料"}),
        _evt(12, PresentationEventType.ACTIVITY_SUMMARY_UPDATED, {"phase": "searching", "active": False, "summary": "未检索到相关依据"}),
        _evt(13, PresentationEventType.ACTIVITY_SUMMARY_UPDATED, {"phase": "searching", "active": False, "summary": "已找到 3 条相关依据"}),
        _evt(14, PresentationEventType.THINKING_DELTA, {"round": 1, "text": "继续追查"}),
        _evt(15, PresentationEventType.THINKING_DELTA, {"round": 1, "text": "", "done": True}),
        _evt(20, PresentationEventType.ACTIVITY_SUMMARY_UPDATED, {"phase": "searching", "active": True, "summary": "正在检索相关资料"}),
        _evt(21, PresentationEventType.ACTIVITY_SUMMARY_UPDATED, {"phase": "searching", "active": False, "summary": "未检索到相关依据"}),
        _evt(22, PresentationEventType.ACTIVITY_SUMMARY_UPDATED, {"phase": "memory", "active": False, "summary": "已召回 2 条相关记忆"}),
    ]

    trace = project_run_trace(events, is_active=False)
    assert len(trace) == 4
    assert trace[0]["kind"] == "search"
    assert trace[0]["search_kind"] == "file"
    assert trace[0]["summary"] == "已找到 3 条相关依据"
    assert trace[0]["source_count"] == 3
    assert trace[0]["status"] == "done"

    assert trace[1]["kind"] == "thinking"
    assert trace[2]["kind"] == "search"
    assert trace[2]["search_kind"] == "file"
    assert trace[2]["summary"] == "未检索到相关依据"
    assert trace[2]["source_count"] == 0

    # Memory search remains a separate step, not merged into file search capsules.
    assert trace[3]["kind"] == "step"
    assert trace[3]["phase"] == "memory"


def test_projector_merges_consecutive_tools_silences_internal_and_simplifies_commands(tmp_path: Path) -> None:
    projector = PresentationProjector(_scope(tmp_path))

    # Internal tools and empty write_stdin polls must never surface.
    assert projector.on_event(RunEvent(type="tool_started", tool_call_id="c0", name="compact_conversation")) is None
    assert projector.on_event(RunEvent(type="tool_completed", tool_call_id="c0", name="compact_conversation", result="ok")) is None
    assert (
        projector.on_event(
            RunEvent(type="tool_started", tool_call_id="ws0", name="write_stdin", arguments={"action": "write", "chars": ""})
        )
        is None
    )
    assert projector.on_event(RunEvent(type="tool_completed", tool_call_id="ws0", name="write_stdin", result="")) is None

    # Serial file reads (1 file, then 2 files) merge into a single 3-file read step.
    projector.on_event(RunEvent(type="tool_started", tool_call_id="r1", name="read", arguments={"file_path": "/ws/a.py"}))
    projector.on_event(RunEvent(type="tool_completed", tool_call_id="r1", name="read", result="ok"))
    projector.on_event(RunEvent(type="assistant_completed"))
    projector.on_event(RunEvent(type="tool_started", tool_call_id="r2", name="read", arguments={"file_path": "/ws/b.py"}))
    projector.on_event(RunEvent(type="tool_started", tool_call_id="r3", name="read", arguments={"file_path": "/ws/c.py"}))
    projector.on_event(RunEvent(type="tool_completed", tool_call_id="r2", name="read", result="ok"))
    projector.on_event(RunEvent(type="tool_completed", tool_call_id="r3", name="read", result="ok"))

    # Consecutive shell commands simplify to "Ran N commands".
    projector.on_event(RunEvent(type="tool_started", tool_call_id="e1", name="execute", arguments={"command": "pytest"}))
    projector.on_event(RunEvent(type="tool_completed", tool_call_id="e1", name="execute", result={"exit_code": 0}))
    projector.on_event(RunEvent(type="tool_started", tool_call_id="e2", name="execute", arguments={"command": "ruff check"}))
    projector.on_event(RunEvent(type="tool_completed", tool_call_id="e2", name="execute", result={"exit_code": 0}))

    # Consecutive edits merge file_diffs summing added/removed per file.
    projector.on_event(
        RunEvent(
            type="tool_started",
            tool_call_id="w1",
            name="edit",
            arguments={"file_path": "/ws/a.py", "old_string": "x = 1", "new_string": "x = 1\ny = 2"},
        )
    )
    projector.on_event(RunEvent(type="tool_completed", tool_call_id="w1", name="edit", result="ok"))
    projector.on_event(
        RunEvent(
            type="tool_started",
            tool_call_id="w2",
            name="edit",
            arguments={"file_path": "/ws/a.py", "old_string": "y = 2", "new_string": "y = 3\nz = 4"},
        )
    )
    projector.on_event(RunEvent(type="tool_completed", tool_call_id="w2", name="edit", result="ok"))

    # Core delete, standalone web_fetch, and branch convergence tools align cleanly.
    projector.on_event(RunEvent(type="tool_started", tool_call_id="d1", name="delete", arguments={"file_path": "/ws/old.tmp"}))
    projector.on_event(RunEvent(type="tool_completed", tool_call_id="d1", name="delete", result="ok"))
    projector.on_event(RunEvent(type="tool_started", tool_call_id="f1", name="web_fetch", arguments={"url": "https://example.com"}))
    projector.on_event(
        RunEvent(
            type="tool_completed",
            tool_call_id="f1",
            name="web_fetch",
            artifact={"provider": "deepseek", "url": "https://example.com", "title": "Example"},
        )
    )
    projector.on_event(RunEvent(type="tool_started", tool_call_id="b1", name="inspect_branches", arguments={}))
    projector.on_event(RunEvent(type="tool_completed", tool_call_id="b1", name="inspect_branches", result="{}"))

    trace = project_run_trace(projector.events, is_active=False)
    assert [(t["kind"], t.get("phase"), t.get("summary")) for t in trace] == [
        ("step", "reading", "已阅读 3 个文件"),
        ("step", "executing", "已执行 2 条命令"),
        ("step", "writing", "a.py"),
        ("step", "deleting", "已删除 old.tmp"),
        ("search", "searching", "已查看 1 个网页"),
        ("step", "branch", "已完成查看分支结论与文件"),
    ]
    assert [(d["filename"], d["added"], d["removed"]) for d in trace[2]["file_diffs"]] == [("a.py", 3, 1)]
    assert len(trace[2]["file_diffs"][0]["lines"]) >= 3
    assert len(trace[1]["commands"]) == 2
    assert trace[1]["commands"][0]["label"] == "运行 Python 测试"
    assert trace[1]["commands"][0]["status"] == "done"
    assert isinstance(trace[1]["duration_ms"], int) and trace[1]["duration_ms"] >= 0
    assert trace[4]["search_kind"] == "web"
    assert trace[4]["source_refs"][0]["url"] == "https://example.com"




def test_persisted_stream_survives_a_missed_notification_and_keeps_contiguous_sequences() -> None:
    persisted = []
    ctx = TenantContext("t", "p", TenantRole.MEMBER)

    class Journal:
        def append_event(self, _ctx, event):
            persisted.append(event)

    class Outage:
        def publish_event(self, *args):
            raise ConnectionError("notification transport unavailable")

    sink = CoalescingRunEventSink(
        ctx=ctx, run_id="run", conversation_id="c", branch_id="b", runs=Journal(), event_bus=Outage()
    )
    sink.emit_custom(PresentationEventType.MESSAGE_DELTA, {"text": "完成"})
    sink.emit_custom(PresentationEventType.RUN_COMPLETED, {"status": "COMPLETED"})
    assert [(entry.sequence, entry.event_type.value) for entry in persisted] == [(1, "MessageDelta"), (2, "RunCompleted")]


def test_trace_keeps_distinct_ids_across_step_kinds_and_earlier_file_hits() -> None:
    def summary(seq, **payload):
        return PresentationEvent(
            str(seq), seq, "1.0", "t", "c", "b", "r", PresentationEventType.ACTIVITY_SUMMARY_UPDATED, payload
        )

    events = [
        summary(1, step_id="same", summary="正在读取", active=True),
        summary(2, search_id="same", summary="已找到 2 条相关依据", source_count=2,
                search_kind="file", status="done", source_refs=[{"id": "doc"}]),
        summary(3, search_id="same", summary="未检索到相关依据", source_count=0, search_kind="file", status="done"),
        summary(4, step_id="same", summary="已读取", duration_ms=10),
    ]
    step, search = project_run_trace(events)
    assert (step["kind"], step["summary"], step["sequence"], step["duration_ms"]) == ("step", "已读取", 1, 10)
    assert (search["kind"], search["source_count"], search["summary"]) == ("search", 2, "已找到 2 条相关依据")
    assert search["source_refs"] == [{"id": "doc"}]


def test_trace_reset_restarts_round_and_legacy_steps_close_last_matching_phase() -> None:
    def event(kind, seq, **payload):
        return PresentationEvent(str(seq), seq, "1.0", "t", "c", "b", "r", kind, payload)

    step = PresentationEventType.ACTIVITY_SUMMARY_UPDATED
    delta = PresentationEventType.THINKING_DELTA
    events = [
        event(step, 1, phase="a", summary="first", active=True),
        event(delta, 2, text="old", done=True, duration_ms=10),
        event(step, 3, phase="b", summary="second", active=True),
        event(step, 4, phase="a", summary="third", active=True),
        event(delta, 5, text="new", reset=True),
        event(step, 6, phase="a", summary="done", duration_ms=11),
        event(delta, 7, text="…"),
    ]
    first, thinking, second, third = project_run_trace(events, is_active=True)
    assert first["active"] and second["active"] and not third["active"]
    assert third["summary"] == "done" and third["duration_ms"] == 11
    assert thinking["text"] == "new…" and thinking["active"] and "duration_ms" not in thinking


def test_single_command_summary_uses_chinese_action_without_english_wrapper(tmp_path: Path) -> None:
    projector = PresentationProjector(_scope(tmp_path))
    e1 = projector.on_event(
        RunEvent(type="tool_started", tool_call_id="c1", name="execute", arguments={"command": "python3 -c 'print(1)'"})
    )
    assert e1 is not None and e1.payload["summary"] == "正在执行 Python 代码"
    e2 = projector.on_event(RunEvent(type="tool_completed", tool_call_id="c1", name="execute", result="1"))
    assert e2 is not None and e2.payload["summary"] == "已执行 Python 代码"

    # Consecutive execute tool in same turn groups into multi-command Chinese summary
    e3 = projector.on_event(
        RunEvent(type="tool_started", tool_call_id="c2", name="execute", arguments={"command": "curl -s https://example.com"})
    )
    assert e3 is not None and e3.payload["summary"] == "正在执行 2 条命令"
    e4 = projector.on_event(RunEvent(type="tool_completed", tool_call_id="c2", name="execute", result="ok"))
    assert e4 is not None and e4.payload["summary"] == "已执行 2 条命令"

    # Isolated single curl command uses localized action summary directly
    projector2 = PresentationProjector(_scope(tmp_path))
    s1 = projector2.on_event(
        RunEvent(type="tool_started", tool_call_id="c3", name="execute", arguments={"command": "curl -s https://example.com"})
    )
    assert s1 is not None and s1.payload["summary"] == "正在获取网络数据"
    s2 = projector2.on_event(RunEvent(type="tool_completed", tool_call_id="c3", name="execute", result="ok"))
    assert s2 is not None and s2.payload["summary"] == "已获取网络数据"


def test_resumed_run_with_restarted_rounds_never_reopens_historical_thinking(tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta

    t0 = datetime(2026, 12, 17, 1, 50, 0, tzinfo=UTC)

    def _ev(seq: int, offset_s: int, etype: PresentationEventType, payload: dict[str, Any]) -> PresentationEvent:
        return PresentationEvent(
            event_id=f"e_{seq}",
            sequence=seq,
            schema_version="1.0",
            tenant_id="t",
            conversation_id="c",
            branch_id="b",
            run_id="r",
            event_type=etype,
            payload=payload,
            timestamp=t0 + timedelta(seconds=offset_s),
        )

    events = [
        _ev(1, 0, PresentationEventType.THINKING_DELTA, {"round": 1, "text": "第一段思考1"}),
        _ev(2, 2, PresentationEventType.THINKING_DELTA, {"round": 1, "text": "", "done": True, "duration_ms": 2000}),
        _ev(3, 3, PresentationEventType.THINKING_DELTA, {"round": 2, "text": "第一段思考2"}),
        _ev(4, 5, PresentationEventType.THINKING_DELTA, {"round": 2, "text": "", "done": True, "duration_ms": 2000}),
        _ev(5, 6, PresentationEventType.ACTIVITY_SUMMARY_UPDATED, {"step_id": "s1", "phase": "searching", "summary": "已找到 2 条资料", "active": False, "duration_ms": 1000}),
        _ev(6, 7, PresentationEventType.THINKING_DELTA, {"round": 3, "text": "暂停前思考3"}),
        # Run paused without explicit done:true on round 3
        _ev(7, 8, PresentationEventType.RUN_STATE_CHANGED, {"status": "PAUSED"}),
        # Resumed later: projector starts from round=1 again
        _ev(8, 300, PresentationEventType.THINKING_DELTA, {"round": 1, "text": "恢复后思考1"}),
        _ev(9, 302, PresentationEventType.THINKING_DELTA, {"round": 1, "text": "", "done": True, "duration_ms": 2000}),
        _ev(10, 303, PresentationEventType.THINKING_DELTA, {"round": 3, "text": "恢复后思考3"}),
    ]
    trace = project_run_trace(events, is_active=True)
    assert [(item["kind"], item.get("round"), item.get("text"), item.get("active")) for item in trace] == [
        ("thinking", 1, "第一段思考1", False),
        ("thinking", 2, "第一段思考2", False),
        ("step", None, None, False),
        ("thinking", 3, "暂停前思考3", False),
        ("thinking", 1, "恢复后思考1", False),
        ("thinking", 3, "恢复后思考3", True),
    ]
    # Historical round=3 must retain pre-pause duration, not span across the 300s pause gap
    assert trace[3]["duration_ms"] == 1000


def test_suppressed_discover_tools_closes_active_thinking(tmp_path: Path) -> None:
    projector = PresentationProjector(_scope(tmp_path))
    projector.on_delta("reasoning", "需要查找工具")
    projector.on_event(RunEvent(type="tool_started", tool_call_id="d1", name="discover_tools", arguments={"query": "email"}))
    projector.on_event(RunEvent(type="tool_completed", tool_call_id="d1", name="discover_tools", result="[]"))
    trace = project_run_trace(projector.events, is_active=True)
    assert len(trace) == 1
    assert trace[0]["kind"] == "thinking"
    assert trace[0]["active"] is False
