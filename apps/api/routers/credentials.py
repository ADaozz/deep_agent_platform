"""Vault permissions and browser session import."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, TenantCtxDep
from apps.api.views import public_fields
from packages.platform_core.domain.credentials import CredentialPermission, CredentialScope, CredentialType

router = APIRouter()


class CreateCredentialRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    credential_type: CredentialType
    scope: CredentialScope
    secret_payload: dict[str, str]
    project_id: str | None = None


class GrantCredentialRequest(BaseModel):
    grantee_principal_id: str = Field(min_length=1)
    permissions: list[CredentialPermission]


class RotateCredentialRequest(BaseModel):
    secret_payload: dict[str, str]


@router.post("/credentials", status_code=201)
def create_credential(
    body: CreateCredentialRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    meta = container.vault_service.create_credential(ctx, **body.model_dump())
    return public_fields(meta, "credential_id name credential_type scope project_id")


@router.get("/credentials")
def list_credentials(
    ctx: TenantCtxDep,
    container: ContainerDep,
    scope: CredentialScope | None = None,
    project_id: str | None = None,
) -> list[dict[str, object]]:
    creds = container.vault_service.list_credentials(ctx, scope=scope, project_id=project_id)
    browser_meta_map: dict[str, dict[str, object]] = {}
    if any(c.credential_type is CredentialType.BROWSER_SESSION for c in creds):
        try:
            browser_meta_map = container.browser_session_service.list_personal_session_summaries(ctx)
        except Exception:  # noqa: BLE001
            browser_meta_map = {}
    bindings_map: dict[str, list[dict[str, object]]] = {}
    try:
        bindings_map = container.connector_service.list_credential_bindings(ctx)
    except Exception:  # noqa: BLE001
        bindings_map = {}
    return [
        public_fields(
            c, "credential_id name credential_type scope project_id version rotated_at created_at",
            revoked=c.is_revoked,
            browser_meta=browser_meta_map.get(c.credential_id),
            bindings=bindings_map.get(c.credential_id, []),
        )
        for c in creds
    ]


@router.get("/credentials/{credential_id}/grants")
def list_credential_grants(
    credential_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> list[dict[str, object]]:
    return [
        public_fields(
            g, "grant_id credential_id grantee_principal_id created_at",
            permissions=sorted(p.value for p in g.permissions),
        )
        for g in container.vault_service.list_grants(ctx, credential_id)
    ]


@router.delete("/credentials/{credential_id}/grants/{grantee_principal_id}", status_code=204)
def revoke_credential_grant(
    credential_id: str,
    grantee_principal_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> Response:
    if not container.vault_service.revoke_grant(ctx, credential_id, grantee_principal_id):
        raise HTTPException(status_code=404, detail="Grant not found")
    return Response(status_code=204)


@router.post("/credentials/{credential_id}/rotate")
def rotate_credential(
    credential_id: str,
    body: RotateCredentialRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    rotated = container.vault_service.rotate_credential(
        ctx,
        credential_id,
        secret_payload=body.secret_payload,
    )
    reactivated = 0
    try:
        reactivated = container.connector_service.reactivate_connections_for_credential(ctx, credential_id)
    except Exception:  # noqa: BLE001
        reactivated = 0
    return public_fields(rotated, "credential_id version rotated_at", reactivated_connections=reactivated)


@router.post("/credentials/{credential_id}/grants", status_code=201)
def grant_credential(
    credential_id: str,
    body: GrantCredentialRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    grant = container.vault_service.grant_permission(
        ctx,
        credential_id=credential_id,
        grantee_principal_id=body.grantee_principal_id,
        permissions=frozenset(body.permissions),
    )
    return public_fields(
        grant, "grant_id credential_id grantee_principal_id",
        permissions=sorted(p.value for p in grant.permissions),
    )


@router.get("/credentials/{credential_id}/reveal")
def reveal_credential(
    credential_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, str]:
    return container.vault_service.reveal_secret(ctx, credential_id)


@router.post("/credentials/{credential_id}/revoke")
def revoke_credential(
    credential_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    revoked = container.vault_service.revoke_credential(ctx, credential_id)
    return {"credential_id": revoked.credential_id, "revoked": revoked.is_revoked}


class SyncBrowserSessionCdpRequest(BaseModel):
    name: str = Field(default="", max_length=120)
    allowed_domains: list[str] = Field(min_length=1)
    cdp_url: str = Field(default="http://127.0.0.1:9222", max_length=256)
    user_confirmed: bool = False
    create_connector: bool = False
    connector_slug: str | None = Field(default=None, max_length=33)
    base_url: str | None = Field(default=None, max_length=512)


class ImportBrowserSessionRequest(BaseModel):
    name: str = Field(default="", max_length=120)
    allowed_domains: list[str] = Field(min_length=1)
    source_format: str = Field(pattern="^(cookie_header|curl|storage_state)$")
    payload: str = Field(min_length=1, max_length=200000)
    user_confirmed: bool = False
    create_connector: bool = False
    connector_slug: str | None = Field(default=None, max_length=33)
    base_url: str | None = Field(default=None, max_length=512)


@router.post("/credentials/browser-session/sync-cdp", status_code=201)
def sync_browser_session_cdp(
    body: SyncBrowserSessionCdpRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    """Capture domain-whitelisted cookies from a loopback Chrome CDP endpoint.

    Deployment boundary: applies ONLY to local or self-hosted single-host deployments where
    the API server shares loopback (`127.0.0.1`/`localhost`) with the user's Chrome instance.
    Remote/SaaS deployments MUST use `/credentials/browser-session/import` (or a client companion).
    """
    summary = container.browser_session_service.sync_from_chrome_cdp(ctx, **body.model_dump())
    return summary.to_dict()


@router.post("/credentials/browser-session/import", status_code=201)
def import_browser_session(
    body: ImportBrowserSessionRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    summary = container.browser_session_service.import_session(ctx, **body.model_dump())
    return summary.to_dict()


class RefreshBrowserSessionRequest(BaseModel):
    mode: Literal["cdp", "import"] = "cdp"
    credential_id: str | None = None
    installation_id: str | None = None
    allowed_domains: list[str] | None = None
    cdp_url: str = Field(default="http://127.0.0.1:9222", max_length=256)
    source_format: str | None = Field(default=None, pattern="^(cookie_header|curl|storage_state)$")
    payload: str | None = Field(default=None, max_length=200000)
    user_confirmed: bool = False
    run_test: bool = True


@router.get("/credentials/browser-session/cdp-status")
def get_browser_session_cdp_status(
    ctx: TenantCtxDep,
    container: ContainerDep,
    cdp_url: str = "http://127.0.0.1:9222",
) -> dict[str, object]:
    del ctx
    return container.browser_session_service.probe_cdp_status(cdp_url=cdp_url)


@router.post("/credentials/browser-session/refresh")
def refresh_browser_session(
    body: RefreshBrowserSessionRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    if body.mode == "cdp":
        summary = container.browser_session_service.refresh_session_from_cdp(
            ctx,
            credential_id=body.credential_id,
            installation_id=body.installation_id,
            allowed_domains=body.allowed_domains,
            cdp_url=body.cdp_url,
            user_confirmed=body.user_confirmed,
        )
    else:
        if not body.source_format or not body.payload:
            raise HTTPException(status_code=400, detail="import mode requires source_format and payload")
        summary = container.browser_session_service.refresh_session_from_import(
            ctx,
            credential_id=body.credential_id,
            installation_id=body.installation_id,
            allowed_domains=body.allowed_domains,
            source_format=body.source_format,
            payload=body.payload,
            user_confirmed=body.user_confirmed,
        )

    test_result: dict[str, object] | None = None
    target_inst_id = summary.installation_id or body.installation_id
    if body.run_test and target_inst_id:
        try:
            test_result = container.connector_service.test_installation(ctx, target_inst_id)
        except Exception as exc:  # noqa: BLE001
            test_result = {"ok": False, "installation_id": target_inst_id, "error": str(exc)[:240]}
    return {"summary": summary.to_dict(), "test_result": test_result}


@router.get("/credentials/{credential_id}/browser-session/meta")
def get_browser_session_metadata(
    credential_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    summary = container.browser_session_service.get_redacted_metadata(ctx, credential_id)
    return summary.to_dict()
