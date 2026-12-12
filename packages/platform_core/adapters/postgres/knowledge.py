"""Only live, owner-visible Library versions participate in retrieval."""

import json
import uuid

from sqlalchemy import text

from packages.platform_core.domain.identity import ResourceNotFoundError

_VISIBLE = """
FROM artifact.files f JOIN identity.workspaces w USING (workspace_id,tenant_id)
WHERE f.status='ready' AND f.owner_principal_id=:owner
AND ((:space='base' AND f.source='upload') OR EXISTS
    (SELECT FROM knowledge.members m WHERE m.space_id=:space AND m.file_id=f.file_id))
"""


class KnowledgeIndex:
    def __init__(self, db):
        self.db = db

    def spaces(self, ctx):
        with self.db.tenant_transaction(ctx) as conn:
            return [
                dict(r)
                for r in conn.execute(
                    text("SELECT space_id,name FROM knowledge.spaces ORDER BY name,space_id")
                ).mappings()
            ]

    def create(self, ctx, name):
        row = {"space_id": uuid.uuid4().hex, "name": name}
        with self.db.tenant_transaction(ctx) as conn:
            conn.execute(
                text("INSERT INTO knowledge.spaces VALUES (:tenant,:owner,:space_id,:name)"),
                dict(row, tenant=ctx.tenant_id, owner=ctx.principal_id),
            )
        return row

    def require_space(self, ctx, space):
        with self.db.tenant_transaction(ctx) as conn:
            if not conn.scalar(text("SELECT 1 FROM knowledge.spaces WHERE space_id=:id"), {"id": space}):
                raise ResourceNotFoundError("Knowledge space not found")

    def include(self, ctx, space, file_id):
        self.require_space(ctx, space)
        with self.db.tenant_transaction(ctx) as conn:
            conn.execute(
                text("""
                INSERT INTO knowledge.members VALUES (:tenant,:owner,:space,:file)
                ON CONFLICT DO NOTHING
            """),
                {"tenant": ctx.tenant_id, "owner": ctx.principal_id, "space": space, "file": file_id},
            )

    def documents(self, ctx, space):
        if space != "base":
            self.require_space(ctx, space)
        with self.db.tenant_transaction(ctx) as conn:
            return [
                dict(r)
                for r in conn.execute(
                    text(
                        """
                SELECT f.file_id,f.filename,f.size_bytes,EXISTS(
                    SELECT FROM knowledge.chunks c WHERE c.file_id=f.file_id AND c.version_id=f.sha256
                ) AS indexed
            """
                        + _VISIBLE
                        + " ORDER BY f.created_at DESC"
                    ),
                    {"owner": ctx.principal_id, "space": space},
                ).mappings()
            ]

    def store(self, ctx, file, chunks):
        with self.db.tenant_transaction(ctx) as conn:
            if not conn.scalar(
                text("""
                SELECT 1 FROM artifact.files WHERE file_id=:file AND status='ready'
                AND owner_principal_id=:owner AND sha256=:version FOR SHARE
            """),
                {"file": file.file_id, "owner": ctx.principal_id, "version": file.sha256},
            ):
                return
            conn.execute(
                text("""
                INSERT INTO knowledge.chunks VALUES
                (:tenant,:owner,:file,:version,:n,:location,:body,CAST(:vector AS vector))
                ON CONFLICT DO NOTHING
            """),
                [
                    {
                        "tenant": ctx.tenant_id,
                        "owner": ctx.principal_id,
                        "file": file.file_id,
                        "version": file.sha256,
                        "n": n,
                        "location": loc,
                        "body": body,
                        "vector": json.dumps(vec),
                    }
                    for n, (loc, body, vec) in enumerate(chunks)
                ],
            )

    def nearest(self, ctx, space, vector):
        with self.db.tenant_transaction(ctx) as conn:
            return [
                dict(r)
                for r in conn.execute(
                    text(
                        """
                WITH visible AS (SELECT f.file_id,f.filename,f.sha256 """
                        + _VISIBLE
                        + """)
                SELECT f.filename,c.file_id,c.version_id,c.location,c.body AS text,
                    concat(c.file_id,'/',c.version_id,'/',c.ordinal) AS source_id
                FROM visible f JOIN knowledge.chunks c ON c.file_id=f.file_id AND c.version_id=f.sha256
                ORDER BY c.embedding <=> CAST(:vector AS vector),source_id LIMIT 60
            """
                    ),
                    {"space": space, "owner": ctx.principal_id, "vector": json.dumps(vector)},
                ).mappings()
            ]

    def remove(self, ctx, space: str, file_id: str) -> None:
        self.require_space(ctx, space)
        with self.db.tenant_transaction(ctx) as conn:
            conn.execute(
                text("DELETE FROM knowledge.members WHERE space_id=:space AND file_id=:file"),
                {"space": space, "file": file_id},
            )
