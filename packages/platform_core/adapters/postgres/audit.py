"""Tenant-scoped PostgreSQL persistence for audit."""

from __future__ import annotations

import json

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.tenancy import (
    TenantContext,
)


class PostgresAuditRepository(PostgresRepository):
    def append(self, ctx: TenantContext, event: AuditEvent) -> None:
        self._db.execute(ctx, """
            INSERT INTO audit.audit_events (
                audit_id, tenant_id, principal_id, action,
                resource_type, resource_id, outcome, metadata
            )
            VALUES (:aid, :tid, :pid, :action, :rtype, :rid, :outcome, CAST(:meta AS jsonb))
        """,
            aid=event.audit_id,
            tid=event.tenant_id,
            pid=event.principal_id,
            action=event.action,
            rtype=event.resource_type,
            rid=event.resource_id,
            outcome=event.outcome.value,
            meta=json.dumps(dict(event.metadata), ensure_ascii=False, default=str),
        )

    def list_events(self, ctx: TenantContext, *, limit: int = 100) -> list[AuditEvent]:
        rows = self._db.rows(ctx, """
            SELECT audit_id, tenant_id, principal_id, action, resource_type, resource_id, outcome, metadata, created_at
            FROM audit.audit_events
            ORDER BY created_at DESC LIMIT :lim
        """,
            lim=limit,
        )
        return [
            AuditEvent(
                audit_id=r["audit_id"],
                tenant_id=r["tenant_id"],
                principal_id=r["principal_id"],
                action=r["action"],
                resource_type=r["resource_type"],
                resource_id=r["resource_id"],
                outcome=AuditOutcome(r["outcome"]),
                metadata=dict(r["metadata"] or {}),
                created_at=r["created_at"],
            )
            for r in rows
        ]
