"""Derive assignment outcomes from committed Runs, not coordinator or executor prose."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from packages.contracts.runtime import SESSION_BUDGET_EXHAUSTED
from packages.platform_core.application.group_blocks import result_descriptors
from packages.platform_core.domain.group_execution import TERMINAL, reference_id
from packages.platform_core.domain.groups import GroupRecord, GroupTaskRecord
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext
from packages.platform_core.domain.workflows import TERMINAL_WORKFLOW_STATUSES

if TYPE_CHECKING:
    from packages.platform_core.application.group_service import GroupService


_PUBLIC_REASONS = {
    "budget_exhausted": "本轮执行预算已用尽",
    "run_failed": "执行中断",
    "worker_lost": "执行连接中断，结果待核实",
    "workflow_failed": "流程执行失败",
    "conflict": "资源版本已变化",
    "blocked": "操作受限",
    "requires_user": "操作需要本人确认",
    "prerequisite": "前置任务未通过核验，后续步骤已停止",
}


class ExecutionResults:
    def __init__(self, groups: GroupService):
        self.groups = groups

    def stop(
        self, ctx: TenantContext, task: GroupTaskRecord, status: str, reason: str, *, expected_version: int | None = None,
        command_id: str | None = None,
    ) -> bool:
        if reason == "user_cancelled" and (expected_version is None or task.run_id):
            raise AuthorizationError("Queued session control requires a version")
        return self.groups.execution_store.settle(ctx, task, status, {
            "status": status.lower(), "verification": [], "warnings": [reason], "requires_user_action": False,
            **({"command_id": command_id} if command_id else {}),
        }, valid_output=False, expected_version=expected_version)

    def _cancel_workflows(self, ctx, group, task) -> None:
        service = self.groups._agent_runs._workflow_service
        for ref in task.payload.get("resources", {}).values():
            if ref["type"] != "workflow_run" or ref.get("action") == "located":
                continue
            linked = service.get_run(ctx, ref["id"])
            if linked.status in TERMINAL_WORKFLOW_STATUSES:
                continue
            auth = linked.dsl_snapshot["metadata"]["execution_auth"]
            if (linked.tenant_id != ctx.tenant_id or linked.principal_id != ctx.principal_id
                    or linked.workspace_id != group.workspace_id or linked.workflow_id != ref["workflow_id"]
                    or auth["execution_source"] != "group" or auth["parent_run_id"] != task.run_id
                    or auth["parent_conversation_id"] != task.managed_conversation_id
                    or auth["parent_branch_id"] != task.managed_branch_id or auth["parent_agent_id"] != task.owner_agent_id
                    or auth["caller_project_id"] != group.project_id):
                raise AuthorizationError("Workflow cancellation outside the assignment")
            service.cancel_run(ctx, linked.workflow_run_id)

    def collect(self, ctx: TenantContext, group: GroupRecord, task: GroupTaskRecord, *, stopping: bool = False) -> bool:
        run = self.groups._agent_runs._runs.get_run(ctx, task.run_id)
        if not run or (run.tenant_id, run.principal_id, run.conversation_id, run.branch_id) != (
            ctx.tenant_id, ctx.principal_id, task.managed_conversation_id, task.managed_branch_id,
        ):
            raise AuthorizationError("Run does not belong to this assignment")
        if run.status.value == "CLEANUP_PENDING":
            return self.groups.execution_store.settle(ctx, task, "FAILED", {
                "status": "unverified", "verification": [], "warnings": ["worker_lost"], "requires_user_action": True,
            }, valid_output=False)
        if not run.completed_at or run.status.value not in TERMINAL:
            return False
        stopping = stopping or bool(task.payload.get("cancel_command")) or run.status.value == "CANCELLED"
        if stopping:
            self._cancel_workflows(ctx, group, task)
        verified = []
        warnings = set(task.payload.get("warnings", {}))
        if run.status.value == "FAILED" and run.error_message == SESSION_BUDGET_EXHAUSTED:
            warnings.add("budget_exhausted")
        elif run.status.value != "COMPLETED":
            warnings.add("run_" + run.status.value.lower())
        refs = task.payload.get("resources", {})
        for key, ref in refs.items():
            if ref.get("action") == "located":
                continue
            try:
                block = self.groups.blocks.resource(ctx, group, task, ref)
            except (PermissionError, LookupError):
                warnings.add("unavailable")
                continue
            if block["type"] == "workflow_run":
                if block["status"] in {"cancelled", "failed", "skipped"}:
                    warnings.add("workflow_" + block["status"])
                elif block["status"] != "completed":
                    if run.status.value == "COMPLETED":
                        return False
                    warnings.add("workflow_unresolved")
                else:
                    verified.append(key)
            elif block.get("status") == "changed":
                warnings.add("conflict")
            elif ref.get("verified") is True and ref.get("action") in {"created", "updated", "validated"}:
                verified.append(key)
            else:
                warnings.add("unverified")
        cancelled = run.status.value == "CANCELLED" or (stopping and "workflow_cancelled" in warnings)
        expected = task.payload["expected_output"]
        matches = any(
            expected in {"resource", refs[key]["type"]}
            and (expected != "file" or refs[key].get("action") == "created")
            for key in verified
        )
        analysis = expected == "analysis" and bool(run.output_text.strip())
        valid_output = not warnings and (matches or analysis)
        if cancelled:
            outcome = "cancelled"
        elif warnings:
            outcome = "partial_success" if verified else "failed"
        elif analysis:
            outcome = "analysis_ready"
        else:
            outcome = "verified" if matches else "unverified"
        result = {
            "status": outcome, "verification": verified, "warnings": sorted(warnings),
            "requires_user_action": bool({"requires_user", "conflict", "workflow_unresolved"} & warnings),
        }
        status = "CANCELLED" if cancelled else "FAILED" if warnings else "COMPLETED"
        return self.groups.execution_store.settle(
            ctx, task, status, result, valid_output=valid_output,
        )

    def report(self, ctx: TenantContext, group: GroupRecord, root: GroupTaskRecord, tasks: list[GroupTaskRecord]) -> bool:
        if not tasks or root.status not in TERMINAL or any(t.status not in TERMINAL for t in tasks):
            return False
        agent = self.groups._repo.get_agent(ctx, root.owner_agent_id)
        if not agent or agent.group_id != group.group_id:
            return False
        counts = Counter(t.payload.get("result", {}).get("status", t.status.lower()) for t in tasks)
        descriptions = {
            "verified": "项已核验", "analysis_ready": "项分析可在会话中查看", "unverified": "项执行结束，结果待核实", "partial_success": "项部分完成",
            "failed": "项失败", "cancelled": "项已取消",
        }
        lines = [f"{counts[state]} {label}" for state, label in descriptions.items() if counts[state]]
        text = "，".join(lines) + "。"
        warnings = {w for t in tasks for w in t.payload.get("result", {}).get("warnings", [])}
        reasons = [label for key, label in _PUBLIC_REASONS.items() if key in warnings]
        if reasons:
            text += "，".join(reasons[:3]) + "。"
        if any(t.payload.get("result", {}).get("requires_user_action") for t in tasks):
            text += "请在执行会话中确认。"
        elif counts["failed"] or counts["partial_success"]:
            text += "请在执行会话中查看未完成项。"
        saved, _, _ = self.groups._messages.append(
            ctx, group, agent, text, reply_to=root.trigger_message_id, blocks=result_descriptors(tasks),
            node_id=reference_id("msg", root.task_id, "report"), report_for=root.task_id,
        )
        return saved is not None
