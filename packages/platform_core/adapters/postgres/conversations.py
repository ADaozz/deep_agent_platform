"""Tenant-scoped PostgreSQL persistence for conversations."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text

from packages.contracts.runtime import MemoryPolicy
from packages.platform_core.adapters.postgres.db import PostgresDatabase, PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.adapters.postgres.session_visibility import MANAGED_SESSION_ACCESS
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
    _CONV_COLS = (
        "conversation_id, tenant_id, workspace_id, project_id, owner_principal_id, "
        "title, default_branch_id, model_id, permission_mode, status, "
        "memory_global_read, memory_global_write, memory_archive_recall, memory_project_enabled, "
        "manager_kind, manager_group_id, manager_agent_id, control_owner, control_principal_id, "
        "trigger_source, execution_policy, session_status, last_summary, control_version, "
        "created_at, updated_at"
    )

    def create_conversation(
        self,
        ctx: TenantContext,
        conversation: Conversation,
        default_branch: Branch,
    ) -> tuple[Conversation, Branch]:
        with self._db.tenant_transaction(ctx) as conn:
            creation = conversation.execution_policy.get("creation_key")
            if creation:
                conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": creation})
                existing = conn.execute(text("""
                    SELECT * FROM conversation.conversations WHERE conversation_id=:cid
                """), {"cid": conversation.conversation_id}).mappings().first()
                if existing:
                    if (existing["status"] != "active" or existing["owner_principal_id"] != ctx.principal_id
                            or existing["execution_policy"].get("request_key") != conversation.execution_policy["request_key"]):
                        raise RunConflictError("Session key already used with different inputs")
                    branch = conn.execute(text("""
                        SELECT * FROM conversation.branches WHERE branch_id=:bid
                    """), {"bid": existing["default_branch_id"]}).mappings().one()
                    return self._to_conv(existing), self._to_branch(branch)
            return self.insert_conversation(conn, conversation, default_branch)

    @classmethod
    def insert_conversation(cls, conn: Any, conversation: Conversation, default_branch: Branch) -> tuple[Conversation, Branch]:
        crow = conn.execute(
            text(
                f"""
                INSERT INTO conversation.conversations (
                    conversation_id, tenant_id, workspace_id, project_id, owner_principal_id,
                    title, default_branch_id, model_id, permission_mode, status,
                    memory_global_read, memory_global_write, memory_archive_recall, memory_project_enabled,
                    manager_kind, manager_group_id, manager_agent_id, control_owner, control_principal_id,
                    trigger_source, execution_policy, session_status, last_summary, control_version
                )
                VALUES (:cid, :tid, :wid, :pid, :owner, :title, :dbid, :mid, :pmode, :status,
                        :mg_read, :mg_write, :m_arch, :m_proj,
                        :mgr_kind, :mgr_gid, :mgr_aid, :ctrl_owner, :ctrl_pid,
                        :trig_src, CAST(:exec_pol AS jsonb), :sess_st, :last_sum, :ctrl_ver)
                RETURNING {cls._CONV_COLS}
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
                "mgr_kind": conversation.manager_kind,
                "mgr_gid": conversation.manager_group_id,
                "mgr_aid": conversation.manager_agent_id,
                "ctrl_owner": conversation.control_owner,
                "ctrl_pid": conversation.control_principal_id,
                "trig_src": conversation.trigger_source,
                "exec_pol": json.dumps(dict(conversation.execution_policy or {}), ensure_ascii=False),
                "sess_st": conversation.session_status,
                "last_sum": conversation.last_summary or "",
                "ctrl_ver": conversation.control_version,
            },
        ).mappings().one()
        brow = cls._insert_branch(conn, default_branch)
        return cls._to_conv(crow), cls._to_branch(brow)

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
        row = self._db.row(
            ctx,
            f"""
            SELECT {self._CONV_COLS}, EXISTS (
                SELECT 1 FROM collab.groups g WHERE g.conversation_id=c.conversation_id
            ) AS group_transcript
            FROM conversation.conversations c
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
        include_managed: bool = False,
    ) -> list[ConversationSummary]:
        clauses = ["c.status != 'deleted'" if include_archived else "c.status = 'active'"]
        params: dict[str, Any] = {"lim": limit}
        if workspace_id is not None:
            clauses.append("c.workspace_id = :wid")
            params["wid"] = workspace_id
        if not include_managed:
            clauses.append("c.manager_kind = 'user'")
        else:
            clauses.append(f"(c.manager_kind = 'user' OR ({MANAGED_SESSION_ACCESS}))")
            params["pid"] = ctx.principal_id
        if not include_internal:
            clauses.extend((
                ("NOT EXISTS (SELECT 1 FROM workflow.workflows w WHERE w.tenant_id=c.tenant_id "
                 "AND w.source_conversation_id=c.conversation_id)"),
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
            return [
                record(
                    ConversationSummary,
                    r,
                    memory_policy=self._memory_policy(r),
                    execution_policy=dict(r["execution_policy"] or {}),
                )
                for r in rows
            ]

    def list_managed_sessions(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        agent_id: str | None = None,
        limit: int = 50,
    ) -> list[ConversationSummary]:
        clauses = [
            MANAGED_SESSION_ACCESS,
            "c.manager_group_id = :gid",
            "c.status != 'deleted'",
        ]
        params: dict[str, Any] = {"pid": ctx.principal_id, "gid": group_id, "lim": max(1, min(100, int(limit)))}
        if agent_id is not None:
            clauses.append("c.manager_agent_id = :aid")
            params["aid"] = agent_id
        with self._db.tenant_transaction(ctx, reuse_plan=True) as conn:
            rows = conn.execute(text(f"""
                SELECT c.*, EXISTS (
                    SELECT 1 FROM conversation.branches b WHERE b.tenant_id=c.tenant_id
                    AND b.conversation_id=c.conversation_id AND b.head_node_id IS NOT NULL
                ) AS has_messages
                FROM conversation.conversations c
                WHERE {" AND ".join(clauses)}
                ORDER BY
                    CASE WHEN c.session_status IN ('running', 'waiting', 'paused') THEN 0 ELSE 1 END,
                    c.updated_at DESC,
                    c.conversation_id
                LIMIT :lim
            """), params).mappings()
            return [
                record(
                    ConversationSummary,
                    r,
                    memory_policy=self._memory_policy(r),
                    execution_policy=dict(r["execution_policy"] or {}),
                )
                for r in rows
            ]

    def update_managed_control(
        self,
        ctx: TenantContext,
        conversation_id: str,
        *,
        control_owner: str,
        control_principal_id: str | None,
        expected_version: int | None = None,
    ) -> Conversation:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"""
                    UPDATE conversation.conversations
                    SET control_owner = :ctrl_owner,
                        control_principal_id = :ctrl_pid,
                        control_version = control_version + 1,
                        updated_at = NOW()
                    WHERE conversation_id = :cid
                      AND manager_kind = 'group_agent'
                      AND status != 'deleted'
                      AND control_version = :exp_ver
                    RETURNING {self._CONV_COLS}
                    """
                ),
                {
                    "cid": conversation_id,
                    "ctrl_owner": control_owner,
                    "ctrl_pid": control_principal_id,
                    "exp_ver": expected_version,
                },
            ).mappings().first()
            if row is None:
                raise RunConflictError("Session control state changed concurrently; please refresh and retry")
            interrupted = conn.scalar(text("""
                WITH stale AS (
                    UPDATE runtime.run_commands SET status='failed', processed_at=now()
                    WHERE status='accepted' AND payload ? '_control_version'
                      AND run_id IN (SELECT run_id FROM runtime.runs WHERE conversation_id=:cid)
                    RETURNING run_id, command_type
                ), restored AS (
                    UPDATE runtime.runs r
                    SET status=CASE WHEN stale.command_type='retry' THEN 'FAILED'
                                    WHEN r.pending_interaction->>'kind'='connector_auth' THEN 'WAITING_INPUT'
                                    ELSE 'PAUSED' END,
                        completed_at=CASE WHEN stale.command_type='retry' THEN now() ELSE NULL END,
                        updated_at=now()
                    FROM stale WHERE r.run_id=stale.run_id AND r.status='RECOVERING'
                      AND stale.command_type IN ('continue', 'retry')
                    RETURNING r.branch_id, r.status
                ) SELECT status FROM restored WHERE branch_id=:branch
            """), {"cid": conversation_id, "branch": row["default_branch_id"]})
            if interrupted:
                row = conn.execute(text(f"""
                    UPDATE conversation.conversations SET session_status=:state
                    WHERE conversation_id=:cid RETURNING {self._CONV_COLS}
                """), {"cid": conversation_id, "state": "waiting" if interrupted == "WAITING_INPUT"
                       else interrupted.lower()}).mappings().one()
            return self._to_conv(row)

    def update_managed_session_state(
        self,
        ctx: TenantContext,
        conversation_id: str,
        *,
        session_status: str,
        run_id: str,
        run_status: str,
        last_summary: str | None = None,
    ) -> Conversation | None:
        row = self._db.row(
            ctx,
            f"""
            UPDATE conversation.conversations
            SET session_status = :sess_st,
                last_summary = CASE WHEN CAST(:last_sum AS text) IS NOT NULL THEN :last_sum ELSE last_summary END,
                updated_at = NOW()
            WHERE conversation_id = :cid
              AND manager_kind = 'group_agent'
              AND status != 'deleted'
              AND :run_id = (SELECT run_id FROM runtime.runs r WHERE r.branch_id=conversations.default_branch_id
                             ORDER BY created_at DESC LIMIT 1)
              AND EXISTS (SELECT 1 FROM runtime.runs r WHERE r.run_id=:run_id AND r.status=:run_status)
            RETURNING {self._CONV_COLS}
            """,
            cid=conversation_id,
            sess_st=session_status, run_id=run_id, run_status=run_status,
            last_sum=last_summary[:500] if last_summary is not None else None,
        )
        return self._to_conv(row) if row else None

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
            RETURNING {self._CONV_COLS}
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
        row = self._db.required_row(ctx, f"""
            UPDATE conversation.conversations
            SET memory_global_read = :mg_read, memory_global_write = :mg_write,
                memory_archive_recall = :m_arch, memory_project_enabled = :m_proj,
                updated_at = NOW()
            WHERE conversation_id = :cid
            RETURNING {self._CONV_COLS}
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
                       source_heads AS "references", created_at
                FROM conversation.message_nodes
                WHERE conversation_id = :id ORDER BY created_at, node_id
            """), {"id": conversation_id}).mappings()
            return [GraphNode(**row) for row in rows]

    def list_messages(self, ctx: TenantContext, branch_id: str, *, limit: int | None = None) -> list[MessageNode]:
        return branch_messages(self._db, ctx, branch_id, limit)

    @staticmethod
    def _to_conv(r: Any) -> Conversation:
        return record(
            Conversation,
            r,
            memory_policy=PostgresConversationRepository._memory_policy(r),
            execution_policy=dict(r["execution_policy"] or {}),
        )

    @staticmethod
    def _memory_policy(r: Any) -> MemoryPolicy:
        is_managed = r.get("manager_kind") == "group_agent"
        return MemoryPolicy(
            global_read=False if is_managed else r["memory_global_read"],
            global_write=False if is_managed else r["memory_global_write"],
            archive_recall=False if is_managed else r["memory_archive_recall"],
            project_memory=False if is_managed else r["memory_project_enabled"],
            base_library_search=not is_managed,
        )

    @staticmethod
    def _to_branch(r: Any) -> Branch:
        return record(Branch, r)
