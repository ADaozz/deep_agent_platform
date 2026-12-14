"""Phase 2 Web Agent, SSE Presentation Stream, Control Commands, Library Files & Artifacts API (`/api/v1`)."""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote

import jwt
from fastapi import APIRouter, BackgroundTasks, File, Form, Header, HTTPException, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, TenantCtxDep
from packages.contracts.runtime import MemoryPolicy, PlatformRunStatus
from packages.platform_core.adapters.artifacts.libreoffice_preview import LibreOfficePreviewAdapter
from packages.platform_core.application.agent_run_service import serialize_presentation_event
from packages.platform_core.domain.conversations import GraphNode, RunCommandType
from packages.runtime_adapter.event_projector import extract_run_telemetry, project_run_trace

router = APIRouter(prefix="/api/v1", tags=["v1-agent"])

dev_router = APIRouter(prefix="/api/v1", tags=["development"])

_SSE_TERMINAL_STATES = frozenset(
    {
        PlatformRunStatus.COMPLETED,
        PlatformRunStatus.FAILED,
        PlatformRunStatus.CANCELLED,
        PlatformRunStatus.WAITING_APPROVAL,
        PlatformRunStatus.WAITING_INPUT,
        PlatformRunStatus.PAUSED,
        PlatformRunStatus.CLEANUP_PENDING,
    }
)


class DevTokenRequest(BaseModel):
    email: str = Field(default="dev@deep-agent.local", min_length=3)
    display_name: str = Field(default="Developer", min_length=1)


class MemoryPolicyPayload(BaseModel):
    global_read: bool = True
    global_write: bool = True
    archive_recall: bool = True
    project_memory: bool = True

    def to_policy(self) -> MemoryPolicy:
        return MemoryPolicy(
            global_read=self.global_read,
            global_write=self.global_write,
            archive_recall=self.archive_recall,
            project_memory=self.project_memory,
            base_library_search=True,
        )


def _serialize_memory_policy(policy: MemoryPolicy) -> dict[str, bool]:
    return {
        "global_read": policy.global_read,
        "global_write": policy.global_write,
        "archive_recall": policy.archive_recall,
        "project_memory": policy.project_memory,
        "base_library_search": policy.base_library_search,
    }


class CreateConversationRequest(BaseModel):
    workspace_id: str = Field(min_length=1)
    title: str = "New Conversation"
    model_id: str = "default"
    permission_mode: str = "ask"
    project_id: str | None = None
    memory_policy: MemoryPolicyPayload | None = None


class UpdateConversationRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    project_id: str | None = None
    status: Literal["active", "archived"] | None = None


class CompareRequest(BaseModel):
    branches: list[str] = Field(min_length=1, max_length=16)


class ReferenceRequest(BaseModel):
    target_head: str = Field(min_length=1, max_length=128)
    sources: dict[str, str] = Field(min_length=1, max_length=16)


class PrepareConvergenceRequest(BaseModel):
    mode: str = Field(default="synthesis", pattern="^(reference|synthesis|adopt|apply)$")
    source_branch_ids: list[str] = Field(min_length=1, max_length=20)
    summary: str = Field(default="", max_length=8000)


class CommitConvergenceRequest(BaseModel):
    summary: str = Field(default="", max_length=8000)
    conflict_resolutions: dict[str, str] = Field(default_factory=dict)


class UpdateBranchRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    archived: bool | None = None


class ForkRequest(BaseModel):
    node_id: str = Field(min_length=1, max_length=128)
    name: str = Field(default="", max_length=80)


class StartRunRequest(BaseModel):
    knowledge_space_id: str | None = Field(default=None, min_length=1, max_length=64)
    prompt: str = ""
    attachment_ids: list[str] = Field(default_factory=list)
    model_id: str | None = None
    permission_mode: str | None = None
    reasoning_effort: str | None = None


class RunCommandRequest(BaseModel):
    command_type: RunCommandType
    idempotency_key: str = Field(min_length=1, max_length=128)
    payload: dict[str, Any] = Field(default_factory=dict)


class ApprovalDecisionsRequest(BaseModel):
    idempotency_key: str = Field(min_length=1, max_length=128)
    decisions: list[dict[str, Any]] = Field(min_length=1)


class HumanInputSubmissionRequest(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    secrets: dict[str, str] | None = None


def _serialize_run(run: Any) -> dict[str, Any]:
    return {
        "run_id": run.run_id,
        "tenant_id": run.tenant_id,
        "conversation_id": run.conversation_id,
        "branch_id": run.branch_id,
        "status": run.status.value,
        "model_id": run.model_id,
        "permission_mode": run.permission_mode,
        "reasoning_effort": run.reasoning_effort,
        "prompt_text": run.prompt_text,
        "output_text": run.output_text,
        "error_message": run.error_message,
        "pending_interaction": dict(run.pending_interaction) if run.pending_interaction else None,
        "created_at": run.created_at.isoformat(),
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "updated_at": run.updated_at.isoformat(),
    }


@dev_router.post("/auth/dev-token")
def issue_dev_token(body: DevTokenRequest, container: ContainerDep) -> dict[str, str]:
    """Dev-only OIDC-compatible JWT issuer (disabled whenever external OIDC JWKS is configured)."""
    cfg = container.settings
    if not cfg.dev_token_enabled or not cfg.oidc_hmac_secret:
        raise HTTPException(status_code=403, detail="Dev token endpoint is disabled in OIDC JWKS mode")
    now = datetime.now(UTC)
    sub = f"dev:{body.email.strip().lower()}"
    token = jwt.encode(
        {
            "sub": sub,
            "email": body.email.strip().lower(),
            "name": body.display_name.strip(),
            "iss": cfg.oidc_issuer,
            "aud": cfg.oidc_audience,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(hours=24)).timestamp()),
        },
        cfg.oidc_hmac_secret,
        algorithm="HS256",
    )
    return {"access_token": token, "token_type": "bearer"}


