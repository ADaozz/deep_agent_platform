"""Skill Center PostgreSQL RLS repository."""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.skills import (
    SkillRecord,
    SkillScope,
    SkillVersionRecord,
)
from packages.platform_core.domain.tenancy import TenantContext

_SKILL_COLS = """
    skill_id, tenant_id, owner_principal_id, scope, project_id, slug, name, description,
    license, compatibility, allowed_tools, metadata, active_version, enabled,
    deleted_at, created_at, updated_at
"""

_VER_COLS = """
    skill_id, version_sha256, tenant_id, owner_principal_id, scope, project_id, source_type,
    source_ref, archive_object_key, size_bytes, file_list, frontmatter, created_at
"""


def _to_skill(row: Any) -> SkillRecord:
    return record(
        SkillRecord, row,
        scope=SkillScope(row["scope"]),
        allowed_tools=tuple(row["allowed_tools"] or ()),
        metadata=dict(row["metadata"] or {}),
    )


def _to_version(row: Any) -> SkillVersionRecord:
    return record(
        SkillVersionRecord, row,
        scope=SkillScope(row["scope"]),
        size_bytes=int(row["size_bytes"] or 0),
        file_list=tuple(row["file_list"] or ()),
        frontmatter=dict(row["frontmatter"] or {}),
    )


