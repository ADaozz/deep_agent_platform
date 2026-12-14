"""PostgreSQL RLS-enforced repository adapter for Sprint F4 Group Collaboration."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.groups import (
    GroupAgentRecord,
    GroupMemberRecord,
    GroupMessageMeta,
    GroupMessageReaction,
    GroupReactorKind,
    GroupRecord,
    GroupTaskRecord,
    GroupTaskStatus,
)
from packages.platform_core.domain.identity import ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext


def _to_group(row: Any) -> GroupRecord:
    return GroupRecord(
        group_id=row["group_id"],
        tenant_id=row["tenant_id"],
        workspace_id=row["workspace_id"],
        conversation_id=row["conversation_id"],
        default_branch_id=row["default_branch_id"],
        name=row["name"],
        description=row["description"] or "",
        default_agent_id=row["default_agent_id"],
        knowledge_space_ids=list(row["knowledge_space_ids"] or []),
        connector_ids=list(row["connector_ids"] or []),
        max_collab_rounds=int(row["max_collab_rounds"]),
        max_concurrency=int(row["max_concurrency"]),
        max_delegation_depth=int(row["max_delegation_depth"]),
        token_budget=int(row["token_budget"]),
        archived=bool(row["archived"]),
        created_by=row["created_by"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        scope=str(row.get("scope") or "organization"),
        project_id=row.get("project_id"),
    )


def _to_member(row: Any) -> GroupMemberRecord:
    return GroupMemberRecord(
        group_id=row["group_id"],
        tenant_id=row["tenant_id"],
        principal_id=row["principal_id"],
        role=row["role"],
        joined_at=row["joined_at"],
        display_name=row.get("display_name") or "",
        email=row.get("email") or "",
    )


def _to_agent(row: Any) -> GroupAgentRecord:
    return GroupAgentRecord(
        agent_id=row["agent_id"],
        tenant_id=row["tenant_id"],
        group_id=row["group_id"],
        name=row["name"],
        avatar=row["avatar"] or "bot",
        role_description=row["role_description"] or "",
        model_id=row["model_id"] or "default",
        skill_ids=list(row["skill_ids"] or []),
        connector_ids=list(row["connector_ids"] or []),
        knowledge_space_ids=list(row["knowledge_space_ids"] or []),
        max_tokens=int(row["max_tokens"]),
        is_default=bool(row["is_default"]),
        enabled=bool(row["enabled"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _to_task(row: Any) -> GroupTaskRecord:
    return GroupTaskRecord(
        task_id=row["task_id"],
        tenant_id=row["tenant_id"],
        group_id=row["group_id"],
        trigger_message_id=row["trigger_message_id"],
        initiator_principal_id=row["initiator_principal_id"],
        owner_agent_id=row["owner_agent_id"],
        parent_task_id=row["parent_task_id"],
        status=row["status"],
        round_count=int(row["round_count"]),
        delegation_depth=int(row["delegation_depth"]),
        max_rounds=int(row["max_rounds"]),
        max_depth=int(row["max_depth"]),
        run_id=row["run_id"],
        error_message=row["error_message"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _to_meta(row: Any) -> GroupMessageMeta:
    return GroupMessageMeta(
        node_id=row["node_id"],
        tenant_id=row["tenant_id"],
        group_id=row["group_id"],
        sender_kind=row["sender_kind"],
        sender_id=row["sender_id"],
        sender_name=row["sender_name"],
        sender_avatar=row["sender_avatar"] or "",
        reply_to_node_id=row["reply_to_node_id"],
        mentions=list(row["mentions"] or []),
        proactive=bool(row["proactive"]),
        created_at=row["created_at"],
    )


def _to_reaction(row: Any) -> GroupMessageReaction:
    return GroupMessageReaction(
        group_id=row["group_id"],
        node_id=row["node_id"],
        tenant_id=row["tenant_id"],
        reactor_kind=row["reactor_kind"],
        reactor_id=row["reactor_id"],
        reactor_name=row["reactor_name"],
        emoji=row["emoji"],
        created_at=row["created_at"],
    )


class PostgresGroupRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def create_group(self, ctx: TenantContext, group: GroupRecord) -> GroupRecord:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO collab.groups (
                        group_id, tenant_id, workspace_id, conversation_id, default_branch_id,
                        name, description, default_agent_id, knowledge_space_ids, connector_ids,
                        max_collab_rounds, max_concurrency, max_delegation_depth, token_budget,
                        archived, created_by, scope, project_id
                    ) VALUES (
                        :gid, :tid, :wid, :cid, :bid,
                        :name, :desc, :daid, CAST(:ks AS jsonb), CAST(:cs AS jsonb),
                        :mr, :mc, :md, :tb,
                        :arch, :cb, :scope, :proj_id
                    )
                    RETURNING *
                    """
                ),
                {
                    "gid": group.group_id,
                    "tid": ctx.tenant_id,
                    "wid": group.workspace_id,
                    "cid": group.conversation_id,
                    "bid": group.default_branch_id,
                    "name": group.name,
                    "desc": group.description,
                    "daid": group.default_agent_id,
                    "ks": json.dumps(group.knowledge_space_ids),
                    "cs": json.dumps(group.connector_ids),
                    "mr": group.max_collab_rounds,
                    "mc": group.max_concurrency,
                    "md": group.max_delegation_depth,
                    "tb": group.token_budget,
                    "arch": group.archived,
                    "cb": group.created_by,
                    "scope": group.scope,
                    "proj_id": group.project_id,
                },
            ).mappings().one()
            return _to_group(row)

    def get_group(self, ctx: TenantContext, group_id: str) -> GroupRecord | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text("SELECT * FROM collab.groups WHERE group_id = :gid"),
                {"gid": group_id},
            ).mappings().first()
            return _to_group(row) if row else None

    def list_groups_for_principal(self, ctx: TenantContext, *, include_archived: bool = False) -> list[GroupRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            where = "AND g.archived = false" if not include_archived else ""
            rows = conn.execute(
                text(
                    f"""
                    SELECT g.*
                    FROM collab.groups g
                    JOIN collab.group_members m ON m.group_id = g.group_id
                    WHERE m.principal_id = :pid {where}
                    ORDER BY g.updated_at DESC
                    """
                ),
                {"pid": ctx.principal_id},
            ).mappings().all()
            return [_to_group(r) for r in rows]

    def update_group(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        default_agent_id: str | None = None,
        clear_default_agent: bool = False,
        knowledge_space_ids: list[str] | None = None,
        connector_ids: list[str] | None = None,
        max_collab_rounds: int | None = None,
        max_concurrency: int | None = None,
        max_delegation_depth: int | None = None,
        token_budget: int | None = None,
        archived: bool | None = None,
    ) -> GroupRecord:
        sets = ["updated_at = NOW()"]
        params: dict[str, Any] = {"gid": group_id}
        if name is not None:
            sets.append("name = :name")
            params["name"] = name
        if description is not None:
            sets.append("description = :desc")
            params["desc"] = description
        if clear_default_agent:
            sets.append("default_agent_id = NULL")
        elif default_agent_id is not None:
            sets.append("default_agent_id = :daid")
            params["daid"] = default_agent_id
        if knowledge_space_ids is not None:
            sets.append("knowledge_space_ids = CAST(:ks AS jsonb)")
            params["ks"] = json.dumps(knowledge_space_ids)
        if connector_ids is not None:
            sets.append("connector_ids = CAST(:cs AS jsonb)")
            params["cs"] = json.dumps(connector_ids)
        if max_collab_rounds is not None:
            sets.append("max_collab_rounds = :mr")
            params["mr"] = max_collab_rounds
        if max_concurrency is not None:
            sets.append("max_concurrency = :mc")
            params["mc"] = max_concurrency
        if max_delegation_depth is not None:
            sets.append("max_delegation_depth = :md")
            params["md"] = max_delegation_depth
        if token_budget is not None:
            sets.append("token_budget = :tb")
            params["tb"] = token_budget
        if archived is not None:
            sets.append("archived = :arch")
            params["arch"] = archived

        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"UPDATE collab.groups SET {', '.join(sets)} WHERE group_id = :gid RETURNING *"),
                params,
            ).mappings().first()
            if row is None:
                raise ResourceNotFoundError(f"Group '{group_id}' not found")
            return _to_group(row)

    def add_member(self, ctx: TenantContext, member: GroupMemberRecord) -> GroupMemberRecord:
        with self._db.tenant_transaction(ctx) as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO collab.group_members (group_id, tenant_id, principal_id, role)
                    VALUES (:gid, :tid, :pid, :role)
                    ON CONFLICT (group_id, principal_id)
                    DO UPDATE SET role = EXCLUDED.role
                    """
                ),
                {"gid": member.group_id, "tid": ctx.tenant_id, "pid": member.principal_id, "role": member.role},
            )
            row = conn.execute(
                text(
                    """
                    SELECT m.*, p.display_name, p.email
                    FROM collab.group_members m
                    JOIN identity.users p ON p.principal_id = m.principal_id
                    WHERE m.group_id = :gid AND m.principal_id = :pid
                    """
                ),
                {"gid": member.group_id, "pid": member.principal_id},
            ).mappings().one()
            return _to_member(row)

    def remove_member(self, ctx: TenantContext, group_id: str, principal_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text("DELETE FROM collab.group_members WHERE group_id = :gid AND principal_id = :pid"),
                {"gid": group_id, "pid": principal_id},
            )
            return res.rowcount > 0

    def get_member(self, ctx: TenantContext, group_id: str, principal_id: str) -> GroupMemberRecord | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    SELECT m.*, p.display_name, p.email
                    FROM collab.group_members m
                    JOIN identity.users p ON p.principal_id = m.principal_id
                    WHERE m.group_id = :gid AND m.principal_id = :pid
                    """
                ),
                {"gid": group_id, "pid": principal_id},
            ).mappings().first()
            return _to_member(row) if row else None

    def list_members(self, ctx: TenantContext, group_id: str) -> list[GroupMemberRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT m.*, p.display_name, p.email
                    FROM collab.group_members m
                    JOIN identity.users p ON p.principal_id = m.principal_id
                    WHERE m.group_id = :gid
                    ORDER BY m.joined_at ASC
                    """
                ),
                {"gid": group_id},
            ).mappings().all()
            return [_to_member(r) for r in rows]

    def create_agent(self, ctx: TenantContext, agent: GroupAgentRecord) -> GroupAgentRecord:
        with self._db.tenant_transaction(ctx) as conn:
            if agent.is_default:
                conn.execute(
                    text("UPDATE collab.group_agents SET is_default = false WHERE group_id = :gid"),
                    {"gid": agent.group_id},
                )
            row = conn.execute(
                text(
                    """
                    INSERT INTO collab.group_agents (
                        agent_id, tenant_id, group_id, name, avatar, role_description,
                        model_id, skill_ids, connector_ids, knowledge_space_ids,
                        max_tokens, is_default, enabled
                    ) VALUES (
                        :aid, :tid, :gid, :name, :avatar, :role_desc,
                        :mid, CAST(:skills AS jsonb), CAST(:conns AS jsonb), CAST(:ks AS jsonb),
                        :mt, :is_def, :en
                    )
                    RETURNING *
                    """
                ),
                {
                    "aid": agent.agent_id,
                    "tid": ctx.tenant_id,
                    "gid": agent.group_id,
                    "name": agent.name,
                    "avatar": agent.avatar,
                    "role_desc": agent.role_description,
                    "mid": agent.model_id,
                    "skills": json.dumps(agent.skill_ids),
                    "conns": json.dumps(agent.connector_ids),
                    "ks": json.dumps(agent.knowledge_space_ids),
                    "mt": agent.max_tokens,
                    "is_def": agent.is_default,
                    "en": agent.enabled,
                },
            ).mappings().one()
            return _to_agent(row)

    def get_agent(self, ctx: TenantContext, agent_id: str) -> GroupAgentRecord | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text("SELECT * FROM collab.group_agents WHERE agent_id = :aid"),
                {"aid": agent_id},
            ).mappings().first()
            return _to_agent(row) if row else None

    def list_agents(self, ctx: TenantContext, group_id: str) -> list[GroupAgentRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text("SELECT * FROM collab.group_agents WHERE group_id = :gid ORDER BY created_at ASC"),
                {"gid": group_id},
            ).mappings().all()
            return [_to_agent(r) for r in rows]

    def update_agent(
        self,
        ctx: TenantContext,
        agent_id: str,
        *,
        name: str | None = None,
        avatar: str | None = None,
        role_description: str | None = None,
        model_id: str | None = None,
        skill_ids: list[str] | None = None,
        connector_ids: list[str] | None = None,
        knowledge_space_ids: list[str] | None = None,
        max_tokens: int | None = None,
        is_default: bool | None = None,
        enabled: bool | None = None,
    ) -> GroupAgentRecord:
        sets = ["updated_at = NOW()"]
        params: dict[str, Any] = {"aid": agent_id}
        if name is not None:
            sets.append("name = :name")
            params["name"] = name
        if avatar is not None:
            sets.append("avatar = :avatar")
            params["avatar"] = avatar
        if role_description is not None:
            sets.append("role_description = :rdesc")
            params["rdesc"] = role_description
        if model_id is not None:
            sets.append("model_id = :mid")
            params["mid"] = model_id
        if skill_ids is not None:
            sets.append("skill_ids = CAST(:skills AS jsonb)")
            params["skills"] = json.dumps(skill_ids)
        if connector_ids is not None:
            sets.append("connector_ids = CAST(:conns AS jsonb)")
            params["conns"] = json.dumps(connector_ids)
        if knowledge_space_ids is not None:
            sets.append("knowledge_space_ids = CAST(:ks AS jsonb)")
            params["ks"] = json.dumps(knowledge_space_ids)
        if max_tokens is not None:
            sets.append("max_tokens = :mt")
            params["mt"] = max_tokens
        if is_default is not None:
            sets.append("is_default = :is_def")
            params["is_def"] = is_default
        if enabled is not None:
            sets.append("enabled = :en")
            params["en"] = enabled

        with self._db.tenant_transaction(ctx) as conn:
            if is_default:
                cur = conn.execute(
                    text("SELECT group_id FROM collab.group_agents WHERE agent_id = :aid"),
                    {"aid": agent_id},
                ).mappings().first()
                if cur is not None:
                    conn.execute(
                        text("UPDATE collab.group_agents SET is_default = false WHERE group_id = :gid"),
                        {"gid": cur["group_id"]},
                    )
            row = conn.execute(
                text(f"UPDATE collab.group_agents SET {', '.join(sets)} WHERE agent_id = :aid RETURNING *"),
                params,
            ).mappings().first()
            if row is None:
                raise ResourceNotFoundError(f"Group agent '{agent_id}' not found")
            return _to_agent(row)

    def delete_agent(self, ctx: TenantContext, agent_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text("DELETE FROM collab.group_agents WHERE agent_id = :aid"),
                {"aid": agent_id},
            )
            return res.rowcount > 0

    def create_task(self, ctx: TenantContext, task: GroupTaskRecord) -> GroupTaskRecord:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO collab.group_tasks (
                        task_id, tenant_id, group_id, trigger_message_id, initiator_principal_id,
                        owner_agent_id, parent_task_id, status, round_count, delegation_depth,
                        max_rounds, max_depth, run_id, error_message
                    ) VALUES (
                        :tkid, :tid, :gid, :tmid, :ipid,
                        :oaid, :ptid, :st, :rc, :dd,
                        :mr, :md, :rid, :err
                    )
                    RETURNING *
                    """
                ),
                {
                    "tkid": task.task_id,
                    "tid": ctx.tenant_id,
                    "gid": task.group_id,
                    "tmid": task.trigger_message_id,
                    "ipid": task.initiator_principal_id,
                    "oaid": task.owner_agent_id,
                    "ptid": task.parent_task_id,
                    "st": task.status,
                    "rc": task.round_count,
                    "dd": task.delegation_depth,
                    "mr": task.max_rounds,
                    "md": task.max_depth,
                    "rid": task.run_id,
                    "err": task.error_message,
                },
            ).mappings().one()
            return _to_task(row)

    def update_task(
        self,
        ctx: TenantContext,
        task_id: str,
        *,
        status: GroupTaskStatus | None = None,
        round_count: int | None = None,
        run_id: str | None = None,
        error_message: str | None = None,
        if_not_cancelled: bool = False,
    ) -> GroupTaskRecord:
        sets = ["updated_at = NOW()"]
        params: dict[str, Any] = {"tkid": task_id}
        if status is not None:
            sets.append("status = :st")
            params["st"] = status
        if round_count is not None:
            sets.append("round_count = :rc")
            params["rc"] = round_count
        if run_id is not None:
            sets.append("run_id = :rid")
            params["rid"] = run_id
        if error_message is not None:
            sets.append("error_message = :err")
            params["err"] = error_message
        where_clause = "WHERE task_id = :tkid"
        if if_not_cancelled:
            where_clause += " AND status != 'CANCELLED'"
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"UPDATE collab.group_tasks SET {', '.join(sets)} {where_clause} RETURNING *"),
                params,
            ).mappings().first()
            if row is None:
                existing = conn.execute(
                    text("SELECT * FROM collab.group_tasks WHERE task_id = :tkid"),
                    {"tkid": task_id},
                ).mappings().first()
                if existing is not None:
                    return _to_task(existing)
                raise ResourceNotFoundError(f"Group task '{task_id}' not found")
            return _to_task(row)

    def get_task(self, ctx: TenantContext, task_id: str) -> GroupTaskRecord | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text("SELECT * FROM collab.group_tasks WHERE task_id = :tkid"),
                {"tkid": task_id},
            ).mappings().first()
            return _to_task(row) if row else None

    def list_tasks(self, ctx: TenantContext, group_id: str, *, limit: int = 30) -> list[GroupTaskRecord]:
        items, _ = self.list_tasks_page(ctx, group_id, limit=limit, offset=0)
        return items

    def list_tasks_page(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        limit: int = 30,
        offset: int = 0,
    ) -> tuple[list[GroupTaskRecord], bool]:
        """Return all active tasks first (on offset=0) plus paginated historical tasks."""
        safe_limit = max(1, min(100, int(limit)))
        safe_offset = max(0, int(offset))
        with self._db.tenant_transaction(ctx) as conn:
            active_rows = (
                conn.execute(
                    text(
                        "SELECT * FROM collab.group_tasks "
                        "WHERE group_id = :gid AND status IN ('RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT') "
                        "ORDER BY updated_at DESC"
                    ),
                    {"gid": group_id},
                )
                .mappings()
                .all()
                if safe_offset == 0
                else []
            )
            history_rows = (
                conn.execute(
                    text(
                        "SELECT * FROM collab.group_tasks "
                        "WHERE group_id = :gid AND status NOT IN ('RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT') "
                        "ORDER BY updated_at DESC, created_at DESC LIMIT :lim OFFSET :off"
                    ),
                    {"gid": group_id, "lim": safe_limit + 1, "off": safe_offset},
                )
                .mappings()
                .all()
            )
        has_more = len(history_rows) > safe_limit
        tasks = [_to_task(r) for r in active_rows] + [_to_task(r) for r in history_rows[:safe_limit]]
        return tasks, has_more

    def count_active_tasks(self, ctx: TenantContext, group_id: str) -> int:
        with self._db.tenant_transaction(ctx) as conn:
            val = conn.execute(
                text(
                    "SELECT COUNT(*) FROM collab.group_tasks WHERE group_id = :gid AND status IN ('RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT')"
                ),
                {"gid": group_id},
            ).scalar_one()
            return int(val or 0)

    def put_message_meta(self, ctx: TenantContext, meta: GroupMessageMeta) -> GroupMessageMeta:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO collab.message_meta (
                        node_id, tenant_id, group_id, sender_kind, sender_id,
                        sender_name, sender_avatar, reply_to_node_id, mentions, proactive
                    ) VALUES (
                        :nid, :tid, :gid, :sk, :sid,
                        :sname, :sava, :rep, CAST(:m AS jsonb), :pro
                    )
                    ON CONFLICT (node_id) DO UPDATE SET
                        sender_name = EXCLUDED.sender_name,
                        mentions = EXCLUDED.mentions
                    RETURNING *
                    """
                ),
                {
                    "nid": meta.node_id,
                    "tid": ctx.tenant_id,
                    "gid": meta.group_id,
                    "sk": meta.sender_kind,
                    "sid": meta.sender_id,
                    "sname": meta.sender_name,
                    "sava": meta.sender_avatar,
                    "rep": meta.reply_to_node_id,
                    "m": json.dumps(meta.mentions),
                    "pro": meta.proactive,
                },
            ).mappings().one()
            return _to_meta(row)

    def list_message_meta(self, ctx: TenantContext, group_id: str) -> dict[str, GroupMessageMeta]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text("SELECT * FROM collab.message_meta WHERE group_id = :gid ORDER BY created_at ASC"),
                {"gid": group_id},
            ).mappings().all()
            return {r["node_id"]: _to_meta(r) for r in rows}

    def clear_default_agents(self, ctx: TenantContext, group_id: str, *, except_agent_id: str | None = None) -> None:
        with self._db.tenant_transaction(ctx) as conn:
            if except_agent_id:
                conn.execute(
                    text(
                        """
                        UPDATE collab.group_agents
                        SET is_default = false, updated_at = NOW()
                        WHERE group_id = :gid AND agent_id <> :aid AND is_default = true
                        """
                    ),
                    {"gid": group_id, "aid": except_agent_id},
                )
            else:
                conn.execute(
                    text(
                        """
                        UPDATE collab.group_agents
                        SET is_default = false, updated_at = NOW()
                        WHERE group_id = :gid AND is_default = true
                        """
                    ),
                    {"gid": group_id},
                )

    def add_reaction(self, ctx: TenantContext, reaction: GroupMessageReaction) -> GroupMessageReaction:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO collab.message_reactions (
                        group_id, node_id, tenant_id, reactor_kind, reactor_id, reactor_name, emoji
                    ) VALUES (
                        :gid, :nid, :tid, :rk, :rid, :rname, :emoji
                    )
                    ON CONFLICT (node_id, reactor_kind, reactor_id, emoji) DO UPDATE SET
                        reactor_name = EXCLUDED.reactor_name
                    RETURNING *
                    """
                ),
                {
                    "gid": reaction.group_id,
                    "nid": reaction.node_id,
                    "tid": ctx.tenant_id,
                    "rk": reaction.reactor_kind,
                    "rid": reaction.reactor_id,
                    "rname": reaction.reactor_name,
                    "emoji": reaction.emoji,
                },
            ).mappings().one()
            return _to_reaction(row)

    def remove_reaction(
        self,
        ctx: TenantContext,
        group_id: str,
        node_id: str,
        reactor_kind: GroupReactorKind,
        reactor_id: str,
        emoji: str,
    ) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text(
                    """
                    DELETE FROM collab.message_reactions
                    WHERE group_id = :gid
                      AND node_id = :nid
                      AND reactor_kind = :rk
                      AND reactor_id = :rid
                      AND emoji = :emoji
                    """
                ),
                {"gid": group_id, "nid": node_id, "rk": reactor_kind, "rid": reactor_id, "emoji": emoji},
            )
            return (res.rowcount or 0) > 0

    def list_reactions(self, ctx: TenantContext, group_id: str) -> dict[str, list[GroupMessageReaction]]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT * FROM collab.message_reactions
                    WHERE group_id = :gid
                    ORDER BY created_at ASC
                    """
                ),
                {"gid": group_id},
            ).mappings().all()
            grouped: dict[str, list[GroupMessageReaction]] = {}
            for r in rows:
                item = _to_reaction(r)
                grouped.setdefault(item.node_id, []).append(item)
            return grouped
