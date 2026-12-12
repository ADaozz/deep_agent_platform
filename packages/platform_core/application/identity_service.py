"""Identity & TenantContext resolution application service."""

from __future__ import annotations

import uuid

from packages.platform_core.domain.identity import (
    AuthenticationError,
    AuthorizationError,
    Principal,
)
from packages.platform_core.domain.ports import (
    PrincipalRepository,
    TenantRepository,
    TokenVerifierPort,
)
from packages.platform_core.domain.tenancy import Membership, TenantContext


class IdentityService:
    """Authenticates OIDC tokens and builds server-verified TenantContext instances."""

    def __init__(
        self,
        *,
        token_verifier: TokenVerifierPort,
        principals: PrincipalRepository,
        tenants: TenantRepository,
    ) -> None:
        self._verifier = token_verifier
        self._principals = principals
        self._tenants = tenants

    def worker_context(self, principal_id: str, tenant_id: str) -> TenantContext:
        principal = self._principals.get_by_id(principal_id)
        if principal is None or not principal.is_active:
            raise AuthenticationError("Inactive worker principal")
        return self.resolve_tenant_context(principal, tenant_id)

    def authenticate(self, bearer_token: str) -> Principal:
        if not bearer_token or not bearer_token.strip():
            raise AuthenticationError("Missing bearer token")
        claims = self._verifier.verify_bearer_token(bearer_token.strip())
        existing = self._principals.get_by_subject(claims.subject)
        if existing is not None:
            if not existing.is_active:
                raise AuthenticationError("Principal account is inactive")
            return existing
        principal = Principal(
            principal_id=f"usr_{uuid.uuid4().hex[:20]}",
            oidc_subject=claims.subject,
            email=claims.email,
            display_name=claims.display_name,
        )
        return self._principals.upsert_principal(principal)

    def list_memberships(self, principal: Principal) -> list[Membership]:
        return self._tenants.list_memberships_for_principal(principal.principal_id)

    def resolve_tenant_context(self, principal: Principal, requested_tenant_id: str) -> TenantContext:
        """Verify membership server-side before returning TenantContext. Never trust client headers."""
        if not requested_tenant_id or not requested_tenant_id.strip():
            raise AuthorizationError("Tenant context requires an explicit tenant_id")
        membership = self._tenants.get_membership(requested_tenant_id.strip(), principal.principal_id)
        if membership is None:
            raise AuthorizationError(
                f"Principal '{principal.principal_id}' is not a member of tenant '{requested_tenant_id}'"
            )
        return TenantContext(
            tenant_id=membership.tenant_id,
            principal_id=principal.principal_id,
            role=membership.role,
        )
