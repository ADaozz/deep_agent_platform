"""Tenant-scoped PostgreSQL persistence for conversations."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text

from packages.contracts.runtime import MemoryPolicy
from packages.platform_core.adapters.postgres.db import PostgresDatabase, PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.conversations import (
    Branch,
    Conversation,
    ConversationSummary,
    FileAttachmentRef,
    GraphNode,
    MessageNode,
    RunConflictError,
)
from packages.platform_core.domain.tenancy import TenantContext


def message_from_row(r: Any) -> MessageNode:
    raw_att = r["attachments"] or []
    atts = tuple(
        FileAttachmentRef(
            file_id=str(a["file_id"]),
            filename=str(a["filename"]),
            content_type=str(a.get("content_type", "application/octet-stream")),
            size_bytes=int(a.get("size_bytes", 0)),
        )
        for a in raw_att
        if isinstance(a, dict) and a.get("file_id")
    )
    return record(MessageNode, r, attachments=atts)


def lock_branch(conn: Any, branch_id: str) -> Any:
    # Serialize archive and reservation, including the interval before the first message is written.
    row = conn.execute(text("""
        SELECT conversation_id, head_node_id, is_default, archived FROM conversation.branches WHERE branch_id = :bid FOR UPDATE
    """), {"bid": branch_id}).mappings().first()
    if row is None:
        raise RunConflictError("Branch unavailable")
    return row


def insert_message(conn: Any, message: MessageNode) -> MessageNode:
    """Write the node and advance exactly one head inside the caller's transaction."""
    row = conn.execute(text("""
        INSERT INTO conversation.message_nodes (
            node_id, conversation_id, branch_id, tenant_id, parent_node_id, role, content,
            attachments, run_id, source_heads, file_snapshot
        ) VALUES (
            :node_id, :conversation_id, :branch_id, :tenant_id, :parent_node_id, :role, :content,
            CAST(:attachments AS jsonb), :run_id, CAST(:source_heads AS jsonb), CAST(:file_snapshot AS jsonb)
        ) RETURNING *
    """), {
        **vars(message), "attachments": json.dumps([vars(a) for a in message.attachments], ensure_ascii=False),
        "source_heads": json.dumps(dict(message.source_heads)), "file_snapshot": json.dumps(dict(message.file_snapshot or {})),
    }).mappings().one()
    updated = conn.execute(
        text(
            "UPDATE conversation.branches SET head_node_id = :nid, updated_at = NOW() "
            "WHERE branch_id = :bid AND conversation_id = :cid "
            "AND head_node_id IS NOT DISTINCT FROM :parent"
        ),
        {"nid": message.node_id, "bid": message.branch_id,
         "cid": message.conversation_id, "parent": message.parent_node_id},
    )
    if updated.rowcount != 1:
        raise RunConflictError("Branch head changed")
    conn.execute(
        text("UPDATE conversation.conversations SET updated_at = NOW() WHERE conversation_id = :cid"),
        {"cid": message.conversation_id},
    )
    return message_from_row(row)


def branch_messages(db: PostgresDatabase, ctx: TenantContext, branch_id: str, limit: int | None) -> list[MessageNode]:
    rows = db.rows(ctx, """
        WITH RECURSIVE lineage AS (
            SELECT n.*, 0 AS depth FROM conversation.branches b
            JOIN conversation.message_nodes n ON n.node_id = b.head_node_id
                AND n.conversation_id = b.conversation_id AND n.tenant_id = b.tenant_id
            WHERE b.branch_id = :bid
            UNION ALL
            SELECT n.*, l.depth + 1 FROM lineage l
            JOIN conversation.message_nodes n ON n.node_id = l.parent_node_id
                AND n.conversation_id = l.conversation_id AND n.tenant_id = l.tenant_id
            WHERE CAST(:lim AS integer) IS NULL OR l.depth + 1 < :lim
        )
        SELECT * FROM lineage ORDER BY depth DESC
    """, reuse_plan=True, bid=branch_id, lim=limit)
    return [message_from_row(r) for r in rows]


