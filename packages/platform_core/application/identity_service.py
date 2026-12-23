"""Identity & TenantContext resolution application service."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import uuid

from packages.platform_core.domain.identity import (
    AuthClaims,
    AuthenticationError,
    AuthorizationError,
    Principal,
    ResourceConflictError,
    ResourceNotFoundError,
)
from packages.platform_core.domain.ports import (
    PrincipalRepository,
    TenantRepository,
    TokenVerifierPort,
)
from packages.platform_core.domain.tenancy import MembershipSpace, TenantContext


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    salt_b64 = base64.b64encode(salt).decode("ascii")
    hash_b64 = base64.b64encode(derived).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt_b64}${hash_b64}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, n_s, r_s, p_s, salt_b64, expected_b64 = stored_hash.split("$", 5)
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(expected_b64.encode("ascii"))
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(expected),
        )
        return hmac.compare_digest(derived, expected)
    except Exception:  # noqa: BLE001 - malformed hash must fail closed
        return False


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

    def get_by_id(self, principal_id: str) -> Principal | None:
        return self._principals.get_by_id(principal_id)

    def authenticate_with_claims(self, bearer_token: str) -> tuple[Principal, AuthClaims]:
        if not bearer_token or not bearer_token.strip():
            raise AuthenticationError("Missing bearer token")
        claims = self._verifier.verify_bearer_token(bearer_token.strip())
        existing = self._principals.get_by_subject(claims.subject)
        if existing is not None:
            if not existing.is_active:
                raise AuthenticationError("Principal account is inactive")
            return existing, claims
        principal = Principal(
            principal_id=f"usr_{uuid.uuid4().hex[:20]}",
            oidc_subject=claims.subject,
            email=claims.email,
            display_name=claims.display_name,
        )
        return self._principals.upsert_principal(principal), claims

    def authenticate(self, bearer_token: str) -> Principal:
        principal, _claims = self.authenticate_with_claims(bearer_token)
        return principal

    def register_local(self, *, email: str, password: str, display_name: str) -> Principal:
        clean_email = email.strip().lower()
        clean_name = display_name.strip()
        if not _EMAIL_RE.match(clean_email):
            raise ValueError("请输入有效的邮箱地址")
        if len(password) < 8:
            raise ValueError("密码长度至少需要 8 位")
        if not clean_name:
            raise ValueError("请输入显示名称")

        existing = self._principals.get_by_email(clean_email)
        if existing is not None:
            if self._principals.get_password_hash(existing.principal_id):
                raise ResourceConflictError("该邮箱已注册，请直接登录")
            if not existing.is_active:
                raise AuthenticationError("账号已停用")
            self._principals.set_password_hash(existing.principal_id, hash_password(password))
            if clean_name != existing.display_name:
                renamed = self._principals.rename(existing.principal_id, clean_name)
                if renamed is not None:
                    return renamed
            return existing

        principal = Principal(
            principal_id=f"usr_{uuid.uuid4().hex[:20]}",
            oidc_subject=f"local:{clean_email}",
            email=clean_email,
            display_name=clean_name,
        )
        created = self._principals.upsert_principal(principal)
        self._principals.set_password_hash(created.principal_id, hash_password(password))
        return created

    def authenticate_local(self, *, email: str, password: str) -> Principal:
        clean_email = email.strip().lower()
        if not clean_email or not password:
            raise AuthenticationError("邮箱或密码错误")
        existing = self._principals.get_by_email(clean_email)
        if existing is None or not existing.is_active:
            raise AuthenticationError("邮箱或密码错误")
        stored_hash = self._principals.get_password_hash(existing.principal_id)
        if not stored_hash or not verify_password(password, stored_hash):
            raise AuthenticationError("邮箱或密码错误")
        return existing

    def list_spaces(self, principal: Principal) -> list[MembershipSpace]:
        return self._tenants.list_spaces(principal.principal_id)

    def rename(self, principal: Principal, display_name: str) -> Principal:
        if not display_name.strip():
            raise ValueError("display_name cannot be blank")
        updated = self._principals.rename(principal.principal_id, display_name.strip())
        if updated is None:
            raise ResourceNotFoundError("User not found")
        return updated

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
