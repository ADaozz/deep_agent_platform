"""Skill Center application service following https://agentskills.io/specification.

Guarantees:
- Strict Agent Skills YAML frontmatter validation (`name`, `description`, optional metadata/allowed-tools).
- Immutable content-addressed tar.gz version storage in S3/MinIO (old versions are always reloadable).
- Safe ZIP import (zip-slip, symlink, size/file-count guards) and Git pinned-ref import.
- Read-only Bubblewrap sandbox verification via SkillSnapshotMaterializer + Core BubblewrapBackend.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import uuid
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml
from agent.execution.policy import SandboxConfig

from packages.contracts.runtime import SkillPin
from packages.platform_core.adapters.postgres.skills import (
    PostgresSkillRepository,
    SkillRecord,
    SkillScope,
    SkillVersionRecord,
)
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.network_policy import validate_git_repo_url
from packages.platform_core.domain.ports import AuditRepository, ObjectStoragePort
from packages.platform_core.domain.rbac import require_org_admin
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext
from packages.runtime_adapter.runner_factory import _tenant_backend
from packages.runtime_adapter.skills_mount import (
    PLATFORM_SKILLS_MOUNT_POINT,
    SkillSnapshotMaterializer,
    skill_version,
)

_SPEC_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_MAX_SKILL_BYTES = 16 * 1024 * 1024
_MAX_SKILL_FILES = 200


def parse_agentskills_markdown(skill_md: str) -> dict[str, Any]:
    """Validate and parse SKILL.md YAML frontmatter per https://agentskills.io/specification."""
    text_val = skill_md.lstrip("\ufeff")
    if not text_val.startswith("---"):
        raise ValueError("SKILL.md must begin with YAML frontmatter delimited by ---")
    parts = text_val.split("---", 2)
    if len(parts) < 3:
        raise ValueError("SKILL.md frontmatter is missing closing ---")
    front_raw, body = parts[1], parts[2].strip()
    if not body:
        raise ValueError("SKILL.md must contain skill instructions after frontmatter")
    parsed = yaml.safe_load(front_raw)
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


def _safe_rel_path(raw: str) -> Path:
    norm = raw.replace("\\", "/").lstrip("/")
    p = Path(norm)
    if not norm or p.is_absolute() or ".." in p.parts:
        raise ValueError(f"Unsafe relative path in skill package: {raw}")
    if any(part in {"", ".", ".."} for part in p.parts):
        raise ValueError(f"Invalid path segment in skill package: {raw}")
    return p


def _pack_directory_tar_gz(root: Path) -> tuple[bytes, tuple[str, ...]]:
    buf = io.BytesIO()
    files: list[str] = []
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for entry in sorted(root.rglob("*")):
            if entry.is_symlink():
                raise ValueError(f"Symlink forbidden in skill package: {entry.name}")
            if not entry.is_file():
                continue
            rel = entry.relative_to(root).as_posix()
            files.append(rel)
            info = tarfile.TarInfo(name=rel)
            data = entry.read_bytes()
            info.size = len(data)
            info.mode = 0o755 if (entry.stat().st_mode & 0o111) else 0o644
            info.mtime = 0
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue(), tuple(files)