@router.get("/models")
def list_models(ctx: TenantCtxDep, container: ContainerDep, project_id: str | None = None) -> list[dict[str, Any]]:
    return [
        {
            "model_id": m.model_id,
            "label": m.label,
            "provider": m.provider,
            "description": m.description,
            "supports_vision": m.supports_vision,
        }
        for m in container.agent_run_service.list_models(ctx, project_id)
    ]


# -----------------------------------------------------------------------------
# Base Library & ChatGPT-Style File Uploads
# -----------------------------------------------------------------------------
@router.post("/files/uploads", status_code=201)
def upload_library_file(
    background: BackgroundTasks,
    ctx: TenantCtxDep,
    container: ContainerDep,
    workspace_id: Annotated[str, Form()],
    file: Annotated[UploadFile, File()],
) -> dict[str, Any]:
    data = file.file
    stored = container.file_service.upload_file(
        ctx,
        workspace_id=workspace_id,
        filename=file.filename or "upload.bin",
        data=data,
        content_type=file.content_type,
    )
    if stored.size_bytes >= 1024**2:
        background.add_task(container.knowledge_service.index_file, ctx, stored.file_id)
    # Never expose internal object_key or storage paths to composer/UI.
    return {
        "file_id": stored.file_id,
        "workspace_id": stored.workspace_id,
        "filename": stored.filename,
        "content_type": stored.content_type,
        "size_bytes": stored.size_bytes,
        "source": stored.source,
        "status": stored.status,
        "created_at": stored.created_at.isoformat(),
    }


