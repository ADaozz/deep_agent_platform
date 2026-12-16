"""Health and current identity."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from apps.api.dependencies import ContainerDep, PrincipalDep
from apps.api.views import public_fields

router = APIRouter()


class UpdateProfileRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)


def _safe_check(fn) -> bool:
    try:
        return bool(fn())
    except Exception:  # noqa: BLE001 - health endpoint must degrade cleanly, never 500
        return False


@router.get("/health")
def health(container: ContainerDep) -> JSONResponse:
    pg_ok = _safe_check(container.db.ping)
    redis_ok = _safe_check(container.redis.ping)
    vault_ok = _safe_check(container.vault.health)
    all_ok = pg_ok and redis_ok and vault_ok
    return JSONResponse(
        status_code=200 if all_ok else 503,
        content={
            "status": "ok" if all_ok else "degraded",
            "postgres": pg_ok,
            "redis": redis_ok,
            "openbao": vault_ok,
        },
    )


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
