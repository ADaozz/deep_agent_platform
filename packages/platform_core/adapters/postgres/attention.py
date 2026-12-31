"""PostgreSQL-backed Attention Center projection & non-AI 24h activity aggregation."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.session_visibility import MANAGED_SESSION_ACCESS
from packages.platform_core.domain.attention import (
    ActivityOverview,
    AttentionItem,
    AttentionSeverity,
    AttentionType,
    BlockingAttentionItem,
    DeliverablePreview,
    GroupActivitySummary,
    StandaloneActivityItem,
)
from packages.platform_core.domain.connectors import CONNECTOR_CAPABILITY_PREFIX
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext

_STACK_RE = re.compile(r"(traceback \(most recent call last\):|file \"[^\"]+\", line \d+).*", re.IGNORECASE | re.DOTALL)
_SECRET_RE = re.compile(r"(sk-[a-zA-Z0-9_-]{8,}|bearer\s+[a-zA-Z0-9._-]{8,}|password\s*[:=]\s*\S+)", re.IGNORECASE)

_SEVERITY_ORDER = {"critical": 0, "high": 1, "normal": 2}


def _sanitize_reason(raw: str | None, *, fallback: str, max_len: int = 120) -> str:
    if not raw or not isinstance(raw, str):
        return fallback
    cleaned = _STACK_RE.sub("", raw).strip()
    cleaned = _SECRET_RE.sub("[REDACTED]", cleaned)
    first_line = " ".join(cleaned.splitlines()[0].split()) if cleaned else ""
    if not first_line:
        return fallback
    return (first_line[: max_len - 1] + "…") if len(first_line) > max_len else first_line


def _classify_run_wait(pending_interaction: Any) -> tuple[AttentionType, str, str, str]:
    pi = pending_interaction if isinstance(pending_interaction, dict) else {}
    interaction_id = str(pi.get("interaction_id") or pi.get("id") or "").strip()
    prompt = pi.get("prompt") if isinstance(pi.get("prompt"), dict) else {}
    fields = prompt.get("fields") if isinstance(prompt.get("fields"), list) else []
    kind = str(prompt.get("kind") or pi.get("kind") or "").lower()
    raw_title = prompt.get("title") or prompt.get("message") or ""

    has_secret = any(isinstance(f, dict) and str(f.get("type") or "").lower() == "secret" for f in fields)
    has_choice = kind in {"choice", "confirm"} or any(
        isinstance(f, dict) and str(f.get("type") or "").lower() in {"select", "radio", "choice", "confirm"}
        for f in fields
    )
    if has_secret:
        att_type: AttentionType = "secure_input"
        reason_code = "secure_input_required"
        fallback = "需要补充敏感凭证或安全参数以继续"
    elif has_choice:
        att_type = "human_choice"
        reason_code = "human_choice_required"
        fallback = "需要你做出选择后继续执行"
    else:
        att_type = "human_input"
        reason_code = "human_input_required"
        fallback = "需要你补充信息以继续任务"
    return att_type, reason_code, _sanitize_reason(str(raw_title), fallback=fallback), interaction_id


def _workflow_node_meta(dsl_snapshot: Any, node_id: str | None) -> tuple[list[str], list[str], str]:
    if not isinstance(dsl_snapshot, dict) or not node_id:
        return [], [], ""
    for node in dsl_snapshot.get("nodes") or []:
        if isinstance(node, dict) and str(node.get("id") or "") == node_id:
            principals = [
                str(p).strip() for p in (node.get("reviewer_principal_ids") or []) if str(p or "").strip()
            ]
            roles = [str(r).strip().lower() for r in (node.get("reviewer_roles") or []) if str(r or "").strip()]
            title = str(node.get("title") or "").strip()
            return principals, roles, title
    return [], [], ""


_LIVE_MANAGED_SESSION = f"c.status = 'active' AND {MANAGED_SESSION_ACCESS}"

# An existing projection can outlive its source grant. RLS on the item alone checks its stored assignee.
_VISIBLE_ITEM = f"""
    ai.tenant_id = :tid AND ai.status = 'open'
    AND (ai.group_id IS NULL OR (
        ai.visibility_scope = 'assignee' AND ai.assignee_id = :pid AND EXISTS (
            SELECT 1 FROM conversation.conversations c
            JOIN runtime.runs r USING (tenant_id, conversation_id)
            WHERE c.tenant_id = ai.tenant_id AND c.conversation_id = ai.session_id
              AND c.manager_group_id = ai.group_id AND r.run_id = ai.run_id AND r.principal_id = :pid
              AND {_LIVE_MANAGED_SESSION}
        )
    ))
"""

_CANDIDATE_RUNS = f"""
    SELECT r.run_id,
           r.tenant_id,
           r.principal_id,
           r.conversation_id,
           r.branch_id,
           r.status,
           r.turn_revision,
           r.pending_interaction,
           r.created_at,
           r.updated_at,
           t.name AS org_name,
           t.is_personal AS is_personal,
           c.project_id,
           p.name AS project_name,
           c.manager_kind,
           c.execution_policy->>'initiator_principal_id' AS initiator_id,
           cd.display_name AS connector_name,
           c.manager_group_id AS group_id,
           g.name AS group_name,
           c.manager_agent_id AS agent_id,
           ga.name AS agent_name,
           coalesce(nullif(c.title, ''), '未命名对话') AS session_title,
           CASE WHEN b.is_default THEN '主干' ELSE coalesce(nullif(b.name, ''), '分支') END AS branch_name,
           u.display_name AS assignee_name
    FROM runtime.runs r
    JOIN conversation.conversations c USING (tenant_id, conversation_id)
    JOIN conversation.branches b USING (tenant_id, conversation_id, branch_id)
    JOIN identity.tenants t ON t.tenant_id = r.tenant_id
    LEFT JOIN identity.projects p ON p.tenant_id = c.tenant_id AND p.project_id = c.project_id
    LEFT JOIN collab.groups g ON g.tenant_id = c.tenant_id AND g.group_id = c.manager_group_id
    LEFT JOIN collab.group_agents ga ON ga.tenant_id = c.tenant_id AND ga.agent_id = c.manager_agent_id
    LEFT JOIN capability.connector_installations ci
      ON ci.tenant_id = r.tenant_id AND r.pending_interaction->>'kind' = 'connector_auth'
     AND ci.installation_id = r.pending_interaction->>'installation_id'
    LEFT JOIN capability.connector_definitions cd
      ON cd.tenant_id = ci.tenant_id AND cd.definition_id = ci.definition_id AND cd.deleted_at IS NULL
    LEFT JOIN identity.users u ON u.principal_id = r.principal_id
    WHERE r.tenant_id = :tid
      AND (r.status IN ('WAITING_INPUT', 'FAILED') OR
           (c.manager_kind = 'group_agent' AND r.status IN ('CLEANUP_PENDING', 'WAITING_APPROVAL')))
      AND NOT b.archived
      AND c.status <> 'deleted'
      AND r.principal_id = :pid
      AND ((c.manager_kind = 'user' AND NOT EXISTS (
          SELECT 1 FROM collab.groups cg WHERE cg.tenant_id = c.tenant_id AND cg.conversation_id = c.conversation_id
      )) OR ({_LIVE_MANAGED_SESSION}))
      AND NOT EXISTS (
          SELECT 1 FROM runtime.runs newer
          WHERE newer.tenant_id = r.tenant_id
            AND newer.branch_id = r.branch_id
            AND (c.manager_kind = 'group_agent' OR newer.principal_id = :pid)
            AND (newer.created_at, newer.run_id) > (r.created_at, r.run_id)
      )
      AND (
          r.status <> 'FAILED'
          OR NOT EXISTS (
              SELECT 1 FROM runtime.attention_dismissals d
              WHERE d.tenant_id = :tid
                AND d.principal_id = :pid
                AND d.item_id = 'run:' || r.run_id
          )
      )
    ORDER BY r.updated_at DESC, r.run_id
    LIMIT 50
