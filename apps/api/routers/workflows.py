"""REST API for AI-native Workflows, immutable versions, durable runs, human reviews, and schedules."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, TenantCtxDep
from apps.api.views import public_fields
from packages.platform_core.domain.workflow_wire import short_version_hash, version_invoke_path, version_ref_slug
from packages.platform_core.domain.workflows import WorkflowScheduleType, WorkflowTriggerType

router = APIRouter(prefix="/api/v1", tags=["workflows"])


class CreateWorkflowRequest(BaseModel):
    workspace_id: str
    project_id: str | None = None
    visibility: str = "personal"
    dsl: dict[str, Any]
    source_conversation_id: str | None = None
    source_branch_id: str | None = None


class UpdateWorkflowDraftRequest(BaseModel):
    dsl: dict[str, Any]


class PatchWorkflowRequest(BaseModel):
    operations: list[dict[str, Any]] = Field(min_length=1)


class ValidateWorkflowRequest(BaseModel):
    dsl: dict[str, Any] | None = None


class StartWorkflowRunRequest(BaseModel):
    inputs: dict[str, Any] = Field(default_factory=dict)
    version_id: str | None = None
    trigger_type: WorkflowTriggerType = "manual"
    execute_inline: bool = False


class RunSingleNodeRequest(BaseModel):
    inputs: dict[str, Any] = Field(default_factory=dict)
    dsl: dict[str, Any] | None = None
    source_run_id: str | None = None


class HumanReviewResponseRequest(BaseModel):
    approved: bool = True
    action: str | None = None
    values: dict[str, Any] = Field(default_factory=dict)
    comment: str = ""
    reason: str = ""
    attachment_file_ids: list[str] = Field(default_factory=list, max_length=10)
    execute_inline: bool = False


class ResumeWorkflowRunRequest(BaseModel):
    retry_failed: bool = True
    execute_inline: bool = False


class RecoverNodeCredentialRequest(BaseModel):
    connector_id: str | None = None
    save_to_draft: bool = False
    execute_inline: bool = False


class PublishWorkflowRequest(BaseModel):
    name: str = ""


class UpdateWorkflowVersionRequest(BaseModel):
    name: str = ""


class CreateScheduleRequest(BaseModel):
    name: str = ""
    schedule_type: WorkflowScheduleType = "cron"
    cron_expr: str | None = None
    run_at: datetime | None = None
    timezone: str = "Asia/Shanghai"
    inputs: dict[str, Any] = Field(default_factory=dict)
    version_id: str | None = None


class UpdateScheduleRequest(BaseModel):
    status: str | None = None
    cron_expr: str | None = None
    timezone: str | None = None
    name: str | None = None


class PreviewScheduleRequest(BaseModel):
    cron_expr: str
    timezone: str = "Asia/Shanghai"


class ArchiveWorkflowRequest(BaseModel):
    archived: bool = True


class CreateWorkflowApiKeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    pinned_version_id: str | None = None
    scopes: list[str] | None = None
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


def _ser_workflow(wf: Any) -> dict[str, Any]:
    return public_fields(
        wf,
        "workflow_id tenant_id workspace_id project_id owner_principal_id visibility name description "
        "draft_dsl latest_version_num published_version_id source_conversation_id source_branch_id "
        "archived created_at updated_at",
    )


def _ser_version(ver: Any) -> dict[str, Any]:
    return public_fields(
        ver,
        "version_id workflow_id version_num name dsl dsl_hash created_by created_at",
        short_hash=short_version_hash(ver.dsl_hash),
        version_ref=version_ref_slug(ver.version_num, ver.dsl_hash),
        endpoint_path=version_invoke_path(ver.workflow_id, ver.version_num, ver.dsl_hash),
    )


def _ser_api_key(rec: Any, *, raw_key: str | None = None) -> dict[str, Any]:
    data = public_fields(
        rec,
        "api_key_id workflow_id pinned_version_id name key_prefix scopes created_by expires_at last_used_at revoked_at created_at",
    )
    if raw_key is not None:
        data["api_key"] = raw_key
    return data


def _ser_run(run: Any) -> dict[str, Any]:
    return public_fields(
        run,
        "workflow_run_id workflow_id version_id workspace_id principal_id trigger_type schedule_id status "
        "inputs outputs error_message fencing_token started_at completed_at created_at updated_at",
    )


def _ser_node_metrics(nr: Any) -> dict[str, Any] | None:
    if nr.status.value in {"PENDING", "READY", "SKIPPED"} and nr.attempt == 0:
        return None
    raw_out = nr.output_data if isinstance(nr.output_data, dict) else {}
    raw_metrics = raw_out.get("_metrics") if isinstance(raw_out.get("_metrics"), dict) else {}
    history = raw_out.get("_history")
    if not raw_metrics and nr.status.value == "SKIPPED" and isinstance(history, list) and history:
        last_hist = history[-1]
        if isinstance(last_hist, dict) and isinstance(last_hist.get("metrics"), dict):
            raw_metrics = last_hist["metrics"]
    metrics: dict[str, Any] = {}
    if isinstance(raw_metrics.get("duration_ms"), (int, float)):
        metrics["duration_ms"] = int(raw_metrics["duration_ms"])
    elif (
        nr.status.value != "SKIPPED"
        and nr.started_at is not None
        and nr.completed_at is not None
        and nr.node_type != "human_review"
    ):
        metrics["duration_ms"] = max(0, round((nr.completed_at - nr.started_at).total_seconds() * 1000))
    if isinstance(raw_metrics.get("exec_duration_ms"), (int, float)):
        metrics["exec_duration_ms"] = int(raw_metrics["exec_duration_ms"])
    if isinstance(raw_metrics.get("wait_duration_ms"), (int, float)):
        metrics["wait_duration_ms"] = int(raw_metrics["wait_duration_ms"])
    if isinstance(raw_metrics.get("waiting_since"), str):
        metrics["waiting_since"] = raw_metrics["waiting_since"]
    if isinstance(raw_metrics.get("result_count"), int):
        metrics["result_count"] = raw_metrics["result_count"]
    elif nr.node_type == "knowledge" and isinstance(raw_out.get("count"), int):
        metrics["result_count"] = raw_out["count"]
    if isinstance(raw_metrics.get("file_count"), int):
        metrics["file_count"] = raw_metrics["file_count"]
    if isinstance(raw_metrics.get("row_count"), int):
        metrics["row_count"] = raw_metrics["row_count"]
    if isinstance(raw_metrics.get("page_count"), int):
        metrics["page_count"] = raw_metrics["page_count"]
    if isinstance(raw_metrics.get("sheet_count"), int):
        metrics["sheet_count"] = raw_metrics["sheet_count"]
    if isinstance(raw_metrics.get("http_status"), int):
        metrics["http_status"] = raw_metrics["http_status"]
    elif nr.node_type == "http_request" and isinstance(raw_out.get("status_code"), int):
        metrics["http_status"] = raw_out["status_code"]
    if isinstance(raw_metrics.get("response_bytes"), int):
        metrics["response_bytes"] = raw_metrics["response_bytes"]
    if isinstance(raw_metrics.get("model"), str) and raw_metrics["model"]:
        metrics["model"] = raw_metrics["model"]
    if isinstance(raw_metrics.get("usage"), dict) and raw_metrics["usage"]:
        metrics["usage"] = dict(raw_metrics["usage"])
    if isinstance(history, list) and history:
        metrics["rounds"] = [
            {
                "attempt": int(h.get("attempt") or idx + 1),
                **({"metrics": h["metrics"]} if isinstance(h.get("metrics"), dict) else {}),
            }
            for idx, h in enumerate(history)
            if isinstance(h, dict)
        ]
    return metrics or None


def _normalize_persisted_logs(items: Any, default_ts: str) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        msg = str(item.get("message") or "").strip()
        if not msg:
            continue
        lvl = str(item.get("level") or "info")
        entry: dict[str, Any] = {
            "ts": str(item.get("ts") or default_ts),
            "level": lvl if lvl in {"info", "success", "warn", "error"} else "info",
            "message": msg,
        }
        if item.get("detail"):
            entry["detail"] = str(item["detail"])
        out.append(entry)
    return out


def _ser_node_logs(nr: Any, metrics: dict[str, Any] | None) -> list[dict[str, Any]]:
    raw_out = nr.output_data if isinstance(nr.output_data, dict) else {}
    default_ts = nr.started_at.isoformat() if nr.started_at else ""
    skip_ts = (
        (nr.updated_at or nr.created_at).isoformat()
        if (getattr(nr, "updated_at", None) or getattr(nr, "created_at", None))
        else default_ts
    )
    history_logs: list[dict[str, Any]] = []
    history = raw_out.get("_history")
    if isinstance(history, list):
        for h in history:
            if isinstance(h, dict) and isinstance(h.get("logs"), list):
                history_logs.extend(_normalize_persisted_logs(h["logs"], default_ts))
    current_logs = _normalize_persisted_logs(raw_out.get("_logs"), default_ts)
    if history_logs or current_logs:
        combined = history_logs + current_logs
        if nr.status.value == "SKIPPED" and not current_logs:
            combined.append(
                {
                    "ts": skip_ts,
                    "level": "info",
                    "message": f"第 {nr.attempt + 1} 轮上游条件未命中，本轮已跳过",
                }
            )
        return combined

    # Derive strictly factual lifecycle logs from persisted DB fields for earlier historical runs.
    if nr.status.value in {"PENDING", "READY"} and nr.attempt == 0:
        return []
    if nr.status.value == "SKIPPED" and nr.attempt == 0:
        return [{"ts": skip_ts, "level": "info", "message": "上游条件未命中，当前分支已跳过"}]
    logs: list[dict[str, Any]] = []
    start_ts = nr.started_at.isoformat() if nr.started_at else ""
    end_ts = nr.completed_at.isoformat() if nr.completed_at else start_ts
    input_keys = list(nr.inputs.keys()) if isinstance(nr.inputs, dict) else []
    logs.append(
        {
            "ts": start_ts,
            "level": "info",
            "message": f"开始执行节点（第 {max(1, nr.attempt)} 轮 · {nr.node_type}）",
            **({"detail": f"输入变量: {', '.join(str(k) for k in input_keys)}"} if input_keys else {}),
        }
    )
    if nr.node_type == "condition" and raw_out.get("branch"):
        logs.append(
            {
                "ts": end_ts,
                "level": "info",
                "message": f"条件路由命中分支：{raw_out.get('matched_label') or raw_out.get('branch')}",
            }
        )
    elif nr.node_type == "knowledge" and isinstance(raw_out.get("count"), int):
        logs.append(
            {
                "ts": end_ts,
                "level": "info",
                "message": f"知识检索命中 {raw_out['count']} 条片段",
                **({"detail": f"查询: {str(raw_out.get('query') or '')[:160]}"} if raw_out.get("query") else {}),
            }
        )
    elif nr.node_type == "llm" and metrics and metrics.get("model"):
        usage = metrics.get("usage") if isinstance(metrics.get("usage"), dict) else {}
        detail_parts = []
        if usage.get("input_tokens") is not None:
            detail_parts.append(f"输入 {usage['input_tokens']}")
        if usage.get("output_tokens") is not None:
            detail_parts.append(f"输出 {usage['output_tokens']}")
        if usage.get("total_tokens") is not None:
            detail_parts.append(f"总计 {usage['total_tokens']} tokens")
        logs.append(
            {
                "ts": end_ts,
                "level": "info",
                "message": f"模型 {metrics['model']} 响应完成",
                **({"detail": " · ".join(detail_parts)} if detail_parts else {}),
            }
        )
    elif nr.node_type == "output" and raw_out.get("filename"):
        logs.append({"ts": end_ts, "level": "info", "message": f"已生成成果文件：{raw_out['filename']}"})
    if nr.status.value == "FAILED":
        logs.append(
            {
                "ts": end_ts,
                "level": "error",
                "message": "节点执行失败",
                **({"detail": nr.error_message} if nr.error_message else {}),
            }
        )
    elif nr.status.value in {"WAITING_APPROVAL", "WAITING_INPUT"}:
        pi = nr.pending_interaction if isinstance(nr.pending_interaction, dict) else {}
        if pi.get("kind") == "credential_recovery":
            logs.append(
                {
                    "ts": end_ts,
                    "level": "warn",
                    "message": "节点已暂停，等待添加或刷新连接凭证",
                    **({"detail": str(pi.get("message"))} if pi.get("message") else {}),
                }
            )
        else:
            logs.append({"ts": end_ts, "level": "warn", "message": "节点已挂起，等待人工处理"})
    elif nr.status.value == "CANCELLED":
        logs.append(
            {
                "ts": end_ts,
                "level": "warn",
                "message": "节点已取消",
                **({"detail": nr.output_text[:200]} if nr.output_text else {}),
            }
        )
    elif nr.status.value == "COMPLETED":
        dur = metrics.get("duration_ms") if isinstance(metrics, dict) else None
        logs.append(
            {
                "ts": end_ts,
                "level": "success",
                "message": f"节点执行完成（耗时 {dur}ms）" if isinstance(dur, int) else "节点执行完成",
            }
        )
    return logs


def _ser_node_run(nr: Any) -> dict[str, Any]:
    metrics = _ser_node_metrics(nr)
    return public_fields(
        nr,
        "node_run_id workflow_run_id node_id node_type attempt status inputs output_text output_data "
        "artifact_ids agent_run_id runtime_thread_id pending_interaction error_message "
        "side_effect_committed started_at completed_at",
        metrics=metrics,
        logs=_ser_node_logs(nr, metrics),
    )


def _ser_schedule(sc: Any) -> dict[str, Any]:
    return public_fields(
        sc,
        "schedule_id workflow_id version_id workspace_id owner_principal_id execution_principal_id name "
        "schedule_type cron_expr run_at timezone inputs status last_run_id last_run_at next_run_at "
        "created_at updated_at",
    )


@router.get("/workflows")
def list_workflows(
    ctx: TenantCtxDep,
    container: ContainerDep,
    workspace_id: str | None = None,
    project_id: str | None = None,
    visibility: str | None = None,
    include_archived: bool = False,
) -> list[dict[str, Any]]:
    items = container.workflow_service.list_workflow_summaries(
        ctx,
        workspace_id=workspace_id,
        project_id=project_id,
        visibility=visibility,
        include_archived=include_archived,
    )
    return [
        {**_ser_workflow(item["workflow"]), **{k: v for k, v in item.items() if k != "workflow"}}
        for item in items
    ]


@router.post("/workflows", status_code=201)
def create_workflow(body: CreateWorkflowRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    raw_vis = (body.visibility or "").strip().lower()
    if raw_vis not in {"personal", "project", "tenant"}:
        raise HTTPException(status_code=400, detail="visibility must be 'personal', 'project', or 'tenant'")
    wf, report = container.workflow_service.create_workflow(
        ctx,
        workspace_id=body.workspace_id,
        project_id=body.project_id,
        visibility=raw_vis,  # type: ignore[arg-type]
        dsl=body.dsl,
        source_conversation_id=body.source_conversation_id,
        source_branch_id=body.source_branch_id,
    )
    return {**_ser_workflow(wf), "validation": report.to_dict()}


@router.get("/workflows/{workflow_id}")
def get_workflow(workflow_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    wf, versions, schedules = container.workflow_service.get_workflow_detail(ctx, workflow_id)
    return {
        **_ser_workflow(wf),
        "versions": [_ser_version(v) for v in versions],
        "schedules": [_ser_schedule(s) for s in schedules],
    }


@router.get("/workflows/{workflow_id}/tools")
def list_workflow_tools(workflow_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    wf = container.workflow_service.get_workflow(ctx, workflow_id)
    return container.workflow_service.list_workflow_tools(
        ctx, project_id=wf.project_id, visibility=wf.visibility
    )


@router.put("/workflows/{workflow_id}/draft")
def update_workflow_draft(workflow_id: str, body: UpdateWorkflowDraftRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    wf, report = container.workflow_service.update_draft(ctx, workflow_id, body.dsl)
    return {**_ser_workflow(wf), "validation": report.to_dict()}


@router.patch("/workflows/{workflow_id}/draft")
def patch_workflow_draft(workflow_id: str, body: PatchWorkflowRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    wf, report, changes = container.workflow_service.patch_workflow(ctx, workflow_id, body.operations)
    return {**_ser_workflow(wf), "validation": report.to_dict(), "changes": changes}


@router.post("/workflows/{workflow_id}/validate")
def validate_workflow(workflow_id: str, body: ValidateWorkflowRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    wf = container.workflow_service.get_workflow(ctx, workflow_id)
    _, report = container.workflow_service.validate_dsl(
        ctx,
        body.dsl if body.dsl is not None else wf.draft_dsl,
        visibility=wf.visibility,
        project_id=wf.project_id,
        current_workflow_id=workflow_id,
    )
    return report.to_dict()


@router.post("/workflows/{workflow_id}/publish", status_code=201)
def publish_workflow(
    workflow_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
    body: PublishWorkflowRequest | None = None,
) -> dict[str, Any]:
    ver = container.workflow_service.publish_workflow(ctx, workflow_id, name=body.name if body else "")
    return _ser_version(ver)


@router.get("/workflows/{workflow_id}/versions")
def list_workflow_versions(workflow_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    return [_ser_version(v) for v in container.workflow_service.list_versions(ctx, workflow_id)]


@router.patch("/workflows/{workflow_id}/versions/{version_id}")
def rename_workflow_version(
    workflow_id: str,
    version_id: str,
    body: UpdateWorkflowVersionRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    ver = container.workflow_service.rename_version(ctx, workflow_id, version_id, name=body.name)
    return _ser_version(ver)


@router.get("/workflows/{workflow_id}/api-keys")
def list_workflow_api_keys(workflow_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    return [_ser_api_key(k) for k in container.workflow_service.list_api_keys(ctx, workflow_id)]


@router.post("/workflows/{workflow_id}/api-keys", status_code=201)
def create_workflow_api_key(
    workflow_id: str,
    body: CreateWorkflowApiKeyRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    rec, raw_key = container.workflow_service.create_api_key(
        ctx,
        workflow_id,
        name=body.name,
        pinned_version_id=body.pinned_version_id,
        scopes=body.scopes,
        expires_in_days=body.expires_in_days,
    )
    return _ser_api_key(rec, raw_key=raw_key)


@router.delete("/workflows/{workflow_id}/api-keys/{api_key_id}")
def revoke_workflow_api_key(
    workflow_id: str,
    api_key_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    rec = container.workflow_service.revoke_api_key(ctx, workflow_id, api_key_id)
    return _ser_api_key(rec)


@router.post("/workflows/{workflow_id}/archive")
def archive_workflow(
    workflow_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
    archived: bool | None = None,
    body: ArchiveWorkflowRequest | None = None,
) -> dict[str, Any]:
    target_archived = archived if archived is not None else (body.archived if body is not None else True)
    wf = container.workflow_service.archive_workflow(ctx, workflow_id, archived=target_archived)
    return _ser_workflow(wf)


@router.post("/workflows/{workflow_id}/conversation")
def ensure_workflow_conversation(
    workflow_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    conversation_id, branch_id = container.workflow_service.ensure_workspace_conversation(ctx, workflow_id)
    return {
        "workflow_id": workflow_id,
        "conversation_id": conversation_id,
        "branch_id": branch_id,
    }


@router.post("/workflows/{workflow_id}/runs", status_code=201)
def start_workflow_run(workflow_id: str, body: StartWorkflowRunRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    run = container.workflow_service.start_run(
        ctx,
        workflow_id,
        inputs=body.inputs,
        version_id=body.version_id,
        trigger_type=body.trigger_type,
        execute_inline=body.execute_inline or body.trigger_type == "test",
    )
    _, nodes = container.workflow_service.get_run_detail(ctx, run.workflow_run_id)
    return {**_ser_run(run), "nodes": [_ser_node_run(n) for n in nodes]}


@router.post("/workflows/{workflow_id}/nodes/{node_id}/run")
def run_single_workflow_node(
    workflow_id: str,
    node_id: str,
    body: RunSingleNodeRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    nr = container.workflow_service.run_single_node(
        ctx,
        workflow_id,
        node_id,
        inputs=body.inputs,
        dsl_override=body.dsl,
        source_run_id=body.source_run_id,
    )
    return _ser_node_run(nr)


@router.get("/workflows/{workflow_id}/runs")
def list_workflow_runs(workflow_id: str, ctx: TenantCtxDep, container: ContainerDep, limit: int = 30) -> list[dict[str, Any]]:
    return [_ser_run(r) for r in container.workflow_service.list_runs(ctx, workflow_id, limit=limit)]


@router.get("/workflow-runs/{workflow_run_id}")
def get_workflow_run(workflow_run_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    run, nodes = container.workflow_service.get_run_detail(ctx, workflow_run_id)
    return {**_ser_run(run), "dsl_snapshot": run.dsl_snapshot, "nodes": [_ser_node_run(n) for n in nodes]}


@router.post("/workflow-runs/{workflow_run_id}/cancel")
def cancel_workflow_run(workflow_run_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    run = container.workflow_service.cancel_run(ctx, workflow_run_id)
    return _ser_run(run)


@router.post("/workflow-runs/{workflow_run_id}/resume")
def resume_workflow_run(workflow_run_id: str, body: ResumeWorkflowRunRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    run = container.workflow_service.resume_run(ctx, workflow_run_id, **body.model_dump())
    _, nodes = container.workflow_service.get_run_detail(ctx, run.workflow_run_id)
    return {**_ser_run(run), "nodes": [_ser_node_run(n) for n in nodes]}


@router.post("/workflow-runs/{workflow_run_id}/nodes/{node_id}/respond")
def respond_workflow_human_review(
    workflow_run_id: str,
    node_id: str,
    body: HumanReviewResponseRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    run = container.workflow_service.respond_human_review(ctx, workflow_run_id, node_id, **body.model_dump())
    _, nodes = container.workflow_service.get_run_detail(ctx, run.workflow_run_id)
    return {**_ser_run(run), "nodes": [_ser_node_run(n) for n in nodes]}


@router.post("/workflow-runs/{workflow_run_id}/nodes/{node_id}/recover-credential")
def recover_workflow_node_credential(
    workflow_run_id: str,
    node_id: str,
    body: RecoverNodeCredentialRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    res = container.workflow_service.recover_node_credential(ctx, workflow_run_id, node_id, **body.model_dump())
    _, nodes = container.workflow_service.get_run_detail(ctx, res["run"].workflow_run_id)
    return {
        **_ser_run(res["run"]),
        "nodes": [_ser_node_run(n) for n in nodes],
        "connector_id": res["connector_id"],
        "test_result": res["test_result"],
    }


@router.post("/workflows/{workflow_id}/schedules", status_code=201)
def create_workflow_schedule(workflow_id: str, body: CreateScheduleRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    sc = container.workflow_service.create_schedule(ctx, workflow_id, **body.model_dump())
    return _ser_schedule(sc)


@router.get("/workflow-schedules")
def list_workflow_schedules(ctx: TenantCtxDep, container: ContainerDep, workflow_id: str | None = None) -> list[dict[str, Any]]:
    return [_ser_schedule(s) for s in container.workflow_service.list_schedules(ctx, workflow_id=workflow_id)]


@router.post("/workflow-schedules/preview")
def preview_workflow_schedule(
    body: PreviewScheduleRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    _ = ctx
    try:
        next_at = container.workflow_service.preview_schedule(cron_expr=body.cron_expr, timezone=body.timezone)
        return {"valid": True, "next_run_at": next_at.isoformat()}
    except ValueError as exc:
        return {"valid": False, "next_run_at": None, "error": str(exc)}


@router.patch("/workflow-schedules/{schedule_id}")
def update_workflow_schedule(schedule_id: str, body: UpdateScheduleRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    sc = container.workflow_service.update_schedule(
        ctx,
        schedule_id,
        status=body.status,
        cron_expr=body.cron_expr,
        timezone=body.timezone,
        name=body.name,
    )
    return _ser_schedule(sc)


@router.delete("/workflow-schedules/{schedule_id}", status_code=204)
def delete_workflow_schedule(schedule_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    container.workflow_service.update_schedule_status(ctx, schedule_id, status="cancelled")
    return Response(status_code=204)
