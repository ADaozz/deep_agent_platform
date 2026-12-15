"""PostgreSQL RLS repository for same-tenant multi-project resource links (`governance.resource_links`)."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.scope import LinkSource, ResourceAction, ResourceLink, ResourceScope, ResourceType
from packages.platform_core.domain.tenancy import TenantContext

# The RLS-visible projection intentionally excludes credentials, connection settings and content.
_SOURCES = {
    ResourceType.KNOWLEDGE_SPACE: """
        SELECT tenant_id, visibility AS scope, project_id, principal_id AS owner_principal_id
        FROM knowledge.spaces WHERE space_id=:rid""",
    ResourceType.GROUP: """
        SELECT tenant_id, scope, project_id, created_by AS owner_principal_id
        FROM collab.groups WHERE group_id=:rid""",
    ResourceType.WORKFLOW: """
        SELECT tenant_id, visibility AS scope, project_id, owner_principal_id
        FROM workflow.workflows WHERE workflow_id=:rid""",
    ResourceType.SKILL: """
        SELECT tenant_id, scope, project_id, owner_principal_id
        FROM capability.skills WHERE skill_id=:rid AND deleted_at IS NULL""",
    ResourceType.CREDENTIAL: """
        SELECT tenant_id, scope, project_id, owner_principal_id, credential_type='browser_session' AS browser_session
        FROM capability.credentials WHERE credential_id=:rid AND revoked_at IS NULL""",
    ResourceType.CONNECTOR: """
        SELECT i.tenant_id, i.scope, i.project_id, i.owner_principal_id,
               d.transport='http_session' OR d.auth_type='browser_session' AS browser_session
        FROM capability.connector_installations i
        JOIN capability.connector_definitions d USING (tenant_id, definition_id)
        WHERE i.installation_id=:rid AND i.revoked_at IS NULL AND d.deleted_at IS NULL""",
}


def _to_link(row: Any) -> ResourceLink:
    actions = frozenset(ResourceAction(str(a)) for a in (row["granted_actions"] or []))
    return record(
        ResourceLink, row,
        resource_type=ResourceType(row["resource_type"]),
        granted_actions=actions,
        source_project_id=str(row["source_project_id"]) if row.get("source_project_id") else None,
    )


class PostgresResourceLinkRepository(PostgresRepository):
    """RLS-isolated repository for explicit multi-project resource references & grants."""

    def get_source(self, ctx: TenantContext, kind: ResourceType, resource_id: str) -> LinkSource | None:
        row = self._db.row(ctx, _SOURCES[kind], rid=resource_id)
        if row is None:
            return None
        scope = ResourceScope.from_record(
            scope_value=row.scope, tenant_id=row.tenant_id,
            owner_principal_id=row.owner_principal_id, project_id=row.project_id,
        )
        return LinkSource(scope, browser_session=bool(row.get("browser_session")))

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
        row = self._db.required_row(ctx, """
            INSERT INTO governance.resource_links (
                link_id, tenant_id, resource_type, resource_id, target_project_id,
                granted_actions, pinned_version, source_project_id, created_by
            ) VALUES (:lid, :tid, :rtype, :rid, :tproj, :actions, :pinned, :sproj, :actor)
            ON CONFLICT (tenant_id, resource_type, resource_id, target_project_id) WHERE revoked_at IS NULL
            DO UPDATE SET granted_actions=EXCLUDED.granted_actions, pinned_version=EXCLUDED.pinned_version,
                          source_project_id=EXCLUDED.source_project_id, updated_at=clock_timestamp()
            RETURNING *
        """, lid=f"lnk_{uuid.uuid4().hex[:20]}", tid=ctx.tenant_id, rtype=resource_type.value, rid=resource_id,
            tproj=target_project_id, actions=sorted({a.value for a in granted_actions}), pinned=pinned_version,
            sproj=source_project_id, actor=ctx.principal_id)
        return _to_link(row)

    def get_link(self, ctx: TenantContext, link_id: str) -> ResourceLink | None:
        row = self._db.row(
            ctx, "SELECT * FROM governance.resource_links WHERE link_id = :lid",
            lid=link_id,
        )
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
        rows = self._db.rows(
            ctx, f"SELECT * FROM governance.resource_links {where}ORDER BY updated_at DESC",
            **params,
        )
        return [_to_link(r) for r in rows]

    def update_link(
        self,
        ctx: TenantContext,
        link_id: str,
        *,
        expected_update: datetime,
        granted_actions: Iterable[ResourceAction] | None = None,
        pinned_version: str | None = None,
        update_pinned_version: bool = False,
    ) -> ResourceLink | None:
        sets = ["updated_at = clock_timestamp()"]
        params: dict[str, Any] = {"lid": link_id, "expected": expected_update}
        if granted_actions is not None:
            sets.append("granted_actions = :actions")
            params["actions"] = sorted({a.value for a in granted_actions})
        if update_pinned_version:
            sets.append("pinned_version = :pinned")
            params["pinned"] = pinned_version
        row = self._db.row(ctx, f"""
            UPDATE governance.resource_links
            SET {', '.join(sets)}
            WHERE link_id = :lid AND revoked_at IS NULL AND updated_at = :expected
            RETURNING *
        """, **params)
        return _to_link(row) if row else None

    def revoke_link(self, ctx: TenantContext, link_id: str) -> bool:
        return self._db.execute(ctx, """
            UPDATE governance.resource_links SET revoked_at = NOW(), updated_at = NOW()
            WHERE link_id=:lid AND revoked_at IS NULL
        """, lid=link_id) == 1