"""

_CANDIDATE_WORKFLOWS = """
    SELECT r.workflow_run_id,
           r.tenant_id,
           r.workflow_id,
           r.principal_id,
           r.status,
           r.dsl_snapshot,
           r.created_at,
           r.updated_at,
           t.name AS org_name,
           t.is_personal AS is_personal,
           w.project_id,
           p.name AS project_name,
           coalesce(nullif(r.dsl_snapshot->>'name', ''), nullif(w.name, ''), '工作流') AS workflow_name,
           u.display_name AS assignee_name,
           bn.node_id,
           bn.node_title,
           bn.attempt AS node_attempt,
           bn.status AS node_status,
           bn.pending_interaction AS node_pending_interaction,
           EXISTS (
               SELECT 1 FROM runtime.attention_items ai
               WHERE ai.tenant_id = r.tenant_id
                 AND ai.workflow_run_id = r.workflow_run_id
                 AND ai.status = 'open'
                 AND (ai.assignee_id = :pid OR :pid = ANY(ai.eligible_principal_ids))
           ) AS caller_assigned
    FROM workflow.runs r
    JOIN workflow.workflows w USING (tenant_id, workflow_id)
    JOIN identity.tenants t ON t.tenant_id = r.tenant_id
    LEFT JOIN identity.projects p ON p.tenant_id = w.tenant_id AND p.project_id = w.project_id
    LEFT JOIN identity.users u ON u.principal_id = r.principal_id
    LEFT JOIN LATERAL (
        SELECT nr.node_id,
               nr.attempt,
               nr.status,
               nr.pending_interaction,
               coalesce(
                   nullif(nr.pending_interaction->>'title', ''),
                   nullif(nr.pending_interaction #>> '{prompt,title}', ''),
                   nr.node_id
               ) AS node_title
        FROM workflow.node_runs nr
        WHERE nr.tenant_id = r.tenant_id
          AND nr.workflow_run_id = r.workflow_run_id
          AND (
              (r.status IN ('WAITING_APPROVAL', 'WAITING_INPUT') AND nr.status IN ('WAITING_APPROVAL', 'WAITING_INPUT'))
              OR (r.status = 'FAILED' AND nr.status = 'FAILED')
          )
        ORDER BY nr.updated_at DESC, nr.node_id
        LIMIT 1
    ) bn ON true
    WHERE r.tenant_id = :tid
      AND NOT w.archived
      AND r.trigger_type NOT IN ('test', 'api')
      AND COALESCE(r.environment, 'legacy') <> 'debug'
      AND (
          r.status IN ('WAITING_APPROVAL', 'WAITING_INPUT')
          OR (
              r.status = 'FAILED'
              AND r.principal_id = :pid
              AND r.updated_at >= now() - interval '7 days'
              AND NOT EXISTS (
                  SELECT 1 FROM runtime.attention_dismissals d
                  WHERE d.tenant_id = :tid
                    AND d.principal_id = :pid
                    AND d.item_id = 'wfr:' || r.workflow_run_id
              )
          )
      )
    ORDER BY r.updated_at DESC, r.workflow_run_id
    LIMIT 50
"""

_CANDIDATE_CONNECTIONS = f"""
    SELECT cc.connection_id,
           cc.installation_id,
           cd.display_name,
           cd.slug,
           ci.project_id,
           p.name AS project_name,
           t.name AS org_name,
           t.is_personal AS is_personal,
           cc.created_at,
           cc.updated_at,
           u.display_name AS assignee_name
    FROM capability.connector_connections cc
    JOIN capability.connector_installations ci USING (tenant_id, installation_id)
    JOIN capability.connector_definitions cd USING (tenant_id, definition_id)
    JOIN identity.tenants t ON t.tenant_id = cc.tenant_id
    LEFT JOIN identity.projects p ON p.tenant_id = cc.tenant_id AND p.project_id = ci.project_id
    LEFT JOIN identity.users u ON u.principal_id = cc.principal_id
    WHERE cc.tenant_id = :tid
      AND cc.principal_id = :pid
      AND cc.revoked_at IS NULL
      AND cc.status IN ('expired', 'error')
      AND ci.enabled
      AND ci.revoked_at IS NULL
      AND cd.enabled
      AND cd.deleted_at IS NULL
      AND (
          EXISTS (
              SELECT 1 FROM runtime.runs r
              JOIN conversation.conversations c USING (tenant_id, conversation_id)
              WHERE r.tenant_id = :tid AND r.principal_id = :pid AND c.status <> 'deleted'
                AND (c.manager_kind = 'user' OR ({_LIVE_MANAGED_SESSION}))
                AND r.status IN ('RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT', 'FAILED')
                AND r.updated_at >= now() - interval '24 hours'
                AND (r.connector_calls ? (:prefix || ci.installation_id)
                     OR r.connector_calls ? ci.installation_id
                     OR strpos(lower(coalesce(r.error_message, '')), lower(ci.installation_id)) > 0
                     OR strpos(lower(coalesce(r.error_message, '')), lower(nullif(cd.slug, ''))) > 0)
          )
          OR EXISTS (
              SELECT 1 FROM workflow.runs wr
              JOIN workflow.workflows w USING (tenant_id, workflow_id)
              WHERE wr.tenant_id = :tid AND wr.principal_id = :pid AND NOT w.archived
                AND wr.trigger_type <> 'api'
                AND wr.status IN ('RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT', 'FAILED')
                AND wr.updated_at >= now() - interval '24 hours'
                AND strpos(lower(coalesce(wr.error_message, '')), lower(ci.installation_id)) > 0
          )
      )
    ORDER BY cc.updated_at DESC, cc.connection_id
    LIMIT 10
"""


def _row_to_blocking_item(row: Any) -> BlockingAttentionItem:
    meta = row["metadata"] if isinstance(row["metadata"], dict) else {}
    return BlockingAttentionItem(
        id=str(row["id"]),
        tenant_id=str(row["tenant_id"]),
        dedup_key=str(row["dedup_key"]),
        type=row["type"],
        reason_code=str(row["reason_code"] or ""),
        title=str(row["title"]),
        description=str(row["description"] or ""),
        severity=row["severity"],
        status=row["status"],
        version=int(row["version"] or 1),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        org_id=row["org_id"],
        org_name=meta.get("org_name"),
        is_personal=bool(meta.get("is_personal", False)),
        project_id=row["project_id"],
        project_name=meta.get("project_name"),
        group_id=row["group_id"],
        group_name=meta.get("group_name"),
        agent_id=row["agent_id"],
        agent_name=meta.get("agent_name"),
        session_id=row["session_id"],
        session_title=meta.get("session_title"),
        branch_id=row["branch_id"],
        branch_name=meta.get("branch_name"),
        run_id=row["run_id"],
        workflow_id=row["workflow_id"],
        workflow_name=meta.get("workflow_name"),
        workflow_run_id=row["workflow_run_id"],
        node_id=row["node_id"],
        node_title=meta.get("node_title"),
        interaction_id=row["interaction_id"],
        installation_id=row["installation_id"],
        assignee_id=row["assignee_id"],
        assignee_name=meta.get("assignee_name"),
        visibility_scope=row["visibility_scope"],
        eligible_principal_ids=tuple(row["eligible_principal_ids"] or ()),
        metadata=meta,
        resolved_at=row["resolved_at"],
        resolved_by=row["resolved_by"],
    )


def _to_legacy_item(item: BlockingAttentionItem, viewer_principal_id: str) -> AttentionItem:
    meta = item.metadata if isinstance(item.metadata, dict) else {}
    legacy_id = str(meta.get("legacy_item_id") or item.id)
    target: dict[str, str] = {}
    if item.workflow_id:
        target["workflow_id"] = item.workflow_id
    if item.workflow_run_id:
        target["workflow_run_id"] = item.workflow_run_id
    if item.node_id:
        target["node_id"] = item.node_id
    if item.run_id:
        target["run_id"] = item.run_id
    if item.session_id:
        target["conversation_id"] = item.session_id
    if item.session_title:
        target["conversation_title"] = item.session_title
    if item.branch_id:
        target["branch_id"] = item.branch_id
    if item.branch_name:
        target["branch_name"] = item.branch_name
    if item.installation_id:
        target["installation_id"] = item.installation_id
    subject = str(meta.get("legacy_subject") or item.title or "")
    return AttentionItem(
        item_id=legacy_id,
        tenant_id=item.tenant_id,
        principal_id=item.assignee_id or viewer_principal_id,
        kind=item.legacy_kind,
        subject=subject,
        updated_at=item.updated_at,
        target=target,
    )


class PostgresAttentionInbox(PostgresRepository):
    """Unified RLS-isolated persistence & SQL projection for the global Attention Center."""

    def _caller_workflow_roles(self, conn: Any, ctx: TenantContext, project_id: str | None) -> set[str]:
        roles = {ctx.role.value.lower()}
        if project_id:
            pm = conn.execute(
                text(
                    "SELECT role FROM identity.project_members "
                    "WHERE tenant_id = :tid AND project_id = :pid AND principal_id = :uid"
                ),
                {"tid": ctx.tenant_id, "pid": project_id, "uid": ctx.principal_id},
            ).scalar()
            if pm:
                roles.add(str(pm).lower())
        return roles

    def _resolve_workflow_eligible_principals(
        self,
        conn: Any,
        *,
        tenant_id: str,
        project_id: str | None,
        allowed_principals: list[str],
        allowed_roles: list[str],
    ) -> list[str]:
        if not allowed_principals and not allowed_roles:
            return []
        eligible: set[str] = set(allowed_principals)
        if allowed_roles:
            org_rows = conn.execute(
                text(
                    "SELECT principal_id, lower(role) AS role FROM identity.memberships WHERE tenant_id = :tid"
                ),
                {"tid": tenant_id},
            ).all()
            role_set = set(allowed_roles)
            for pid, role in org_rows:
                if role in role_set:
                    eligible.add(str(pid))
            if project_id:
                pm_rows = conn.execute(
                    text(
                        "SELECT principal_id, lower(role) AS role FROM identity.project_members "
                        "WHERE tenant_id = :tid AND project_id = :pid"
                    ),
                    {"tid": tenant_id, "pid": project_id},
                ).all()
                for pid, role in pm_rows:
                    if role in role_set:
                        eligible.add(str(pid))
        return sorted(eligible)

    def _collect_candidates(self, conn: Any, ctx: TenantContext) -> list[dict[str, Any]]:
        candidates: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        waiting_installations: set[str] = set()

        # 1. Agent & Managed Session Runs (HITL wait + unrecoverable failed)
        run_rows = conn.execute(text(_CANDIDATE_RUNS), {"tid": ctx.tenant_id, "pid": ctx.principal_id}).mappings()
        for r in run_rows:
            is_managed = r["manager_kind"] == "group_agent"
            if is_managed and (not r["group_id"] or r["initiator_id"] != ctx.principal_id
                               or r["principal_id"] != ctx.principal_id):
                continue
            installation_id = None
            if r["status"] in {"FAILED", "CLEANUP_PENDING"}:
                dedup_key = f"run:{r['run_id']}:failed"
                att_type: AttentionType = "execution_failed"
                severity: AttentionSeverity = "high"
                reason_code = "agent_execution_failed"
                desc = "执行中断，请核实已有结果" if r["status"] == "CLEANUP_PENDING" else "任务未完成，请检查执行会话"
                interaction_id = None
                legacy_subject = ""
            else:
                pending = r["pending_interaction"] if isinstance(r["pending_interaction"], dict) else {}
                if is_managed and pending.get("kind") == "connector_auth" and pending.get("installation_id"):
                    installation_id = str(pending["installation_id"])
                    waiting_installations.add(installation_id)
                    interaction_id = str(pending.get("interaction_id") or "")
                    att_type, reason_code = "connector_auth", "connector_auth_expired"
                    legacy_subject = r["connector_name"] or "连接器"
                    desc = f"请重新授权「{legacy_subject}」后继续任务"
                    severity = "critical"
                else:
                    prompt = pending.get("prompt")
                    if is_managed and isinstance(prompt, dict):
                        prompt = {"kind": prompt.get("kind"), "fields": prompt.get("fields")}
                        pending = {**pending, "prompt": prompt}
                    att_type, reason_code, desc, interaction_id = _classify_run_wait(pending)
                    severity = "high" if att_type == "secure_input" else "normal"
                    legacy_subject = _sanitize_reason(prompt.get("title"), fallback="") if isinstance(prompt, dict) else ""
                suffix = f"wait:{interaction_id}" if interaction_id else f"wait:t{int(r['turn_revision'] or 0)}"
                dedup_key = f"run:{r['run_id']}:{suffix}"

            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            candidates.append(
                {
                    "dedup_key": dedup_key,
                    "org_id": r["tenant_id"],
                    "project_id": r["project_id"],
                    "group_id": r["group_id"],
                    "agent_id": r["agent_id"],
                    "session_id": r["conversation_id"],
                    "branch_id": r["branch_id"],
                    "run_id": r["run_id"],
                    "workflow_id": None,
                    "workflow_run_id": None,
                    "node_id": None,
                    "interaction_id": interaction_id or None,
                    "installation_id": installation_id,
                    "assignee_id": r["principal_id"],
                    "visibility_scope": "assignee",
                    "eligible_principal_ids": [r["principal_id"]],
                    "type": att_type,
                    "reason_code": reason_code,
                    "title": r["session_title"],
                    "description": desc,
                    "severity": severity,
                    "source_created_at": r["created_at"],
                    "source_updated_at": r["updated_at"],
                    "metadata": {
                        "legacy_item_id": f"run:{r['run_id']}",
                        "legacy_subject": legacy_subject,
                        "org_name": r["org_name"],
                        "is_personal": bool(r["is_personal"]),
                        "project_name": r["project_name"],
                        "group_name": r["group_name"],
                        "agent_name": r["agent_name"],
                        "session_title": r["session_title"],
                        "branch_name": r["branch_name"],
                        "assignee_name": r["assignee_name"],
                    },
                }
            )

        # 2. Workflow Runs & Blocked Nodes
        wf_rows = conn.execute(text(_CANDIDATE_WORKFLOWS), {"tid": ctx.tenant_id, "pid": ctx.principal_id}).mappings()
        for r in wf_rows:
            node_id = r["node_id"]
            allowed_principals, allowed_roles, dsl_node_title = _workflow_node_meta(r["dsl_snapshot"], node_id)
            resolved_node_title = dsl_node_title or str(r["node_title"] or "").strip()
            wf_installation_id: str | None = None
            if r["status"] == "FAILED":
                dedup_key = f"wfr:{r['workflow_run_id']}:failed"
                att_type = "execution_failed"
                severity = "high"
                reason_code = "workflow_execution_failed"
                node_label = f"「{resolved_node_title}」" if resolved_node_title else ""
                desc = f"工作流节点{node_label}执行失败，请查看运行详情"
                visibility_scope = "assignee"
                eligible_ids = [r["principal_id"]]
            else:
                if not allowed_principals and not allowed_roles:
                    if r["principal_id"] != ctx.principal_id and not bool(r["caller_assigned"]):
                        continue
                    visibility_scope = "workflow_reviewers" if bool(r["caller_assigned"]) else "assignee"
                    eligible_ids = [r["principal_id"]]
                else:
                    caller_roles = self._caller_workflow_roles(conn, ctx, r["project_id"])
                    if (
                        not bool(r["caller_assigned"])
                        and ctx.principal_id not in allowed_principals
                        and not (caller_roles & set(allowed_roles))
                    ):
                        continue
                    visibility_scope = "workflow_reviewers"
                    eligible_ids = self._resolve_workflow_eligible_principals(
                        conn,
                        tenant_id=r["tenant_id"],
                        project_id=r["project_id"],
                        allowed_principals=allowed_principals,
                        allowed_roles=allowed_roles,
                    )

                attempt = int(r["node_attempt"] or 1)
                dedup_key = f"wfr:{r['workflow_run_id']}:node:{node_id or 'root'}:{attempt}"
                pi = r["node_pending_interaction"] if isinstance(r["node_pending_interaction"], dict) else {}
                if r["status"] == "WAITING_INPUT" and str(pi.get("kind") or "") == "credential_recovery":
                    att_type = "connector_auth"
                    reason_code = "workflow_credential_recovery"
                    desc = _sanitize_reason(
                        str(pi.get("message") or f"节点「{resolved_node_title}」凭证不可用或已失效，请修复后继续运行"),
                        fallback="工作流节点凭证失效，请添加或刷新连接凭证后继续运行",
                    )
                    severity = "critical"
                    wf_installation_id = str(pi.get("connector_id") or "").strip() or None
                elif r["status"] == "WAITING_INPUT":
                    att_type = "human_input"
                    reason_code = "workflow_human_input"
                    # Privacy: never include sensitive prompt text in platform notifications
                    desc = _sanitize_reason(
                        f"节点「{resolved_node_title}」等待人工补充信息" if resolved_node_title else "等待人工补充信息以继续工作流",
                        fallback="等待人工补充信息以继续工作流",
                    )
                    severity = "high"
                else:
                    att_type = "human_approval"
                    reason_code = "workflow_human_approval"
                    desc = _sanitize_reason(
                        f"节点「{resolved_node_title}」等待人工确认" if resolved_node_title else "等待人工确认以继续工作流",
                        fallback="等待人工确认以继续工作流",
                    )
                    severity = "high"

            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)
            candidates.append(
                {
                    "dedup_key": dedup_key,
                    "org_id": r["tenant_id"],
                    "project_id": r["project_id"],
                    "group_id": None,
                    "agent_id": None,
                    "session_id": None,
                    "branch_id": None,
                    "run_id": None,
                    "workflow_id": r["workflow_id"],
                    "workflow_run_id": r["workflow_run_id"],
                    "node_id": r["node_id"],
                    "interaction_id": None,
                    "installation_id": wf_installation_id,
                    "assignee_id": r["principal_id"],
                    "visibility_scope": visibility_scope,
                    "eligible_principal_ids": eligible_ids,
                    "type": att_type,
                    "reason_code": reason_code,
                    "title": r["workflow_name"],
                    "description": desc,
                    "severity": severity,
                    "source_created_at": r["created_at"],
                    "source_updated_at": r["updated_at"],
                    "metadata": {
                        "legacy_item_id": f"wfr:{r['workflow_run_id']}",
                        "legacy_subject": r["workflow_name"],
                        "org_name": r["org_name"],
                        "is_personal": bool(r["is_personal"]),
                        "project_name": r["project_name"],
                        "workflow_name": r["workflow_name"],
                        "node_title": resolved_node_title or r["node_title"],
                        "assignee_name": r["assignee_name"],
                    },
                }
            )

        # 3. Expired / Errored Connector Auth actively blocking recent execution
        conn_rows = conn.execute(
            text(_CANDIDATE_CONNECTIONS),
            {"tid": ctx.tenant_id, "pid": ctx.principal_id, "prefix": CONNECTOR_CAPABILITY_PREFIX},
        ).mappings()
        for c in conn_rows:
            dedup_key = f"conn:{c['connection_id']}"
            if dedup_key in seen_keys or c["installation_id"] in waiting_installations:
                continue
            seen_keys.add(dedup_key)
            candidates.append(
                {
                    "dedup_key": dedup_key,
                    "org_id": ctx.tenant_id,
                    "project_id": c["project_id"],
                    "group_id": None,
                    "agent_id": None,
                    "session_id": None,
                    "branch_id": None,
                    "run_id": None,
                    "workflow_id": None,
                    "workflow_run_id": None,
                    "node_id": None,
                    "interaction_id": None,
                    "installation_id": c["installation_id"],
                    "assignee_id": ctx.principal_id,
                    "visibility_scope": "assignee",
                    "eligible_principal_ids": [ctx.principal_id],
                    "type": "connector_auth",
                    "reason_code": "connector_auth_expired",
                    "title": c["display_name"],
                    "description": f"连接器「{c['display_name']}」授权已失效，请重新授权连接",
                    "severity": "critical",
                    "source_created_at": c["created_at"],
                    "source_updated_at": c["updated_at"],
                    "metadata": {
                        "legacy_item_id": f"conn:{c['connection_id']}",
                        "legacy_subject": c["display_name"],
                        "org_name": c["org_name"],
                        "is_personal": bool(c["is_personal"]),
                        "project_name": c["project_name"],
                        "assignee_name": c["assignee_name"],
                    },
                }
            )
        return candidates

    def sync_and_list_open(
        self, ctx: TenantContext, *, record_events: bool = True
    ) -> tuple[list[BlockingAttentionItem], list[dict[str, Any]]]:
        events: list[dict[str, Any]] = []
        with self._db.tenant_transaction(ctx) as conn:
            candidates = self._collect_candidates(conn, ctx)
            existing_rows = {
                row["dedup_key"]: row
                for row in conn.execute(
                    text(f"SELECT * FROM runtime.attention_items ai WHERE {_VISIBLE_ITEM}"),
                    {"tid": ctx.tenant_id, "pid": ctx.principal_id},
                ).mappings()
            }
            live_keys: set[str] = set()
            now = datetime.now(UTC)

            for cand in candidates:
                dk = cand["dedup_key"]
                live_keys.add(dk)
                prev = existing_rows.get(dk)
                meta_json = json.dumps(cand["metadata"], ensure_ascii=False)
                if prev is None:
                    inserted = conn.execute(
                        text(
                            """
                            INSERT INTO runtime.attention_items (
                                id, tenant_id, dedup_key, org_id, project_id, group_id, agent_id,
                                session_id, branch_id, run_id, workflow_id, workflow_run_id,
                                node_id, interaction_id, installation_id, assignee_id,
                                visibility_scope, eligible_principal_ids, type, reason_code,
                                title, description, severity, status, version, metadata,
                                created_at, updated_at
                            )
                            VALUES (
                                :id, :tid, :dk, :org_id, :project_id, :group_id, :agent_id,
                                :session_id, :branch_id, :run_id, :workflow_id, :workflow_run_id,
                                :node_id, :interaction_id, :installation_id, :assignee_id,
                                :vis, :eligible, :type, :reason_code,
                                :title, :description, :severity, 'open', 1, CAST(:meta AS jsonb),
                                :created_at, :updated_at
                            )
                            ON CONFLICT (tenant_id, dedup_key) DO UPDATE SET
                                org_id = EXCLUDED.org_id,
                                project_id = EXCLUDED.project_id,
                                group_id = EXCLUDED.group_id,
                                agent_id = EXCLUDED.agent_id,
                                session_id = EXCLUDED.session_id,
                                branch_id = EXCLUDED.branch_id,
                                run_id = EXCLUDED.run_id,
                                workflow_id = EXCLUDED.workflow_id,
                                workflow_run_id = EXCLUDED.workflow_run_id,
                                node_id = EXCLUDED.node_id,
                                interaction_id = EXCLUDED.interaction_id,
                                installation_id = EXCLUDED.installation_id,
                                assignee_id = CASE WHEN EXCLUDED.group_id IS NOT NULL THEN EXCLUDED.assignee_id
                                    ELSE COALESCE(runtime.attention_items.assignee_id, EXCLUDED.assignee_id) END,
                                visibility_scope = EXCLUDED.visibility_scope,
                                eligible_principal_ids = EXCLUDED.eligible_principal_ids,
                                type = EXCLUDED.type,
                                reason_code = EXCLUDED.reason_code,
                                title = EXCLUDED.title,
                                description = EXCLUDED.description,
                                severity = EXCLUDED.severity,
                                status = 'open',
                                resolved_at = NULL,
                                resolved_by = NULL,
                                version = runtime.attention_items.version + 1,
                                metadata = EXCLUDED.metadata,
                                updated_at = EXCLUDED.updated_at
                            RETURNING *, (xmax = 0) AS was_inserted
                            """
                        ),
                        {
                            "id": f"att_{uuid4().hex[:18]}",
                            "tid": ctx.tenant_id,
                            "dk": dk,
                            "org_id": cand["org_id"],
                            "project_id": cand["project_id"],
                            "group_id": cand["group_id"],
                            "agent_id": cand["agent_id"],
                            "session_id": cand["session_id"],
                            "branch_id": cand["branch_id"],
                            "run_id": cand["run_id"],
                            "workflow_id": cand["workflow_id"],
                            "workflow_run_id": cand["workflow_run_id"],
                            "node_id": cand["node_id"],
                            "interaction_id": cand["interaction_id"],
                            "installation_id": cand["installation_id"],
                            "assignee_id": cand["assignee_id"],
                            "vis": cand["visibility_scope"],
                            "eligible": cand["eligible_principal_ids"],
                            "type": cand["type"],
                            "reason_code": cand["reason_code"],
                            "title": cand["title"],
                            "description": cand["description"],
                            "severity": cand["severity"],
                            "meta": meta_json,
                            "created_at": cand["source_created_at"] or now,
                            "updated_at": cand["source_updated_at"] or now,
                        },
                    ).mappings().one()
                    if record_events:
                        ev_type = "attention.created" if inserted["was_inserted"] or int(inserted["version"]) <= 2 else "attention.updated"
                        events.append({"event_type": ev_type, "item": _row_to_blocking_item(inserted)})
                else:
                    changed = (
                        prev["type"] != cand["type"]
                        or prev["title"] != cand["title"]
                        or prev["description"] != cand["description"]
                        or prev["severity"] != cand["severity"]
                        or list(prev["eligible_principal_ids"] or []) != list(cand["eligible_principal_ids"])
                    )
                    if changed:
                        updated = conn.execute(
                            text(
                                """
                                UPDATE runtime.attention_items
                                SET org_id = :org_id,
                                    project_id = :project_id,
                                    group_id = :group_id,
                                    agent_id = :agent_id,
                                    node_id = :node_id,
                                    visibility_scope = :vis,
                                    eligible_principal_ids = :eligible,
                                    type = :type,
                                    reason_code = :reason_code,
                                    title = :title,
                                    description = :description,
                                    severity = :severity,
                                    metadata = CAST(:meta AS jsonb),
                                    version = version + 1,
                                    updated_at = :now
                                WHERE id = :id AND tenant_id = :tid
                                RETURNING *
                                """
                            ),
                            {
                                "id": prev["id"],
                                "tid": ctx.tenant_id,
                                "org_id": cand["org_id"],
                                "project_id": cand["project_id"],
                                "group_id": cand["group_id"],
                                "agent_id": cand["agent_id"],
                                "node_id": cand["node_id"],
                                "vis": cand["visibility_scope"],
                                "eligible": cand["eligible_principal_ids"],
                                "type": cand["type"],
                                "reason_code": cand["reason_code"],
                                "title": cand["title"],
                                "description": cand["description"],
                                "severity": cand["severity"],
                                "meta": meta_json,
                                "now": now,
                            },
                        ).mappings().one()
                        if record_events:
                            events.append({"event_type": "attention.updated", "item": _row_to_blocking_item(updated)})

            # Resolve previously open items visible to this caller that are no longer live
            stale_ids = [row["id"] for dk, row in existing_rows.items() if dk not in live_keys]
            if stale_ids:
                resolved_rows = conn.execute(
                    text(
                        """
                        UPDATE runtime.attention_items
                        SET status = 'resolved',
                            resolved_at = :now,
                            resolved_by = :pid,
                            version = version + 1,
                            updated_at = :now
                        WHERE tenant_id = :tid
                          AND id = ANY(:ids)
                          AND status = 'open'
                        RETURNING *
                        """
                    ),
                    {"tid": ctx.tenant_id, "ids": stale_ids, "now": now, "pid": ctx.principal_id},
                ).mappings()
                if record_events:
                    for rr in resolved_rows:
                        events.append({"event_type": "attention.resolved", "item": _row_to_blocking_item(rr)})

            open_rows = conn.execute(
                text(
                    f"SELECT * FROM runtime.attention_items ai WHERE {_VISIBLE_ITEM} "
                    "ORDER BY created_at ASC, id ASC"
                ),
                {"tid": ctx.tenant_id, "pid": ctx.principal_id},
            ).mappings()
            items = [_row_to_blocking_item(row) for row in open_rows]
            items.sort(key=lambda it: (_SEVERITY_ORDER.get(it.severity, 9), it.created_at, it.id))
            return items, events

    def pending(self, ctx: TenantContext) -> list[AttentionItem]:
        items, _ = self.sync_and_list_open(ctx, record_events=False)
        return [_to_legacy_item(item, ctx.principal_id) for item in items]

    def count_open(self, ctx: TenantContext) -> int:
        items, _ = self.sync_and_list_open(ctx, record_events=False)
        return len(items)

    def dismiss_failure(self, ctx: TenantContext, run_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            changed = conn.execute(
                text(
                    f"""
                    INSERT INTO runtime.attention_dismissals (tenant_id, principal_id, item_id, dismissed_at)
                    SELECT r.tenant_id, r.principal_id, 'run:' || r.run_id, now() FROM runtime.runs r
                    JOIN conversation.conversations c USING (tenant_id, conversation_id)
                    WHERE r.tenant_id = :tid AND r.principal_id = :pid AND r.run_id = :rid AND r.status = 'FAILED'
                      AND (c.manager_kind = 'user' OR ({_LIVE_MANAGED_SESSION}))
                    ON CONFLICT (tenant_id, principal_id, item_id) DO UPDATE SET dismissed_at = now()
                    """
                ),
                {"tid": ctx.tenant_id, "pid": ctx.principal_id, "rid": run_id},
            ).rowcount
            if not changed:
                return False
            conn.execute(
                text(
                    """
                    UPDATE runtime.attention_items
                    SET status = 'dismissed', resolved_at = now(), resolved_by = :pid,
                        version = version + 1, updated_at = now()
                    WHERE tenant_id = :tid AND run_id = :rid AND type = 'execution_failed' AND status = 'open'
                    """
                ),
                {"tid": ctx.tenant_id, "pid": ctx.principal_id, "rid": run_id},
            )
            return changed > 0

    def dismiss_item(self, ctx: TenantContext, item_id_or_key: str) -> bool:
        if item_id_or_key.startswith("run:"):
            return self.dismiss_failure(ctx, item_id_or_key.removeprefix("run:"))
        if item_id_or_key.startswith("wfr:"):
            wfr_id = item_id_or_key.removeprefix("wfr:")
            with self._db.tenant_transaction(ctx) as conn:
                changed = conn.execute(
                    text(
                        """
                        INSERT INTO runtime.attention_dismissals (tenant_id, principal_id, item_id, dismissed_at)
                        SELECT tenant_id, principal_id, 'wfr:' || workflow_run_id, now() FROM workflow.runs
                        WHERE tenant_id = :tid AND principal_id = :pid AND workflow_run_id = :wfr AND status = 'FAILED'
                        ON CONFLICT (tenant_id, principal_id, item_id) DO UPDATE SET dismissed_at = now()
                        """
                    ),
                    {"tid": ctx.tenant_id, "pid": ctx.principal_id, "wfr": wfr_id},
                ).rowcount
                conn.execute(
                    text(
                        """
                        UPDATE runtime.attention_items
                        SET status = 'dismissed', resolved_at = now(), resolved_by = :pid,
                            version = version + 1, updated_at = now()
                        WHERE tenant_id = :tid AND workflow_run_id = :wfr AND type = 'execution_failed' AND status = 'open'
                        """
                    ),
                    {"tid": ctx.tenant_id, "pid": ctx.principal_id, "wfr": wfr_id},
                )
                return changed > 0

        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"SELECT * FROM runtime.attention_items ai WHERE {_VISIBLE_ITEM} AND ai.id = :id"),
                {"tid": ctx.tenant_id, "pid": ctx.principal_id, "id": item_id_or_key},
            ).mappings().first()
            if row is None:
                return False
            if row["type"] != "execution_failed":
                raise AuthorizationError("未解决的阻塞确认事项不能通过忽略关闭，请先处理原任务")
            if row["run_id"]:
                conn.execute(
                    text(
                        """
                        INSERT INTO runtime.attention_dismissals (tenant_id, principal_id, item_id, dismissed_at)
                        VALUES (:tid, :pid, :item_id, now())
                        ON CONFLICT (tenant_id, principal_id, item_id) DO UPDATE SET dismissed_at = now()
                        """
                    ),
                    {"tid": ctx.tenant_id, "pid": ctx.principal_id, "item_id": f"run:{row['run_id']}"},
                )
            elif row["workflow_run_id"]:
                conn.execute(
                    text(
                        """
                        INSERT INTO runtime.attention_dismissals (tenant_id, principal_id, item_id, dismissed_at)
                        VALUES (:tid, :pid, :item_id, now())
                        ON CONFLICT (tenant_id, principal_id, item_id) DO UPDATE SET dismissed_at = now()
                        """
                    ),
                    {"tid": ctx.tenant_id, "pid": ctx.principal_id, "item_id": f"wfr:{row['workflow_run_id']}"},
                )
            conn.execute(
                text(
                    """
                    UPDATE runtime.attention_items
                    SET status = 'dismissed', resolved_at = now(), resolved_by = :pid,
                        version = version + 1, updated_at = now()
                    WHERE tenant_id = :tid AND id = :id
                    """
                ),
                {"tid": ctx.tenant_id, "pid": ctx.principal_id, "id": row["id"]},
            )
            return True

    def transfer_assignee(
        self, ctx: TenantContext, item_id: str, new_assignee_id: str
    ) -> BlockingAttentionItem:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"SELECT * FROM runtime.attention_items ai WHERE {_VISIBLE_ITEM} AND ai.id = :id"),
                {"tid": ctx.tenant_id, "pid": ctx.principal_id, "id": item_id},
            ).mappings().first()
            if row is None:
                raise ResourceNotFoundError(f"Attention item '{item_id}' not found")
            if row["visibility_scope"] == "assignee" and not row["workflow_id"]:
                raise AuthorizationError("个人对话或连接器阻塞仅限本人处理，不支持转交他人")
            target_user = conn.execute(
                text(
                    "SELECT u.principal_id, u.display_name "
                    "FROM identity.memberships m JOIN identity.users u USING (principal_id) "
                    "WHERE m.tenant_id = :tid AND m.principal_id = :target"
                ),
                {"tid": ctx.tenant_id, "target": new_assignee_id},
            ).mappings().first()
            if target_user is None:
                raise AuthorizationError("目标成员不属于当前组织，无法转交事项")

            eligible: list[str] = list(row["eligible_principal_ids"] or [])
            if new_assignee_id not in eligible:
                eligible.append(new_assignee_id)
            meta = dict(row["metadata"] or {})
            meta["assignee_name"] = target_user["display_name"]
            updated = conn.execute(
                text(
                    """
                    UPDATE runtime.attention_items
                    SET assignee_id = :new_assignee,
                        visibility_scope = CASE WHEN workflow_id IS NOT NULL THEN 'workflow_reviewers' ELSE visibility_scope END,
                        eligible_principal_ids = :eligible,
                        metadata = CAST(:meta AS jsonb),
                        version = version + 1,
                        updated_at = now()
                    WHERE tenant_id = :tid AND id = :id
                    RETURNING *
                    """
                ),
                {
                    "tid": ctx.tenant_id,
                    "id": item_id,
                    "new_assignee": new_assignee_id,
                    "eligible": eligible,
                    "meta": json.dumps(meta, ensure_ascii=False),
                },
            ).mappings().one()
            return _row_to_blocking_item(updated)

    def activity_overview(self, ctx: TenantContext, *, window_hours: int = 24) -> ActivityOverview:
        """Pure SQL structured aggregation over recent window (ZERO LLM calls)."""
        hours = max(1, min(168, int(window_hours)))
        now = datetime.now(UTC)
        since = now - timedelta(hours=hours)

        with self._db.tenant_transaction(ctx, reuse_plan=True) as conn:
            tenant_name = conn.execute(
                text("SELECT name FROM identity.tenants WHERE tenant_id = :tid"),
                {"tid": ctx.tenant_id},
            ).scalar()

            # Top active groups accessible to caller via membership
            group_rows = conn.execute(
                text(
                    """
                    SELECT g.group_id,
                           g.name AS group_name,
                           g.tenant_id AS org_id,
                           t.name AS org_name,
                           g.project_id,
                           p.name AS project_name,
                           coalesce(runs_agg.cnt, 0) AS session_run_count,
                           coalesce(wf_agg.cnt, 0) AS workflow_run_count,
                           coalesce(agent_agg.cnt, 0) AS active_agent_count,
                           coalesce(art_agg.cnt, 0) AS new_file_count,
                           latest_msg.sender_name AS latest_sender_name,
                           latest_msg.excerpt AS latest_message_excerpt,
                           greatest(
                               g.updated_at,
                               coalesce(runs_agg.last_at, g.created_at),
                               coalesce(art_agg.last_at, g.created_at),
                               coalesce(latest_msg.last_at, g.created_at)
                           ) AS last_activity_at
                    FROM collab.groups g
                    JOIN collab.group_members gm
                      ON gm.tenant_id = g.tenant_id AND gm.group_id = g.group_id AND gm.principal_id = :pid
                    JOIN identity.tenants t ON t.tenant_id = g.tenant_id
                    LEFT JOIN identity.projects p ON p.tenant_id = g.tenant_id AND p.project_id = g.project_id
                    LEFT JOIN LATERAL (
                        SELECT count(*) AS cnt, max(r.updated_at) AS last_at
                        FROM runtime.runs r
                        JOIN conversation.conversations mc USING (tenant_id, conversation_id)
                        WHERE r.tenant_id = g.tenant_id
                          AND r.created_at >= :since
                          AND (
                              mc.conversation_id = g.conversation_id
                              OR (mc.manager_kind = 'group_agent' AND mc.manager_group_id = g.group_id)
                          )
                    ) runs_agg ON true
                    LEFT JOIN LATERAL (
                        SELECT count(*) AS cnt
                        FROM workflow.runs wr
                        JOIN workflow.workflows w USING (tenant_id, workflow_id)
                        WHERE wr.tenant_id = g.tenant_id
                          AND wr.created_at >= :since
                          AND NOT w.archived
                          AND wr.trigger_type <> 'test'
                          AND g.project_id IS NOT NULL
                          AND w.project_id = g.project_id
                    ) wf_agg ON true
                    LEFT JOIN LATERAL (
                        SELECT count(DISTINCT agent_key) AS cnt
                        FROM (
                            SELECT gt.owner_agent_id AS agent_key
                            FROM collab.group_tasks gt
                            WHERE gt.tenant_id = g.tenant_id AND gt.group_id = g.group_id
                              AND gt.updated_at >= :since AND gt.owner_agent_id IS NOT NULL
                              AND (gt.payload->>'kind' = 'coordinator'
                                   OR (gt.payload->>'kind' = 'execution' AND gt.initiator_principal_id = :pid))
                            UNION ALL
                            SELECT mm.sender_id AS agent_key
                            FROM collab.message_meta mm
                            WHERE mm.tenant_id = g.tenant_id AND mm.group_id = g.group_id
                              AND mm.created_at >= :since AND mm.sender_kind = 'agent'
                        ) sub
                    ) agent_agg ON true
                    LEFT JOIN LATERAL (
                        SELECT count(*) AS cnt, max(a.created_at) AS last_at
                        FROM artifact.artifacts a
                        JOIN conversation.conversations ac USING (tenant_id, conversation_id)
                        WHERE a.tenant_id = g.tenant_id
                          AND a.created_at >= :since
                          AND (
                              ac.conversation_id = g.conversation_id
                              OR (ac.manager_kind = 'group_agent' AND ac.manager_group_id = g.group_id)
                          )
                    ) art_agg ON true
                    LEFT JOIN LATERAL (
                        SELECT mm.sender_name,
                               left(regexp_replace(coalesce(mn.content, ''), E'[\\r\\n]+', ' ', 'g'), 100) AS excerpt,
                               mn.created_at AS last_at
                        FROM conversation.branches b
                        JOIN conversation.message_nodes mn
                          ON mn.tenant_id = b.tenant_id AND mn.conversation_id = b.conversation_id AND mn.node_id = b.head_node_id
                        LEFT JOIN collab.message_meta mm
                          ON mm.tenant_id = g.tenant_id AND mm.group_id = g.group_id AND mm.node_id = mn.node_id
                        WHERE b.tenant_id = g.tenant_id
                          AND b.conversation_id = g.conversation_id
                          AND b.branch_id = g.default_branch_id
                        LIMIT 1
                    ) latest_msg ON true
                    WHERE g.tenant_id = :tid AND NOT g.archived
                      AND (g.project_id IS NULL OR (NOT p.archived AND p.workspace_id = g.workspace_id AND EXISTS (
                          SELECT 1 FROM identity.project_members pm
                          WHERE pm.tenant_id = g.tenant_id AND pm.project_id = g.project_id AND pm.principal_id = :pid
                      )))
                    ORDER BY last_activity_at DESC
                    LIMIT 12
                    """
                ),
                {"tid": ctx.tenant_id, "pid": ctx.principal_id, "since": since},
            ).mappings().all()

            group_ids = [str(r["group_id"]) for r in group_rows]
            deliverables_by_group: dict[str, list[DeliverablePreview]] = {gid: [] for gid in group_ids}
            if group_ids:
                deliv_rows = conn.execute(
                    text(
                        f"""
                        SELECT coalesce(nullif(c.manager_group_id, ''), g.group_id) AS group_id,
                               a.artifact_id, a.filename, a.content_type, a.created_at
                        FROM artifact.artifacts a
                        JOIN conversation.conversations c USING (tenant_id, conversation_id)
                        LEFT JOIN collab.groups g ON g.tenant_id = c.tenant_id AND g.conversation_id = c.conversation_id
                        WHERE a.tenant_id = :tid
                          AND a.created_at >= :since
                          AND (c.manager_kind = 'user' OR ({_LIVE_MANAGED_SESSION}))
                          AND coalesce(nullif(c.manager_group_id, ''), g.group_id) = ANY(:gids)
                        ORDER BY a.created_at DESC
                        LIMIT 48
                        """
                    ),
                    {"tid": ctx.tenant_id, "pid": ctx.principal_id, "since": since, "gids": group_ids},
                ).mappings()
                for dr in deliv_rows:
                    gid = str(dr["group_id"])
                    if gid in deliverables_by_group and len(deliverables_by_group[gid]) < 3:
                        deliverables_by_group[gid].append(
                            DeliverablePreview(
                                artifact_id=str(dr["artifact_id"]),
                                filename=str(dr["filename"]),
                                content_type=str(dr["content_type"] or ""),
                                created_at=dr["created_at"],
                            )
                        )

            total_session_runs = int(
                conn.execute(
                    text(
                        "SELECT count(*) FROM runtime.runs r "
                        "JOIN conversation.conversations c USING (tenant_id, conversation_id) "
                        "WHERE r.tenant_id = :tid AND c.status <> 'deleted' AND r.created_at >= :since "
                        f"AND (c.manager_kind = 'user' OR ({_LIVE_MANAGED_SESSION}))"
                    ),
                    {"tid": ctx.tenant_id, "pid": ctx.principal_id, "since": since},
                ).scalar()
                or 0
            )
            total_workflow_runs = int(
                conn.execute(
                    text(
                        "SELECT count(*) FROM workflow.runs wr "
                        "JOIN workflow.workflows w USING (tenant_id, workflow_id) "
                        "WHERE wr.tenant_id = :tid AND NOT w.archived AND wr.trigger_type <> 'test' "
                        "AND wr.created_at >= :since"
                    ),
                    {"tid": ctx.tenant_id, "since": since},
                ).scalar()
                or 0
            )
            total_deliverables = int(
                conn.execute(
                    text(
                        "SELECT count(*) FROM artifact.artifacts a "
                        "JOIN conversation.conversations c USING (tenant_id, conversation_id) "
                        "WHERE a.tenant_id = :tid AND a.created_at >= :since "
                        f"AND (c.manager_kind = 'user' OR ({_LIVE_MANAGED_SESSION}))"
                    ),
                    {"tid": ctx.tenant_id, "pid": ctx.principal_id, "since": since},
                ).scalar()
                or 0
            )

            # Filter groups with genuine activity in window, or keep most recent 3 if active in window
            summaries: list[GroupActivitySummary] = []
            active_group_count = 0
            for r in group_rows:
                has_window_activity = (
                    int(r["session_run_count"]) > 0
                    or int(r["workflow_run_count"]) > 0
                    or int(r["active_agent_count"]) > 0
                    or int(r["new_file_count"]) > 0
                    or (r["last_activity_at"] is not None and r["last_activity_at"] >= since)
                )
                if has_window_activity:
                    active_group_count += 1
                    gid = str(r["group_id"])
                    summaries.append(
                        GroupActivitySummary(
                            group_id=gid,
                            group_name=str(r["group_name"]),
                            org_id=str(r["org_id"]),
                            org_name=r["org_name"],
                            project_id=r["project_id"],
                            project_name=r["project_name"],
                            session_run_count=int(r["session_run_count"]),
                            workflow_run_count=int(r["workflow_run_count"]),
                            active_agent_count=int(r["active_agent_count"]),
                            new_file_count=int(r["new_file_count"]),
                            recent_deliverables=tuple(deliverables_by_group.get(gid, ())),
                            latest_sender_name=r["latest_sender_name"],
                            latest_message_excerpt=r["latest_message_excerpt"],
                            last_activity_at=r["last_activity_at"],
                        )
                    )

            # Standalone recent sessions / workflow runs for personal or solo spaces
            standalone_rows = conn.execute(
                text(
                    """
                    SELECT 'workflow' AS kind,
                           wr.workflow_run_id AS id,
                           coalesce(nullif(w.name, ''), '工作流') AS title,
                           p.project_id,
                           p.name AS project_name,
                           wr.status AS status,
                           wr.updated_at AS updated_at,
                           NULL::text AS conversation_id,
                           NULL::text AS branch_id,
                           wr.workflow_id AS workflow_id,
                           wr.workflow_run_id AS workflow_run_id
                    FROM workflow.runs wr
                    JOIN workflow.workflows w USING (tenant_id, workflow_id)
                    LEFT JOIN identity.projects p ON p.tenant_id = w.tenant_id AND p.project_id = w.project_id
                    WHERE wr.tenant_id = :tid AND NOT w.archived AND wr.trigger_type <> 'test'
                      AND wr.updated_at >= :since
                    UNION ALL
                    SELECT 'session' AS kind,
                           r.run_id AS id,
                           coalesce(nullif(c.title, ''), '未命名对话') AS title,
                           c.project_id,
                           p.name AS project_name,
                           r.status AS status,
                           r.updated_at AS updated_at,
                           c.conversation_id,
                           r.branch_id,
                           NULL::text AS workflow_id,
                           NULL::text AS workflow_run_id
                    FROM runtime.runs r
                    JOIN conversation.conversations c USING (tenant_id, conversation_id)
                    LEFT JOIN identity.projects p ON p.tenant_id = c.tenant_id AND p.project_id = c.project_id
                    WHERE r.tenant_id = :tid
                      AND c.status <> 'deleted'
                      AND c.manager_kind = 'user'
                      AND NOT EXISTS (SELECT 1 FROM collab.groups g WHERE g.tenant_id = c.tenant_id AND g.conversation_id = c.conversation_id)
                      AND r.updated_at >= :since
                    ORDER BY updated_at DESC
                    LIMIT 6
                    """
                ),
                {"tid": ctx.tenant_id, "since": since},
            ).mappings().all()

            recent_items = tuple(
                StandaloneActivityItem(
                    kind=str(sr["kind"]),  # type: ignore[arg-type]
                    id=str(sr["id"]),
                    title=str(sr["title"]),
                    org_name=tenant_name,
                    project_id=sr["project_id"],
                    project_name=sr["project_name"],
                    status=str(sr["status"]),
                    updated_at=sr["updated_at"],
                    conversation_id=sr["conversation_id"],
                    branch_id=sr["branch_id"],
                    workflow_id=sr["workflow_id"],
                    workflow_run_id=sr["workflow_run_id"],
                )
                for sr in standalone_rows
            )

            return ActivityOverview(
                window_hours=hours,
                active_group_count=active_group_count,
                session_run_count=total_session_runs,
                workflow_run_count=total_workflow_runs,
                new_deliverable_count=total_deliverables,
                groups=tuple(summaries),
                recent_items=recent_items,
                generated_at=now,
            )


def _iter_targets(item: BlockingAttentionItem) -> Iterable[str]:
    targets = set(item.eligible_principal_ids)
    if item.assignee_id:
        targets.add(item.assignee_id)
    return targets
