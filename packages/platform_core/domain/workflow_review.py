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
from packages.platform_core.domain.workflows import (
    TERMINAL_WORKFLOW_STATUSES,
    WorkflowDSL,
    WorkflowNodeSpec,
    WorkflowProgress,
)
from packages.platform_core.domain.workflows import WorkflowRunStatus as Status


def review_action(
    spec: WorkflowNodeSpec,
    approved: bool | None,
    action: str | None,
    *,
    require_explicit: bool = False,
) -> str:
    raw_action = (action or "").strip().lower() or None
    if raw_action is None and approved is None:
        if require_explicit:
            raise ValueError("审批请求必须显式提供 action 或 approved 决策，禁止默认通过")
        raise ValueError("审批请求必须显式提供 action 或 approved 决策")
    if raw_action is not None and raw_action not in {"approve", "submit", "skip", "reject"}:
        raise ValueError("Unknown review action")
    if raw_action is not None and approved is not None:
        if raw_action in {"approve", "submit"} and approved is False:
            raise ValueError("审批参数冲突：action 与 approved 语义不一致")
        if raw_action == "reject" and approved is True:
            raise ValueError("审批参数冲突：action 与 approved 语义不一致")
    decision = raw_action or ("approve" if approved else "reject")
    if decision == "skip" and not spec.allow_skip:
        raise RunConflictError("This node does not allow skipping review")
    return decision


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
    reviewer_actor_type: str = "user",
    api_key_id: str | None = None,
    task_id: str | None = None,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
    reason: str | None = None,
    attachments: Sequence[Mapping[str, Any]] = (),
) -> None:
    target = progress.nodes[spec.id]
    if progress.run.status in TERMINAL_WORKFLOW_STATUSES or target.status not in WAITING:
        raise RunConflictError(f"Node '{spec.id}' is not awaiting human review")
    if expected_revision is not None and int(expected_revision) != int(progress.run.revision or 1):
        raise RunConflictError(
            f"Run revision conflict: expected {expected_revision}, current {progress.run.revision}"
        )
    pending_meta = target.pending_interaction or {}
    pending_task_id = str(pending_meta.get("task_id") or "").strip() or None
    activation_seq = int(pending_meta.get("activation_seq") or target.attempt or 1)
    if task_id and pending_task_id and task_id != pending_task_id:
        raise RunConflictError(
            f"Approval task '{task_id}' is stale; active task for node '{spec.id}' is '{pending_task_id}'"
        )
    effective_task_id = task_id or pending_task_id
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
        "action": action,
        "task_id": effective_task_id,
        "activation_seq": activation_seq,
        "reason": resolved_reason,
        "comment": resolved_reason,
        "values": dict(values),
        "attachments": normalized_attachments,
        "attachment_ids": attachment_ids,
        "reviewed_by": reviewer_principal_id,
        "reviewed_by_actor_type": reviewer_actor_type,
        "reviewed_by_api_key_id": api_key_id,
        "reviewed_by_label": (reviewer_label or reviewer_principal_id or "").strip(),
        "reviewed_at": now.isoformat(),
        "notifications": list(target.output_data.get("notifications") or []),
        **({"_commands": list(target.output_data["_commands"])} if target.output_data.get("_commands") else {}),
        **({"status_text": target.output_data["status_text"]} if target.output_data.get("status_text") else {}),
        **({"approval_mode": target.output_data["approval_mode"]} if target.output_data.get("approval_mode") else {}),
        **({"assignee_policy": target.output_data["assignee_policy"]} if target.output_data.get("assignee_policy") else {}),
        "_logs": logs[-40:],
        "_metrics": {"duration_ms": metrics.get("exec_duration_ms", 0), "wait_duration_ms": elapsed},
    }
    if effective_task_id:
        progress.approval_task_updates.append(
            {
                "task_id": effective_task_id,
                "status": "rejected" if reject else ("skipped" if skip else "approved"),
                "decision": decision_label,
                "decided_by_actor_type": reviewer_actor_type,
                "decided_by_principal_id": reviewer_principal_id,
                "decided_by_label": (reviewer_label or reviewer_principal_id or "").strip(),
                "decided_by_api_key_id": api_key_id,
                "comment": resolved_reason[:500],
                "values": dict(values),
                "attachment_file_ids": attachment_ids,
                "idempotency_key": idempotency_key,
                "decided_at": now,
            }
        )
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
                "business_outcome": "rejected",
                "last_review": {
                    "node_id": spec.id,
                    "task_id": effective_task_id,
                    "activation_seq": activation_seq,
                    "approved": False,
                    "decision": "rejected",
                    "reason": resolved_reason,
                    "attachments": normalized_attachments,
                    "attachment_ids": attachment_ids,
                    "reviewed_by": reviewer_principal_id,
                    "reviewed_by_actor_type": reviewer_actor_type,
                    "reviewed_by_api_key_id": api_key_id,
                    "reviewed_at": now.isoformat(),
                },
            }
        )
        progress.emit_event(
            "approval.completed",
            {
                "node_id": spec.id,
                "task_id": effective_task_id,
                "activation_seq": activation_seq,
                "decision": "rejected",
                "decided_by_actor_type": reviewer_actor_type,
                "decided_by_label": (reviewer_label or "")[:120],
                "comment_summary": resolved_reason[:240],
            },
            dedup_key=f"approval.completed:{effective_task_id or spec.id}:{activation_seq}",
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
    next_outputs = {
        **progress.run.outputs,
        "last_review": {
            "node_id": spec.id,
            "task_id": effective_task_id,
            "activation_seq": activation_seq,
            "approved": not reject,
            "decision": decision_label,
            "reason": resolved_reason,
            "reviewed_by": reviewer_principal_id,
            "reviewed_by_actor_type": reviewer_actor_type,
            "reviewed_by_api_key_id": api_key_id,
            "reviewed_at": now.isoformat(),
        },
    }
    if reject:
        next_outputs["business_outcome"] = "rejected"
    waiting = next((n.status for n in progress.nodes.values() if n.status in WAITING), None)
    still_running = any(n.status == Status.RUNNING for n in progress.nodes.values())
    has_runnable_downstream = any(
        e.source == spec.id
        and e.target in progress.nodes
        and progress.nodes[e.target].status in {Status.PENDING, Status.READY}
        for e in dsl.edges
    )
    if waiting and not still_running and not has_runnable_downstream:
        progress.update(status=waiting, outputs=next_outputs)
    else:
        progress.update(
            status=Status.RUNNING,
            outputs=next_outputs,
            fencing_token=progress.run.fencing_token + 1,
        )
        progress.queue_dispatch(reason=f"review_{decision_label}")
    progress.emit_event(
        "approval.completed",
        {
            "node_id": spec.id,
            "task_id": effective_task_id,
            "activation_seq": activation_seq,
            "decision": decision_label,
            "decided_by_actor_type": reviewer_actor_type,
            "decided_by_label": (reviewer_label or "")[:120],
            "comment_summary": resolved_reason[:240],
        },
        dedup_key=f"approval.completed:{effective_task_id or spec.id}:{activation_seq}",
    )
