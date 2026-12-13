"""Unit tests for P0-2 deterministic memory extraction, scoring, and Attention Management projection."""

from __future__ import annotations

from pathlib import Path

from agent.runtime.contracts import RunEvent

from packages.contracts.runtime import PresentationEventType, RuntimeScope
from packages.platform_core.application.memory_service import extract_memory_operations
from packages.platform_core.domain.memory import MemoryKind
from packages.runtime_adapter.event_projector import PresentationProjector


def test_extract_memory_operations_handles_tags_preferences_and_denials() -> None:
    text = """
    [C-01] 所有 API 必须强制启用 PostgreSQL RLS
    DEC-02: 审批默认采用 ask 模式
    记住：回复请保持精炼中文，优先给出结论
    取消之前的 C-09
    作废 [DEC-08]
    """
    upserts, denials = extract_memory_operations(text)
    by_key = {k: (kind, body) for kind, k, body in upserts}

    assert "C-01" in by_key and by_key["C-01"][0] is MemoryKind.CONSTRAINT
    assert "PostgreSQL RLS" in by_key["C-01"][1]
    assert "DEC-02" in by_key and by_key["DEC-02"][0] is MemoryKind.DECISION
    assert any(kind is MemoryKind.PREFERENCE and "精炼中文" in body for kind, _, body in upserts)
    assert set(denials) == {"C-09", "DEC-08"}


def test_projector_projects_search_memory_without_leaking_payload(tmp_path: Path) -> None:
    scope = RuntimeScope(
        tenant_id="ten_mem",
        principal_id="usr_mem",
        workspace_id="ws_mem",
        conversation_id="conv_mem",
        branch_id="br_mem",
        runtime_thread_id="thr_mem",
        run_id="run_mem",
        workspace_root=tmp_path / "ws",
    )
    projector = PresentationProjector(scope)

    started = projector.on_event(
        RunEvent(type="tool_started", name="search_memory", arguments={"query": "SECRET_QUERY"})
    )
    assert started is not None
    assert started.event_type is PresentationEventType.ACTIVITY_SUMMARY_UPDATED
    assert started.payload["summary"] == "正在检索历史记忆与归档"
    assert "SECRET_QUERY" not in str(started.payload)

    completed = projector.on_event(
        RunEvent(
            type="tool_completed",
            name="search_memory",
            result={"evidence": [{"key": "M1", "content": "SECRET_MEMORY_BODY"}, {"key": "A1", "content": "ARCH"}]},
        )
    )
    assert completed is not None
    assert completed.payload["summary"] == "已召回 2 条相关记忆"
    assert "SECRET_MEMORY_BODY" not in str(completed.payload)