class PostgresConversationRepository(PostgresRepository):
    def create_conversation(
        self,
        ctx: TenantContext,
        conversation: Conversation,
        default_branch: Branch,
    ) -> tuple[Conversation, Branch]:
        with self._db.tenant_transaction(ctx) as conn:
            crow = conn.execute(
                text(
                    """
                    INSERT INTO conversation.conversations (
                        conversation_id, tenant_id, workspace_id, project_id, owner_principal_id,
                        title, default_branch_id, model_id, permission_mode, status,
                        memory_global_read, memory_global_write, memory_archive_recall, memory_project_enabled
                    )
                    VALUES (:cid, :tid, :wid, :pid, :owner, :title, :dbid, :mid, :pmode, :status,
                            :mg_read, :mg_write, :m_arch, :m_proj)
                    RETURNING conversation_id, tenant_id, workspace_id, project_id, owner_principal_id,
                              title, default_branch_id, model_id, permission_mode, status,
                              memory_global_read, memory_global_write, memory_archive_recall, memory_project_enabled,
                              created_at, updated_at
                    """
                ),
                {
                    "cid": conversation.conversation_id,
                    "tid": conversation.tenant_id,
                    "wid": conversation.workspace_id,
                    "pid": conversation.project_id,
                    "owner": conversation.owner_principal_id,
                    "title": conversation.title,
                    "dbid": conversation.default_branch_id,
                    "mid": conversation.model_id,
                    "pmode": conversation.permission_mode,
                    "status": conversation.status,
                    "mg_read": conversation.memory_policy.global_read,
                    "mg_write": conversation.memory_policy.global_write,
                    "m_arch": conversation.memory_policy.archive_recall,
                    "m_proj": conversation.memory_policy.project_memory,
                },
            ).mappings().one()
            brow = self._insert_branch(conn, default_branch)
        return self._to_conv(crow), self._to_branch(brow)

    def update_branch(
        self, ctx: TenantContext, branch_id: str, *, name: str | None, archived: bool | None,
    ) -> Branch:
        with self._db.tenant_transaction(ctx) as conn:
            branch = lock_branch(conn, branch_id)
            if branch["is_default"]:
                raise RunConflictError("Main branch cannot be changed")
            if archived and conn.execute(text("""
                SELECT 1 FROM runtime.runs WHERE branch_id = :bid
                AND status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED')
            """), {"bid": branch_id}).first():
                raise RunConflictError("Branch still has an active run")
            row = conn.execute(text("""
                UPDATE conversation.branches SET name = coalesce(:name, name),
                    archived = coalesce(:archived, archived), updated_at = now()
                WHERE branch_id = :bid RETURNING *
            """), {"bid": branch_id, "name": name, "archived": archived}).mappings().one()
            return self._to_branch(row)

    def create_branch(self, ctx: TenantContext, branch: Branch) -> Branch:
        with self._db.tenant_transaction(ctx) as conn:
            return self._to_branch(self._insert_branch(conn, branch))

    def ensure_branch(self, ctx: TenantContext, branch: Branch) -> Branch:
        with self._db.tenant_transaction(ctx) as conn:
            row = self._insert_branch(conn, branch, existing_ok=True)
            if row is None:
                row = conn.execute(text("SELECT * FROM conversation.branches WHERE branch_id=:bid"),
                                   {"bid": branch.branch_id}).mappings().one()
            return self._to_branch(row)

    @staticmethod
    def _insert_branch(conn: Any, branch: Branch, *, existing_ok: bool = False) -> Any:
        conflict = "ON CONFLICT (branch_id) DO NOTHING" if existing_ok else ""
        return conn.execute(text(f"""
            INSERT INTO conversation.branches (
                branch_id, conversation_id, tenant_id, name, runtime_thread_id,
                parent_branch_id, fork_from_node_id, head_node_id, is_default
            ) VALUES (
                :branch_id, :conversation_id, :tenant_id, :name, :runtime_thread_id,
                :parent_branch_id, :fork_from_node_id, :head_node_id, :is_default
            ) {conflict} RETURNING *
        """), vars(branch)).mappings().one_or_none()

    def get_conversation(self, ctx: TenantContext, conversation_id: str) -> Conversation | None:
        row = self._db.row(ctx, """
            SELECT conversation_id, tenant_id, workspace_id, project_id, owner_principal_id, title, default_branch_id, model_id, permission_mode, status, memory_global_read, memory_global_write, memory_archive_recall, memory_project_enabled, created_at, updated_at
            FROM conversation.conversations
            WHERE conversation_id = :cid AND status != 'deleted'
        """,
            cid=conversation_id,
        )
        return self._to_conv(row) if row else None

    def list_conversations(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        limit: int = 50,
        include_archived: bool = False,
        include_internal: bool = False,
    ) -> list[ConversationSummary]:
        clauses = ["c.status != 'deleted'" if include_archived else "c.status = 'active'"]
        params: dict[str, Any] = {"lim": limit}
        if workspace_id is not None:
            clauses.append("c.workspace_id = :wid")
            params["wid"] = workspace_id
        if not include_internal:
            clauses.extend((
                "c.title NOT LIKE '群组 · %' AND c.title NOT LIKE '工作流 · %'",
                ("NOT EXISTS (SELECT 1 FROM collab.groups g WHERE g.tenant_id=c.tenant_id "
                "AND g.conversation_id=c.conversation_id)"),
            ))
        # A fork can have messages inherited from another branch. The branch head
        # covers both inherited and local history without scanning message bodies.
        with self._db.tenant_transaction(ctx, reuse_plan=True) as conn:
            rows = conn.execute(text(f"""
                SELECT c.*, EXISTS (
                    SELECT 1 FROM conversation.branches b WHERE b.tenant_id=c.tenant_id
                    AND b.conversation_id=c.conversation_id AND b.head_node_id IS NOT NULL
                ) AS has_messages
                FROM conversation.conversations c WHERE {" AND ".join(clauses)}
                ORDER BY c.updated_at DESC, c.conversation_id LIMIT :lim
            """), params).mappings()
            return [record(ConversationSummary, r, memory_policy=self._memory_policy(r)) for r in rows]

    def update_conversation_title(
        self, ctx: TenantContext, conversation_id: str, title: str, *, expected: str | None = None,
    ) -> bool:
        return self._db.execute(ctx, """
            UPDATE conversation.conversations
            SET title = :title, updated_at = NOW()
            WHERE conversation_id = :cid AND status != 'deleted'
              AND (CAST(:expected AS text) IS NULL OR title = :expected)
        """, title=title, cid=conversation_id, expected=expected) == 1

    def update_conversation(
        self,
        ctx: TenantContext,
        conversation_id: str,
        *,
        title: str | None = None,
        project_id: str | None = None,
        update_project_id: bool = False,
        status: str | None = None,
    ) -> Conversation:
        sets: list[str] = []
        params: dict[str, Any] = {"cid": conversation_id}
        if title is not None:
            sets.append("title = :title")
            params["title"] = title
        if update_project_id:
            sets.append("project_id = :project_id")
            params["project_id"] = project_id
        if status is not None:
            sets.append("status = :status")
            params["status"] = status
        sets.append("updated_at = NOW()")
        row = self._db.required_row(ctx, f"""
            UPDATE conversation.conversations
            SET {', '.join(sets)}
            WHERE conversation_id = :cid AND status != 'deleted'
            RETURNING conversation_id, tenant_id, workspace_id, project_id, owner_principal_id,           title, default_branch_id, model_id, permission_mode, status,           memory_global_read, memory_global_write, memory_archive_recall, memory_project_enabled,           created_at, updated_at
        """,
            **params,
        )
        return self._to_conv(row)

    def delete_conversation(self, ctx: TenantContext, conversation_id: str) -> None:
        self._db.execute(ctx, """
            UPDATE conversation.conversations
            SET status = 'deleted', updated_at = NOW()
            WHERE conversation_id = :cid AND status != 'deleted'
        """, cid=conversation_id)

    def update_conversation_memory_policy(
        self, ctx: TenantContext, conversation_id: str, policy: MemoryPolicy
    ) -> Conversation:
        row = self._db.required_row(ctx, """
            UPDATE conversation.conversations
            SET memory_global_read = :mg_read, memory_global_write = :mg_write,     memory_archive_recall = :m_arch, memory_project_enabled = :m_proj,     updated_at = NOW()
            WHERE conversation_id = :cid
            RETURNING conversation_id, tenant_id, workspace_id, project_id, owner_principal_id,           title, default_branch_id, model_id, permission_mode, status,           memory_global_read, memory_global_write, memory_archive_recall, memory_project_enabled,           created_at, updated_at
        """,
            cid=conversation_id,
            mg_read=policy.global_read,
            mg_write=policy.global_write,
            m_arch=policy.archive_recall,
            m_proj=policy.project_memory,
        )
        return self._to_conv(row)

    def get_branch(self, ctx: TenantContext, branch_id: str) -> Branch | None:
        row = self._db.row(ctx, """
            SELECT branch_id, conversation_id, tenant_id, name, runtime_thread_id, parent_branch_id, fork_from_node_id, head_node_id, is_default, archived, created_at, updated_at
            FROM conversation.branches
            WHERE branch_id = :bid
        """,
            bid=branch_id,
        )
        return self._to_branch(row) if row else None

    def list_branches(self, ctx: TenantContext, conversation_id: str) -> list[Branch]:
        rows = self._db.rows(ctx, """
            SELECT branch_id, conversation_id, tenant_id, name, runtime_thread_id, parent_branch_id, fork_from_node_id, head_node_id, is_default, archived, created_at, updated_at
            FROM conversation.branches
            WHERE conversation_id = :cid
            ORDER BY created_at ASC
        """,
            cid=conversation_id,
        )
        return [self._to_branch(r) for r in rows]

    def append_message(
        self,
        ctx: TenantContext,
        message: MessageNode,
        *,
        expected_fencing_token: int | None = None,
    ) -> MessageNode:
        with self._db.tenant_transaction(ctx) as conn:
            if expected_fencing_token is not None and message.run_id:
                fenced = conn.execute(
                    text(
                        "SELECT 1 FROM runtime.runs "
                        "WHERE run_id = :rid AND fencing_token = :ftok AND completed_at IS NULL"
                    ),
                    {"rid": message.run_id, "ftok": expected_fencing_token},
                ).first()
                if fenced is None:
                    raise RunConflictError("Stale worker fencing token rejected for assistant message")
            if message.source_heads:
                heads = {**message.source_heads, message.branch_id: message.parent_node_id}
                locked = {key: lock_branch(conn, key) for key in sorted(heads)}
                existing = conn.execute(text("""
                    SELECT * FROM conversation.message_nodes WHERE node_id = :id AND branch_id = :branch
                """), {"id": message.node_id, "branch": message.branch_id}).mappings().first()
                if existing:
                    return message_from_row(existing)
                if locked[message.branch_id]["archived"] or any(
                    row["conversation_id"] != message.conversation_id or row["head_node_id"] != heads[key]
                    for key, row in locked.items()
                ):
                    raise RunConflictError("Branch changed, compare again")
                if message.run_id:
                    active_conflict = conn.execute(
                        text(
                            """
                            SELECT 1 FROM runtime.runs
                            WHERE branch_id = ANY(:ids)
                              AND status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED')
                              AND NOT (branch_id = :target_bid AND run_id = :self_rid)
                            """
                        ),
                        {"ids": list(heads), "self_rid": message.run_id, "target_bid": message.branch_id},
                    ).first()
                else:
                    active_conflict = conn.execute(
                        text(
                            """
                            SELECT 1 FROM runtime.runs
                            WHERE branch_id = ANY(:ids)
                              AND status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED')
                            """
                        ),
                        {"ids": list(heads)},
                    ).first()
                if active_conflict:
                    raise RunConflictError("Wait for active runs before referencing branches")
            return insert_message(conn, message)


    def graph_nodes(self, ctx: TenantContext, conversation_id: str) -> list[GraphNode]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(text("""
                SELECT node_id, branch_id, parent_node_id, role, left(content, 96) AS preview,
                       source_heads AS "references"
                FROM conversation.message_nodes
                WHERE conversation_id = :id ORDER BY created_at, node_id
            """), {"id": conversation_id}).mappings()
            return [GraphNode(**row) for row in rows]

    def list_messages(self, ctx: TenantContext, branch_id: str, *, limit: int | None = None) -> list[MessageNode]:
        return branch_messages(self._db, ctx, branch_id, limit)

    @staticmethod
    def _to_conv(r: Any) -> Conversation:
        return record(Conversation, r, memory_policy=PostgresConversationRepository._memory_policy(r))

    @staticmethod
    def _memory_policy(r: Any) -> MemoryPolicy:
        return MemoryPolicy(
            global_read=r["memory_global_read"],
            global_write=r["memory_global_write"],
            archive_recall=r["memory_archive_recall"],
            project_memory=r["memory_project_enabled"],
            base_library_search=True,
        )

    @staticmethod
    def _to_branch(r: Any) -> Branch:
        return record(Branch, r)
