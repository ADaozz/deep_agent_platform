"""Connector definitions, installations, grants and connections."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, TenantCtxDep
from apps.api.views import public_fields
from packages.platform_core.domain.capability_catalog import list_connector_catalog
from packages.platform_core.domain.connectors import (
    ConnectorAuthMode,
    ConnectorAuthType,
    ConnectorConnection,
    ConnectorDefinition,
    ConnectorGrant,
    ConnectorInstallation,
    ConnectorScope,
    ConnectorTransport,
)
from packages.platform_core.domain.http_scenarios import HttpEntryGroup, list_http_scenarios

router = APIRouter()


def _serialize_connector_def(d: ConnectorDefinition) -> dict[str, Any]:
    return public_fields(
        d,
        "definition_id scope project_id slug display_name description transport endpoint_url stdio_command "
        "stdio_args stdio_env_allowlist auth_type api_key_header oauth_config enabled created_at "
        "updated_at",
    )


def _serialize_connector_inst(i: ConnectorInstallation) -> dict[str, Any]:
    return public_fields(
        i,
        "installation_id definition_id scope project_id auth_mode service_credential_id enabled revoked_at "
        "cached_tools last_tested_at last_test_status last_test_error created_at updated_at",
        tool_policies=dict(i.tool_policies or {}),
    )


def _serialize_connector_conn(c: ConnectorConnection) -> dict[str, Any]:
    return public_fields(
        c,
        "connection_id installation_id principal_id credential_id status account_label scopes "
        "token_expires_at revoked_at last_used_at created_at updated_at",
    )


def _serialize_connector_grant(g: ConnectorGrant) -> dict[str, Any]:
    return public_fields(
        g,
        "grant_id installation_id principal_id project_id allowed_tools tool_policies max_calls_per_run "
        "enabled revoked_at created_at updated_at",
    )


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


class HttpPreflightRequest(BaseModel):
    scenario_id: str | None = None
    target_url: str | None = Field(default=None, max_length=2048)
    connector_id: str | None = None
    workflow_visibility: str = "personal"
    project_id: str | None = None
    run_live_test: bool = True


@router.get("/connectors/catalog")
def get_connector_catalog(ctx: TenantCtxDep) -> list[dict[str, Any]]:
    del ctx
    return list_connector_catalog()


@router.get("/connectors/http-scenarios")
def get_http_scenarios(
    ctx: TenantCtxDep,
    entry_group: HttpEntryGroup | None = None,
) -> list[dict[str, Any]]:
    del ctx
    return list_http_scenarios(entry_group=entry_group)


@router.post("/connectors/http-preflight")
def preflight_http_connector(
    body: HttpPreflightRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    return container.connector_service.preflight_http_access(ctx, **body.model_dump())


@router.get("/connectors/definitions")
def list_connector_definitions(ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, Any]]:
    return [_serialize_connector_def(d) for d in container.connector_service.list_definitions(ctx)]


@router.post("/connectors/definitions", status_code=201)
def create_connector_definition(
    body: CreateConnectorDefinitionRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    created = container.connector_service.create_definition(ctx, **body.model_dump())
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
    inst = container.connector_service.create_installation(ctx, **body.model_dump())
    return _serialize_connector_inst(inst)


@router.patch("/connectors/installations/{installation_id}")
def update_connector_installation(
    installation_id: str,
    body: UpdateConnectorInstallationRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, Any]:
    updated = container.connector_service.update_installation(ctx, installation_id, **body.model_dump())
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
    conn = container.connector_service.connect_personal(ctx, installation_id=installation_id, **body.model_dump())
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
    conn = container.connector_service.complete_oauth(ctx, installation_id=installation_id, **body.model_dump())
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
    grant = container.connector_service.create_grant(ctx, **body.model_dump())
    return _serialize_connector_grant(grant)


@router.delete("/connectors/grants/{grant_id}", status_code=204)
def revoke_connector_grant(grant_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    if not container.connector_service.revoke_grant(ctx, grant_id):
        raise HTTPException(status_code=404, detail="Connector grant not found")
    return Response(status_code=204)
