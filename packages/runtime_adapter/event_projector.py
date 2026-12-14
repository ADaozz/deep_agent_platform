"""Deterministic three-layer event projector enforcing Attention Management (Section 15)."""

from __future__ import annotations

import difflib
import json
import re
import shlex
import time
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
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

# Internal runtime tools whose lifecycle must never surface in default chat UI.
_SUPPRESSED_TOOL_NAMES = frozenset({"discover_tools", "compact_conversation"})

_FILE_READ_TOOLS = frozenset({"read_file", "read"})
_DIR_READ_TOOLS = frozenset({"ls"})
_FIND_TOOLS = frozenset({"glob", "grep"})
_VIDEO_READ_TOOLS = frozenset({"read_video"})
_READ_TOOLS = _FILE_READ_TOOLS | _DIR_READ_TOOLS | _FIND_TOOLS | _VIDEO_READ_TOOLS
_WRITE_TOOLS = frozenset({"write_file", "write", "edit_file", "edit", "apply_patch"})
_DELETE_TOOLS = frozenset({"delete", "delete_file"})
_KNOWLEDGE_SEARCH_TOOLS = frozenset({"knowledge_search", "search_knowledge"})
_WEB_SEARCH_TOOLS = frozenset({"web_search", "web_fetch"})
_MEMORY_SEARCH_TOOLS = frozenset({"search_memory"})
_SEARCH_TOOLS = _WEB_SEARCH_TOOLS | _KNOWLEDGE_SEARCH_TOOLS | _MEMORY_SEARCH_TOOLS
_BRANCH_TOOLS = frozenset(
    {"inspect_branches", "synthesize_branches", "prepare_branch_file_merge", "apply_branch_files"}
)
_SUBAGENT_TOOLS = frozenset({"start_task", "read_task", "cancel_task"})
_SSH_TOOLS = frozenset({"ssh_upload", "ssh_download"})
_HUMAN_INPUT_TOOLS = frozenset({"request_human_input"})
_WORKFLOW_TOOLS = frozenset(
    {
        "discover_workflows",
        "create_workflow_draft",
        "inspect_workflow",
        "patch_workflow",
        "validate_workflow",
        "test_workflow",
        "publish_workflow",
        "run_workflow",
        "get_workflow_run",
        "cancel_workflow_run",
        "manage_workflow_schedule",
        "extract_workflow_from_conversation",
    }
)
_SKILL_BUILDER_TOOLS = frozenset(
    {
        "extract_skill_from_conversation",
        "validate_and_test_skill",
        "publish_built_skill",
    }
)
_GROUP_COLLAB_TOOLS = frozenset(
    {
        "list_group_agents",
        "delegate_to_group_agent",
        "post_proactive_group_update",
    }
)
_CORE_MCP_MGMT_TOOLS = frozenset({"mcp_list", "mcp_add", "mcp_remove"})


_MAX_DIFF_LINES_PER_FILE = 120
_MAX_DIFF_LINE_CHARS = 200
_MAX_COMMAND_ENTRIES = 20


def _build_numbered_diff_lines(
    old_text: str,
    new_text: str,
    *,
    start_line: int = 1,
    context_lines: int = 2,
    max_lines: int = _MAX_DIFF_LINES_PER_FILE,
) -> list[dict[str, Any]]:
    """Build bounded line-numbered unified diff rows reusing Core's 1-based start_line."""
    old_lines = old_text.splitlines() if old_text else []
    new_lines = new_text.splitlines() if new_text else []
    base = max(1, int(start_line or 1))
    rows: list[dict[str, Any]] = []
    if not old_lines and new_lines:
        for idx, line in enumerate(new_lines[:max_lines]):
            rows.append({"type": "add", "old_line": None, "new_line": base + idx, "text": line[:_MAX_DIFF_LINE_CHARS]})
        return rows
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines)
    for group in matcher.get_grouped_opcodes(context_lines):
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for k in range(i2 - i1):
                    rows.append(
                        {
                            "type": "context",
                            "old_line": base + i1 + k,
                            "new_line": base + j1 + k,
                            "text": old_lines[i1 + k][:_MAX_DIFF_LINE_CHARS],
                        }
                    )
            elif tag in {"replace", "delete"}:
                for k in range(i1, i2):
                    rows.append(
                        {
                            "type": "del",
                            "old_line": base + k,
                            "new_line": None,
                            "text": old_lines[k][:_MAX_DIFF_LINE_CHARS],
                        }
                    )
                if tag == "replace":
                    for k in range(j1, j2):
                        rows.append(
                            {
                                "type": "add",
                                "old_line": None,
                                "new_line": base + k,
                                "text": new_lines[k][:_MAX_DIFF_LINE_CHARS],
                            }
                        )
            elif tag == "insert":
                for k in range(j1, j2):
                    rows.append(
                        {
                            "type": "add",
                            "old_line": None,
                            "new_line": base + k,
                            "text": new_lines[k][:_MAX_DIFF_LINE_CHARS],
                        }
                    )
            if len(rows) >= max_lines:
                return rows[:max_lines]
    return rows[:max_lines]


