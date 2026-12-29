"""Apply a single human decision to a workflow, preserving the original run identity."""

from collections.abc import Mapping, Sequence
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


def has_reject_branch(dsl: WorkflowDSL, node_id: str) -> bool:
    """Return True when the node wires an explicit outgoing `rejected` branch edge."""
    return any(
        e.source == node_id
        and e.edge_kind != "loop_back"
        and (e.condition_label or "").strip().lower() in {"rejected", "reject"}
        for e in dsl.edges
    )


def decide(
    progress: WorkflowProgress, dsl: WorkflowDSL, spec: WorkflowNodeSpec,
    action: str, values: Mapping[str, Any], comment: str,
    *,
    reviewer_principal_id: str | None = None,
    reviewer_label: str | None = None,
    reason: str | None = None,
    attachments: Sequence[Mapping[str, Any]] = (),
) -> None:
    target = progress.nodes[spec.id]
    if progress.run.status not in WAITING or target.status not in WAITING:
        raise RunConflictError(f"Node '{spec.id}' is not awaiting human review")
    reject, skip = action == "reject", action == "skip"
    resolved_reason = (reason if reason is not None and reason.strip() else comment).strip()
    if reject and spec.require_reason_on_reject and not resolved_reason:
        raise ValueError("拒绝审核时必须填写原因")
    if action in {"approve", "submit"} and spec.review_fields:
        for field in spec.review_fields:
            if not isinstance(field, Mapping) or not field.get("required"):
                continue
            key = str(field.get("key") or field.get("name") or "").strip()
            if not key:
                continue
            val = values.get(key)
            if val is None or (isinstance(val, str) and not val.strip()):
                label = str(field.get("label") or key)
                raise ValueError(f"必填审核项「{label}」不能为空")
    now = datetime.now(UTC)
    metrics = target.output_data.get("_metrics") or {}
    elapsed = max(0, round((now - target.updated_at).total_seconds() * 1000))
    logs = list(target.output_data.get("_logs") or [])
    normalized_attachments = [
        {
            "file_id": str(a.get("file_id") or "").strip(),
            "filename": str(a.get("filename") or a.get("file_id") or "").strip(),
            **({"content_type": str(a["content_type"])} if a.get("content_type") else {}),
            **({"size_bytes": int(a["size_bytes"])} if isinstance(a.get("size_bytes"), int) else {}),
        }
        for a in attachments
        if isinstance(a, Mapping) and str(a.get("file_id") or "").strip()
    ]
    attachment_ids = list(dict.fromkeys(a["file_id"] for a in normalized_attachments))
    label = "拒绝" if reject else "跳过" if skip else "通过"
    decision_label = "rejected" if reject else ("skipped" if skip else "approved")
    detail_parts = []
    if resolved_reason:
        detail_parts.append(resolved_reason)
    if normalized_attachments:
        detail_parts.append(f"回传附件: {', '.join(a['filename'] for a in normalized_attachments)}")
    elif values and not reject:
        detail_parts.append(f"已提交表单字段: {', '.join(values)}")
    logs.append(
        node_log(
            "warn" if reject else "success",
            f"人工审核已{label}（等待 {elapsed}ms）",
            detail=" · ".join(detail_parts) if detail_parts else None,
            ts=now,
        )
    )
    data = {
        "approved": not reject,
        "decision": decision_label,
        "branch": "rejected" if reject else "approved",
        "action": action if reject or skip else "submit",
        "reason": resolved_reason,
        "comment": resolved_reason,
        "values": dict(values),
        "attachments": normalized_attachments,
        "attachment_ids": attachment_ids,
        "reviewed_by": reviewer_principal_id,
        "reviewed_by_label": (reviewer_label or reviewer_principal_id or "").strip(),
        "reviewed_at": now.isoformat(),
        "notifications": list(target.output_data.get("notifications") or []),
        "_logs": logs[-40:],
        "_metrics": {"duration_ms": metrics.get("exec_duration_ms", 0), "wait_duration_ms": elapsed},
    }
    if "_history" in target.output_data:
        data["_history"] = target.output_data["_history"]
    continue_on_reject = spec.on_reject == "continue" or has_reject_branch(dsl, spec.id)
    if reject and not continue_on_reject:
        progress.change_node(
            spec.id,
            status=Status.CANCELLED,
            output_text=resolved_reason or "用户已拒绝",
            output_data=data,
            artifact_ids=list(dict.fromkeys([*target.artifact_ids, *attachment_ids])),
            pending_interaction=None,
            completed_at=now,
        )
        progress.update(
            outputs={
                **progress.run.outputs,
                "last_review": {
                    "node_id": spec.id,
                    "approved": False,
                    "decision": "rejected",
                    "reason": resolved_reason,
                    "attachments": normalized_attachments,
                    "attachment_ids": attachment_ids,
                    "reviewed_by": reviewer_principal_id,
                    "reviewed_at": now.isoformat(),
                },
            }
        )
        progress.cancel(now, reason=resolved_reason or "人工审核未通过")
        return
    nodes = list(progress.nodes.values())
    upstream, artifacts = upstream_content(dsl, spec.id, nodes)
    edited = "" if (skip or reject) else str(values.get("content") or "").strip()
    default_text = (
        resolved_reason or "人工审核未通过"
        if reject
        else (edited or upstream or resolved_reason or ("用户已跳过" if skip else "已确认通过"))
    )
    accepted = progress.change_node(
        spec.id,
        status=Status.COMPLETED,
        output_data=data,
        output_text=default_text,
        artifact_ids=list(dict.fromkeys([*target.artifact_ids, *artifacts, *attachment_ids])),
        pending_interaction=None,
        completed_at=now,
    )
    if spec.state_updates:
        apply_updates(progress, dsl, spec, node_context(progress.run, nodes, dsl, target.attempt), accepted)
    waiting = next((n.status for n in progress.nodes.values() if n.status in WAITING), None)
    if waiting:
        progress.update(status=waiting)
    else:
        progress.update(status=Status.RUNNING, fencing_token=progress.run.fencing_token + 1)
