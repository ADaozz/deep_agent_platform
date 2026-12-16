"""Workflow state, dependency resolution and loop transitions. No persistence or external calls."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from packages.platform_core.domain.workflows import (
    TERMINAL_WORKFLOW_STATUSES,
    NodeRunRecord,
    WorkflowDSL,
    WorkflowEdgeSpec,
    WorkflowGraph,
    WorkflowNodeSpec,
    WorkflowProgress,
    WorkflowRunRecord,
    apply_state_reducer,
    evaluate_safe_condition,
    resolve_context_path,
    resolve_templates,
)
from packages.platform_core.domain.workflows import (
    WorkflowRunStatus as Status,
)

WAITING = {Status.WAITING_INPUT, Status.WAITING_APPROVAL}
RUNNABLE = {Status.PENDING, Status.READY}


def node_log(level: str, message: str, *, detail: str | None = None, ts: datetime | None = None) -> dict[str, Any]:
    event = {"ts": (ts or datetime.now(UTC)).isoformat(), "level": level, "message": message[:240]}
    if detail:
        event["detail"] = str(detail).strip()[:500]
    return event


def output_data(node: NodeRunRecord) -> dict[str, Any]:
    return {k: v for k, v in node.output_data.items() if not str(k).startswith("_")}


def _output(node: NodeRunRecord) -> dict[str, Any]:
    return {"output": node.output_text, "data": output_data(node), "artifact_ids": node.artifact_ids}


def _state(run: WorkflowRunRecord, dsl: WorkflowDSL) -> dict[str, Any]:
    defaults = {k: spec.default for k, spec in dsl.state_schema.items()}
    saved = run.outputs.get("_state")
    if isinstance(saved, Mapping):
        defaults.update(saved)
    return defaults


def node_context(run: WorkflowRunRecord, nodes: Sequence[NodeRunRecord], dsl: WorkflowDSL, attempt: int) -> dict[str, Any]:
    upstream = {}
    for node in nodes:
        if node.status == Status.COMPLETED:
            value = _output(node)
            upstream[node.node_id] = {**value, **value["data"]}
    return {
        "inputs": dict(run.inputs), "nodes": upstream, "state": _state(run, dsl),
        "loop": {"iteration": max(1, attempt)},
    }


def apply_updates(
    progress: WorkflowProgress, dsl: WorkflowDSL, spec: WorkflowNodeSpec, context: Mapping[str, Any], node: NodeRunRecord,
) -> None:
    if not spec.state_updates:
        return
    # Concurrent branches use their original inputs, but reduce over the latest committed state.
    state = _state(progress.run, dsl)
    data = output_data(node)
    entry = {"output": node.output_text, "data": data, **data}
    environment = {**context, **entry, "nodes": {**context["nodes"], spec.id: entry}, "self": entry, "state": state}
    for key, template in spec.state_updates.items():
        value = resolve_templates(template, environment)
        state[key] = apply_state_reducer(dsl.state_schema.get(key), state.get(key), value)
    progress.update(outputs={**progress.run.outputs, "_state": state})


def upstream_content(dsl: WorkflowDSL, node_id: str, nodes: Sequence[NodeRunRecord]) -> tuple[str, list[str]]:
    """Collect the nearest content and artifacts through forward control nodes."""
    parents: dict[str, list[str]] = {}
    for edge in dsl.edges:
        if edge.edge_kind != "loop_back":
            parents.setdefault(edge.target, []).append(edge.source)
    by_id = {n.node_id: n for n in nodes}
    visited: set[str] = set()
    texts, artifacts = [], []
    stack = list(reversed(parents.get(node_id, [])))
    while stack:
        key = stack.pop()
        if key in visited:
            continue
        visited.add(key)
        node = by_id.get(key)
        if not node or node.status != Status.COMPLETED:
            continue
        if node.node_type in {"condition", "parallel"}:
            stack.extend(reversed(parents.get(key, [])))
        else:
            if node.output_text:
                texts.append(node.output_text)
            artifacts.extend(node.artifact_ids)
    return "\n\n".join(texts), list(dict.fromkeys(artifacts))


def _matches(edge: WorkflowEdgeSpec, source: NodeRunRecord) -> bool:
    if source.status != Status.COMPLETED:
        return False
    if edge.condition_label is None:
        return True
    label = edge.condition_label.strip().lower()
    data = source.output_data
    branch = str(data.get("branch") or "").strip().lower()
    if label == branch:
        return True
    if "matched_case" in data:
        return False
    return label in ({"true", "yes", "1", "match"} if data.get("matched") else {"false", "no", "0", "else"})


def _archive(node: NodeRunRecord) -> dict[str, Any]:
    data = node.output_data
    history = list(data.get("_history") or [])
    if node.status == Status.COMPLETED:
        item = {"attempt": node.attempt, "output_text": node.output_text[:500], "output_data": output_data(node)}
        for key in ("metrics", "logs"):
            if "_" + key in data:
                item[key] = data["_" + key]
        history.append(item)
    return {"_history": history[-10:]} if history else {}


class WavePlanner:
    def __init__(self, progress: WorkflowProgress, dsl: WorkflowDSL, *, loop_limit: int | None = None):
        self.progress = progress
        self.nodes = progress.nodes
        self.dsl = dsl
        self.graph = WorkflowGraph(dsl)
        self.loop_limit = loop_limit

    def _loop(self, edge: WorkflowEdgeSpec, index: int, now: datetime) -> bool:
        source = self.nodes[edge.source]
        outputs = dict(self.progress.run.outputs)
        handled = dict(outputs.get("_loop_handled") or {})
        key = edge.id or f"{edge.source}->{edge.target}#{index}"
        if handled.get(key) == source.attempt or not _matches(edge, source):
            return False
        counts = dict(outputs.get("_loop_counts") or {})
        signatures = dict(outputs.get("_loop_signatures") or {})
        count = counts.get(key, 0)
        needs_ctx = bool(edge.stagnation_key or (edge.loop_condition and edge.loop_condition.strip()))
        ctx = node_context(self.progress.run, list(self.nodes.values()), self.dsl, source.attempt) if needs_ctx else None
        handled[key] = source.attempt
        outputs["_loop_handled"] = handled
        if edge.loop_condition and edge.loop_condition.strip() and ctx is not None:
            cond_expr = edge.loop_condition.strip()
            cond_met = evaluate_safe_condition(cond_expr, ctx)
            if not cond_met:
                state = _state(self.progress.run, self.dsl)
                state["loop_stopped_reason"] = "condition_unmet"
                self.progress.update(outputs={**outputs, "_state": state})
                logs = list(source.output_data.get("_logs") or [])
                logs.append(node_log("info", "循环继续条件未满足，正常结束循环", detail=cond_expr, ts=now))
                self.progress.change_node(edge.source, output_data={**source.output_data, "_logs": logs[-40:]})
                return False
        signature = ""
        if edge.stagnation_key and ctx is not None:
            value = resolve_context_path(edge.stagnation_key, ctx)
            if value is not None and value != "":
                signature = json.dumps(value, sort_keys=True, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
        limit = edge.max_iterations if self.loop_limit is None else min(edge.max_iterations, self.loop_limit)
        stagnant = bool(signature and signatures.get(key) == signature)
        if stagnant or count >= limit:
            state = _state(self.progress.run, self.dsl)
            state["loop_stopped_reason"] = "stagnation" if stagnant else "max_iterations"
            self.progress.update(outputs={**outputs, "_state": state})
            message = ("回环保护触发：错误签名未收敛（stagnation），已终止继续重试" if stagnant
                       else f"回环保护触发：已达最大回环次数（{limit}），停止继续重试")
            logs = list(source.output_data.get("_logs") or [])
            logs.append(node_log("warn", message, detail=f"error_signature={signature}" if signature else None, ts=now))
            self.progress.change_node(edge.source, output_data={**source.output_data, "_logs": logs[-40:]})
            return False
        counts[key] = count + 1
        if signature:
            signatures[key] = signature
        outputs.update(_loop_counts=counts, _loop_signatures=signatures)
        self.progress.update(outputs=outputs, status=Status.RUNNING)
        for node_id in self.graph.reachable([edge.target]):
            node = self.nodes[node_id]
            if node.side_effect_committed:
                continue
            self.progress.change_node(
                node_id, status=Status.PENDING, output_data=_archive(node), output_text="", artifact_ids=[],
                pending_interaction=None, error_message=None, started_at=None, completed_at=None,
            )
        return True

    def _ready(self, now: datetime) -> list[str]:
        ready = set()
        for key in self.graph.order:
            node = self.nodes[key]
            if node.status not in RUNNABLE:
                continue
            parents = self.graph.incoming[key]
            if key in self.graph.disconnected:
                logs = [node_log("info", "该节点未连接到上游输入链路，已跳过执行", ts=now)]
                self.progress.change_node(key, status=Status.SKIPPED, completed_at=now, output_data={"_logs": logs})
            elif all(self.nodes[e.source].status in TERMINAL_WORKFLOW_STATUSES for e in parents):
                if not parents or any(_matches(e, self.nodes[e.source]) for e in parents):
                    ready.add(key)
                else:
                    self.progress.change_node(key, status=Status.SKIPPED, completed_at=now)
        return [key for key in self.graph.nodes if key in ready][:self.dsl.budget.max_parallel_nodes]

    def _complete(self, now: datetime) -> None:
        run = self.progress.run
        outputs = {k: _output(self.nodes[k]) for k in self.graph.nodes if self.nodes[k].status == Status.COMPLETED}
        artifacts = dict.fromkeys(fid for n in outputs.values() for fid in n["artifact_ids"])
        result = {"nodes": outputs, "state": _state(run, self.dsl), "artifact_ids": list(artifacts)}
        if run.outputs.get("_loop_counts"):
            result["loop_counts"] = run.outputs["_loop_counts"]
        self.progress.update(status=Status.COMPLETED, outputs=result, completed_at=now)

    def next(self) -> tuple[str, list[str]]:
        """Settle at most one wave. A replay of a completed plan must not rewrite outputs."""
        now = datetime.now(UTC)
        state, run = self.progress, self.progress.run
        if run.status == Status.COMPLETED:
            return "complete", []
        if run.status in TERMINAL_WORKFLOW_STATUSES or run.status == Status.CANCELLING:
            return "stop", []
        if self.nodes.keys() != self.graph.nodes.keys():
            state.update(status=Status.FAILED, error_message="Workflow node snapshot is incomplete", completed_at=now)
            return "stop", []
        if any(n.status == Status.RUNNING for n in self.nodes.values()):
            return "wait", []
        for node in self.nodes.values():
            if node.status == Status.FAILED:
                error = node.error_message or f"Node '{node.node_id}' failed"
                state.update(status=Status.FAILED, error_message=error, completed_at=now)
                return "stop", []
        for node in self.nodes.values():
            if node.status in WAITING:
                if run.status != node.status:
                    state.update(status=node.status)
                return "wait", []
        for i, edge in enumerate(self.graph.loops):
            if self._loop(edge, i, now):
                break
        ready = self._ready(now)
        if ready:
            if not run.started_at or run.status != Status.RUNNING:
                state.update(status=Status.RUNNING, started_at=run.started_at or now)
            return "run_wave", ready
        if not all(n.status in TERMINAL_WORKFLOW_STATUSES for n in self.nodes.values()):
            state.update(status=Status.FAILED, error_message="Workflow dependency deadlock", completed_at=now)
            return "stop", []
        self._complete(now)
        return "complete", []
