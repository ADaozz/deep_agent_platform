"""Tenant-scoped PostgreSQL persistence for files."""

from __future__ import annotations

from typing import Any

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.conversations import StoredFile
from packages.platform_core.domain.tenancy import TenantContext

_VISIBLE = "status = 'ready' AND workspace_id IN (SELECT workspace_id FROM identity.workspaces)"


class PostgresFileRepository(PostgresRepository):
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
        limit: int = 100,
    ) -> list[StoredFile]:
        clauses = [_VISIBLE]
        params: dict[str, Any] = {"lim": limit}
        if workspace_id is not None:
            clauses.append("workspace_id = :wid")
            params["wid"] = workspace_id
        if query:
            clauses.append("filename ILIKE :q")
            params["q"] = f"%{query.strip()}%"
        where_sql = " AND ".join(clauses)
        rows = self._db.rows(ctx, f"""
            SELECT * FROM artifact.files WHERE {where_sql}
            ORDER BY created_at DESC, file_id LIMIT :lim
        """, **params)
        return [record(StoredFile, row) for row in rows]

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
