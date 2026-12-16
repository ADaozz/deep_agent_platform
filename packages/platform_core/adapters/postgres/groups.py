"""PostgreSQL RLS-enforced repository adapter for Sprint F4 Group Collaboration."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.conversations import branch_messages, insert_message, lock_branch
from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.conversations import MessageNode, RunConflictError
from packages.platform_core.domain.groups import (
    CustomRoleRecord,
    CustomTeamRecord,
    GroupActivity,
    GroupAgentRecord,
    GroupInviteRecord,
    GroupMemberRecord,
    GroupMessageMeta,
    GroupMessageReaction,
    GroupRecord,
    GroupTaskRecord,
    GroupTaskStatus,
    ReactionAction,
)
from packages.platform_core.domain.identity import ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext


def _to_group(row: Any) -> GroupRecord:
    return record(
        GroupRecord, row,
        description=row["description"] or "",
        knowledge_space_ids=list(row["knowledge_space_ids"] or []),
        connector_ids=list(row["connector_ids"] or []),
        scope=str(row.get("scope") or "organization"),
    )


def _to_member(row: Any) -> GroupMemberRecord:
    return record(
        GroupMemberRecord, row,
        display_name=row.get("display_name") or "",
        email=row.get("email") or "",
    )


def _to_agent(row: Any) -> GroupAgentRecord:
    return record(
        GroupAgentRecord, row,
        avatar=row["avatar"] or "bot",
        role_description=row["role_description"] or "",
        model_id=row["model_id"] or "default",
        skill_ids=list(row["skill_ids"] or []),
        connector_ids=list(row["connector_ids"] or []),
        knowledge_space_ids=list(row["knowledge_space_ids"] or []),
    )


def _to_task(row: Any) -> GroupTaskRecord:
    return record(
        GroupTaskRecord,
        row,
        payload=dict(row.get("payload") or {}),
    )


def _to_meta(row: Any) -> GroupMessageMeta:
    return record(
        GroupMessageMeta, row,
        sender_avatar=row["sender_avatar"] or "",
        mentions=list(row["mentions"] or []),
    )


def _to_reaction(row: Any) -> GroupMessageReaction:
    return record(GroupMessageReaction, row)


def _to_custom_role(row: Any) -> CustomRoleRecord:
    return record(
        CustomRoleRecord,
        row,
        role_description=row["role_description"] or "",
        model_id=row["model_id"] or "default",
    )


def _to_custom_team(row: Any) -> CustomTeamRecord:
    raw_members = row["member_roles"]
    return record(
        CustomTeamRecord,
        row,
        goal=row["goal"] or "",
        member_roles=list(raw_members) if isinstance(raw_members, list) else [],
        default_role_id=row["default_role_id"] or "",
    )


def _to_invite(row: Any) -> GroupInviteRecord:
    return record(
        GroupInviteRecord,
        row,
        use_count=int(row["use_count"] or 0),
        max_uses=int(row["max_uses"]) if row["max_uses"] is not None else None,
    )


def _lock_tasks(conn: Any, ctx: TenantContext, group_id: str) -> None:
    conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                 {"key": f"tasks:{ctx.tenant_id}:{group_id}"})


def _require_message(conn: Any, group_id: str, node_id: str) -> None:
    # Serialize momentary toggle requests on this target only. No 500-message history scan.
    found = conn.execute(text("""
        SELECT 1 FROM conversation.message_nodes m
        JOIN collab.groups g ON g.tenant_id=m.tenant_id AND g.conversation_id=m.conversation_id
                             AND g.default_branch_id=m.branch_id
        WHERE g.group_id=:gid AND m.node_id=:nid FOR UPDATE OF m
    """), {"gid": group_id, "nid": node_id}).first()
    if not found:
        raise ResourceNotFoundError(f"Message '{node_id}' not found in group")


class PostgresGroupRepository(PostgresRepository):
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
        with self._db.tenant_transaction(ctx, reuse_plan=True) as conn:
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

    def list_activity(self, ctx: TenantContext, group_ids: Sequence[str]) -> dict[str, GroupActivity]:
        """Project the authorized branch head only, irrespective of the length of its lineage."""
        if not group_ids:
            return {}
        with self._db.tenant_transaction(ctx, reuse_plan=True) as conn:
            rows = conn.execute(text("""
                SELECT g.group_id, members.member_count, agents.agent_count,
                       tasks.running_agent_count, tasks.waiting_action_count, latest.status AS task_status,
                       greatest(g.updated_at, latest.updated_at, n.created_at) AS last_activity_at,
                       n.content, coalesce(jsonb_array_length(n.attachments), 0) > 0 AS has_attachments,
                       meta.sender_name
                FROM collab.groups g
                JOIN LATERAL (
                    SELECT count(*) AS member_count FROM collab.group_members m
                    WHERE m.tenant_id=g.tenant_id AND m.group_id=g.group_id
                    HAVING bool_or(m.principal_id=:pid)
                ) members ON true
                CROSS JOIN LATERAL (
                    SELECT count(*) AS agent_count FROM collab.group_agents a
                    WHERE a.tenant_id=g.tenant_id AND a.group_id=g.group_id AND a.enabled
                ) agents
                CROSS JOIN LATERAL (
                    SELECT
                        (SELECT count(*) FROM collab.group_tasks t
                         WHERE t.tenant_id=g.tenant_id AND t.group_id=g.group_id
                           AND t.status IN ('QUEUED','RUNNING','WAITING_APPROVAL','WAITING_INPUT'))
                        + (SELECT count(*) FROM conversation.conversations mc
                           WHERE mc.tenant_id=g.tenant_id AND mc.manager_kind='group_agent'
                             AND mc.manager_group_id=g.group_id AND mc.status != 'deleted'
                             AND mc.session_status IN ('running','waiting'))
                            AS running_agent_count,
                        (SELECT count(*) FROM collab.group_tasks t
                         WHERE t.tenant_id=g.tenant_id AND t.group_id=g.group_id
                           AND t.status IN ('WAITING_APPROVAL','WAITING_INPUT'))
                        + (SELECT count(*) FROM conversation.conversations mc
                           WHERE mc.tenant_id=g.tenant_id AND mc.manager_kind='group_agent'
                             AND mc.manager_group_id=g.group_id AND mc.status != 'deleted'
                             AND mc.session_status = 'waiting')
                            AS waiting_action_count
                ) tasks
                LEFT JOIN LATERAL (
                    SELECT updated_at,status FROM collab.group_tasks t
                    WHERE t.tenant_id=g.tenant_id AND t.group_id=g.group_id
                    ORDER BY updated_at DESC, created_at DESC, task_id LIMIT 1
                ) latest ON true
                LEFT JOIN conversation.conversations c ON c.tenant_id=g.tenant_id
                    AND c.conversation_id=g.conversation_id AND c.workspace_id=g.workspace_id AND c.status != 'deleted'
                    AND EXISTS (SELECT 1 FROM identity.workspaces w
                                WHERE w.tenant_id=c.tenant_id AND w.workspace_id=c.workspace_id)
                    AND (c.project_id IS NULL OR EXISTS (
                        SELECT 1 FROM identity.projects p JOIN identity.project_members pm
                            ON pm.tenant_id=p.tenant_id AND pm.project_id=p.project_id
                        WHERE p.tenant_id=c.tenant_id AND p.project_id=c.project_id
                            AND p.workspace_id=c.workspace_id AND pm.principal_id=:pid))
                LEFT JOIN conversation.branches b ON b.tenant_id=c.tenant_id
                    AND b.conversation_id=c.conversation_id AND b.branch_id=g.default_branch_id
                LEFT JOIN conversation.message_nodes n ON n.tenant_id=b.tenant_id
                    AND n.conversation_id=b.conversation_id AND n.node_id=b.head_node_id
                LEFT JOIN collab.message_meta meta ON meta.tenant_id=g.tenant_id
                    AND meta.group_id=g.group_id AND meta.node_id=n.node_id
                WHERE g.group_id=ANY(:ids)
            """), {"pid": ctx.principal_id, "ids": list(group_ids)}).mappings()
            return {row.group_id: GroupActivity(**row) for row in rows}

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
        params = {
            **vars(task),
            "tenant_id": ctx.tenant_id,
            "payload_json": json.dumps(dict(task.payload or {}), ensure_ascii=False),
        }
        with self._db.tenant_transaction(ctx) as conn:
            # A member can start a task without the group UPDATE privilege required by FOR UPDATE.
            # Read after the lock in a new READ COMMITTED statement so waiters see prior reservations.
            _lock_tasks(conn, ctx, task.group_id)
            if task.idempotency_key:
                existing = conn.execute(
                    text(
                        "SELECT * FROM collab.group_tasks "
                        "WHERE group_id = :group_id AND idempotency_key = :idem"
                    ),
                    {"group_id": task.group_id, "idem": task.idempotency_key},
                ).mappings().first()
                if existing is not None:
                    return _to_task(existing)
            limit = conn.execute(text("""
                SELECT g.max_concurrency FROM collab.groups g
                JOIN collab.group_members m ON m.group_id=g.group_id AND m.principal_id=:principal
                WHERE g.group_id=:group_id AND NOT g.archived
            """), {"group_id": task.group_id, "principal": ctx.principal_id}).scalar_one_or_none()
            if limit is None:
                raise RunConflictError("Group unavailable")
            if task.parent_task_id:
                parent_status = conn.execute(
                    text("SELECT status FROM collab.group_tasks WHERE group_id=:group_id AND task_id=:pid"),
                    {"group_id": task.group_id, "pid": task.parent_task_id},
                ).scalar_one_or_none()
                if parent_status is None or parent_status == "CANCELLED":
                    raise RunConflictError("Parent task was cancelled")
            # Cap total tasks spawned under a single root trigger to prevent 6^depth delegation fan-out storms.
            root_budget = max(12, int(limit) * 4)
            if task.parent_task_id or task.trigger_message_id:
                root_count = conn.execute(text("""
                    WITH RECURSIVE chain AS (
                        SELECT task_id, parent_task_id, trigger_message_id FROM collab.group_tasks
                        WHERE group_id=:group_id AND task_id=:parent_task_id
                        UNION
                        SELECT t.task_id, t.parent_task_id, t.trigger_message_id FROM collab.group_tasks t
                        JOIN chain c ON t.task_id=c.parent_task_id WHERE t.group_id=:group_id
                    ),
                    root_msg AS (
                        SELECT COALESCE(
                            (SELECT trigger_message_id FROM chain WHERE trigger_message_id IS NOT NULL LIMIT 1),
                            :trigger_message_id
                        ) AS mid
                    ),
                    tree AS (
                        SELECT t.task_id FROM collab.group_tasks t, root_msg r
                        WHERE t.group_id=:group_id AND r.mid IS NOT NULL AND t.trigger_message_id=r.mid
                        UNION
                        SELECT child.task_id FROM collab.group_tasks child
                        JOIN tree tr ON child.parent_task_id=tr.task_id
                        WHERE child.group_id=:group_id
                    )
                    SELECT count(*) FROM tree
                """), params).scalar_one()
                if root_count >= root_budget:
                    raise RunConflictError(f"Group delegation budget exceeded ({root_count}/{root_budget})")
            active = conn.execute(text("""
                WITH RECURSIVE ancestors AS (
                    SELECT task_id, parent_task_id FROM collab.group_tasks
                    WHERE group_id=:group_id AND task_id=:parent_task_id
                    UNION
                    SELECT t.task_id, t.parent_task_id FROM collab.group_tasks t
                    JOIN ancestors a ON t.task_id=a.parent_task_id WHERE t.group_id=:group_id
                )
                SELECT count(*) FROM collab.group_tasks t WHERE group_id=:group_id
                  AND status IN ('QUEUED','RUNNING','WAITING_APPROVAL','WAITING_INPUT')
                  AND NOT EXISTS (SELECT 1 FROM ancestors a WHERE a.task_id=t.task_id)
            """), params).scalar_one()
            if active >= limit:
                raise RunConflictError(f"Group concurrency limit reached ({active}/{limit})")
            row = conn.execute(text("""
                INSERT INTO collab.group_tasks (
                    task_id, tenant_id, group_id, trigger_message_id, initiator_principal_id,
                    owner_agent_id, parent_task_id, status, round_count, delegation_depth,
                    max_rounds, max_depth, run_id, managed_conversation_id, managed_branch_id,
                    idempotency_key, payload, fencing_token, error_message
                ) VALUES (
                    :task_id, :tenant_id, :group_id, :trigger_message_id, :initiator_principal_id,
                    :owner_agent_id, :parent_task_id, :status, :round_count, :delegation_depth,
                    :max_rounds, :max_depth, :run_id, :managed_conversation_id, :managed_branch_id,
                    :idempotency_key, CAST(:payload_json AS jsonb), :fencing_token, :error_message
                ) RETURNING *
            """), params).mappings().one()
            return _to_task(row)

    def claim_queued_task(
        self, ctx: TenantContext, task_id: str, *, expected_fencing_token: int | None = None,
    ) -> GroupTaskRecord | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    UPDATE collab.group_tasks
                    SET status = 'RUNNING',
                        fencing_token = fencing_token + 1,
                        updated_at = NOW()
                    WHERE task_id = :tid
                      AND status = 'QUEUED'
                      AND (CAST(:ftok AS integer) IS NULL OR fencing_token = :ftok)
                    RETURNING *
                    """
                ),
                {"tid": task_id, "ftok": expected_fencing_token},
            ).mappings().first()
            return _to_task(row) if row is not None else None

    def list_orphaned_queued_tasks(self, ctx: TenantContext, *, stale_after_seconds: int = 20) -> list[GroupTaskRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT * FROM collab.group_tasks
                    WHERE status = 'QUEUED'
                      AND updated_at <= NOW() - make_interval(secs => :stale)
                    ORDER BY updated_at ASC
                    LIMIT 20
                    """
                ),
                {"stale": max(5, int(stale_after_seconds))},
            ).mappings().all()
            return [_to_task(r) for r in rows]

    def task_active(self, ctx: TenantContext, task_id: str) -> bool:
        return bool(self._db.scalar(ctx, """
            SELECT EXISTS (
                SELECT 1 FROM collab.group_tasks t
                JOIN collab.groups g ON g.group_id=t.group_id AND NOT g.archived
                JOIN collab.group_agents a ON a.agent_id=t.owner_agent_id AND a.group_id=t.group_id AND a.enabled
                JOIN collab.group_members m ON m.group_id=t.group_id AND m.principal_id=:principal
                WHERE t.task_id=:tid AND t.status IN ('QUEUED', 'RUNNING')
            )
        """, principal=ctx.principal_id, tid=task_id))

    def update_task(
        self,
        ctx: TenantContext,
        task_id: str,
        *,
        status: GroupTaskStatus | None = None,
        round_count: int | None = None,
        run_id: str | None = None,
        managed_conversation_id: str | None = None,
        managed_branch_id: str | None = None,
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
        if managed_conversation_id is not None:
            sets.append("managed_conversation_id = :mcid")
            params["mcid"] = managed_conversation_id
        if managed_branch_id is not None:
            sets.append("managed_branch_id = :mbid")
            params["mbid"] = managed_branch_id
        if error_message is not None:
            sets.append("error_message = :err")
            params["err"] = error_message
        where_clause = "WHERE task_id = :tkid"
        if if_not_cancelled:
            where_clause += " AND status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT')"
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

    def reconcile_orphaned_tasks(self, ctx: TenantContext, *, stale_after_seconds: int = 900) -> int:
        """Fail RUNNING group tasks whose linked runtime.runs already terminated or vanished past staleness threshold."""
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text(
                    """
                    UPDATE collab.group_tasks t
                       SET status = 'FAILED',
                           error_message = COALESCE(t.error_message, 'Worker interrupted before task completed'),
                           updated_at = NOW()
                     WHERE t.status = 'RUNNING'
                       AND (
                           (
                               t.run_id IS NOT NULL
                               AND EXISTS (
                                   SELECT 1 FROM runtime.runs r
                                   WHERE r.run_id = t.run_id
                                     AND r.status IN ('FAILED', 'CANCELLED', 'CLEANUP_PENDING')
                               )
                           )
                           OR (
                               t.run_id IS NULL
                               AND t.updated_at < NOW() - make_interval(secs => :secs)
                           )
                       )
                    """
                ),
                {"secs": max(60, int(stale_after_seconds))},
            )
            return int(res.rowcount or 0)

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
                        "WHERE group_id = :gid AND status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT') "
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
                        "WHERE group_id = :gid AND status NOT IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT') "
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
                    "SELECT COUNT(*) FROM collab.group_tasks WHERE group_id = :gid AND status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT')"
                ),
                {"gid": group_id},
            ).scalar_one()
            return int(val or 0)

    def cancel_active_tasks(self, ctx: TenantContext, group_id: str) -> list[GroupTaskRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            _lock_tasks(conn, ctx, group_id)
            rows = conn.execute(text("""
                WITH stopped AS (
                    UPDATE collab.group_tasks SET status='CANCELLED', updated_at=NOW()
                    WHERE group_id=:gid AND status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT')
                    RETURNING *
                ), cancelled_runs AS (
                    UPDATE runtime.runs r SET status='CANCELLED', completed_at=NOW(), updated_at=NOW(), pending_interaction=NULL
                    FROM stopped s JOIN collab.groups g ON g.group_id=s.group_id
                    WHERE r.run_id=s.run_id AND r.conversation_id=g.conversation_id AND r.completed_at IS NULL
                      AND r.status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT')
                )
                SELECT * FROM stopped ORDER BY created_at DESC
            """), {"gid": group_id}).mappings().all()
        return [_to_task(row) for row in rows]

    def list_messages(self, ctx: TenantContext, branch_id: str, *, limit: int) -> list[MessageNode]:
        return branch_messages(self._db, ctx, branch_id, limit)

    def append_message(
        self, ctx: TenantContext, node: MessageNode, meta: GroupMessageMeta, *, task_id: str | None = None,
    ) -> tuple[MessageNode | None, GroupTaskRecord | None]:
        with self._db.tenant_transaction(ctx) as conn:
            branch = lock_branch(conn, node.branch_id)
            if branch["archived"] or branch["conversation_id"] != node.conversation_id:
                raise RunConflictError("Group branch unavailable")
            if meta.reply_to_node_id is not None:
                _require_message(conn, meta.group_id, meta.reply_to_node_id)
            task = None
            if task_id:
                params = {"tid": task_id, "gid": meta.group_id, "rid": node.run_id}
                row = conn.execute(text("""
                    UPDATE collab.group_tasks SET status='COMPLETED', run_id=:rid, updated_at=NOW()
                    WHERE task_id=:tid AND group_id=:gid AND status='RUNNING' RETURNING *
                """), params).mappings().first()
                if row is None:
                    current = conn.execute(text("""
                        SELECT * FROM collab.group_tasks WHERE task_id=:tid AND group_id=:gid
                    """), params).mappings().first()
                    if current is None:
                        raise ResourceNotFoundError("Group task unavailable")
                    return None, _to_task(current)
                task = _to_task(row)
            saved = insert_message(conn, replace(node, tenant_id=ctx.tenant_id, parent_node_id=branch["head_node_id"]))
            conn.execute(text("""
                INSERT INTO collab.message_meta (
                    node_id, tenant_id, group_id, sender_kind, sender_id,
                    sender_name, sender_avatar, reply_to_node_id, mentions, proactive
                ) VALUES (
                    :node_id, :tenant_id, :group_id, :sender_kind, :sender_id,
                    :sender_name, :sender_avatar, :reply_to_node_id, CAST(:mentions AS jsonb), :proactive
                )
            """), {**vars(meta), "tenant_id": ctx.tenant_id, "node_id": saved.node_id, "mentions": json.dumps(meta.mentions)})
            return saved, task

    def list_message_meta(self, ctx: TenantContext, group_id: str, *, node_ids: Sequence[str] | None = None) -> dict[str, GroupMessageMeta]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text("SELECT * FROM collab.message_meta WHERE group_id = :gid "
                     "AND (CAST(:nodes AS text[]) IS NULL OR node_id=ANY(:nodes)) ORDER BY created_at ASC"),
                {"gid": group_id, "nodes": list(node_ids) if node_ids is not None else None},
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

    def change_reaction(
        self, ctx: TenantContext, reaction: GroupMessageReaction, action: ReactionAction,
    ) -> tuple[ReactionAction, list[GroupMessageReaction]]:
        params = {**vars(reaction), "tenant_id": ctx.tenant_id}
        with self._db.tenant_transaction(ctx) as conn:
            _require_message(conn, reaction.group_id, reaction.node_id)
            if action != "add":
                deleted = conn.execute(text("""
                    DELETE FROM collab.message_reactions
                    WHERE group_id=:group_id AND node_id=:node_id AND reactor_kind=:reactor_kind
                      AND reactor_id=:reactor_id AND emoji=:emoji
                """), params).rowcount
                if action == "toggle":
                    action = "remove" if deleted else "add"
            if action == "add":
                conn.execute(text("""
                    INSERT INTO collab.message_reactions (
                        group_id, node_id, tenant_id, reactor_kind, reactor_id, reactor_name, emoji
                    ) VALUES (
                        :group_id, :node_id, :tenant_id, :reactor_kind, :reactor_id, :reactor_name, :emoji
                    ) ON CONFLICT (node_id, reactor_kind, reactor_id, emoji)
                    DO UPDATE SET reactor_name=EXCLUDED.reactor_name
                """), params)
            rows = conn.execute(text("""
                SELECT * FROM collab.message_reactions WHERE group_id=:group_id AND node_id=:node_id ORDER BY created_at
            """), params).mappings()
            return action, [_to_reaction(row) for row in rows]

    def list_reactions(self, ctx: TenantContext, group_id: str, *, node_ids: Sequence[str] | None = None) -> dict[str, list[GroupMessageReaction]]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT * FROM collab.message_reactions
                    WHERE group_id = :gid AND (CAST(:nodes AS text[]) IS NULL OR node_id=ANY(:nodes))
                    ORDER BY created_at ASC
                    """
                ),
                {"gid": group_id, "nodes": list(node_ids) if node_ids is not None else None},
            ).mappings().all()
            grouped: dict[str, list[GroupMessageReaction]] = {}
            for r in rows:
                item = _to_reaction(r)
                grouped.setdefault(item.node_id, []).append(item)
            return grouped

    def delete_group(self, ctx: TenantContext, group_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text("SELECT conversation_id FROM collab.groups WHERE group_id = :gid FOR UPDATE"),
                {"gid": group_id},
            ).mappings().first()
            if row is None:
                return False
            conv_id = row["conversation_id"]
            if conv_id:
                conn.execute(
                    text(
                        """
                        UPDATE conversation.conversations
                        SET status = 'deleted', updated_at = now()
                        WHERE conversation_id = :cid
                        """
                    ),
                    {"cid": conv_id},
                )
            res = conn.execute(
                text("DELETE FROM collab.groups WHERE group_id = :gid"),
                {"gid": group_id},
            )
            return res.rowcount > 0

    # ------------------------------------------------------------------
    # User Self-Built Custom Roles & Custom Teams
    # ------------------------------------------------------------------

    def create_custom_role(self, ctx: TenantContext, role: CustomRoleRecord) -> CustomRoleRecord:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO collab.custom_roles (
                        role_id, tenant_id, owner_principal_id, name, role_description, model_id
                    ) VALUES (:rid, :tid, :owner, :name, :desc, :mid)
                    RETURNING *
                    """
                ),
                {
                    "rid": role.role_id,
                    "tid": ctx.tenant_id,
                    "owner": ctx.principal_id,
                    "name": role.name,
                    "desc": role.role_description,
                    "mid": role.model_id,
                },
            ).mappings().one()
            return _to_custom_role(row)

    def list_custom_roles(self, ctx: TenantContext) -> list[CustomRoleRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT * FROM collab.custom_roles
                    WHERE owner_principal_id = :owner
                    ORDER BY updated_at DESC, created_at DESC
                    """
                ),
                {"owner": ctx.principal_id},
            ).mappings().all()
            return [_to_custom_role(r) for r in rows]

    def get_custom_role(self, ctx: TenantContext, role_id: str) -> CustomRoleRecord | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text("SELECT * FROM collab.custom_roles WHERE role_id = :rid"),
                {"rid": role_id},
            ).mappings().first()
            return _to_custom_role(row) if row else None

    def update_custom_role(
        self,
        ctx: TenantContext,
        role_id: str,
        *,
        name: str | None = None,
        role_description: str | None = None,
        model_id: str | None = None,
    ) -> CustomRoleRecord:
        sets = ["updated_at = NOW()"]
        params: dict[str, Any] = {"rid": role_id}
        if name is not None:
            sets.append("name = :name")
            params["name"] = name
        if role_description is not None:
            sets.append("role_description = :desc")
            params["desc"] = role_description
        if model_id is not None:
            sets.append("model_id = :mid")
            params["mid"] = model_id
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"UPDATE collab.custom_roles SET {', '.join(sets)} WHERE role_id = :rid RETURNING *"),
                params,
            ).mappings().first()
            if row is None:
                raise ResourceNotFoundError(f"Custom role '{role_id}' not found")
            return _to_custom_role(row)

    def delete_custom_role(self, ctx: TenantContext, role_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text("DELETE FROM collab.custom_roles WHERE role_id = :rid"),
                {"rid": role_id},
            )
            return res.rowcount > 0

    def create_custom_team(self, ctx: TenantContext, team: CustomTeamRecord) -> CustomTeamRecord:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO collab.custom_teams (
                        team_id, tenant_id, owner_principal_id, name, goal, member_roles, default_role_id
                    ) VALUES (:tid_team, :tid, :owner, :name, :goal, CAST(:members AS jsonb), :drid)
                    RETURNING *
                    """
                ),
                {
                    "tid_team": team.team_id,
                    "tid": ctx.tenant_id,
                    "owner": ctx.principal_id,
                    "name": team.name,
                    "goal": team.goal,
                    "members": json.dumps(team.member_roles, ensure_ascii=False),
                    "drid": team.default_role_id,
                },
            ).mappings().one()
            return _to_custom_team(row)

    def list_custom_teams(self, ctx: TenantContext) -> list[CustomTeamRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT * FROM collab.custom_teams
                    WHERE owner_principal_id = :owner
                    ORDER BY updated_at DESC, created_at DESC
                    """
                ),
                {"owner": ctx.principal_id},
            ).mappings().all()
            return [_to_custom_team(r) for r in rows]

    def get_custom_team(self, ctx: TenantContext, team_id: str) -> CustomTeamRecord | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text("SELECT * FROM collab.custom_teams WHERE team_id = :tid_team"),
                {"tid_team": team_id},
            ).mappings().first()
            return _to_custom_team(row) if row else None

    def update_custom_team(
        self,
        ctx: TenantContext,
        team_id: str,
        *,
        name: str | None = None,
        goal: str | None = None,
        member_roles: list[dict[str, Any]] | None = None,
        default_role_id: str | None = None,
    ) -> CustomTeamRecord:
        sets = ["updated_at = NOW()"]
        params: dict[str, Any] = {"tid_team": team_id}
        if name is not None:
            sets.append("name = :name")
            params["name"] = name
        if goal is not None:
            sets.append("goal = :goal")
            params["goal"] = goal
        if member_roles is not None:
            sets.append("member_roles = CAST(:members AS jsonb)")
            params["members"] = json.dumps(member_roles, ensure_ascii=False)
        if default_role_id is not None:
            sets.append("default_role_id = :drid")
            params["drid"] = default_role_id
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"UPDATE collab.custom_teams SET {', '.join(sets)} WHERE team_id = :tid_team RETURNING *"),
                params,
            ).mappings().first()
            if row is None:
                raise ResourceNotFoundError(f"Custom team '{team_id}' not found")
            return _to_custom_team(row)

    def delete_custom_team(self, ctx: TenantContext, team_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text("DELETE FROM collab.custom_teams WHERE team_id = :tid_team"),
                {"tid_team": team_id},
            )
            return res.rowcount > 0

    # ------------------------------------------------------------------
    # Shareable Group Invite Links
    # ------------------------------------------------------------------

    def create_invite(self, ctx: TenantContext, invite: GroupInviteRecord) -> GroupInviteRecord:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO collab.group_invites (
                        invite_id, tenant_id, group_id, token, created_by, expires_at, max_uses
                    ) VALUES (:iid, :tid, :gid, :tok, :cb, :exp, :maxu)
                    RETURNING *
                    """
                ),
                {
                    "iid": invite.invite_id,
                    "tid": ctx.tenant_id,
                    "gid": invite.group_id,
                    "tok": invite.token,
                    "cb": ctx.principal_id,
                    "exp": invite.expires_at,
                    "maxu": invite.max_uses,
                },
            ).mappings().one()
            return _to_invite(row)

    def list_invites(self, ctx: TenantContext, group_id: str) -> list[GroupInviteRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT * FROM collab.group_invites
                    WHERE group_id = :gid AND revoked_at IS NULL
                    ORDER BY created_at DESC
                    """
                ),
                {"gid": group_id},
            ).mappings().all()
            return [_to_invite(r) for r in rows]

    def revoke_invite(self, ctx: TenantContext, group_id: str, invite_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text(
                    """
                    UPDATE collab.group_invites
                    SET revoked_at = NOW()
                    WHERE group_id = :gid AND invite_id = :iid AND revoked_at IS NULL
                    """
                ),
                {"gid": group_id, "iid": invite_id},
            )
            return res.rowcount > 0

    def lookup_invite_by_token(self, token: str) -> dict[str, Any] | None:
        clean = (token or "").strip()
        if not clean:
            return None
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.invite_lookup', 'on', true)"))
            inv_row = conn.execute(
                text("SELECT * FROM collab.group_invites WHERE token = :tok"),
                {"tok": clean},
            ).mappings().first()
            if inv_row is None:
                return None
            invite = _to_invite(inv_row)
            conn.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": invite.tenant_id})
            conn.execute(text("SELECT set_config('app.principal_id', :pid, true)"), {"pid": invite.created_by})
            grp_row = conn.execute(
                text("SELECT * FROM collab.groups WHERE group_id = :gid"),
                {"gid": invite.group_id},
            ).mappings().first()
            if grp_row is None:
                return None
            group = _to_group(grp_row)
            tenant_row = conn.execute(
                text("SELECT tenant_id, name, slug, is_personal FROM identity.tenants WHERE tenant_id = :tid"),
                {"tid": invite.tenant_id},
            ).mappings().first()
            inviter_row = conn.execute(
                text("SELECT display_name, email FROM identity.users WHERE principal_id = :pid"),
                {"pid": invite.created_by},
            ).mappings().first()
            inviter_mem = conn.execute(
                text("SELECT role FROM identity.memberships WHERE tenant_id = :tid AND principal_id = :pid"),
                {"tid": invite.tenant_id, "pid": invite.created_by},
            ).mappings().first()
            counts = conn.execute(
                text(
                    """
                    SELECT
                        (SELECT count(*) FROM collab.group_members WHERE group_id = :gid) AS member_count,
                        (SELECT count(*) FROM collab.group_agents WHERE group_id = :gid AND enabled) AS agent_count
                    """
                ),
                {"gid": invite.group_id},
            ).mappings().one()
            member_pids = [
                str(r[0])
                for r in conn.execute(
                    text("SELECT principal_id FROM collab.group_members WHERE group_id = :gid"),
                    {"gid": invite.group_id},
                ).all()
            ]
            return {
                "invite": invite,
                "group": group,
                "tenant_name": str(tenant_row["name"]) if tenant_row else "",
                "is_personal_tenant": bool(tenant_row["is_personal"]) if tenant_row else False,
                "inviter_name": str(inviter_row["display_name"] or inviter_row["email"]) if inviter_row else "",
                "inviter_tenant_role": str(inviter_mem["role"]) if inviter_mem else "",
                "member_count": int(counts["member_count"] or 0),
                "agent_count": int(counts["agent_count"] or 0),
                "member_principal_ids": member_pids,
            }

    def consume_invite(self, ctx: TenantContext, invite_id: str) -> GroupInviteRecord | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    UPDATE collab.group_invites
                    SET use_count = use_count + 1
                    WHERE invite_id = :iid
                      AND revoked_at IS NULL
                      AND expires_at > NOW()
                      AND (max_uses IS NULL OR use_count < max_uses)
                    RETURNING *
                    """
                ),
                {"iid": invite_id},
            ).mappings().first()
            return _to_invite(row) if row else None
