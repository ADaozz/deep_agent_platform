"""Skill Center application service following https://agentskills.io/specification.

Guarantees:
- Strict Agent Skills YAML frontmatter validation (`name`, `description`, optional metadata/allowed-tools).
- Immutable content-addressed tar.gz version storage in S3/MinIO (old versions are always reloadable).
- Safe ZIP import (zip-slip, symlink, size/file-count guards) and Git pinned-ref import.
- Read-only Bubblewrap sandbox verification via SkillSnapshotMaterializer + Core BubblewrapBackend.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

import yaml

from packages.contracts.runtime import SkillPin
from packages.platform_core.application.audit import audit
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.network_policy import validate_git_repo_url
from packages.platform_core.domain.ports import AuditRepository, ObjectStoragePort
from packages.platform_core.domain.rbac import require_org_admin
from packages.platform_core.domain.skills import (
    SkillCheck,
    SkillPackage,
    SkillPackagePort,
    SkillRecord,
    SkillRepository,
    SkillScope,
    SkillVersionRecord,
)
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext

_SPEC_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def parse_agentskills_markdown(skill_md: str) -> dict[str, Any]:
    """Validate and parse SKILL.md YAML frontmatter per https://agentskills.io/specification."""
    text_val = skill_md.lstrip("\ufeff")
    first, _, rest = text_val.partition("\n")
    if first.rstrip() != "---":
        raise ValueError("SKILL.md must begin with YAML frontmatter delimited by ---")
    parts = re.split(r"^---[ \t]*\r?$", rest, maxsplit=1, flags=re.MULTILINE)
    if len(parts) != 2:
        raise ValueError("SKILL.md frontmatter is missing closing ---")
    if not parts[1].strip():
        raise ValueError("SKILL.md must contain skill instructions after frontmatter")
    try:
        parsed = yaml.safe_load(parts[0])
    except yaml.YAMLError as exc:
        raise ValueError("Invalid SKILL.md frontmatter") from exc
    if not isinstance(parsed, dict):
        raise ValueError("SKILL.md frontmatter must be a YAML mapping")  # noqa: TRY004

    name = str(parsed.get("name") or "").strip()
    if not name or len(name) > 64 or not _SPEC_NAME_RE.fullmatch(name):
        raise ValueError(
            "SKILL.md 'name' must be 1-64 lowercase alphanumeric/hyphen characters (e.g. 'quarterly-report')"
        )
    description = str(parsed.get("description") or "").strip()
    if not description or len(description) > 1024:
        raise ValueError("SKILL.md 'description' is required and must be 1-1024 characters")

    license_text = str(parsed["license"]).strip() if parsed.get("license") is not None else None
    compatibility = str(parsed["compatibility"]).strip()[:500] if parsed.get("compatibility") is not None else None

    raw_tools = parsed.get("allowed-tools") or parsed.get("allowed_tools") or ()
    if isinstance(raw_tools, str):
        allowed_tools = tuple(tok for tok in raw_tools.split() if tok)
    elif isinstance(raw_tools, list):
        allowed_tools = tuple(str(tok).strip() for tok in raw_tools if str(tok).strip())
    else:
        allowed_tools = ()

    raw_meta = parsed.get("metadata")
    metadata = {str(k): str(v) for k, v in raw_meta.items()} if isinstance(raw_meta, dict) else {}

    return {
        "name": name,
        "description": description,
        "license": license_text,
        "compatibility": compatibility,
        "allowed_tools": allowed_tools,
        "metadata": metadata,
        "frontmatter": {
            "name": name,
            "description": description,
            **({"license": license_text} if license_text else {}),
            **({"compatibility": compatibility} if compatibility else {}),
            **({"allowed-tools": list(allowed_tools)} if allowed_tools else {}),
            **({"metadata": metadata} if metadata else {}),
        },
    }


