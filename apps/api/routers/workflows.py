"""REST API for AI-native Workflows, immutable versions, durable runs, human reviews, and schedules."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, TenantCtxDep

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
    trigger_type: str = "manual"
    execute_inline: bool = False


class HumanReviewResponseRequest(BaseModel):
    approved: bool = True
    action: str | None = None
    values: dict[str, Any] = Field(default_factory=dict)
    comment: str = ""
    execute_inline: bool = False


class ResumeWorkflowRunRequest(BaseModel):
    retry_failed: bool = True
    execute_inline: bool = False


class CreateScheduleRequest(BaseModel):
    name: str = ""
    schedule_type: str = "cron"
    cron_expr: str | None = None
    run_at: datetime | None = None
    timezone: str = "Asia/Shanghai"
    inputs: dict[str, Any] = Field(default_factory=dict)
    version_id: str | None = None


class UpdateScheduleRequest(BaseModel):
    status: str


class ArchiveWorkflowRequest(BaseModel):
    archived: bool = True


def _ser_workflow(wf: Any) -> dict[str, Any]:
    return {
        "workflow_id": wf.workflow_id,
        "tenant_id": wf.tenant_id,
        "workspace_id": wf.workspace_id,
        "project_id": wf.project_id,
        "owner_principal_id": wf.owner_principal_id,
        "visibility": wf.visibility,
        "name": wf.name,
        "description": wf.description,
        "draft_dsl": wf.draft_dsl,
        "latest_version_num": wf.latest_version_num,
        "published_version_id": wf.published_version_id,
        "source_conversation_id": wf.source_conversation_id,
        "source_branch_id": wf.source_branch_id,
        "archived": wf.archived,
        "created_at": wf.created_at.isoformat(),
        "updated_at": wf.updated_at.isoformat(),
    }


def _ser_version(ver: Any) -> dict[str, Any]:
    return {
        "version_id": ver.version_id,
        "workflow_id": ver.workflow_id,
        "version_num": ver.version_num,
        "dsl": ver.dsl,
        "dsl_hash": ver.dsl_hash,
        "created_by": ver.created_by,
        "created_at": ver.created_at.isoformat(),
    }


def _ser_run(run: Any) -> dict[str, Any]:
    return {
        "workflow_run_id": run.workflow_run_id,
        "workflow_id": run.workflow_id,
        "version_id": run.version_id,
        "workspace_id": run.workspace_id,
        "principal_id": run.principal_id,
        "trigger_type": run.trigger_type,
        "schedule_id": run.schedule_id,
        "status": run.status.value,
        "inputs": run.inputs,
        "outputs": run.outputs,
        "error_message": run.error_message,
        "fencing_token": run.fencing_token,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "created_at": run.created_at.isoformat(),
        "updated_at": run.updated_at.isoformat(),
    }


def _ser_node_run(nr: Any) -> dict[str, Any]:
    return {
        "node_run_id": nr.node_run_id,
        "workflow_run_id": nr.workflow_run_id,
        "node_id": nr.node_id,
        "node_type": nr.node_type,
        "attempt": nr.attempt,
        "status": nr.status.value,
        "inputs": nr.inputs,
        "output_text": nr.output_text,
        "output_data": nr.output_data,
        "artifact_ids": nr.artifact_ids,
        "agent_run_id": nr.agent_run_id,
        "runtime_thread_id": nr.runtime_thread_id,
        "pending_interaction": nr.pending_interaction,
        "error_message": nr.error_message,
        "side_effect_committed": nr.side_effect_committed,
        "started_at": nr.started_at.isoformat() if nr.started_at else None,
        "completed_at": nr.completed_at.isoformat() if nr.completed_at else None,
    }


def _ser_schedule(sc: Any) -> dict[str, Any]:
    return {
        "schedule_id": sc.schedule_id,
        "workflow_id": sc.workflow_id,
        "version_id": sc.version_id,
        "workspace_id": sc.workspace_id,
        "owner_principal_id": sc.owner_principal_id,
        "execution_principal_id": sc.execution_principal_id,
        "name": sc.name,
        "schedule_type": sc.schedule_type,
        "cron_expr": sc.cron_expr,
        "run_at": sc.run_at.isoformat() if sc.run_at else None,
        "timezone": sc.timezone,
        "inputs": sc.inputs,
        "status": sc.status,
        "last_run_id": sc.last_run_id,
        "last_run_at": sc.last_run_at.isoformat() if sc.last_run_at else None,
        "next_run_at": sc.next_run_at.isoformat() if sc.next_run_at else None,
        "created_at": sc.created_at.isoformat(),
        "updated_at": sc.updated_at.isoformat(),
    }


@router.get("/workflows")
def list_workflows(
    ctx: TenantCtxDep,
    container: ContainerDep,
    workspace_id: str | None = None,
    include_archived: bool = False,
) -> list[dict[str, Any]]:
    items = container.workflow_service.list_workflow_summaries(
        ctx, workspace_id=workspace_id, include_archived=include_archived
    )
    return [
        {
            **_ser_workflow(item["workflow"]),
            "definition_status": item["definition_status"],
            "node_count": item["node_count"],
            "schedule_status": item["schedule_status"],
            "trigger_type": item["trigger_type"],
            "cron_expr": item["cron_expr"],
            "next_run_at": item["next_run_at"],
            "latest_run_id": item["latest_run_id"],
            "latest_run_status": item["latest_run_status"],
            "latest_run_at": item["latest_run_at"],
            "active_run_count": item["active_run_count"],
            "waiting_human_count": item["waiting_human_count"],
        }
        for item in items
    ]


@router.post("/workflows", status_code=201)
def create_workflow(body: CreateWorkflowRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    vis = "tenant" if body.visibility == "tenant" else "personal"
    wf, report = container.workflow_service.create_workflow(
        ctx,
        workspace_id=body.workspace_id,
        project_id=body.project_id,
        visibility=vis,
        dsl=body.dsl,
        source_conversation_id=body.source_conversation_id,
        source_branch_id=body.source_branch_id,
    )
    return {**_ser_workflow(wf), "validation": report.to_dict()}


@router.get("/workflows/{workflow_id}")
def get_workflow(workflow_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    wf = container.workflow_service.get_workflow(ctx, workflow_id)
    versions = container.workflow_service.list_versions(ctx, workflow_id)
    schedules = container.workflow_service.list_schedules(ctx, workflow_id=workflow_id)
    return {
        **_ser_workflow(wf),
        "versions": [_ser_version(v) for v in versions],
        "schedules": [_ser_schedule(s) for s in schedules],
    }


@router.get("/workflows/{workflow_id}/tools")
def list_workflow_tools(workflow_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    container.workflow_service.get_workflow(ctx, workflow_id)
    return container.workflow_service.list_workflow_tools(ctx)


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
    _, report = container.workflow_service.validate_dsl(ctx, body.dsl if body.dsl is not None else wf.draft_dsl)
    return report.to_dict()


@router.post("/workflows/{workflow_id}/publish", status_code=201)
def publish_workflow(workflow_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    ver = container.workflow_service.publish_workflow(ctx, workflow_id)
    return _ser_version(ver)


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
    trig = body.trigger_type if body.trigger_type in {"manual", "schedule", "test"} else "manual"
    run = container.workflow_service.start_run(
        ctx,
        workflow_id,
        inputs=body.inputs,
        version_id=body.version_id,
        trigger_type=trig,
        execute_inline=body.execute_inline or trig == "test",
    )
    _, nodes = container.workflow_service.get_run_detail(ctx, run.workflow_run_id)
    return {**_ser_run(run), "nodes": [_ser_node_run(n) for n in nodes]}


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
    run = container.workflow_service.resume_run(ctx, workflow_run_id, retry_failed=body.retry_failed, execute_inline=body.execute_inline)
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
    run = container.workflow_service.respond_human_review(
        ctx,
        workflow_run_id,
        node_id,
        approved=body.approved,
        action=body.action,
        values=body.values,
        comment=body.comment,
        execute_inline=body.execute_inline,
    )
    _, nodes = container.workflow_service.get_run_detail(ctx, run.workflow_run_id)
    return {**_ser_run(run), "nodes": [_ser_node_run(n) for n in nodes]}


@router.post("/workflows/{workflow_id}/schedules", status_code=201)
def create_workflow_schedule(workflow_id: str, body: CreateScheduleRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    st = body.schedule_type if body.schedule_type in {"once", "cron", "interval"} else "cron"
    sc = container.workflow_service.create_schedule(
        ctx,
        workflow_id,
        name=body.name,
        schedule_type=st,
        cron_expr=body.cron_expr,
        run_at=body.run_at,
        timezone=body.timezone,
        inputs=body.inputs,
        version_id=body.version_id,
    )
    return _ser_schedule(sc)


@router.get("/workflow-schedules")
def list_workflow_schedules(ctx: TenantCtxDep, container: ContainerDep, workflow_id: str | None = None) -> list[dict[str, Any]]:
    return [_ser_schedule(s) for s in container.workflow_service.list_schedules(ctx, workflow_id=workflow_id)]


@router.patch("/workflow-schedules/{schedule_id}")
def update_workflow_schedule(schedule_id: str, body: UpdateScheduleRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    sc = container.workflow_service.update_schedule_status(ctx, schedule_id, status=body.status)
    return _ser_schedule(sc)
