"""Private compaction archive store and authorized recall queries under PostgreSQL RLS."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from sqlalchemy import text

from packages.contracts.runtime import ContextArchiveRecord, RuntimeScope
from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.memory import ArchiveSummaryEntry
from packages.platform_core.domain.tenancy import TenantContext


class PostgresArchiveSink:
    def __init__(
        self,
        db: PostgresDatabase,
        ctx: TenantContext,
        *,
        project_id: str | None = None,
        on_archive_written: Callable[[ContextArchiveRecord], None] | None = None,
    ) -> None:
        self._db = db
        self._ctx = ctx
        self._project_id = project_id
        self._on_archive_written = on_archive_written

    def _key(self, scope: RuntimeScope | ContextArchiveRecord, archive_id: str) -> dict[str, str]:
        if (scope.tenant_id, scope.principal_id) != (self._ctx.tenant_id, self._ctx.principal_id):
            raise AuthorizationError("Invalid archive identity")
        return {
            "tenant": self._ctx.tenant_id,
            "principal": self._ctx.principal_id,
            "branch": scope.branch_id,
            "conversation": scope.conversation_id,
            "thread": scope.runtime_thread_id,
            "archive": archive_id,
        }

    def has_archive(self, scope: RuntimeScope, archive_id: str) -> bool:
        with self._db.tenant_transaction(self._ctx) as conn:
            return (
                conn.execute(
                    text("""
                SELECT 1 FROM runtime.context_archives
                WHERE tenant_id=:tenant AND principal_id=:principal AND branch_id=:branch
                  AND conversation_id=:conversation AND runtime_thread_id=:thread AND archive_id=:archive
            """),
                    self._key(scope, archive_id),
                ).first()
                is not None
            )

    def write_archive(self, record: ContextArchiveRecord) -> None:
        with self._db.tenant_transaction(self._ctx) as conn:
            res = conn.execute(
                text("""
                INSERT INTO runtime.context_archives
                    (tenant_id, principal_id, branch_id, conversation_id, runtime_thread_id,
                     archive_id, checkpoint_ref, parent_id, source_message_ids, created_at,
                     project_id, summary_text, constraints, decisions, raw_message_count)
                VALUES (:tenant, :principal, :branch, :conversation, :thread, :archive,
                        :checkpoint, :parent, :messages, :created,
                        :project_id, :summary_text, CAST(:constraints AS jsonb), CAST(:decisions AS jsonb), :raw_count)
                ON CONFLICT (tenant_id, principal_id, branch_id, archive_id) DO NOTHING
                RETURNING archive_id
            """),
                {
                    **self._key(record, record.archive_id),
                    "checkpoint": record.checkpoint_ref,
                    "parent": next(iter(record.parent_archive_ids), None),
                    "messages": list(record.source_message_ids),
                    "created": record.created_at,
                    "project_id": self._project_id,
                    "summary_text": record.summary or "",
                    "constraints": json.dumps(list(record.constraints), ensure_ascii=False),
                    "decisions": json.dumps(list(record.decisions), ensure_ascii=False),
                    "raw_count": int(record.raw_message_count or 0),
                },
            )
            inserted = res.first() is not None
        if inserted and self._on_archive_written is not None:
            self._on_archive_written(record)


def _to_archive_entry(row: Any) -> ArchiveSummaryEntry:
    raw_constraints = row["constraints"] or []
    raw_decisions = row["decisions"] or []
    return ArchiveSummaryEntry(
        archive_id=row["archive_id"],
        tenant_id=row["tenant_id"],
        principal_id=row["principal_id"],
        conversation_id=row["conversation_id"],
        branch_id=row["branch_id"],
        runtime_thread_id=row["runtime_thread_id"],
        checkpoint_ref=row["checkpoint_ref"],
        parent_id=row["parent_id"],
        project_id=row["project_id"],
        source_message_ids=tuple(row["source_message_ids"] or ()),
        summary_text=str(row["summary_text"] or ""),
        constraints=tuple(str(c) for c in raw_constraints if str(c).strip()),
        decisions=tuple(str(d) for d in raw_decisions if str(d).strip()),
        raw_message_count=int(row["raw_message_count"] or 0),
        created_at=row["created_at"],
    )


def list_active_archives(
    db: PostgresDatabase,
    ctx: TenantContext,
    *,
    branch_id: str | None = None,
    include_cross_session: bool = False,
    allowed_project_ids: tuple[str, ...] = (),
    limit: int = 80,
) -> list[ArchiveSummaryEntry]:
    """List non-revoked compaction archives strictly within authorized scope and PostgreSQL RLS."""
    with db.tenant_transaction(ctx) as conn:
        if not include_cross_session:
            if not branch_id:
                return []
            rows = conn.execute(
                text("""
                    SELECT archive_id, tenant_id, principal_id, conversation_id, branch_id,
                           runtime_thread_id, checkpoint_ref, parent_id, project_id,
                           source_message_ids, summary_text, constraints, decisions,
                           raw_message_count, created_at
                    FROM runtime.context_archives
                    WHERE revoked_at IS NULL AND branch_id = :branch_id
                    ORDER BY created_at DESC
                    LIMIT :lim
                """),
                {"branch_id": branch_id, "lim": limit},
            ).mappings().all()
        else:
            rows = conn.execute(
                text("""
                    SELECT archive_id, tenant_id, principal_id, conversation_id, branch_id,
                           runtime_thread_id, checkpoint_ref, parent_id, project_id,
                           source_message_ids, summary_text, constraints, decisions,
                           raw_message_count, created_at
                    FROM runtime.context_archives
                    WHERE revoked_at IS NULL
                      AND (
                          branch_id = :branch_id
                          OR project_id IS NULL
                          OR project_id = ANY(CAST(:project_ids AS text[]))
                      )
                    ORDER BY created_at DESC
                    LIMIT :lim
                """),
                {"branch_id": branch_id or "", "project_ids": list(allowed_project_ids), "lim": limit},
            ).mappings().all()
    return [_to_archive_entry(r) for r in rows]


def revoke_archives(
    db: PostgresDatabase,
    ctx: TenantContext,
    *,
    conversation_id: str | None = None,
    branch_id: str | None = None,
    archive_id: str | None = None,
) -> int:
    """Mark matching context archives as revoked under RLS so they never reappear in recall."""
    clauses: list[str] = ["revoked_at IS NULL"]
    params: dict[str, Any] = {}
    if conversation_id:
        clauses.append("conversation_id = :cid")
        params["cid"] = conversation_id
    if branch_id:
        clauses.append("branch_id = :bid")
        params["bid"] = branch_id
    if archive_id:
        clauses.append("archive_id = :aid")
        params["aid"] = archive_id
    if not params:
        return 0
    sql = "UPDATE runtime.context_archives SET revoked_at = NOW() WHERE " + " AND ".join(clauses)
    with db.tenant_transaction(ctx) as conn:
        result = conn.execute(text(sql), params)
        return int(result.rowcount or 0)
