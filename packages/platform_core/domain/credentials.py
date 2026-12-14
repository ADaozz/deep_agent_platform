"""Credential metadata and permission domain contracts (never holds plaintext)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


class CredentialType(StrEnum):
    API_KEY = "api_key"
    OAUTH_TOKEN = "oauth_token"
    BEARER_TOKEN = "bearer_token"
    USERNAME_PASSWORD = "username_password"
    SSH_KEY = "ssh_key"
    GENERIC_SECRET = "generic_secret"
    SERVICE_ACCOUNT = "service_account"
    CLIENT_CERTIFICATE = "client_certificate"
    BROWSER_SESSION = "browser_session"


class CredentialScope(StrEnum):
    PERSONAL = "personal"
    PROJECT = "project"
    ORGANIZATION = "organization"


class CredentialPermission(StrEnum):
    DISCOVER = "DISCOVER"
    USE = "USE"
    BIND = "BIND"
    MANAGE = "MANAGE"
    REVOKE = "REVOKE"
    REVEAL = "REVEAL"


@dataclass(frozen=True)
class CredentialMetadata:
    """Database metadata pointing to an encrypted secret stored in OpenBao."""

    credential_id: str
    tenant_id: str
    owner_principal_id: str
    name: str
    credential_type: CredentialType
    scope: CredentialScope
    vault_path: str
    project_id: str | None = None
    version: int = 1
    rotated_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def is_revoked(self) -> bool:
        return self.revoked_at is not None


@dataclass(frozen=True)
class CredentialGrant:
    grant_id: str
    tenant_id: str
    credential_id: str
    grantee_principal_id: str
    permissions: frozenset[CredentialPermission]
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
