"""Library, citation previews and artifact delivery."""

from __future__ import annotations

from itertools import islice
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Response, UploadFile

from apps.api.dependencies import ContainerDep, TenantCtxDep
from apps.api.views import public_fields

router = APIRouter()


_OFFICE = {".docx", ".pptx", ".xlsx", ".doc", ".ppt", ".xls"}


def _file_response(data: bytes, mime: str, name: str, *, download: bool = False) -> Response:
    mode = "attachment" if download else "inline"
    headers = {
        "Content-Disposition": f"{mode}; filename*=UTF-8''{quote(name, safe='')}",
        "X-Content-Type-Options": "nosniff",
    }
    if mime.partition(";")[0].strip().lower() in {"text/html", "application/xhtml+xml", "image/svg+xml"}:
        headers["Content-Security-Policy"] = "sandbox"
    return Response(content=data, media_type=mime, headers=headers)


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
    return public_fields(stored, "file_id workspace_id filename content_type size_bytes source status created_at")


@router.get("/files")
def list_library_files(
    ctx: TenantCtxDep,
    container: ContainerDep,
    workspace_id: str | None = None,
    q: str | None = None,
    conversation_id: str | None = None,
    limit: int = 500,
) -> list[dict[str, Any]]:
    bounded_limit = max(1, min(limit, 500))
    items = container.file_service.list_files(
        ctx,
        workspace_id=workspace_id,
        query=q,
        conversation_id=conversation_id,
        limit=bounded_limit,
    )
    participated_ids = container.file_service.list_participated_file_ids(ctx, workspace_id=workspace_id)
    return [
        public_fields(
            f,
            "file_id workspace_id project_id owner_principal_id filename content_type size_bytes source created_at",
            participated=f.file_id in participated_ids,
        )
        for f in items
    ]


@router.get("/files/{file_id}/content")
def download_library_file(file_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    meta, data = container.file_service.download_file(ctx, file_id)
    return _file_response(data, meta.content_type, meta.filename)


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
                    for idx, (loc, body) in enumerate(islice(container.knowledge_service.parse(meta.filename, stream), 400))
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
            for idx, part in enumerate(decoded.split("\n\n", 400))
            if part.strip() and idx < 400
        ]
    return public_fields(
        meta, "file_id filename content_type size_bytes",
        can_render_pdf=suffix == ".pdf" or suffix in _OFFICE,
        can_render_image=meta.content_type.startswith("image/"),
        chunks=chunks,
    )


@router.get("/files/{file_id}/preview")
def preview_library_file(file_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    """Render an inline PDF/image/text preview for a user-owned library or knowledge file."""
    meta, data = container.file_service.download_file(ctx, file_id)
    suffix = Path(meta.filename).suffix.lower()
    if suffix in _OFFICE:
        converted = container.previewer.generate_preview(meta.filename, data, meta.content_type)
        if converted is None:
            raise HTTPException(status_code=415, detail="Office PDF preview unavailable")
        pdf_bytes, pdf_ct = converted
        return _file_response(pdf_bytes, pdf_ct, Path(meta.filename).stem + ".pdf")
    return _file_response(data, meta.content_type, meta.filename)


@router.get("/files/{file_id}/spreadsheet")
def preview_library_spreadsheet(file_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    """Return original spreadsheet sheets & cell rows for native Excel preview with exact row highlighting."""
    with container.file_service.open_version(ctx, file_id) as (meta, stream):
        if Path(meta.filename).suffix.lower() not in {".xlsx", ".xlsm"}:
            raise HTTPException(status_code=415, detail="Spreadsheet preview requires .xlsx or .xlsm")
        sheets = container.spreadsheet_preview(stream)
    return {"file_id": meta.file_id, "filename": meta.filename, "sheets": sheets}


@router.delete("/files/{file_id}", status_code=204)
def delete_library_file(file_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    container.file_service.delete_file(ctx, file_id)
    return Response(status_code=204)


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
        public_fields(
            a, "artifact_id conversation_id branch_id run_id filename content_type latest_version updated_at",
        )
        for a in items
    ]


@router.get("/artifacts/{artifact_id}")
def get_artifact(artifact_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    art, versions = container.artifact_service.get_artifact(ctx, artifact_id)
    return public_fields(
        art, "artifact_id conversation_id branch_id run_id filename content_type latest_version",
        versions=[
            public_fields(
                v, "version_id version_number size_bytes preview_content_type created_at",
                has_preview=bool(v.preview_object_key),
            )
            for v in versions
        ],
    )


@router.get("/artifacts/{artifact_id}/preview")
def preview_artifact(artifact_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    data, ct, fname = container.artifact_service.preview_artifact(ctx, artifact_id)
    return _file_response(data, ct, fname)


@router.get("/artifacts/{artifact_id}/download")
def download_artifact(artifact_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    art, data = container.artifact_service.download_artifact(ctx, artifact_id)
    return _file_response(data, art.content_type, art.filename, download=True)
