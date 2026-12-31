"""Tenant-scoped PostgreSQL persistence for files."""

from __future__ import annotations

from typing import Any

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.conversations import StoredFile
from packages.platform_core.domain.tenancy import TenantContext

_VISIBLE = "status = 'ready' AND workspace_id IN (SELECT workspace_id FROM identity.workspaces)"


class PostgresFileRepository(PostgresRepository):
    def artifact_conversation_id(self, ctx: TenantContext, file_id: str) -> str | None:
        # Resolve the origin before checking conversation access. A hidden conversation
        # must never be mistaken for a standalone workflow output.
        row = self._db.row(ctx, """
            SELECT a.conversation_id FROM artifact.artifact_versions v
            JOIN artifact.artifacts a ON a.artifact_id = v.artifact_id AND a.tenant_id = v.tenant_id
            WHERE v.file_id = :fid
        """, fid=file_id)
        return row.conversation_id if row else None

    def create_file(self, ctx: TenantContext, stored_file: StoredFile) -> StoredFile:
        row = self._db.required_row(ctx, """
            INSERT INTO artifact.files (
                file_id, tenant_id, workspace_id, owner_principal_id, filename,
                content_type, size_bytes, sha256, object_key, source, status
            )
            VALUES (:file_id, :tenant_id, :workspace_id, :owner_principal_id, :filename,
                    :content_type, :size_bytes, :sha256, :object_key, :source, :status)
            RETURNING *
        """, **vars(stored_file))
        return record(StoredFile, row)

    def get_file(self, ctx: TenantContext, file_id: str) -> StoredFile | None:
        row = self._db.row(ctx, "SELECT * FROM artifact.files WHERE file_id = :fid", fid=file_id)
        return record(StoredFile, row) if row else None

    def list_files(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        query: str | None = None,
        conversation_id: str | None = None,
        limit: int = 100,
    ) -> list[StoredFile]:
        # Task artifacts are scoped to their conversation/run and must not pollute Library listings.
        clauses = [_VISIBLE, "source <> 'artifact'"]
        params: dict[str, Any] = {"lim": limit}
        if workspace_id is not None:
            clauses.append("workspace_id = :wid")
            params["wid"] = workspace_id
        if query:
            clauses.append("filename ILIKE :q")
            params["q"] = f"%{query.strip()}%"
        if conversation_id:
            clauses.append(
                """
                EXISTS (
                    SELECT 1
                    FROM conversation.message_nodes mn
                    CROSS JOIN LATERAL jsonb_array_elements(mn.attachments) AS att
                    WHERE mn.conversation_id = :cid
                      AND att->>'file_id' = artifact.files.file_id
                )
                """
            )
            params["cid"] = conversation_id
        where_sql = " AND ".join(clauses)
        rows = self._db.rows(ctx, f"""
            SELECT * FROM artifact.files WHERE {where_sql}
            ORDER BY created_at DESC, file_id LIMIT :lim
        """, **params)
        return [record(StoredFile, row) for row in rows]

    def list_participated_file_ids(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
    ) -> set[str]:
        clauses = [_VISIBLE, "f.source <> 'artifact'"]
        params: dict[str, Any] = {"pid": ctx.principal_id}
        if workspace_id is not None:
            clauses.append("f.workspace_id = :wid")
            params["wid"] = workspace_id
        where_sql = " AND ".join(clauses)
        rows = self._db.rows(ctx, f"""
            SELECT DISTINCT f.file_id
            FROM artifact.files f
            WHERE {where_sql}
              AND EXISTS (
                  SELECT 1
                  FROM conversation.message_nodes mn
                  JOIN conversation.conversations c ON c.conversation_id = mn.conversation_id
                  CROSS JOIN LATERAL jsonb_array_elements(mn.attachments) AS att
                  WHERE att->>'file_id' = f.file_id
                    AND (
                        c.owner_principal_id = :pid
                        OR EXISTS (
                            SELECT 1
                            FROM collab.groups g
                            JOIN collab.group_members gm ON gm.group_id = g.group_id
                            WHERE g.conversation_id = c.conversation_id
                              AND gm.principal_id = :pid
                        )
                    )
              )
        """, **params)
        return {row.file_id for row in rows}

    def list_project_files(self, ctx: TenantContext, project_id: str) -> list[StoredFile]:
        rows = self._db.rows(ctx, f"""
            SELECT * FROM artifact.files WHERE project_id = :pid AND {_VISIBLE}
            ORDER BY created_at DESC, file_id
        """, pid=project_id)
        return [record(StoredFile, row) for row in rows]

    def list_project_file_ids(self, ctx: TenantContext, project_id: str, *, limit: int) -> list[str]:
        rows = self._db.rows(ctx, f"""
            SELECT file_id FROM artifact.files WHERE project_id = :pid AND {_VISIBLE}
            ORDER BY created_at DESC, file_id LIMIT :lim
        """, pid=project_id, lim=limit)
        return [row.file_id for row in rows]

    def change_project(
        self, ctx: TenantContext, file_id: str, previous: str | None, target: str | None,
    ) -> bool:
        return self._db.execute(ctx, f"""
            UPDATE artifact.files SET project_id = :target
            WHERE file_id = :fid AND project_id IS NOT DISTINCT FROM :previous AND {_VISIBLE}
        """, fid=file_id, previous=previous, target=target) == 1

    def mark_deleted(self, ctx: TenantContext, file_id: str) -> bool:
        return self._db.execute(ctx, "UPDATE artifact.files SET status = 'deleted' WHERE file_id = :fid", fid=file_id) == 1