class PostgresSkillRepository(PostgresRepository):
    def upsert_skill_with_version(
        self,
        ctx: TenantContext,
        *,
        scope: SkillScope,
        project_id: str | None = None,
        slug: str,
        name: str,
        description: str,
        license_text: str | None,
        compatibility: str | None,
        allowed_tools: tuple[str, ...],
        metadata: dict[str, Any],
        version_sha256: str,
        source_type: str,
        source_ref: str | None,
        archive_object_key: str,
        size_bytes: int,
        file_list: tuple[str, ...],
        frontmatter: dict[str, Any],
    ) -> tuple[SkillRecord, SkillVersionRecord]:
        clean_pid = project_id.strip() if scope is SkillScope.PROJECT and project_id else None
        with self._db.tenant_transaction(ctx) as conn:
            existing = conn.execute(
                text(
                    f"SELECT {_SKILL_COLS} FROM capability.skills "
                    "WHERE scope = :scope AND slug = :slug AND deleted_at IS NULL "
                    "  AND COALESCE(project_id, '') = COALESCE(:pid, '') "
                    "  AND (scope <> 'personal' OR owner_principal_id = :owner) FOR UPDATE"
                ),
                {"scope": scope.value, "slug": slug, "pid": clean_pid, "owner": ctx.principal_id},
            ).mappings().first()

            if existing is None:
                skill_id = f"skl_{uuid.uuid4().hex[:20]}"
                skill_row = conn.execute(
                    text(
                        f"""
                        INSERT INTO capability.skills (
                            skill_id, tenant_id, owner_principal_id, scope, project_id, slug, name, description,
                            license, compatibility, allowed_tools, metadata, active_version, enabled
                        ) VALUES (
                            :sid, :tid, :owner, :scope, :pid, :slug, :name, :desc,
                            :lic, :compat, :atools, CAST(:meta AS jsonb), :ver, true
                        )
                        RETURNING {_SKILL_COLS}
                        """
                    ),
                    {
                        "sid": skill_id,
                        "tid": ctx.tenant_id,
                        "owner": ctx.principal_id,
                        "scope": scope.value,
                        "pid": clean_pid,
                        "slug": slug,
                        "name": name,
                        "desc": description,
                        "lic": license_text,
                        "compat": compatibility,
                        "atools": list(allowed_tools),
                        "meta": json.dumps(metadata, ensure_ascii=False),
                        "ver": version_sha256,
                    },
                ).mappings().one()
            else:
                skill_id = str(existing["skill_id"])
                skill_row = conn.execute(
                    text(
                        f"""
                        UPDATE capability.skills
                        SET name = :name,
                            description = :desc,
                            license = :lic,
                            compatibility = :compat,
                            allowed_tools = :atools,
                            metadata = CAST(:meta AS jsonb),
                            active_version = :ver,
                            updated_at = NOW()
                        WHERE skill_id = :sid
                        RETURNING {_SKILL_COLS}
                        """
                    ),
                    {
                        "sid": skill_id,
                        "name": name,
                        "desc": description,
                        "lic": license_text,
                        "compat": compatibility,
                        "atools": list(allowed_tools),
                        "meta": json.dumps(metadata, ensure_ascii=False),
                        "ver": version_sha256,
                    },
                ).mappings().one()

            ver_row = conn.execute(
                text(
                    f"""
                    INSERT INTO capability.skill_versions (
                        skill_id, version_sha256, tenant_id, owner_principal_id, scope, project_id,
                        source_type, source_ref, archive_object_key, size_bytes, file_list, frontmatter
                    ) VALUES (
                        :sid, :ver, :tid, :owner, :scope, :pid,
                        :stype, :sref, :obj, :sz, CAST(:files AS jsonb), CAST(:fm AS jsonb)
                    )
                    ON CONFLICT (skill_id, version_sha256) DO UPDATE
                        SET source_ref = COALESCE(EXCLUDED.source_ref, capability.skill_versions.source_ref)
                    RETURNING {_VER_COLS}
                    """
                ),
                {
                    "sid": skill_id,
                    "ver": version_sha256,
                    "tid": ctx.tenant_id,
                    "owner": ctx.principal_id,
                    "scope": scope.value,
                    "pid": clean_pid,
                    "stype": source_type,
                    "sref": source_ref,
                    "obj": archive_object_key,
                    "sz": size_bytes,
                    "files": json.dumps(list(file_list), ensure_ascii=False),
                    "fm": json.dumps(frontmatter, ensure_ascii=False),
                },
            ).mappings().one()
        return _to_skill(skill_row), _to_version(ver_row)

    def get_skill(self, ctx: TenantContext, skill_id: str, *, include_deleted: bool = False) -> SkillRecord | None:
        clause = "" if include_deleted else "AND deleted_at IS NULL"
        row = self._db.row(
            ctx, f"SELECT {_SKILL_COLS} FROM capability.skills WHERE skill_id = :sid {clause}",
            sid=skill_id,
        )
        return _to_skill(row) if row else None

    def list_skills(self, ctx: TenantContext, *, enabled_only: bool = False) -> list[SkillRecord]:
        clause = "AND enabled = true" if enabled_only else ""
        rows = self._db.rows(ctx, f"""
            SELECT {_SKILL_COLS}
            FROM capability.skills
            WHERE deleted_at IS NULL {clause}
            ORDER BY scope ASC, updated_at DESC
        """)
        return [_to_skill(r) for r in rows]

    def get_version(self, ctx: TenantContext, skill_id: str, version_sha256: str) -> SkillVersionRecord | None:
        row = self._db.row(ctx, f"""
            SELECT {_VER_COLS} FROM capability.skill_versions WHERE skill_id = :sid AND version_sha256 = :ver
        """, sid=skill_id, ver=version_sha256)
        return _to_version(row) if row else None

    def find_version_by_slug(self, ctx: TenantContext, slug: str, version_sha256: str) -> tuple[SkillRecord, SkillVersionRecord] | None:
        row = self._db.row(ctx, """
            SELECT s.skill_id, s.tenant_id, s.owner_principal_id, s.scope, s.project_id, s.slug, s.name,        s.description, s.license, s.compatibility, s.allowed_tools, s.metadata,        s.active_version, s.enabled, s.deleted_at, s.created_at, s.updated_at,        v.version_sha256, v.source_type, v.source_ref, v.archive_object_key,        v.size_bytes, v.file_list, v.frontmatter, v.created_at AS v_created_at
            FROM capability.skills s
            JOIN capability.skill_versions v ON v.skill_id = s.skill_id
            WHERE s.slug = :slug AND v.version_sha256 = :ver
            ORDER BY (s.scope = 'personal') DESC LIMIT 1
        """,
            slug=slug,
            ver=version_sha256,
        )
        if row is None:
            return None
        skill = _to_skill(row)
        ver = SkillVersionRecord(
            skill_id=row["skill_id"],
            version_sha256=row["version_sha256"],
            tenant_id=row["tenant_id"],
            owner_principal_id=row["owner_principal_id"],
            scope=SkillScope(row["scope"]),
            source_type=row["source_type"],
            source_ref=row["source_ref"],
            archive_object_key=row["archive_object_key"],
            size_bytes=int(row["size_bytes"] or 0),
            file_list=tuple(row["file_list"] or ()),
            frontmatter=dict(row["frontmatter"] or {}),
            created_at=row["v_created_at"],
        )
        return skill, ver

    def list_versions(self, ctx: TenantContext, skill_id: str) -> list[SkillVersionRecord]:
        rows = self._db.rows(ctx, f"""
            SELECT {_VER_COLS} FROM capability.skill_versions WHERE skill_id = :sid ORDER BY created_at DESC
        """, sid=skill_id)
        return [_to_version(r) for r in rows]

    def list_active_version_meta(self, ctx: TenantContext) -> dict[tuple[str, str], dict[str, Any]]:
        rows = self._db.rows(ctx, """
            SELECT v.skill_id, v.version_sha256, v.source_type, v.source_ref, v.size_bytes, v.file_list
            FROM capability.skill_versions v
            JOIN capability.skills s
              ON s.skill_id = v.skill_id AND s.active_version = v.version_sha256
            WHERE s.deleted_at IS NULL
        """)
        out: dict[tuple[str, str], dict[str, Any]] = {}
        for r in rows:
            files = r.get("file_list") or ()
            out[(str(r["skill_id"]), str(r["version_sha256"]))] = {
                "source_type": str(r["source_type"] or "upload"),
                "source_ref": str(r["source_ref"]) if r.get("source_ref") else None,
                "size_bytes": int(r.get("size_bytes") or 0),
                "file_count": len(files) if isinstance(files, (list, tuple)) else 0,
            }
        return out

    def update_skill(
        self,
        ctx: TenantContext,
        skill_id: str,
        *,
        enabled: bool | None = None,
        active_version: str | None = None,
    ) -> SkillRecord | None:
        sets = ["updated_at = NOW()"]
        params: dict[str, Any] = {"sid": skill_id}
        if enabled is not None:
            sets.append("enabled = :enabled")
            params["enabled"] = enabled
        if active_version is not None:
            sets.append("active_version = :ver")
            params["ver"] = active_version
        row = self._db.row(ctx, f"""
            UPDATE capability.skills
            SET {', '.join(sets)}
            WHERE skill_id = :sid AND deleted_at IS NULL
            RETURNING {_SKILL_COLS}
        """, **params)
        return _to_skill(row) if row else None

    def soft_delete(self, ctx: TenantContext, skill_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text(
                    "UPDATE capability.skills SET deleted_at = NOW(), enabled = false, updated_at = NOW() "
                    "WHERE skill_id = :sid AND deleted_at IS NULL"
                ),
                {"sid": skill_id},
            )
            return int(res.rowcount or 0) > 0

    def bind_project_skill(
        self,
        ctx: TenantContext,
        project_id: str,
        skill_id: str,
        *,
        pinned_version: str | None = None,
    ) -> dict[str, Any]:
        row = self._db.required_row(ctx, """
            INSERT INTO capability.project_skills (project_id, skill_id, tenant_id, pinned_version)
            VALUES (:pid, :sid, :tid, :pver)
            ON CONFLICT (project_id, skill_id) DO UPDATE SET pinned_version = EXCLUDED.pinned_version
            RETURNING project_id, skill_id, pinned_version, created_at
        """, pid=project_id, sid=skill_id, tid=ctx.tenant_id, pver=pinned_version)
        return dict(row)

    def unbind_project_skill(self, ctx: TenantContext, project_id: str, skill_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text("DELETE FROM capability.project_skills WHERE project_id = :pid AND skill_id = :sid"),
                {"pid": project_id, "sid": skill_id},
            )
            return int(res.rowcount or 0) > 0

    def list_project_skills(self, ctx: TenantContext, project_id: str) -> list[tuple[SkillRecord, str | None]]:
        rows = self._db.rows(ctx, """
            SELECT s.skill_id, s.tenant_id, s.owner_principal_id, s.scope, s.project_id, s.slug, s.name,        s.description, s.license, s.compatibility, s.allowed_tools, s.metadata,        s.active_version, s.enabled, s.deleted_at, s.created_at, s.updated_at,        ps.pinned_version
            FROM capability.project_skills ps
            JOIN capability.skills s ON s.skill_id = ps.skill_id
            WHERE ps.project_id = :pid AND s.deleted_at IS NULL
            ORDER BY ps.created_at ASC
        """,
            pid=project_id,
        )
        return [(_to_skill(r), r["pinned_version"]) for r in rows]
