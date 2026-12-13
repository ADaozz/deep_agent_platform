"""Deterministic three-layer event projector enforcing Attention Management (Section 15)."""

from __future__ import annotations

import json
import shlex
import uuid
from collections.abc import Mapping, Sequence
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
        "compaction_finished",
        "session_summary_requested",
        "model_metrics",
        "usage",
        "thinking_delta",
        "assistant_delta",
        "tool_output_delta",
        "mcp_discovery",
        "credential_refreshed",
        "capability_discovered",
        "capability_activated",
        "capability_deactivated",
        "capability_revoked",
        "dynamic_tool_registered",
    }
)

# Internal runtime discovery tools whose lifecycle must never surface in default chat UI.
_SUPPRESSED_TOOL_NAMES = frozenset({"discover_tools"})

_READ_TOOLS = frozenset({"read_file", "read", "ls", "glob", "grep"})
_WRITE_TOOLS = frozenset({"write_file", "write", "edit_file", "edit"})
_KNOWLEDGE_SEARCH_TOOLS = frozenset({"knowledge_search", "search_knowledge"})
_MEMORY_SEARCH_TOOLS = frozenset({"search_memory"})
_SEARCH_TOOLS = frozenset({"web_search", "web_fetch"}) | _KNOWLEDGE_SEARCH_TOOLS | _MEMORY_SEARCH_TOOLS


def _knowledge_evidence_count(result: Any, content: Any = None) -> int | None:
    """Extract only the integer evidence count from search_knowledge output, never raw text."""
    for candidate in (result, content):
        if isinstance(candidate, Mapping):
            evidence = candidate.get("evidence")
            if isinstance(evidence, list):
                return len(evidence)
        elif isinstance(candidate, str) and candidate.startswith("{"):
            try:
                parsed = json.loads(candidate)
            except (TypeError, ValueError):
                continue
            if isinstance(parsed, Mapping) and isinstance(parsed.get("evidence"), list):
                return len(parsed["evidence"])
    return None


def approval_summary(call: Mapping[str, Any]) -> str:
    """Describe only recognized actions. Never treat a label as an authorization decision."""
    name = call.get("name")
    if name in _READ_TOOLS:
        return "读取工作区文件"
    if name in _WRITE_TOOLS or name == "apply_patch":
        return "修改工作区文件"
    if name in _MEMORY_SEARCH_TOOLS:
        return "检索历史记忆与归档"
    if name in _SEARCH_TOOLS:
        return "检索相关资料"
    if name == "delete_file":
        return "删除工作区文件"
    if name == "start_task":
        return "委派子任务"
    if isinstance(name, str) and name.startswith("mcp__"):
        parts = name.split("__", 2)
        if len(parts) == 3 and parts[1]:
            return f"调用外部连接器 {parts[1]}"
        return "调用外部服务"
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


_DESTRUCTIVE_CMD_WORDS = frozenset({"rm", "rmdir", "dd", "mkfs", "chmod", "chown", "kill", "pkill", "curl", "wget", "ssh", "scp"})


