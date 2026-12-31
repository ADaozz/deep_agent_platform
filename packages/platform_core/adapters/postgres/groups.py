"""PostgreSQL RLS-enforced repository adapter for Sprint F4 Group Collaboration."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

from packages.platform_core.adapters.postgres.conversations import (
    PostgresConversationRepository,
    branch_messages,
    insert_message,
    lock_branch,
    message_from_row,
)
from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.conversations import Branch, Conversation, MessageNode, RunConflictError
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
from packages.platform_core.domain.identity import AuthorizationError, ResourceConflictError, ResourceNotFoundError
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


def revoke_group_tasks(conn: Connection, ctx: TenantContext, principal_id: str, group_ids: Sequence[str]) -> None:
    """Fence reservations in the membership transaction. Private runs remain under their owner's RLS."""
    if not group_ids:
        return
    for group_id in sorted(group_ids):
        _lock_tasks(conn, ctx, group_id)
    conn.execute(text("""
        UPDATE collab.group_tasks
        SET status=CASE WHEN status IN ('COMPLETED','FAILED') THEN status ELSE 'CANCELLED' END,
            payload=(payload - 'report_pending' - 'dispatch_pending') || jsonb_build_object('cancel_requested', true),
            updated_at=now()
        WHERE tenant_id=:tid AND group_id=ANY(:gids) AND initiator_principal_id=:pid
          AND payload->>'kind' IN ('coordinator','execution')
          AND (status IN ('QUEUED','RUNNING','WAITING_APPROVAL','WAITING_INPUT')
               OR payload->>'report_pending'='true' OR payload->>'dispatch_pending'='true')
    """), {"tid": ctx.tenant_id, "gids": list(group_ids), "pid": principal_id})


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


def insert_task(conn: Any, params: dict[str, Any]) -> GroupTaskRecord:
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

