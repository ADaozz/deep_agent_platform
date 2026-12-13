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


@router.post("/ask")
def ask(ctx: TenantCtxDep, container: ContainerDep, body: Question):
    try:
        return container.knowledge_service.ask(ctx, body.space_id, body.question)
    except RetrievalError as exc:
        if str(exc) == "indexing":
            raise HTTPException(503, "资料正在索引，请重试") from None
        raise HTTPException(503, "资料问答暂不可用，请重试") from None


@router.get("/spaces")
def spaces(ctx: TenantCtxDep, container: ContainerDep):
    return container.knowledge_service.index.spaces(ctx)


@router.post("/spaces", status_code=201)
def create(ctx: TenantCtxDep, container: ContainerDep, body: Space):
    from packages.platform_core.domain.rbac import require_org_admin

    vis = body.visibility.lower()
    if vis not in {"personal", "tenant"}:
        raise HTTPException(400, "visibility must be 'personal' or 'tenant'")
    if vis == "tenant":
        require_org_admin(ctx, action="knowledge.create_org_space")
    return container.knowledge_service.index.create(ctx, body.name, visibility=vis)


@router.get("/spaces/{space}/files")
def documents(ctx: TenantCtxDep, container: ContainerDep, space: str):
    return container.knowledge_service.index.documents(ctx, space)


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
    container.knowledge_service.index.remove(ctx, space, file_id)
    container.memory_service.propagate_revocation(ctx, resource_type="file", resource_id=file_id)


@router.get("/runs/{run_id}/sources")
def sources(ctx: TenantCtxDep, container: ContainerDep, run_id: str):
    run = container.agent_run_service.get_run(ctx, run_id)
    allowed_spaces = container.agent_run_service.resolve_run_knowledge_spaces(ctx, run)
    if not allowed_spaces:
        return []
    return container.knowledge_service.index.sources(ctx, run_id, allowed_spaces=allowed_spaces)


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
