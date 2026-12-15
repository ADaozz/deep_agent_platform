"""Identity domain models and security exceptions (zero infrastructure dependencies)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime


class AuthenticationError(PermissionError):
    """Raised when an access token or identity cannot be verified."""


class AuthorizationError(PermissionError):
    """Raised when an authenticated principal lacks permission for a resource or action."""


class ResourceConflictError(RuntimeError):
    """A concurrent state change prevented a requested mutation."""


class ResourceNotFoundError(LookupError):
    """Raised when a requested resource does not exist within the caller's authorized scope."""


@dataclass(frozen=True)
class Principal:
    """Canonical platform user identity bound to an OIDC subject."""

    principal_id: str
    oidc_subject: str
    email: str
    display_name: str
    is_active: bool = True
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class AuthClaims:
    """Verified OIDC JWT claims produced by TokenVerifierPort."""

    subject: str
    email: str
    display_name: str
    issuer: str
    audience: str | None = None
    raw_claims: dict[str, object] = field(default_factory=dict)