class SkillService:
    """Manages personal/org skills, immutable S3 versions, project bindings, and Bubblewrap sandbox testing."""

    def __init__(
        self,
        *,
        repo: SkillRepository,
        storage: ObjectStoragePort,
        packages: SkillPackagePort,
        tenancy: TenancyService,
        audits: AuditRepository | None = None,
        builtin_skills: tuple[SkillPin, ...] = (),
        resource_links: Any = None,
    ) -> None:
        self._repo = repo
        self._storage = storage
        self._packages = packages
        self._tenancy = tenancy
        self._audits = audits
        self._builtin_skills = builtin_skills
        self._resource_links = resource_links


    def _authorize_write(
        self,
        ctx: TenantContext,
        scope: SkillScope,
        *,
        owner_id: str | None = None,
        project_id: str | None = None,
    ) -> None:
        if scope is SkillScope.ORGANIZATION:
            require_org_admin(ctx, action="skill.manage_org")
        elif scope is SkillScope.PROJECT:
            if not project_id or not project_id.strip():
                raise ValueError("Project-scoped skill requires project_id")
            self._tenancy.require_project_access(ctx, project_id.strip(), minimum_role=ProjectRole.PROJECT_ADMIN)
        elif owner_id is not None and owner_id != ctx.principal_id:
            raise AuthorizationError("Cannot modify another user's personal skill")

    def verify_draft(
        self, slug: str, files: Mapping[str, bytes], command: str | None,
    ) -> tuple[SkillPackage, SkillCheck]:
        package = self._packages.from_files(files, executable_scripts=True)
        return package, self._packages.verify(slug, package, command)

    def publish(
        self, ctx: TenantContext, package: SkillPackage, *, scope: SkillScope, source_type: str,
        source_ref: str | None = None, project_id: str | None = None,
    ) -> tuple[SkillRecord, SkillVersionRecord]:
        clean_pid = project_id.strip() if scope is SkillScope.PROJECT and project_id else None
        self._authorize_write(ctx, scope, project_id=clean_pid)
        parsed = parse_agentskills_markdown(package.markdown)
        slug = parsed["name"]
        ver_sha = package.version
        sha_hex = ver_sha.removeprefix("sha256:")
        scope_seg = f"project/{clean_pid}" if clean_pid else scope.value
        obj_key = f"tenants/{ctx.tenant_id}/skills/{scope_seg}/{slug}/{sha_hex}.tar.gz"
        self._storage.put_object(obj_key, package.content, content_type="application/gzip")

        try:
            skill, ver = self._repo.upsert_skill_with_version(
                ctx,
                scope=scope,
                project_id=clean_pid,
                slug=slug,
                name=slug, description=parsed["description"], license_text=parsed["license"],
                compatibility=parsed["compatibility"], allowed_tools=parsed["allowed_tools"], metadata=parsed["metadata"],
                version_sha256=ver_sha,
                source_type=source_type,
                source_ref=source_ref,
                archive_object_key=obj_key,
                size_bytes=len(package.content),
                file_list=package.files,
                frontmatter=parsed["frontmatter"],
            )
        except BaseException:
            try:
                self._storage.delete_object(obj_key)
            except Exception as exc:  # noqa: BLE001
                import logging

                logging.getLogger(__name__).debug("skill.orphan_archive_cleanup_ignored: %s", exc)
            raise
        audit(
            self._audits, ctx, f"skill.{source_type}", "skill", skill.skill_id,
            metadata={"slug": skill.slug, "scope": scope.value, "project_id": clean_pid, "version": ver.version_sha256},
        )
        return skill, ver

    def upload_files(
        self, ctx: TenantContext, *, scope: SkillScope, files: Mapping[str, bytes], source_type: str = "upload",
        source_ref: str | None = None, project_id: str | None = None,
    ) -> tuple[SkillRecord, SkillVersionRecord]:
        return self.publish(ctx, self._packages.from_files(files), scope=scope, source_type=source_type,
                            source_ref=source_ref, project_id=project_id)

    def import_zip(
        self, ctx: TenantContext, *, scope: SkillScope, zip_bytes: bytes,
        source_ref: str | None = None, project_id: str | None = None,
    ) -> tuple[SkillRecord, SkillVersionRecord]:
        return self.publish(ctx, self._packages.from_zip(zip_bytes), scope=scope, source_type="zip",
                            source_ref=source_ref, project_id=project_id)

    def import_git(
        self, ctx: TenantContext, *, scope: SkillScope, repo_url: str, ref: str,
        subpath: str = "", project_id: str | None = None,
    ) -> tuple[SkillRecord, SkillVersionRecord]:
        self._authorize_write(ctx, scope, project_id=project_id)
        url = validate_git_repo_url(repo_url)
        package, revision = self._packages.from_git(url, ref.strip(), subpath.strip())
        return self.publish(ctx, package, scope=scope, source_type="git", source_ref=f"{url}@{revision}", project_id=project_id)

    def list_skills(
        self,
        ctx: TenantContext,
        *,
        project_id: str | None = None,
        scope: SkillScope | None = None,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        if scope is None and project_id is None:
            for pin in self._builtin_skills:
                parsed_meta: dict[str, Any] = {}
                skill_md = pin.source_dir / "SKILL.md"
                if skill_md.is_file():
                    try:
                        parsed_meta = parse_agentskills_markdown(skill_md.read_text(encoding="utf-8"))
                    except ValueError:
                        parsed_meta = {}
                results.append(
                    {
                        "skill_id": f"builtin:{pin.skill_id}",
                        "scope": "builtin",
                        "project_id": None,
                        "slug": pin.skill_id,
                        "name": pin.skill_id,
                        "description": parsed_meta.get("description") or "内置技能",
                        "license": parsed_meta.get("license"),
                        "compatibility": parsed_meta.get("compatibility"),
                        "allowed_tools": list(parsed_meta.get("allowed_tools") or ()),
                        "metadata": dict(parsed_meta.get("metadata") or {}),
                        "active_version": pin.version,
                        "enabled": True,
                        "source_type": "builtin",
                        "source_ref": None,
                        "file_count": None,
                        "size_bytes": None,
                    }
                )
        skills = self._repo.list_skills(ctx)
        meta_map: dict[tuple[str, str], dict[str, Any]] = {}
        if skills and hasattr(self._repo, "list_active_version_meta"):
            meta_map = self._repo.list_active_version_meta(ctx)
        for s in skills:
            if scope is not None and s.scope is not scope:
                continue
            if project_id is not None and s.project_id != project_id:
                continue
            ver_meta = meta_map.get((s.skill_id, s.active_version), {})
            results.append(
                {
                    "skill_id": s.skill_id,
                    "scope": s.scope.value,
                    "project_id": s.project_id,
                    "slug": s.slug,
                    "name": s.name,
                    "description": s.description,
                    "license": s.license,
                    "compatibility": s.compatibility,
                    "allowed_tools": list(s.allowed_tools),
                    "metadata": dict(s.metadata),
                    "active_version": s.active_version,
                    "enabled": s.enabled,
                    "source_type": ver_meta.get("source_type"),
                    "source_ref": ver_meta.get("source_ref"),
                    "file_count": ver_meta.get("file_count"),
                    "size_bytes": ver_meta.get("size_bytes"),
                    "created_at": s.created_at.isoformat(),
                    "updated_at": s.updated_at.isoformat(),
                }
            )
        return results

    def list_versions(self, ctx: TenantContext, skill_id: str) -> list[SkillVersionRecord]:
        if self._repo.get_skill(ctx, skill_id, include_deleted=True) is None:
            raise ResourceNotFoundError(f"Skill '{skill_id}' not found")
        return self._repo.list_versions(ctx, skill_id)

    def update_skill(
        self,
        ctx: TenantContext,
        skill_id: str,
        *,
        enabled: bool | None = None,
        active_version: str | None = None,
    ) -> SkillRecord:
        existing = self._repo.get_skill(ctx, skill_id)
        if existing is None:
            raise ResourceNotFoundError(f"Skill '{skill_id}' not found")
        self._authorize_write(
            ctx, existing.scope, owner_id=existing.owner_principal_id, project_id=existing.project_id
        )
        if active_version is not None and self._repo.get_version(ctx, skill_id, active_version) is None:
            raise ResourceNotFoundError(f"Version '{active_version}' not found for skill '{skill_id}'")
        updated = self._repo.update_skill(ctx, skill_id, enabled=enabled, active_version=active_version)
        assert updated is not None
        audit(
            self._audits, ctx, "skill.update", "skill", skill_id,
            metadata={"enabled": updated.enabled, "active_version": updated.active_version},
        )
        return updated

    def delete_skill(self, ctx: TenantContext, skill_id: str) -> bool:
        existing = self._repo.get_skill(ctx, skill_id)
        if existing is None:
            return False
        self._authorize_write(
            ctx, existing.scope, owner_id=existing.owner_principal_id, project_id=existing.project_id
        )
        deleted = self._repo.soft_delete(ctx, skill_id)
        if deleted:
            audit(self._audits, ctx, "skill.delete", "skill", skill_id)
        return deleted

    def bind_project_skill(
        self,
        ctx: TenantContext,
        project_id: str,
        skill_id: str,
        *,
        pinned_version: str | None = None,
    ) -> dict[str, Any]:
        if self._tenancy is not None:
            self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.EDITOR)
        skill = self._repo.get_skill(ctx, skill_id)
        if skill is None:
            raise ResourceNotFoundError(f"Skill '{skill_id}' not found")
        if pinned_version and self._repo.get_version(ctx, skill_id, pinned_version) is None:
            raise ResourceNotFoundError(f"Version '{pinned_version}' not found")
        bound = self._repo.bind_project_skill(ctx, project_id, skill_id, pinned_version=pinned_version)
        audit(
            self._audits, ctx, "skill.bind_project", "skill", skill_id,
            metadata={"project_id": project_id, "pinned_version": pinned_version},
        )
        return bound

    def unbind_project_skill(self, ctx: TenantContext, project_id: str, skill_id: str) -> bool:
        if self._tenancy is not None:
            self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.EDITOR)
        return self._repo.unbind_project_skill(ctx, project_id, skill_id)

    def list_project_skills(self, ctx: TenantContext, project_id: str) -> list[dict[str, Any]]:
        if self._tenancy is not None:
            self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.VIEWER)
        return [
            {
                "skill_id": skill.skill_id,
                "slug": skill.slug,
                "name": skill.name,
                "description": skill.description,
                "scope": skill.scope.value,
                "enabled": skill.enabled,
                "active_version": skill.active_version,
                "pinned_version": pinned,
            }
            for skill, pinned in self._repo.list_project_skills(ctx, project_id)
        ]

    def _pin(self, skill: SkillRecord, version: SkillVersionRecord) -> SkillPin:
        path = self._packages.cached(
            skill.tenant_id, skill.skill_id, version.version_sha256,
            lambda: self._storage.get_object(version.archive_object_key),
        )
        return SkillPin(skill.slug, version.version_sha256, path)

    def _active_versions(self, ctx: TenantContext, project_id: str | None, *, personal: bool):
        """Yield candidates in increasing precedence. Project bindings can pin older versions."""
        visible = self._repo.list_skills(ctx, enabled_only=True)
        for scope in (SkillScope.ORGANIZATION, SkillScope.PERSONAL):
            if personal or scope is not SkillScope.PERSONAL:
                for skill in visible:
                    if skill.scope is scope:
                        yield skill, skill.active_version

        if not project_id:
            return
        try:
            self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.VIEWER)
        except (AuthorizationError, ResourceNotFoundError):
            return
        for skill in visible:
            if skill.scope is SkillScope.PROJECT and skill.project_id == project_id:
                yield skill, skill.active_version
        for skill, pinned in self._repo.list_project_skills(ctx, project_id):
            if skill.enabled and (personal or skill.scope is not SkillScope.PERSONAL):
                yield skill, pinned or skill.active_version
        if self._resource_links is not None:
            from packages.platform_core.domain.scope import ResourceAction, ResourceType

            by_id = {s.skill_id: s for s in visible if personal or s.scope is not SkillScope.PERSONAL}
            links = self._resource_links.list_links(ctx, resource_type=ResourceType.SKILL, target_project_id=project_id)
            for link in links:
                skill = by_id.get(link.resource_id)
                if skill and link.granted_actions & {ResourceAction.USE, ResourceAction.READ}:
                    yield skill, link.pinned_version or skill.active_version

    def resolve_active_skill_pins(self, ctx: TenantContext, *, project_id: str | None = None) -> dict[str, str]:
        pins = {pin.skill_id: pin.version for pin in self._builtin_skills}
        pins.update((s.slug, v) for s, v in self._active_versions(ctx, project_id, personal=True))
        return pins

    def group_pins(self, ctx: TenantContext, project_id: str | None, allowed_ids: Sequence[str]) -> tuple[SkillPin, ...]:
        if not allowed_ids:
            return self._builtin_skills
        allowed = set(allowed_ids)
        pins = {pin.skill_id: pin for pin in self._builtin_skills if {pin.skill_id, f"builtin:{pin.skill_id}"} & allowed}
        selected = {s.slug: (s, v) for s, v in self._active_versions(ctx, project_id, personal=False)
                    if s.skill_id in allowed or s.slug in allowed}
        for slug, (skill, digest) in selected.items():
            version = self._repo.get_version(ctx, skill.skill_id, digest)
            if version is None:
                raise AuthorizationError("Group skill version unavailable")
            pins[slug] = self._pin(skill, version)
        return tuple(pins.values())

    def materialize_pinned_skills(
        self,
        ctx: TenantContext,
        skill_versions: Mapping[str, str],
    ) -> tuple[SkillPin, ...]:
        """Materialize every pinned skill (builtin or any historical S3 immutable version) for Worker execution."""
        builtin_map = {pin.skill_id: pin for pin in self._builtin_skills}
        resolved: list[SkillPin] = []
        for slug, ver_sha in skill_versions.items():
            bpin = builtin_map.get(slug)
            if bpin is not None and bpin.version == ver_sha:
                resolved.append(bpin)
                continue
            found = self._repo.find_version_by_slug(ctx, slug, ver_sha)
            if found is None:
                raise AuthorizationError(f"Pinned skill version unavailable: {slug}@{ver_sha}")
            resolved.append(self._pin(*found))
        return tuple(resolved)

    def test_in_sandbox(
        self,
        ctx: TenantContext,
        skill_id: str,
        *,
        version_sha256: str | None = None,
    ) -> dict[str, Any]:
        """Mount the skill strictly read-only inside Bubblewrap and verify readability + immutability."""
        skill = self._repo.get_skill(ctx, skill_id)
        if skill is None:
            raise ResourceNotFoundError(f"Skill '{skill_id}' not found")
        target_ver = version_sha256 or skill.active_version
        ver = self._repo.get_version(ctx, skill_id, target_ver)
        if ver is None:
            raise ResourceNotFoundError(f"Skill version '{target_ver}' not found")
        check = self._packages.verify(skill.slug, self._pin(skill, ver))
        audit(
            self._audits, ctx, "skill.sandbox_test", "skill", skill_id,
            metadata={"ok": check.ok, "version": target_ver},
        )
        return {
            "ok": check.ok, "skill_id": skill_id, "slug": skill.slug, "version": target_ver,
            "readable": check.readable, "read_only_enforced": check.read_only_enforced, "mount_path": check.mount_path,
        }
