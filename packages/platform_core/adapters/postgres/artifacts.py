"""Tenant-scoped PostgreSQL persistence for artifacts."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.conversations import (
    Artifact,
    ArtifactVersion,
)
from packages.platform_core.domain.tenancy import TenantContext


class PostgresArtifactRepository(PostgresRepository):
    def upsert_artifact_with_version(
        self,
        ctx: TenantContext,
        artifact: Artifact,
        version: ArtifactVersion,
    ) -> tuple[Artifact, ArtifactVersion]:
        with self._db.tenant_transaction(ctx) as conn:
            existing = conn.execute(
                text(
                    "SELECT artifact_id, latest_version FROM artifact.artifacts "
                    "WHERE branch_id = :bid AND relative_path = :rpath"
                ),
                {"bid": artifact.branch_id, "rpath": artifact.relative_path},
            ).mappings().first()

            if existing is None:
                arow = conn.execute(
                    text(
                        """
                        INSERT INTO artifact.artifacts (
                            artifact_id, tenant_id, workspace_id, conversation_id, branch_id,
                            run_id, owner_principal_id, filename, relative_path, content_type, latest_version
                        )
                        VALUES (:aid, :tid, :wid, :cid, :bid, :rid, :owner, :fname, :rpath, :ct, 1)
                        RETURNING artifact_id, tenant_id, workspace_id, conversation_id, branch_id,
                                  run_id, owner_principal_id, filename, relative_path, content_type,
                                  latest_version, created_at, updated_at
                        """
                    ),
                    {
                        "aid": artifact.artifact_id,
                        "tid": artifact.tenant_id,
                        "wid": artifact.workspace_id,
                        "cid": artifact.conversation_id,
                        "bid": artifact.branch_id,
                        "rid": artifact.run_id,
                        "owner": artifact.owner_principal_id,
                        "fname": artifact.filename,
                        "rpath": artifact.relative_path,
                        "ct": artifact.content_type,
                    },
                ).mappings().one()
                target_artifact_id = arow["artifact_id"]
                next_version = 1
            else:
                target_artifact_id = existing["artifact_id"]
                next_version = int(existing["latest_version"]) + 1
                arow = conn.execute(
                    text(
                        """
                        UPDATE artifact.artifacts
                        SET latest_version = :ver, run_id = :rid, content_type = :ct, updated_at = NOW()
                        WHERE artifact_id = :aid
                        RETURNING artifact_id, tenant_id, workspace_id, conversation_id, branch_id,
                                  run_id, owner_principal_id, filename, relative_path, content_type,
                                  latest_version, created_at, updated_at
                        """
                    ),
                    {
                        "aid": target_artifact_id,
                        "ver": next_version,
                        "rid": artifact.run_id,
                        "ct": artifact.content_type,
                    },
                ).mappings().one()

            vrow = conn.execute(
                text(
                    """
                    INSERT INTO artifact.artifact_versions (
                        version_id, artifact_id, tenant_id, version_number, file_id,
                        size_bytes, sha256, object_key, preview_object_key, preview_content_type
                    )
                    VALUES (:vid, :aid, :tid, :vnum, :fid, :sz, :sha, :okey, :pkey, :pct)
                    RETURNING version_id, artifact_id, tenant_id, version_number, file_id,
                              size_bytes, sha256, object_key, preview_object_key, preview_content_type, created_at
                    """
                ),
                {
                    "vid": version.version_id,
                    "aid": target_artifact_id,
                    "tid": version.tenant_id,
                    "vnum": next_version,
                    "fid": version.file_id,
                    "sz": version.size_bytes,
                    "sha": version.sha256,
                    "okey": version.object_key,
                    "pkey": version.preview_object_key,
                    "pct": version.preview_content_type,
                },
            ).mappings().one()
        return self._to_artifact(arow), self._to_version(vrow)

    def get_artifact(self, ctx: TenantContext, artifact_id: str) -> Artifact | None:
        row = self._db.row(ctx, """
            SELECT artifact_id, tenant_id, workspace_id, conversation_id, branch_id, run_id, owner_principal_id, filename, relative_path, content_type, latest_version, created_at, updated_at
            FROM artifact.artifacts
            WHERE artifact_id = :aid
        """,
            aid=artifact_id,
        )
        return self._to_artifact(row) if row else None

    def list_artifacts(
        self,
        ctx: TenantContext,
        *,
        conversation_id: str | None = None,
        branch_id: str | None = None,
    ) -> list[Artifact]:
        clauses = ["owner_principal_id = :principal"]
        params: dict[str, Any] = {"principal": ctx.principal_id}
        if conversation_id is not None:
            clauses.append("conversation_id = :cid")
            params["cid"] = conversation_id
        if branch_id is not None:
            clauses.append("branch_id = :bid")
            params["bid"] = branch_id
        where_sql = " AND ".join(clauses)
        rows = self._db.rows(ctx, f"""
            SELECT artifact_id, tenant_id, workspace_id, conversation_id, branch_id, run_id, owner_principal_id, filename, relative_path, content_type, latest_version, created_at, updated_at
            FROM artifact.artifacts WHERE {where_sql}
            ORDER BY updated_at DESC
        """,
            **params,
        )
        return [self._to_artifact(r) for r in rows]

    def list_versions(self, ctx: TenantContext, artifact_id: str) -> list[ArtifactVersion]:
        rows = self._db.rows(ctx, """
            SELECT version_id, artifact_id, tenant_id, version_number, file_id, size_bytes, sha256, object_key, preview_object_key, preview_content_type, created_at
            FROM artifact.artifact_versions
            WHERE artifact_id = :aid
            ORDER BY version_number DESC
        """,
            aid=artifact_id,
        )
        return [self._to_version(r) for r in rows]

    def get_latest_version(self, ctx: TenantContext, artifact_id: str) -> ArtifactVersion | None:
        versions = self.list_versions(ctx, artifact_id)
        return versions[0] if versions else None

    @staticmethod
    def _to_artifact(r: Any) -> Artifact:
        return record(Artifact, r)

    @staticmethod
    def _to_version(r: Any) -> ArtifactVersion:
        return record(ArtifactVersion, r)
