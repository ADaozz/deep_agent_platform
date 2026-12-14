"""PostgreSQL 17 RLS-backed repositories for Conversations, Runs, Library Files, and Artifacts."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text

from packages.contracts.runtime import MemoryPolicy, PlatformRunStatus, PresentationEvent, PresentationEventType
from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.conversations import (
    Artifact,
    ArtifactVersion,
    Branch,
    Conversation,
    FileAttachmentRef,
    GraphNode,
    MessageNode,
    RunCommand,
    RunCommandType,
    RunConflictError,
    RunRecord,
    StoredFile,
)
from packages.platform_core.domain.tenancy import TenantContext


def _lock_branch(conn: Any, branch_id: str) -> Any:
    # Serialize archive and reservation, including the interval before the first message is written.
    row = conn.execute(text("""
        SELECT conversation_id, head_node_id, is_default, archived FROM conversation.branches WHERE branch_id = :bid FOR UPDATE
    """), {"bid": branch_id}).mappings().first()
    if row is None:
        raise RunConflictError("Branch unavailable")
    return row


class PostgresConversationRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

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
            branch = _lock_branch(conn, branch_id)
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

    @staticmethod
    def _insert_branch(conn: Any, branch: Branch) -> Any:
        return conn.execute(
            text(
                """
                INSERT INTO conversation.branches (
                    branch_id, conversation_id, tenant_id, name, runtime_thread_id,
                    parent_branch_id, fork_from_node_id, head_node_id, is_default
                )
                VALUES (:bid, :cid, :tid, :name, :rtid, :pbid, :fnode, :hnode, :isdef)
                RETURNING branch_id, conversation_id, tenant_id, name, runtime_thread_id,
                          parent_branch_id, fork_from_node_id, head_node_id, is_default, archived, created_at, updated_at
                """
            ),
            {
                "bid": branch.branch_id,
                "cid": branch.conversation_id,
                "tid": branch.tenant_id,
                "name": branch.name,
                "rtid": branch.runtime_thread_id,
                "pbid": branch.parent_branch_id,
                "fnode": branch.fork_from_node_id,
                "hnode": branch.head_node_id,
                "isdef": branch.is_default,
            },
        ).mappings().one()

    def get_conversation(self, ctx: TenantContext, conversation_id: str) -> Conversation | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    "SELECT conversation_id, tenant_id, workspace_id, project_id, owner_principal_id, "
                    "title, default_branch_id, model_id, permission_mode, status, "
                    "memory_global_read, memory_global_write, memory_archive_recall, memory_project_enabled, "
                    "created_at, updated_at "
                    "FROM conversation.conversations "
                    "WHERE conversation_id = :cid AND status != 'deleted'"
                ),
                {"cid": conversation_id},
            ).mappings().first()
        return self._to_conv(row) if row else None

    def list_conversations(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        limit: int = 50,
        include_archived: bool = False,
    ) -> list[Conversation]:
        status_clause = "status != 'deleted'" if include_archived else "status = 'active'"
        with self._db.tenant_transaction(ctx) as conn:
            if workspace_id is not None:
                rows = conn.execute(
                    text(
                        "SELECT conversation_id, tenant_id, workspace_id, project_id, owner_principal_id, "
                        "title, default_branch_id, model_id, permission_mode, status, "
                        "memory_global_read, memory_global_write, memory_archive_recall, memory_project_enabled, "
                        "created_at, updated_at "
                        f"FROM conversation.conversations WHERE workspace_id = :wid AND {status_clause} "
                        "ORDER BY updated_at DESC LIMIT :lim"
                    ),
                    {"wid": workspace_id, "lim": limit},
                ).mappings().all()
            else:
                rows = conn.execute(
                    text(
                        "SELECT conversation_id, tenant_id, workspace_id, project_id, owner_principal_id, "
                        "title, default_branch_id, model_id, permission_mode, status, "
                        "memory_global_read, memory_global_write, memory_archive_recall, memory_project_enabled, "
                        "created_at, updated_at "
                        f"FROM conversation.conversations WHERE {status_clause} "
                        "ORDER BY updated_at DESC LIMIT :lim"
                    ),
                    {"lim": limit},
                ).mappings().all()
        return [self._to_conv(r) for r in rows]

    def update_conversation_title(self, ctx: TenantContext, conversation_id: str, title: str) -> None:
        with self._db.tenant_transaction(ctx) as conn:
            conn.execute(
                text(
                    "UPDATE conversation.conversations SET title = :title, updated_at = NOW() "
                    "WHERE conversation_id = :cid AND status != 'deleted'"
                ),
                {"title": title, "cid": conversation_id},
            )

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
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"UPDATE conversation.conversations SET {', '.join(sets)} "
                    "WHERE conversation_id = :cid AND status != 'deleted' "
                    "RETURNING conversation_id, tenant_id, workspace_id, project_id, owner_principal_id, "
                    "          title, default_branch_id, model_id, permission_mode, status, "
                    "          memory_global_read, memory_global_write, memory_archive_recall, memory_project_enabled, "
                    "          created_at, updated_at"
                ),
                params,
            ).mappings().one()
        return self._to_conv(row)

    def delete_conversation(self, ctx: TenantContext, conversation_id: str) -> None:
        with self._db.tenant_transaction(ctx) as conn:
            conn.execute(
                text(
                    "UPDATE conversation.conversations SET status = 'deleted', updated_at = NOW() "
                    "WHERE conversation_id = :cid AND status != 'deleted'"
                ),
                {"cid": conversation_id},
            )

    def update_conversation_memory_policy(
        self, ctx: TenantContext, conversation_id: str, policy: MemoryPolicy
    ) -> Conversation:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    "UPDATE conversation.conversations "
                    "SET memory_global_read = :mg_read, memory_global_write = :mg_write, "
                    "    memory_archive_recall = :m_arch, memory_project_enabled = :m_proj, "
                    "    updated_at = NOW() "
                    "WHERE conversation_id = :cid "
                    "RETURNING conversation_id, tenant_id, workspace_id, project_id, owner_principal_id, "
                    "          title, default_branch_id, model_id, permission_mode, status, "
                    "          memory_global_read, memory_global_write, memory_archive_recall, memory_project_enabled, "
                    "          created_at, updated_at"
                ),
                {
                    "cid": conversation_id,
                    "mg_read": policy.global_read,
                    "mg_write": policy.global_write,
                    "m_arch": policy.archive_recall,
                    "m_proj": policy.project_memory,
                },
            ).mappings().one()
        return self._to_conv(row)

    def get_branch(self, ctx: TenantContext, branch_id: str) -> Branch | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    "SELECT branch_id, conversation_id, tenant_id, name, runtime_thread_id, "
                    "parent_branch_id, fork_from_node_id, head_node_id, is_default, archived, created_at, updated_at "
                    "FROM conversation.branches WHERE branch_id = :bid"
                ),
                {"bid": branch_id},
            ).mappings().first()
        return self._to_branch(row) if row else None

    def list_branches(self, ctx: TenantContext, conversation_id: str) -> list[Branch]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    "SELECT branch_id, conversation_id, tenant_id, name, runtime_thread_id, "
                    "parent_branch_id, fork_from_node_id, head_node_id, is_default, archived, created_at, updated_at "
                    "FROM conversation.branches WHERE conversation_id = :cid ORDER BY created_at ASC"
                ),
                {"cid": conversation_id},
            ).mappings().all()
        return [self._to_branch(r) for r in rows]

    def append_message(
        self,
        ctx: TenantContext,
        message: MessageNode,
        *,
        expected_fencing_token: int | None = None,
    ) -> MessageNode:
        att_json = json.dumps(
            [
                {
                    "file_id": a.file_id,
                    "filename": a.filename,
                    "content_type": a.content_type,
                    "size_bytes": a.size_bytes,
                }
                for a in message.attachments
            ],
            ensure_ascii=False,
        )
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
                locked = {key: _lock_branch(conn, key) for key in sorted(heads)}
                existing = conn.execute(text("""
                    SELECT * FROM conversation.message_nodes WHERE node_id = :id AND branch_id = :branch
                """), {"id": message.node_id, "branch": message.branch_id}).mappings().first()
                if existing:
                    return self._to_msg(existing)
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
            row = conn.execute(
                text(
                    """
                    INSERT INTO conversation.message_nodes (
                        node_id, conversation_id, branch_id, tenant_id,
                        parent_node_id, role, content, attachments, run_id, source_heads, file_snapshot
                    )
                    VALUES (:nid, :cid, :bid, :tid, :pnid, :role, :content, CAST(:att AS jsonb), :rid,
                            CAST(:sources AS jsonb), CAST(:snapshot AS jsonb))
                    RETURNING node_id, conversation_id, branch_id, tenant_id,
                              parent_node_id, role, content, attachments, run_id, source_heads, file_snapshot, created_at
                    """
                ),
                {
                    "nid": message.node_id,
                    "cid": message.conversation_id,
                    "bid": message.branch_id,
                    "tid": message.tenant_id,
                    "pnid": message.parent_node_id,
                    "role": message.role,
                    "content": message.content,
                    "att": att_json,
                    "sources": json.dumps(dict(message.source_heads)),
                    "snapshot": json.dumps(dict(message.file_snapshot or {})),
                    "rid": message.run_id,
                },
            ).mappings().one()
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
        return self._to_msg(row)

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
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    """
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
                    """
                ),
                {"bid": branch_id, "lim": limit},
            ).mappings().all()
        return [self._to_msg(r) for r in rows]

    @staticmethod
    def _to_conv(r: Any) -> Conversation:
        return Conversation(
            conversation_id=r["conversation_id"],
            tenant_id=r["tenant_id"],
            workspace_id=r["workspace_id"],
            project_id=r["project_id"],
            owner_principal_id=r["owner_principal_id"],
            title=r["title"],
            default_branch_id=r["default_branch_id"],
            model_id=r["model_id"],
            permission_mode=r["permission_mode"],
            memory_policy=MemoryPolicy(
                global_read=bool(r.get("memory_global_read", True)),
                global_write=bool(r.get("memory_global_write", True)),
                archive_recall=bool(r.get("memory_archive_recall", True)),
                project_memory=bool(r.get("memory_project_enabled", True)),
                base_library_search=True,
            ),
            status=r["status"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    @staticmethod
    def _to_branch(r: Any) -> Branch:
        return Branch(
            branch_id=r["branch_id"],
            conversation_id=r["conversation_id"],
            tenant_id=r["tenant_id"],
            name=r["name"],
            runtime_thread_id=r["runtime_thread_id"],
            parent_branch_id=r["parent_branch_id"],
            fork_from_node_id=r["fork_from_node_id"],
            head_node_id=r["head_node_id"],
            is_default=r["is_default"],
            archived=r["archived"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    @staticmethod
    def _to_msg(r: Any) -> MessageNode:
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
        return MessageNode(
            node_id=r["node_id"],
            conversation_id=r["conversation_id"],
            branch_id=r["branch_id"],
            tenant_id=r["tenant_id"],
            parent_node_id=r["parent_node_id"],
            role=r["role"],
            content=r["content"],
            attachments=atts,
            file_snapshot=r["file_snapshot"],
            source_heads=r["source_heads"],
            run_id=r["run_id"],
            created_at=r["created_at"],
        )


class PostgresRunRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def input_message(self, ctx: TenantContext, run_id: str) -> MessageNode:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(text("""
                SELECT * FROM conversation.message_nodes WHERE run_id=:run AND role='user'
            """), {"run": run_id}).mappings().one()
            return PostgresConversationRepository._to_msg(row)

    def get_command(self, ctx: TenantContext, run_id: str, command_id: str) -> RunCommand:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(text("""
                SELECT * FROM runtime.run_commands
                WHERE run_id=:run AND command_id=:cmd AND status='accepted'
            """), {"run": run_id, "cmd": command_id}).mappings().one()
            return self._to_cmd(row)

    def quarantine(self, ctx: TenantContext, run_id: str, revision: str) -> bool:
        # A disconnected worker might still own live processes. Retain the branch reservation.
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(text("""
                UPDATE runtime.runs SET status='CLEANUP_PENDING', updated_at=NOW(),
                    error_message='执行连接中断，等待核实运行状态'
                WHERE run_id=:run AND principal_id=:owner AND completed_at IS NULL
                AND ((status IN ('PREPARING','RUNNING') AND COALESCE(turn_revision, updated_at)=CAST(:rev AS timestamptz))
                  OR (status IN ('QUEUED','RECOVERING') AND updated_at=CAST(:rev AS timestamptz)))
            """), {"run": run_id, "owner": ctx.principal_id, "rev": revision})
            return int(res.rowcount or 0) == 1

    def list_reconciliation_candidates(
        self,
        ctx: TenantContext,
        *,
        stale_after_seconds: int = 20,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """List orphaned queued/recovering runs and expired-lease preparing/running runs under tenant RLS."""
        with self._db.tenant_transaction(ctx) as conn:
            orphans = [
                dict(row)
                for row in conn.execute(
                    text(
                        """
                        SELECT r.run_id, r.tenant_id, r.principal_id, r.updated_at,
                               (SELECT c.command_id FROM runtime.run_commands c
                                WHERE c.run_id = r.run_id AND c.status = 'accepted'
                                  AND c.command_type IN ('approve_tool', 'reject_tool', 'decide_tools', 'continue')
                                ORDER BY c.created_at DESC LIMIT 1) AS pending_cmd
                        FROM runtime.runs r
                        LEFT JOIN runtime.run_leases l
                          ON l.tenant_id = r.tenant_id AND l.thread_id = r.runtime_thread_id
                        WHERE r.status IN ('QUEUED', 'RECOVERING')
                          AND r.completed_at IS NULL
                          AND r.updated_at <= NOW() - make_interval(secs => :stale)
                          AND (l.expires_at IS NULL OR l.expires_at <= NOW())
                        ORDER BY r.updated_at ASC
                        LIMIT 20
                        """
                    ),
                    {"stale": stale_after_seconds},
                ).mappings()
            ]
            expired_active = [
                dict(row)
                for row in conn.execute(
                    text(
                        """
                        SELECT r.run_id, r.turn_revision, r.updated_at
                        FROM runtime.runs r
                        LEFT JOIN runtime.run_leases l
                          ON l.tenant_id = r.tenant_id AND l.thread_id = r.runtime_thread_id
                        WHERE r.status IN ('PREPARING', 'RUNNING')
                          AND r.completed_at IS NULL
                          AND r.updated_at <= NOW() - make_interval(secs => :stale)
                          AND (l.expires_at IS NULL OR l.expires_at <= NOW())
                        ORDER BY r.updated_at ASC
                        LIMIT 20
                        """
                    ),
                    {"stale": stale_after_seconds},
                ).mappings()
            ]
        return orphans, expired_active

    def controls(self, ctx: TenantContext, run_id: str) -> list[RunCommand]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(text("""
                SELECT * FROM runtime.run_commands WHERE run_id=:run AND status='accepted'
                AND command_type IN ('cancel','pause','steer','follow_up') ORDER BY created_at
            """), {"run": run_id}).mappings()
            return [self._to_cmd(row) for row in rows]

    def create_run(self, ctx: TenantContext, run: RunRecord) -> RunRecord:
        with self._db.tenant_transaction(ctx) as conn:
            if _lock_branch(conn, run.branch_id)["archived"]:
                raise RunConflictError("Branch is archived")
            row = conn.execute(
                text(
                    """
                    INSERT INTO runtime.runs (
                        run_id, tenant_id, principal_id, conversation_id, branch_id,
                        runtime_thread_id, status, model_id, permission_mode, reasoning_effort, skill_versions, knowledge_space_id, prompt_text
                    )
                    VALUES (:rid, :tid, :pid, :cid, :bid, :rtid, :status, :mid, :pmode, :effort, CAST(:skills AS jsonb), :knowledge, :prompt)
                    ON CONFLICT (tenant_id, branch_id)
                    WHERE status NOT IN ('COMPLETED', 'CANCELLED', 'FAILED') DO NOTHING
                    RETURNING run_id, tenant_id, principal_id, conversation_id, branch_id,
                              runtime_thread_id, status, model_id, permission_mode, reasoning_effort, skill_versions, knowledge_space_id, prompt_text,
                              output_text, error_message, pending_interaction,
                              created_at, started_at, completed_at, updated_at
                    """
                ),
                {
                    "rid": run.run_id,
                    "tid": run.tenant_id,
                    "pid": run.principal_id,
                    "cid": run.conversation_id,
                    "bid": run.branch_id,
                    "rtid": run.runtime_thread_id,
                    "status": run.status.value,
                    "mid": run.model_id,
                    "pmode": run.permission_mode,
                    "effort": run.reasoning_effort,
                    "skills": json.dumps(dict(run.skill_versions)),
                    "knowledge": run.knowledge_space_id,
                    "prompt": run.prompt_text,
                },
            ).mappings().one_or_none()
            if row is None:
                raise RunConflictError("This branch already has an active run")
        return self._to_run(row)

    def get_run(self, ctx: TenantContext, run_id: str) -> RunRecord | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    "SELECT run_id, tenant_id, principal_id, conversation_id, branch_id, "
                    "runtime_thread_id, status, model_id, permission_mode, reasoning_effort, skill_versions, knowledge_space_id, prompt_text, "
                    "output_text, error_message, pending_interaction, "
                    "created_at, started_at, completed_at, updated_at "
                    "FROM runtime.runs WHERE run_id = :rid"
                ),
                {"rid": run_id},
            ).mappings().first()
        return self._to_run(row) if row else None

    def list_runs_for_branch(self, ctx: TenantContext, branch_id: str, *, limit: int = 50) -> list[RunRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    "SELECT run_id, tenant_id, principal_id, conversation_id, branch_id, "
                    "runtime_thread_id, status, model_id, permission_mode, reasoning_effort, skill_versions, knowledge_space_id, prompt_text, "
                    "output_text, error_message, pending_interaction, "
                    "created_at, started_at, completed_at, updated_at "
                    "FROM runtime.runs WHERE branch_id = :bid ORDER BY created_at DESC LIMIT :lim"
                ),
                {"bid": branch_id, "lim": limit},
            ).mappings().all()
        return [self._to_run(r) for r in rows]

    def update_run_state(
        self,
        ctx: TenantContext,
        run_id: str,
        *,
        status: PlatformRunStatus,
        output_text: str | None = None,
        error_message: str | None = None,
        pending_interaction: Any = None,
        started: bool = False,
        completed: bool = False,
        expected: RunRecord | None = None,
        fencing_token: int | None = None,
        claim_fencing_token: int | None = None,
    ) -> RunRecord | None:
        pending_json = (
            json.dumps(dict(pending_interaction), ensure_ascii=False, default=str)
            if pending_interaction is not None
            else None
        )
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    UPDATE runtime.runs
                    SET status = :status,
                        turn_revision = CASE WHEN :started THEN updated_at ELSE turn_revision END,
                        fencing_token = CASE
                            WHEN CAST(:claim_ftok AS bigint) IS NOT NULL THEN CAST(:claim_ftok AS bigint)
                            ELSE fencing_token
                        END,
                        output_text = COALESCE(:out, output_text),
                        error_message = :err,
                        pending_interaction = CAST(:pending AS jsonb),
                        started_at = CASE WHEN :started AND started_at IS NULL THEN NOW() ELSE started_at END,
                        completed_at = CASE WHEN :completed THEN NOW() ELSE completed_at END,
                        updated_at = NOW()
                    WHERE run_id = :rid AND completed_at IS NULL AND status <> 'CLEANUP_PENDING'
                      AND (CAST(:previous AS text) IS NULL OR
                           (status = :previous AND updated_at = :revision))
                      AND (CAST(:claim_ftok AS bigint) IS NULL OR fencing_token <= CAST(:claim_ftok AS bigint))
                      AND (CAST(:ftok AS bigint) IS NULL OR fencing_token = CAST(:ftok AS bigint))
                    RETURNING run_id, tenant_id, principal_id, conversation_id, branch_id,
                              runtime_thread_id, status, model_id, permission_mode, reasoning_effort, skill_versions, knowledge_space_id, prompt_text,
                              output_text, error_message, pending_interaction,
                              created_at, started_at, completed_at, updated_at
                    """
                ),
                {
                    "rid": run_id,
                    "status": status.value,
                    "out": output_text,
                    "err": error_message,
                    "pending": pending_json,
                    "started": started,
                    "completed": completed,
                    "previous": expected.status.value if expected else None,
                    "revision": expected.updated_at if expected else None,
                    "ftok": fencing_token,
                    "claim_ftok": claim_fencing_token,
                },
            ).mappings().first()
        return self._to_run(row) if row else None

    def get_connector_calls(self, ctx: TenantContext, run_id: str) -> dict[str, int]:
        with self._db.tenant_transaction(ctx) as conn:
            raw = conn.execute(
                text("SELECT connector_calls FROM runtime.runs WHERE run_id = :rid"),
                {"rid": run_id},
            ).scalar()
        if not isinstance(raw, dict):
            return {}
        return {str(k): int(v) for k, v in raw.items() if isinstance(v, int)}

    def increment_connector_call(self, ctx: TenantContext, run_id: str, capability_id: str, *, limit: int) -> tuple[bool, int]:
        """Atomically consume 1 call from persisted per-run connector budget (survives worker restart)."""
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text("SELECT connector_calls FROM runtime.runs WHERE run_id = :rid FOR UPDATE"),
                {"rid": run_id},
            ).first()
            if row is None:
                return False, 0
            counts = dict(row[0] or {}) if isinstance(row[0], dict) else {}
            used = int(counts.get(capability_id, 0))
            if used >= limit:
                return False, 0
            used += 1
            counts[capability_id] = used
            conn.execute(
                text("UPDATE runtime.runs SET connector_calls = CAST(:counts AS jsonb) WHERE run_id = :rid"),
                {"rid": run_id, "counts": json.dumps(counts)},
            )
            return True, max(0, limit - used)

    def append_event(self, ctx: TenantContext, event: PresentationEvent) -> None:
        with self._db.tenant_transaction(ctx) as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO runtime.run_events (
                        event_id, sequence, run_id, tenant_id, conversation_id,
                        branch_id, schema_version, event_type, payload
                    )
                    VALUES (:eid, :seq, :rid, :tid, :cid, :bid, :sv, :etype, CAST(:payload AS jsonb))
                    """
                ),
                {
                    "eid": event.event_id,
                    "seq": event.sequence,
                    "rid": event.run_id,
                    "tid": event.tenant_id,
                    "cid": event.conversation_id,
                    "bid": event.branch_id,
                    "sv": event.schema_version,
                    "etype": event.event_type.value,
                    "payload": json.dumps(dict(event.payload), ensure_ascii=False, default=str),
                },
            )

    def list_events(
        self,
        ctx: TenantContext,
        run_id: str,
        *,
        after_sequence: int = 0,
        limit: int = 500,
    ) -> list[PresentationEvent]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    "SELECT event_id, sequence, run_id, tenant_id, conversation_id, branch_id, "
                    "schema_version, event_type, payload, created_at "
                    "FROM runtime.run_events "
                    "WHERE run_id = :rid AND sequence > :after "
                    "ORDER BY sequence ASC LIMIT :lim"
                ),
                {"rid": run_id, "after": after_sequence, "lim": limit},
            ).mappings().all()
        return [
            PresentationEvent(
                event_id=r["event_id"],
                sequence=int(r["sequence"]),
                schema_version=r["schema_version"],
                tenant_id=r["tenant_id"],
                conversation_id=r["conversation_id"],
                branch_id=r["branch_id"],
                run_id=r["run_id"],
                event_type=PresentationEventType(r["event_type"]),
                payload=dict(r["payload"] or {}),
                timestamp=r["created_at"],
            )
            for r in rows
        ]

    def get_last_sequence(self, ctx: TenantContext, run_id: str) -> int:
        with self._db.tenant_transaction(ctx) as conn:
            val = conn.execute(
                text("SELECT COALESCE(MAX(sequence), 0) FROM runtime.run_events WHERE run_id = :rid"),
                {"rid": run_id},
            ).scalar()
        return int(val or 0)

    def record_command(self, ctx: TenantContext, command: RunCommand) -> tuple[RunCommand, bool]:
        with self._db.tenant_transaction(ctx) as conn:
            inserted = conn.execute(
                text(
                    """
                    INSERT INTO runtime.run_commands (
                        command_id, run_id, tenant_id, principal_id,
                        idempotency_key, command_type, payload, status
                    )
                    VALUES (:cid, :rid, :tid, :pid, :ikey, :ctype, CAST(:payload AS jsonb), :status)
                    ON CONFLICT (run_id, idempotency_key) DO NOTHING
                    RETURNING command_id, run_id, tenant_id, principal_id,
                              idempotency_key, command_type, payload, status, created_at, processed_at
                    """
                ),
                {
                    "cid": command.command_id,
                    "rid": command.run_id,
                    "tid": command.tenant_id,
                    "pid": command.principal_id,
                    "ikey": command.idempotency_key,
                    "ctype": command.command_type.value,
                    "payload": json.dumps(dict(command.payload), ensure_ascii=False, default=str),
                    "status": command.status,
                },
            ).mappings().first()
            if inserted is not None:
                return self._to_cmd(inserted), True
            existing = conn.execute(
                text(
                    "SELECT command_id, run_id, tenant_id, principal_id, "
                    "idempotency_key, command_type, payload, status, created_at, processed_at "
                    "FROM runtime.run_commands WHERE run_id = :rid AND idempotency_key = :ikey"
                ),
                {"rid": command.run_id, "ikey": command.idempotency_key},
            ).mappings().one()
        return self._to_cmd(existing), False

    def mark_command_processed(self, ctx: TenantContext, command_id: str, *, status: str = "processed") -> None:
        with self._db.tenant_transaction(ctx) as conn:
            conn.execute(
                text(
                    "UPDATE runtime.run_commands SET status = :st, processed_at = NOW() "
                    "WHERE command_id = :cid"
                ),
                {"st": status, "cid": command_id},
            )

    @staticmethod
    def _to_run(r: Any) -> RunRecord:
        return RunRecord(
            run_id=r["run_id"],
            tenant_id=r["tenant_id"],
            principal_id=r["principal_id"],
            conversation_id=r["conversation_id"],
            branch_id=r["branch_id"],
            runtime_thread_id=r["runtime_thread_id"],
            status=PlatformRunStatus(r["status"]),
            model_id=r["model_id"],
            permission_mode=r["permission_mode"],
            reasoning_effort=r["reasoning_effort"],
            skill_versions=r["skill_versions"],
            knowledge_space_id=r["knowledge_space_id"],
            prompt_text=r["prompt_text"],
            output_text=r["output_text"],
            error_message=r["error_message"],
            pending_interaction=dict(r["pending_interaction"]) if r["pending_interaction"] else None,
            created_at=r["created_at"],
            started_at=r["started_at"],
            completed_at=r["completed_at"],
            updated_at=r["updated_at"],
        )

    @staticmethod
    def _to_cmd(r: Any) -> RunCommand:
        return RunCommand(
            command_id=r["command_id"],
            run_id=r["run_id"],
            tenant_id=r["tenant_id"],
            principal_id=r["principal_id"],
            idempotency_key=r["idempotency_key"],
            command_type=RunCommandType(r["command_type"]),
            payload=dict(r["payload"] or {}),
            status=r["status"],
            created_at=r["created_at"],
            processed_at=r["processed_at"],
        )


class PostgresFileRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def create_file(self, ctx: TenantContext, stored_file: StoredFile) -> StoredFile:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO artifact.files (
                        file_id, tenant_id, workspace_id, owner_principal_id, filename,
                        content_type, size_bytes, sha256, object_key, source, status
                    )
                    VALUES (:fid, :tid, :wid, :owner, :fname, :ct, :sz, :sha, :okey, :src, :st)
                    RETURNING file_id, tenant_id, workspace_id, owner_principal_id, filename,
                              content_type, size_bytes, sha256, object_key, source, status, created_at
                    """
                ),
                {
                    "fid": stored_file.file_id,
                    "tid": stored_file.tenant_id,
                    "wid": stored_file.workspace_id,
                    "owner": stored_file.owner_principal_id,
                    "fname": stored_file.filename,
                    "ct": stored_file.content_type,
                    "sz": stored_file.size_bytes,
                    "sha": stored_file.sha256,
                    "okey": stored_file.object_key,
                    "src": stored_file.source,
                    "st": stored_file.status,
                },
            ).mappings().one()
        return self._to_file(row)

    def get_file(self, ctx: TenantContext, file_id: str) -> StoredFile | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    "SELECT file_id, tenant_id, workspace_id, owner_principal_id, filename, "
                    "content_type, size_bytes, sha256, object_key, source, status, created_at "
                    "FROM artifact.files WHERE file_id = :fid"
                ),
                {"fid": file_id},
            ).mappings().first()
        return self._to_file(row) if row else None

    def list_files(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        query: str | None = None,
        limit: int = 100,
    ) -> list[StoredFile]:
        clauses = ["status = 'ready'", "workspace_id IN (SELECT workspace_id FROM identity.workspaces)"]
        params: dict[str, Any] = {"lim": limit}
        if workspace_id is not None:
            clauses.append("workspace_id = :wid")
            params["wid"] = workspace_id
        if query:
            clauses.append("filename ILIKE :q")
            params["q"] = f"%{query.strip()}%"
        where_sql = " AND ".join(clauses)
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    f"SELECT file_id, tenant_id, workspace_id, owner_principal_id, filename, "
                    f"content_type, size_bytes, sha256, object_key, source, status, created_at "
                    f"FROM artifact.files WHERE {where_sql} ORDER BY created_at DESC LIMIT :lim"
                ),
                params,
            ).mappings().all()
        return [self._to_file(r) for r in rows]

    def list_project_file_ids(self, ctx: TenantContext, project_id: str, *, limit: int = 30) -> list[str]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    "SELECT file_id FROM artifact.files "
                    "WHERE project_id = :pid AND status = 'ready' "
                    "ORDER BY created_at DESC LIMIT :lim"
                ),
                {"pid": project_id, "lim": limit},
            ).scalars().all()
        return [str(r) for r in rows]

    def mark_deleted(self, ctx: TenantContext, file_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text("UPDATE artifact.files SET status = 'deleted' WHERE file_id = :fid"),
                {"fid": file_id},
            )
        return res.rowcount == 1

    @staticmethod
    def _to_file(r: Any) -> StoredFile:
        return StoredFile(
            file_id=r["file_id"],
            tenant_id=r["tenant_id"],
            workspace_id=r["workspace_id"],
            owner_principal_id=r["owner_principal_id"],
            filename=r["filename"],
            content_type=r["content_type"],
            size_bytes=int(r["size_bytes"]),
            sha256=r["sha256"],
            object_key=r["object_key"],
            source=r["source"],
            status=r["status"],
            created_at=r["created_at"],
        )


class PostgresArtifactRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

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
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    "SELECT artifact_id, tenant_id, workspace_id, conversation_id, branch_id, "
                    "run_id, owner_principal_id, filename, relative_path, content_type, "
                    "latest_version, created_at, updated_at "
                    "FROM artifact.artifacts WHERE artifact_id = :aid"
                ),
                {"aid": artifact_id},
            ).mappings().first()
        return self._to_artifact(row) if row else None

    def list_artifacts(
        self,
        ctx: TenantContext,
        *,
        conversation_id: str | None = None,
        branch_id: str | None = None,
    ) -> list[Artifact]:
        clauses: list[str] = []
        params: dict[str, Any] = {}
        if conversation_id is not None:
            clauses.append("conversation_id = :cid")
            params["cid"] = conversation_id
        if branch_id is not None:
            clauses.append("branch_id = :bid")
            params["bid"] = branch_id
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    f"SELECT artifact_id, tenant_id, workspace_id, conversation_id, branch_id, "
                    f"run_id, owner_principal_id, filename, relative_path, content_type, "
                    f"latest_version, created_at, updated_at "
                    f"FROM artifact.artifacts {where_sql} ORDER BY updated_at DESC"
                ),
                params,
            ).mappings().all()
        return [self._to_artifact(r) for r in rows]

    def list_versions(self, ctx: TenantContext, artifact_id: str) -> list[ArtifactVersion]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    "SELECT version_id, artifact_id, tenant_id, version_number, file_id, "
                    "size_bytes, sha256, object_key, preview_object_key, preview_content_type, created_at "
                    "FROM artifact.artifact_versions WHERE artifact_id = :aid ORDER BY version_number DESC"
                ),
                {"aid": artifact_id},
            ).mappings().all()
        return [self._to_version(r) for r in rows]

    def get_latest_version(self, ctx: TenantContext, artifact_id: str) -> ArtifactVersion | None:
        versions = self.list_versions(ctx, artifact_id)
        return versions[0] if versions else None

    @staticmethod
    def _to_artifact(r: Any) -> Artifact:
        return Artifact(
            artifact_id=r["artifact_id"],
            tenant_id=r["tenant_id"],
            workspace_id=r["workspace_id"],
            conversation_id=r["conversation_id"],
            branch_id=r["branch_id"],
            run_id=r["run_id"],
            owner_principal_id=r["owner_principal_id"],
            filename=r["filename"],
            relative_path=r["relative_path"],
            content_type=r["content_type"],
            latest_version=int(r["latest_version"]),
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )

    @staticmethod
    def _to_version(r: Any) -> ArtifactVersion:
        return ArtifactVersion(
            version_id=r["version_id"],
            artifact_id=r["artifact_id"],
            tenant_id=r["tenant_id"],
            version_number=int(r["version_number"]),
            file_id=r["file_id"],
            size_bytes=int(r["size_bytes"]),
            sha256=r["sha256"],
            object_key=r["object_key"],
            preview_object_key=r["preview_object_key"],
            preview_content_type=r["preview_content_type"],
            created_at=r["created_at"],
        )
