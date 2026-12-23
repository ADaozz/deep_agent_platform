"""FastAPI authentication and server-verified TenantContext dependencies."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Header, Request

from apps.api.composition import PlatformContainer
from packages.platform_core.domain.identity import AuthClaims, AuthenticationError, AuthorizationError, Principal
from packages.platform_core.domain.tenancy import TenantContext


def get_container(request: Request) -> PlatformContainer:
    return request.app.state.container


ContainerDep = Annotated[PlatformContainer, Depends(get_container)]


def get_authenticated_session(
    container: ContainerDep,
    authorization: Annotated[str | None, Header()] = None,
) -> tuple[Principal, AuthClaims]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AuthenticationError("Missing Bearer Authorization header")
    token = authorization[7:].strip()
    principal, claims = container.identity_service.authenticate_with_claims(token)
    jti = claims.raw_claims.get("jti")
    if isinstance(jti, str) and jti and container.redis.get_value(f"auth:revoked:{jti}"):
        raise AuthenticationError("Token has been revoked")
    return principal, claims


AuthenticatedSessionDep = Annotated[tuple[Principal, AuthClaims], Depends(get_authenticated_session)]


def get_current_principal(auth_session: AuthenticatedSessionDep) -> Principal:
    return auth_session[0]


PrincipalDep = Annotated[Principal, Depends(get_current_principal)]


def get_tenant_context(
    principal: PrincipalDep,
    container: ContainerDep,
    x_tenant_id: Annotated[str | None, Header(alias="X-Tenant-Id")] = None,
) -> TenantContext:
    """Resolve and verify TenantContext server-side. Never trusts client X-Tenant-Id blindly."""
    if not x_tenant_id:
        raise AuthorizationError("X-Tenant-Id header is required for tenant-scoped endpoints")
    return container.identity_service.resolve_tenant_context(principal, x_tenant_id)


TenantCtxDep = Annotated[TenantContext, Depends(get_tenant_context)]
