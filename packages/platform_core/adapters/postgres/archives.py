"""Private compaction archive store and authorized recall queries under PostgreSQL RLS."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from sqlalchemy import text

from packages.contracts.runtime import ContextArchiveRecord, RuntimeScope
from packages.platform_core.adapters.postgres.db import PostgresDatabase, PostgresRepository
from packages.platform_core.adapters.postgres.records import record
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
    return record(
        ArchiveSummaryEntry, row,
        source_message_ids=tuple(row["source_message_ids"] or ()),
        summary_text=str(row["summary_text"] or ""),
        constraints=tuple(str(c) for c in raw_constraints if str(c).strip()),
        decisions=tuple(str(d) for d in raw_decisions if str(d).strip()),
        raw_message_count=int(row["raw_message_count"] or 0),
    )


class PostgresArchiveRepository(PostgresRepository):
    def list_active(
        self, ctx: TenantContext, *, branch_id: str | None = None, include_cross_session: bool = False,
        allowed_project_ids: tuple[str, ...] = (), limit: int = 80,
    ) -> list[ArchiveSummaryEntry]:
        if not branch_id and not include_cross_session:
            return []
        rows = self._db.rows(ctx, """
            SELECT a.archive_id, a.tenant_id, a.principal_id, a.conversation_id, a.branch_id,
                   a.runtime_thread_id, a.checkpoint_ref, a.parent_id, a.project_id,
                   a.source_message_ids, a.summary_text, a.constraints, a.decisions,
                   a.raw_message_count, a.created_at
            FROM runtime.context_archives a
            JOIN conversation.conversations c ON c.conversation_id = a.conversation_id
            WHERE a.revoked_at IS NULL
              AND c.status != 'deleted'
              AND (
                a.branch_id=:branch OR (:cross AND (a.project_id IS NULL OR a.project_id=ANY(CAST(:projects AS text[]))))
            )
            ORDER BY a.created_at DESC LIMIT :lim
        """, branch=branch_id, cross=include_cross_session, projects=list(allowed_project_ids), lim=limit)
        return [_to_archive_entry(row) for row in rows]

    def revoke(self, ctx: TenantContext, resource_type: str, resource_id: str) -> int:
        if not resource_id:
            return 0
        if resource_type in {"conversation", "branch", "archive", "project"}:
            return self._db.execute(ctx, f"""
                UPDATE runtime.context_archives SET revoked_at=NOW()
                WHERE revoked_at IS NULL AND {resource_type}_id=:resource
            """, resource=resource_id)
        if resource_type == "file":
            return self._db.execute(ctx, """
                UPDATE runtime.context_archives a SET revoked_at=NOW()
                WHERE a.revoked_at IS NULL
                  AND EXISTS (
                      SELECT 1 FROM conversation.message_nodes m
                      WHERE m.conversation_id = a.conversation_id
                        AND (
                            m.attachments::text LIKE :pattern
                            OR m.file_snapshot::text LIKE :pattern
                        )
                  )
            """, pattern=f"%{resource_id}%")
        return 0

    def revoke_all_for_principal(self, ctx: TenantContext) -> int:
        return self._db.execute(ctx, """
            UPDATE runtime.context_archives SET revoked_at=NOW()
            WHERE revoked_at IS NULL AND principal_id=:pid
        """, pid=ctx.principal_id)
