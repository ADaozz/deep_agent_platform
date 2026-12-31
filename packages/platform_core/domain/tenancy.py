"""Multi-tenant organization, workspace, and project domain entities."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


class TenantRole(StrEnum):
    ORG_OWNER = "org_owner"
    ORG_ADMIN = "org_admin"
    MEMBER = "member"


class WorkspaceKind(StrEnum):
    PERSONAL = "personal"
    TEAM = "team"


class ProjectRole(StrEnum):
    PROJECT_OWNER = "project_owner"
    PROJECT_ADMIN = "project_admin"
    EDITOR = "editor"
    VIEWER = "viewer"


@dataclass(frozen=True)
class Tenant:
    tenant_id: str
    slug: str
    name: str
    status: str = "active"
    is_personal: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class Membership:
    tenant_id: str
    principal_id: str
    role: TenantRole
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    display_name: str = field(default="", repr=False, compare=False)
    email: str = field(default="", repr=False, compare=False)


@dataclass(frozen=True)
class MembershipSpace:
    tenant_id: str
    role: TenantRole
    tenant_name: str
    tenant_slug: str
    is_personal: bool
    workspace_id: str


@dataclass(frozen=True)
class Workspace:
    workspace_id: str
    tenant_id: str
    name: str
    kind: WorkspaceKind
    owner_principal_id: str
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class Project:
    project_id: str
    tenant_id: str
    workspace_id: str
    name: str
    description: str = ""
    archived: bool = False
    pending_owner_reassignment: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True, kw_only=True)
class MemberProject(Project):
    my_role: ProjectRole


@dataclass(frozen=True)
class ProjectMember:
    project_id: str
    tenant_id: str
    principal_id: str
    role: ProjectRole
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    display_name: str = field(default="", repr=False, compare=False)
    email: str = field(default="", repr=False, compare=False)


@dataclass(frozen=True)
class TenantContext:
    """Server-verified execution context; NEVER constructed from unverified client headers."""

    tenant_id: str
    principal_id: str
    role: TenantRole

    def __post_init__(self) -> None:
        if not (self.tenant_id or "").strip() or not (self.principal_id or "").strip():
            raise ValueError("TenantContext requires non-empty tenant_id and principal_id")

    @property
    def is_org_owner(self) -> bool:
        return self.role is TenantRole.ORG_OWNER

    @property
    def is_org_admin_or_owner(self) -> bool:
        return self.role in {TenantRole.ORG_OWNER, TenantRole.ORG_ADMIN}
