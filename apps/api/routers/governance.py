"""Ownership, policies, quotas and audit."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, TenantCtxDep
from apps.api.views import public_fields
from packages.platform_core.domain.rbac import AuthorizationResolver
from packages.platform_core.domain.scope import (
    serialize_security_policy,
)

router = APIRouter()


class TransferOwnershipRequest(BaseModel):
    target_principal_id: str = Field(min_length=1)
    keep_former_as_admin: bool = True


class ReassignProjectOwnerRequest(BaseModel):
    new_owner_principal_id: str = Field(min_length=1)


class GovernanceArchiveProjectRequest(BaseModel):
    archived: bool = True


class UpdateSecurityPolicyRequest(BaseModel):
    allow_member_project_creation: bool | None = None
    allow_personal_connectors: bool | None = None
    allow_stdio_mcp: bool | None = None
    allowed_model_ids: list[str] | None = None
    blocked_tool_patterns: list[str] | None = None
    blocked_connector_targets: list[str] | None = None
    max_workflow_loop_iterations: int | None = Field(default=None, ge=1, le=50)


@router.post("/tenants/transfer-ownership")
def transfer_org_ownership(
    body: TransferOwnershipRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    new_owner, former = container.tenancy_service.transfer_org_ownership(ctx, **body.model_dump())
    return {
        "tenant_id": ctx.tenant_id,
        "new_owner_principal_id": new_owner.principal_id,
        "new_owner_role": new_owner.role.value,
        "former_owner_principal_id": former.principal_id,
        "former_owner_role": former.role.value,
    }


@router.get("/tenants/projects/directory")
def list_governance_project_directory(
    ctx: TenantCtxDep,
    container: ContainerDep,
    include_archived: bool = True,
) -> list[dict[str, object]]:
    return container.tenancy_service.list_governance_project_directory(ctx, include_archived=include_archived)


@router.get("/authz/effective")
def get_effective_authz(
    ctx: TenantCtxDep,
    container: ContainerDep,
    project_id: str | None = None,
) -> dict[str, object]:
    org_policy = container.policy_service.get_org_policy(ctx)
    project_membership = None
    project_policy = None
    project_tenant_id = ctx.tenant_id
    if project_id:
        proj = container.tenancy_service._projects.get_project(ctx, project_id)
        if proj is not None:
            project_tenant_id = proj.tenant_id
        project_membership = container.tenancy_service.get_project_member(ctx, project_id, ctx.principal_id)
        if project_membership is not None:
            project_policy = container.policy_service.get_project_policy(ctx, project_id)
    return AuthorizationResolver.describe_effective_permissions(
        ctx,
        org_policy=org_policy,
        project_id=project_id,
        project_tenant_id=project_tenant_id,
        project_membership=project_membership,
        project_policy=project_policy,
    )


@router.get("/policies/org")
def get_org_policy(ctx: TenantCtxDep, container: ContainerDep) -> dict[str, object]:
    policy = container.policy_service.get_org_policy(ctx)
    return {
        "policy": serialize_security_policy(policy),
        "effective": container.policy_service.get_effective_policy(ctx).to_dict(),
    }


@router.put("/policies/org")
def update_org_policy(
    body: UpdateSecurityPolicyRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    saved = container.policy_service.update_org_policy(ctx, **body.model_dump())
    return {
        "policy": serialize_security_policy(saved),
        "effective": container.policy_service.get_effective_policy(ctx).to_dict(),
    }


@router.get("/policies/projects/{project_id}")
def get_project_policy(
    project_id: str,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    org_policy = container.policy_service.get_org_policy(ctx)
    project_policy = container.policy_service.get_project_policy(ctx, project_id)
    effective = container.policy_service.get_effective_policy(ctx, project_id=project_id)
    return {
        "org_policy": serialize_security_policy(org_policy),
        "project_policy": serialize_security_policy(project_policy) if project_policy else None,
        "effective": effective.to_dict(),
    }


@router.put("/policies/projects/{project_id}")
def update_project_policy(
    project_id: str,
    body: UpdateSecurityPolicyRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    saved = container.policy_service.update_project_policy(
        ctx,
        project_id,
        allow_personal_connectors=body.allow_personal_connectors,
        allow_stdio_mcp=body.allow_stdio_mcp,
        allowed_model_ids=body.allowed_model_ids,
        blocked_tool_patterns=body.blocked_tool_patterns,
        blocked_connector_targets=body.blocked_connector_targets,
        max_workflow_loop_iterations=body.max_workflow_loop_iterations,
    )
    return {
        "org_policy": serialize_security_policy(container.policy_service.get_org_policy(ctx)),
        "project_policy": serialize_security_policy(saved),
        "effective": container.policy_service.get_effective_policy(ctx, project_id=project_id).to_dict(),
    }


@router.post("/projects/{project_id}/transfer-ownership")
def transfer_project_ownership(
    project_id: str,
    body: TransferOwnershipRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    new_owner, former = container.tenancy_service.transfer_project_ownership(
        ctx, project_id=project_id, **body.model_dump(),
    )
    return {
        "project_id": project_id,
        "new_owner_principal_id": new_owner.principal_id,
        "new_owner_role": new_owner.role.value,
        "former_owner_principal_id": former.principal_id,
        "former_owner_role": former.role.value,
    }


@router.post("/projects/{project_id}/governance/archive")
def governance_archive_project(
    project_id: str,
    body: GovernanceArchiveProjectRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    p = container.tenancy_service.governance_archive_project(ctx, project_id, archived=body.archived)
    return public_fields(p, "project_id archived pending_owner_reassignment")


@router.post("/projects/{project_id}/governance/reassign-owner")
def governance_reassign_project_owner(
    project_id: str,
    body: ReassignProjectOwnerRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, str]:
    assigned = container.tenancy_service.governance_reassign_project_owner(
        ctx, project_id=project_id, new_owner_principal_id=body.new_owner_principal_id
    )
    return public_fields(assigned, "project_id principal_id role")


@router.get("/audit/events")
def list_audit_events(
    ctx: TenantCtxDep,
    container: ContainerDep,
    limit: int = 100,
) -> list[dict[str, object]]:
    return [
        public_fields(
            e, "audit_id tenant_id principal_id action resource_type resource_id outcome metadata created_at",
        )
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
    return public_fields(
        p,
        "tenant_id principal_id max_active_runs max_subagent_concurrency max_workflow_concurrency "
        "max_group_concurrency daily_token_budget max_storage_bytes max_knowledge_spaces "
        "daily_connector_calls",
    )


@router.put("/quotas")
def update_quota_policy(
    body: UpdateQuotaRequest,
    ctx: TenantCtxDep,
    container: ContainerDep,
) -> dict[str, object]:
    p = container.quota_service.set_policy(ctx, **body.model_dump(exclude_unset=True))
    return public_fields(
        p,
        "tenant_id principal_id max_active_runs max_subagent_concurrency max_workflow_concurrency "
        "max_group_concurrency daily_token_budget max_storage_bytes max_knowledge_spaces "
        "daily_connector_calls",
    )


@router.get("/quotas/usage")
def get_quota_usage(ctx: TenantCtxDep, container: ContainerDep) -> dict[str, object]:
    u = container.quota_service.get_usage(ctx)
    p = container.quota_service.get_policy(ctx)
    return {
        "usage": public_fields(
            u, "active_runs workflow_concurrency group_concurrency storage_bytes knowledge_spaces",
        ),
        "limits": public_fields(
            p,
            "max_active_runs max_workflow_concurrency max_group_concurrency max_storage_bytes "
            "max_knowledge_spaces daily_token_budget daily_connector_calls",
        ),
    }
