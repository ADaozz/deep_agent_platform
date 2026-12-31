"""Model selection, run requests and commands."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, TenantCtxDep
from apps.api.views import public_fields
from packages.platform_core.domain.conversations import RunCommandType

router = APIRouter()


class StartRunRequest(BaseModel):
    expected_version: int | None = Field(default=None, ge=1)
    knowledge_space_id: str | None = Field(default=None, min_length=1, max_length=64)
    prompt: str = ""
    attachment_ids: list[str] = Field(default_factory=list)
    model_id: str | None = None
    permission_mode: str | None = None
    reasoning_effort: str | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class RetryRunRequest(BaseModel):
    expected_version: int | None = Field(default=None, ge=1)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class RunCommandRequest(BaseModel):
    expected_version: int | None = Field(default=None, ge=1)
    command_type: RunCommandType
    idempotency_key: str = Field(min_length=1, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)


class HumanInputSubmissionRequest(BaseModel):
    expected_version: int | None = Field(default=None, ge=1)
    values: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, str] | None = None


def _serialize_run(run: Any) -> dict[str, Any]:
    return public_fields(
        run,
        "run_id tenant_id conversation_id branch_id status model_id permission_mode reasoning_effort "
        "prompt_text output_text error_message created_at started_at completed_at updated_at",
        pending_interaction=dict(run.pending_interaction) if run.pending_interaction else None,
    )


@router.get("/models")
def list_models(ctx: TenantCtxDep, container: ContainerDep, project_id: str | None = None) -> list[dict[str, Any]]:
    return [
        public_fields(m, "model_id label provider description supports_vision")
        for m in container.agent_run_service.list_models(ctx, project_id)
    ]


@router.post("/branches/{branch_id}/runs", status_code=202)
def start_branch_run(
    branch_id: str,
    body: StartRunRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    run = container.agent_run_service.start_run(ctx, branch_id=branch_id, **body.model_dump())
    return _serialize_run(run)


@router.get("/branches/{branch_id}/runs")
def list_branch_runs(branch_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    return [_serialize_run(r) for r in container.agent_run_service.list_runs_for_branch(ctx, branch_id)]


@router.get("/runs/{run_id}")
def get_run(run_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    return _serialize_run(container.agent_run_service.get_run(ctx, run_id))


@router.post("/runs/{run_id}/commands", status_code=202)
def post_run_command(
    run_id: str,
    body: RunCommandRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    cmd = container.agent_run_service.submit_command(ctx, run_id=run_id, **body.model_dump())
    return public_fields(cmd, "command_id run_id command_type status")


@router.post("/runs/{run_id}/retry", status_code=202)
def retry_run_endpoint(
    run_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
    body: RetryRunRequest | None = None,
) -> dict[str, Any]:
    """Retry or checkpoint-resume the branch's latest FAILED run without duplicating the user turn."""
    run, resume_after_sequence = container.agent_run_service.retry_run(
        ctx,
        run_id=run_id,
        idempotency_key=body.idempotency_key if body else None,
        expected_version=body.expected_version if body else None,
    )
    return _serialize_run(run) | {"resume_after_sequence": resume_after_sequence}


@router.post("/runs/{run_id}/human-input", status_code=202)
def submit_human_input(
    run_id: str,
    body: HumanInputSubmissionRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
    response: Response,
) -> dict[str, Any]:
    """Dedicated, non-persisted channel for structured human input and isolated secrets."""
    container.agent_run_service.submit_human_input_secure(ctx, run_id=run_id, **body.model_dump())
    response.headers["Cache-Control"] = "no-store"
    return {"run_id": run_id, "status": "accepted"}
