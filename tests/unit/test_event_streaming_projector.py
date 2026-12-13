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
from packages.platform_core.application.agent_run_service import _CoalescingRunEventSink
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

    # Chronological trace contains the thinking round without empty steps.
    trace = project_run_trace(projector.events, is_active=False)
    assert trace == [
        {
            "kind": "thinking",
            "round": 1,
            "sequence": e1.sequence,
            "text": "先分析用户问题",
            "active": False,
        }
    ]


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

    # Active tool step updates in place on completion so 1 search = 1 crisp trace line.
    trace = project_run_trace(projector.events, is_active=False)
    assert [(item["kind"], item.get("summary") or item.get("text")) for item in trace] == [
        ("thinking", "需要查规范"),
        ("step", "已找到 2 条相关依据"),
        ("thinking", "杭州上限为 600 元"),
    ]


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
    assert trace == [
        {
            "kind": "thinking",
            "round": 1,
            "sequence": trace[0]["sequence"],
            "text": "重试思路",
            "active": False,
        }
    ]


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
    sink = _CoalescingRunEventSink(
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
    assert persisted[1].payload == {"text": "", "round": 1, "done": True}
    assert persisted[2].payload == {"text": "答案在此"}
    assert [e.sequence for e in persisted] == [1, 2, 3, 4]
    assert len(published) == 4
    assert persisted[-1].payload["status"] == PlatformRunStatus.COMPLETED.value
