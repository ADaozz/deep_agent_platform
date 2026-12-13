"""PostgreSQL 17 RLS-backed repository for versioned Global/Project Memory and revocation lineage."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.identity import ResourceNotFoundError
from packages.platform_core.domain.memory import MemoryItem, MemoryKind, MemoryScope, MemoryStatus
from packages.platform_core.domain.tenancy import TenantContext


def _normalize_content(value: str) -> str:
    return " ".join(value.strip().split()).casefold()


def _to_memory_item(row: Any) -> MemoryItem:
    return MemoryItem(
        memory_id=row["memory_id"],
        tenant_id=row["tenant_id"],
        principal_id=row["principal_id"],
        scope=MemoryScope(row["scope"]),
        project_id=row["project_id"],
        kind=MemoryKind(row["kind"]),
        memory_key=row["memory_key"],
        content=row["content"],
        version=int(row["version"]),
        status=MemoryStatus(row["status"]),
        confidence=float(row["confidence"]),
        source_conversation_id=row["source_conversation_id"],
        source_branch_id=row["source_branch_id"],
        source_run_id=row["source_run_id"],
        source_archive_id=row["source_archive_id"],
        source_file_ids=tuple(row["source_file_ids"] or ()),
        supersedes_memory_id=row["supersedes_memory_id"],
        expires_at=row["expires_at"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


_SELECT_COLS = """
    memory_id, tenant_id, principal_id, scope, project_id, kind, memory_key, content,
    version, status, confidence, source_conversation_id, source_branch_id,
    source_run_id, source_archive_id, source_file_ids, supersedes_memory_id,
    expires_at, created_at, updated_at