def _extract_tar_gz_safe(archive_bytes: bytes, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    resolved_dest = dest.resolve()
    total = 0
    count = 0
    with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as tar:
        for member in tar.getmembers():
            if member.issym() or member.islnk() or not member.isfile():
                raise ValueError("Skill archive contains forbidden non-regular entry")
            rel = _safe_rel_path(member.name)
            target = (resolved_dest / rel).resolve()
            if resolved_dest not in target.parents:
                raise ValueError("Path traversal detected in skill archive")
            count += 1
            total += member.size
            if count > _MAX_SKILL_FILES or total > _MAX_SKILL_BYTES:
                raise ValueError("Skill archive exceeds safety limits")
            target.parent.mkdir(parents=True, exist_ok=True)
            extracted = tar.extractfile(member)
            if extracted is None:
                continue
            target.write_bytes(extracted.read())
            target.chmod(0o755 if (member.mode & 0o111) else 0o644)


class SkillService:
    """Manages personal/org skills, immutable S3 versions, project bindings, and Bubblewrap sandbox testing."""

    def __init__(
        self,
        *,
        repo: PostgresSkillRepository,
        storage: ObjectStoragePort,
        runtime_data_dir: Path,
        tenancy: TenancyService | None = None,
        audits: AuditRepository | None = None,
        builtin_skills: tuple[SkillPin, ...] = (),
        resource_links: Any = None,
    ) -> None:
        self._repo = repo
        self._storage = storage
        self._runtime_data_dir = runtime_data_dir
        self._cache_root = runtime_data_dir / "skill_cache"
        self._cache_root.mkdir(parents=True, exist_ok=True)
        self._tenancy = tenancy
        self._audits = audits
        self._builtin_skills = builtin_skills
        self._resource_links = resource_links

    def _audit(self, ctx: TenantContext, action: str, skill_id: str, metadata: dict[str, Any] | None = None) -> None:
        if self._audits is None:
            return
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action=action,
                resource_type="skill",
                resource_id=skill_id,
                outcome=AuditOutcome.ALLOW,
                metadata=metadata or {},
            ),
        )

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
            if self._tenancy is not None:
                self._tenancy.require_project_access(ctx, project_id.strip(), minimum_role=ProjectRole.PROJECT_ADMIN)
        elif owner_id is not None and owner_id != ctx.principal_id:
            raise AuthorizationError("Cannot modify another user's personal skill")

    def _ingest_directory(
        self,
        ctx: TenantContext,
        *,
        scope: SkillScope,
        source_dir: Path,
        source_type: str,
        source_ref: str | None = None,
        project_id: str | None = None,
    ) -> tuple[SkillRecord, SkillVersionRecord]:
        clean_pid = project_id.strip() if scope is SkillScope.PROJECT and project_id else None
        self._authorize_write(ctx, scope, project_id=clean_pid)
        skill_md_path = source_dir / "SKILL.md"
        if not skill_md_path.is_file() or skill_md_path.is_symlink():
            raise ValueError("Skill package is missing SKILL.md at root")
        parsed = parse_agentskills_markdown(skill_md_path.read_text(encoding="utf-8"))
        slug = parsed["name"]

        # Verify file count / size / symlink safety & compute canonical SHA256 fingerprint.
        ver_sha = skill_version(source_dir)
        archive_bytes, file_list = _pack_directory_tar_gz(source_dir)
        if len(file_list) > _MAX_SKILL_FILES or len(archive_bytes) > _MAX_SKILL_BYTES:
            raise ValueError("Skill package exceeds maximum file count or size limit")

        sha_hex = ver_sha.removeprefix("sha256:")
        scope_seg = f"project/{clean_pid}" if clean_pid else scope.value
        obj_key = f"tenants/{ctx.tenant_id}/skills/{scope_seg}/{slug}/{sha_hex}.tar.gz"
        self._storage.put_object(obj_key, archive_bytes, content_type="application/gzip")

        skill, ver = self._repo.upsert_skill_with_version(
            ctx,
            scope=scope,
            project_id=clean_pid,
            slug=slug,
            name=parsed["name"],
            description=parsed["description"],
            license_text=parsed["license"],
            compatibility=parsed["compatibility"],
            allowed_tools=parsed["allowed_tools"],
            metadata=parsed["metadata"],
            version_sha256=ver_sha,
            source_type=source_type,
            source_ref=source_ref,
            archive_object_key=obj_key,
            size_bytes=len(archive_bytes),
            file_list=file_list,
            frontmatter=parsed["frontmatter"],
        )
        self._audit(
            ctx,
            f"skill.{source_type}",
            skill.skill_id,
            {"slug": skill.slug, "scope": scope.value, "project_id": clean_pid, "version": ver.version_sha256},
        )
        return skill, ver

    def upload_files(
        self,
        ctx: TenantContext,
        *,
        scope: SkillScope,
        files: Mapping[str, bytes],
        source_type: str = "upload",
        source_ref: str | None = None,
        project_id: str | None = None,
    ) -> tuple[SkillRecord, SkillVersionRecord]:
        if not files:
            raise ValueError("Skill upload requires at least SKILL.md")
        if len(files) > _MAX_SKILL_FILES:
            raise ValueError("Too many files in skill package")
        total = 0
        with tempfile.TemporaryDirectory(prefix="dap-skill-upload-") as tmp:
            root = Path(tmp)
            for rel_raw, data in files.items():
                rel = _safe_rel_path(rel_raw)
                total += len(data)
                if total > _MAX_SKILL_BYTES:
                    raise ValueError("Skill upload exceeds 16 MiB size limit")
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            return self._ingest_directory(
                ctx,
                scope=scope,
                source_dir=root,
                source_type=source_type,
                source_ref=source_ref,
                project_id=project_id,
            )

    def import_zip(
        self,
        ctx: TenantContext,
        *,
        scope: SkillScope,
        zip_bytes: bytes,
        source_ref: str | None = None,
        project_id: str | None = None,
    ) -> tuple[SkillRecord, SkillVersionRecord]:
        if len(zip_bytes) > _MAX_SKILL_BYTES:
            raise ValueError("ZIP archive exceeds 16 MiB limit")
        with tempfile.TemporaryDirectory(prefix="dap-skill-zip-") as tmp:
            extract_root = Path(tmp)
            total = 0
            count = 0
            try:
                zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
            except zipfile.BadZipFile as exc:
                raise ValueError("Invalid ZIP archive") from exc
            with zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    mode = info.external_attr >> 16
                    if stat.S_ISLNK(mode):
                        raise ValueError(f"Symlink forbidden in ZIP archive: {info.filename}")
                    rel = _safe_rel_path(info.filename)
                    if rel.parts[0] == "__MACOSX":
                        continue
                    count += 1
                    total += info.file_size
                    if count > _MAX_SKILL_FILES or total > _MAX_SKILL_BYTES:
                        raise ValueError("Expanded ZIP archive exceeds safety limits")
                    dest = extract_root / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(zf.read(info))
                    if mode & 0o111:
                        dest.chmod(0o755)

            # Support both root SKILL.md and single top-level directory containing SKILL.md.
            skill_root = extract_root
            if not (skill_root / "SKILL.md").is_file():
                children = [c for c in extract_root.iterdir() if c.is_dir()]
                if len(children) == 1 and (children[0] / "SKILL.md").is_file():
                    skill_root = children[0]
            return self._ingest_directory(
                ctx,
                scope=scope,
                source_dir=skill_root,
                source_type="zip",
                source_ref=source_ref,
                project_id=project_id,
            )

    def import_git(
        self,
        ctx: TenantContext,
        *,
        scope: SkillScope,
        repo_url: str,
        ref: str,
        subpath: str = "",
        project_id: str | None = None,
    ) -> tuple[SkillRecord, SkillVersionRecord]:
        clean_url = validate_git_repo_url(repo_url)
        clean_ref = ref.strip()
        if not clean_url or not clean_ref:
            raise ValueError("Git import requires both repo_url and pinned ref")
        if clean_ref.startswith("-"):
            raise ValueError("Invalid git ref")

        env = {
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ALLOW_PROTOCOL": "http:https:file",
        }
        with tempfile.TemporaryDirectory(prefix="dap-skill-git-") as tmp:
            repo_dir = Path(tmp) / "repo"
            clone = subprocess.run(
                ["git", "clone", "--no-checkout", "--depth=1", clean_url, str(repo_dir)],
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
                env=env,
            )
            if clone.returncode != 0:
                raise ValueError(f"Git clone failed: {clone.stderr.strip()[:240]}")
            fetch = subprocess.run(
                ["git", "-C", str(repo_dir), "fetch", "--depth=1", "origin", clean_ref],
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
                env=env,
            )
            checkout_target = "FETCH_HEAD" if fetch.returncode == 0 else clean_ref
            checkout = subprocess.run(
                ["git", "-C", str(repo_dir), "checkout", "--force", checkout_target],
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
                env=env,
            )
            if checkout.returncode != 0:
                raise ValueError(f"Git checkout failed for ref '{clean_ref}'")
            rev = subprocess.run(
                ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
                check=False,
                capture_output=True,
                text=True,
                timeout=10,
                env=env,
            )
            pinned_sha = rev.stdout.strip() or clean_ref

            target_dir = repo_dir
            if subpath.strip():
                rel = _safe_rel_path(subpath.strip())
                target_dir = (repo_dir / rel).resolve()
                if repo_dir.resolve() not in target_dir.parents and target_dir != repo_dir.resolve():
                    raise ValueError("Subpath escapes repository root")
            # Copy excluding .git so skill tree contains only clean skill files.
            clean_stage = Path(tmp) / "stage"
            shutil.copytree(target_dir, clean_stage, ignore=shutil.ignore_patterns(".git"))
            return self._ingest_directory(
                ctx,
                scope=scope,
                source_dir=clean_stage,
                source_type="git",
                source_ref=f"{clean_url}@{pinned_sha}",
                project_id=project_id,
            )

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
                desc = ""
                skill_md = pin.source_dir / "SKILL.md"
                if skill_md.is_file():
                    try:
                        desc = parse_agentskills_markdown(skill_md.read_text(encoding="utf-8"))["description"]
                    except ValueError:
                        desc = "内置技能"
                results.append(
                    {
                        "skill_id": f"builtin:{pin.skill_id}",
                        "scope": "builtin",
                        "project_id": None,
                        "slug": pin.skill_id,
                        "name": pin.skill_id,
                        "description": desc,
                        "active_version": pin.version,
                        "enabled": True,
                        "allowed_tools": [],
                        "metadata": {},
                    }
                )
        for s in self._repo.list_skills(ctx):
            if scope is not None and s.scope is not scope:
                continue
            if project_id is not None and s.project_id != project_id:
                continue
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
        self._audit(ctx, "skill.update", skill_id, {"enabled": updated.enabled, "active_version": updated.active_version})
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
            self._audit(ctx, "skill.delete", skill_id)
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
        self._audit(ctx, "skill.bind_project", skill_id, {"project_id": project_id, "pinned_version": pinned_version})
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

    def _ensure_cached_version(self, tenant_id: str, slug: str, ver: SkillVersionRecord) -> Path:
        sha_hex = ver.version_sha256.removeprefix("sha256:")
        dest = self._cache_root / tenant_id / ver.skill_id / sha_hex
        if dest.is_dir() and (dest / "SKILL.md").is_file():
            if skill_version(dest) == ver.version_sha256:
                return dest
            shutil.rmtree(dest, ignore_errors=True)
        archive_bytes = self._storage.get_object(ver.archive_object_key)
        tmp_dir = Path(tempfile.mkdtemp(prefix="extract-", dir=self._cache_root))
        try:
            _extract_tar_gz_safe(archive_bytes, tmp_dir)
            if skill_version(tmp_dir) != ver.version_sha256:
                raise ValueError("Immutable skill archive failed SHA256 integrity check")
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            shutil.move(str(tmp_dir), str(dest))
        finally:
            if tmp_dir.exists():
                shutil.rmtree(tmp_dir, ignore_errors=True)
        return dest

    def resolve_active_skill_pins(
        self,
        ctx: TenantContext,
        *,
        project_id: str | None = None,
    ) -> dict[str, str]:
        """Compute exact slug -> version_sha256 pins for a newly started run (builtin + org + personal + project)."""
        pins: dict[str, str] = {pin.skill_id: pin.version for pin in self._builtin_skills}
        all_enabled = self._repo.list_skills(ctx, enabled_only=True)
        # Apply org skills first, then personal skills; NEVER leak unrelated project-scoped skills!
        for skill in sorted(
            (s for s in all_enabled if s.scope is not SkillScope.PROJECT),
            key=lambda s: s.scope is SkillScope.PERSONAL,
        ):
            pins[skill.slug] = skill.active_version

        if project_id:
            allowed = True
            if self._tenancy is not None:
                try:
                    self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.VIEWER)
                except (AuthorizationError, ResourceNotFoundError):
                    allowed = False
            if allowed:
                # Direct project-owned skills
                for skill in all_enabled:
                    if skill.scope is SkillScope.PROJECT and skill.project_id == project_id:
                        pins[skill.slug] = skill.active_version
                # Project-bound skills with optional historical version pinning
                for skill, pinned_ver in self._repo.list_project_skills(ctx, project_id):
                    if skill.enabled:
                        pins[skill.slug] = pinned_ver or skill.active_version
                # Explicit multi-project resource links (requires 'use' or 'read')
                if self._resource_links is not None:
                    from packages.platform_core.domain.scope import ResourceAction, ResourceType

                    links = self._resource_links.list_links(
                        ctx, resource_type=ResourceType.SKILL, target_project_id=project_id
                    )
                    by_id = {s.skill_id: s for s in all_enabled}
                    for link in links:
                        if not (link.granted_actions & {ResourceAction.USE, ResourceAction.READ}):
                            continue
                        skill = by_id.get(link.resource_id)
                        if skill is not None and skill.enabled:
                            pins[skill.slug] = link.pinned_version or skill.active_version
        return pins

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
            skill, ver = found
            cached_dir = self._ensure_cached_version(ctx.tenant_id, skill.slug, ver)
            resolved.append(SkillPin(skill_id=skill.slug, version=ver.version_sha256, source_dir=cached_dir))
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
        cached_dir = self._ensure_cached_version(ctx.tenant_id, skill.slug, ver)
        pin = SkillPin(skill_id=skill.slug, version=ver.version_sha256, source_dir=cached_dir)

        materializer = SkillSnapshotMaterializer(self._runtime_data_dir / "skill_snapshots")
        snap_dir, ro_mounts = materializer.materialize(run_id=f"test-{uuid.uuid4().hex[:10]}", pins=(pin,))
        with tempfile.TemporaryDirectory(prefix="dap-skill-sandbox-") as ws_tmp:
            try:
                cfg = SandboxConfig(
                    workspace=Path(ws_tmp),
                    mode="restricted",
                    extra_read_only_mounts=ro_mounts,
                    fixed_mode=True,
                )
                selected = _tenant_backend(cfg)
                executor = selected.backend.executor
                try:
                    read_res = executor.execute(
                        f"test -r {PLATFORM_SKILLS_MOUNT_POINT}/{skill.slug}/SKILL.md && head -n 5 {PLATFORM_SKILLS_MOUNT_POINT}/{skill.slug}/SKILL.md",
                        timeout=10,
                    )
                    write_res = executor.execute(
                        f"touch {PLATFORM_SKILLS_MOUNT_POINT}/{skill.slug}/.ro_probe 2>/dev/null",
                        timeout=10,
                    )
                    ok = read_res.exit_code == 0 and write_res.exit_code != 0
                    self._audit(ctx, "skill.sandbox_test", skill_id, {"ok": ok, "version": target_ver})
                    return {
                        "ok": ok,
                        "skill_id": skill_id,
                        "slug": skill.slug,
                        "version": target_ver,
                        "readable": read_res.exit_code == 0,
                        "read_only_enforced": write_res.exit_code != 0,
                        "mount_path": f"{PLATFORM_SKILLS_MOUNT_POINT}/{skill.slug}",
                    }
                finally:
                    executor.pool.shutdown("skill sandbox test complete")
            finally:
                if snap_dir is not None:
                    shutil.rmtree(snap_dir, ignore_errors=True)
