"""Only live, owner-visible Library versions participate in retrieval."""

import json
import uuid
from collections.abc import Sequence
from itertools import batched

from sqlalchemy import text

from packages.platform_core.domain.identity import ResourceConflictError, ResourceNotFoundError

_VISIBLE = """
WITH visible AS (
SELECT f.tenant_id, f.owner_principal_id, f.file_id, f.filename, f.sha256, f.size_bytes, f.created_at
FROM artifact.files f
LEFT JOIN identity.workspaces w ON w.workspace_id = f.workspace_id AND w.tenant_id = f.tenant_id
WHERE f.status='ready'
AND (
    (:include_base AND f.owner_principal_id=:owner AND f.source='upload' AND w.workspace_id IS NOT NULL)
    OR EXISTS (
        SELECT 1 FROM knowledge.members m
        JOIN knowledge.spaces s
          ON s.tenant_id = m.tenant_id
         AND s.principal_id = m.principal_id
         AND s.space_id = m.space_id
        WHERE m.space_id = ANY(CAST(:space_ids AS text[]))
          AND m.file_id = f.file_id
          AND (
              (s.principal_id = :owner AND w.workspace_id IS NOT NULL)
              OR s.visibility IN ('tenant', 'project')
              OR EXISTS (
                  SELECT 1 FROM governance.resource_links rl
                  JOIN identity.project_members pm
                    ON pm.tenant_id = rl.tenant_id
                   AND pm.project_id = rl.target_project_id
                  WHERE rl.tenant_id = s.tenant_id
                    AND rl.resource_type = 'knowledge_space'
                    AND rl.resource_id = s.space_id
                    AND rl.revoked_at IS NULL
                    AND rl.granted_actions && ARRAY['read', 'use']::text[]
                    AND pm.principal_id = :owner
              )
          )
    )
))
"""

# Index rows always belong to the uploader. Shared readers have a different principal.
_CHUNKS = """
FROM visible f JOIN knowledge.chunks c ON c.tenant_id=f.tenant_id AND c.principal_id=f.owner_principal_id
    AND c.file_id=f.file_id AND c.version_id=f.sha256
"""
_HIT = """
SELECT f.filename,c.file_id,c.version_id,c.location,c.body AS text,
       concat(c.file_id,'/',c.version_id,'/',c.ordinal) AS source_id
"""


def _scope_params(space: str | Sequence[str]) -> tuple[bool, list[str]]:
    raw = [space] if isinstance(space, str) else list(space)
    ordered = list(dict.fromkeys(str(item) for item in raw if item))
    include_base = "base" in ordered
    space_ids = [item for item in ordered if item != "base"]
    return include_base, space_ids


def _like_pattern(value: str) -> str:
    escaped = value.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


