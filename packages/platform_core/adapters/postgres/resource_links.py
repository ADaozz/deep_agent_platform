"""PostgreSQL RLS repository for same-tenant multi-project resource links (`governance.resource_links`)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.scope import ResourceAction, ResourceLink, ResourceType
from packages.platform_core.domain.tenancy import TenantContext

_LINK_COLS = (
    "link_id, tenant_id, resource_type, resource_id, target_project_id, "
    "granted_actions, pinned_version, source_project_id, created_by, revoked_at, created_at, updated_at"
)


def _to_link(row: Any) -> ResourceLink:
    actions = frozenset(ResourceAction(str(a)) for a in (row["granted_actions"] or []))
    return ResourceLink(
        link_id=str(row["link_id"]),
        tenant_id=str(row["tenant_id"]),
        resource_type=ResourceType(str(row["resource_type"])),
        resource_id=str(row["resource_id"]),
        target_project_id=str(row["target_project_id"]),
        granted_actions=actions,
        pinned_version=row["pinned_version"],
        source_project_id=str(row["source_project_id"]) if row.get("source_project_id") else None,
        created_by=str(row["created_by"]),
        revoked_at=row["revoked_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


class PostgresResourceLinkRepository:
    """RLS-isolated repository for explicit multi-project resource references & grants."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def upsert_link(
        self,
        ctx: TenantContext,
        *,
        resource_type: ResourceType,
        resource_id: str,
        target_project_id: str,
        granted_actions: Iterable[ResourceAction],
        pinned_version: str | None = None,
        source_project_id: str | None = None,
    ) -> ResourceLink:
        clean_actions = sorted({a.value for a in granted_actions})
        with self._db.tenant_transaction(ctx) as conn:
            existing = conn.execute(
                text(
                    "SELECT link_id FROM governance.resource_links "
                    "WHERE resource_type = :rtype AND resource_id = :rid "
                    "  AND target_project_id = :tproj AND revoked_at IS NULL"
                ),
                {"rtype": resource_type.value, "rid": resource_id, "tproj": target_project_id},
            ).scalar_one_or_none()
            if existing:
                row = conn.execute(
                    text(
                        f"""
                        UPDATE governance.resource_links
                        SET granted_actions = :actions,
                            pinned_version = :pinned,
                            source_project_id = COALESCE(:sproj, source_project_id),
                            updated_at = NOW()
                        WHERE link_id = :lid
                        RETURNING {_LINK_COLS}
                        """
                    ),
                    {
                        "lid": str(existing),
                        "actions": clean_actions,
                        "pinned": pinned_version,
                        "sproj": source_project_id,
                    },
                ).mappings().one()
            else:
                lid = f"lnk_{uuid.uuid4().hex[:20]}"
                row = conn.execute(
                    text(
                        f"""
                        INSERT INTO governance.resource_links (
                            link_id, tenant_id, resource_type, resource_id, target_project_id,
                            granted_actions, pinned_version, source_project_id, created_by
                        ) VALUES (
                            :lid, :tid, :rtype, :rid, :tproj, :actions, :pinned, :sproj, :by
                        )
                        RETURNING {_LINK_COLS}
                        """
                    ),
                    {
                        "lid": lid,
                        "tid": ctx.tenant_id,
                        "rtype": resource_type.value,
                        "rid": resource_id,
                        "tproj": target_project_id,
                        "actions": clean_actions,
                        "pinned": pinned_version,
                        "sproj": source_project_id,
                        "by": ctx.principal_id,
                    },
                ).mappings().one()
        return _to_link(row)

    def get_link(self, ctx: TenantContext, link_id: str) -> ResourceLink | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"SELECT {_LINK_COLS} FROM governance.resource_links WHERE link_id = :lid"),
                {"lid": link_id},
            ).mappings().first()
        return _to_link(row) if row else None

    def list_links(
        self,
        ctx: TenantContext,
        *,
        resource_type: ResourceType | None = None,
        resource_id: str | None = None,
        target_project_id: str | None = None,
        include_revoked: bool = False,
    ) -> list[ResourceLink]:
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if not include_revoked:
            clauses.append("revoked_at IS NULL")
        if resource_type is not None:
            clauses.append("resource_type = :rtype")
            params["rtype"] = resource_type.value
        if resource_id is not None:
            clauses.append("resource_id = :rid")
            params["rid"] = resource_id
        if target_project_id is not None:
            clauses.append("target_project_id = :tproj")
            params["tproj"] = target_project_id
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(f"SELECT {_LINK_COLS} FROM governance.resource_links {where}ORDER BY updated_at DESC"),
                params,
            ).mappings().all()
        return [_to_link(r) for r in rows]

    def update_link(
        self,
        ctx: TenantContext,
        link_id: str,
        *,
        granted_actions: Iterable[ResourceAction] | None = None,
        pinned_version: str | None = None,
        update_pinned_version: bool = False,
    ) -> ResourceLink | None:
        sets = ["updated_at = NOW()"]
        params: dict[str, Any] = {"lid": link_id}
        if granted_actions is not None:
            sets.append("granted_actions = :actions")
            params["actions"] = sorted({a.value for a in granted_actions})
        if update_pinned_version:
            sets.append("pinned_version = :pinned")
            params["pinned"] = pinned_version
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"UPDATE governance.resource_links SET {', '.join(sets)} "
                    f"WHERE link_id = :lid AND revoked_at IS NULL RETURNING {_LINK_COLS}"
                ),
                params,
            ).mappings().first()
        return _to_link(row) if row else None

    def revoke_link(self, ctx: TenantContext, link_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text(
                    "UPDATE governance.resource_links "
                    "SET revoked_at = NOW(), updated_at = NOW() "
                    "WHERE link_id = :lid AND revoked_at IS NULL"
                ),
                {"lid": link_id},
            )
            return res.rowcount > 0
