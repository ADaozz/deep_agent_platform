"""Health and current identity."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, PrincipalDep
from apps.api.views import public_fields

router = APIRouter()


class UpdateProfileRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)


@router.get("/health")
def health(container: ContainerDep) -> dict[str, object]:
    pg_ok = container.db.ping()
    return {
        "status": "ok" if pg_ok else "degraded",
        "postgres": pg_ok,
        "redis": container.redis.ping(),
        "openbao": container.vault.health(),
    }


@router.get("/me")
def me(principal: PrincipalDep, container: ContainerDep) -> dict[str, object]:
    return public_fields(
        principal, "principal_id email display_name",
        memberships=[
            {"tenant_id": m.tenant_id, "role": m.role.value, "tenant_name": m.tenant_name,
             "tenant_slug": m.tenant_slug, "is_personal": m.is_personal, "workspace_id": m.workspace_id}
            for m in container.identity_service.list_spaces(principal)
        ],
    )


@router.patch("/me")
def update_me(body: UpdateProfileRequest, principal: PrincipalDep, container: ContainerDep) -> dict[str, object]:
    user = container.identity_service.rename(principal, body.display_name)
    return {"principal_id": user.principal_id, "email": user.email, "display_name": user.display_name}