class KnowledgeIndex:
    def __init__(self, db):
        self.db = db

    def _visible(self, ctx, space, sql, **params):
        include_base, ids = _scope_params(space)
        return self.db.rows(
            ctx, _VISIBLE + sql, reuse_plan=True,
            owner=ctx.principal_id, include_base=include_base, space_ids=ids, **params,
        )

    def spaces(self, ctx, *, project_id: str | None = None):
        scope = """
            WHERE project_id=:pid OR space_id IN (
                SELECT resource_id FROM governance.resource_links
                WHERE resource_type='knowledge_space' AND target_project_id=:pid AND revoked_at IS NULL
                  AND granted_actions && ARRAY['discover','read','use']::text[]
            )
        """ if project_id else ""
        rows = self.db.rows(ctx, f"""
            SELECT space_id, name, visibility, project_id, principal_id AS owner_principal_id
            FROM knowledge.spaces {scope} ORDER BY visibility DESC, name, space_id
        """, pid=project_id, reuse_plan=True)
        return [dict(row) for row in rows]

    def create(self, ctx, name, *, visibility: str = "personal", project_id: str | None = None, space_id: str | None = None):
        clean_pid = project_id.strip() if visibility == "project" else None
        row = {
            "space_id": space_id or uuid.uuid4().hex,
            "name": name,
            "visibility": visibility,
            "project_id": clean_pid,
            "owner_principal_id": ctx.principal_id,
        }
        inserted = self.db.execute(ctx, """
            INSERT INTO knowledge.spaces(tenant_id, principal_id, space_id, name, visibility, project_id)
            VALUES (:tenant, :owner_principal_id, :space_id, :name, :visibility, :project_id)
            ON CONFLICT (tenant_id, principal_id, space_id) DO NOTHING
        """, tenant=ctx.tenant_id, **row)
        if inserted == 0:
            current = self.require_space(ctx, row["space_id"])
            if (current["principal_id"] != ctx.principal_id or current["visibility"] != visibility
                    or current["project_id"] != clean_pid or current["name"] != name):
                raise ResourceConflictError("知识库已变更，请重新查看。")
        return row

    def visible_spaces(self, ctx, ids):
        if not ids:
            return {}
        rows = self.db.rows(ctx, """
            SELECT space_id,name,principal_id,visibility,project_id FROM knowledge.spaces
            WHERE space_id = ANY(CAST(:ids AS text[]))
        """, ids=list(ids), reuse_plan=True)
        return {row["space_id"]: row for row in rows}

    def require_space(self, ctx, space):
        row = self.visible_spaces(ctx, [space]).get(space)
        if row is None:
            raise ResourceNotFoundError("Knowledge space not found")
        return row

    def bind_project_space(self, ctx, project_id: str, space_id: str) -> dict[str, str]:
        with self.db.tenant_transaction(ctx) as conn:
            space_row = conn.execute(
                text("SELECT principal_id, name, visibility FROM knowledge.spaces WHERE space_id = :id"),
                {"id": space_id},
            ).mappings().first()
            if not space_row:
                raise ResourceNotFoundError("Knowledge space not found")
            conn.execute(
                text("""
                INSERT INTO knowledge.project_spaces(tenant_id, principal_id, project_id, space_id)
                VALUES (:tenant, :owner, :project_id, :space_id)
                ON CONFLICT DO NOTHING
                """),
                {
                    "tenant": ctx.tenant_id,
                    "owner": space_row["principal_id"],
                    "project_id": project_id,
                    "space_id": space_id,
                },
            )
        return {
            "project_id": project_id,
            "space_id": space_id,
            "name": str(space_row["name"] or ""),
            "visibility": str(space_row["visibility"] or "personal"),
        }

    def unbind_project_space(self, ctx, project_id: str, space_id: str) -> None:
        self.db.execute(ctx, """
            DELETE FROM knowledge.project_spaces WHERE project_id=:project AND space_id=:space
        """, project=project_id, space=space_id)

    def project_spaces(self, ctx, project_id: str) -> list[dict[str, str]]:
        rows = self.db.rows(ctx, """
            SELECT DISTINCT s.space_id, s.name, s.visibility, s.project_id
            FROM knowledge.spaces s
            WHERE (s.visibility = 'project' AND s.project_id = :project_id)
               OR EXISTS (
                   SELECT 1 FROM knowledge.project_spaces ps
                   WHERE ps.tenant_id = s.tenant_id
                     AND ps.principal_id = s.principal_id
                     AND ps.space_id = s.space_id
                     AND ps.project_id = :project_id
               )
               OR EXISTS (
                   SELECT 1 FROM governance.resource_links rl
                   WHERE rl.tenant_id = s.tenant_id
                     AND rl.resource_type = 'knowledge_space'
                     AND rl.resource_id = s.space_id
                     AND rl.target_project_id = :project_id
                     AND rl.revoked_at IS NULL
                     AND (rl.granted_actions && ARRAY['read', 'use']::TEXT[])
               )
            ORDER BY s.visibility DESC, s.name, s.space_id
        """, project_id=project_id, reuse_plan=True)
        return [dict(row) for row in rows]

    def project_space_ids(self, ctx, project_id: str) -> tuple[str, ...]:
        return tuple(item["space_id"] for item in self.project_spaces(ctx, project_id))

    def file_chunks(self, ctx, file_id: str, version_id: str, *, limit: int = 400) -> list[dict[str, object]]:
        rows = self.db.rows(ctx, """
            SELECT ordinal, location, body AS text FROM knowledge.chunks
            WHERE file_id=:file AND version_id=:version ORDER BY ordinal LIMIT :lim
        """, file=file_id, version=version_id, lim=limit, reuse_plan=True)
        return [dict(row) for row in rows]

    def include(self, ctx, space, file_id):
        self.db.execute(ctx, """
            INSERT INTO knowledge.members (tenant_id, principal_id, space_id, file_id)
            SELECT tenant_id, principal_id, space_id, :file FROM knowledge.spaces
            WHERE space_id = :space ON CONFLICT DO NOTHING
        """, space=space, file=file_id)

    def documents(self, ctx, space):
        _, ids = _scope_params(space)
        if len(self.visible_spaces(ctx, ids)) != len(ids):
            raise ResourceNotFoundError("Knowledge space not found")
        rows = self._visible(ctx, space, """
            SELECT f.file_id,f.filename,f.size_bytes,f.sha256 AS version_id,
                CASE WHEN i.state='parsing' AND i.updated_at < now()-interval '10 minutes'
                    THEN 'interrupted' ELSE coalesce(i.state, 'pending') END AS state,
                coalesce(i.chunks, 0) AS chunks,
                EXISTS (SELECT FROM knowledge.chunks c WHERE c.tenant_id=f.tenant_id
                    AND c.principal_id=f.owner_principal_id AND c.file_id=f.file_id AND c.version_id=f.sha256) AS indexed
            FROM visible f LEFT JOIN knowledge.ingestion i ON i.tenant_id=f.tenant_id
                AND i.principal_id=f.owner_principal_id AND i.file_id=f.file_id AND i.version_id=f.sha256
            ORDER BY f.created_at DESC, f.file_id
        """)
        return [dict(row) for row in rows]

    def progress(self, ctx, file, state, chunks):
        self.db.execute(ctx, """
            INSERT INTO knowledge.ingestion(tenant_id,principal_id,file_id,version_id,state,chunks)
            VALUES(:tenant,:owner,:file,:version,:state,:chunks)
            ON CONFLICT(tenant_id,principal_id,file_id,version_id)
            DO UPDATE SET state=excluded.state,chunks=excluded.chunks,updated_at=now()
        """, tenant=ctx.tenant_id, owner=ctx.principal_id, file=file.file_id, version=file.sha256,
            state=state, chunks=chunks)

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
            if not conn.scalar(text("SELECT pg_try_advisory_xact_lock(hashtextextended(:f,0))"), {"f": file.file_id}):
                return False
            if conn.scalar(
                text("""
                SELECT 1 FROM knowledge.ingestion
                WHERE file_id=:f AND version_id=:v AND state='ready' LIMIT 1
                """),
                {"f": file.file_id, "v": file.sha256},
            ) or conn.scalar(
                text("SELECT 1 FROM knowledge.chunks WHERE file_id=:f AND version_id=:v LIMIT 1"),
                {"f": file.file_id, "v": file.sha256},
            ):
                return True
            self.progress(ctx, file, "parsing", 0)
            start = 0
            for batch in batched(chunks, 256):
                locations, bodies, vectors = zip(*batch, strict=True)
                conn.execute(text("""
                    INSERT INTO knowledge.chunks
                        (tenant_id,principal_id,file_id,version_id,ordinal,location,body,embedding)
                    SELECT :tenant,:owner,:file,:version,:start + n - 1,loc,body,CAST(vec AS vector)
                    FROM unnest(CAST(:loc AS text[]),CAST(:body AS text[]),CAST(:vec AS text[]))
                        WITH ORDINALITY AS parts(loc,body,vec,n)
                """), {
                    "tenant": ctx.tenant_id, "owner": ctx.principal_id, "file": file.file_id,
                    "version": file.sha256, "start": start, "loc": list(locations), "body": list(bodies),
                    "vec": [json.dumps(v, separators=(",", ":")) for v in vectors],
                })
                start += len(batch)
                if start % 1024 == 0:
                    self.progress(ctx, file, "parsing", start)
            conn.execute(
                text("""
                UPDATE knowledge.ingestion SET state='ready',chunks=:n,updated_at=now()
                WHERE file_id=:f AND version_id=:v
            """),
                {"n": start, "f": file.file_id, "v": file.sha256},
            )
            return True

    def nearest(self, ctx, space, vector):
        order = "ORDER BY c.embedding <=> CAST(:vector AS vector),source_id LIMIT 60"
        return [dict(r) for r in self._visible(ctx, space, _HIT + _CHUNKS + order, vector=json.dumps(vector))]

    def remove(self, ctx, space: str, file_id: str) -> bool:
        return self.db.execute(ctx, """
            DELETE FROM knowledge.members WHERE space_id=:space AND file_id=:file
        """, space=space, file=file_id) > 0

    def missing(self, ctx, space, generation, limit=16):
        return self._visible(ctx, space, f"""
            SELECT c.file_id,c.version_id,c.ordinal,c.body,c.location,f.filename
            {_CHUNKS}
            WHERE NOT EXISTS (SELECT FROM knowledge.search_index i
                WHERE i.tenant_id=c.tenant_id AND i.principal_id=c.principal_id
                  AND i.file_id=c.file_id AND i.version_id=c.version_id
                  AND i.ordinal=c.ordinal AND i.generation=:generation)
            ORDER BY c.file_id,c.ordinal LIMIT :limit
        """, generation=generation, limit=limit)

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
                        "length": max(1, sum(tf.values())),
                    }
                    for row, vector, tf in rows
                ],
            )

    def hybrid(self, ctx, space, generation, embedding, tokens):
        # Both candidate sets and the BM25 corpus statistics use the same authorized snapshot.
        rows = self._visible(ctx, space, """,
            corpus AS MATERIALIZED (
                SELECT i.file_id,i.version_id,i.ordinal,i.length,i.frequencies,
                       i.embedding <=> CAST(:vector AS vector) AS distance
                FROM visible f JOIN knowledge.search_index i ON i.tenant_id=f.tenant_id
                    AND i.principal_id=f.owner_principal_id AND i.file_id=f.file_id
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
        """, generation=generation, vector=json.dumps(embedding), tokens=sorted(tokens))
        channels = ([], [])
        for row in rows:
            hit = dict(row)
            channels[hit.pop("channel")].append(hit)
        return channels

    def passages(self, ctx, space, *, exact="", anchor=None):
        """Read literal matches or the five-chunk window around a previously returned hit."""
        if anchor:
            file, version, ordinal = anchor.split("/")
            predicate = "c.file_id=:file AND c.version_id=:version AND c.ordinal BETWEEN :low AND :high"
            params = {"file": file, "version": version, "low": int(ordinal) - 2, "high": int(ordinal) + 2}
        else:
            predicate = "lower(c.body) LIKE :pattern ESCAPE '\\'"
            params = {"pattern": _like_pattern(exact)}
        sql = _HIT + _CHUNKS + f"WHERE {predicate} ORDER BY c.file_id,c.ordinal LIMIT 6"
        return [dict(r) for r in self._visible(ctx, space, sql, **params)]

    def reserve_search(self, ctx, run_id, space=None):
        return self.db.scalar(ctx, """
            UPDATE runtime.runs SET knowledge_calls=knowledge_calls+1
            WHERE run_id=:run AND knowledge_space_id IS NOT DISTINCT FROM :space
              AND status='RUNNING' AND knowledge_calls<6
            RETURNING 6-knowledge_calls
        """, run=run_id, space=space)

    def remaining_searches(self, ctx, run_id) -> int:
        return self.db.scalar(ctx, """
            SELECT GREATEST(0, 6 - knowledge_calls) FROM runtime.runs WHERE run_id=:run
        """, run=run_id) or 0

    def track(self, ctx, run_id, hits):
        with self.db.tenant_transaction(ctx) as conn:
            ids = conn.scalar(
                text("""
                SELECT knowledge_sources FROM runtime.runs WHERE run_id=:run AND status='RUNNING' FOR UPDATE
            """),
                {"run": run_id},
            )
            if ids is None:
                raise ResourceNotFoundError("Inactive run")
            for hit in hits:
                if hit["source_id"] not in ids:
                    ids.append(hit["source_id"])
            conn.execute(
                text("""
                UPDATE runtime.runs SET knowledge_sources=CAST(:ids AS jsonb) WHERE run_id=:run
            """),
                {"run": run_id, "ids": json.dumps(ids)},
            )

    def sources(self, ctx, run_id, *, allowed_spaces: Sequence[str] | None = None):
        """Intersect the pinned scope with current grants. Keep original keys after a revocation."""
        run = self.db.row(ctx, """
            SELECT knowledge_space_id, knowledge_sources FROM runtime.runs WHERE run_id=:run
        """, run=run_id)
        if not run or not run["knowledge_sources"]:
            return []
        pinned = run["knowledge_space_id"]
        if pinned is not None:
            if allowed_spaces is not None and pinned not in allowed_spaces:
                return []
            allowed_spaces = (pinned,)
        elif allowed_spaces is None:
            allowed_spaces = ("base",)
        if not allowed_spaces:
            return []
        rows = self._visible(ctx, allowed_spaces, f"""
            SELECT concat('K',s.n) AS key,s.id AS source_id,c.file_id,c.version_id,
                   f.filename,c.location,c.body AS text
            {_CHUNKS}
            JOIN unnest(CAST(:sources AS text[])) WITH ORDINALITY AS s(id,n)
              ON c.file_id=split_part(s.id,'/',1) AND c.version_id=split_part(s.id,'/',2)
              AND c.ordinal=split_part(s.id,'/',3)::int
            ORDER BY s.n
        """, sources=run["knowledge_sources"])
        return [dict(r) for r in rows]

    def unembedded_candidates(self, ctx, space, terms, *, limit: int = 8):
        """Rank actual terms, avoiding hash collisions before semantic backfill completes."""
        def priority(word):
            ascii_code = word.isascii() and any(ch.isdigit() for ch in word)
            return (0 if ascii_code else 1 if word.isascii() else 2, -len(word), word)

        words = sorted(set(terms), key=priority)[:64]
        if not words:
            return []
        rows = self._visible(ctx, space, f""",
            docs AS MATERIALIZED (SELECT c.file_id,c.ordinal,lower(c.body) AS body {_CHUNKS}),
            matches AS (
              SELECT file_id,ordinal,term,count(*) OVER (PARTITION BY term) AS df
              FROM docs CROSS JOIN unnest(CAST(:words AS text[])) AS term
              WHERE strpos(body,term)>0
            ), ranked AS (
              SELECT file_id,ordinal,sum(ln(1+(SELECT count(*) FROM docs)::float/df)) AS score
              FROM matches GROUP BY file_id,ordinal ORDER BY score DESC,file_id,ordinal LIMIT :limit
            )
            {_HIT} {_CHUNKS}
            JOIN ranked r ON r.file_id=c.file_id AND r.ordinal=c.ordinal
            ORDER BY r.score DESC,c.file_id,c.ordinal
        """, words=words, limit=limit)
        return [dict(r) for r in rows]
