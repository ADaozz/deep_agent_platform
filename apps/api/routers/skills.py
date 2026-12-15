"""Versioned skills and draft publication."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, TenantCtxDep
from apps.api.views import public_fields
from packages.platform_core.domain.skills import (
    MAX_PACKAGE_BYTES,
    SkillRecord,
    SkillScope,
    SkillVersionRecord,
)

router = APIRouter()


def _serialize_skill(s: SkillRecord) -> dict[str, Any]:
    return public_fields(
        s,
        "skill_id scope project_id slug name description license compatibility allowed_tools metadata "
        "active_version enabled created_at updated_at",
    )


def _serialize_skill_version(v: SkillVersionRecord) -> dict[str, Any]:
    return public_fields(
        v,
        "skill_id version_sha256 scope project_id source_type source_ref size_bytes file_list frontmatter "
        "created_at",
    )


class UploadSkillRequest(BaseModel):
    scope: SkillScope = SkillScope.PERSONAL
    project_id: str | None = None
    files: dict[str, str] = Field(min_length=1)
    source_ref: str | None = None


class ImportGitSkillRequest(BaseModel):
    scope: SkillScope = SkillScope.PERSONAL
    project_id: str | None = None
    repo_url: str = Field(min_length=4, max_length=512)
    ref: str = Field(min_length=1, max_length=128)
    subpath: str = ""


class UpdateSkillRequest(BaseModel):
    enabled: bool | None = None
    active_version: str | None = None


class TestSkillRequest(BaseModel):
    version_sha256: str | None = None


class BindProjectSkillRequest(BaseModel):
    pinned_version: str | None = None


@router.get("/skills")
def list_skills(
    ctx: TenantCtxDep,
    container: ContainerDep,
    scope: SkillScope | None = None,
    project_id: str | None = None,
) -> list[dict[str, Any]]:
    return container.skill_service.list_skills(ctx, scope=scope, project_id=project_id)


@router.post("/skills", status_code=201)
def upload_skill(body: UploadSkillRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    encoded = {k: v.encode("utf-8") for k, v in body.files.items()}
    skill, ver = container.skill_service.upload_files(
        ctx,
        scope=body.scope,
        project_id=body.project_id,
        files=encoded,
        source_type="upload",
        source_ref=body.source_ref,
    )
    return {"skill": _serialize_skill(skill), "version": _serialize_skill_version(ver)}


@router.post("/skills/import/zip", status_code=201)
def import_skill_zip(
    ctx: TenantCtxDep,
    container: ContainerDep,
    file: Annotated[UploadFile, File(...)],
    scope: Annotated[SkillScope, Form()] = SkillScope.PERSONAL,
    project_id: Annotated[str | None, Form()] = None,
) -> dict[str, Any]:
    skill, ver = container.skill_service.import_zip(
        ctx,
        scope=scope,
        project_id=project_id,
        zip_bytes=file.file.read(MAX_PACKAGE_BYTES + 1),
        source_ref=file.filename,
    )
    return {"skill": _serialize_skill(skill), "version": _serialize_skill_version(ver)}


@router.post("/skills/import/git", status_code=201)
def import_skill_git(body: ImportGitSkillRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    skill, ver = container.skill_service.import_git(ctx, **body.model_dump())
    return {"skill": _serialize_skill(skill), "version": _serialize_skill_version(ver)}


@router.get("/skills/{skill_id}/versions")
def list_skill_versions(skill_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    return [_serialize_skill_version(v) for v in container.skill_service.list_versions(ctx, skill_id)]


@router.patch("/skills/{skill_id}")
def update_skill(
    skill_id: str,
    body: UpdateSkillRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    updated = container.skill_service.update_skill(ctx, skill_id, **body.model_dump())
    return _serialize_skill(updated)


@router.delete("/skills/{skill_id}", status_code=204)
def delete_skill(skill_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    if not container.skill_service.delete_skill(ctx, skill_id):
        raise HTTPException(status_code=404, detail="Skill not found")
    return Response(status_code=204)


@router.post("/skills/{skill_id}/test")
def test_skill(
    skill_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
    body: TestSkillRequest | None = None,
) -> dict[str, Any]:
    return container.skill_service.test_in_sandbox(
        ctx,
        skill_id,
        version_sha256=body.version_sha256 if body else None,
    )


@router.get("/projects/{project_id}/skills")
def list_project_skills(project_id: str, ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    return container.skill_service.list_project_skills(ctx, project_id)


@router.put("/projects/{project_id}/skills/{skill_id}")
def bind_project_skill(
    project_id: str,
    skill_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
    body: BindProjectSkillRequest | None = None,
) -> dict[str, Any]:
    container.skill_service.bind_project_skill(
        ctx,
        project_id,
        skill_id,
        pinned_version=body.pinned_version if body else None,
    )
    return {"project_id": project_id, "skill_id": skill_id, "pinned_version": body.pinned_version if body else None}


@router.delete("/projects/{project_id}/skills/{skill_id}", status_code=204)
def unbind_project_skill(project_id: str, skill_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    if not container.skill_service.unbind_project_skill(ctx, project_id, skill_id):
        raise HTTPException(status_code=404, detail="Project skill binding not found")
    return Response(status_code=204)


class SkillBuilderExtractRequest(BaseModel):
    conversation_id: str = Field(min_length=1)
    branch_id: str | None = None
    focus_hint: str = ""


class SkillBuilderValidateRequest(BaseModel):
    slug: str = Field(min_length=2, max_length=64)
    description: str = Field(min_length=1, max_length=1024)
    instructions: str = Field(min_length=1)
    scripts: dict[str, str] = Field(default_factory=dict)
    references: dict[str, str] = Field(default_factory=dict)
    license_text: str = "MIT"
    test_command: str | None = None


class SkillBuilderPublishRequest(SkillBuilderValidateRequest):
    project_id: str | None = None
    scope: str = "personal"
    confirmed_by_user: bool = False


@router.post("/skills/builder/extract")
def extract_skill_blueprint(
    body: SkillBuilderExtractRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.skill_builder_service.extract_from_conversation(ctx, **body.model_dump())


@router.post("/skills/builder/validate")
def validate_skill_draft(
    body: SkillBuilderValidateRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.skill_builder_service.validate_and_test_draft(ctx, **body.model_dump())


@router.post("/skills/builder/publish", status_code=201)
def publish_skill_draft(
    body: SkillBuilderPublishRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.skill_builder_service.publish_draft(ctx, **body.model_dump())