"""


class PostgresMemoryRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    @staticmethod
    def _insert_lineage(
        conn: Any,
        ctx: TenantContext,
        memory_id: str,
        edges: Sequence[tuple[str, str]],
    ) -> None:
        for rtype, rid in edges:
            if not rid:
                continue
            conn.execute(
                text("""
                    INSERT INTO memory.lineage (tenant_id, principal_id, memory_id, resource_type, resource_id)
                    VALUES (:tid, :pid, :mid, :rtype, :rid)
                    ON CONFLICT DO NOTHING
                """),
                {"tid": ctx.tenant_id, "pid": ctx.principal_id, "mid": memory_id, "rtype": rtype, "rid": rid},
            )

    def upsert_memory(
        self,
        ctx: TenantContext,
        *,
        scope: MemoryScope,
        kind: MemoryKind,
        memory_key: str,
        content: str,
        project_id: str | None = None,
        confidence: float = 1.0,
        source_conversation_id: str | None = None,
        source_branch_id: str | None = None,
        source_run_id: str | None = None,
        source_archive_id: str | None = None,
        source_file_ids: Sequence[str] = (),
        expires_at: datetime | None = None,
        embedding: Sequence[float] | None = None,
    ) -> tuple[MemoryItem, str]:
        """Insert, deduplicate, or supersede an active memory key atomically under RLS."""
        clean_key = memory_key.strip()[:120]
        clean_content = content.strip()
        if not clean_key or not clean_content:
            raise ValueError("Memory key and content must be non-empty")
        if scope is MemoryScope.PROJECT and not project_id:
            raise ValueError("Project-scoped memory requires project_id")
        if scope is MemoryScope.GLOBAL:
            project_id = None

        file_ids = list(dict.fromkeys(str(fid) for fid in source_file_ids if fid))
        lineage_edges: list[tuple[str, str]] = []
        if source_conversation_id:
            lineage_edges.append(("conversation", source_conversation_id))
        if source_branch_id:
            lineage_edges.append(("branch", source_branch_id))
        if source_archive_id:
            lineage_edges.append(("archive", source_archive_id))
        if project_id:
            lineage_edges.append(("project", project_id))
        for fid in file_ids:
            lineage_edges.append(("file", fid))

        emb_literal = f"[{','.join(f'{float(x):.6f}' for x in embedding)}]" if embedding else None

        with self._db.tenant_transaction(ctx) as conn:
            # Expire stale active record for this key if past expires_at.
            conn.execute(
                text("""
                    UPDATE memory.items
                       SET status = 'expired', updated_at = NOW()
                     WHERE scope = :scope
                       AND COALESCE(project_id, '') = COALESCE(:project_id, '')
                       AND memory_key = :mkey
                       AND status = 'active'
                       AND expires_at IS NOT NULL
                       AND expires_at <= NOW()
                """),
                {"scope": scope.value, "project_id": project_id, "mkey": clean_key},
            )
            existing = conn.execute(
                text(
                    f"SELECT {_SELECT_COLS} FROM memory.items "
                    "WHERE scope = :scope AND COALESCE(project_id, '') = COALESCE(:project_id, '') "
                    "  AND memory_key = :mkey AND status = 'active' FOR UPDATE"
                ),
                {"scope": scope.value, "project_id": project_id, "mkey": clean_key},
            ).mappings().first()

            if existing is not None:
                same_body = _normalize_content(existing["content"]) == _normalize_content(clean_content)
                same_exp = existing["expires_at"] == expires_at
                same_kind = existing["kind"] == kind.value
                if same_body and same_exp and same_kind:
                    merged_files = list(dict.fromkeys([*(existing["source_file_ids"] or ()), *file_ids]))
                    row = conn.execute(
                        text(
                            "UPDATE memory.items "
                            "SET source_file_ids = :files, updated_at = NOW(), "
                            "    embedding = COALESCE(CAST(:emb AS vector), embedding) "
                            "WHERE memory_id = :mid "
                            f"RETURNING {_SELECT_COLS}"
                        ),
                        {"mid": existing["memory_id"], "files": merged_files, "emb": emb_literal},
                    ).mappings().one()
                    self._insert_lineage(conn, ctx, existing["memory_id"], lineage_edges)
                    return _to_memory_item(row), "deduplicated"

                # Supersede previous version cleanly (conflict / update resolution).
                conn.execute(
                    text("UPDATE memory.items SET status = 'superseded', updated_at = NOW() WHERE memory_id = :mid"),
                    {"mid": existing["memory_id"]},
                )
                next_version = int(existing["version"]) + 1
                supersedes_id = existing["memory_id"]
                outcome = "updated"
            else:
                next_version = 1
                supersedes_id = None
                outcome = "created"

            memory_id = f"mem_{uuid.uuid4().hex[:20]}"
            row = conn.execute(
                text(
                    "INSERT INTO memory.items ("
                    "  memory_id, tenant_id, principal_id, scope, project_id, kind, memory_key, content,"
                    "  version, status, confidence, source_conversation_id, source_branch_id,"
                    "  source_run_id, source_archive_id, source_file_ids, supersedes_memory_id,"
                    "  expires_at, embedding"
                    ") VALUES ("
                    "  :mid, :tid, :pid, :scope, :proj, :kind, :mkey, :content,"
                    "  :ver, 'active', :conf, :cid, :bid, :rid, :aid, :files, :sup, :exp, CAST(:emb AS vector)"
                    f") RETURNING {_SELECT_COLS}"
                ),
                {
                    "mid": memory_id,
                    "tid": ctx.tenant_id,
                    "pid": ctx.principal_id,
                    "scope": scope.value,
                    "proj": project_id,
                    "kind": kind.value,
                    "mkey": clean_key,
                    "content": clean_content,
                    "ver": next_version,
                    "conf": float(confidence),
                    "cid": source_conversation_id,
                    "bid": source_branch_id,
                    "rid": source_run_id,
                    "aid": source_archive_id,
                    "files": file_ids,
                    "sup": supersedes_id,
                    "exp": expires_at,
                    "emb": emb_literal,
                },
            ).mappings().one()
            self._insert_lineage(conn, ctx, memory_id, lineage_edges)
        return _to_memory_item(row), outcome

    def get_memory(self, ctx: TenantContext, memory_id: str) -> MemoryItem | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"SELECT {_SELECT_COLS} FROM memory.items WHERE memory_id = :mid"),
                {"mid": memory_id},
            ).mappings().first()
        return _to_memory_item(row) if row else None

    def list_memories(
        self,
        ctx: TenantContext,
        *,
        scope: MemoryScope | None = None,
        project_id: str | None = None,
        include_inactive: bool = False,
        limit: int = 100,
    ) -> list[MemoryItem]:
        clauses: list[str] = []
        params: dict[str, Any] = {"lim": limit}
        if not include_inactive:
            clauses.append("status = 'active'")
            clauses.append("(expires_at IS NULL OR expires_at > NOW())")
        if scope is not None:
            clauses.append("scope = :scope")
            params["scope"] = scope.value
        if project_id is not None:
            clauses.append("project_id = :proj")
            params["proj"] = project_id
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(f"SELECT {_SELECT_COLS} FROM memory.items {where_sql} ORDER BY updated_at DESC LIMIT :lim"),
                params,
            ).mappings().all()
        return [_to_memory_item(r) for r in rows]

    def search_active_hybrid(
        self,
        ctx: TenantContext,
        *,
        include_global: bool,
        allowed_project_ids: Sequence[str] = (),
        query: str,
        query_terms: Sequence[str] = (),
        query_embedding: Sequence[float] | None = None,
        exact: bool = False,
        limit: int = 32,
    ) -> list[tuple[MemoryItem, float]]:
        """Full-corpus hybrid retrieval (pgvector cosine + SQL lexical) without the 200-item recency blind spot."""
        scope_clauses: list[str] = []
        base_params: dict[str, Any] = {"lim": limit}
        if include_global:
            scope_clauses.append("scope = 'global'")
        proj_list = list(dict.fromkeys(p for p in allowed_project_ids if p))
        if proj_list:
            scope_clauses.append("(scope = 'project' AND project_id = ANY(CAST(:pids AS text[])))")
            base_params["pids"] = proj_list
        if not scope_clauses:
            return []
        where_scope = " OR ".join(scope_clauses)

        candidates: dict[str, tuple[MemoryItem, float]] = {}
        with self._db.tenant_transaction(ctx) as conn:
            # 1. Exact / lexical full-table match across ALL active memories (never clipped to recent 200).
            clean_q = query.strip()
            patterns = [f"%{clean_q}%"] if clean_q else []
            if not exact:
                for tok in list(dict.fromkeys(t for t in query_terms if len(t.strip()) >= 2))[:10]:
                    pat = f"%{tok.strip()}%"
                    if pat not in patterns:
                        patterns.append(pat)
            if patterns:
                lex_rows = conn.execute(
                    text(
                        f"SELECT {_SELECT_COLS} FROM memory.items "
                        "WHERE status = 'active' AND (expires_at IS NULL OR expires_at > NOW()) "
                        f"  AND ({where_scope}) "
                        "  AND (content ILIKE ANY(CAST(:pats AS text[])) OR memory_key ILIKE ANY(CAST(:pats AS text[]))) "
                        "ORDER BY updated_at DESC LIMIT :lim"
                    ),
                    {**base_params, "pats": patterns},
                ).mappings().all()
                for row in lex_rows:
                    item = _to_memory_item(row)
                    candidates[item.memory_id] = (item, 0.0)

            # 2. pgvector semantic retrieval across ALL embedded active memories.
            if query_embedding is not None and not exact:
                emb_literal = f"[{','.join(f'{float(x):.6f}' for x in query_embedding)}]"
                vec_rows = conn.execute(
                    text(
                        f"SELECT {_SELECT_COLS}, "
                        "       GREATEST(0.0, 1.0 - (embedding <=> CAST(:qemb AS vector))) AS vec_sim "
                        "FROM memory.items "
                        "WHERE status = 'active' AND (expires_at IS NULL OR expires_at > NOW()) "
                        "  AND embedding IS NOT NULL "
                        f"  AND ({where_scope}) "
                        "ORDER BY embedding <=> CAST(:qemb AS vector) ASC "
                        "LIMIT :lim"
                    ),
                    {**base_params, "qemb": emb_literal},
                ).mappings().all()
                for row in vec_rows:
                    item = _to_memory_item(row)
                    vec_sim = float(row["vec_sim"] or 0.0)
                    prev = candidates.get(item.memory_id)
                    if prev is None or vec_sim > prev[1]:
                        candidates[item.memory_id] = (item, vec_sim)

            # 3. Small recent fallback so very short/broad queries still find recent items when unembedded.
            if len(candidates) < limit:
                rec_rows = conn.execute(
                    text(
                        f"SELECT {_SELECT_COLS} FROM memory.items "
                        "WHERE status = 'active' AND (expires_at IS NULL OR expires_at > NOW()) "
                        f"  AND ({where_scope}) "
                        "ORDER BY updated_at DESC LIMIT :rec_lim"
                    ),
                    {**base_params, "rec_lim": min(limit, 50)},
                ).mappings().all()
                for row in rec_rows:
                    item = _to_memory_item(row)
                    candidates.setdefault(item.memory_id, (item, 0.0))

        return list(candidates.values())

    def list_active_candidates(
        self,
        ctx: TenantContext,
        *,
        include_global: bool,
        allowed_project_ids: Sequence[str] = (),
        limit: int = 200,
    ) -> list[MemoryItem]:
        """Return active, non-expired memories within the authorized global/project scopes."""
        scope_clauses: list[str] = []
        params: dict[str, Any] = {"lim": limit}
        if include_global:
            scope_clauses.append("scope = 'global'")
        proj_list = list(dict.fromkeys(p for p in allowed_project_ids if p))
        if proj_list:
            scope_clauses.append("(scope = 'project' AND project_id = ANY(CAST(:pids AS text[])))")
            params["pids"] = proj_list
        if not scope_clauses:
            return []
        where_scope = " OR ".join(scope_clauses)
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    f"SELECT {_SELECT_COLS} FROM memory.items "
                    "WHERE status = 'active' AND (expires_at IS NULL OR expires_at > NOW()) "
                    f"  AND ({where_scope}) "
                    "ORDER BY updated_at DESC LIMIT :lim"
                ),
                params,
            ).mappings().all()
        return [_to_memory_item(r) for r in rows]

    def search_active_hybrid(
        self,
        ctx: TenantContext,
        *,
        include_global: bool,
        allowed_project_ids: Sequence[str] = (),
        query: str,
        query_terms: Sequence[str] = (),
        query_embedding: Sequence[float] | None = None,
        exact: bool = False,
        limit: int = 32,
    ) -> list[tuple[MemoryItem, float]]:
        """Full-corpus hybrid retrieval (pgvector cosine + SQL lexical) without the 200-item recency blind spot."""
        scope_clauses: list[str] = []
        base_params: dict[str, Any] = {"lim": limit}
        if include_global:
            scope_clauses.append("scope = 'global'")
        proj_list = list(dict.fromkeys(p for p in allowed_project_ids if p))
        if proj_list:
            scope_clauses.append("(scope = 'project' AND project_id = ANY(CAST(:pids AS text[])))")
            base_params["pids"] = proj_list
        if not scope_clauses:
            return []
        where_scope = " OR ".join(scope_clauses)

        candidates: dict[str, tuple[MemoryItem, float]] = {}
        with self._db.tenant_transaction(ctx) as conn:
            # 1. Exact / lexical full-table match across ALL active memories (never clipped to recent 200).
            clean_q = query.strip()
            patterns = [f"%{clean_q}%"] if clean_q else []
            if not exact:
                for tok in list(dict.fromkeys(t for t in query_terms if len(t.strip()) >= 2))[:10]:
                    pat = f"%{tok.strip()}%"
                    if pat not in patterns:
                        patterns.append(pat)
            if patterns:
                lex_rows = conn.execute(
                    text(
                        f"SELECT {_SELECT_COLS} FROM memory.items "
                        "WHERE status = 'active' AND (expires_at IS NULL OR expires_at > NOW()) "
                        f"  AND ({where_scope}) "
                        "  AND (content ILIKE ANY(CAST(:pats AS text[])) OR memory_key ILIKE ANY(CAST(:pats AS text[]))) "
                        "ORDER BY updated_at DESC LIMIT :lim"
                    ),
                    {**base_params, "pats": patterns},
                ).mappings().all()
                for row in lex_rows:
                    item = _to_memory_item(row)
                    candidates[item.memory_id] = (item, 0.0)

            # 2. pgvector semantic retrieval across ALL embedded active memories.
            if query_embedding is not None and not exact:
                emb_literal = f"[{','.join(f'{float(x):.6f}' for x in query_embedding)}]"
                vec_rows = conn.execute(
                    text(
                        f"SELECT {_SELECT_COLS}, "
                        "       GREATEST(0.0, 1.0 - (embedding <=> CAST(:qemb AS vector))) AS vec_sim "
                        "FROM memory.items "
                        "WHERE status = 'active' AND (expires_at IS NULL OR expires_at > NOW()) "
                        "  AND embedding IS NOT NULL "
                        f"  AND ({where_scope}) "
                        "ORDER BY embedding <=> CAST(:qemb AS vector) ASC "
                        "LIMIT :lim"
                    ),
                    {**base_params, "qemb": emb_literal},
                ).mappings().all()
                for row in vec_rows:
                    item = _to_memory_item(row)
                    vec_sim = float(row["vec_sim"] or 0.0)
                    prev = candidates.get(item.memory_id)
                    if prev is None or vec_sim > prev[1]:
                        candidates[item.memory_id] = (item, vec_sim)

            # 3. Small recent fallback so very short/broad queries still find recent items when unembedded.
            if len(candidates) < limit:
                rec_rows = conn.execute(
                    text(
                        f"SELECT {_SELECT_COLS} FROM memory.items "
                        "WHERE status = 'active' AND (expires_at IS NULL OR expires_at > NOW()) "
                        f"  AND ({where_scope}) "
                        "ORDER BY updated_at DESC LIMIT :rec_lim"
                    ),
                    {**base_params, "rec_lim": min(limit, 50)},
                ).mappings().all()
                for row in rec_rows:
                    item = _to_memory_item(row)
                    candidates.setdefault(item.memory_id, (item, 0.0))

        return list(candidates.values())

    def edit_memory(
        self,
        ctx: TenantContext,
        memory_id: str,
        *,
        content: str,
        kind: MemoryKind | None = None,
        expires_at: datetime | None = None,
        update_expires: bool = False,
        embedding: Sequence[float] | None = None,
    ) -> MemoryItem:
        """Create a new superseding version of an existing active memory."""
        clean = content.strip()
        if not clean:
            raise ValueError("Memory content cannot be empty")
        emb_literal = f"[{','.join(f'{float(x):.6f}' for x in embedding)}]" if embedding else None
        with self._db.tenant_transaction(ctx) as conn:
            cur = conn.execute(
                text(f"SELECT {_SELECT_COLS} FROM memory.items WHERE memory_id = :mid FOR UPDATE"),
                {"mid": memory_id},
            ).mappings().first()
            if cur is None or cur["status"] != "active":
                raise ResourceNotFoundError(f"Active memory '{memory_id}' not found")
            conn.execute(
                text("UPDATE memory.items SET status = 'superseded', updated_at = NOW() WHERE memory_id = :mid"),
                {"mid": memory_id},
            )
            new_id = f"mem_{uuid.uuid4().hex[:20]}"
            next_exp = expires_at if update_expires else cur["expires_at"]
            row = conn.execute(
                text(
                    "INSERT INTO memory.items ("
                    "  memory_id, tenant_id, principal_id, scope, project_id, kind, memory_key, content,"
                    "  version, status, confidence, source_conversation_id, source_branch_id,"
                    "  source_run_id, source_archive_id, source_file_ids, supersedes_memory_id,"
                    "  expires_at, embedding"
                    ") VALUES ("
                    "  :new_id, :tid, :pid, :scope, :proj, :kind, :mkey, :content,"
                    "  :ver, 'active', :conf, :cid, :bid, :rid, :aid, :files, :sup, :exp, CAST(:emb AS vector)"
                    f") RETURNING {_SELECT_COLS}"
                ),
                {
                    "new_id": new_id,
                    "tid": ctx.tenant_id,
                    "pid": ctx.principal_id,
                    "scope": cur["scope"],
                    "proj": cur["project_id"],
                    "kind": (kind.value if kind else cur["kind"]),
                    "mkey": cur["memory_key"],
                    "content": clean,
                    "ver": int(cur["version"]) + 1,
                    "conf": float(cur["confidence"]),
                    "cid": cur["source_conversation_id"],
                    "bid": cur["source_branch_id"],
                    "rid": cur["source_run_id"],
                    "aid": cur["source_archive_id"],
                    "files": list(cur["source_file_ids"] or ()),
                    "sup": memory_id,
                    "exp": next_exp,
                    "emb": emb_literal,
                },
            ).mappings().one()
            # Carry over lineage edges so future revocations still propagate to the edited version.
            conn.execute(
                text("""
                    INSERT INTO memory.lineage (tenant_id, principal_id, memory_id, resource_type, resource_id)
                    SELECT tenant_id, principal_id, :new_id, resource_type, resource_id
                    FROM memory.lineage
                    WHERE memory_id = :old_id
                    ON CONFLICT DO NOTHING
                """),
                {"new_id": new_id, "old_id": memory_id},
            )
        return _to_memory_item(row)

    def delete_memory(self, ctx: TenantContext, memory_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text(
                    "UPDATE memory.items SET status = 'deleted', updated_at = NOW() "
                    "WHERE memory_id = :mid AND status = 'active'"
                ),
                {"mid": memory_id},
            )
            return int(res.rowcount or 0) > 0

    def deny_by_key(
        self,
        ctx: TenantContext,
        *,
        scope: MemoryScope,
        memory_key: str,
        project_id: str | None = None,
    ) -> int:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text("""
                    UPDATE memory.items
                       SET status = 'deleted', updated_at = NOW()
                     WHERE scope = :scope
                       AND COALESCE(project_id, '') = COALESCE(:proj, '')
                       AND memory_key = :mkey
                       AND status = 'active'
                """),
                {"scope": scope.value, "proj": project_id, "mkey": memory_key.strip()},
            )
            return int(res.rowcount or 0)

    def sweep_expired(self, ctx: TenantContext) -> int:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text("""
                    UPDATE memory.items
                       SET status = 'expired', updated_at = NOW()
                     WHERE status = 'active' AND expires_at IS NOT NULL AND expires_at <= NOW()
                """)
            )
            return int(res.rowcount or 0)

    def list_tombstoned_keys(self, ctx: TenantContext) -> set[str]:
        keys, _texts = self.list_tombstoned_records(ctx)
        return keys

    def list_tombstoned_records(self, ctx: TenantContext) -> tuple[set[str], set[str]]:
        """Return both tombstoned keys AND deleted/revoked/expired/superseded contents so old archives cannot leak them."""
        with self._db.tenant_transaction(ctx) as conn:
            deleted_rows = conn.execute(
                text("""
                    SELECT DISTINCT i.memory_key, i.content
                    FROM memory.items i
                    WHERE i.status IN ('deleted', 'revoked', 'expired')
                      AND NOT EXISTS (
                          SELECT 1 FROM memory.items a
                          WHERE a.scope = i.scope
                            AND COALESCE(a.project_id, '') = COALESCE(i.project_id, '')
                            AND a.memory_key = i.memory_key
                            AND a.status = 'active'
                            AND (a.expires_at IS NULL OR a.expires_at > NOW())
                      )
                """)
            ).mappings().all()
            superseded_rows = conn.execute(
                text("""
                    SELECT DISTINCT content
                    FROM memory.items
                    WHERE status = 'superseded'
                """)
            ).scalars().all()
        keys = {str(r["memory_key"]).upper() for r in deleted_rows if r["memory_key"]}
        texts = {
            _normalize_content(str(r["content"]))
            for r in deleted_rows
            if r["content"] and len(str(r["content"]).strip()) >= 6
        }
        for content in superseded_rows:
            norm = _normalize_content(str(content))
            if len(norm) >= 6:
                texts.add(norm)
        return keys, texts

    def search_conversations(
        self,
        ctx: TenantContext,
        *,
        query: str,
        query_terms: Sequence[str] = (),
        include_global: bool = True,
        allowed_project_ids: Sequence[str] = (),
        exclude_conversation_id: str | None = None,
        limit: int = 6,
    ) -> list[dict[str, Any]]:
        """Minimal viable Conversation Index over authorized user/assistant message_nodes under RLS."""
        clean_q = query.strip()
        patterns = [f"%{clean_q}%"] if clean_q else []
        for tok in list(dict.fromkeys(t for t in query_terms if len(t.strip()) >= 2))[:8]:
            pat = f"%{tok.strip()}%"
            if pat not in patterns:
                patterns.append(pat)
        if not patterns:
            return []

        scope_clauses: list[str] = []
        params: dict[str, Any] = {
            "owner": ctx.principal_id,
            "pats": patterns,
            "excl_cid": exclude_conversation_id or "",
            "lim": max(limit * 4, 24),
        }
        if include_global:
            scope_clauses.append("c.project_id IS NULL")
        proj_list = list(dict.fromkeys(p for p in allowed_project_ids if p))
        if proj_list:
            scope_clauses.append("c.project_id = ANY(CAST(:pids AS text[]))")
            params["pids"] = proj_list
        if not scope_clauses:
            return []

        where_scope = " OR ".join(scope_clauses)
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    "SELECT m.node_id, m.conversation_id, m.branch_id, m.role, m.content, m.created_at, "
                    "       c.title AS conversation_title, c.project_id "
                    "FROM conversation.message_nodes m "
                    "JOIN conversation.conversations c ON c.conversation_id = m.conversation_id "
                    "WHERE c.owner_principal_id = :owner "
                    "  AND c.status = 'active' "
                    "  AND c.memory_global_read = true "
                    "  AND m.role IN ('user', 'assistant') "
                    "  AND m.conversation_id <> :excl_cid "
                    f"  AND ({where_scope}) "
                    "  AND m.content ILIKE ANY(CAST(:pats AS text[])) "
                    "ORDER BY m.created_at DESC "
                    "LIMIT :lim"
                ),
                params,
            ).mappings().all()
        return [dict(r) for r in rows]

    def propagate_revocation(
        self,
        ctx: TenantContext,
        *,
        resource_type: str,
        resource_id: str,
    ) -> int:
        """Revoke all active memories derived from a deleted or revoked resource."""
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text("""
                    UPDATE memory.items m
                       SET status = 'revoked', updated_at = NOW()
                     WHERE m.status = 'active'
                       AND (
                           EXISTS (
                               SELECT 1 FROM memory.lineage l
                               WHERE l.memory_id = m.memory_id
                                 AND l.resource_type = :rtype
                                 AND l.resource_id = :rid
                           )
                           OR (:rtype = 'file' AND :rid = ANY(m.source_file_ids))
                           OR (:rtype = 'conversation' AND m.source_conversation_id = :rid)
                           OR (:rtype = 'branch' AND m.source_branch_id = :rid)
                           OR (:rtype = 'archive' AND m.source_archive_id = :rid)
                           OR (:rtype = 'project' AND m.project_id = :rid)
                       )
                """),
                {"rtype": resource_type, "rid": resource_id},
            )
            return int(res.rowcount or 0)
