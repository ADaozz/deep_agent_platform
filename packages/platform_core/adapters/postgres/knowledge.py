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
                SELECT f.file_id,f.filename,f.size_bytes,f.sha256 AS version_id,EXISTS(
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

    def missing(self, ctx, space, generation, limit=16):
        with self.db.tenant_transaction(ctx) as conn:
            return (
                conn.execute(
                    text(
                        """
            WITH visible AS (SELECT f.file_id,f.sha256,f.filename """
                        + _VISIBLE
                        + """)
            SELECT c.file_id,c.version_id,c.ordinal,c.body,c.location,f.filename
            FROM visible f JOIN knowledge.chunks c ON c.file_id=f.file_id AND c.version_id=f.sha256
            WHERE NOT EXISTS (SELECT FROM knowledge.search_index i
                WHERE i.file_id=c.file_id AND i.version_id=c.version_id
                  AND i.ordinal=c.ordinal AND i.generation=:generation)
            ORDER BY c.file_id,c.ordinal LIMIT :limit
            """
                    ),
                    {"owner": ctx.principal_id, "space": space, "generation": generation, "limit": limit},
                )
                .mappings()
                .all()
            )

    def project(self, ctx, generation, rows):
        with self.db.tenant_transaction(ctx) as conn:
            conn.execute(
                text("""
            INSERT INTO knowledge.search_index
            SELECT tenant_id,principal_id,file_id,version_id,ordinal,:generation,
                   CAST(:vector AS vector),CAST(:tf AS jsonb),:length
            FROM knowledge.chunks WHERE file_id=:file AND version_id=:version AND ordinal=:ordinal
            ON CONFLICT DO NOTHING
            """),
                [
                    {
                        "generation": generation,
                        "file": row.file_id,
                        "version": row.version_id,
                        "ordinal": row.ordinal,
                        "vector": json.dumps(vector),
                        "tf": json.dumps(tf),
                        "length": sum(tf.values()),
                    }
                    for row, vector, tf in rows
                ],
            )

    def hybrid(self, ctx, space, generation, embedding, tokens):
        # Both candidate sets and the BM25 corpus statistics use the same authorized snapshot.
        statement = text(
            """
        WITH visible AS (SELECT f.file_id,f.filename,f.sha256 """
            + _VISIBLE
            + """),
        corpus AS MATERIALIZED (
            SELECT i.file_id,i.version_id,i.ordinal,i.length,i.frequencies,
                   i.embedding <=> CAST(:vector AS vector) AS distance
            FROM visible f JOIN knowledge.search_index i ON i.file_id=f.file_id
                AND i.version_id=f.sha256 WHERE i.generation=:generation
        ), stats AS (SELECT count(*) AS n,avg(length) AS avgdl FROM corpus),
        postings AS (
            SELECT file_id,version_id,ordinal,length,term,(frequencies->>term)::float AS tf,
                   count(*) OVER (PARTITION BY term) AS df
            FROM corpus CROSS JOIN unnest(CAST(:tokens AS text[])) AS term
            WHERE frequencies ? term
        ), lexical AS (
            SELECT file_id,version_id,ordinal,
              sum(ln(1+(n-df+0.5)/(df+0.5))*tf*2.2/(tf+1.2*(0.25+0.75*length/avgdl))) AS score
            FROM postings CROSS JOIN stats GROUP BY file_id,version_id,ordinal
            ORDER BY score DESC,file_id,ordinal LIMIT 60
        ), top_hits AS (
            (SELECT file_id,version_id,ordinal,0 AS channel,-distance AS score
                FROM corpus ORDER BY distance,file_id,ordinal LIMIT 60)
            UNION ALL SELECT file_id,version_id,ordinal,1,score FROM lexical
        )
        SELECT t.channel,f.filename,c.file_id,c.version_id,c.location,c.body AS text,
               concat(c.file_id,'/',c.version_id,'/',c.ordinal) AS source_id
        FROM top_hits t JOIN knowledge.chunks c USING(file_id,version_id,ordinal)
        JOIN visible f USING(file_id)
        ORDER BY t.channel,t.score DESC,c.file_id,c.ordinal
        """
        )
        with self.db.tenant_transaction(ctx) as conn:
            channels = ([], [])
            for row in conn.execute(
                statement,
                {
                    "owner": ctx.principal_id,
                    "space": space,
                    "generation": generation,
                    "vector": json.dumps(embedding),
                    "tokens": sorted(tokens),
                },
            ).mappings():
                hit = dict(row)
                channels[hit.pop("channel")].append(hit)
            return channels
