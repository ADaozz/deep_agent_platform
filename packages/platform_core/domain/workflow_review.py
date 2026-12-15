"""Apply a single human decision to a workflow, preserving the original run identity."""

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from packages.platform_core.domain.conversations import RunConflictError
from packages.platform_core.domain.workflow_execution import (
    WAITING,
    apply_updates,
    node_context,
    node_log,
    upstream_content,
)
from packages.platform_core.domain.workflows import WorkflowDSL, WorkflowNodeSpec, WorkflowProgress
from packages.platform_core.domain.workflows import WorkflowRunStatus as Status


def review_action(spec: WorkflowNodeSpec, approved: bool, action: str | None) -> str:
    decision = (action or ("approve" if approved else "reject")).strip().lower()
    if decision not in {"approve", "submit", "skip", "reject"}:
        raise ValueError("Unknown review action")
    if decision == "skip" and not spec.allow_skip:
        raise RunConflictError("This node does not allow skipping review")
    return decision if approved or decision == "skip" else "reject"


def decide(
    progress: WorkflowProgress, dsl: WorkflowDSL, spec: WorkflowNodeSpec,
    action: str, values: Mapping[str, Any], comment: str,
) -> None:
    target = progress.nodes[spec.id]
    if progress.run.status not in WAITING or target.status not in WAITING:
        raise RunConflictError(f"Node '{spec.id}' is not awaiting human review")
    now = datetime.now(UTC)
    metrics = target.output_data.get("_metrics") or {}
    elapsed = max(0, round((now - target.updated_at).total_seconds() * 1000))
    logs = list(target.output_data.get("_logs") or [])
    reject, skip = action == "reject", action == "skip"
    label = "拒绝" if reject else "跳过" if skip else "通过"
    details = comment or (f"已提交表单字段: {', '.join(values)}" if values and not reject else None)
    logs.append(node_log("warn" if reject else "success", f"人工审核已{label}（等待 {elapsed}ms）", detail=details, ts=now))
    data = {
        "approved": not reject, "action": action if reject or skip else "submit",
        "comment": comment, "values": dict(values), "_logs": logs[-40:],
        "_metrics": {"duration_ms": metrics.get("exec_duration_ms", 0), "wait_duration_ms": elapsed},
    }
    if "_history" in target.output_data:
        data["_history"] = target.output_data["_history"]
    if reject:
        progress.change_node(
            spec.id, status=Status.CANCELLED, output_text=comment or "用户已拒绝", output_data=data,
            pending_interaction=None, completed_at=now,
        )
        progress.cancel(now, reason=comment or "人工审核未通过")
        return
    nodes = list(progress.nodes.values())
    upstream, artifacts = upstream_content(dsl, spec.id, nodes)
    edited = "" if skip else str(values.get("content") or "").strip()
    accepted = progress.change_node(
        spec.id, status=Status.COMPLETED, output_data=data,
        output_text=edited or upstream or comment or ("用户已跳过" if skip else "已确认通过"),
        artifact_ids=list(dict.fromkeys([*target.artifact_ids, *artifacts])), pending_interaction=None, completed_at=now,
    )
    if spec.state_updates:
        apply_updates(progress, dsl, spec, node_context(progress.run, nodes, dsl, target.attempt), accepted)
    waiting = next((n.status for n in progress.nodes.values() if n.status in WAITING), None)
    if waiting:
        progress.update(status=waiting)
    else:
        progress.update(status=Status.RUNNING, fencing_token=progress.run.fencing_token + 1)
