"""Deterministic three-layer event projector enforcing Attention Management (Section 15)."""

from __future__ import annotations

import shlex
import uuid
from collections.abc import Mapping
from typing import Any

from agent.runtime.contracts import RunEvent, RunResult

from packages.contracts.runtime import (
    RUN_FAILURE_MESSAGE,
    PlatformRunStatus,
    PresentationEvent,
    PresentationEventType,
    RunEventSink,
    RuntimeScope,
)

SCHEMA_VERSION = "1.0"

# Internal runtime events that MUST NOT surface in default Level 0/1 chat UI.
_SUPPRESSED_EVENT_KINDS = frozenset(
    {
        "context_compaction",
        "compaction_started",
        "compaction_completed",
        "session_summary_requested",
        "model_metrics",
        "mcp_discovery",
        "credential_refreshed",
    }
)

_READ_TOOLS = frozenset({"read_file", "ls", "glob", "grep"})
_WRITE_TOOLS = frozenset({"write_file", "edit_file"})
_SEARCH_TOOLS = frozenset({"web_search", "web_fetch", "knowledge_search", "search_knowledge"})


def approval_summary(call: Mapping[str, Any]) -> str:
    """Describe only recognized actions. Never treat a label as an authorization decision."""
    name = call.get("name")
    if name in _READ_TOOLS:
        return "读取工作区文件"
    if name in _WRITE_TOOLS or name == "apply_patch":
        return "修改工作区文件"
    if name in _SEARCH_TOOLS:
        return "检索相关资料"
    if name == "delete_file":
        return "删除工作区文件"
    if name == "start_task":
        return "委派子任务"
    if name != "execute":
        return "调用外部工具"

    fallback = "运行工作区命令"
    args = call.get("args")
    command = args.get("command") if isinstance(args, Mapping) else None
    if not isinstance(command, str) or any(c in command for c in "\r\n$`"):
        return fallback
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ""
        words = list(lexer)
    except ValueError:
        return fallback
    if not words or any(word and not word.strip(lexer.punctuation_chars) for word in words):
        return fallback
    if words[:2] == ["uv", "run"]:
        words = words[2:]
    if words[:1] in (["python"], ["python3"]):
        if words[1:2] == ["-m"]:
            words = words[2:]
        elif words[1:2] == ["-c"]:
            return "执行 Python 代码"
    if words[:1] == ["pytest"]:
        return "运行 Python 测试"
    if words[:1] == ["rm"]:
        return "删除工作区文件或目录"
    if words[:2] in (["npm", "ci"], ["npm", "install"], ["pip", "install"], ["uv", "sync"]):
        return "安装项目依赖"
    if words[:3] == ["npm", "run", "build"]:
        return "构建项目"
    if words[:2] == ["npm", "test"]:
        return "运行项目测试"
    return fallback


def map_run_result_status(status: str) -> PlatformRunStatus:
    """Map Core RunResult.status to PlatformRunStatus."""
    mapping = {
        "completed": PlatformRunStatus.COMPLETED,
        "failed": PlatformRunStatus.FAILED,
        "cancelled": PlatformRunStatus.CANCELLED,
        "waiting_confirmation": PlatformRunStatus.WAITING_APPROVAL,
        "waiting_human": PlatformRunStatus.WAITING_INPUT,
        "paused": PlatformRunStatus.PAUSED,
        "runtime_config_boundary": PlatformRunStatus.RUNNING,
    }
    return mapping.get(status, PlatformRunStatus.FAILED)