def _merge_file_diffs(
    existing: Sequence[Mapping[str, Any]],
    incoming: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    by_name: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for item in (*existing, *incoming):
        fn = str(item.get("filename") or "").strip()
        if not fn:
            continue
        if fn not in by_name:
            by_name[fn] = {"filename": fn, "added": 0, "removed": 0, "lines": []}
            order.append(fn)
        entry = by_name[fn]
        entry["added"] += max(0, int(item.get("added") or 0))
        entry["removed"] += max(0, int(item.get("removed") or 0))
        raw_lines = item.get("lines")
        if isinstance(raw_lines, list) and raw_lines:
            remaining = _MAX_DIFF_LINES_PER_FILE - len(entry["lines"])
            if remaining > 0:
                entry["lines"].extend(dict(r) for r in raw_lines[:remaining] if isinstance(r, Mapping))
    out: list[dict[str, Any]] = []
    for fn in order:
        entry = by_name[fn]
        record: dict[str, Any] = {"filename": fn, "added": entry["added"], "removed": entry["removed"]}
        if entry["lines"]:
            record["lines"] = entry["lines"]
        out.append(record)
    return out


def _is_empty_write_stdin(args: Mapping[str, Any] | None) -> bool:
    if not isinstance(args, Mapping):
        return False
    action = str(args.get("action") or "write")
    chars = str(args.get("chars") or "")
    return action == "write" and chars == ""


def _short_filename(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip().replace("\\", "/")
    if not cleaned:
        return ""
    name = Path(cleaned).name.strip()
    return name[:120] if name and name not in {".", ".."} else ""


def _compute_line_diff(old_text: str, new_text: str) -> tuple[int, int]:
    old_lines = old_text.splitlines() if old_text else []
    new_lines = new_text.splitlines() if new_text else []
    added = 0
    removed = 0
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "insert":
            added += j2 - j1
        elif tag == "delete":
            removed += i2 - i1
        elif tag == "replace":
            removed += i2 - i1
            added += j2 - j1
    return added, removed


_HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def _extract_patch_diffs(patch_text: str) -> list[dict[str, Any]]:
    by_file: dict[str, dict[str, Any]] = {}
    current_file: str | None = None
    old_ln = 1
    new_ln = 1
    for line in patch_text.splitlines():
        if line.startswith(("*** Update File:", "*** Add File:", "*** Delete File:")):
            current_file = _short_filename(line.split(":", 1)[1])
            if current_file:
                by_file.setdefault(current_file, {"added": 0, "removed": 0, "lines": []})
                old_ln, new_ln = 1, 1
            continue
        if line.startswith("+++ "):
            cand = line[4:].strip().removeprefix("b/")
            if cand != "/dev/null":
                current_file = _short_filename(cand)
                if current_file:
                    by_file.setdefault(current_file, {"added": 0, "removed": 0, "lines": []})
                    old_ln, new_ln = 1, 1
            continue
        hunk_match = _HUNK_HEADER_RE.match(line)
        if hunk_match:
            old_ln = int(hunk_match.group(1))
            new_ln = int(hunk_match.group(2))
            continue
        if line.startswith(("--- ", "@@", "*** ")):
            continue
        if current_file is None:
            continue
        bucket = by_file[current_file]
        if line.startswith("+"):
            bucket["added"] += 1
            if len(bucket["lines"]) < _MAX_DIFF_LINES_PER_FILE:
                bucket["lines"].append({"type": "add", "old_line": None, "new_line": new_ln, "text": line[1:][:_MAX_DIFF_LINE_CHARS]})
            new_ln += 1
        elif line.startswith("-"):
            bucket["removed"] += 1
            if len(bucket["lines"]) < _MAX_DIFF_LINES_PER_FILE:
                bucket["lines"].append({"type": "del", "old_line": old_ln, "new_line": None, "text": line[1:][:_MAX_DIFF_LINE_CHARS]})
            old_ln += 1
        elif line.startswith(" "):
            if len(bucket["lines"]) < _MAX_DIFF_LINES_PER_FILE:
                bucket["lines"].append({"type": "context", "old_line": old_ln, "new_line": new_ln, "text": line[1:][:_MAX_DIFF_LINE_CHARS]})
            old_ln += 1
            new_ln += 1
    out: list[dict[str, Any]] = []
    for fn, bucket in by_file.items():
        rec: dict[str, Any] = {"filename": fn, "added": bucket["added"], "removed": bucket["removed"]}
        if bucket["lines"]:
            rec["lines"] = bucket["lines"]
        out.append(rec)
    return out


def _extract_edit_file_diffs(
    tool_name: str,
    args: Mapping[str, Any] | None,
    *,
    start_lines: Sequence[int] | None = None,
) -> list[dict[str, Any]]:
    if not isinstance(args, Mapping):
        return []
    if tool_name == "apply_patch":
        patch_raw = args.get("patch") or args.get("input") or args.get("diff") or ""
        if isinstance(patch_raw, str) and patch_raw.strip():
            return _extract_patch_diffs(patch_raw)
        return []
    filename = _short_filename(args.get("file_path") or args.get("path") or args.get("filename") or args.get("file"))
    if not filename:
        return []
    if tool_name in {"write_file", "write"}:
        content = args.get("content")
        text_content = content if isinstance(content, str) else ""
        added = len(text_content.splitlines()) if text_content else 0
        lines = _build_numbered_diff_lines("", text_content, start_line=1) if text_content else []
        rec: dict[str, Any] = {"filename": filename, "added": added, "removed": 0}
        if lines:
            rec["lines"] = lines
        return [rec]
    # edit_file / edit
    total_added = 0
    total_removed = 0
    all_lines: list[dict[str, Any]] = []
    ops = args.get("edits") or args.get("ops")
    starts = list(start_lines or ())
    if isinstance(ops, list) and ops:
        for idx, op in enumerate(ops):
            if isinstance(op, Mapping):
                old_s = str(op.get("old_string") or op.get("target") or "")
                new_s = str(op.get("new_string") or op.get("replacement") or "")
                a, r = _compute_line_diff(old_s, new_s)
                total_added += a
                total_removed += r
                base_ln = starts[idx] if idx < len(starts) else 1
                remaining = _MAX_DIFF_LINES_PER_FILE - len(all_lines)
                if remaining > 0 and (old_s or new_s):
                    all_lines.extend(_build_numbered_diff_lines(old_s, new_s, start_line=base_ln, max_lines=remaining))
    else:
        old_s = str(args.get("old_string") or args.get("target") or "")
        new_s = str(args.get("new_string") or args.get("replacement") or "")
        if old_s or new_s:
            total_added, total_removed = _compute_line_diff(old_s, new_s)
            base_ln = starts[0] if starts else 1
            all_lines = _build_numbered_diff_lines(old_s, new_s, start_line=base_ln)
    rec = {"filename": filename, "added": total_added, "removed": total_removed}
    if all_lines:
        rec["lines"] = all_lines
    return [rec]


def _format_edit_summary(file_diffs: Sequence[Mapping[str, Any]], *, active: bool) -> str:
    names = [str(d.get("filename") or "").strip() for d in file_diffs if d.get("filename")]
    if not names:
        return "正在编辑文件" if active else "已编辑文件"
    joined = ", ".join(names[:4]) + (f" 等 {len(names)} 个文件" if len(names) > 4 else "")
    return f"正在编辑 {joined}" if active else joined


def _parse_json_candidate(candidate: Any) -> Any:
    if isinstance(candidate, (Mapping, list)):
        return candidate
    if isinstance(candidate, str):
        stripped = candidate.strip()
        if stripped.startswith(("{", "[")):
            try:
                return json.loads(stripped)
            except (TypeError, ValueError):
                return None
    return None


def _extract_file_search_sources(*candidates: Any) -> list[dict[str, Any]]:
    """Extract sanitized file source references from knowledge search output (never raw scores/logs)."""
    sources: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for candidate in candidates:
        parsed = _parse_json_candidate(candidate)
        if not isinstance(parsed, Mapping):
            continue
        evidence = parsed.get("evidence")
        if not isinstance(evidence, list):
            continue
        for idx, item in enumerate(evidence):
            if not isinstance(item, Mapping):
                continue
            file_id = str(item.get("file_id") or "").strip()
            filename = str(item.get("filename") or item.get("title") or "").strip()
            if not filename and not file_id:
                continue
            location = str(item.get("location") or "").strip()
            dedup_key = (file_id or filename, location)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            snippet_raw = str(item.get("text") or item.get("snippet") or "").strip()
            sources.append(
                {
                    "id": f"file:{file_id or filename}:{location or idx}",
                    "kind": "file",
                    "title": filename or file_id,
                    "file_id": file_id or None,
                    "version_id": str(item.get("version_id") or "").strip() or None,
                    "location": location or None,
                    "snippet": snippet_raw[:160] if snippet_raw else None,
                }
            )
            if len(sources) >= 20:
                break
        if sources:
            break
    return sources


def _extract_web_search_sources(*candidates: Any) -> list[dict[str, Any]]:
    """Extract sanitized web source references from web_search/web_fetch output."""
    sources: list[dict[str, Any]] = []
    seen: set[str] = set()
    for candidate in candidates:
        parsed = _parse_json_candidate(candidate)
        items: list[Any] = []
        if isinstance(parsed, Mapping):
            for key in ("results", "sources", "items", "data"):
                val = parsed.get(key)
                if isinstance(val, list):
                    items = val
                    break
            if not items and parsed.get("url"):
                items = [parsed]
        elif isinstance(parsed, list):
            items = parsed
        for item in items:
            if not isinstance(item, Mapping):
                continue
            url = str(item.get("url") or item.get("link") or "").strip()
            if not url or not url.startswith(("http://", "https://")) or url in seen:
                continue
            seen.add(url)
            title = str(item.get("title") or url).strip()
            snippet = str(item.get("snippet") or item.get("description") or item.get("summary") or "").strip()
            raw_icon = str(item.get("site_icon") or item.get("favicon") or "").strip()
            favicon = raw_icon if raw_icon.startswith(("http://", "https://")) else None
            entry: dict[str, Any] = {
                "id": f"web:{url}",
                "kind": "web",
                "title": title[:140],
                "url": url,
                "snippet": snippet[:160] if snippet else None,
            }
            if favicon:
                entry["favicon"] = favicon
            sources.append(entry)
            if len(sources) >= 20:
                break
        if sources:
            break
    return sources


def _merge_search_sources(
    existing: Sequence[Mapping[str, Any]],
    incoming: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in (*existing, *incoming):
        sid = str(item.get("id") or "")
        if not sid or sid in seen:
            continue
        seen.add(sid)
        merged.append(dict(item))
        if len(merged) >= 20:
            break
    return merged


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
    if name in _VIDEO_READ_TOOLS:
        args = call.get("args")
        src = str(args.get("source") or args.get("file_path") or "").strip().lower() if isinstance(args, Mapping) else ""
        return "读取网页视频流" if src.startswith(("http://", "https://")) else "读取视频文件"
    if name in _DIR_READ_TOOLS:
        return "查看工作区目录"
    if name in _FIND_TOOLS:
        return "查找工作区文件" if name == "glob" else "检索工作区文件内容"
    if name in _READ_TOOLS:
        return "读取工作区文件"
    if name in _WRITE_TOOLS or name == "apply_patch":
        return "修改工作区文件"
    if name in _MEMORY_SEARCH_TOOLS:
        return "检索历史记忆与归档"
    if name == "web_search":
        return "搜索网页资料"
    if name == "web_fetch":
        return "读取网页内容"
    if name in _SEARCH_TOOLS:
        return "检索相关资料"
    if name in _DELETE_TOOLS:
        return "删除工作区文件"
    if name == "inspect_branches":
        return "查看分支结论与文件"
    if name == "synthesize_branches":
        return "综合多分支结论"
    if name == "prepare_branch_file_merge":
        return "检查分支文件差异与冲突"
    if name == "apply_branch_files":
        return "合并分支文件修改"
    if name in _WORKFLOW_TOOLS:
        wf_labels = {
            "discover_workflows": "查看已有工作流",
            "create_workflow_draft": "创建工作流草稿",
            "inspect_workflow": "查看工作流结构",
            "patch_workflow": "更新工作流草稿",
            "validate_workflow": "校验工作流配置",
            "test_workflow": "试运行工作流",
            "publish_workflow": "发布工作流版本",
            "run_workflow": "运行工作流",
            "get_workflow_run": "查看工作流执行进度",
            "cancel_workflow_run": "取消工作流运行",
            "manage_workflow_schedule": "配置定时自动化",
            "extract_workflow_from_conversation": "从对话提炼工作流",
        }
        return wf_labels.get(name, "操作工作流")
    if name in _SKILL_BUILDER_TOOLS:
        sb_labels = {
            "extract_skill_from_conversation": "提炼对话经验为技能草稿",
            "validate_and_test_skill": "在沙箱中验证技能草稿",
            "publish_built_skill": "发布新技能版本",
        }
        return sb_labels.get(name, "构建可复用技能")
    if name in _GROUP_COLLAB_TOOLS:
        grp_labels = {
            "list_group_agents": "查看群组协作 Agent",
            "delegate_to_group_agent": "委派任务给群组协作 Agent",
            "post_proactive_group_update": "发送群组进展汇报",
        }
        return grp_labels.get(name, "群组协作处理")
    if name == "start_task":
        return "委派子任务"
    if name == "read_task":
        return "查看子任务进展"
    if name == "cancel_task":
        return "取消子任务"
    if name == "request_human_input":
        return "请求补充输入"
    if name == "write_stdin":
        return "向终端进程发送输入"
    if name == "ssh_upload":
        return "上传文件到远程主机"
    if name == "ssh_download":
        return "从远程主机下载文件"
    if name == "mcp_list":
        return "查看外部连接器列表"
    if name == "mcp_add":
        return "添加外部连接器"
    if name == "mcp_remove":
        return "移除外部连接器"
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
        else:
            return "运行 Python 脚本"
    if words[:1] == ["pytest"]:
        return "运行 Python 测试"
    if words[:1] == ["rm"]:
        return "删除工作区文件或目录"
    if words[:1] in (["ls"], ["dir"], ["find"], ["tree"]):
        return "查看工作区目录内容"
    if words[:2] in (["git", "status"], ["git", "diff"], ["git", "log"]):
        return "检查代码仓库状态"
    if words[:2] in (["npm", "ci"], ["npm", "install"], ["pip", "install"], ["uv", "sync"]):
        return "安装项目依赖"
    if words[:3] == ["npm", "run", "build"]:
        return "构建项目"
    if words[:2] == ["npm", "test"]:
        return "运行项目测试"
    if words[:1] in (["node"], ["npx"], ["tsx"]):
        return "运行 Node.js 命令"
    if words[:1] in (["ffmpeg"], ["ffprobe"]):
        return "处理音视频流"
    return fallback


_DESTRUCTIVE_CMD_WORDS = frozenset({"rm", "rmdir", "dd", "mkfs", "chmod", "chown", "kill", "pkill", "curl", "wget", "ssh", "scp"})


def approval_risk_level(call: Mapping[str, Any]) -> str:
    """Server-trusted approval risk classification ('standard' | 'high'). Frontend MUST NOT relax this."""
    name = str(call.get("name") or "")
    if name.startswith("mcp__") or name in {"delete_file", "delete", "ssh_upload", "ssh_download", "mcp_add", "mcp_remove", "apply_branch_files"}:
        return "high"
    if name == "write_stdin":
        args = call.get("args")
        return "standard" if _is_empty_write_stdin(args if isinstance(args, Mapping) else None) else "high"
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
    if (
        name in _READ_TOOLS
        or name in _WRITE_TOOLS
        or name in _SEARCH_TOOLS
        or name in _SUBAGENT_TOOLS
        or name in _HUMAN_INPUT_TOOLS
        or name in {"apply_patch", "inspect_branches", "synthesize_branches", "prepare_branch_file_merge", "mcp_list"}
    ):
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
        self._active_search_id: dict[str, str] = {}
        self._active_search_sources: dict[str, list[dict[str, Any]]] = {}
        self._active_search_tools: dict[str, set[str]] = {}
        self._active_search_started_mono: dict[str, float] = {}
        self._last_search_kind: str | None = None
        self._active_group: dict[str, Any] | None = None
        self._tool_starts: dict[str, dict[str, Any]] = {}
        self._suppressed_call_ids: set[str] = set()
        self._usage_input = 0
        self._usage_output = 0
        self._usage_reasoning = 0
        self._turn_saw_metrics = False
        self._started_mono = time.monotonic()
        self._assistant_cursor = ""
        self._reasoning_cursor = ""
        self._thinking_round = 0
        self._thinking_active = False
        self._thinking_started_mono: dict[int, float] = {}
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
        started = self._thinking_started_mono.pop(self._thinking_round, None)
        payload: dict[str, Any] = {"text": "", "round": self._thinking_round, "done": True}
        if started is not None:
            payload["duration_ms"] = max(0, int((time.monotonic() - started) * 1000))
        self._emit(PresentationEventType.THINKING_DELTA, payload)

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
                self._active_group = None
                self._last_search_kind = None
                if self._reuse_thinking_round and self._thinking_round > 0:
                    self._reuse_thinking_round = False
                else:
                    self._thinking_round += 1
                self._thinking_started_mono.setdefault(self._thinking_round, time.monotonic())
            payload = {"text": delta, "round": self._thinking_round}
            if did_reset:
                payload["reset"] = True
            return self._emit(PresentationEventType.THINKING_DELTA, payload)

        return None

    def _record_usage(self, data: Mapping[str, Any] | None, *, from_metrics: bool) -> None:
        if not isinstance(data, Mapping):
            return
        if not from_metrics and self._turn_saw_metrics:
            return
        if from_metrics:
            self._turn_saw_metrics = True
        inp = data.get("input_tokens")
        out = data.get("output_tokens")
        reas = data.get("reasoning_tokens")
        if isinstance(inp, int) and inp > 0:
            self._usage_input += inp
        if isinstance(out, int) and out > 0:
            self._usage_output += out
        if isinstance(reas, int) and reas > 0:
            self._usage_reasoning += reas

    @staticmethod
    def _classify_tool_start(
        tool_name: str,
        args: Mapping[str, Any],
    ) -> tuple[str, str, str, dict[str, Any]]:
        if tool_name in _FILE_READ_TOOLS:
            fname = _short_filename(args.get("file_path") or args.get("path"))
            return "reading_file", "reading", fname, {"desc": "读取工作区文件"}
        if tool_name in _DIR_READ_TOOLS:
            dname = _short_filename(args.get("path") or args.get("file_path"))
            return "reading_dir", "browsing", dname, {"desc": "查看工作区目录"}
        if tool_name in _FIND_TOOLS:
            desc = "查找工作区文件" if tool_name == "glob" else "检索工作区文件内容"
            return f"reading_find:{tool_name}", "browsing", "", {"desc": desc}
        if tool_name in _VIDEO_READ_TOOLS:
            raw_src = str(args.get("source") or args.get("file_path") or args.get("path") or "").strip()
            is_web = raw_src.lower().startswith(("http://", "https://"))
            fname = "" if is_web else _short_filename(raw_src)
            return "video", "video", fname, {"is_web": is_web, "desc": "读取网页视频流" if is_web else "读取视频文件"}
        if tool_name in _WRITE_TOOLS:
            file_diffs = _extract_edit_file_diffs(tool_name, args)
            return "writing", "writing", "", {"file_diffs": file_diffs, "desc": "修改工作区文件"}
        if tool_name in _DELETE_TOOLS:
            fname = _short_filename(args.get("file_path") or args.get("path"))
            return "deleting", "deleting", fname, {"desc": "删除工作区文件"}
        if tool_name in _MEMORY_SEARCH_TOOLS:
            return "memory", "memory", "", {"desc": "检索历史记忆与归档"}
        if tool_name in {"execute", "write_stdin"}:
            cmd_label = approval_summary({"name": tool_name, "args": args})
            return "executing", "executing", "", {"desc": cmd_label, "command_label": cmd_label}
        if tool_name in _BRANCH_TOOLS:
            desc = approval_summary({"name": tool_name, "args": args})
            return "branch", "branch", "", {"desc": desc}
        if tool_name in _WORKFLOW_TOOLS:
            desc = approval_summary({"name": tool_name, "args": args})
            return "workflow", "workflow", "", {"desc": desc}
        if tool_name in _SKILL_BUILDER_TOOLS:
            desc = approval_summary({"name": tool_name, "args": args})
            return "skill_builder", "skill_builder", "", {"desc": desc}
        if tool_name in _GROUP_COLLAB_TOOLS:
            desc = approval_summary({"name": tool_name, "args": args})
            return "group", "group", "", {"desc": desc}
        if tool_name in _SUBAGENT_TOOLS:
            desc = approval_summary({"name": tool_name, "args": args})
            return "subagents", "subagents", "", {"desc": desc}
        if tool_name in _HUMAN_INPUT_TOOLS:
            return "input", "input", "", {"desc": "请求补充信息"}
        if tool_name in _SSH_TOOLS:
            desc = approval_summary({"name": tool_name, "args": args})
            return "transfer", "executing", "", {"desc": desc}
        if tool_name.startswith("mcp__") or tool_name in _CORE_MCP_MGMT_TOOLS:
            slug = tool_name.split("__", 2)[1] if tool_name.startswith("mcp__") and len(tool_name.split("__", 2)) == 3 else "mgmt"
            desc = approval_summary({"name": tool_name, "args": args})
            return f"connector:{slug}", "connector", "", {"desc": desc, "connector_slug": slug}
        desc = approval_summary({"name": tool_name, "args": args})
        return f"working:{tool_name}", "working", "", {"desc": desc}

    @staticmethod
    def _build_group_payload(group: Mapping[str, Any], *, active: bool) -> dict[str, Any]:
        gkey = str(group["group_key"])
        phase = str(group["phase"])
        count = max(1, int(group["total_count"]))
        targets: list[str] = list(group["targets"])
        desc = str(group.get("last_desc") or "处理任务步骤")

        if gkey == "reading_file":
            if count == 1 and targets:
                summary = f"正在阅读 {targets[0]}" if active else f"已阅读 {targets[0]}"
            else:
                summary = f"正在阅读 {count} 个文件" if active else f"已阅读 {count} 个文件"
        elif gkey == "reading_dir":
            if count == 1:
                suffix = f" {targets[0]}" if targets else ""
                summary = f"正在查看目录{suffix}" if active else f"已查看目录{suffix}"
            else:
                summary = f"正在查看 {count} 个目录" if active else f"已查看 {count} 个目录"
        elif gkey.startswith("reading_find:"):
            if count == 1:
                summary = f"正在{desc}" if active else f"已完成{desc}"
            else:
                summary = f"正在执行 {count} 次文件检索" if active else f"已完成 {count} 次文件检索"
        elif gkey == "video":
            if count == 1:
                if group.get("is_web_video"):
                    summary = "正在读取网页视频" if active else "已读取网页视频"
                elif targets:
                    summary = f"正在读取视频 {targets[0]}" if active else f"已读取视频 {targets[0]}"
                else:
                    summary = "正在读取视频流" if active else "已读取视频流"
            else:
                summary = f"正在读取 {count} 个视频" if active else f"已读取 {count} 个视频"
        elif gkey == "executing":
            unit = "command" if count == 1 else "commands"
            summary = f"Running {count} {unit}" if active else f"Ran {count} {unit}"
        elif gkey == "writing":
            file_diffs = list(group.get("file_diffs") or [])
            if file_diffs:
                summary = _format_edit_summary(file_diffs, active=active)
            else:
                summary = f"正在编辑 {count} 个文件" if active else f"已更新 {count} 个文件"
            payload: dict[str, Any] = {
                "step_id": group["step_id"],
                "summary": summary,
                "phase": phase,
                "active": active,
            }
            if file_diffs:
                payload["file_diffs"] = file_diffs
            if not active and group.get("started_mono") is not None:
                payload["duration_ms"] = max(0, int((time.monotonic() - float(group["started_mono"])) * 1000))
            return payload
        elif gkey == "deleting":
            if count == 1 and targets:
                summary = f"正在删除 {targets[0]}" if active else f"已删除 {targets[0]}"
            else:
                summary = f"正在删除 {count} 个文件" if active else f"已删除 {count} 个文件"
        elif gkey == "memory":
            if active:
                summary = "正在检索历史记忆与归档"
            elif int(group.get("recalled_count") or 0) > 0:
                summary = f"已召回 {int(group['recalled_count'])} 条相关记忆"
            elif group.get("recalled_known"):
                summary = "未检索到相关历史记忆"
            else:
                summary = "已完成历史记忆检索"
        elif gkey == "branch":
            if count == 1:
                summary = f"正在{desc}" if active else f"已完成{desc}"
            else:
                summary = f"正在执行 {count} 项分支协作操作" if active else f"已完成 {count} 项分支协作操作"
        elif gkey == "subagents":
            if count == 1:
                summary = f"正在{desc}" if active else f"已完成{desc}"
            else:
                summary = f"正在处理 {count} 项子任务操作" if active else f"已完成 {count} 项子任务操作"
        elif gkey == "input":
            summary = "等待补充信息" if active else "已收到补充信息"
        elif gkey == "transfer":
            if count == 1:
                summary = f"正在{desc}" if active else f"已完成{desc}"
            else:
                summary = f"正在传输 {count} 个远程文件" if active else f"已传输 {count} 个远程文件"
        elif gkey.startswith("connector:"):
            if count == 1:
                summary = f"正在{desc}" if active else f"已完成{desc}"
            else:
                summary = f"正在{desc}（{count} 次）" if active else f"已完成{desc}（{count} 次）"
        else:
            if count == 1:
                summary = f"正在{desc}" if active else f"已完成{desc}"
            else:
                summary = f"正在执行 {count} 项操作" if active else f"已完成 {count} 项操作"

        payload = {
            "step_id": group["step_id"],
            "summary": summary,
            "phase": phase,
            "active": active,
        }
        if gkey == "executing" and group.get("commands"):
            payload["commands"] = [dict(c) for c in group["commands"][:_MAX_COMMAND_ENTRIES]]
        if not active and group.get("started_mono") is not None:
            payload["duration_ms"] = max(0, int((time.monotonic() - float(group["started_mono"])) * 1000))
        return payload

    def on_event(self, event: RunEvent) -> PresentationEvent | None:
        kind = getattr(event, "type", "") or ""
        if kind == "model_metrics":
            self._record_usage(getattr(event, "result", None), from_metrics=True)
            return None
        if kind == "usage":
            self._record_usage(getattr(event, "result", None), from_metrics=False)
            return None
        if kind in _SUPPRESSED_EVENT_KINDS:
            return None

        if kind == "assistant_started":
            self._finish_thinking_if_active()
            self._reuse_thinking_round = False
            self._turn_saw_metrics = False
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
            raw_tcid = str(getattr(event, "tool_call_id", "") or "").strip()
            call_key = raw_tcid or f"call_{self._seq + 1}_{uuid.uuid4().hex[:6]}"
            raw_args = getattr(event, "arguments", None)
            args = raw_args if isinstance(raw_args, Mapping) else {}

            # Silence empty terminal output polls (write_stdin with blank chars).
            if tool_name == "write_stdin" and _is_empty_write_stdin(args):
                if raw_tcid:
                    self._suppressed_call_ids.add(raw_tcid)
                return None

            if tool_name in _KNOWLEDGE_SEARCH_TOOLS or tool_name in _WEB_SEARCH_TOOLS:
                self._active_group = None
                search_kind = "file" if tool_name in _KNOWLEDGE_SEARCH_TOOLS else "web"
                if self._last_search_kind == search_kind and search_kind in self._active_search_id:
                    search_id = self._active_search_id[search_kind]
                else:
                    search_id = f"srch_{search_kind}_{uuid.uuid4().hex[:10]}"
                    self._active_search_id[search_kind] = search_id
                    self._active_search_sources[search_kind] = []
                    self._active_search_tools[search_kind] = set()
                    self._active_search_started_mono[search_kind] = time.monotonic()
                self._active_search_tools.setdefault(search_kind, set()).add(tool_name)
                self._last_search_kind = search_kind
                sources = list(self._active_search_sources.get(search_kind, ()))
                if search_kind == "file":
                    start_summary = "正在检索相关资料"
                elif self._active_search_tools[search_kind] == {"web_fetch"}:
                    start_summary = "正在查看网页"
                else:
                    start_summary = "正在搜索网页资料"
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {
                        "summary": start_summary,
                        "phase": "searching",
                        "active": True,
                        "search_id": search_id,
                        "search_kind": search_kind,
                        "status": "searching",
                        "source_refs": sources,
                        "source_count": len(sources),
                    },
                )

            self._last_search_kind = None
            now_mono = time.monotonic()
            group_key, phase, target_label, extra = self._classify_tool_start(tool_name, args)
            if self._active_group is not None and self._active_group["group_key"] == group_key:
                group = self._active_group
            else:
                group = {
                    "group_key": group_key,
                    "phase": phase,
                    "step_id": raw_tcid or f"step_{self._seq + 1}_{uuid.uuid4().hex[:6]}",
                    "open_ids": set(),
                    "total_count": 0,
                    "completed_count": 0,
                    "failed_count": 0,
                    "targets": [],
                    "file_diffs": [],
                    "edit_entries": [],
                    "commands": [],
                    "started_mono": now_mono,
                    "recalled_count": 0,
                    "recalled_known": False,
                    "last_desc": extra.get("desc") or "",
                    "is_web_video": bool(extra.get("is_web")),
                    "connector_slug": extra.get("connector_slug") or "",
                }
                self._active_group = group

            group["open_ids"].add(call_key)
            group["total_count"] += 1
            if target_label and target_label not in group["targets"]:
                group["targets"].append(target_label)
            if extra.get("file_diffs"):
                group["edit_entries"].append((call_key, list(extra["file_diffs"])))
                merged_diffs: list[dict[str, Any]] = []
                for _, item_diffs in group["edit_entries"]:
                    merged_diffs = _merge_file_diffs(merged_diffs, item_diffs)
                group["file_diffs"] = merged_diffs
            cmd_entry: dict[str, Any] | None = None
            if group_key == "executing":
                cmd_entry = {
                    "id": call_key,
                    "label": str(extra.get("command_label") or "运行工作区命令"),
                    "status": "running",
                }
                if len(group["commands"]) < _MAX_COMMAND_ENTRIES:
                    group["commands"].append(cmd_entry)
            if extra.get("desc"):
                group["last_desc"] = extra["desc"]
            if extra.get("is_web"):
                group["is_web_video"] = True

            self._tool_starts[call_key] = {
                "call_key": call_key,
                "tool_name": tool_name,
                "group": group,
                "target": target_label,
                "extra": extra,
                "args": dict(args),
                "started_mono": now_mono,
                "cmd_entry": cmd_entry,
            }
            payload = self._build_group_payload(group, active=True)
            return self._emit(PresentationEventType.ACTIVITY_SUMMARY_UPDATED, payload)

        if kind == "tool_completed":
            raw_tcid = str(getattr(event, "tool_call_id", "") or "").strip()
            if raw_tcid and raw_tcid in self._suppressed_call_ids:
                self._suppressed_call_ids.discard(raw_tcid)
                return None

            result = getattr(event, "result", None)
            is_error = bool(getattr(event, "is_error", False))
            failed = is_error or (
                isinstance(result, dict)
                and (
                    result.get("status") == "error"
                    or (isinstance(result.get("exit_code"), int) and result["exit_code"] != 0)
                )
            )
            if tool_name in _KNOWLEDGE_SEARCH_TOOLS or tool_name in _WEB_SEARCH_TOOLS:
                search_kind = "file" if tool_name in _KNOWLEDGE_SEARCH_TOOLS else "web"
                search_id = self._active_search_id.get(search_kind) or f"srch_{search_kind}_{uuid.uuid4().hex[:10]}"
                self._active_search_id[search_kind] = search_id
                self._active_search_tools.setdefault(search_kind, set()).add(tool_name)
                existing = self._active_search_sources.get(search_kind, [])
                search_started = self._active_search_started_mono.get(search_kind)
                search_dur = max(0, int((time.monotonic() - search_started) * 1000)) if search_started is not None else None
                if failed:
                    err_payload: dict[str, Any] = {
                        "summary": "资料检索未成功" if search_kind == "file" else "网页搜索未成功",
                        "phase": "searching",
                        "active": False,
                        "search_id": search_id,
                        "search_kind": search_kind,
                        "status": "error",
                        "source_refs": list(existing),
                        "source_count": len(existing),
                    }
                    if search_dur is not None:
                        err_payload["duration_ms"] = search_dur
                    return self._emit(PresentationEventType.ACTIVITY_SUMMARY_UPDATED, err_payload)
                self._search_count += 1
                artifact = getattr(event, "artifact", None)
                extracted = (
                    _extract_file_search_sources(artifact, result, getattr(event, "content", None))
                    if search_kind == "file"
                    else _extract_web_search_sources(artifact, result, getattr(event, "content", None))
                )
                merged = _merge_search_sources(existing, extracted)
                self._active_search_sources[search_kind] = merged
                evidence_count = (
                    len(merged)
                    if merged
                    else _knowledge_evidence_count(result, getattr(event, "content", None))
                )
                source_count = len(merged) if merged else int(evidence_count or 0)
                if search_kind == "file":
                    if source_count > 0:
                        summary = f"已找到 {source_count} 条相关依据"
                    elif evidence_count == 0:
                        summary = "未检索到相关依据"
                    else:
                        summary = f"已完成 {self._search_count} 次资料检索"
                else:
                    fetch_only = self._active_search_tools.get(search_kind) == {"web_fetch"}
                    if source_count > 0:
                        summary = f"已查看 {source_count} 个网页" if fetch_only else f"已搜索 {source_count} 个网页来源"
                    else:
                        summary = "未获取到网页内容" if fetch_only else "未搜索到相关网页"
                done_payload: dict[str, Any] = {
                    "summary": summary,
                    "phase": "searching",
                    "active": False,
                    "search_id": search_id,
                    "search_kind": search_kind,
                    "status": "done",
                    "source_refs": merged,
                    "source_count": source_count,
                }
                if search_dur is not None:
                    done_payload["duration_ms"] = search_dur
                return self._emit(PresentationEventType.ACTIVITY_SUMMARY_UPDATED, done_payload)

            start_info = self._tool_starts.pop(raw_tcid, None) if raw_tcid else None
            if start_info is None:
                for k in list(reversed(self._tool_starts)):
                    if self._tool_starts[k].get("tool_name") == tool_name:
                        start_info = self._tool_starts.pop(k)
                        break

            group = start_info.get("group") if start_info else None
            if group is None:
                # Completed without matching start: reuse active same-category group if consecutive.
                group_key, phase, target_label, extra = self._classify_tool_start(tool_name, {})
                if self._active_group is not None and self._active_group["group_key"] == group_key:
                    group = self._active_group
                    group["total_count"] += 1
                    if target_label and target_label not in group["targets"]:
                        group["targets"].append(target_label)
                else:
                    group = {
                        "group_key": group_key,
                        "phase": phase,
                        "step_id": raw_tcid or f"step_{self._seq + 1}",
                        "open_ids": set(),
                        "total_count": 1,
                        "completed_count": 0,
                        "failed_count": 0,
                        "targets": [target_label] if target_label else [],
                        "file_diffs": list(extra.get("file_diffs") or []),
                        "edit_entries": [],
                        "commands": [],
                        "started_mono": time.monotonic(),
                        "recalled_count": 0,
                        "recalled_known": False,
                        "last_desc": extra.get("desc") or "",
                        "is_web_video": bool(extra.get("is_web")),
                        "connector_slug": extra.get("connector_slug") or "",
                    }
                    self._active_group = group
            else:
                group["open_ids"].discard(start_info["call_key"])

            call_dur_ms = (
                max(0, int((time.monotonic() - float(start_info["started_mono"])) * 1000))
                if start_info and start_info.get("started_mono") is not None
                else None
            )
            if start_info and start_info.get("cmd_entry") is not None:
                ce = start_info["cmd_entry"]
                ce["status"] = "error" if failed else "done"
                if call_dur_ms is not None:
                    ce["duration_ms"] = call_dur_ms

            if failed:
                group["failed_count"] += 1
                still_active = bool(group["open_ids"])
                if not still_active and group["completed_count"] == 0:
                    fail_payload: dict[str, Any] = {
                        "step_id": group["step_id"],
                        "summary": "操作未成功，正在调整处理方式",
                        "phase": "recovering",
                        "active": False,
                    }
                    if group.get("started_mono") is not None:
                        fail_payload["duration_ms"] = max(0, int((time.monotonic() - float(group["started_mono"])) * 1000))
                    return self._emit(PresentationEventType.ACTIVITY_SUMMARY_UPDATED, fail_payload)
                return self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    self._build_group_payload(group, active=still_active),
                )

            group["completed_count"] += 1
            if tool_name in _READ_TOOLS:
                self._read_count += 1
            elif tool_name in _WRITE_TOOLS:
                self._write_count += 1
                # Refine line numbers using Core's real EditPositionCapture artifact (`edit_start_lines`).
                artifact = getattr(event, "artifact", None)
                if (
                    start_info is not None
                    and isinstance(artifact, Mapping)
                    and isinstance(artifact.get("edit_start_lines"), list)
                    and artifact["edit_start_lines"]
                ):
                    real_starts = [int(n) for n in artifact["edit_start_lines"] if isinstance(n, int) and n > 0]
                    if real_starts:
                        refined = _extract_edit_file_diffs(
                            tool_name,
                            start_info.get("args"),
                            start_lines=real_starts,
                        )
                        if refined:
                            ck = start_info["call_key"]
                            entries = group.setdefault("edit_entries", [])
                            replaced = False
                            for idx_e, (ek, _) in enumerate(entries):
                                if ek == ck:
                                    entries[idx_e] = (ck, refined)
                                    replaced = True
                                    break
                            if not replaced:
                                entries.append((ck, refined))
                            merged_diffs = []
                            for _, item_diffs in entries:
                                merged_diffs = _merge_file_diffs(merged_diffs, item_diffs)
                            group["file_diffs"] = merged_diffs
            elif tool_name in _MEMORY_SEARCH_TOOLS:
                self._search_count += 1
                evidence_count = _knowledge_evidence_count(result, getattr(event, "content", None))
                if evidence_count is not None:
                    group["recalled_known"] = True
                    group["recalled_count"] += evidence_count

            still_active = bool(group["open_ids"])
            return self._emit(
                PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                self._build_group_payload(group, active=still_active),
            )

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
        if platform_status is PlatformRunStatus.CANCELLED and self._last_search_kind:
            sk = self._last_search_kind
            sid = self._active_search_id.get(sk)
            if sid:
                existing = self._active_search_sources.get(sk, [])
                self._emit(
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    {
                        "summary": "已取消资料检索" if sk == "file" else "已取消网页搜索",
                        "phase": "searching",
                        "active": False,
                        "search_id": sid,
                        "search_kind": sk,
                        "status": "cancelled",
                        "source_refs": list(existing),
                        "source_count": len(existing),
                    },
                )
            self._last_search_kind = None
        usage_payload: dict[str, int] | None = None
        total_tokens = self._usage_input + self._usage_output
        if total_tokens > 0:
            usage_payload = {
                "input_tokens": self._usage_input,
                "output_tokens": self._usage_output,
                "total_tokens": total_tokens,
            }
            if self._usage_reasoning > 0:
                usage_payload["reasoning_tokens"] = self._usage_reasoning
        completed_payload: dict[str, Any] = {
            "status": platform_status.value,
            "output": result.output or "",
            "error": RUN_FAILURE_MESSAGE if platform_status is PlatformRunStatus.FAILED else None,
            "duration_ms": max(0, int((time.monotonic() - self._started_mono) * 1000)),
        }
        if usage_payload is not None:
            completed_payload["usage"] = usage_payload
        return self._emit(PresentationEventType.RUN_COMPLETED, completed_payload)


def extract_run_telemetry(events: Sequence[PresentationEvent]) -> tuple[dict[str, int] | None, int | None]:
    """Extract persisted token usage and duration_ms from RunCompleted PresentationEvent."""
    for evt in reversed(events):
        if evt.event_type is PresentationEventType.RUN_COMPLETED:
            raw_usage = evt.payload.get("usage")
            usage = dict(raw_usage) if isinstance(raw_usage, Mapping) else None
            raw_dur = evt.payload.get("duration_ms")
            duration_ms = int(raw_dur) if isinstance(raw_dur, (int, float)) else None
            return usage, duration_ms
    return None, None


def project_run_trace(
    events: Sequence[PresentationEvent],
    *,
    is_active: bool = False,
) -> list[dict[str, Any]]:
    """Build chronological Level-1 trace items (steps + collapsible thinking rounds) from PresentationEvents."""
    items: list[dict[str, Any]] = []
    thinking_by_round: dict[int, dict[str, Any]] = {}
    first_ts_by_key: dict[tuple[str, str], Any] = {}

    def _compute_fallback_ms(key: tuple[str, str], evt: PresentationEvent) -> int | None:
        raw_dur = evt.payload.get("duration_ms")
        if isinstance(raw_dur, (int, float)) and raw_dur >= 0:
            return int(raw_dur)
        start_ts = first_ts_by_key.get(key)
        if start_ts is not None and evt.timestamp is not None:
            delta_ms = int(max(0.0, (evt.timestamp - start_ts).total_seconds() * 1000))
            if delta_ms > 0:
                return delta_ms
        return None

    for evt in events:
        if evt.event_type is PresentationEventType.THINKING_DELTA:
            round_num = int(evt.payload.get("round") or 1)
            text = str(evt.payload.get("text") or "")
            did_reset = bool(evt.payload.get("reset", False))
            done = bool(evt.payload.get("done", False))
            tkey = ("thinking", str(round_num))
            entry = thinking_by_round.get(round_num)
            if entry is None:
                if not text and not did_reset:
                    continue
                first_ts_by_key[tkey] = evt.timestamp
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
                dur = _compute_fallback_ms(tkey, evt)
                if dur is not None:
                    entry["duration_ms"] = dur
            continue

        if evt.event_type is PresentationEventType.ACTIVITY_SUMMARY_UPDATED:
            summary = str(evt.payload.get("summary") or "").strip()
            if not summary:
                continue
            phase = str(evt.payload.get("phase") or "")
            step_active = bool(evt.payload.get("active", False))
            search_id = str(evt.payload.get("search_id") or "").strip()
            if search_id:
                skey = ("search", search_id)
                first_ts_by_key.setdefault(skey, evt.timestamp)
                search_kind = str(evt.payload.get("search_kind") or "file")
                status = str(evt.payload.get("status") or ("searching" if step_active else "done"))
                raw_refs = evt.payload.get("source_refs")
                incoming_refs = [dict(r) for r in raw_refs if isinstance(r, Mapping)] if isinstance(raw_refs, list) else []
                source_count = int(evt.payload.get("source_count") or len(incoming_refs))
                dur = _compute_fallback_ms(skey, evt) if not step_active else None
                existing_idx = next(
                    (i for i, prev in enumerate(items) if prev.get("kind") == "search" and prev.get("search_id") == search_id),
                    -1,
                )
                if existing_idx != -1:
                    prev = items[existing_idx]
                    merged_refs = _merge_search_sources(prev.get("source_refs") or [], incoming_refs)
                    prev["summary"] = summary
                    prev["status"] = status
                    prev["active"] = step_active
                    prev["source_refs"] = merged_refs
                    prev["source_count"] = max(source_count, len(merged_refs))
                    if dur is not None:
                        prev["duration_ms"] = dur
                else:
                    s_entry: dict[str, Any] = {
                        "kind": "search",
                        "sequence": evt.sequence,
                        "search_id": search_id,
                        "search_kind": search_kind,
                        "status": status,
                        "summary": summary,
                        "phase": phase or "searching",
                        "source_refs": incoming_refs,
                        "source_count": max(source_count, len(incoming_refs)),
                        "active": step_active,
                    }
                    if dur is not None:
                        s_entry["duration_ms"] = dur
                    items.append(s_entry)
                continue
            step_id = str(evt.payload.get("step_id") or "").strip()
            # Upgrade legacy search summaries (persisted before search_id existed) into unified search capsules.
            if not step_id and phase == "searching":
                legacy_kind = "web" if "网页" in summary else "file"
                legacy_status = (
                    "searching"
                    if step_active
                    else ("error" if "未成功" in summary else ("cancelled" if "取消" in summary else "done"))
                )
                count_match = re.search(r"\d+", summary)
                parsed_count = int(count_match.group(0)) if count_match else 0
                if (
                    items
                    and items[-1].get("kind") == "search"
                    and items[-1].get("search_kind") == legacy_kind
                    and str(items[-1].get("search_id") or "").startswith("legacy_srch_")
                ):
                    prev = items[-1]
                    prev_count = int(prev.get("source_count") or 0)
                    prev["source_count"] = max(prev_count, parsed_count)
                    prev["active"] = step_active
                    prev["status"] = legacy_status
                    # Preserve positive-hit summary when a parallel call in the same batch returned 0 hits.
                    if step_active:
                        if prev_count == 0:
                            prev["summary"] = summary
                    elif parsed_count > 0 or prev_count == 0:
                        prev["summary"] = summary
                    if not step_active:
                        dur = _compute_fallback_ms(("search", str(prev["search_id"])), evt)
                        if dur is not None:
                            prev["duration_ms"] = dur
                else:
                    legacy_sid = f"legacy_srch_{legacy_kind}_{evt.sequence}"
                    first_ts_by_key[("search", legacy_sid)] = evt.timestamp
                    items.append(
                        {
                            "kind": "search",
                            "sequence": evt.sequence,
                            "search_id": legacy_sid,
                            "search_kind": legacy_kind,
                            "status": legacy_status,
                            "summary": summary,
                            "phase": "searching",
                            "source_refs": [],
                            "source_count": parsed_count,
                            "active": step_active,
                        }
                    )
                continue
            raw_diffs = evt.payload.get("file_diffs")
            file_diffs = [dict(d) for d in raw_diffs if isinstance(d, Mapping)] if isinstance(raw_diffs, list) else None
            raw_cmds = evt.payload.get("commands")
            commands = [dict(c) for c in raw_cmds if isinstance(c, Mapping)] if isinstance(raw_cmds, list) else None
            tool_name = str(evt.payload.get("tool_name") or "").strip() or None

            if step_id:
                stkey = ("step", step_id)
                first_ts_by_key.setdefault(stkey, evt.timestamp)
                dur = _compute_fallback_ms(stkey, evt) if not step_active else None
                existing_idx = next(
                    (i for i, prev in enumerate(items) if prev.get("kind") == "step" and prev.get("step_id") == step_id),
                    -1,
                )
                if existing_idx != -1:
                    prev = items[existing_idx]
                    prev["summary"] = summary
                    prev["phase"] = phase or prev.get("phase", "")
                    prev["active"] = step_active
                    if file_diffs is not None:
                        prev["file_diffs"] = file_diffs
                    if commands is not None:
                        prev["commands"] = commands
                    if dur is not None:
                        prev["duration_ms"] = dur
                    continue
                entry: dict[str, Any] = {
                    "kind": "step",
                    "step_id": step_id,
                    "sequence": evt.sequence,
                    "summary": summary,
                    "phase": phase,
                    "active": step_active,
                }
                if tool_name:
                    entry["tool_name"] = tool_name
                if file_diffs:
                    entry["file_diffs"] = file_diffs
                if commands:
                    entry["commands"] = commands
                if dur is not None:
                    entry["duration_ms"] = dur
                items.append(entry)
                continue

            if not step_active:
                replaced = False
                for prev in reversed(items):
                    if prev["kind"] == "step" and not prev.get("step_id") and prev["phase"] == phase and prev["active"]:
                        prev["summary"] = summary
                        prev["active"] = False
                        if file_diffs:
                            prev["file_diffs"] = file_diffs
                        if commands:
                            prev["commands"] = commands
                        dur = _compute_fallback_ms(("legacy_step", str(prev["sequence"])), evt)
                        if dur is not None:
                            prev["duration_ms"] = dur
                        replaced = True
                        break
                if replaced:
                    continue
            if items and items[-1]["kind"] == "step" and not items[-1].get("step_id") and items[-1]["summary"] == summary:
                items[-1]["active"] = step_active
                continue
            first_ts_by_key[("legacy_step", str(evt.sequence))] = evt.timestamp
            legacy_entry: dict[str, Any] = {
                "kind": "step",
                "sequence": evt.sequence,
                "summary": summary,
                "phase": phase,
                "active": step_active,
            }
            if file_diffs:
                legacy_entry["file_diffs"] = file_diffs
            if commands:
                legacy_entry["commands"] = commands
            items.append(legacy_entry)

    filtered: list[dict[str, Any]] = []
    for item in items:
        if item["kind"] == "thinking" and not str(item["text"]).strip():
            continue
        if not is_active:
            item["active"] = False
            if item["kind"] == "search" and item.get("status") == "searching":
                item["status"] = "done"
        filtered.append(item)
    return filtered
