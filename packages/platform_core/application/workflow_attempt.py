"""Claim one node, perform its work outside storage, then settle the same attempt."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from packages.platform_core.domain.conversations import RunConflictError
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext
from packages.platform_core.domain.workflow_execution import WAITING, apply_updates, node_context, node_log
from packages.platform_core.domain.workflow_masking import mask_node_logs, mask_text, mask_value
from packages.platform_core.domain.workflows import (
    TERMINAL_WORKFLOW_STATUSES,
    NodeRunRecord,
    UnsafeCodeError,
    WorkflowApprovalTaskRecord,
    WorkflowDSL,
    WorkflowNodeSpec,
    WorkflowProgress,
    WorkflowRunRecord,
    evaluate_safe_condition,
    resolve_templates,
)
from packages.platform_core.domain.workflows import WorkflowRunStatus as Status

CONTROLS = {"input", "condition", "merge"}
type NodeResult = tuple[str, dict[str, Any], list[str], str | None, dict[str, Any] | None, bool]


def control_result(
    run: WorkflowRunRecord, dsl: WorkflowDSL, spec: WorkflowNodeSpec, context: dict[str, Any],
    inputs: dict[str, Any], nodes: Sequence[NodeRunRecord], logs: list[dict[str, Any]],
) -> NodeResult:
    """Control nodes use only the immutable snapshot and local data. No external effects."""
    if spec.type == "input":
        logs.append(node_log("info", f"已加载工作流输入参数（{len(run.inputs)} 个字段）",
                             detail=", ".join(run.inputs) or "无显式入参"))
        return json.dumps(run.inputs, ensure_ascii=False), dict(run.inputs), [], None, None, False
    if spec.type == "condition":
        if not spec.cases:
            matched = evaluate_safe_condition(spec.expression, context)
            branch = "true" if matched else "false"
            logs.append(node_log("info", f"条件表达式求值结果：{branch}", detail=spec.expression))
            return branch, {"matched": matched, "branch": branch, "expression": spec.expression}, [], None, None, False
        for index, case in enumerate(spec.cases, 1):
            hit = evaluate_safe_condition(case.expression, context)
            label = case.label or case.id
            logs.append(node_log("info", f"评估分支 {label}（CASE {index}）：{'命中' if hit else '未命中'}", detail=case.expression))
            if hit:
                logs.append(node_log("success", f"条件路由流向：{label}"))
                data = {"matched": True, "branch": case.id, "matched_case": case.id, "matched_label": label}
                return case.id, data, [], None, None, False
        logs.append(node_log("info", "全部条件分支未命中，走默认 ELSE 分支"))
        return "else", {"matched": False, "branch": "else", "matched_case": None}, [], None, None, False
    if spec.type != "merge":
        raise ValueError("Only control nodes may execute during planning")
    parents = [e.source for e in dsl.edges if e.target == spec.id and e.edge_kind != "loop_back"]
    done = {n.node_id: n for n in nodes if n.status == Status.COMPLETED}
    cancelled = [n.node_id for n in nodes if n.node_id in parents and n.status == Status.CANCELLED]
    parts, data, artifacts = [], {}, []
    completed_branches: list[str] = []
    for key in parents:
        if node := done.get(key):
            completed_branches.append(key)
            data[key] = {"output": node.output_text, "data": node.output_data}
            artifacts.extend(node.artifact_ids)
            if node.output_text:
                parts.append(f"## {key}\n{node.output_text}")
    join_mode = spec.merge_join_mode or "all"
    data["_merge_meta"] = {
        "join_mode": join_mode,
        "matched_count": len(completed_branches),
        "total_branches": len(parents),
        "completed_branches": completed_branches,
        "cancelled_branches": cancelled,
    }
    data["join_mode"] = join_mode
    data["completed_branches"] = completed_branches
    data["cancelled_branches"] = cancelled
    logs.append(
        node_log(
            "info",
            f"汇合完成（模式 {join_mode.upper()} · 已完成 {len(completed_branches)}/{len(parents)} 分支"
            + (f" · 自动取消 {len(cancelled)} 分支" if cancelled else "")
            + "）",
            detail=", ".join(completed_branches) or None,
        )
    )
    return "\n\n".join(parts), data, list(dict.fromkeys(artifacts)), None, None, False


class NodeAttempt:
    def __init__(self, progress: WorkflowProgress, dsl: WorkflowDSL, spec: WorkflowNodeSpec):
        self.run, self.dsl, self.spec = progress.run, dsl, spec
        self.previous = progress.nodes[spec.id]
        number = self.previous.attempt + 1
        self.nodes = list(progress.nodes.values())
        needs_context = spec.type not in {"input", "merge"} or spec.input_mapping or spec.state_updates
        self.context = node_context(self.run, self.nodes, dsl, number) if needs_context else {}
        resolved = resolve_templates(spec.input_mapping, self.context) if spec.input_mapping else {}
        self.inputs = resolved if isinstance(resolved, dict) else {}
        now = datetime.now(UTC)
        self.logs = [node_log("info", f"开始执行节点（第 {number} 轮 · {spec.type}）",
                              detail=f"解析输入变量: {', '.join(self.inputs)}" if self.inputs else None, ts=now)]
        self.history = self.previous.output_data.get("_history")
        self.thread_id = self.previous.runtime_thread_id or f"wfth_{uuid4().hex[:16]}"
        stored_inputs, _ = mask_value(self.inputs, spec.masking_policy, scope="logs_and_trace")
        self.running = progress.change_node(
            spec.id, attempt=number, status=Status.RUNNING, started_at=now, completed_at=None,
            inputs=stored_inputs if isinstance(stored_inputs, dict) else self.inputs,
            output_text="", output_data=self._data({}), artifact_ids=[],
            runtime_thread_id=self.thread_id, pending_interaction=None, error_message=None,
        )

    def _data(self, data: dict[str, Any]) -> dict[str, Any]:
        if self.history:
            data["_history"] = self.history
        masked_logs, _ = mask_node_logs(self.logs[-40:], self.spec.masking_policy)
        data["_logs"] = masked_logs
        return data

    def perform(
        self,
        ctx: TenantContext,
        body: Callable[..., NodeResult] | None = None,
        *,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> NodeRunRecord:
        started = time.perf_counter()
        non_retryable = (AuthorizationError, ValueError, UnsafeCodeError, ResourceNotFoundError, RunConflictError)
        if body is None:
            max_attempts = 1
            backoff_base = 1
        else:
            rp = self.spec.retry_policy
            if self.spec.has_side_effect and not rp.retry_on_side_effect:
                max_attempts = 1
            else:
                max_attempts = max(1, min(5, int(rp.max_attempts or 1)))
            backoff_base = max(1, min(300, int(rp.backoff_seconds or 5)))

        retries_used = 0
        result: NodeResult | None = None
        for attempt_idx in range(1, max_attempts + 1):
            try:
                if body is None:
                    result = control_result(
                        self.run, self.dsl, self.spec, self.context, self.inputs, self.nodes, self.logs
                    )
                else:
                    result = body(
                        ctx,
                        run=self.run,
                        dsl=self.dsl,
                        spec=self.spec,
                        context=self.context,
                        resolved_inputs=self.inputs,
                        runtime_thread_id=self.thread_id,
                        node_runs=self.nodes,
                        node_logs=self.logs,
                        existing_node_run=self.previous,
                    )
                break
            except Exception as exc:  # noqa: BLE001 - retry transient failures per retry_policy
                if isinstance(exc, non_retryable) or attempt_idx >= max_attempts:
                    return self._failure(exc, round((time.perf_counter() - started) * 1000), retries_used=retries_used)
                retries_used += 1
                delay = min(30.0, float(backoff_base * attempt_idx))
                self.logs.append(
                    node_log(
                        "warn",
                        f"第 {attempt_idx}/{max_attempts} 次执行失败，{delay:g}s 后自动重试（{type(exc).__name__}）",
                        detail=str(exc)[:240],
                    )
                )
                sleep_fn(delay)
        assert result is not None
        ms = round((time.perf_counter() - started) * 1000)
        text, raw, artifacts, agent_id, wait, committed = result
        data = dict(raw)
        metrics = dict(data.get("_metrics") or {})
        if retries_used:
            metrics["retry_attempts"] = retries_used
        now = datetime.now(UTC)
        if wait is None and self.spec.masking_policy is not None and self.spec.masking_policy.enabled:
            masked_text, h_txt = mask_text(text, self.spec.masking_policy, scope="node_output")
            masked_data, h_dat = mask_value(data, self.spec.masking_policy, scope="node_output")
            if h_txt + h_dat > 0:
                text = masked_text
                if isinstance(masked_data, dict):
                    data = masked_data
                metrics["masked_output_hits"] = int(metrics.get("masked_output_hits") or 0) + h_txt + h_dat
                self.logs.append(
                    node_log("info", f"已对节点输出执行数据脱敏（命中 {h_txt + h_dat} 处）", ts=now)
                )
        if wait is not None:
            wait_kind = str(wait.get("kind") or "") if isinstance(wait, dict) else ""
            if wait_kind == "credential_recovery":
                status = Status.WAITING_INPUT
                message = "节点已暂停，等待添加或刷新连接凭证"
            elif wait_kind == "timer_wait":
                status = Status.WAITING_INPUT
                message = f"节点进入定时等待（触发时间：{wait.get('fire_at') or '待定'}）"
            elif wait_kind == "subworkflow_wait":
                status = (
                    Status.WAITING_APPROVAL
                    if str(wait.get("sub_status") or "") == Status.WAITING_APPROVAL.value
                    else Status.WAITING_INPUT
                )
                message = f"等待子工作流「{wait.get('sub_workflow_name') or wait.get('sub_workflow_id') or ''}」完成"
            elif wait_kind == "lease_convergence_wait":
                status = Status.WAITING_INPUT
                message = "等待共享资源租约状态收敛完成"
            elif wait_kind == "human_input" or self.spec.review_fields:
                status = Status.WAITING_INPUT
                message = "节点已挂起，等待人工补充信息"
            else:
                status = Status.WAITING_APPROVAL
                message = "节点已挂起，等待人工确认"
            self.logs.append(node_log("warn", message, ts=now))
            data["_metrics"] = {**metrics, "exec_duration_ms": ms, "waiting_since": now.isoformat()}
        else:
            status = Status.COMPLETED
            if self.spec.state_updates:
                self.logs.append(node_log("info", f"已写入共享状态字段：{', '.join(self.spec.state_updates)}", ts=now))
            self.logs.append(node_log("success", f"节点执行完成（耗时 {ms}ms）",
                                      detail=f"输出 {len(text)} 字符" if text else None, ts=now))
            data["_metrics"] = {"duration_ms": ms, **metrics}
        return replace(
            self.running, status=status, output_text=text, output_data=self._data(data), artifact_ids=artifacts,
            agent_run_id=agent_id or self.running.agent_run_id, pending_interaction=wait,
            side_effect_committed=committed or self.running.side_effect_committed,
            completed_at=now if wait is None else None, updated_at=now,
        )

    def _failure(self, exc: Exception, ms: int, *, retries_used: int = 0) -> NodeRunRecord:
        now = datetime.now(UTC)
        raw_message = str(exc)[:400] or type(exc).__name__
        message, _ = mask_text(raw_message, self.spec.masking_policy, scope="logs_and_trace")
        self.logs.append(node_log("error", f"执行异常（耗时 {ms}ms）：{type(exc).__name__}", detail=message, ts=now))
        policy = "fail" if isinstance(exc, AuthorizationError) else self.spec.failure_policy.on_error
        data: dict[str, Any] = {"_metrics": {"duration_ms": ms, **({"retry_attempts": retries_used} if retries_used else {})}}
        status, text = Status.FAILED, ""
        if policy == "skip":
            status = Status.SKIPPED
            self.logs.append(node_log("warn", "按失败策略跳过此节点（on_error=skip）", ts=now))
        elif policy == "fallback":
            fallback = self.spec.failure_policy.fallback_value
            status, text = Status.COMPLETED, str(fallback if fallback is not None else "")
            self.logs.append(node_log("warn", "按失败策略返回兜底输出（on_error=fallback）", ts=now))
            data.update(fallback=True, value=fallback, error=message)
        return replace(self.running, status=status, output_text=text, output_data=self._data(data),
                       error_message=message, completed_at=now, updated_at=now)

    def commit(self, progress: WorkflowProgress, result: NodeRunRecord) -> NodeRunRecord:
        current = progress.nodes[self.spec.id]
        if (progress.expired(self.run.fencing_token) or progress.run.status in TERMINAL_WORKFLOW_STATUSES
                or current.attempt != self.running.attempt or current.status != Status.RUNNING):
            return current
        if result.status == Status.COMPLETED:
            apply_updates(progress, self.dsl, self.spec, self.context, result)
            progress.nodes[current.node_id] = result
            return result
        if result.status in WAITING and self.spec.type == "human_review":
            now = datetime.now(UTC)
            activation_seq = max(1, int(result.attempt or 1))
            pending = dict(result.pending_interaction or {})
            task_id = str(pending.get("task_id") or "").strip() or f"wft_{uuid4().hex[:20]}"
            pending["task_id"] = task_id
            pending["activation_seq"] = activation_seq
            pending["node_id"] = self.spec.id
            allowed_actions = ["approve", "reject"]
            if self.spec.allow_skip:
                allowed_actions.append("skip")
            if self.spec.review_fields:
                allowed_actions.append("submit")
            pending["allowed_actions"] = allowed_actions
            result = replace(result, pending_interaction=pending)
            progress.nodes[current.node_id] = result
            other_running = any(
                n.node_id != current.node_id and n.status == Status.RUNNING
                for n in progress.nodes.values()
            )
            if not other_running and progress.run.status != result.status:
                progress.update(status=result.status)
            else:
                progress.update()
            progress.pending_approval_tasks.append(
                WorkflowApprovalTaskRecord(
                    task_id=task_id,
                    tenant_id=progress.run.tenant_id,
                    workflow_id=progress.run.workflow_id,
                    workflow_run_id=progress.run.workflow_run_id,
                    environment=progress.run.environment,
                    deployment_id=progress.run.deployment_id,
                    application_id=progress.run.application_id,
                    node_id=self.spec.id,
                    activation_seq=activation_seq,
                    run_revision=progress.run.revision,
                    revision=1,
                    status="pending",
                    title=str(self.spec.title or self.spec.id),
                    prompt=str(pending.get("prompt") or self.spec.review_prompt or "")[:2000],
                    allowed_actions=allowed_actions,
                    candidate_principal_ids=list(self.spec.reviewer_principal_ids or []),
                    candidate_roles=list(self.spec.reviewer_roles or []),
                    review_fields=list(self.spec.review_fields or []),
                    created_at=now,
                    updated_at=now,
                )
            )
            progress.emit_event(
                "approval.created",
                {
                    "task_id": task_id,
                    "node_id": self.spec.id,
                    "title": str(self.spec.title or self.spec.id),
                    "activation_seq": activation_seq,
                    "status": result.status.value,
                    "allowed_actions": allowed_actions,
                },
                dedup_key=f"approval.created:{task_id}",
            )
            return result
        if result.status in WAITING and self.spec.type != "human_review":
            progress.nodes[current.node_id] = result
            other_running = any(
                n.node_id != current.node_id and n.status == Status.RUNNING
                for n in progress.nodes.values()
            )
            if not other_running and progress.run.status != result.status:
                progress.update(status=result.status)
            else:
                progress.update()
            pending = dict(result.pending_interaction or {})
            wait_kind = str(pending.get("kind") or "")
            if wait_kind == "timer_wait":
                progress.emit_event(
                    "timer.scheduled",
                    {
                        "node_id": self.spec.id,
                        "fire_at": pending.get("fire_at"),
                        "delay_seconds": pending.get("delay_seconds"),
                    },
                    dedup_key=f"timer.scheduled:{progress.run.workflow_run_id}:{self.spec.id}:{result.attempt}",
                )
            elif wait_kind == "subworkflow_wait":
                progress.emit_event(
                    "subworkflow.waiting",
                    {
                        "node_id": self.spec.id,
                        "sub_run_id": pending.get("sub_run_id"),
                        "sub_workflow_id": pending.get("sub_workflow_id"),
                        "sub_status": pending.get("sub_status"),
                    },
                    dedup_key=f"subworkflow.waiting:{progress.run.workflow_run_id}:{self.spec.id}:{pending.get('sub_run_id')}",
                )
            return result
        progress.nodes[current.node_id] = result
        return result
