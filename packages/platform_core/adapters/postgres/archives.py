"""Private checkpoint references, without copying sensitive messages into a second store."""

from sqlalchemy import text

from packages.contracts.runtime import ContextArchiveRecord, RuntimeScope
from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext


class PostgresArchiveSink:
    def __init__(self, db: PostgresDatabase, ctx: TenantContext) -> None:
        self._db = db
        self._ctx = ctx

    def _key(self, scope: RuntimeScope | ContextArchiveRecord, archive_id: str) -> dict[str, str]:
        if (scope.tenant_id, scope.principal_id) != (self._ctx.tenant_id, self._ctx.principal_id):
            raise AuthorizationError("Invalid archive identity")
        return {"tenant": self._ctx.tenant_id, "principal": self._ctx.principal_id, "branch": scope.branch_id,
                    "conversation": scope.conversation_id, "thread": scope.runtime_thread_id, "archive": archive_id}

    def has_archive(self, scope: RuntimeScope, archive_id: str) -> bool:
        with self._db.tenant_transaction(self._ctx) as conn:
            return conn.execute(text("""
                SELECT 1 FROM runtime.context_archives
                WHERE tenant_id=:tenant AND principal_id=:principal AND branch_id=:branch
                  AND conversation_id=:conversation AND runtime_thread_id=:thread AND archive_id=:archive
            """), self._key(scope, archive_id)).first() is not None

    def write_archive(self, record: ContextArchiveRecord) -> None:
        with self._db.tenant_transaction(self._ctx) as conn:
            conn.execute(text("""
                INSERT INTO runtime.context_archives
                    (tenant_id, principal_id, branch_id, conversation_id, runtime_thread_id,
                     archive_id, checkpoint_ref, parent_id, source_message_ids, created_at)
                VALUES (:tenant, :principal, :branch, :conversation, :thread, :archive,
                        :checkpoint, :parent, :messages, :created)
                ON CONFLICT (tenant_id, principal_id, branch_id, archive_id) DO NOTHING
            """), {
                **self._key(record, record.archive_id),
                "checkpoint": record.checkpoint_ref,
                "parent": next(iter(record.parent_archive_ids), None),
                "messages": list(record.source_message_ids),
                "created": record.created_at,
            })
