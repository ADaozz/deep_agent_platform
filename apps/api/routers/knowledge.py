from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Form, HTTPException, UploadFile
from pydantic import BaseModel, StringConstraints

from apps.api.dependencies import ContainerDep, TenantCtxDep
from packages.platform_core.application.rag import RetrievalError

router = APIRouter(prefix="/api/v1/knowledge", tags=["knowledge"])


class Question(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
    space_id: str = "base"


class Space(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    visibility: Annotated[str, StringConstraints(strip_whitespace=True)] = "personal"
    project_id: str | None = None


@router.post("/ask")
def ask(ctx: TenantCtxDep, container: ContainerDep, body: Question):
    try:
        return container.knowledge_service.ask(ctx, body.space_id, body.question)
    except RetrievalError as exc:
        if str(exc) == "indexing":
            raise HTTPException(503, "资料正在索引，请重试") from None
        raise HTTPException(503, "资料问答暂不可用，请重试") from None


@router.get("/spaces")
def spaces(ctx: TenantCtxDep, container: ContainerDep, project_id: str | None = None):
    return container.knowledge_service.list_spaces(ctx, project_id=project_id)


@router.post("/spaces", status_code=201)
def create(ctx: TenantCtxDep, container: ContainerDep, body: Space):
    try:
        return container.knowledge_service.create_space(
            ctx, body.name, visibility=body.visibility, project_id=body.project_id
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@router.get("/formats")
def supported_formats(container: ContainerDep) -> list[str]:
    return sorted(container.knowledge_service.formats)


@router.get("/spaces/{space}/files")
def documents(background: BackgroundTasks, ctx: TenantCtxDep, container: ContainerDep, space: str):
    docs, requeue_ids = container.knowledge_service.list_documents(ctx, space)
    for file_id in requeue_ids[:10]:
        background.add_task(container.knowledge_service.index_file, ctx, file_id)
    return docs


@router.put("/spaces/{space}/files/{file_id}", status_code=204)
def include(background: BackgroundTasks, ctx: TenantCtxDep, container: ContainerDep, space: str, file_id: str):
    container.knowledge_service.include(ctx, space, file_id)
    background.add_task(container.knowledge_service.index_file, ctx, file_id)


@router.post("/spaces/{space}/uploads", status_code=201)
def upload(
    background: BackgroundTasks,
    ctx: TenantCtxDep,
    container: ContainerDep,
    space: str,
    file: UploadFile,
    workspace_id: Annotated[str, Form()],
):
    service = container.knowledge_service
    result = service.upload(ctx, space, workspace_id, file.filename or "", file.file)
    background.add_task(service.index_file, ctx, result["file_id"])
    return result


@router.delete("/spaces/{space}/files/{file_id}", status_code=204)
def remove(ctx: TenantCtxDep, container: ContainerDep, space: str, file_id: str):
    if container.knowledge_service.remove(ctx, space, file_id):
        container.memory_service.propagate_revocation(ctx, resource_type="file", resource_id=file_id)


@router.get("/runs/{run_id}/sources")
def sources(ctx: TenantCtxDep, container: ContainerDep, run_id: str):
    run = container.agent_run_service.get_run(ctx, run_id)
    return container.agent_run_service.run_sources(ctx, run)


@router.post("/spaces/{space}/files/{file_id}/index", status_code=202)
def retry_index(ctx: TenantCtxDep, container: ContainerDep, space: str, file_id: str, background: BackgroundTasks):
    service = container.knowledge_service
    if not any(d["file_id"] == file_id for d in service.index.documents(ctx, space)):
        raise HTTPException(404, "File not found")
    background.add_task(service.index_file, ctx, file_id)


@router.get("/projects/{project_id}/spaces")
def list_project_spaces(ctx: TenantCtxDep, container: ContainerDep, project_id: str):
    return container.knowledge_service.project_spaces(ctx, project_id)


@router.put("/projects/{project_id}/spaces/{space_id}", status_code=204)
def bind_project_space(ctx: TenantCtxDep, container: ContainerDep, project_id: str, space_id: str):
    container.knowledge_service.bind_project_space(ctx, project_id, space_id)


@router.delete("/projects/{project_id}/spaces/{space_id}", status_code=204)
def unbind_project_space(ctx: TenantCtxDep, container: ContainerDep, project_id: str, space_id: str):
    container.knowledge_service.unbind_project_space(ctx, project_id, space_id)
    container.memory_service.propagate_revocation(ctx, resource_type="knowledge_space", resource_id=space_id)
