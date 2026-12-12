from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, UploadFile
from pydantic import BaseModel, StringConstraints

from apps.api.dependencies import ContainerDep, TenantCtxDep
from packages.platform_core.application.rag import RetrievalError

router = APIRouter(prefix="/api/v1/knowledge", tags=["knowledge"])


class Question(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
    space_id: str = "base"


class Space(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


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
    return container.knowledge_service.index.create(ctx, body.name)


@router.get("/spaces/{space}/files")
def documents(ctx: TenantCtxDep, container: ContainerDep, space: str):
    return container.knowledge_service.index.documents(ctx, space)


@router.put("/spaces/{space}/files/{file_id}", status_code=204)
def include(ctx: TenantCtxDep, container: ContainerDep, space: str, file_id: str):
    container.knowledge_service.include(ctx, space, file_id)


@router.post("/spaces/{space}/uploads", status_code=201)
def upload(
    ctx: TenantCtxDep, container: ContainerDep, space: str, file: UploadFile, workspace_id: Annotated[str, Form()]
):
    service = container.knowledge_service
    return service.upload(ctx, space, workspace_id, file.filename or "", file.file.read(service.max_bytes + 1))


@router.delete("/spaces/{space}/files/{file_id}", status_code=204)
def remove(ctx: TenantCtxDep, container: ContainerDep, space: str, file_id: str):
    container.knowledge_service.index.remove(ctx, space, file_id)
