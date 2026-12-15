"""Model catalog administration."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, TenantCtxDep
from apps.api.views import public_fields
from packages.platform_core.domain.model_configs import ModelConfig, ModelScope

router = APIRouter()


def _serialize_model_config(cfg: ModelConfig) -> dict[str, Any]:
    return public_fields(
        cfg,
        "config_id scope project_id model_id display_name provider model_name api_format base_url "
        "credential_id context_window input_modalities reasoning_efforts is_default enabled "
        "last_test_status last_tested_at created_at updated_at",
    )


class CreateModelConfigRequest(BaseModel):
    scope: ModelScope = ModelScope.PERSONAL
    project_id: str | None = None
    model_id: str = Field(min_length=1, max_length=120)
    display_name: str = Field(min_length=1, max_length=120)
    provider: str = Field(default="openai_compatible", min_length=1, max_length=64)
    model_name: str = Field(min_length=1, max_length=160)
    api_format: str = Field(default="chat_completions", pattern="^(responses|chat_completions)$")
    base_url: str = Field(min_length=8, max_length=512)
    credential_id: str | None = None
    context_window: int = Field(default=128000, ge=0)
    input_modalities: list[str] = Field(default_factory=lambda: ["text"])
    reasoning_efforts: list[str] = Field(default_factory=list)
    is_default: bool = False
    enabled: bool = True


class UpdateModelConfigRequest(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    provider: str | None = Field(default=None, min_length=1, max_length=64)
    model_name: str | None = Field(default=None, min_length=1, max_length=160)
    api_format: str | None = Field(default=None, pattern="^(responses|chat_completions)$")
    base_url: str | None = Field(default=None, min_length=8, max_length=512)
    credential_id: str | None = None
    context_window: int | None = Field(default=None, ge=0)
    input_modalities: list[str] | None = None
    reasoning_efforts: list[str] | None = None
    is_default: bool | None = None
    enabled: bool | None = None


@router.get("/model-configs")
def list_model_configs(
    ctx: TenantCtxDep,
    container: ContainerDep,
    project_id: str | None = None,
) -> list[dict[str, Any]]:
    return [_serialize_model_config(c) for c in container.model_catalog_service.list_configs(ctx, project_id=project_id)]


@router.post("/model-configs", status_code=201)
def create_model_config(
    body: CreateModelConfigRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    created = container.model_catalog_service.create_config(
        ctx,
        scope=body.scope,
        project_id=body.project_id,
        model_id=body.model_id,
        display_name=body.display_name,
        provider=body.provider,
        model_name=body.model_name,
        api_format=body.api_format,
        base_url=body.base_url,
        credential_id=body.credential_id,
        context_window=body.context_window,
        input_modalities=tuple(body.input_modalities),
        reasoning_efforts=tuple(body.reasoning_efforts),
        is_default=body.is_default,
        enabled=body.enabled,
    )
    return _serialize_model_config(created)


@router.patch("/model-configs/{config_id}")
def update_model_config(
    config_id: str,
    body: UpdateModelConfigRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    patch = body.model_dump(exclude_unset=True)
    updated = container.model_catalog_service.update_config(ctx, config_id, patch)
    return _serialize_model_config(updated)


@router.delete("/model-configs/{config_id}", status_code=204)
def delete_model_config(
    config_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> Response:
    if not container.model_catalog_service.delete_config(ctx, config_id):
        raise HTTPException(status_code=404, detail="Model config not found")
    return Response(status_code=204)


@router.post("/model-configs/{config_id}/test")
def test_model_config(
    config_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.model_catalog_service.test_connectivity(ctx, config_id)
