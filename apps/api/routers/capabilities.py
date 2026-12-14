"""Capability Center Control Plane API: Online Models, Skills, and Connectors (`/api/v1`)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, TenantCtxDep
from packages.platform_core.adapters.postgres.connectors import (
    ConnectorAuthMode,
    ConnectorAuthType,
    ConnectorConnection,
    ConnectorDefinition,
    ConnectorGrant,
    ConnectorInstallation,
    ConnectorScope,
    ConnectorTransport,
)
from packages.platform_core.adapters.postgres.model_configs import ModelConfig, ModelScope
from packages.platform_core.adapters.postgres.skills import SkillRecord, SkillScope, SkillVersionRecord

router = APIRouter(prefix="/api/v1", tags=["capabilities"])


def _serialize_model_config(cfg: ModelConfig) -> dict[str, Any]:
    return {
        "config_id": cfg.config_id,
        "scope": cfg.scope.value,
        "project_id": cfg.project_id,
        "model_id": cfg.model_id,
        "display_name": cfg.display_name,
        "provider": cfg.provider,
        "model_name": cfg.model_name,
        "api_format": cfg.api_format,
        "base_url": cfg.base_url,
        "credential_id": cfg.credential_id,
        "context_window": cfg.context_window,
        "input_modalities": list(cfg.input_modalities),
        "reasoning_efforts": list(cfg.reasoning_efforts),
        "is_default": cfg.is_default,
        "enabled": cfg.enabled,
        "last_test_status": cfg.last_test_status,
        "last_tested_at": cfg.last_tested_at.isoformat() if cfg.last_tested_at else None,
        "created_at": cfg.created_at.isoformat(),
        "updated_at": cfg.updated_at.isoformat(),
    }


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


# ---------------------------------------------------------------------------
# Skill Center (agentskills.io specification)
# ---------------------------------------------------------------------------


def _serialize_skill(s: SkillRecord) -> dict[str, Any]:
    return {
        "skill_id": s.skill_id,
        "scope": s.scope.value,
        "project_id": s.project_id,
        "slug": s.slug,
        "name": s.name,
        "description": s.description,
        "license": s.license,
        "compatibility": s.compatibility,
        "allowed_tools": list(s.allowed_tools),
        "metadata": dict(s.metadata),
        "active_version": s.active_version,
        "enabled": s.enabled,
        "created_at": s.created_at.isoformat(),
        "updated_at": s.updated_at.isoformat(),
    }


def _serialize_skill_version(v: SkillVersionRecord) -> dict[str, Any]:
    return {
        "skill_id": v.skill_id,
        "version_sha256": v.version_sha256,
        "scope": v.scope.value,
        "project_id": v.project_id,
        "source_type": v.source_type,
        "source_ref": v.source_ref,
        "size_bytes": v.size_bytes,
        "file_list": list(v.file_list),
        "frontmatter": dict(v.frontmatter),
        "created_at": v.created_at.isoformat(),
    }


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
async def import_skill_zip(
    ctx: TenantCtxDep,
    container: ContainerDep,
    file: Annotated[UploadFile, File(...)],
    scope: Annotated[SkillScope, Form()] = SkillScope.PERSONAL,
    project_id: Annotated[str | None, Form()] = None,
) -> dict[str, Any]:
    data = await file.read()
    skill, ver = container.skill_service.import_zip(
        ctx,
        scope=scope,
        project_id=project_id,
        zip_bytes=data,
        source_ref=file.filename,
    )
    return {"skill": _serialize_skill(skill), "version": _serialize_skill_version(ver)}


@router.post("/skills/import/git", status_code=201)
def import_skill_git(body: ImportGitSkillRequest, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    skill, ver = container.skill_service.import_git(
        ctx,
        scope=body.scope,
        project_id=body.project_id,
        repo_url=body.repo_url,
        ref=body.ref,
        subpath=body.subpath,
    )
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
    updated = container.skill_service.update_skill(
        ctx,
        skill_id,
        enabled=body.enabled,
        active_version=body.active_version,
    )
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


# ---------------------------------------------------------------------------
# Connector Center (Definitions, Installations, Connections, OAuth, Grants)
# ---------------------------------------------------------------------------


def _serialize_connector_def(d: ConnectorDefinition) -> dict[str, Any]:
    return {
        "definition_id": d.definition_id,
        "scope": d.scope.value,
        "project_id": d.project_id,
        "slug": d.slug,
        "display_name": d.display_name,
        "description": d.description,
        "transport": d.transport.value,
        "endpoint_url": d.endpoint_url,
        "stdio_command": d.stdio_command,
        "stdio_args": list(d.stdio_args),
        "stdio_env_allowlist": list(d.stdio_env_allowlist),
        "auth_type": d.auth_type.value,
        "api_key_header": d.api_key_header,
        "oauth_config": dict(d.oauth_config),
        "enabled": d.enabled,
        "created_at": d.created_at.isoformat(),
        "updated_at": d.updated_at.isoformat(),
    }


def _serialize_connector_inst(i: ConnectorInstallation) -> dict[str, Any]:
    return {
        "installation_id": i.installation_id,
        "definition_id": i.definition_id,
        "scope": i.scope.value,
        "project_id": i.project_id,
        "auth_mode": i.auth_mode.value,
        "service_credential_id": i.service_credential_id,
        "tool_policies": dict(i.tool_policies or {}),
        "enabled": i.enabled,
        "revoked_at": i.revoked_at.isoformat() if i.revoked_at else None,
        "cached_tools": list(i.cached_tools),
        "last_tested_at": i.last_tested_at.isoformat() if i.last_tested_at else None,
        "last_test_status": i.last_test_status,
        "last_test_error": i.last_test_error,
        "created_at": i.created_at.isoformat(),
        "updated_at": i.updated_at.isoformat(),
    }


def _serialize_connector_conn(c: ConnectorConnection) -> dict[str, Any]:
    return {
        "connection_id": c.connection_id,
        "installation_id": c.installation_id,
        "principal_id": c.principal_id,
        "credential_id": c.credential_id,
        "status": c.status.value,
        "account_label": c.account_label,
        "scopes": list(c.scopes),
        "token_expires_at": c.token_expires_at.isoformat() if c.token_expires_at else None,
        "revoked_at": c.revoked_at.isoformat() if c.revoked_at else None,
        "last_used_at": c.last_used_at.isoformat() if c.last_used_at else None,
        "created_at": c.created_at.isoformat(),
        "updated_at": c.updated_at.isoformat(),
    }


def _serialize_connector_grant(g: ConnectorGrant) -> dict[str, Any]:
    return {
        "grant_id": g.grant_id,
        "installation_id": g.installation_id,
        "principal_id": g.principal_id,
        "project_id": g.project_id,
        "allowed_tools": list(g.allowed_tools),
        "tool_policies": dict(g.tool_policies),
        "max_calls_per_run": g.max_calls_per_run,
        "enabled": g.enabled,
        "revoked_at": g.revoked_at.isoformat() if g.revoked_at else None,
        "created_at": g.created_at.isoformat(),
        "updated_at": g.updated_at.isoformat(),
    }


class CreateConnectorDefinitionRequest(BaseModel):
    scope: ConnectorScope = ConnectorScope.PERSONAL
    project_id: str | None = None
    slug: str = Field(min_length=1, max_length=33)
    display_name: str = Field(min_length=1, max_length=120)
    description: str = ""
    transport: ConnectorTransport = ConnectorTransport.STREAMABLE_HTTP
    endpoint_url: str | None = None
    stdio_command: str | None = None
    stdio_args: list[str] = Field(default_factory=list)
    stdio_env_allowlist: list[str] = Field(default_factory=list)
    auth_type: ConnectorAuthType = ConnectorAuthType.NONE
    api_key_header: str = "X-API-Key"
    oauth_config: dict[str, Any] = Field(default_factory=dict)


class CreateConnectorInstallationRequest(BaseModel):
    definition_id: str = Field(min_length=1)
    scope: ConnectorScope = ConnectorScope.PERSONAL
    project_id: str | None = None
    auth_mode: ConnectorAuthMode | None = None
    service_credential_id: str | None = None


class UpdateConnectorInstallationRequest(BaseModel):
    enabled: bool | None = None
    tool_policies: dict[str, str] | None = None


class ConnectPersonalRequest(BaseModel):
    credential_id: str | None = None
    secret_payload: dict[str, str] | None = None
    account_label: str | None = None
    scopes: list[str] = Field(default_factory=list)


class StartOAuthRequest(BaseModel):
    redirect_uri: str = Field(min_length=4, max_length=512)


class CompleteOAuthRequest(BaseModel):
    code: str = Field(min_length=1)
    redirect_uri: str = Field(min_length=4, max_length=512)
    state: str = Field(min_length=1)
    account_label: str | None = None


class CreateConnectorGrantRequest(BaseModel):
    installation_id: str = Field(min_length=1)
    principal_id: str | None = None
    project_id: str | None = None
    allowed_tools: list[str] = Field(default_factory=list)
    tool_policies: dict[str, str] = Field(default_factory=dict)
    max_calls_per_run: int = Field(default=12, ge=1, le=200)


@router.get("/connectors/definitions")
def list_connector_definitions(ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    return [_serialize_connector_def(d) for d in container.connector_service.list_definitions(ctx)]


@router.post("/connectors/definitions", status_code=201)
def create_connector_definition(
    body: CreateConnectorDefinitionRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    created = container.connector_service.create_definition(
        ctx,
        scope=body.scope,
        project_id=body.project_id,
        slug=body.slug,
        display_name=body.display_name,
        description=body.description,
        transport=body.transport,
        endpoint_url=body.endpoint_url,
        stdio_command=body.stdio_command,
        stdio_args=body.stdio_args,
        stdio_env_allowlist=body.stdio_env_allowlist,
        auth_type=body.auth_type,
        api_key_header=body.api_key_header,
        oauth_config=body.oauth_config,
    )
    return _serialize_connector_def(created)


@router.delete("/connectors/definitions/{definition_id}", status_code=204)
def delete_connector_definition(definition_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    if not container.connector_service.delete_definition(ctx, definition_id):
        raise HTTPException(status_code=404, detail="Connector definition not found")
    return Response(status_code=204)


@router.get("/connectors/installations")
def list_connector_installations(ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    rows = container.connector_service.list_installations(ctx)
    return [
        {
            "installation": _serialize_connector_inst(r["installation"]),
            "definition": _serialize_connector_def(r["definition"]),
            "my_connection": _serialize_connector_conn(r["my_connection"]) if r["my_connection"] else None,
        }
        for r in rows
    ]


@router.post("/connectors/installations", status_code=201)
def create_connector_installation(
    body: CreateConnectorInstallationRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    inst = container.connector_service.create_installation(
        ctx,
        definition_id=body.definition_id,
        scope=body.scope,
        project_id=body.project_id,
        auth_mode=body.auth_mode,
        service_credential_id=body.service_credential_id,
    )
    return _serialize_connector_inst(inst)


@router.patch("/connectors/installations/{installation_id}")
def update_connector_installation(
    installation_id: str,
    body: UpdateConnectorInstallationRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    updated = container.connector_service.update_installation(
        ctx, installation_id, enabled=body.enabled, tool_policies=body.tool_policies
    )
    return _serialize_connector_inst(updated)


@router.delete("/connectors/installations/{installation_id}", status_code=204)
def revoke_connector_installation(installation_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    if not container.connector_service.revoke_installation(ctx, installation_id):
        raise HTTPException(status_code=404, detail="Connector installation not found")
    return Response(status_code=204)


class HttpSessionRequestBody(BaseModel):
    url: str = Field(min_length=4, max_length=2048)
    method: str = Field(default="GET", max_length=12)
    headers: dict[str, str] | None = None
    params: dict[str, Any] | None = None
    body: str | None = None
    json_body: Any = None


@router.post("/connectors/installations/{installation_id}/test")
def test_connector_installation(installation_id: str, ctx: TenantCtxDep, container: ContainerDep) -> dict[str, Any]:
    return container.connector_service.test_installation(ctx, installation_id)


@router.post("/connectors/installations/{installation_id}/http-session/request")
def invoke_http_session_connector(
    installation_id: str,
    body: HttpSessionRequestBody,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    tool_name = "http_session_get" if body.method.strip().upper() == "GET" else "http_session_request"
    return container.connector_service.invoke_installation_tool(
        ctx,
        installation_id=installation_id,
        tool_name=tool_name,
        arguments={
            "url": body.url,
            "method": body.method,
            "headers": body.headers,
            "params": body.params,
            "body": body.body,
            "json_body": body.json_body,
        },
    )


@router.post("/connectors/installations/{installation_id}/connect", status_code=201)
def connect_personal_connector(
    installation_id: str,
    body: ConnectPersonalRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    conn = container.connector_service.connect_personal(
        ctx,
        installation_id=installation_id,
        credential_id=body.credential_id,
        secret_payload=body.secret_payload,
        account_label=body.account_label,
        scopes=body.scopes,
    )
    return _serialize_connector_conn(conn)


@router.post("/connectors/installations/{installation_id}/oauth/start")
def start_connector_oauth(
    installation_id: str,
    body: StartOAuthRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, str]:
    return container.connector_service.start_oauth(ctx, installation_id=installation_id, redirect_uri=body.redirect_uri)


@router.post("/connectors/installations/{installation_id}/oauth/complete", status_code=201)
def complete_connector_oauth(
    installation_id: str,
    body: CompleteOAuthRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    conn = container.connector_service.complete_oauth(
        ctx,
        installation_id=installation_id,
        code=body.code,
        redirect_uri=body.redirect_uri,
        state=body.state,
        account_label=body.account_label,
    )
    return _serialize_connector_conn(conn)


@router.get("/connectors/connections")
def list_connector_connections(
    ctx: TenantCtxDep,
    container: ContainerDep,
    installation_id: str | None = None,
) -> list[dict[str, Any]]:
    return [_serialize_connector_conn(c) for c in container.connector_service.list_connections(ctx, installation_id=installation_id)]


@router.delete("/connectors/connections/{connection_id}", status_code=204)
def revoke_connector_connection(connection_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    if not container.connector_service.revoke_connection(ctx, connection_id):
        raise HTTPException(status_code=404, detail="Connector connection not found")
    return Response(status_code=204)


@router.get("/connectors/grants")
def list_connector_grants(
    ctx: TenantCtxDep,
    container: ContainerDep,
    installation_id: str | None = None,
) -> list[dict[str, Any]]:
    return [_serialize_connector_grant(g) for g in container.connector_service.list_grants(ctx, installation_id=installation_id)]


@router.post("/connectors/grants", status_code=201)
def create_connector_grant(
    body: CreateConnectorGrantRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    grant = container.connector_service.create_grant(
        ctx,
        installation_id=body.installation_id,
        principal_id=body.principal_id,
        project_id=body.project_id,
        allowed_tools=body.allowed_tools,
        tool_policies=body.tool_policies,
        max_calls_per_run=body.max_calls_per_run,
    )
    return _serialize_connector_grant(grant)


@router.delete("/connectors/grants/{grant_id}", status_code=204)
def revoke_connector_grant(grant_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    if not container.connector_service.revoke_grant(ctx, grant_id):
        raise HTTPException(status_code=404, detail="Connector grant not found")
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Skill Builder & Experience Distillation (Stage 4)
# ---------------------------------------------------------------------------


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
    scope: str = "personal"
    confirmed_by_user: bool = False


@router.post("/skills/builder/extract")
def extract_skill_blueprint(
    body: SkillBuilderExtractRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.skill_builder_service.extract_from_conversation(
        ctx,
        conversation_id=body.conversation_id,
        branch_id=body.branch_id,
        focus_hint=body.focus_hint,
    )


@router.post("/skills/builder/validate")
def validate_skill_draft(
    body: SkillBuilderValidateRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.skill_builder_service.validate_and_test_draft(
        ctx,
        slug=body.slug,
        description=body.description,
        instructions=body.instructions,
        scripts=body.scripts,
        references=body.references,
        license_text=body.license_text,
        test_command=body.test_command,
    )


@router.post("/skills/builder/publish", status_code=201)
def publish_skill_draft(
    body: SkillBuilderPublishRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.skill_builder_service.publish_draft(
        ctx,
        slug=body.slug,
        description=body.description,
        instructions=body.instructions,
        scope=body.scope,
        scripts=body.scripts,
        references=body.references,
        license_text=body.license_text,
        test_command=body.test_command,
        confirmed_by_user=body.confirmed_by_user,
    )
