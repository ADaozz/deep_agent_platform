"""FastAPI authentication and server-verified TenantContext dependencies."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request

from apps.api.composition import PlatformContainer
from packages.platform_core.application.audit import audit
from packages.platform_core.domain.audit import AuditOutcome
from packages.platform_core.domain.identity import (
    AuthClaims,
    AuthenticationError,
    AuthorizationError,
    Principal,
    ResourceNotFoundError,
)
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
    request: Request,
    principal: PrincipalDep,
    container: ContainerDep,
    x_tenant_id: Annotated[str | None, Header(alias="X-Tenant-Id")] = None,
) -> Iterator[TenantContext]:
    """Never use an unverified tenant, concrete path, query, body or exception text for access auditing."""
    route = request.scope["route"].path
    try:
        if not x_tenant_id:
            raise AuthorizationError("X-Tenant-Id header is required for tenant-scoped endpoints")
        ctx = container.identity_service.resolve_tenant_context(principal, x_tenant_id)
    except AuthorizationError:
        logging.getLogger(__name__).warning("tenant.access_rejected principal=%s route=%s", principal.principal_id, route)
        raise
    try:
        yield ctx
    except (AuthorizationError, ResourceNotFoundError, HTTPException) as exc:
        status = exc.status_code if isinstance(exc, HTTPException) else 403 if isinstance(exc, AuthorizationError) else 404
        if status in {403, 404}:
            audit(container.audits, ctx, "api.access_rejected", "route", route, outcome=AuditOutcome.DENY,
                  metadata={"endpoint": request.scope["route"].name, "method": request.method, "status": status})
        raise


TenantCtxDep = Annotated[TenantContext, Depends(get_tenant_context)]
