"""Prepare/Commit Natural-Language Branch Convergence (Synthesis, Adopt, Apply) & Dynamic Capability Provider.

Design invariants:
- Preserves Conversation DAG; NEVER splices full branch histories and NEVER merges LangGraph checkpoints.
- Read-only `synthesis` records provenance (`source_heads`) and can commit directly without extra confirmation.
- File-mutating `adopt` and `apply` use Prepare/Commit to verify `target_head_node_id`, `source_heads`,
  and detect file version overwrites/conflicts before modifying the target branch workspace.
- Exposed as an on-demand DynamicToolCapabilityProvider (`branch.convergence`) ONLY when a conversation
  has multiple active branches. Default model requests carry zero branch-convergence tool schemas.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from packages.contracts.capabilities import (
    CapabilityKind,
    CapabilityStateRecord,
    ToolCapabilityManifest,
)
from packages.contracts.runtime import RuntimeScope
from packages.platform_core.domain.conversations import Branch, MessageNode
from packages.platform_core.domain.identity import AuthenticationError, AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext

BRANCH_CONVERGENCE_CAPABILITY_ID = "branch.convergence"
BRANCH_CONVERGENCE_INSTRUCTIONS = """
## 多分支收束指引
当用户要求综合多个分支的结论、采纳某个分支方案或合并分支文件修改时：
1. 先调用 `inspect_branches` 查看当前对话各分支的名称、最新结论与文件快照。
2. 仅需综合结论（不修改文件）时，直接调用 `synthesize_branches`，在回答中清楚说明各分支来源与依据，无需额外人工确认。
3. 涉及采纳或合并文件修改时，先调用 `prepare_branch_file_merge` 检查目标分支与源分支的文件差异与冲突。
4. 若存在文件冲突或覆盖，清晰向用户列出冲突文件与各分支版本，确认处理策略后再调用 `apply_branch_files` 提交。
5. 绝不臆造未在分支中出现的结论或文件内容。
""".strip()


class BranchConvergenceRepositoryPort(Protocol):
    def create(
        self,
        ctx: TenantContext,
        *,
        convergence_id: str,
        conversation_id: str,
        target_branch_id: str,
        mode: str,
        target_head_node_id: str,
        source_heads: Mapping[str, str],
        file_plan: Mapping[str, str],
        conflicts: list[dict[str, Any]],
        summary: str,
    ) -> None: ...

    def get(self, ctx: TenantContext, convergence_id: str) -> dict[str, Any] | None: ...

    def mark_status(
        self,
        ctx: TenantContext,
        convergence_id: str,
        *,
        status: str,
        expected_status: str | None = None,
        commit_node_id: str | None = None,
        summary: str | None = None,
        file_plan: Mapping[str, str] | None = None,
    ) -> bool: ...

    def list_for_branch(
        self,
        ctx: TenantContext,
        *,
        target_branch_id: str,
        limit: int = 20,
    ) -> list[dict[str, Any]]: ...


def compute_file_merge_plan(
    *,
    mode: str,
    target_branch_id: str,
    target_snapshot: Mapping[str, str],
    source_snapshots: Mapping[str, Mapping[str, str]],
) -> tuple[dict[str, str], list[dict[str, Any]], bool]:
    """Compute merged file_snapshot, conflict list, and whether confirmation is required."""
    del target_branch_id
    target_map = dict(target_snapshot or {})
    if mode in {"synthesis", "reference"}:
        return target_map, [], False

    conflicts: list[dict[str, Any]] = []
    planned: dict[str, str] = dict(target_map)

    if mode == "adopt":
        if len(source_snapshots) != 1:
            raise ValueError("adopt mode requires exactly one source branch")
        src_bid, src_map = next(iter(source_snapshots.items()))
        planned = dict(src_map)
        all_paths = sorted(set(target_map) | set(src_map))
        for path in all_paths:
            t_fid = target_map.get(path)
            s_fid = src_map.get(path)
            if t_fid != s_fid and t_fid is not None:
                conflicts.append(
                    {
                        "path": path,
                        "reason": "delete" if s_fid is None else "overwrite",
                        "target_file_id": t_fid,
                        "source_versions": {src_bid: s_fid},
                    }
                )
        requires_confirmation = bool(conflicts) or (planned != target_map)
        return planned, conflicts, requires_confirmation

    # mode == "apply": merge files across one or more source branches into target_map.
    paths_by_source: dict[str, dict[str, str]] = {}
    for src_bid, src_map in source_snapshots.items():
        for path, fid in src_map.items():
            paths_by_source.setdefault(path, {})[src_bid] = fid

    for path in sorted(paths_by_source):
        src_versions = paths_by_source[path]
        distinct_src_fids = set(src_versions.values())
        t_fid = target_map.get(path)

        if len(distinct_src_fids) > 1:
            conflicts.append(
                {
                    "path": path,
                    "reason": "conflict",
                    "target_file_id": t_fid,
                    "source_versions": dict(src_versions),
                }
            )
            continue

        only_src_fid = next(iter(distinct_src_fids))
        if t_fid is not None and t_fid != only_src_fid:
            conflicts.append(
                {
                    "path": path,
                    "reason": "overwrite",
                    "target_file_id": t_fid,
                    "source_versions": dict(src_versions),
                }
            )
        else:
            planned[path] = only_src_fid

    requires_confirmation = bool(conflicts) or (planned != target_map)
    return planned, conflicts, requires_confirmation


def prepare_branch_convergence_record(
    repo: BranchConvergenceRepositoryPort,
    ctx: TenantContext,
    *,
    conversation_id: str,
    target_branch: Branch,
    target_head: MessageNode,
    source_branches: Sequence[Branch],
    source_heads: Mapping[str, MessageNode],
    mode: str,
    summary: str = "",
) -> dict[str, Any]:
    """Validate heads, compute file plan & conflicts, and persist a `prepared` convergence row."""
    clean_mode = mode.strip().lower()
    if clean_mode not in {"reference", "synthesis", "adopt", "apply"}:
        raise ValueError(f"Unsupported convergence mode: {mode!r}")

    source_head_ids = {bid: node.node_id for bid, node in source_heads.items()}
    source_snapshots = {bid: dict(node.file_snapshot or {}) for bid, node in source_heads.items()}
    file_plan, conflicts, requires_confirmation = compute_file_merge_plan(
        mode=clean_mode,
        target_branch_id=target_branch.branch_id,
        target_snapshot=target_head.file_snapshot or {},
        source_snapshots=source_snapshots,
    )

    convergence_id = f"cvg_{uuid.uuid4().hex[:20]}"
    repo.create(
        ctx,
        convergence_id=convergence_id,
        conversation_id=conversation_id,
        target_branch_id=target_branch.branch_id,
        mode=clean_mode,
        target_head_node_id=target_head.node_id,
        source_heads=source_head_ids,
        file_plan=file_plan,
        conflicts=conflicts,
        summary=summary.strip(),
    )

    source_previews = [
        {
            "branch_id": b.branch_id,
            "name": b.name,
            "head_node_id": source_heads[b.branch_id].node_id,
            "content": source_heads[b.branch_id].content,
            "files": sorted(source_heads[b.branch_id].file_snapshot or {}),
        }
        for b in source_branches
        if b.branch_id in source_heads
    ]
    return {
        "convergence_id": convergence_id,
        "mode": clean_mode,
        "status": "prepared",
        "target_branch_id": target_branch.branch_id,
        "target_head_node_id": target_head.node_id,
        "source_heads": source_head_ids,
        "sources": source_previews,
        "file_plan": file_plan,
        "conflicts": conflicts,
        "requires_confirmation": requires_confirmation,
    }


def resolve_conflicts_into_file_plan(
    *,
    base_plan: Mapping[str, str],
    conflicts: Sequence[Mapping[str, Any]],
    conflict_resolutions: Mapping[str, str],
) -> tuple[dict[str, str], list[str]]:
    """Apply explicit conflict resolutions (`path -> source_branch_id | 'keep_target'`) and return unresolved paths."""
    final_plan = dict(base_plan)
    unresolved: list[str] = []
    for item in conflicts:
        path = str(item.get("path") or "")
        if not path:
            continue
        choice = str(conflict_resolutions.get(path) or "").strip()
        if not choice:
            unresolved.append(path)
            continue
        if choice == "keep_target":
            t_fid = item.get("target_file_id")
            if t_fid:
                final_plan[path] = str(t_fid)
            else:
                final_plan.pop(path, None)
            continue
        src_versions = item.get("source_versions") or {}
        if choice in src_versions:
            chosen_fid = src_versions[choice]
            if chosen_fid is None:
                final_plan.pop(path, None)
            else:
                final_plan[path] = str(chosen_fid)
        else:
            unresolved.append(path)
    return final_plan, unresolved


def deterministic_convergence_node_id(
    tenant_id: str,
    target_branch_id: str,
    convergence_id: str,
) -> str:
    digest = hashlib.sha256(f"{tenant_id}:{target_branch_id}:{convergence_id}".encode()).hexdigest()[:24]
    return f"cvg_{digest}"


# ---------------------------------------------------------------------------
# Dynamic Capability Provider (lazy-loaded ONLY when discover_tools activates it)
# ---------------------------------------------------------------------------


class _SynthesizeArgs(BaseModel):
    source_branch_ids: list[str] = Field(description="要综合结论的源分支 ID 列表")
    summary: str = Field(description="综合各分支后的结构化结论摘要")


class _PrepareMergeArgs(BaseModel):
    mode: str = Field(description="收束模式：'adopt'（采纳单个分支方案与文件）或 'apply'（合并多个分支文件修改）")
    source_branch_ids: list[str] = Field(description="源分支 ID 列表")


class _ApplyMergeArgs(BaseModel):
    convergence_id: str = Field(description="由 prepare_branch_file_merge 返回的 convergence_id")
    summary: str = Field(default="", description="收束说明")
    conflict_resolutions: dict[str, str] = Field(
        default_factory=dict,
        description="冲突文件处理方案：键为文件路径，值为源 branch_id 或 'keep_target'",
    )


class BranchConvergenceCapabilityProvider:
    """Lazy DynamicToolCapabilityProvider for multi-branch inspection and natural-language convergence."""

    capability_id = BRANCH_CONVERGENCE_CAPABILITY_ID
    capability_version = "1.0.0"
    tool_names = (
        "inspect_branches",
        "synthesize_branches",
        "prepare_branch_file_merge",
        "apply_branch_files",
    )

    def __init__(
        self,
        *,
        run_service: Any,
        conversation_id: str,
        target_branch_id: str,
        resolve_context: Callable[[str, str], TenantContext],
    ) -> None:
        self._run_service = run_service
        self._conversation_id = conversation_id
        self._target_branch_id = target_branch_id
        self._resolve_context = resolve_context

    def _live_ctx(self, scope: RuntimeScope) -> TenantContext | None:
        try:
            ctx = self._resolve_context(scope.principal_id, scope.tenant_id)
        except (AuthenticationError, AuthorizationError, ResourceNotFoundError):
            return None
        if ctx.tenant_id != scope.tenant_id or ctx.principal_id != scope.principal_id:
            return None
        return ctx

    def describe(self, scope: RuntimeScope) -> ToolCapabilityManifest | None:
        ctx = self._live_ctx(scope)
        if ctx is None:
            return None
        try:
            _conv, branches = self._run_service.get_conversation(ctx, self._conversation_id)
        except (AuthorizationError, ResourceNotFoundError):
            return None
        active = [b for b in branches if not b.archived]
        if len(active) <= 1:
            return None
        names = ", ".join(b.name for b in active[:8])
        return ToolCapabilityManifest(
            capability_id=self.capability_id,
            capability_version=self.capability_version,
            kind=CapabilityKind.TOOL,
            title="多分支对比与收束",
            description=(
                "查看同一对话下的其他分支结论与文件版本，综合多个分支的观点（synthesis），"
                "或采纳/合并分支文件修改（adopt/apply）并检测文件冲突。"
            ),
            tool_summaries=(
                ("inspect_branches", "列出当前对话所有活跃分支的名称、最新结论与文件清单"),
                ("synthesize_branches", "综合多个分支的结论并记录来源节点（只读，不修改文件）"),
                ("prepare_branch_file_merge", "预检采纳或合并分支文件修改，检测文件覆盖与冲突"),
                ("apply_branch_files", "提交已确认的分支文件合并结果到当前分支工作区"),
            ),
            discovery_keywords=(
                "branch",
                "branches",
                "merge",
                "converge",
                "synthesize",
                "adopt",
                "apply",
                "分支",
                "综合",
                "收束",
                "合并",
                "采用",
                "采纳",
                "方案",
                "对比",
                "收回",
            ),
            scope_summary=f"当前对话活跃分支（{names}）",
            authorized_scope={
                "conversation_id": self._conversation_id,
                "target_branch_id": self._target_branch_id,
                "branch_count": len(active),
            },
            requires_approval=False,
        )

    def authorize(
        self,
        scope: RuntimeScope,
        record: CapabilityStateRecord | None = None,
    ) -> tuple[bool, dict[str, Any] | None, str | None]:
        del record
        ctx = self._live_ctx(scope)
        if ctx is None:
            return False, None, "当前用户权限已失效，无法执行分支收束。"
        try:
            _conv, branches = self._run_service.get_conversation(ctx, self._conversation_id)
        except (AuthorizationError, ResourceNotFoundError):
            return False, None, "当前无权访问目标对话分支。"
        active = [b for b in branches if not b.archived]
        if len(active) <= 1:
            return False, None, "当前对话没有其他活跃分支可供收束。"
        return (
            True,
            {
                "conversation_id": self._conversation_id,
                "target_branch_id": self._target_branch_id,
                "branch_count": len(active),
            },
            None,
        )

    def remaining_budget(self, scope: RuntimeScope) -> int | None:
        del scope
        return None

    def build_tools(self, scope: RuntimeScope, record: CapabilityStateRecord) -> Sequence[BaseTool]:
        del record
        if self._live_ctx(scope) is None:
            return ()

        def inspect_branches() -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return "当前无权访问对话分支。"
            _conv, branches = self._run_service.get_conversation(ctx, self._conversation_id)
            out: list[dict[str, Any]] = []
            for b in branches:
                if b.archived:
                    continue
                msgs = self._run_service.list_messages(ctx, b.branch_id)
                latest = msgs[-1] if msgs else None
                recent = [
                    {"role": m.role, "content": m.content[:600]}
                    for m in msgs[-4:]
                ]
                out.append(
                    {
                        "branch_id": b.branch_id,
                        "name": b.name,
                        "is_current_target": b.branch_id == self._target_branch_id,
                        "head_node_id": latest.node_id if latest else None,
                        "latest_content": (latest.content[:1500] if latest else ""),
                        "recent_messages": recent,
                        "files": sorted((latest.file_snapshot or {}).keys()) if latest else [],
                    }
                )
            return json.dumps({"branches": out}, ensure_ascii=False)

        def synthesize_branches(source_branch_ids: list[str], summary: str) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return "当前无权执行分支综合。"
            try:
                prepared = self._run_service.prepare_convergence(
                    ctx,
                    target_branch_id=self._target_branch_id,
                    source_branch_ids=source_branch_ids,
                    mode="synthesis",
                    summary=summary,
                )
                committed = self._run_service.commit_convergence(
                    ctx,
                    target_branch_id=self._target_branch_id,
                    convergence_id=prepared["convergence_id"],
                    summary=summary,
                    calling_run_id=scope.run_id,
                )
            except Exception as exc:  # noqa: BLE001 - return safe structured tool error
                return json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False)
            return json.dumps(
                {
                    "status": "committed",
                    "convergence_id": prepared["convergence_id"],
                    "commit_node_id": committed["commit_node_id"],
                    "source_heads": prepared["source_heads"],
                    "sources": prepared["sources"],
                },
                ensure_ascii=False,
            )

        def prepare_branch_file_merge(mode: str, source_branch_ids: list[str]) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return "当前无权执行分支合并预检。"
            try:
                prepared = self._run_service.prepare_convergence(
                    ctx,
                    target_branch_id=self._target_branch_id,
                    source_branch_ids=source_branch_ids,
                    mode=mode,
                )
            except Exception as exc:  # noqa: BLE001 - return safe structured tool error
                return json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False)
            return json.dumps(prepared, ensure_ascii=False)

        def apply_branch_files(
            convergence_id: str,
            summary: str = "",
            conflict_resolutions: dict[str, str] | None = None,
        ) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return "当前无权提交分支文件合并。"
            try:
                committed = self._run_service.commit_convergence(
                    ctx,
                    target_branch_id=self._target_branch_id,
                    convergence_id=convergence_id,
                    summary=summary,
                    conflict_resolutions=conflict_resolutions or {},
                    calling_run_id=scope.run_id,
                )
            except Exception as exc:  # noqa: BLE001 - return safe structured tool error
                return json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False)
            return json.dumps(committed, ensure_ascii=False)

        return (
            StructuredTool.from_function(
                func=inspect_branches,
                name="inspect_branches",
                description="列出当前对话所有活跃分支的名称、最新结论与文件清单。",
            ),
            StructuredTool.from_function(
                func=synthesize_branches,
                name="synthesize_branches",
                description="综合多个分支的结论并记录来源节点（只读，不修改文件）。",
                args_schema=_SynthesizeArgs,
            ),
            StructuredTool.from_function(
                func=prepare_branch_file_merge,
                name="prepare_branch_file_merge",
                description="预检采纳（adopt）或合并（apply）分支文件修改，检测文件覆盖与冲突。",
                args_schema=_PrepareMergeArgs,
            ),
            StructuredTool.from_function(
                func=apply_branch_files,
                name="apply_branch_files",
                description="提交已预检并解决冲突的分支文件合并到当前分支工作区。",
                args_schema=_ApplyMergeArgs,
            ),
        )

    def instructions(self, scope: RuntimeScope, record: CapabilityStateRecord) -> str:
        del scope, record
        return BRANCH_CONVERGENCE_INSTRUCTIONS

    def pre_discovery_hint(self, scope: RuntimeScope) -> str | None:
        ctx = self._live_ctx(scope)
        if ctx is None:
            return None
        try:
            _conv, branches = self._run_service.get_conversation(ctx, self._conversation_id)
        except (AuthorizationError, ResourceNotFoundError):
            return None
        others = [b.name for b in branches if not b.archived and b.branch_id != self._target_branch_id]
        if not others:
            return None
        sample = "、".join(others[:6])
        return (
            f"当前对话存在其他对话分支（{sample}）。"
            "如果用户要求对比、综合、采纳或收束这些对话分支的结论或文件，请先调用 discover_tools 发现对话分支收束能力（不要误判为 git 分支）。"
        )