@router.get("/files")
def list_library_files(
    ctx: TenantCtxDep,
    container: ContainerDep,
    workspace_id: str | None = None,
    q: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    items = container.file_service.list_files(ctx, workspace_id=workspace_id, query=q, limit=limit)
    return [
        {
            "file_id": f.file_id,
            "workspace_id": f.workspace_id,
            "filename": f.filename,
            "content_type": f.content_type,
            "size_bytes": f.size_bytes,
            "source": f.source,
            "created_at": f.created_at.isoformat(),
        }
        for f in items
    ]


@router.get("/files/{file_id}/content")
def download_library_file(file_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    meta, data = container.file_service.download_file(ctx, file_id)
    return Response(
        content=data,
        media_type=meta.content_type,
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(meta.filename)}"},
    )


@router.get("/files/{file_id}/chunks")
def get_library_file_chunks(file_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    """Return structured document passages for the right-side citation preview drawer."""
    meta = container.file_service.get_file(ctx, file_id)
    suffix = Path(meta.filename).suffix.lower()
    chunks = container.knowledge_service.index.file_chunks(ctx, meta.file_id, meta.sha256, limit=400)
    if not chunks and suffix in container.knowledge_service.formats:
        try:
            with container.file_service.open_version(ctx, file_id) as (_live, stream):
                chunks = [
                    {"ordinal": idx, "location": loc, "text": body}
                    for idx, (loc, body) in enumerate(container.knowledge_service.parse(meta.filename, stream))
                    if idx < 400
                ]
        except ValueError:
            chunks = []
    elif not chunks and (
        meta.content_type.startswith("text/")
        or "json" in meta.content_type
        or suffix in {".txt", ".md", ".csv", ".json", ".py", ".ts", ".tsx", ".js", ".yaml", ".yml"}
    ):
        _, raw = container.file_service.download_file(ctx, file_id)
        decoded = raw.decode("utf-8", errors="replace")
        chunks = [
            {"ordinal": idx, "location": f"段落 {idx + 1}", "text": part.strip()}
            for idx, part in enumerate(decoded.split("\n\n"))
            if part.strip() and idx < 400
        ]
    return {
        "file_id": meta.file_id,
        "filename": meta.filename,
        "content_type": meta.content_type,
        "size_bytes": meta.size_bytes,
        "can_render_pdf": suffix in {".pdf", ".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls"},
        "can_render_image": meta.content_type.startswith("image/"),
        "chunks": chunks,
    }


@router.get("/files/{file_id}/preview")
def preview_library_file(file_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    """Render an inline PDF/image/text preview for a user-owned library or knowledge file."""
    meta, data = container.file_service.download_file(ctx, file_id)
    suffix = Path(meta.filename).suffix.lower()
    if suffix in {".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls"}:
        converted = LibreOfficePreviewAdapter().generate_preview(meta.filename, data, meta.content_type)
        if converted is None:
            raise HTTPException(status_code=415, detail="Office PDF preview unavailable")
        pdf_bytes, pdf_ct = converted
        return Response(
            content=pdf_bytes,
            media_type=pdf_ct,
            headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(Path(meta.filename).stem + '.pdf')}"},
        )
    return Response(
        content=data,
        media_type=meta.content_type,
        headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(meta.filename)}"},
    )


@router.get("/files/{file_id}/spreadsheet")
def preview_library_spreadsheet(file_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    """Return original spreadsheet sheets & cell rows for native Excel preview with exact row highlighting."""
    meta, data = container.file_service.download_file(ctx, file_id)
    suffix = Path(meta.filename).suffix.lower()
    if suffix != ".xlsx":
        raise HTTPException(status_code=415, detail="Spreadsheet preview requires .xlsx")
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    sheets: list[dict[str, Any]] = []
    try:
        for ws in wb.worksheets[:20]:
            rows: list[list[str]] = []
            for idx, row in enumerate(ws.iter_rows(values_only=True), 1):
                if idx > 500:
                    break
                cells = ["" if v is None else str(v) for v in row[:40]]
                rows.append(cells)
            sheets.append({"name": ws.title, "rows": rows})
    finally:
        wb.close()
    return {"file_id": meta.file_id, "filename": meta.filename, "sheets": sheets}


@router.delete("/files/{file_id}", status_code=204)
def delete_library_file(file_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    container.file_service.delete_file(ctx, file_id)
    return Response(status_code=204)


# -----------------------------------------------------------------------------
# Conversations, Branches & Messages
# -----------------------------------------------------------------------------
@router.post("/conversations", status_code=201)
def create_conversation(
    body: CreateConversationRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    conv, branch = container.agent_run_service.create_conversation(
        ctx,
        workspace_id=body.workspace_id,
        title=body.title,
        model_id=body.model_id,
        permission_mode=body.permission_mode,
        project_id=body.project_id,
        memory_policy=body.memory_policy.to_policy() if body.memory_policy else None,
    )
    return {
        "conversation_id": conv.conversation_id,
        "workspace_id": conv.workspace_id,
        "project_id": conv.project_id,
        "title": conv.title,
        "default_branch_id": conv.default_branch_id,
        "model_id": conv.model_id,
        "permission_mode": conv.permission_mode,
        "memory_policy": _serialize_memory_policy(conv.memory_policy),
        "branch": {
            "branch_id": branch.branch_id,
            "name": branch.name,
            "is_default": branch.is_default,
        },
        "created_at": conv.created_at.isoformat(),
    }


@router.get("/conversations")
def list_conversations(
    ctx: TenantCtxDep,
    container: ContainerDep,
    workspace_id: str | None = None,
    limit: int = 50,
    include_internal: bool = False,
    include_archived: bool = False,
) -> list[dict[str, Any]]:
    convs = container.agent_run_service.list_conversations(
        ctx,
        workspace_id=workspace_id,
        limit=limit,
        include_archived=include_archived,
    )
    if not include_internal:
        excluded_ids: set[str] = set()
        try:
            for g in container.group_service.list_groups(ctx, include_archived=True):
                excluded_ids.add(g.conversation_id)
        except Exception:  # noqa: BLE001
            pass
        convs = [
            c
            for c in convs
            if c.conversation_id not in excluded_ids
            and not (c.title or "").startswith("群组 · ")
            and not (c.title or "").startswith("工作流 · ")
        ]
    return [
        {
            "conversation_id": c.conversation_id,
            "workspace_id": c.workspace_id,
            "project_id": c.project_id,
            "title": c.title,
            "status": c.status,
            "default_branch_id": c.default_branch_id,
            "model_id": c.model_id,
            "permission_mode": c.permission_mode,
            "memory_policy": _serialize_memory_policy(c.memory_policy),
            "updated_at": c.updated_at.isoformat(),
        }
        for c in convs
    ]


@router.get("/conversations/{conversation_id}")
def get_conversation(conversation_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    conv, branches = container.agent_run_service.get_conversation(ctx, conversation_id)
    return {
        "conversation_id": conv.conversation_id,
        "workspace_id": conv.workspace_id,
        "project_id": conv.project_id,
        "title": conv.title,
        "status": conv.status,
        "default_branch_id": conv.default_branch_id,
        "model_id": conv.model_id,
        "permission_mode": conv.permission_mode,
        "memory_policy": _serialize_memory_policy(conv.memory_policy),
        "branches": [
            {
                "branch_id": b.branch_id,
                "name": b.name,
                "head_node_id": b.head_node_id,
                "fork_from_node_id": b.fork_from_node_id,
                "parent_branch_id": b.parent_branch_id,
                "is_default": b.is_default,
                "archived": b.archived,
            }
            for b in branches
        ],
    }


@router.patch("/conversations/{conversation_id}")
def update_conversation(
    conversation_id: str,
    body: UpdateConversationRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    update_project_id = "project_id" in body.model_fields_set
    conv = container.agent_run_service.update_conversation(
        ctx,
        conversation_id,
        title=body.title,
        project_id=body.project_id,
        update_project_id=update_project_id,
        status=body.status,
    )
    return {
        "conversation_id": conv.conversation_id,
        "workspace_id": conv.workspace_id,
        "project_id": conv.project_id,
        "title": conv.title,
        "status": conv.status,
        "default_branch_id": conv.default_branch_id,
        "model_id": conv.model_id,
        "permission_mode": conv.permission_mode,
        "memory_policy": _serialize_memory_policy(conv.memory_policy),
        "updated_at": conv.updated_at.isoformat(),
    }


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(
    conversation_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> Response:
    container.agent_run_service.delete_conversation(ctx, conversation_id)
    return Response(status_code=204)


@router.patch("/conversations/{conversation_id}/memory-policy")
def update_conversation_memory_policy(
    conversation_id: str,
    body: MemoryPolicyPayload,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    conv = container.agent_run_service.update_conversation_memory_policy(ctx, conversation_id, body.to_policy())
    return {
        "conversation_id": conv.conversation_id,
        "memory_policy": _serialize_memory_policy(conv.memory_policy),
    }


@router.get("/conversations/{conversation_id}/graph")
def graph_nodes(conversation_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[GraphNode]:
    return container.agent_run_service.graph_nodes(ctx, conversation_id)


@router.post("/branches/{branch_id}/references/prepare")
def compare_branches(
    branch_id: str, body: CompareRequest, ctx: TenantCtxDep, container: ContainerDep,
) -> dict[str, Any]:
    return container.agent_run_service.compare_branches(ctx, branch_id, body.branches)


@router.post("/branches/{branch_id}/references/commit")
def commit_reference(
    branch_id: str, body: ReferenceRequest, ctx: TenantCtxDep, container: ContainerDep,
) -> dict[str, str]:
    node = container.agent_run_service.commit_reference(ctx, branch_id, body.target_head, body.sources)
    return {"node_id": node.node_id}


@router.post("/branches/{branch_id}/converge/prepare", status_code=201)
def prepare_branch_convergence(
    branch_id: str,
    body: PrepareConvergenceRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.agent_run_service.prepare_convergence(
        ctx,
        target_branch_id=branch_id,
        source_branch_ids=body.source_branch_ids,
        mode=body.mode,
        summary=body.summary,
    )


@router.post("/branches/{branch_id}/converge/{convergence_id}/commit")
def commit_branch_convergence(
    branch_id: str,
    convergence_id: str,
    body: CommitConvergenceRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.agent_run_service.commit_convergence(
        ctx,
        target_branch_id=branch_id,
        convergence_id=convergence_id,
        summary=body.summary,
        conflict_resolutions=body.conflict_resolutions,
    )


@router.get("/branches/{branch_id}/convergences")
def list_branch_convergences_endpoint(
    branch_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> list[dict[str, Any]]:
    return container.agent_run_service.list_convergences(ctx, branch_id)


@router.patch("/branches/{branch_id}")
def update_branch(
    branch_id: str, body: UpdateBranchRequest, ctx: TenantCtxDep, container: ContainerDep,
) -> dict[str, Any]:
    branch = container.agent_run_service.update_branch(ctx, branch_id, name=body.name, archived=body.archived)
    return {"branch_id": branch.branch_id, "name": branch.name, "archived": branch.archived}


@router.post("/branches/{branch_id}/forks", status_code=201)
def fork_branch(branch_id: str, body: ForkRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, str]:
    branch = container.agent_run_service.fork_branch(ctx, branch_id, body.node_id, body.name)
    return {"branch_id": branch.branch_id, "name": branch.name}


@router.get("/branches/{branch_id}/messages")
def list_branch_messages(branch_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    from sqlalchemy import text

    msgs = container.agent_run_service.list_messages(ctx, branch_id)
    run_ids = list({m.run_id for m in msgs if m.run_id})
    run_meta: dict[str, dict[str, Any]] = {}
    if run_ids:
        with container.db.tenant_transaction(ctx) as conn:
            run_rows = conn.execute(
                text(
                    """
                    SELECT r.run_id, r.started_at, r.completed_at, r.created_at,
                           e.payload AS completed_payload
                    FROM runtime.runs r
                    LEFT JOIN LATERAL (
                        SELECT payload FROM runtime.run_events
                        WHERE run_id = r.run_id AND event_type = 'RunCompleted'
                        ORDER BY sequence DESC LIMIT 1
                    ) e ON TRUE
                    WHERE r.run_id = ANY(CAST(:rids AS text[]))
                    """
                ),
                {"rids": run_ids},
            ).mappings().all()
            for r in run_rows:
                completed_payload = r["completed_payload"] if isinstance(r["completed_payload"], dict) else {}
                usage = completed_payload.get("usage") if isinstance(completed_payload.get("usage"), dict) else None
                dur_ms = completed_payload.get("duration_ms")
                if not isinstance(dur_ms, (int, float)):
                    start_dt = r["started_at"] or r["created_at"]
                    end_dt = r["completed_at"]
                    dur_ms = int(max(0.0, (end_dt - start_dt).total_seconds() * 1000)) if start_dt and end_dt else None
                run_meta[str(r["run_id"])] = {
                    "duration_ms": int(dur_ms) if isinstance(dur_ms, (int, float)) else None,
                    "usage": usage,
                }
    return [
        {
            "node_id": m.node_id,
            "references": m.source_heads,
            "branch_id": m.branch_id,
            "role": m.role,
            "content": m.content,
            "run_id": m.run_id,
            "attachments": [
                {
                    "file_id": a.file_id,
                    "filename": a.filename,
                    "content_type": a.content_type,
                    "size_bytes": a.size_bytes,
                }
                for a in m.attachments
            ],
            "created_at": m.created_at.isoformat(),
            **({"duration_ms": run_meta[m.run_id]["duration_ms"]} if m.run_id and m.run_id in run_meta and run_meta[m.run_id]["duration_ms"] is not None else {}),
            **({"usage": run_meta[m.run_id]["usage"]} if m.run_id and m.run_id in run_meta and run_meta[m.run_id]["usage"] is not None else {}),
        }
        for m in msgs
    ]


# -----------------------------------------------------------------------------
# Background Runs, SSE Event Stream (Reconnect + Dedup) & Control Commands
# -----------------------------------------------------------------------------
@router.post("/branches/{branch_id}/runs", status_code=202)
def start_branch_run(
    branch_id: str,
    body: StartRunRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    run = container.agent_run_service.start_run(
        ctx,
        branch_id=branch_id,
        prompt=body.prompt,
        attachment_ids=body.attachment_ids,
        model_id=body.model_id,
        permission_mode=body.permission_mode,
        reasoning_effort=body.reasoning_effort,
        knowledge_space_id=body.knowledge_space_id,
    )
    return _serialize_run(run)


@router.get("/branches/{branch_id}/runs")
def list_branch_runs(branch_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    return [_serialize_run(r) for r in container.agent_run_service.list_runs_for_branch(ctx, branch_id)]


@router.get("/runs/{run_id}")
def get_run(run_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    return _serialize_run(container.agent_run_service.get_run(ctx, run_id))


@router.get("/runs/{run_id}/trace")
def get_run_trace(run_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    """Return Level-1 chronological execution trace (steps + collapsible thinking rounds) with elapsed duration & usage."""
    run = container.agent_run_service.get_run(ctx, run_id)
    events = container.agent_run_service.list_run_events(ctx, run.run_id, after_sequence=0)
    usage, event_duration_ms = extract_run_telemetry(events)
    start_dt = run.started_at or run.created_at
    computed_ms = (
        int(max(0.0, (run.completed_at - start_dt).total_seconds() * 1000))
        if run.completed_at and start_dt
        else None
    )
    duration_ms = computed_ms if computed_ms is not None else event_duration_ms
    items = project_run_trace(events, is_active=run.status not in _SSE_TERMINAL_STATES)

    # Hydrate authorized file source refs (file_id / version_id / snippets) for file-search capsules,
    # including legacy runs stored before search_id / source_refs were persisted.
    needs_file_sources = any(
        item.get("kind") == "search"
        and item.get("search_kind") == "file"
        and (
            (not item.get("source_refs") and int(item.get("source_count") or 0) > 0)
            or any(not ref.get("file_id") for ref in (item.get("source_refs") or []))
        )
        for item in items
    )
    if needs_file_sources and getattr(container, "knowledge_service", None) is not None:
        allowed_spaces = container.agent_run_service.resolve_run_knowledge_spaces(ctx, run)
        run_sources = (
            container.knowledge_service.index.sources(ctx, run.run_id, allowed_spaces=allowed_spaces)
            if allowed_spaces
            else []
        )
        by_name_loc: dict[tuple[str, str], dict[str, Any]] = {}
        by_name: dict[str, dict[str, Any]] = {}
        hydrated_all: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str]] = set()
        for idx, hit in enumerate(run_sources):
            fid = str(hit.get("file_id") or "").strip()
            vid = str(hit.get("version_id") or "").strip()
            fname = str(hit.get("filename") or "").strip()
            loc = str(hit.get("location") or "").strip()
            snippet = str(hit.get("text") or "").strip()
            if fname:
                by_name.setdefault(fname, hit)
                if loc:
                    by_name_loc.setdefault((fname, loc), hit)
            dedup_key = (fid or fname, loc)
            if not (fid or fname) or dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            hydrated_all.append(
                {
                    "id": f"file:{fid or fname}:{loc or idx}",
                    "kind": "file",
                    "title": fname or fid,
                    "file_id": fid or None,
                    "version_id": vid or None,
                    "location": loc or None,
                    "snippet": snippet[:160] if snippet else None,
                }
            )
            if len(hydrated_all) >= 20:
                break
        for item in items:
            if item.get("kind") != "search" or item.get("search_kind") != "file":
                continue
            refs = item.get("source_refs") or []
            if not refs and int(item.get("source_count") or 0) > 0 and hydrated_all:
                item["source_refs"] = list(hydrated_all)
                item["source_count"] = max(int(item.get("source_count") or 0), len(hydrated_all))
            elif refs:
                enriched: list[dict[str, Any]] = []
                for ref in refs:
                    updated = dict(ref)
                    if not updated.get("file_id"):
                        title = str(updated.get("title") or "").strip()
                        loc = str(updated.get("location") or "").strip()
                        match = by_name_loc.get((title, loc)) or by_name.get(title)
                        if match is not None:
                            updated["file_id"] = str(match.get("file_id") or "") or None
                            updated["version_id"] = str(match.get("version_id") or "") or None
                    enriched.append(updated)
                item["source_refs"] = enriched

    return {
        "run_id": run.run_id,
        "status": run.status.value,
        "started_at": start_dt.isoformat() if start_dt else None,
        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "duration_ms": duration_ms,
        "usage": usage,
        "items": items,
    }


@router.get("/runs/{run_id}/events")
def stream_run_events(
    run_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
    after_sequence: int = 0,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    """SSE stream of Level 0/1 PresentationEvents supporting Last-Event-ID replay & dedup."""
    run = container.agent_run_service.get_run(ctx, run_id)
    start_seq = after_sequence
    if last_event_id and last_event_id.isdigit():
        start_seq = max(start_seq, int(last_event_id))

    def _event_generator() -> Iterator[str]:
        seen_seq = start_seq

        def _format_sse(seq: int, etype: str, data_json: str) -> str:
            return f"id: {seq}\nevent: {etype}\ndata: {data_json}\n\n"

        # 1. Subscribe before replaying so no live event is missed between replay and subscribe.
        sub = container.event_bus.subscribe_run(ctx.tenant_id, run.run_id, poll_timeout=0.5)
        try:
            # Flush SSE headers immediately so proxies and browsers enter streaming mode without waiting.
            yield ": connected\n\n"
            # 2. Replay persisted events from PostgreSQL.
            history = container.agent_run_service.list_run_events(ctx, run.run_id, after_sequence=seen_seq)
            for evt in history:
                if evt.sequence <= seen_seq:
                    continue
                seen_seq = evt.sequence
                yield _format_sse(evt.sequence, evt.event_type.value, serialize_presentation_event(evt))

            current = container.agent_run_service.get_run(ctx, run.run_id)
            if current.status in _SSE_TERMINAL_STATES:
                return

            # 3. Stream live events from Redis PubSub with sequence deduplication.
            idle_ticks = 0
            for raw_msg in sub:
                if raw_msg is not None:
                    idle_ticks = 0
                    parsed = json.loads(raw_msg)
                    seq = int(parsed.get("sequence", 0))
                    if seq <= seen_seq:
                        continue
                    seen_seq = seq
                    etype = str(parsed.get("event_type", "MessageDelta"))
                    yield _format_sse(seq, etype, raw_msg)
                    if etype in {"RunCompleted", "ApprovalRequired", "HumanInputRequired"}:
                        return
                else:
                    idle_ticks += 1
                    # Catch up from DB in case a terminal event occurred right before subscribe.
                    latest_events = container.agent_run_service.list_run_events(
                        ctx, run.run_id, after_sequence=seen_seq
                    )
                    for evt in latest_events:
                        if evt.sequence <= seen_seq:
                            continue
                        seen_seq = evt.sequence
                        yield _format_sse(evt.sequence, evt.event_type.value, serialize_presentation_event(evt))
                    current = container.agent_run_service.get_run(ctx, run.run_id)
                    if current.status in _SSE_TERMINAL_STATES:
                        return
                    if idle_ticks % 20 == 0:
                        yield ": keepalive\n\n"
        finally:
            sub.close()  # type: ignore[attr-defined]

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/runs/{run_id}/commands", status_code=202)
def post_run_command(
    run_id: str,
    body: RunCommandRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    cmd = container.agent_run_service.submit_command(
        ctx,
        run_id=run_id,
        command_type=body.command_type,
        idempotency_key=body.idempotency_key,
        payload=body.payload,
    )
    return {
        "command_id": cmd.command_id,
        "run_id": cmd.run_id,
        "command_type": cmd.command_type.value,
        "status": cmd.status,
    }


@router.post("/runs/{run_id}/human-input", status_code=202)
def submit_human_input(
    run_id: str,
    body: HumanInputSubmissionRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
    response: Response,
) -> dict[str, Any]:
    """Dedicated, non-persisted channel for structured human input and isolated secrets."""
    container.agent_run_service.submit_human_input_secure(
        ctx,
        run_id=run_id,
        values=body.values,
        secrets=body.secrets,
    )
    response.headers["Cache-Control"] = "no-store"
    return {"run_id": run_id, "status": "accepted"}


@router.post("/approvals/{run_id}/decisions", status_code=202)
def post_approval_decisions(
    run_id: str,
    body: ApprovalDecisionsRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    cmd = container.agent_run_service.submit_command(
        ctx,
        run_id=run_id,
        command_type=RunCommandType.DECIDE_TOOLS,
        idempotency_key=body.idempotency_key,
        payload={"decisions": body.decisions},
    )
    return {
        "command_id": cmd.command_id,
        "run_id": cmd.run_id,
        "command_type": cmd.command_type.value,
        "status": cmd.status,
    }


# -----------------------------------------------------------------------------
# Artifacts (List, Versions, Preview, Download)
# -----------------------------------------------------------------------------
@router.get("/artifacts")
def list_artifacts(
    ctx: TenantCtxDep,
    container: ContainerDep,
    conversation_id: str | None = None,
    branch_id: str | None = None,
) -> list[dict[str, Any]]:
    items = container.artifact_service.list_artifacts(
        ctx, conversation_id=conversation_id, branch_id=branch_id
    )
    return [
        {
            "artifact_id": a.artifact_id,
            "conversation_id": a.conversation_id,
            "branch_id": a.branch_id,
            "run_id": a.run_id,
            "filename": a.filename,
            "content_type": a.content_type,
            "latest_version": a.latest_version,
            "updated_at": a.updated_at.isoformat(),
        }
        for a in items
    ]


@router.get("/artifacts/{artifact_id}")
def get_artifact(artifact_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    art, versions = container.artifact_service.get_artifact(ctx, artifact_id)
    return {
        "artifact_id": art.artifact_id,
        "conversation_id": art.conversation_id,
        "branch_id": art.branch_id,
        "run_id": art.run_id,
        "filename": art.filename,
        "content_type": art.content_type,
        "latest_version": art.latest_version,
        "versions": [
            {
                "version_id": v.version_id,
                "version_number": v.version_number,
                "size_bytes": v.size_bytes,
                "has_preview": bool(v.preview_object_key),
                "preview_content_type": v.preview_content_type,
                "created_at": v.created_at.isoformat(),
            }
            for v in versions
        ],
    }


@router.get("/artifacts/{artifact_id}/preview")
def preview_artifact(artifact_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    data, ct, fname = container.artifact_service.preview_artifact(ctx, artifact_id)
    return Response(
        content=data,
        media_type=ct,
        headers={"Content-Disposition": f'inline; filename="{fname}"'},
    )


@router.get("/artifacts/{artifact_id}/download")
def download_artifact(artifact_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    art, data = container.artifact_service.download_artifact(ctx, artifact_id)
    return Response(
        content=data,
        media_type=art.content_type,
        headers={"Content-Disposition": f'attachment; filename="{art.filename}"'},
    )


# ---------------------------------------------------------------------------
# Unified L3 Needs-Attention Queue (cross-conversation, branch & connector)
# ---------------------------------------------------------------------------


@router.get("/attention")
def list_attention_items(ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    """Aggregate persisted L3 items genuinely requiring this user's action (RLS-isolated, deduplicated).

    Rules:
    - Auto-recoverable states (e.g. CLEANUP_PENDING) NEVER appear in attention.
    - Dismissed failed runs are filtered in SQL via `runtime.attention_dismissals` BEFORE LIMIT so counts never drift.
    - Expired/errored connectors are surfaced ONLY when referenced by an active/blocked/recent failed run.
    """
    from sqlalchemy import text

    items: list[dict[str, Any]] = []
    with container.db.tenant_transaction(ctx) as conn:
        # 1. Active WAITING_APPROVAL / WAITING_INPUT runs + latest undismissed FAILED run per branch.
        run_rows = conn.execute(
            text(
                """
                WITH latest_per_branch AS (
                    SELECT DISTINCT ON (r.branch_id)
                        r.run_id, r.tenant_id, r.conversation_id, r.branch_id, r.status,
                        r.pending_interaction, r.error_message, r.updated_at,
                        c.title AS conversation_title,
                        b.name AS branch_name, b.is_default AS branch_is_default
                    FROM runtime.runs r
                    JOIN conversation.conversations c ON c.conversation_id = r.conversation_id
                    JOIN conversation.branches b ON b.branch_id = r.branch_id
                    WHERE r.principal_id = :pid
                      AND b.archived = false
                    ORDER BY r.branch_id, r.created_at DESC
                )
                SELECT l.* FROM latest_per_branch l
                WHERE l.status IN ('WAITING_APPROVAL', 'WAITING_INPUT', 'FAILED')
                  AND (
                      l.status <> 'FAILED'
                      OR NOT EXISTS (
                          SELECT 1 FROM runtime.attention_dismissals d
                          WHERE d.tenant_id = l.tenant_id
                            AND d.principal_id = :pid
                            AND d.item_id = 'run:' || l.run_id
                      )
                  )
                ORDER BY l.updated_at DESC
                LIMIT 50
                """
            ),
            {"pid": ctx.principal_id},
        ).mappings().all()

        for row in run_rows:
            run_id = str(row["run_id"])
            status = str(row["status"])
            item_id = f"run:{run_id}"
            if status == "FAILED":
                kind = "run_failed"
                summary = "任务未完成，需要核对后重试"
                dismissible = True
            elif status == "WAITING_APPROVAL":
                kind = "approval"
                pending = row["pending_interaction"] or {}
                calls = pending.get("pending_tool_calls") if isinstance(pending, dict) else []
                first_desc = (
                    str(calls[0].get("description") or "").strip()
                    if isinstance(calls, list) and calls and isinstance(calls[0], dict)
                    else ""
                )
                count = len(calls) if isinstance(calls, list) else 0
                summary = f"等待批准：{first_desc}" if first_desc else f"等待批准 {max(1, count)} 项操作"
                dismissible = False
            else:
                kind = "human_input"
                pending = row["pending_interaction"] or {}
                prompt = pending.get("prompt") if isinstance(pending, dict) else {}
                title = str(prompt.get("title") or "").strip() if isinstance(prompt, dict) else ""
                summary = f"需要补充信息：{title}" if title else "需要你补充信息以继续任务"
                dismissible = False

            branch_label = "主干" if bool(row["branch_is_default"]) else str(row["branch_name"])
            items.append(
                {
                    "item_id": item_id,
                    "kind": kind,
                    "summary": summary,
                    "tenant_id": str(row["tenant_id"]),
                    "conversation_id": str(row["conversation_id"]),
                    "conversation_title": str(row["conversation_title"] or "未命名对话"),
                    "branch_id": str(row["branch_id"]),
                    "branch_name": branch_label,
                    "run_id": run_id,
                    "dismissible": dismissible,
                    "updated_at": row["updated_at"].isoformat(),
                }
            )

        # 2. Expired or errored personal connector connections ONLY if used by an active/blocked/recent failed run.
        conn_rows = conn.execute(
            text(
                """
                SELECT cc.connection_id, cc.installation_id, cc.status, cc.updated_at,
                       cd.display_name, cd.slug
                FROM capability.connector_connections cc
                JOIN capability.connector_installations ci ON ci.installation_id = cc.installation_id
                JOIN capability.connector_definitions cd ON cd.definition_id = ci.definition_id
                WHERE cc.principal_id = :pid
                  AND cc.revoked_at IS NULL
                  AND cc.status IN ('expired', 'error')
                  AND ci.enabled = true AND ci.revoked_at IS NULL
                  AND cd.enabled = true AND cd.deleted_at IS NULL
                  AND EXISTS (
                      SELECT 1 FROM runtime.runs r
                      WHERE r.principal_id = :pid
                        AND r.status IN ('RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT', 'FAILED')
                        AND r.updated_at >= NOW() - INTERVAL '24 hours'
                        AND (
                            (r.connector_calls ? ci.installation_id)
                            OR COALESCE(r.error_message, '') ILIKE ('%' || ci.installation_id || '%')
                            OR COALESCE(r.error_message, '') ILIKE ('%' || cd.slug || '%')
                        )
                  )
                ORDER BY cc.updated_at DESC
                LIMIT 10
                """
            ),
            {"pid": ctx.principal_id},
        ).mappings().all()

        for row in conn_rows:
            conn_id = str(row["connection_id"])
            item_id = f"conn:{conn_id}"
            items.append(
                {
                    "item_id": item_id,
                    "kind": "connector_auth",
                    "summary": f"授权已失效：请重新连接 {row['display_name']}",
                    "tenant_id": ctx.tenant_id,
                    "installation_id": str(row["installation_id"]),
                    "dismissible": False,
                    "updated_at": row["updated_at"].isoformat(),
                }
            )

    # 3. Workflow runs waiting for human approval or structured input.
    if getattr(container, "workflow_service", None) is not None:
        for wfr in container.workflow_service.list_pending_review_runs(ctx):
            wf_name = str((wfr.dsl_snapshot or {}).get("name") or "工作流")
            kind = "human_input" if wfr.status.value == "WAITING_INPUT" else "approval"
            summary = f"流程等待确认：{wf_name}" if kind == "approval" else f"流程需要补充信息：{wf_name}"
            items.append(
                {
                    "item_id": f"wfr:{wfr.workflow_run_id}",
                    "kind": kind,
                    "summary": summary,
                    "tenant_id": wfr.tenant_id,
                    "workflow_id": wfr.workflow_id,
                    "workflow_run_id": wfr.workflow_run_id,
                    "conversation_title": wf_name,
                    "dismissible": False,
                    "updated_at": wfr.updated_at.isoformat(),
                }
            )

    items.sort(key=lambda x: x["updated_at"], reverse=True)
    return items[:50]


@router.post("/attention/{item_id:path}/dismiss", status_code=204)
def dismiss_attention_item(item_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    """Persistently dismiss a dismissible L3 attention item (such as an acknowledged failed run)."""
    from sqlalchemy import text

    if not item_id.startswith("run:"):
        raise HTTPException(status_code=400, detail="Only failed run notifications can be dismissed")
    with container.db.tenant_transaction(ctx) as conn:
        conn.execute(
            text(
                """
                INSERT INTO runtime.attention_dismissals (tenant_id, principal_id, item_id, dismissed_at)
                VALUES (:tid, :pid, :iid, NOW())
                ON CONFLICT (tenant_id, principal_id, item_id)
                DO UPDATE SET dismissed_at = NOW()
                """
            ),
            {"tid": ctx.tenant_id, "pid": ctx.principal_id, "iid": item_id},
        )
    return Response(status_code=204)