class PresentationProjector:
    """Projects raw Core RunEvent & delta streams into Level 0/1 PresentationEvents.

    Design guarantees:
    - Deterministic, zero-LLM projection.
    - Never emits raw tool arguments, stdout/stderr, exit codes, CPU/RAM, or token counts.
    - Aggregates consecutive similar operations into truthful phase-level single-line summaries.
    - Never claims task success before tool_completed / run_completed confirms actual status.
    """

    def __init__(self, scope: RuntimeScope, sink: RunEventSink | None = None) -> None:
        self._scope = scope
        self._sink = sink
        self._seq = 0
        self._events: list[PresentationEvent] = []
        self._read_count = 0
        self._write_count = 0
        self._search_count = 0

    @property
    def events(self) -> tuple[PresentationEvent, ...]:
        return tuple(self._events)

    def _emit(self, event_type: PresentationEventType, payload: dict[str, Any]) -> PresentationEvent:
        self._seq += 1
        evt = PresentationEvent(
            event_id=f"evt_{uuid.uuid4().hex[:16]}",
            sequence=self._seq,
            schema_version=SCHEMA_VERSION,
            tenant_id=self._scope.tenant_id,
            conversation_id=self._scope.conversation_id,
            branch_id=self._scope.branch_id,
            run_id=self._scope.run_id,
            event_type=event_type,
            payload=payload,
        )
        self._events.append(evt)
        if self._sink is not None:
            self._sink.emit(evt)
        return evt

    def emit_state(self, status: PlatformRunStatus, *, reason: str | None = None) -> PresentationEvent:
        payload: dict[str, Any] = {"status": status.value}
        if reason:
            payload["reason"] = reason
        return self._emit(PresentationEventType.RUN_STATE_CHANGED, payload)

    def on_delta(self, kind: str, text: str) -> PresentationEvent | None:
        # Never expose private model reasoning tokens on default Level 0 stream.
        if kind != "text" or not text:
            return None
        return self._emit(PresentationEventType.MESSAGE_DELTA, {"text": text})

    def on_event(self, event: RunEvent) -> PresentationEvent | None:
        kind = getattr(event, "type", "") or ""
        if kind in _SUPPRESSED_EVENT_KINDS:
            return None

        tool_name = getattr(event, "name", "") or ""
        if kind == "tool_started":
            if tool_name in _READ_TOOLS:
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": "正在定位并阅读相关文件", "phase": "reading", "active": True},
                )
            if tool_name in _WRITE_TOOLS:
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": "正在更新文件", "phase": "writing", "active": True},
                )
            if tool_name in _SEARCH_TOOLS:
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": "正在检索相关资料", "phase": "searching", "active": True},
                )
            if tool_name == "execute":
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": "正在执行验证与处理命令", "phase": "executing", "active": True},
                )
            if tool_name == "start_task":
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": "正在委派子任务执行", "phase": "subagents", "active": True},
                )
            return self._emit(
                PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                {"summary": "正在处理任务步骤", "phase": "working", "active": True},
            )

        if kind == "tool_completed":
            result = getattr(event, "result", None)
            is_error = bool(getattr(event, "is_error", False))
            failed = is_error or (
                isinstance(result, dict)
                and (
                    result.get("status") == "error"
                    or (isinstance(result.get("exit_code"), int) and result["exit_code"] != 0)
                )
            )
            if failed:
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": "某项操作未成功，正在调整处理方式", "phase": "recovering", "active": True},
                )
            if tool_name in _READ_TOOLS:
                self._read_count += 1
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": f"已阅读 {self._read_count} 个文件或目录", "phase": "reading", "active": False},
                )
            if tool_name in _WRITE_TOOLS:
                self._write_count += 1
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": f"已更新 {self._write_count} 个文件", "phase": "writing", "active": False},
                )
            if tool_name in _SEARCH_TOOLS:
                self._search_count += 1
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": f"已完成 {self._search_count} 次资料检索", "phase": "searching", "active": False},
                )
            if tool_name == "execute":
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": "命令执行完成", "phase": "executing", "active": False},
                )
            return None

        if kind == "subagents_changed":
            result = getattr(event, "result", None) or {}
            count = int(result.get("count", 0)) if isinstance(result, dict) else 0
            if count > 0:
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": f"正在并行处理 {count} 项子任务", "phase": "subagents", "active": True},
                )
            return None

        if kind == "subagent_finished":
            result = getattr(event, "result", None) or {}
            status = result.get("status") if isinstance(result, dict) else None
            summary = "子任务已完成" if status == "completed" else "子任务已结束"
            return self._emit(
                PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                {"summary": summary, "phase": "subagents", "active": False},
            )

        return None

    def on_run_result(self, result: RunResult) -> PresentationEvent:
        platform_status = map_run_result_status(result.status)
        if platform_status is PlatformRunStatus.WAITING_APPROVAL:
            pending_count = len(result.pending_tool_calls or ())
            return self._emit(
                PresentationEventType.APPROVAL_REQUIRED,
                {
                    "status": platform_status.value,
                    "pending_count": pending_count,
                    "summary": f"需要确认 {pending_count} 项待执行操作",
                },
            )
        if platform_status is PlatformRunStatus.WAITING_INPUT:
            return self._emit(
                PresentationEventType.HUMAN_INPUT_REQUIRED,
                {
                    "status": platform_status.value,
                    "summary": "需要补充输入以继续任务",
                },
            )
        return self._emit(
            PresentationEventType.RUN_COMPLETED,
            {
                "status": platform_status.value,
                "output": result.output or "",
                "error": RUN_FAILURE_MESSAGE if platform_status is PlatformRunStatus.FAILED else None,
            },
        )