def approval_risk_level(call: Mapping[str, Any]) -> str:
    """Server-trusted approval risk classification ('standard' | 'high'). Frontend MUST NOT relax this."""
    name = str(call.get("name") or "")
    if name.startswith("mcp__") or name in {"delete_file", "delete", "ssh_upload", "ssh_download", "mcp_add", "mcp_remove"}:
        return "high"
    if name == "execute":
        args = call.get("args")
        command = args.get("command") if isinstance(args, Mapping) else None
        if not isinstance(command, str) or any(c in command for c in "\r\n$`|;&><"):
            return "high"
        try:
            words = shlex.split(command)
        except ValueError:
            return "high"
        if not words or any(w in _DESTRUCTIVE_CMD_WORDS for w in words):
            return "high"
        return "standard"
    if name in _READ_TOOLS or name in _WRITE_TOOLS or name in _SEARCH_TOOLS or name == "apply_patch":
        return "standard"
    # Fail closed: unknown tools default to high risk.
    return "high"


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
        self._assistant_cursor = ""
        self._reasoning_cursor = ""
        self._thinking_round = 0
        self._thinking_active = False
        self._reuse_thinking_round = False
        self._has_emitted_assistant_text = False
        self._pending_assistant_reset = False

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

    @staticmethod
    def _diff_cumulative(cursor: str, text: str) -> tuple[str, str, bool]:
        """Convert StreamDeltaCallback cumulative snapshots into incremental deltas."""
        if not text:
            return "", "", bool(cursor)
        if cursor and text.startswith(cursor):
            return text[len(cursor) :], text, False
        if cursor and cursor.startswith(text):
            return "", cursor, False
        return text, text, bool(cursor)

    def _finish_thinking_if_active(self) -> None:
        if not self._thinking_active:
            return
        self._thinking_active = False
        self._emit(
            PresentationEventType.THINKING_DELTA,
            {"text": "", "round": self._thinking_round, "done": True},
        )

    def on_delta(self, kind: str, text: str) -> PresentationEvent | None:
        if kind == "text":
            if not text:
                return None
            self._finish_thinking_if_active()
            self._has_emitted_assistant_text = True
            return self._emit(PresentationEventType.MESSAGE_DELTA, {"text": text})

        if kind == "assistant":
            delta, new_cursor, did_reset = self._diff_cumulative(self._assistant_cursor, text)
            self._assistant_cursor = new_cursor
            if not text:
                if did_reset:
                    self._pending_assistant_reset = False
                    return self._emit(PresentationEventType.MESSAGE_DELTA, {"text": "", "reset": True})
                return None
            if not delta:
                return None
            self._finish_thinking_if_active()
            payload: dict[str, Any] = {"text": delta}
            if did_reset or self._pending_assistant_reset:
                payload["reset"] = True
                self._pending_assistant_reset = False
            self._has_emitted_assistant_text = True
            return self._emit(PresentationEventType.MESSAGE_DELTA, payload)

        if kind in {"reasoning", "thinking"}:
            delta, new_cursor, did_reset = self._diff_cumulative(self._reasoning_cursor, text)
            self._reasoning_cursor = new_cursor
            if not text:
                if did_reset and self._thinking_round > 0:
                    self._thinking_active = False
                    self._reuse_thinking_round = True
                    return self._emit(
                        PresentationEventType.THINKING_DELTA,
                        {"text": "", "round": self._thinking_round, "reset": True},
                    )
                return None
            if not delta:
                return None
            if not self._thinking_active:
                self._thinking_active = True
                if self._reuse_thinking_round and self._thinking_round > 0:
                    self._reuse_thinking_round = False
                else:
                    self._thinking_round += 1
            payload = {"text": delta, "round": self._thinking_round}
            if did_reset:
                payload["reset"] = True
            return self._emit(PresentationEventType.THINKING_DELTA, payload)

        return None

    def on_event(self, event: RunEvent) -> PresentationEvent | None:
        kind = getattr(event, "type", "") or ""
        if kind in _SUPPRESSED_EVENT_KINDS:
            return None

        if kind == "assistant_started":
            self._finish_thinking_if_active()
            self._reuse_thinking_round = False
            if self._has_emitted_assistant_text:
                self._pending_assistant_reset = True
            self._assistant_cursor = ""
            self._reasoning_cursor = ""
            return None

        if kind == "assistant_completed":
            self._finish_thinking_if_active()
            self._reuse_thinking_round = False
            self._assistant_cursor = ""
            self._reasoning_cursor = ""
            return None

        tool_name = getattr(event, "name", "") or ""
        if tool_name in _SUPPRESSED_TOOL_NAMES:
            return None
        if kind == "tool_started":
            self._finish_thinking_if_active()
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
            if tool_name in _MEMORY_SEARCH_TOOLS:
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": "正在检索历史记忆与归档", "phase": "searching", "active": True},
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
            if tool_name.startswith("mcp__"):
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": "正在调用外部服务", "phase": "connector", "active": True},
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
            if tool_name in _MEMORY_SEARCH_TOOLS:
                self._search_count += 1
                evidence_count = _knowledge_evidence_count(result, getattr(event, "content", None))
                if evidence_count is not None and evidence_count > 0:
                    summary = f"已召回 {evidence_count} 条相关记忆"
                elif evidence_count == 0:
                    summary = "未检索到相关历史记忆"
                else:
                    summary = "已完成历史记忆检索"
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": summary, "phase": "searching", "active": False},
                )
            if tool_name in _KNOWLEDGE_SEARCH_TOOLS:
                self._search_count += 1
                evidence_count = _knowledge_evidence_count(result, getattr(event, "content", None))
                if evidence_count is not None and evidence_count > 0:
                    summary = f"已找到 {evidence_count} 条相关依据"
                elif evidence_count == 0:
                    summary = "未检索到相关依据"
                else:
                    summary = f"已完成 {self._search_count} 次资料检索"
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": summary, "phase": "searching", "active": False},
                )
            if tool_name in _MEMORY_SEARCH_TOOLS:
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": "正在检索历史记忆与归档", "phase": "searching", "active": True},
                )
            if tool_name in _SEARCH_TOOLS:
                self._search_count += 1
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": f"已完成 {self._search_count} 次资料检索", "phase": "searching", "active": False},
                )
            if tool_name.startswith("mcp__"):
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {"summary": "已获取外部服务响应", "phase": "connector", "active": False},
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
        self._finish_thinking_if_active()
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