class PostgresGroupRepository(PostgresRepository):
    def create_group(
        self, ctx: TenantContext, group: GroupRecord, conversation: Conversation, branch: Branch,
        members: Sequence[GroupMemberRecord],
    ) -> tuple[GroupRecord, bool]:
        with self._db.tenant_transaction(ctx) as conn:
            source = conversation.execution_policy.get("source_group_id")
            if source:
                params = {"source": source, "cid": conversation.conversation_id, "pid": ctx.principal_id,
                          "wid": group.workspace_id, "project": group.project_id, "scope": group.scope}
                conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:cid, 0))"), params)
                if not conn.scalar(text("""
                    SELECT 1 FROM collab.groups g JOIN collab.group_members m USING (tenant_id, group_id)
                    WHERE g.group_id=:source AND NOT g.archived AND m.principal_id=:pid AND g.scope=:scope
                      AND g.workspace_id=:wid AND g.project_id IS NOT DISTINCT FROM :project FOR SHARE OF g,m
                """), params):
                    raise AuthorizationError("Source group unavailable")
                # The soft-deleted transcript remains the receipt even after dissolution.
                prior = conn.execute(text("""
                    SELECT c.status, c.execution_policy, g.* FROM conversation.conversations c
                    LEFT JOIN collab.groups g USING (tenant_id, conversation_id)
                    WHERE c.conversation_id=:cid AND c.owner_principal_id=:pid
                """), params).mappings().first()
                if prior:
                    if (prior["status"] != "active" or not prior["group_id"] or prior["archived"]
                            or prior["created_by"] != ctx.principal_id or prior["workspace_id"] != group.workspace_id
                            or prior["scope"] != group.scope or prior["project_id"] != group.project_id
                            or prior["execution_policy"] != conversation.execution_policy):
                        raise ResourceConflictError("Group request changed or no longer available")
                    return _to_group(prior), False
            PostgresConversationRepository.insert_conversation(conn, conversation, branch)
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
            conn.execute(text("""
                INSERT INTO collab.group_members (group_id, tenant_id, principal_id, role)
                VALUES (:gid, :tid, :pid, :role)
            """), [{"gid": group.group_id, "tid": ctx.tenant_id, "pid": m.principal_id, "role": m.role}
                   for m in members])
            return _to_group(row), True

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
                           AND t.payload->>'kind'='coordinator' AND t.status IN ('QUEUED','RUNNING','WAITING_APPROVAL','WAITING_INPUT'))
                        + (SELECT count(*) FROM conversation.conversations mc
                           WHERE mc.tenant_id=g.tenant_id AND mc.manager_kind='group_agent'
                             AND mc.manager_group_id=g.group_id AND mc.status != 'deleted' AND mc.owner_principal_id=:pid
                             AND mc.session_status IN ('running','waiting'))
                            AS running_agent_count,
                        (SELECT count(*) FROM collab.group_tasks t
                         WHERE t.tenant_id=g.tenant_id AND t.group_id=g.group_id
                           AND t.payload->>'kind'='coordinator' AND t.status IN ('WAITING_APPROVAL','WAITING_INPUT'))
                        + (SELECT count(*) FROM conversation.conversations mc
                           WHERE mc.tenant_id=g.tenant_id AND mc.manager_kind='group_agent'
                             AND mc.manager_group_id=g.group_id AND mc.status != 'deleted' AND mc.owner_principal_id=:pid
                             AND mc.session_status = 'waiting')
                            AS waiting_action_count
                ) tasks
                LEFT JOIN LATERAL (
                    SELECT updated_at,status FROM collab.group_tasks t
                    WHERE t.tenant_id=g.tenant_id AND t.group_id=g.group_id
                      AND (t.payload->>'kind'='coordinator' OR (t.payload->>'kind'='execution' AND t.initiator_principal_id=:pid))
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
        expected_updated_at: datetime | None = None,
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

        condition = ""
        if expected_updated_at is not None:
            params.update(revision=expected_updated_at, pid=ctx.principal_id)
            condition = """ AND NOT archived AND updated_at=:revision AND EXISTS (
                SELECT 1 FROM collab.group_members m WHERE m.group_id=groups.group_id AND m.principal_id=:pid)"""
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"UPDATE collab.groups SET {', '.join(sets)} WHERE group_id = :gid{condition} RETURNING *"),
                params,
            ).mappings().first()
            if row is None and expected_updated_at is not None:
                raise ResourceConflictError("Group revision changed")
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
            if res.rowcount:
                revoke_group_tasks(conn, ctx, principal_id, [group_id])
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
            return self._reserve_coordinator(conn, ctx, task)

    @staticmethod
    def _eligible_coordinators(conn: Connection, task: GroupTaskRecord, candidates: list[str]) -> Sequence[Any]:
        return conn.execute(text("""
            SELECT a.agent_id, g.max_concurrency FROM collab.groups g
            JOIN collab.group_members m ON m.group_id=g.group_id AND m.principal_id=:initiator_principal_id
            JOIN collab.group_agents a ON a.group_id=g.group_id AND a.agent_id=ANY(:candidates) AND a.enabled
            JOIN collab.message_meta mm ON mm.group_id=g.group_id AND mm.node_id=:trigger_message_id
                AND mm.schema_version=1 AND mm.sender_kind='user' AND mm.sender_id=m.principal_id
            JOIN conversation.message_nodes n ON n.node_id=mm.node_id AND n.branch_id=g.default_branch_id
                AND n.conversation_id=g.conversation_id AND n.role='user'
            WHERE g.group_id=:group_id AND NOT g.archived AND n.content=:prompt AND :turns<=g.max_collab_rounds
                AND (g.project_id IS NULL OR EXISTS (
                    SELECT 1 FROM identity.project_members pm WHERE pm.project_id=g.project_id
                      AND pm.tenant_id=g.tenant_id AND pm.principal_id=m.principal_id))
                AND mm.reply_to_node_id IS NOT DISTINCT FROM CAST(:quoted AS text)
            FOR SHARE OF a
        """), {**vars(task), "prompt": task.payload["prompt"], "quoted": task.payload["quoted_node_id"],
               "candidates": candidates, "turns": len(task.payload["turn_agent_ids"])}).all()

    def _handoff(self, conn: Connection, task: GroupTaskRecord) -> GroupTaskRecord:
        """Transfer this turn's slot while the group lock and completed task row are both held."""
        remaining = task.remaining_agents()
        if not remaining:
            return task
        eligible = self._eligible_coordinators(conn, task, remaining)
        successor = task.next_coordinator([a.agent_id for a in eligible])
        if not successor:
            return task
        saved = insert_task(conn, {**vars(successor), "payload_json": json.dumps(successor.payload)})
        return replace(task, queued_successor=saved)

    def _reserve_coordinator(self, conn: Connection, ctx: TenantContext, task: GroupTaskRecord) -> GroupTaskRecord:
        if (
            not task.is_coordinator() or task.initiator_principal_id != ctx.principal_id
            or task.tenant_id != ctx.tenant_id or task.status != "QUEUED" or task.run_id
            or task.round_count != 1 or task.fencing_token != 1
            or task.owner_agent_id != task.payload["turn_agent_ids"][0]
            or task.idempotency_key != f"msg:{task.trigger_message_id}:ag:{task.owner_agent_id}"
        ):
            raise RunConflictError("Invalid coordinator task")
        # Reads after the group lock see prior reservations, including other members' turns.
        _lock_tasks(conn, ctx, task.group_id)
        eligible = self._eligible_coordinators(conn, task, [task.owner_agent_id])
        if not eligible:
            raise RunConflictError("Group or coordinator request unavailable")
        limit = eligible[0].max_concurrency
        params = {**vars(task), "payload_json": json.dumps(task.payload)}
        existing = conn.execute(text("""
            SELECT * FROM collab.group_tasks
            WHERE group_id=:group_id AND trigger_message_id=:trigger_message_id AND initiator_principal_id=:initiator_principal_id
              AND payload->>'kind'='coordinator' AND parent_task_id IS NULL
            ORDER BY created_at, task_id LIMIT 1
        """), params).mappings().first()
        if existing:
            if existing["idempotency_key"] != task.idempotency_key:
                raise RunConflictError("Message already has a coordinator")
            return _to_task(existing)
        active = self._occupied_slots(conn, task.group_id)
        if active >= limit:
            raise RunConflictError(f"Group concurrency limit reached ({active}/{limit})")
        return insert_task(conn, params)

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
                    WHERE task_id = :tid AND initiator_principal_id=:pid
                      AND status='QUEUED' AND payload->>'kind'='coordinator'
                      AND parent_task_id IS NULL AND delegation_depth=0 AND run_id IS NULL
                      AND EXISTS (SELECT 1 FROM collab.message_meta mm JOIN collab.group_members m
                          ON m.group_id=mm.group_id AND m.principal_id=mm.sender_id
                          WHERE mm.node_id=group_tasks.trigger_message_id AND mm.group_id=group_tasks.group_id
                            AND mm.schema_version=1 AND mm.sender_kind='user' AND mm.sender_id=:pid)
                      AND (CAST(:ftok AS integer) IS NULL OR fencing_token = :ftok)
                    RETURNING *
                    """
                ),
                {"tid": task_id, "ftok": expected_fencing_token, "pid": ctx.principal_id},
            ).mappings().first()
            return _to_task(row) if row is not None else None

    def list_orphaned_queued_tasks(self, ctx: TenantContext, *, stale_after_seconds: int = 20) -> list[GroupTaskRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    """
                    WITH due AS (
                        SELECT task_id FROM collab.group_tasks
                        WHERE status='QUEUED' AND payload->>'kind'='coordinator' AND initiator_principal_id=:pid
                          AND parent_task_id IS NULL AND delegation_depth=0 AND run_id IS NULL
                          AND updated_at <= NOW() - make_interval(secs => :stale)
                        ORDER BY updated_at, task_id LIMIT 20 FOR UPDATE SKIP LOCKED
                    )
                    UPDATE collab.group_tasks t SET updated_at=now()
                    FROM due WHERE t.task_id=due.task_id RETURNING t.*
                    """
                ),
                {"stale": max(5, int(stale_after_seconds)), "pid": ctx.principal_id},
            ).mappings().all()
            return [_to_task(r) for r in rows]

    def task_active(self, ctx: TenantContext, task_id: str) -> bool:
        return bool(self._db.scalar(ctx, """
            SELECT EXISTS (
                SELECT 1 FROM collab.group_tasks t
                JOIN collab.groups g ON g.group_id=t.group_id AND NOT g.archived
                JOIN collab.group_agents a ON a.agent_id=t.owner_agent_id AND a.group_id=t.group_id AND a.enabled
                JOIN collab.group_members m ON m.group_id=t.group_id AND m.principal_id=:principal
                WHERE t.task_id=:tid AND t.status='RUNNING' AND t.initiator_principal_id=:principal
                  AND t.payload->>'kind'='coordinator' AND t.parent_task_id IS NULL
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
        params["pid"] = ctx.principal_id
        where_clause = "WHERE task_id=:tkid AND initiator_principal_id=:pid AND payload->>'kind'='coordinator' AND parent_task_id IS NULL"
        if if_not_cancelled:
            where_clause += " AND status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT')"
        with self._db.tenant_transaction(ctx) as conn:
            if status == "COMPLETED":
                group_id = conn.scalar(text("""
                    SELECT group_id FROM collab.group_tasks WHERE task_id=:tkid AND initiator_principal_id=:pid
                """), params)
                if group_id:
                    _lock_tasks(conn, ctx, group_id)
                where_clause += " AND status='RUNNING'"
            row = conn.execute(
                text(f"UPDATE collab.group_tasks SET {', '.join(sets)} {where_clause} RETURNING *"),
                params,
            ).mappings().first()
            if row is None:
                existing = conn.execute(
                    text("SELECT * FROM collab.group_tasks WHERE task_id=:tkid AND initiator_principal_id=:pid "
                         "AND payload->>'kind'='coordinator' AND parent_task_id IS NULL"),
                    params,
                ).mappings().first()
                if existing is not None:
                    return _to_task(existing)
                raise ResourceNotFoundError(f"Group task '{task_id}' not found")
            task = _to_task(row)
            return self._handoff(conn, task) if status == "COMPLETED" else task

    def get_task(self, ctx: TenantContext, task_id: str) -> GroupTaskRecord | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text("SELECT * FROM collab.group_tasks WHERE task_id = :tkid"),
                {"tkid": task_id},
            ).mappings().first()
            return _to_task(row) if row else None

    def reconcile_orphaned_tasks(self, ctx: TenantContext, *, stale_after_seconds: int = 900) -> int:
        """Close interrupted turns without invoking the model again. Recover committed assignments by receipt."""
        return self._db.execute(ctx, """
            WITH interrupted AS (
                SELECT t.task_id, t.payload->>'report_pending'='true' AS accepted,
                       r.status='CANCELLED' AS cancelled
                FROM collab.group_tasks t
                LEFT JOIN runtime.runs r ON r.run_id=t.run_id AND r.principal_id=t.initiator_principal_id
                WHERE t.status='RUNNING' AND t.payload->>'kind'='coordinator'
                  AND t.parent_task_id IS NULL AND t.initiator_principal_id=:pid
                  AND (r.status IN ('FAILED','CANCELLED','CLEANUP_PENDING') OR
                    ((r.run_id IS NULL OR r.completed_at IS NOT NULL)
                     AND t.updated_at < now() - make_interval(secs => :secs)))
                FOR UPDATE OF t SKIP LOCKED
            )
            UPDATE collab.group_tasks t SET
                status=CASE WHEN i.cancelled THEN 'CANCELLED' WHEN i.accepted THEN 'COMPLETED' ELSE 'FAILED' END,
                payload=CASE WHEN i.accepted AND i.cancelled IS NOT TRUE
                    THEN t.payload || jsonb_build_object('dispatch_pending', true) ELSE t.payload END,
                error_message=CASE WHEN i.accepted OR i.cancelled THEN NULL ELSE '执行中断' END,
                updated_at=now()
            FROM interrupted i WHERE t.task_id=i.task_id
        """, secs=max(60, int(stale_after_seconds)), pid=ctx.principal_id)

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
                        "WHERE group_id = :gid AND (payload->>'kind'='coordinator' OR (payload->>'kind'='execution' AND initiator_principal_id=:pid)) "
                        "AND status IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT') "
                        "ORDER BY updated_at DESC"
                    ),
                    {"pid": ctx.principal_id, "gid": group_id},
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
                        "WHERE group_id = :gid AND (payload->>'kind'='coordinator' OR (payload->>'kind'='execution' AND initiator_principal_id=:pid)) "
                        "AND status NOT IN ('QUEUED', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT') "
                        "ORDER BY updated_at DESC, created_at DESC LIMIT :lim OFFSET :off"
                    ),
                    {"pid": ctx.principal_id, "gid": group_id, "lim": safe_limit + 1, "off": safe_offset},
                )
                .mappings()
                .all()
            )
        has_more = len(history_rows) > safe_limit
        tasks = [_to_task(r) for r in active_rows] + [_to_task(r) for r in history_rows[:safe_limit]]
        return tasks, has_more

    @staticmethod
    def _occupied_slots(conn: Connection, group_id: str) -> int:
        # Recovery retains the slot until acknowledgement only if another turn follows.
        return conn.execute(text("""
            SELECT count(*) FROM collab.group_tasks
            WHERE group_id=:gid AND payload->>'kind'='coordinator' AND parent_task_id IS NULL
              AND (status IN ('QUEUED','RUNNING','WAITING_APPROVAL','WAITING_INPUT')
                   OR (status='COMPLETED' AND payload->>'dispatch_pending'='true'
                       AND payload->'turn_agent_ids'->> -1 <> owner_agent_id))
        """), {"gid": group_id}).scalar_one()

    def count_active_tasks(self, ctx: TenantContext, group_id: str) -> int:
        with self._db.tenant_transaction(ctx) as conn:
            return self._occupied_slots(conn, group_id)

    def cancel_active_tasks(self, ctx: TenantContext, group_id: str) -> list[GroupTaskRecord]:
        with self._db.tenant_transaction(ctx) as conn:
            _lock_tasks(conn, ctx, group_id)
            rows = conn.execute(text("""
                WITH active_plans AS (
                    SELECT parent_task_id FROM collab.group_tasks
                    WHERE group_id=:gid AND initiator_principal_id=:pid
                      AND payload->>'kind'='execution' AND status IN ('QUEUED','RUNNING')
                ), stopped AS (
                    UPDATE collab.group_tasks
                    SET status=CASE WHEN status IN ('COMPLETED','FAILED') THEN status ELSE 'CANCELLED' END,
                        payload=(payload - 'dispatch_pending') || jsonb_build_object('cancel_requested', true),
                        updated_at=NOW()
                    WHERE group_id=:gid AND initiator_principal_id=:pid
                      AND ((payload->>'kind'='coordinator' AND parent_task_id IS NULL
                             AND (status IN ('QUEUED','RUNNING','WAITING_APPROVAL','WAITING_INPUT')
                                  OR payload->>'dispatch_pending'='true'
                                  OR (task_id IN (SELECT parent_task_id FROM active_plans)
                                      AND payload->>'cancel_requested' IS DISTINCT FROM 'true')))
                        OR (payload->>'kind'='execution' AND status='QUEUED' AND run_id IS NULL))
                    RETURNING *
                ), cancelled_sessions AS (
                    UPDATE conversation.conversations c SET session_status='cancelled', updated_at=now()
                    FROM stopped s WHERE s.payload->>'kind'='execution' AND c.conversation_id=s.managed_conversation_id
                      AND c.owner_principal_id=:pid AND c.manager_group_id=:gid
                      AND c.execution_policy->>'task_id'=s.task_id AND c.control_owner='agent'
                      AND c.control_version=CAST(s.payload->>'control_version' AS integer)
                ), cancelled_runs AS (
                    UPDATE runtime.runs r SET status='CANCELLED', completed_at=NOW(), updated_at=NOW(), pending_interaction=NULL
                    FROM stopped s JOIN collab.groups g ON g.group_id=s.group_id
                    WHERE r.run_id=s.run_id AND r.conversation_id=g.conversation_id AND r.completed_at IS NULL
                      AND r.principal_id=:pid AND s.payload->>'kind'='coordinator'
                )
                SELECT * FROM stopped
                UNION ALL
                SELECT t.* FROM collab.group_tasks t JOIN runtime.runs r ON r.run_id=t.run_id
                  AND r.principal_id=:pid AND r.conversation_id=t.managed_conversation_id
                  AND r.branch_id=t.managed_branch_id
                WHERE t.group_id=:gid AND t.initiator_principal_id=:pid AND t.payload->>'kind'='execution'
                  AND t.status='RUNNING'
                ORDER BY created_at DESC
            """), {"gid": group_id, "pid": ctx.principal_id}).mappings().all()
        return [_to_task(row) for row in rows]

    def list_messages(self, ctx: TenantContext, branch_id: str, *, limit: int) -> list[MessageNode]:
        return branch_messages(self._db, ctx, branch_id, limit)

    def get_user_post(
        self, ctx: TenantContext, group_id: str, node_id: str,
    ) -> tuple[MessageNode, GroupMessageMeta, GroupTaskRecord | None] | None:
        params = {"gid": group_id, "nid": node_id, "pid": ctx.principal_id}
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(text("""
                SELECT n.*, mm.group_id, mm.sender_kind, mm.sender_id, mm.sender_name, mm.sender_avatar,
                    mm.reply_to_node_id, mm.mentions, mm.proactive, mm.schema_version
                FROM collab.message_meta mm JOIN conversation.message_nodes n ON n.node_id=mm.node_id
                JOIN collab.groups g ON g.group_id=mm.group_id AND g.default_branch_id=n.branch_id
                    AND g.conversation_id=n.conversation_id AND NOT g.archived
                JOIN collab.group_members m ON m.group_id=g.group_id AND m.principal_id=:pid
                WHERE mm.node_id=:nid AND mm.group_id=:gid AND mm.sender_kind='user'
                  AND mm.sender_id=:pid AND mm.schema_version=1 AND n.role='user'
            """), params).mappings().first()
            if not row:
                return None
            root = conn.execute(text("""
                SELECT * FROM collab.group_tasks WHERE trigger_message_id=:nid AND group_id=:gid
                  AND payload->>'kind'='coordinator' AND parent_task_id IS NULL AND initiator_principal_id=:pid
                ORDER BY created_at, task_id LIMIT 1
            """), params).mappings().first()
            return message_from_row(row), _to_meta(row), _to_task(root) if root else None

    def append_message(
        self, ctx: TenantContext, node: MessageNode, meta: GroupMessageMeta, *, task_id: str | None = None,
        queued_task: GroupTaskRecord | None = None,
    ) -> tuple[MessageNode | None, GroupTaskRecord | None]:
        with self._db.tenant_transaction(ctx) as conn:
            branch = lock_branch(conn, node.branch_id)
            if branch["archived"] or branch["conversation_id"] != node.conversation_id:
                raise RunConflictError("Group branch unavailable")
            if meta.sender_kind == "user":
                if meta.sender_id != ctx.principal_id or node.role != "user":
                    raise RunConflictError("Invalid message sender")
                if conn.scalar(text("SELECT 1 FROM collab.message_meta WHERE node_id=:nid"), {"nid": node.node_id}):
                    return None, None
            if meta.reply_to_node_id is not None:
                _require_message(conn, meta.group_id, meta.reply_to_node_id)
            task = None
            if task_id:
                if meta.sender_kind != "agent" or node.role != "assistant":
                    raise RunConflictError("Invalid coordinator reply")
                _lock_tasks(conn, ctx, meta.group_id)
                params = {"tid": task_id, "gid": meta.group_id, "rid": node.run_id,
                          "pid": ctx.principal_id, "agent": meta.sender_id, "source": meta.reply_to_node_id}
                row = conn.execute(text("""
                    UPDATE collab.group_tasks SET status='COMPLETED', run_id=:rid, updated_at=NOW(),
                        payload=payload-'dispatch_pending'
                    WHERE task_id=:tid AND group_id=:gid AND initiator_principal_id=:pid AND owner_agent_id=:agent
                      AND payload->>'kind'='coordinator' AND parent_task_id IS NULL AND trigger_message_id=:source
                      AND (status='RUNNING' OR (status='COMPLETED' AND payload->>'dispatch_pending'='true'))
                    RETURNING *
                """), params).mappings().first()
                if row is None:
                    current = conn.execute(text("""
                        SELECT * FROM collab.group_tasks WHERE task_id=:tid AND group_id=:gid
                    """), params).mappings().first()
                    if current is None:
                        raise ResourceNotFoundError("Group task unavailable")
                    return None, _to_task(current)
                task = self._handoff(conn, _to_task(row))
            if meta.report_for:
                # The delivery receipt and the message commit together. A failed insert keeps the root pending.
                consumed = conn.scalar(text("""
                    UPDATE collab.group_tasks p SET payload=payload-'report_pending', updated_at=now()
                    WHERE p.task_id=:root AND p.group_id=:gid AND p.owner_agent_id=:bot
                      AND p.initiator_principal_id=:pid AND p.payload->>'report_pending'='true'
                      AND p.payload->>'kind'='coordinator' AND NOT (p.payload ? 'dispatch_pending')
                      AND p.status IN ('COMPLETED','FAILED','CANCELLED')
                      AND NOT EXISTS (SELECT 1 FROM collab.group_tasks t WHERE t.parent_task_id=p.task_id
                        AND t.payload->>'kind'='execution' AND t.status NOT IN ('COMPLETED','FAILED','CANCELLED'))
                    RETURNING p.task_id
                """), {"root": meta.report_for, "gid": meta.group_id, "bot": meta.sender_id, "pid": ctx.principal_id})
                if not consumed:
                    return None, None
            saved = insert_message(conn, replace(node, tenant_id=ctx.tenant_id, parent_node_id=branch["head_node_id"]))
            conn.execute(text("""
                INSERT INTO collab.message_meta (
                    node_id, tenant_id, group_id, sender_kind, sender_id,
                    sender_name, sender_avatar, reply_to_node_id, mentions, proactive, schema_version, blocks, report_for
                ) VALUES (
                    :node_id, :tenant_id, :group_id, :sender_kind, :sender_id,
                    :sender_name, :sender_avatar, :reply_to_node_id, CAST(:mentions AS jsonb), :proactive,
                    :schema_version, CAST(:blocks AS jsonb), :report_for
                )
            """), {**vars(meta), "tenant_id": ctx.tenant_id, "node_id": saved.node_id,
                   "mentions": json.dumps(meta.mentions), "blocks": json.dumps(meta.blocks)})
            if queued_task:
                if (meta.sender_kind != "user" or queued_task.group_id != meta.group_id
                        or queued_task.trigger_message_id != saved.node_id):
                    raise RunConflictError("Invalid coordinator origin")
                task = self._reserve_coordinator(conn, ctx, queued_task)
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
