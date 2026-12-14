"""Control Plane HTTP API v1 (`/api/v1`)."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import text

from apps.api.dependencies import ContainerDep, PrincipalDep, TenantCtxDep
from packages.platform_core.domain.credentials import CredentialPermission, CredentialScope, CredentialType
from packages.platform_core.domain.tenancy import ProjectRole, TenantRole

router = APIRouter(prefix="/api/v1", tags=["v1"])


class UpdateProfileRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)


class CreateTenantRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(min_length=2, max_length=64)


class AddMemberRequest(BaseModel):
    principal_id: str = Field(min_length=1)
    role: TenantRole = TenantRole.MEMBER


class CreateWorkspaceRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class CreateProjectRequest(BaseModel):
    workspace_id: str = Field(min_length=1)
    name: str = Field(min_length=1, max_length=120)
    description: str = ""


class UpdateProjectRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    archived: bool | None = None


class AddProjectMemberRequest(BaseModel):
    principal_id: str = Field(min_length=1)
    role: ProjectRole = ProjectRole.VIEWER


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


@router.get("/health")
def health(container: ContainerDep) -> dict[str, object]:
    with container.db.unscoped_transaction() as conn:
        pg_ok = conn.execute(text("SELECT 1")).scalar() == 1
    return {
        "status": "ok" if pg_ok else "degraded",
        "postgres": pg_ok,
        "redis": container.redis.ping(),
        "openbao": container.vault.health(),
    }


@router.get("/me")
def me(principal: PrincipalDep, container: ContainerDep) -> dict[str, object]:
    memberships = container.identity_service.list_memberships(principal)
    enriched: list[dict[str, object]] = []
    for m in memberships:
        try:
            ctx = container.identity_service.resolve_tenant_context(principal, m.tenant_id)
            tenant = container.tenancy_service.get_tenant(ctx)
            workspaces = container.tenancy_service.list_workspaces(ctx)
            default_ws = next((w for w in workspaces if w.kind.value == "personal"), workspaces[0] if workspaces else None)
            enriched.append(
                {
                    "tenant_id": m.tenant_id,
                    "role": m.role.value,
                    "tenant_name": tenant.name if tenant else m.tenant_id,
                    "tenant_slug": tenant.slug if tenant else "",
                    "workspace_id": default_ws.workspace_id if default_ws else "",
                }
            )
        except (KeyError, ValueError, RuntimeError):
            enriched.append({"tenant_id": m.tenant_id, "role": m.role.value})
    return {
        "principal_id": principal.principal_id,
        "email": principal.email,
        "display_name": principal.display_name,
        "memberships": enriched,
    }


@router.patch("/me")
def update_me(
    body: UpdateProfileRequest,
    principal: PrincipalDep,
    container: ContainerDep,
) -> dict[str, object]:
    cleaned = body.display_name.strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail="display_name cannot be blank")
    with container.db.unscoped_transaction() as conn:
        row = conn.execute(
            text(
                "UPDATE identity.users SET display_name = :name "
                "WHERE principal_id = :pid "
                "RETURNING principal_id, email, display_name"
            ),
            {"name": cleaned, "pid": principal.principal_id},
        ).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="User not found")
    return {
        "principal_id": str(row["principal_id"]),
        "email": str(row["email"]),
        "display_name": str(row["display_name"]),
    }


@router.post("/tenants", status_code=201)
def create_tenant(
    body: CreateTenantRequest,
    principal: PrincipalDep,
    container: ContainerDep,
) -> dict[str, object]:
    tenant, _ctx, personal_ws = container.tenancy_service.create_tenant(
        principal, name=body.name, slug=body.slug
    )
    return {
        "tenant_id": tenant.tenant_id,
        "slug": tenant.slug,
        "name": tenant.name,
        "personal_workspace_id": personal_ws.workspace_id,
    }


@router.post("/tenants/members", status_code=201)
def add_member(
    body: AddMemberRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    membership, personal_ws = container.tenancy_service.add_member(
        ctx, target_principal_id=body.principal_id, role=body.role
    )
    return {
        "tenant_id": membership.tenant_id,
        "principal_id": membership.principal_id,
        "role": membership.role.value,
        "personal_workspace_id": personal_ws.workspace_id,
    }


@router.get("/tenants/members")
def list_members(ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, str]]:
    members = container.tenancy_service.list_members(ctx)
    if not members:
        return []
    pids = [m.principal_id for m in members]
    users: dict[str, tuple[str, str]] = {}
    with container.db.tenant_transaction(ctx) as conn:
        rows = conn.execute(
            text("SELECT principal_id, display_name, email FROM identity.users WHERE principal_id = ANY(:pids)"),
            {"pids": pids},
        ).mappings().all()
        for r in rows:
            users[str(r["principal_id"])] = (str(r["display_name"] or ""), str(r["email"] or ""))
    return [
        {
            "tenant_id": m.tenant_id,
            "principal_id": m.principal_id,
            "role": m.role.value,
            "display_name": users.get(m.principal_id, ("", ""))[0],
            "email": users.get(m.principal_id, ("", ""))[1],
        }
        for m in members
    ]


@router.delete("/tenants/members/{principal_id}", status_code=204)
def remove_member(principal_id: str, ctx: TenantCtxDep, container: ContainerDep) -> Response:
    removed = container.tenancy_service.remove_member(ctx, target_principal_id=principal_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Member not found")
    container.memory_service.propagate_member_revocation(ctx, target_principal_id=principal_id)
    return Response(status_code=204)


@router.get("/workspaces")
def list_workspaces(ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, str]]:
    return [
        {
            "workspace_id": w.workspace_id,
            "tenant_id": w.tenant_id,
            "name": w.name,
            "kind": w.kind.value,
            "owner_principal_id": w.owner_principal_id,
        }
        for w in container.tenancy_service.list_workspaces(ctx)
    ]


@router.post("/workspaces", status_code=201)
def create_team_workspace(
    body: CreateWorkspaceRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, str]:
    ws = container.tenancy_service.create_team_workspace(ctx, name=body.name)
    return {
        "workspace_id": ws.workspace_id,
        "tenant_id": ws.tenant_id,
        "name": ws.name,
        "kind": ws.kind.value,
        "owner_principal_id": ws.owner_principal_id,
    }


@router.post("/projects", status_code=201)
def create_project(
    body: CreateProjectRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, str]:
    prj = container.tenancy_service.create_project(
        ctx, workspace_id=body.workspace_id, name=body.name, description=body.description
    )
    return {
        "project_id": prj.project_id,
        "tenant_id": prj.tenant_id,
        "workspace_id": prj.workspace_id,
        "name": prj.name,
    }


@router.get("/projects")
def list_projects(
    ctx: TenantCtxDep,
    container: ContainerDep,
    workspace_id: str | None = None,
    include_archived: bool = False,
) -> list[dict[str, object]]:
    return [
        {
            "project_id": p.project_id,
            "tenant_id": p.tenant_id,
            "workspace_id": p.workspace_id,
            "name": p.name,
            "description": p.description,
            "archived": p.archived,
        }
        for p in container.tenancy_service.list_projects(
            ctx, workspace_id=workspace_id, include_archived=include_archived
        )
    ]


@router.get("/projects/{project_id}")
def get_project(
    project_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    p = container.tenancy_service.get_project(ctx, project_id)
    return {
        "project_id": p.project_id,
        "tenant_id": p.tenant_id,
        "workspace_id": p.workspace_id,
        "name": p.name,
        "description": p.description,
        "archived": p.archived,
    }


@router.patch("/projects/{project_id}")
def update_project(
    project_id: str,
    body: UpdateProjectRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    p = container.tenancy_service.update_project(
        ctx,
        project_id,
        name=body.name,
        description=body.description,
        archived=body.archived,
    )
    return {
        "project_id": p.project_id,
        "tenant_id": p.tenant_id,
        "workspace_id": p.workspace_id,
        "name": p.name,
        "description": p.description,
        "archived": p.archived,
    }


@router.get("/projects/{project_id}/members")
def list_project_members(
    project_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> list[dict[str, str]]:
    return [
        {"project_id": m.project_id, "principal_id": m.principal_id, "role": m.role.value}
        for m in container.tenancy_service.list_project_members(ctx, project_id)
    ]


@router.post("/projects/{project_id}/members", status_code=201)
def add_project_member(
    project_id: str,
    body: AddProjectMemberRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, str]:
    member = container.tenancy_service.add_project_member(
        ctx, project_id=project_id, target_principal_id=body.principal_id, role=body.role
    )
    return {
        "project_id": member.project_id,
        "principal_id": member.principal_id,
        "role": member.role.value,
    }


@router.delete("/projects/{project_id}/members/{principal_id}", status_code=204)
def remove_project_member(
    project_id: str,
    principal_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> Response:
    removed = container.tenancy_service.remove_project_member(
        ctx, project_id=project_id, target_principal_id=principal_id
    )
    if not removed:
        raise HTTPException(status_code=404, detail="Project member not found")
    container.memory_service.propagate_member_revocation(
        ctx, target_principal_id=principal_id, project_id=project_id
    )
    return Response(status_code=204)


@router.get("/projects/{project_id}/files")
def list_project_files(
    project_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> list[dict[str, object]]:
    container.tenancy_service.require_project_access(ctx, project_id)
    with container.db.tenant_transaction(ctx) as conn:
        rows = conn.execute(
            text(
                "SELECT file_id, workspace_id, filename, content_type, size_bytes, source, created_at "
                "FROM artifact.files WHERE project_id = :pid AND status = 'ready' ORDER BY created_at DESC"
            ),
            {"pid": project_id},
        ).mappings().all()
    return [
        {
            "file_id": r["file_id"],
            "workspace_id": r["workspace_id"],
            "filename": r["filename"],
            "content_type": r["content_type"],
            "size_bytes": r["size_bytes"],
            "source": r["source"],
            "created_at": r["created_at"].isoformat(),
        }
        for r in rows
    ]


@router.put("/projects/{project_id}/files/{file_id}", status_code=204)
def attach_project_file(
    project_id: str,
    file_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> Response:
    container.tenancy_service.require_project_access(ctx, project_id, minimum_role=ProjectRole.EDITOR)
    container.file_service.get_file(ctx, file_id)
    with container.db.tenant_transaction(ctx) as conn:
        res = conn.execute(
            text("UPDATE artifact.files SET project_id = :pid WHERE file_id = :fid AND status = 'ready'"),
            {"pid": project_id, "fid": file_id},
        )
        if res.rowcount == 0:
            raise HTTPException(status_code=404, detail="File not found")
    return Response(status_code=204)


@router.delete("/projects/{project_id}/files/{file_id}", status_code=204)
def detach_project_file(
    project_id: str,
    file_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> Response:
    container.tenancy_service.require_project_access(ctx, project_id, minimum_role=ProjectRole.EDITOR)
    with container.db.tenant_transaction(ctx) as conn:
        conn.execute(
            text("UPDATE artifact.files SET project_id = NULL WHERE file_id = :fid AND project_id = :pid"),
            {"pid": project_id, "fid": file_id},
        )
    container.memory_service.propagate_revocation(ctx, resource_type="file", resource_id=file_id)
    return Response(status_code=204)


@router.put("/workspaces/{workspace_id}/files/{relative_path:path}", status_code=201)
async def upload_workspace_file(
    workspace_id: str,
    relative_path: str,
    request: Request,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    data = await request.body()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file payload")
    content_type = request.headers.get("content-type", "application/octet-stream")
    key = container.storage_service.upload_file(
        ctx,
        workspace_id=workspace_id,
        relative_path=relative_path,
        data=data,
        content_type=content_type,
    )
    return {"object_key": key, "size": len(data)}


@router.get("/workspaces/{workspace_id}/files/{relative_path:path}")
def download_workspace_file(
    workspace_id: str,
    relative_path: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> Response:
    data = container.storage_service.download_file(ctx, workspace_id=workspace_id, relative_path=relative_path)
    return Response(content=data, media_type="application/octet-stream")


@router.post("/credentials", status_code=201)
def create_credential(
    body: CreateCredentialRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    meta = container.vault_service.create_credential(
        ctx,
        name=body.name,
        credential_type=body.credential_type,
        scope=body.scope,
        secret_payload=body.secret_payload,
        project_id=body.project_id,
    )
    return {
        "credential_id": meta.credential_id,
        "name": meta.name,
        "credential_type": meta.credential_type.value,
        "scope": meta.scope.value,
        "project_id": meta.project_id,
    }


@router.get("/credentials")
def list_credentials(ctx: TenantCtxDep, container: ContainerDep) -> list[dict[str, object]]:
    return [
        {
            "credential_id": c.credential_id,
            "name": c.name,
            "credential_type": c.credential_type.value,
            "scope": c.scope.value,
            "project_id": c.project_id,
            "version": c.version,
            "rotated_at": c.rotated_at.isoformat() if c.rotated_at else None,
            "revoked": c.is_revoked,
            "created_at": c.created_at.isoformat(),
        }
        for c in container.vault_service.list_credentials(ctx)
    ]


@router.get("/credentials/{credential_id}/grants")
def list_credential_grants(
    credential_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> list[dict[str, object]]:
    return [
        {
            "grant_id": g.grant_id,
            "credential_id": g.credential_id,
            "grantee_principal_id": g.grantee_principal_id,
            "permissions": sorted(p.value for p in g.permissions),
            "created_at": g.created_at.isoformat(),
        }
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
    return {
        "credential_id": rotated.credential_id,
        "version": rotated.version,
        "rotated_at": rotated.rotated_at.isoformat() if rotated.rotated_at else None,
    }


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
    return {
        "grant_id": grant.grant_id,
        "credential_id": grant.credential_id,
        "grantee_principal_id": grant.grantee_principal_id,
        "permissions": sorted(p.value for p in grant.permissions),
    }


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


@router.get("/audit/events")
def list_audit_events(
    ctx: TenantCtxDep,
    container: ContainerDep,
    limit: int = 100,
) -> list[dict[str, object]]:
    return [
        {
            "audit_id": e.audit_id,
            "tenant_id": e.tenant_id,
            "principal_id": e.principal_id,
            "action": e.action,
            "resource_type": e.resource_type,
            "resource_id": e.resource_id,
            "outcome": e.outcome.value,
            "metadata": dict(e.metadata),
            "created_at": e.created_at.isoformat(),
        }
        for e in container.tenancy_service.list_audit_events(ctx, limit=limit)
    ]


class UpdateQuotaRequest(BaseModel):
    principal_id: str | None = None
    max_active_runs: int | None = None
    max_subagent_concurrency: int | None = None
    max_workflow_concurrency: int | None = None
    max_group_concurrency: int | None = None
    daily_token_budget: int | None = None
    max_storage_bytes: int | None = None
    max_knowledge_spaces: int | None = None
    daily_connector_calls: int | None = None


@router.get("/quotas")
def get_quota_policy(
    ctx: TenantCtxDep,
    container: ContainerDep,
    principal_id: str | None = None,
) -> dict[str, object]:
    p = container.quota_service.get_policy(ctx, principal_id=principal_id)
    return {
        "tenant_id": p.tenant_id,
        "principal_id": p.principal_id,
        "max_active_runs": p.max_active_runs,
        "max_subagent_concurrency": p.max_subagent_concurrency,
        "max_workflow_concurrency": p.max_workflow_concurrency,
        "max_group_concurrency": p.max_group_concurrency,
        "daily_token_budget": p.daily_token_budget,
        "max_storage_bytes": p.max_storage_bytes,
        "max_knowledge_spaces": p.max_knowledge_spaces,
        "daily_connector_calls": p.daily_connector_calls,
    }


@router.put("/quotas")
def update_quota_policy(
    body: UpdateQuotaRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    p = container.quota_service.set_policy(ctx, **body.model_dump(exclude_unset=True))
    return {
        "tenant_id": p.tenant_id,
        "principal_id": p.principal_id,
        "max_active_runs": p.max_active_runs,
        "max_subagent_concurrency": p.max_subagent_concurrency,
        "max_workflow_concurrency": p.max_workflow_concurrency,
        "max_group_concurrency": p.max_group_concurrency,
        "daily_token_budget": p.daily_token_budget,
        "max_storage_bytes": p.max_storage_bytes,
        "max_knowledge_spaces": p.max_knowledge_spaces,
        "daily_connector_calls": p.daily_connector_calls,
    }


@router.get("/quotas/usage")
def get_quota_usage(ctx: TenantCtxDep, container: ContainerDep) -> dict[str, object]:
    u = container.quota_service.get_usage(ctx)
    p = container.quota_service.get_policy(ctx)
    return {
        "usage": {
            "active_runs": u.active_runs,
            "workflow_concurrency": u.workflow_concurrency,
            "group_concurrency": u.group_concurrency,
            "storage_bytes": u.storage_bytes,
            "knowledge_spaces": u.knowledge_spaces,
        },
        "limits": {
            "max_active_runs": p.max_active_runs,
            "max_workflow_concurrency": p.max_workflow_concurrency,
            "max_group_concurrency": p.max_group_concurrency,
            "max_storage_bytes": p.max_storage_bytes,
            "max_knowledge_spaces": p.max_knowledge_spaces,
            "daily_token_budget": p.daily_token_budget,
            "daily_connector_calls": p.daily_connector_calls,
        },
    }
