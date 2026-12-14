"""Only live, owner-visible Library versions participate in retrieval."""

import json
import uuid
from collections.abc import Sequence
from itertools import batched

from sqlalchemy import text

from packages.platform_core.domain.identity import ResourceNotFoundError

_VISIBLE = """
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
          AND ((s.principal_id = :owner AND w.workspace_id IS NOT NULL) OR s.visibility IN ('tenant', 'project'))
    )
)
"""


def _scope_params(space: str | Sequence[str]) -> tuple[bool, list[str]]:
    raw = [space] if isinstance(space, str) else list(space)
    ordered = list(dict.fromkeys(str(item) for item in raw if item))
    include_base = "base" in ordered
    space_ids = [item for item in ordered if item != "base"]
    return include_base, space_ids


class KnowledgeIndex:
    def __init__(self, db):
        self.db = db

    def spaces(self, ctx, *, project_id: str | None = None):
        with self.db.tenant_transaction(ctx) as conn:
            if project_id:
                rows = conn.execute(
                    text(
                        "SELECT space_id, name, visibility, project_id, principal_id AS owner_principal_id "
                        "FROM knowledge.spaces "
                        "WHERE project_id = :pid "
                        "   OR space_id IN ("
                        "       SELECT resource_id FROM governance.resource_links "
                        "       WHERE resource_type = 'knowledge_space' AND target_project_id = :pid "
                        "         AND revoked_at IS NULL AND (granted_actions && ARRAY['discover','read','use']::TEXT[])"
                        "   ) "
                        "ORDER BY visibility DESC, name, space_id"
                    ),
                    {"pid": project_id},
                ).mappings()
            else:
                rows = conn.execute(
                    text(
                        "SELECT space_id, name, visibility, project_id, principal_id AS owner_principal_id "
                        "FROM knowledge.spaces ORDER BY visibility DESC, name, space_id"
                    )
                ).mappings()
            return [dict(r) for r in rows]

    def create(self, ctx, name, *, visibility: str = "personal", project_id: str | None = None):
        vis = visibility.strip().lower()
        if vis not in {"personal", "project", "tenant"}:
            raise ValueError("visibility must be 'personal', 'project', or 'tenant'")
        if vis == "project" and (not project_id or not project_id.strip()):
            raise ValueError("Project knowledge space requires project_id")
        clean_pid = project_id.strip() if vis == "project" and project_id else None
        row = {
            "space_id": uuid.uuid4().hex,
            "name": name,
            "visibility": vis,
            "project_id": clean_pid,
            "owner_principal_id": ctx.principal_id,
        }
        with self.db.tenant_transaction(ctx) as conn:
            conn.execute(
                text(
                    "INSERT INTO knowledge.spaces(tenant_id, principal_id, space_id, name, visibility, project_id) "
                    "VALUES (:tenant, :owner, :space_id, :name, :visibility, :project_id)"
                ),
                dict(row, tenant=ctx.tenant_id, owner=ctx.principal_id),
            )
        return row

    def require_space(self, ctx, space):
        with self.db.tenant_transaction(ctx) as conn:
            if not conn.scalar(text("SELECT 1 FROM knowledge.spaces WHERE space_id=:id"), {"id": space}):
                raise ResourceNotFoundError("Knowledge space not found")

    def space_name(self, ctx, space: str) -> str | None:
        if space == "base":
            return "个人文件库（Base）"
        with self.db.tenant_transaction(ctx) as conn:
            return conn.scalar(text("SELECT name FROM knowledge.spaces WHERE space_id=:id"), {"id": space})

    def bind_project_space(self, ctx, project_id: str, space_id: str) -> dict[str, str]:
        self.require_space(ctx, space_id)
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
        with self.db.tenant_transaction(ctx) as conn:
            conn.execute(
                text("""
                DELETE FROM knowledge.project_spaces
                WHERE project_id = :project_id AND space_id = :space_id
                """),
                {"project_id": project_id, "space_id": space_id},
            )

    def project_spaces(self, ctx, project_id: str) -> list[dict[str, str]]:
        with self.db.tenant_transaction(ctx) as conn:
            return [
                dict(r)
                for r in conn.execute(
                    text("""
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
                    """),
                    {"project_id": project_id},
                ).mappings()
            ]

    def project_space_ids(self, ctx, project_id: str) -> tuple[str, ...]:
        return tuple(item["space_id"] for item in self.project_spaces(ctx, project_id))

    def file_chunks(self, ctx, file_id: str, version_id: str, *, limit: int = 400) -> list[dict[str, object]]:
        with self.db.tenant_transaction(ctx) as conn:
            return [
                dict(r)
                for r in conn.execute(
                    text("""
                        SELECT ordinal, location, body AS text
                        FROM knowledge.chunks
                        WHERE file_id = :file_id AND version_id = :version_id
                        ORDER BY ordinal ASC
                        LIMIT :lim
                    """),
                    {"file_id": file_id, "version_id": version_id, "lim": limit},
                ).mappings()
            ]

    def include(self, ctx, space, file_id):
        self.require_space(ctx, space)
        with self.db.tenant_transaction(ctx) as conn:
            space_row = conn.execute(
                text("SELECT principal_id, visibility FROM knowledge.spaces WHERE space_id = :id"),
                {"id": space},
            ).mappings().first()
            if not space_row:
                raise ResourceNotFoundError("Knowledge space not found")
            if space_row["principal_id"] != ctx.principal_id and ctx.role.value != "org_admin":
                from packages.platform_core.domain.identity import AuthorizationError

                raise AuthorizationError("Only space owner or organization admin can modify shared knowledge spaces")
            conn.execute(
                text("""
                INSERT INTO knowledge.members VALUES (:tenant,:owner,:space,:file)
                ON CONFLICT DO NOTHING
            """),
                {"tenant": ctx.tenant_id, "owner": space_row["principal_id"], "space": space, "file": file_id},
            )

    def documents(self, ctx, space):
        include_base, space_ids = _scope_params(space)
        for sid in space_ids:
            self.require_space(ctx, sid)
        with self.db.tenant_transaction(ctx) as conn:
            return [
                dict(r)
                for r in conn.execute(
                    text(
                        """
                SELECT f.file_id,f.filename,f.size_bytes,f.sha256 AS version_id,
                    COALESCE((SELECT CASE WHEN i.state='parsing' AND i.updated_at < now()-interval '10 minutes' THEN 'interrupted' ELSE i.state END FROM knowledge.ingestion i
                              WHERE i.file_id=f.file_id AND i.version_id=f.sha256 ORDER BY i.updated_at DESC LIMIT 1),'pending') AS state,
                    COALESCE((SELECT i.chunks FROM knowledge.ingestion i
                              WHERE i.file_id=f.file_id AND i.version_id=f.sha256 ORDER BY i.updated_at DESC LIMIT 1),0) AS chunks,
                    EXISTS(
                    SELECT FROM knowledge.chunks c WHERE c.file_id=f.file_id AND c.version_id=f.sha256
                ) AS indexed
            """
                        + _VISIBLE
                        + " ORDER BY f.created_at DESC"
                    ),
                    {"owner": ctx.principal_id, "include_base": include_base, "space_ids": space_ids},
                ).mappings()
            ]

    def progress(self, ctx, file, state, chunks):
        with self.db.tenant_transaction(ctx) as conn:
            conn.execute(
                text("""
                INSERT INTO knowledge.ingestion(tenant_id,principal_id,file_id,version_id,state,chunks)
                VALUES(:t,:p,:f,:v,:s,:n)
                ON CONFLICT(tenant_id,principal_id,file_id,version_id)
                DO UPDATE SET state=excluded.state,chunks=excluded.chunks,updated_at=now()
            """),
                {
                    "t": ctx.tenant_id,
                    "p": ctx.principal_id,
                    "f": file.file_id,
                    "v": file.sha256,
                    "s": state,
                    "n": chunks,
                },
            )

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
                text("SELECT 1 FROM knowledge.chunks WHERE file_id=:f AND version_id=:v LIMIT 1"),
                {"f": file.file_id, "v": file.sha256},
            ):
                return True
            self.progress(ctx, file, "parsing", 0)
            start = 0
            for batch in batched(chunks, 256):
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
                        for n, (loc, body, vec) in enumerate(batch, start)
                    ],
                )

                start += len(batch)
                if start % 1024 == 0:
                    self.progress(ctx, file, "parsing", start)
            if not start:
                raise ValueError("No readable content")
            conn.execute(
                text("""
                UPDATE knowledge.ingestion SET state='ready',chunks=:n,updated_at=now()
                WHERE file_id=:f AND version_id=:v
            """),
                {"n": start, "f": file.file_id, "v": file.sha256},
            )
            return True

    def nearest(self, ctx, space, vector):
        include_base, space_ids = _scope_params(space)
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
                    {
                        "include_base": include_base,
                        "space_ids": space_ids,
                        "owner": ctx.principal_id,
                        "vector": json.dumps(vector),
                    },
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
        include_base, space_ids = _scope_params(space)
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
                    {
                        "owner": ctx.principal_id,
                        "include_base": include_base,
                        "space_ids": space_ids,
                        "generation": generation,
                        "limit": limit,
                    },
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
        include_base, space_ids = _scope_params(space)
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
                    "include_base": include_base,
                    "space_ids": space_ids,
                    "generation": generation,
                    "vector": json.dumps(embedding),
                    "tokens": sorted(tokens),
                },
            ).mappings():
                hit = dict(row)
                channels[hit.pop("channel")].append(hit)
            return channels

    def passages(self, ctx, space, *, exact="", anchor=None):
        """Use literal substring matching or read the version surrounding a previously returned hit."""
        include_base, space_ids = _scope_params(space)
        where = (
            "c.file_id=:file AND c.version_id=:version AND abs(c.ordinal-:n)<=2"
            if anchor
            else "strpos(lower(c.body),lower(:q))>0"
        )
        params = {
            "owner": ctx.principal_id,
            "include_base": include_base,
            "space_ids": space_ids,
            "q": exact,
        }
        if anchor:
            file, version, ordinal = anchor.split("/")
            params.update(file=file, version=version, n=int(ordinal))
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
                WHERE """
                        + where
                        + " ORDER BY c.file_id,c.ordinal LIMIT 6"
                    ),
                    params,
                ).mappings()
            ]

    def reserve_search(self, ctx, run_id, space=None):
        with self.db.tenant_transaction(ctx) as conn:
            if space is None:
                return conn.scalar(
                    text("""
                    UPDATE runtime.runs SET knowledge_calls=knowledge_calls+1
                    WHERE run_id=:run AND knowledge_space_id IS NULL
                      AND status='RUNNING' AND knowledge_calls<6
                    RETURNING 6-knowledge_calls
                """),
                    {"run": run_id},
                )
            return conn.scalar(
                text("""
                UPDATE runtime.runs SET knowledge_calls=knowledge_calls+1
                WHERE run_id=:run AND knowledge_space_id=:space
                  AND status='RUNNING' AND knowledge_calls<6
                RETURNING 6-knowledge_calls
            """),
                {"run": run_id, "space": space},
            )

    def remaining_searches(self, ctx, run_id) -> int:
        with self.db.tenant_transaction(ctx) as conn:
            remaining = conn.scalar(
                text("SELECT GREATEST(0, 6 - knowledge_calls) FROM runtime.runs WHERE run_id=:run"),
                {"run": run_id},
            )
        return int(remaining) if remaining is not None else 0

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
        """Resolve opaque run-local keys against live ACLs, never snapshot text in the run."""
        include_base, space_ids = _scope_params(allowed_spaces if allowed_spaces is not None else ("base",))
        with self.db.tenant_transaction(ctx) as conn:
            return [
                dict(r)
                for r in conn.execute(
                    text("""
                SELECT concat('K',s.n) AS key,s.id AS source_id,c.file_id,c.version_id,
                       f.filename,c.location,c.body AS text
                FROM runtime.runs r
                CROSS JOIN LATERAL jsonb_array_elements_text(r.knowledge_sources)
                    WITH ORDINALITY AS s(id,n)
                JOIN knowledge.chunks c ON c.file_id=split_part(s.id,'/',1)
                  AND c.version_id=split_part(s.id,'/',2) AND c.ordinal=split_part(s.id,'/',3)::int
                JOIN artifact.files f ON f.file_id=c.file_id AND f.sha256=c.version_id AND f.status='ready'
                LEFT JOIN identity.workspaces w ON w.workspace_id=f.workspace_id AND w.tenant_id=f.tenant_id
                WHERE r.run_id=:run
                  AND (
                    (r.knowledge_space_id IS NOT NULL AND (
                      (r.knowledge_space_id='base' AND f.owner_principal_id=:owner AND f.source='upload' AND w.workspace_id IS NOT NULL)
                      OR EXISTS (
                        SELECT 1 FROM knowledge.members m
                        JOIN knowledge.spaces s
                          ON s.tenant_id = m.tenant_id
                         AND s.principal_id = m.principal_id
                         AND s.space_id = m.space_id
                        WHERE m.space_id = r.knowledge_space_id
                          AND m.file_id = c.file_id
                          AND ((s.principal_id = :owner AND w.workspace_id IS NOT NULL) OR s.visibility = 'tenant')
                      )
                    ))
                    OR (r.knowledge_space_id IS NULL AND (
                      (:include_base AND f.owner_principal_id=:owner AND f.source='upload' AND w.workspace_id IS NOT NULL)
                      OR EXISTS (
                        SELECT 1 FROM knowledge.members m
                        JOIN knowledge.spaces s
                          ON s.tenant_id = m.tenant_id
                         AND s.principal_id = m.principal_id
                         AND s.space_id = m.space_id
                        WHERE m.space_id = ANY(CAST(:space_ids AS text[]))
                          AND m.file_id = c.file_id
                          AND ((s.principal_id = :owner AND w.workspace_id IS NOT NULL) OR s.visibility = 'tenant')
                      )
                    ))
                  )
                ORDER BY s.n
            """),
                    {
                        "run": run_id,
                        "owner": ctx.principal_id,
                        "include_base": include_base,
                        "space_ids": space_ids,
                    },
                ).mappings()
            ]

    def unembedded_candidates(self, ctx, space, terms):
        """Rank actual terms, avoiding hash collisions before semantic backfill completes."""
        include_base, space_ids = _scope_params(space)
        with self.db.tenant_transaction(ctx) as conn:
            return [
                dict(r)
                for r in conn.execute(
                    text(
                        """
                WITH visible AS (SELECT f.file_id,f.filename,f.sha256 """
                        + _VISIBLE
                        + """),
                docs AS MATERIALIZED (
                  SELECT c.file_id,c.ordinal,lower(c.body) AS body
                  FROM visible f JOIN knowledge.chunks c ON c.file_id=f.file_id AND c.version_id=f.sha256
                ), matches AS (
                  SELECT file_id,ordinal,term,count(*) OVER (PARTITION BY term) AS df
                  FROM docs CROSS JOIN unnest(CAST(:words AS text[])) AS term
                  WHERE strpos(body,term)>0
                ), ranked AS (
                  SELECT file_id,ordinal,sum(ln(1+(SELECT count(*) FROM docs)::float/df)) AS score
                  FROM matches GROUP BY file_id,ordinal ORDER BY score DESC,file_id,ordinal LIMIT 12
                )
                SELECT f.filename,c.file_id,c.version_id,c.location,c.body AS text,
                       concat(c.file_id,'/',c.version_id,'/',c.ordinal) AS source_id
                FROM ranked r JOIN visible f USING(file_id)
                JOIN knowledge.chunks c ON c.file_id=f.file_id AND c.version_id=f.sha256 AND c.ordinal=r.ordinal
                ORDER BY r.score DESC,c.file_id,c.ordinal
            """
                    ),
                    {
                        "owner": ctx.principal_id,
                        "include_base": include_base,
                        "space_ids": space_ids,
                        "words": sorted(
                            dict.fromkeys(terms),
                            key=lambda w: (0 if (w.isascii() and any(ch.isdigit() for ch in w)) else (1 if w.isascii() else 2), -len(w)),
                        )[:64],
                    },
                ).mappings()
            ]