def project_run_trace(
    events: Sequence[PresentationEvent],
    *,
    is_active: bool = False,
) -> list[dict[str, Any]]:
    """Build chronological Level-1 trace items (steps + collapsible thinking rounds) from PresentationEvents."""
    items: list[dict[str, Any]] = []
    thinking_by_round: dict[int, dict[str, Any]] = {}

    for evt in events:
        if evt.event_type is PresentationEventType.THINKING_DELTA:
            round_num = int(evt.payload.get("round") or 1)
            text = str(evt.payload.get("text") or "")
            did_reset = bool(evt.payload.get("reset", False))
            done = bool(evt.payload.get("done", False))
            entry = thinking_by_round.get(round_num)
            if entry is None:
                if not text and not did_reset:
                    continue
                entry = {
                    "kind": "thinking",
                    "round": round_num,
                    "sequence": evt.sequence,
                    "text": "",
                    "active": True,
                }
                thinking_by_round[round_num] = entry
                items.append(entry)
            if did_reset:
                entry["text"] = ""
            if text:
                entry["text"] += text
                entry["active"] = True
            if done:
                entry["active"] = False
            continue

        if evt.event_type is PresentationEventType.ACTIVITY_SUMMARY_UPDATED:
            summary = str(evt.payload.get("summary") or "").strip()
            if not summary:
                continue
            phase = str(evt.payload.get("phase") or "")
            step_active = bool(evt.payload.get("active", False))
            if not step_active:
                replaced = False
                for prev in reversed(items):
                    if prev["kind"] == "step" and prev["phase"] == phase and prev["active"]:
                        prev["summary"] = summary
                        prev["active"] = False
                        replaced = True
                        break
                if replaced:
                    continue
            if items and items[-1]["kind"] == "step" and items[-1]["summary"] == summary:
                items[-1]["active"] = step_active
                continue
            items.append(
                {
                    "kind": "step",
                    "sequence": evt.sequence,
                    "summary": summary,
                    "phase": phase,
                    "active": step_active,
                }
            )

    filtered: list[dict[str, Any]] = []
    for item in items:
        if item["kind"] == "thinking" and not str(item["text"]).strip():
            continue
        if not is_active:
            item["active"] = False
        filtered.append(item)
    return filtered
