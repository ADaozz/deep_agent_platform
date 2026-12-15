"""Domain records and persistence contracts for skills."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from packages.contracts.runtime import SkillPin
from packages.platform_core.domain.tenancy import TenantContext

MAX_PACKAGE_BYTES = 16 * 1024 * 1024


class SkillScope(StrEnum):
    PERSONAL = "personal"
    PROJECT = "project"
    ORGANIZATION = "organization"


@dataclass(frozen=True)
class SkillRecord:
    skill_id: str
    tenant_id: str
    owner_principal_id: str
    scope: SkillScope
    slug: str
    name: str
    description: str
    active_version: str
    project_id: str | None = None
    license: str | None = None
    compatibility: str | None = None
    allowed_tools: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True
    deleted_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class SkillVersionRecord:
    skill_id: str
    version_sha256: str
    tenant_id: str
    owner_principal_id: str
    scope: SkillScope
    source_type: str
    source_ref: str | None
    archive_object_key: str
    size_bytes: int
    project_id: str | None = None
    file_list: tuple[str, ...] = ()
    frontmatter: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass(frozen=True)
class SkillPackage:
    version: str
    files: tuple[str, ...]
    markdown: str = field(repr=False)
    content: bytes = field(repr=False)


@dataclass(frozen=True)
class SkillCheck:
    mount_path: str
    readable: bool
    read_only_enforced: bool
    exit_code: int | None = None
    output: str = ""

    @property
    def ok(self) -> bool:
        return self.readable and self.read_only_enforced and self.exit_code in (None, 0)


class SkillPackagePort(Protocol):
    def from_files(self, files: Mapping[str, bytes], *, executable_scripts: bool = False) -> SkillPackage: ...
    def from_zip(self, data: bytes) -> SkillPackage: ...
    def from_git(self, url: str, ref: str, subpath: str) -> tuple[SkillPackage, str]: ...
    def cached(self, tenant_id: str, skill_id: str, version: str, load: Callable[[], bytes]) -> Path: ...
    def verify(self, slug: str, source: SkillPackage | SkillPin, command: str | None = None) -> SkillCheck: ...


class SkillRepository(Protocol):
    def upsert_skill_with_version(
        self, ctx: TenantContext, *, scope: SkillScope, project_id: str | None = ..., slug: str, name: str,
        description: str, license_text: str | None, compatibility: str | None, allowed_tools: tuple[str, ...],
        metadata: dict[str, Any], version_sha256: str, source_type: str, source_ref: str | None,
        archive_object_key: str, size_bytes: int, file_list: tuple[str, ...], frontmatter: dict[str, Any],
    ) -> tuple[SkillRecord, SkillVersionRecord]: ...
    def get_skill(self, ctx: TenantContext, skill_id: str, *, include_deleted: bool = ...) -> SkillRecord | None: ...
    def list_skills(self, ctx: TenantContext, *, enabled_only: bool = ...) -> list[SkillRecord]: ...
    def get_version(self, ctx: TenantContext, skill_id: str, version_sha256: str) -> SkillVersionRecord | None: ...
    def find_version_by_slug(
        self, ctx: TenantContext, slug: str, version_sha256: str,
    ) -> tuple[SkillRecord, SkillVersionRecord] | None: ...
    def list_versions(self, ctx: TenantContext, skill_id: str) -> list[SkillVersionRecord]: ...
    def update_skill(
        self, ctx: TenantContext, skill_id: str, *, enabled: bool | None = ..., active_version: str | None = ...,
    ) -> SkillRecord | None: ...
    def soft_delete(self, ctx: TenantContext, skill_id: str) -> bool: ...
    def bind_project_skill(
        self, ctx: TenantContext, project_id: str, skill_id: str, *, pinned_version: str | None = ...,
    ) -> dict[str, Any]: ...
    def unbind_project_skill(self, ctx: TenantContext, project_id: str, skill_id: str) -> bool: ...
    def list_project_skills(self, ctx: TenantContext, project_id: str) -> list[tuple[SkillRecord, str | None]]: ...
