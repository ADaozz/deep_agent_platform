"""Sprint F4 — Dots-style Group Collaboration application service.

Strictly enforces:
- Group membership & organization tenant RBAC + RLS.
- Group Context & Privacy Isolation (Section 11):
  - ZERO personal memory, personal Base files, personal knowledge spaces,
    personal connectors, personal credentials, or private conversations are
    ever injected into any Group Agent.
  - Only explicitly attached `visibility='tenant'` knowledge spaces and
    `scope='organization'` connectors are allowed.
- Controlled Scheduling & Anti-Loop (Section 10):
  - Direct `@AgentName` wakes ONLY named agent(s).
  - Unmentioned message wakes at most ONE default agent (never all agents).
  - Human-only `@User` keeps agents quiet.
  - Bounded `max_concurrency`, `max_collab_rounds`, `max_delegation_depth`, `token_budget`.
"""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

import structlog

from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.conversations import RunConflictError
from packages.platform_core.domain.groups import (
    COMMON_GROUP_COLLAB_PRINCIPLE,
    DEFAULT_GROUP_ROLES,
    DEFAULT_GROUP_ROLES_BY_ID,
    DEFAULT_GROUP_TEAMS,
    DEFAULT_GROUP_TEAMS_BY_ID,
    GROUP_SAFE_MEMORY_POLICY,
    GroupAgentRecord,
    GroupMemberRecord,
    GroupMessageMeta,
    GroupMessageReaction,
    GroupRecord,
    GroupRepositoryPort,
    GroupTaskRecord,
    extract_mentions,
    resolve_group_routing,
)
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.rbac import authorize_workspace_access
from packages.platform_core.domain.tenancy import TenantContext, WorkspaceKind

logger = structlog.get_logger(__name__)


class GroupService:
    def __init__(
        self,
        *,
        repo: GroupRepositoryPort,
        tenancy: Any,
        agent_runs: Any,
        identity: Any,
        audits: Any,
        knowledge: Any = None,
        connectors: Any = None,
        skills: Any = None,
        files: Any = None,
        event_bus: Any = None,
        quota_check: Callable[[TenantContext, str], None] | None = None,
        resource_links: Any = None,
        policy_service: Any = None,
    ) -> None:
        self._repo = repo
        self._tenancy = tenancy
        self._agent_runs = agent_runs
        self._identity = identity
        self._audits = audits
        self._knowledge = knowledge
        self._connectors = connectors
        self._skills = skills
        self._files = files
        self._event_bus = event_bus
        self._quota_check = quota_check
        self._resource_links = resource_links
        self._policy_service = policy_service
        self._turn_lock = threading.Lock()
        self._turn_handled_agents: dict[str, set[str]] = {}
        self._task_turn_token: dict[str, str] = {}

    def _publish_group_event(self, tenant_id: str, group_id: str, event_type: str, payload: dict[str, Any]) -> None:
        if self._event_bus is None:
            return
        try:
            self._event_bus.publish_event(
                tenant_id,
                f"group:{group_id}",
                json.dumps({"type": event_type, "group_id": group_id, **payload}, ensure_ascii=False),
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("group.event_publish_failed", group_id=group_id, event_type=event_type, error=str(exc))

    @staticmethod
    def _aggregate_reactions(
        reactions: Sequence[GroupMessageReaction],
        *,
        viewer_principal_id: str | None = None,
    ) -> list[dict[str, Any]]:
        buckets: dict[str, dict[str, Any]] = {}
        order: list[str] = []
        for item in reactions:
            bucket = buckets.get(item.emoji)
            if bucket is None:
                bucket = {
                    "emoji": item.emoji,
                    "count": 0,
                    "reacted_by_me": False,
                    "reactors": [],
                }
                buckets[item.emoji] = bucket
                order.append(item.emoji)
            bucket["count"] += 1
            if viewer_principal_id and item.reactor_kind == "user" and item.reactor_id == viewer_principal_id:
                bucket["reacted_by_me"] = True
            bucket["reactors"].append(
                {
                    "kind": item.reactor_kind,
                    "id": item.reactor_id,
                    "name": item.reactor_name,
                }
            )
        return [buckets[e] for e in order]

    @staticmethod
    def list_presets() -> dict[str, Any]:
        return {
            "roles": [
                {
                    "role_id": r.role_id,
                    "name": r.name,
                    "role_description": r.role_description,
                }
                for r in DEFAULT_GROUP_ROLES
            ],
            "teams": [
                {
                    "team_id": t.team_id,
                    "name": t.name,
                    "role_ids": list(t.role_ids),
                    "role_names": [DEFAULT_GROUP_ROLES_BY_ID[rid].name for rid in t.role_ids],
                    "default_role_id": t.default_role_id,
                    "default_role_name": DEFAULT_GROUP_ROLES_BY_ID[t.default_role_id].name,
                    "goal": t.goal,
                }
                for t in DEFAULT_GROUP_TEAMS
            ],
        }

    def _audit(
        self,
        ctx: TenantContext,
        action: str,
        resource_type: str,
        resource_id: str,
        metadata: dict[str, Any] | None = None,
        outcome: AuditOutcome = AuditOutcome.ALLOW,
    ) -> None:
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action=action,
                resource_type=resource_type,
                resource_id=resource_id,
                outcome=outcome,
                metadata=metadata or {},
            ),
        )

    def _require_group_member(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        require_owner_or_admin: bool = False,
    ) -> tuple[GroupRecord, GroupMemberRecord]:
        from packages.platform_core.domain.tenancy import ProjectRole

        group = self._repo.get_group(ctx, group_id)
        if group is None:
            raise ResourceNotFoundError(f"Group '{group_id}' not found")
        member = self._repo.get_member(ctx, group_id, ctx.principal_id)
        if member is None:
            raise AuthorizationError("You are not a member of this group")
        if require_owner_or_admin and member.role != "owner":
            if group.scope == "project" and group.project_id:
                pm = self._tenancy.get_project_member(ctx, group.project_id, ctx.principal_id)
                if pm is None or pm.role not in {ProjectRole.PROJECT_OWNER, ProjectRole.PROJECT_ADMIN}:
                    raise AuthorizationError("Project group management requires group owner or project admin/owner")
            elif group.scope == "organization":
                if not ctx.is_org_admin_or_owner:
                    raise AuthorizationError("Group management requires group owner or org admin/owner")
            else:
                raise AuthorizationError("Personal group management requires group owner")
        return group, member

    def _validate_org_knowledge_spaces(
        self,
        ctx: TenantContext,
        space_ids: Sequence[str],
        *,
        project_id: str | None = None,
    ) -> list[str]:
        """Privacy Gate: ONLY `tenant` or matching `project` spaces may enter a group. NEVER `base` or personal spaces."""
        clean: list[str] = []
        if not space_ids:
            return clean
        if self._knowledge is None:
            raise ValueError("Knowledge service unavailable")
        visible_spaces = {s["space_id"]: s for s in self._knowledge.index.spaces(ctx)}
        for raw in space_ids:
            sid = str(raw).strip()
            if not sid:
                continue
            if sid == "base":
                raise AuthorizationError("Personal Base file library cannot be attached to a group")
            meta = visible_spaces.get(sid)
            if meta is None:
                raise AuthorizationError(f"Knowledge space '{sid}' is not accessible in this organization")
            vis = meta.get("visibility")
            if vis == "tenant" or vis == "project" and project_id and meta.get("project_id") == project_id:
                pass
            else:
                raise AuthorizationError(
                    f"Personal or unrelated knowledge space '{sid}' cannot be shared into this group"
                )
            if sid not in clean:
                clean.append(sid)
        return clean

    def _validate_org_connectors(
        self,
        ctx: TenantContext,
        connector_ids: Sequence[str],
        *,
        project_id: str | None = None,
    ) -> list[str]:
        """Privacy Gate: ONLY organization or matching project connectors may be attached to a group."""
        clean: list[str] = []
        if not connector_ids:
            return clean
        if self._connectors is None:
            raise ValueError("Connector service unavailable")
        for raw in connector_ids:
            cid = str(raw).strip()
            if not cid:
                continue
            inst = self._connectors._repo.get_installation(ctx, cid)
            if inst is None or inst.revoked_at is not None or not inst.enabled:
                raise AuthorizationError(f"Connector '{cid}' is unavailable or revoked")
            inst_scope = str(inst.scope)
            if inst_scope == "organization" or inst_scope == "project" and project_id and inst.project_id == project_id:
                pass
            else:
                raise AuthorizationError(
                    f"Personal or unrelated connector '{cid}' cannot be attached to this group"
                )
            if cid not in clean:
                clean.append(cid)
        return clean

    def _resolve_live_group_spaces(
        self,
        ctx: TenantContext,
        space_ids: Sequence[str],
        *,
        project_id: str | None = None,
    ) -> list[str]:
        """Re-check live authorization at execution time; allow org, project, or linked spaces, NEVER personal."""
        if not space_ids or self._knowledge is None:
            return []
        visible = {s["space_id"]: s for s in self._knowledge.index.spaces(ctx)}
        linked_ids: set[str] = set()
        if project_id and self._resource_links is not None:
            from packages.platform_core.domain.scope import ResourceAction, ResourceType

            try:
                for lk in self._resource_links.list_links(
                    ctx, resource_type=ResourceType.KNOWLEDGE_SPACE, target_project_id=project_id
                ):
                    if lk.granted_actions & {ResourceAction.READ, ResourceAction.USE}:
                        linked_ids.add(lk.resource_id)
            except Exception as exc:  # noqa: BLE001
                logger.debug("group.linked_spaces_lookup_failed", error=str(exc))
        out: list[str] = []
        for sid in space_ids:
            meta = visible.get(sid)
            if not meta or sid in out:
                continue
            vis = str(meta.get("visibility") or "personal").lower()
            if vis == "personal":
                continue
            if vis == "tenant" or (vis == "project" and project_id and meta.get("project_id") == project_id) or (
                sid in linked_ids
            ):
                out.append(sid)
        return out

    def _resolve_live_group_connectors(
        self,
        ctx: TenantContext,
        connector_ids: Sequence[str],
        *,
        project_id: str | None = None,
    ) -> list[str]:
        """Re-check live org/project/linked connector authorization at execution time; NEVER personal."""
        if not connector_ids or self._connectors is None:
            return []
        linked_ids: set[str] = set()
        if project_id and self._resource_links is not None:
            from packages.platform_core.domain.scope import ResourceAction, ResourceType

            try:
                for lk in self._resource_links.list_links(
                    ctx, resource_type=ResourceType.CONNECTOR, target_project_id=project_id
                ):
                    if ResourceAction.USE in lk.granted_actions:
                        linked_ids.add(lk.resource_id)
            except Exception as exc:  # noqa: BLE001
                logger.debug("group.linked_connectors_lookup_failed", error=str(exc))
        out: list[str] = []
        for cid in connector_ids:
            if cid in out:
                continue
            inst = self._connectors._repo.get_installation(ctx, cid)
            if inst is None or not inst.enabled or inst.revoked_at is not None:
                continue
            inst_scope = getattr(inst.scope, "value", str(inst.scope))
            if inst_scope == "personal":
                continue
            if inst_scope == "organization" or (
                inst_scope == "project" and project_id and inst.project_id == project_id
            ) or (cid in linked_ids):
                out.append(cid)
        return out

    def _resolve_org_workspace(self, ctx: TenantContext, workspace_id: str | None) -> str:
        workspaces = self._tenancy.list_workspaces(ctx)
        if workspace_id:
            ws = self._tenancy.get_workspace(ctx, workspace_id)
            authorize_workspace_access(ctx, ws, write=True)
            return ws.workspace_id
        org_ws = next((w for w in workspaces if w.kind is WorkspaceKind.TEAM), None)
        if org_ws is not None:
            return org_ws.workspace_id
        if workspaces:
            return workspaces[0].workspace_id
        raise ResourceNotFoundError("No accessible workspace in this tenant")

    # ------------------------------------------------------------------
    # Group CRUD & Membership
    # ------------------------------------------------------------------

    def create_group(
        self,
        ctx: TenantContext,
        *,
        name: str,
        workspace_id: str | None = None,
        description: str = "",
        scope: str | None = None,
        project_id: str | None = None,
        member_principal_ids: Sequence[str] = (),
        knowledge_space_ids: Sequence[str] = (),
        connector_ids: Sequence[str] = (),
        max_collab_rounds: int = 4,
        max_concurrency: int = 2,
        max_delegation_depth: int = 2,
        token_budget: int = 120000,
    ) -> GroupRecord:
        from packages.platform_core.domain.tenancy import ProjectRole

        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Group name is required")
        clean_pid = project_id.strip() if project_id and project_id.strip() else None
        resolved_scope = (scope or ("project" if clean_pid else "organization")).strip().lower()
        if resolved_scope not in {"personal", "project", "organization"}:
            raise ValueError("Group scope must be 'personal', 'project', or 'organization'")
        if resolved_scope == "project":
            if not clean_pid:
                raise ValueError("Project-scoped group requires project_id")
            proj = self._tenancy.require_project_access(ctx, clean_pid, minimum_role=ProjectRole.EDITOR)
            ws_id = proj.workspace_id
        else:
            clean_pid = None
            ws_id = self._resolve_org_workspace(ctx, workspace_id)

        safe_spaces = self._validate_org_knowledge_spaces(ctx, knowledge_space_ids, project_id=clean_pid)
        safe_connectors = self._validate_org_connectors(ctx, connector_ids, project_id=clean_pid)

        # Reuse unified Conversation + Branch so group shares DAG, attachments, artifacts, citations!
        conv, default_branch = self._agent_runs.create_conversation(
            ctx,
            workspace_id=ws_id,
            title=f"群组 · {clean_name}",
            project_id=clean_pid,
            memory_policy=GROUP_SAFE_MEMORY_POLICY,
        )
        now = datetime.now(UTC)
        group = GroupRecord(
            group_id=f"grp_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            workspace_id=ws_id,
            conversation_id=conv.conversation_id,
            default_branch_id=default_branch.branch_id,
            name=clean_name,
            description=description.strip(),
            default_agent_id=None,
            knowledge_space_ids=safe_spaces,
            connector_ids=safe_connectors,
            max_collab_rounds=max(1, min(10, int(max_collab_rounds))),
            max_concurrency=max(1, min(5, int(max_concurrency))),
            max_delegation_depth=max(1, min(4, int(max_delegation_depth))),
            token_budget=max(8000, min(500000, int(token_budget))),
            archived=False,
            created_by=ctx.principal_id,
            created_at=now,
            updated_at=now,
            scope=resolved_scope,
            project_id=clean_pid,
        )
        created = self._repo.create_group(ctx, group)
        self._repo.add_member(
            ctx,
            GroupMemberRecord(
                group_id=created.group_id,
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                role="owner",
                joined_at=now,
            ),
        )
        for pid in member_principal_ids:
            clean_member_pid = str(pid).strip()
            if clean_member_pid and clean_member_pid != ctx.principal_id:
                self._verify_tenant_member(ctx, clean_member_pid)
                self._repo.add_member(
                    ctx,
                    GroupMemberRecord(
                        group_id=created.group_id,
                        tenant_id=ctx.tenant_id,
                        principal_id=clean_member_pid,
                        role="member",
                        joined_at=now,
                    ),
                )
        self._audit(
            ctx,
            "group.create",
            "group",
            created.group_id,
            {"name": created.name, "scope": created.scope, "project_id": created.project_id},
        )
        return created

    def _verify_tenant_member(self, ctx: TenantContext, principal_id: str) -> None:
        members = self._tenancy.list_members(ctx)
        if not any(m.principal_id == principal_id for m in members):
            raise AuthorizationError(f"Principal '{principal_id}' is not a member of this organization")

    def list_groups(
        self,
        ctx: TenantContext,
        *,
        include_archived: bool = False,
        project_id: str | None = None,
        scope: str | None = None,
    ) -> list[GroupRecord]:
        groups = self._repo.list_groups_for_principal(ctx, include_archived=include_archived)
        if scope:
            groups = [g for g in groups if g.scope == scope]
        if project_id:
            linked_ids: set[str] = set()
            if self._resource_links is not None:
                from packages.platform_core.domain.scope import ResourceAction, ResourceType

                visible_actions = frozenset(
                    {ResourceAction.DISCOVER, ResourceAction.READ, ResourceAction.USE, ResourceAction.EDIT}
                )
                for lk in self._resource_links.list_links(
                    ctx, resource_type=ResourceType.GROUP, target_project_id=project_id
                ):
                    if lk.granted_actions & visible_actions:
                        linked_ids.add(lk.resource_id)
            groups = [g for g in groups if g.project_id == project_id or g.group_id in linked_ids]
        return groups

    def list_group_summaries(
        self,
        ctx: TenantContext,
        *,
        include_archived: bool = False,
        project_id: str | None = None,
        scope: str | None = None,
    ) -> list[dict[str, Any]]:
        groups = self.list_groups(ctx, include_archived=include_archived, project_id=project_id, scope=scope)
        proj_names: dict[str, str] = {}
        try:
            for p in self._tenancy.list_projects(ctx, include_archived=True):
                proj_names[p.project_id] = p.name
        except Exception as exc:  # noqa: BLE001
            logger.debug("group.project_names_lookup_failed", error=str(exc))
        links_by_group: dict[str, list[str]] = {}
        if self._resource_links is not None:
            from packages.platform_core.domain.scope import ResourceAction, ResourceType

            visible_actions = frozenset(
                {ResourceAction.DISCOVER, ResourceAction.READ, ResourceAction.USE, ResourceAction.EDIT}
            )
            try:
                for lk in self._resource_links.list_links(ctx, resource_type=ResourceType.GROUP):
                    if lk.granted_actions & visible_actions:
                        links_by_group.setdefault(lk.resource_id, []).append(lk.target_project_id)
            except Exception as exc:  # noqa: BLE001
                logger.debug("group.resource_links_lookup_failed", error=str(exc))

        summaries: list[dict[str, Any]] = []
        for g in groups:
            members = self._repo.list_members(ctx, g.group_id)
            agents = self._repo.list_agents(ctx, g.group_id)
            enabled_agents = [a for a in agents if a.enabled]
            tasks = self._repo.list_tasks(ctx, g.group_id, limit=30)
            running_tasks = [t for t in tasks if t.status in ("RUNNING", "WAITING_APPROVAL", "WAITING_INPUT")]
            waiting_tasks = [t for t in tasks if t.status in ("WAITING_APPROVAL", "WAITING_INPUT")]

            last_preview: str | None = None
            last_sender: str | None = None
            last_activity_at = g.updated_at

            try:
                raw_msgs = self._agent_runs.list_messages(ctx, g.default_branch_id)
                if raw_msgs:
                    last_msg = raw_msgs[-1]
                    if last_msg.created_at and last_msg.created_at > last_activity_at:
                        last_activity_at = last_msg.created_at
                    collapsed = " ".join((last_msg.content or "").split()).strip()
                    if collapsed:
                        last_preview = collapsed[:120] + ("…" if len(collapsed) > 120 else "")
                    elif getattr(last_msg, "attachments", None):
                        last_preview = "（附件消息）"
                    meta = self._repo.list_message_meta(ctx, g.group_id).get(last_msg.node_id)
                    if meta and meta.sender_name:
                        last_sender = meta.sender_name
            except Exception as exc:  # noqa: BLE001
                logger.debug("group.last_message_preview_failed", group_id=g.group_id, error=str(exc))

            for t in tasks[:5]:
                if t.updated_at and t.updated_at > last_activity_at:
                    last_activity_at = t.updated_at

            linked_pids = sorted(set(links_by_group.get(g.group_id, [])))
            summaries.append(
                {
                    "group": g,
                    "scope": g.scope,
                    "project_id": g.project_id,
                    "project_name": proj_names.get(g.project_id, None) if g.project_id else None,
                    "linked_project_ids": linked_pids,
                    "linked_project_names": [proj_names.get(pid, pid) for pid in linked_pids],
                    "execution_source_summary": (
                        f"{len(running_tasks)} 个 Agent 执行中"
                        if running_tasks
                        else (f"最近任务：{tasks[0].status}" if tasks else "暂无执行记录")
                    ),
                    "agent_count": len(enabled_agents),
                    "member_count": len(members),
                    "last_message_preview": last_preview,
                    "last_message_sender": last_sender,
                    "last_activity_at": last_activity_at.isoformat(),
                    "running_agent_count": len(running_tasks),
                    "waiting_action_count": len(waiting_tasks),
                }
            )

        summaries.sort(key=lambda item: item["last_activity_at"], reverse=True)
        return summaries

    def get_group_detail(self, ctx: TenantContext, group_id: str) -> dict[str, Any]:
        group, _ = self._require_group_member(ctx, group_id)
        return {
            "group": group,
            "members": self._repo.list_members(ctx, group_id),
            "agents": self._repo.list_agents(ctx, group_id),
        }

    def update_group(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        default_agent_id: str | None = None,
        knowledge_space_ids: Sequence[str] | None = None,
        connector_ids: Sequence[str] | None = None,
        max_collab_rounds: int | None = None,
        max_concurrency: int | None = None,
        max_delegation_depth: int | None = None,
        token_budget: int | None = None,
        archived: bool | None = None,
    ) -> GroupRecord:
        self._require_group_member(ctx, group_id, require_owner_or_admin=True)
        safe_spaces = (
            self._validate_org_knowledge_spaces(ctx, knowledge_space_ids) if knowledge_space_ids is not None else None
        )
        safe_conns = self._validate_org_connectors(ctx, connector_ids) if connector_ids is not None else None
        updated = self._repo.update_group(
            ctx,
            group_id,
            name=name.strip() if isinstance(name, str) and name.strip() else None,
            description=description.strip() if description is not None else None,
            default_agent_id=default_agent_id,
            knowledge_space_ids=safe_spaces,
            connector_ids=safe_conns,
            max_collab_rounds=max(1, min(10, int(max_collab_rounds))) if max_collab_rounds is not None else None,
            max_concurrency=max(1, min(5, int(max_concurrency))) if max_concurrency is not None else None,
            max_delegation_depth=max(1, min(4, int(max_delegation_depth))) if max_delegation_depth is not None else None,
            token_budget=max(8000, min(500000, int(token_budget))) if token_budget is not None else None,
            archived=archived,
        )
        self._audit(ctx, "group.update", "group", group_id, {"archived": archived})
        return updated

    def invite_member(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        principal_id: str,
        role: str = "member",
    ) -> GroupMemberRecord:
        self._require_group_member(ctx, group_id, require_owner_or_admin=True)
        self._verify_tenant_member(ctx, principal_id)
        member = self._repo.add_member(
            ctx,
            GroupMemberRecord(
                group_id=group_id,
                tenant_id=ctx.tenant_id,
                principal_id=principal_id,
                role="owner" if role == "owner" else "member",
                joined_at=datetime.now(UTC),
            ),
        )
        self._audit(ctx, "group.member.invite", "group", group_id, {"principal_id": principal_id})
        return member

    def remove_member(self, ctx: TenantContext, group_id: str, principal_id: str) -> bool:
        if principal_id != ctx.principal_id:
            self._require_group_member(ctx, group_id, require_owner_or_admin=True)
        else:
            self._require_group_member(ctx, group_id)
        removed = self._repo.remove_member(ctx, group_id, principal_id)
        if removed:
            self._audit(ctx, "group.member.remove", "group", group_id, {"principal_id": principal_id})
        return removed

    # ------------------------------------------------------------------
    # Persistent Group Agents (config profiles over unified Core!)
    # ------------------------------------------------------------------

    def add_agent(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        name: str,
        avatar: str = "bot",
        role_description: str = "",
        model_id: str = "default",
        skill_ids: Sequence[str] = (),
        connector_ids: Sequence[str] = (),
        knowledge_space_ids: Sequence[str] = (),
        max_tokens: int = 60000,
        is_default: bool = False,
    ) -> GroupAgentRecord:
        group, _ = self._require_group_member(ctx, group_id, require_owner_or_admin=True)
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Agent name is required")
        safe_spaces = self._validate_org_knowledge_spaces(ctx, knowledge_space_ids)
        safe_conns = self._validate_org_connectors(ctx, connector_ids)
        now = datetime.now(UTC)
        should_be_default = bool(is_default or group.default_agent_id is None)
        agent = self._repo.create_agent(
            ctx,
            GroupAgentRecord(
                agent_id=f"gag_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                group_id=group_id,
                name=clean_name,
                avatar=avatar.strip() or "bot",
                role_description=role_description.strip(),
                model_id=model_id.strip() or "default",
                skill_ids=[str(s).strip() for s in skill_ids if str(s).strip()],
                connector_ids=safe_conns,
                knowledge_space_ids=safe_spaces,
                max_tokens=max(4000, min(200000, int(max_tokens))),
                is_default=should_be_default,
                enabled=True,
                created_at=now,
                updated_at=now,
            ),
        )
        if should_be_default:
            self._repo.clear_default_agents(ctx, group_id, except_agent_id=agent.agent_id)
            self._repo.update_group(ctx, group_id, default_agent_id=agent.agent_id)
        self._audit(ctx, "group.agent.add", "group_agent", agent.agent_id, {"group_id": group_id, "name": agent.name})
        return agent

    def apply_team_preset(self, ctx: TenantContext, group_id: str, team_id: str) -> list[GroupAgentRecord]:
        """Batch-add persistent Agent members from a built-in team preset.

        Deduplicates existing members by name and preserves any existing default responder.
        Only assigns the team's default role as responder when the group has no default yet.
        """
        group, _ = self._require_group_member(ctx, group_id, require_owner_or_admin=True)
        team = DEFAULT_GROUP_TEAMS_BY_ID.get(team_id)
        if team is None:
            raise ResourceNotFoundError(f"Unknown team preset '{team_id}'")

        existing = self._repo.list_agents(ctx, group_id)
        existing_by_name = {a.name.strip().casefold(): a for a in existing}
        has_existing_default = bool(group.default_agent_id) or any(a.is_default for a in existing)
        chosen_default: GroupAgentRecord | None = None

        for role_id in team.role_ids:
            preset = DEFAULT_GROUP_ROLES_BY_ID[role_id]
            want_default = (not has_existing_default) and (role_id == team.default_role_id)
            found = existing_by_name.get(preset.name.casefold())
            if found is not None:
                if want_default:
                    chosen_default = self.update_agent(ctx, group_id, found.agent_id, is_default=True, enabled=True)
                continue
            created = self.add_agent(
                ctx,
                group_id,
                name=preset.name,
                role_description=preset.role_description,
                is_default=want_default,
            )
            existing_by_name[preset.name.casefold()] = created
            if want_default:
                chosen_default = created

        if chosen_default is not None:
            self._repo.clear_default_agents(ctx, group_id, except_agent_id=chosen_default.agent_id)
            self._repo.update_group(ctx, group_id, default_agent_id=chosen_default.agent_id)
        return self._repo.list_agents(ctx, group_id)

    def update_agent(
        self,
        ctx: TenantContext,
        group_id: str,
        agent_id: str,
        **kwargs: Any,
    ) -> GroupAgentRecord:
        group, _ = self._require_group_member(ctx, group_id, require_owner_or_admin=True)
        existing = self._repo.get_agent(ctx, agent_id)
        if existing is None or existing.group_id != group_id:
            raise ResourceNotFoundError(f"Agent '{agent_id}' not found in group '{group_id}'")
        if "knowledge_space_ids" in kwargs and kwargs["knowledge_space_ids"] is not None:
            kwargs["knowledge_space_ids"] = self._validate_org_knowledge_spaces(ctx, kwargs["knowledge_space_ids"])
        if "connector_ids" in kwargs and kwargs["connector_ids"] is not None:
            kwargs["connector_ids"] = self._validate_org_connectors(ctx, kwargs["connector_ids"])
        updated = self._repo.update_agent(ctx, agent_id, **kwargs)
        if updated.is_default:
            self._repo.clear_default_agents(ctx, group_id, except_agent_id=updated.agent_id)
            self._repo.update_group(ctx, group_id, default_agent_id=updated.agent_id)
        elif kwargs.get("is_default") is False and group.default_agent_id == updated.agent_id:
            self._repo.update_group(ctx, group_id, clear_default_agent=True)
        return updated

    def remove_agent(self, ctx: TenantContext, group_id: str, agent_id: str) -> bool:
        group, _ = self._require_group_member(ctx, group_id, require_owner_or_admin=True)
        existing = self._repo.get_agent(ctx, agent_id)
        if existing is None or existing.group_id != group_id:
            return False
        deleted = self._repo.delete_agent(ctx, agent_id)
        if deleted and group.default_agent_id == agent_id:
            self._repo.update_group(ctx, group_id, clear_default_agent=True)
        return deleted

    # ------------------------------------------------------------------
    # Group Messages, Controlled Routing, Execution & Bounded Delegation
    # ------------------------------------------------------------------

    def list_messages(self, ctx: TenantContext, group_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
        group, _ = self._require_group_member(ctx, group_id)
        raw_msgs = self._agent_runs.list_group_branch_messages(ctx, group.default_branch_id, limit=limit)
        meta_map = self._repo.list_message_meta(ctx, group_id)
        reactions_map = self._repo.list_reactions(ctx, group_id)
        out: list[dict[str, Any]] = []
        for m in raw_msgs:
            meta = meta_map.get(m.node_id)
            out.append(
                {
                    "node_id": m.node_id,
                    "branch_id": m.branch_id,
                    "role": m.role,
                    "content": m.content,
                    "run_id": m.run_id,
                    "attachments": [
                        {
                            "file_id": a.file_id,
                            "filename": a.filename,
                            "content_type": a.content_type,
                            "size_bytes": a.size_bytes,
                        }
                        for a in m.attachments
                    ],
                    "created_at": m.created_at.isoformat(),
                    "sender_kind": meta.sender_kind if meta else ("assistant" if m.role == "assistant" else "user"),
                    "sender_id": meta.sender_id if meta else "",
                    "sender_name": meta.sender_name if meta else ("Agent" if m.role == "assistant" else "成员"),
                    "sender_avatar": meta.sender_avatar if meta else "",
                    "reply_to_node_id": meta.reply_to_node_id if meta else None,
                    "mentions": meta.mentions if meta else [],
                    "proactive": meta.proactive if meta else False,
                    "reactions": self._aggregate_reactions(
                        reactions_map.get(m.node_id, ()),
                        viewer_principal_id=ctx.principal_id,
                    ),
                }
            )
        return out

    def _validate_reaction_target(self, ctx: TenantContext, group: GroupRecord, node_id: str, emoji: str) -> str:
        clean_emoji = (emoji or "").strip()
        if not clean_emoji or len(clean_emoji) > 16:
            raise ValueError("Invalid reaction emoji")
        raw_msgs = self._agent_runs.list_group_branch_messages(ctx, group.default_branch_id, limit=500)
        if not any(m.node_id == node_id for m in raw_msgs):
            raise ResourceNotFoundError(f"Message '{node_id}' not found in group")
        return clean_emoji

    def set_reaction(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        node_id: str,
        emoji: str,
        action: Literal["add", "remove", "toggle"] = "toggle",
    ) -> dict[str, Any]:
        """Add, remove, or toggle a human member's lightweight reaction. Never triggers agent runs."""
        group, member = self._require_group_member(ctx, group_id)
        clean_emoji = self._validate_reaction_target(ctx, group, node_id, emoji)
        reactor_name = member.display_name or member.email or ctx.principal_id

        existing = self._repo.list_reactions(ctx, group_id).get(node_id, [])
        already_reacted = any(
            r.reactor_kind == "user" and r.reactor_id == ctx.principal_id and r.emoji == clean_emoji
            for r in existing
        )
        effective_action: Literal["add", "remove"]
        if action == "toggle":
            effective_action = "remove" if already_reacted else "add"
        else:
            effective_action = action

        if effective_action == "remove":
            self._repo.remove_reaction(ctx, group_id, node_id, "user", ctx.principal_id, clean_emoji)
        else:
            self._repo.add_reaction(
                ctx,
                GroupMessageReaction(
                    group_id=group_id,
                    node_id=node_id,
                    tenant_id=ctx.tenant_id,
                    reactor_kind="user",
                    reactor_id=ctx.principal_id,
                    reactor_name=reactor_name,
                    emoji=clean_emoji,
                    created_at=datetime.now(UTC),
                ),
            )

        updated_rows = self._repo.list_reactions(ctx, group_id).get(node_id, [])
        aggregated = self._aggregate_reactions(updated_rows, viewer_principal_id=ctx.principal_id)
        self._publish_group_event(
            ctx.tenant_id,
            group_id,
            "reaction_updated",
            {
                "node_id": node_id,
                "emoji": clean_emoji,
                "action": effective_action,
                "reactor_kind": "user",
                "reactor_id": ctx.principal_id,
                "reactor_name": reactor_name,
            },
        )
        return {"node_id": node_id, "emoji": clean_emoji, "action": effective_action, "reactions": aggregated}

    def set_agent_reaction(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        agent_id: str,
        node_id: str,
        emoji: str,
        action: Literal["add", "remove"] = "add",
    ) -> dict[str, Any]:
        """Allow a persistent Group Agent to add or remove a reaction without creating a message or triggering runs."""
        group, _ = self._require_group_member(ctx, group_id)
        agent = self._repo.get_agent(ctx, agent_id)
        if agent is None or agent.group_id != group_id:
            raise ResourceNotFoundError(f"Agent '{agent_id}' not found in group")
        clean_emoji = self._validate_reaction_target(ctx, group, node_id, emoji)

        if action == "remove":
            self._repo.remove_reaction(ctx, group_id, node_id, "agent", agent.agent_id, clean_emoji)
        else:
            self._repo.add_reaction(
                ctx,
                GroupMessageReaction(
                    group_id=group_id,
                    node_id=node_id,
                    tenant_id=ctx.tenant_id,
                    reactor_kind="agent",
                    reactor_id=agent.agent_id,
                    reactor_name=agent.name,
                    emoji=clean_emoji,
                    created_at=datetime.now(UTC),
                ),
            )

        updated_rows = self._repo.list_reactions(ctx, group_id).get(node_id, [])
        aggregated = self._aggregate_reactions(updated_rows, viewer_principal_id=ctx.principal_id)
        self._publish_group_event(
            ctx.tenant_id,
            group_id,
            "reaction_updated",
            {
                "node_id": node_id,
                "emoji": clean_emoji,
                "action": action,
                "reactor_kind": "agent",
                "reactor_id": agent.agent_id,
                "reactor_name": agent.name,
            },
        )
        return {"node_id": node_id, "emoji": clean_emoji, "action": action, "reactions": aggregated}

    def list_tasks(self, ctx: TenantContext, group_id: str, *, limit: int = 30) -> list[GroupTaskRecord]:
        self._require_group_member(ctx, group_id)
        return self._repo.list_tasks(ctx, group_id, limit=limit)

    @staticmethod
    def _extract_level1_steps(
        events: Sequence[Any],
        *,
        is_active: bool,
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Project persisted PresentationEvents into strictly Level-1 activity steps (no raw args/logs/tokens)."""
        if not events:
            return [], None
        from packages.runtime_adapter.event_projector import project_run_trace

        raw_items = project_run_trace(events, is_active=is_active)
        steps: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_items):
            kind = str(item.get("kind") or "")
            if kind == "thinking":
                continue
            summary = str(item.get("summary") or "").strip()
            if not summary:
                continue
            step: dict[str, Any] = {
                "id": str(item.get("id") or f"step_{idx}"),
                "kind": kind or "step",
                "status": str(item.get("status") or ("running" if is_active else "completed")),
                "summary": summary,
                "timestamp": item.get("timestamp"),
                "duration_ms": item.get("duration_ms"),
            }
            if item.get("search_kind"):
                step["search_kind"] = str(item["search_kind"])
            if isinstance(item.get("source_count"), int):
                step["source_count"] = item["source_count"]
            steps.append(step)
        latest = steps[-1]["summary"] if steps else None
        return steps, latest

    def list_tasks_enriched(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        limit: int = 30,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], bool]:
        """List active + paginated historical tasks enriched with real Level-1 execution summaries."""
        group, _ = self._require_group_member(ctx, group_id)
        if hasattr(self._repo, "list_tasks_page"):
            tasks, has_more = self._repo.list_tasks_page(ctx, group_id, limit=limit, offset=offset)
        else:
            tasks = self._repo.list_tasks(ctx, group_id, limit=limit)
            has_more = False

        active_statuses = {"RUNNING", "WAITING_APPROVAL", "WAITING_INPUT"}
        enriched: list[dict[str, Any]] = []
        for t in tasks:
            latest_summary: str | None = None
            has_trace = False
            if t.run_id and hasattr(self._agent_runs, "list_group_run_events"):
                try:
                    events = self._agent_runs.list_group_run_events(
                        ctx, t.run_id, expected_conversation_id=group.conversation_id
                    )
                    steps, latest = self._extract_level1_steps(events, is_active=t.status in active_statuses)
                    has_trace = len(steps) > 0
                    latest_summary = latest
                except Exception:  # noqa: BLE001
                    latest_summary = None
                    has_trace = False
            enriched.append(
                {
                    "task_id": t.task_id,
                    "group_id": t.group_id,
                    "trigger_message_id": t.trigger_message_id,
                    "initiator_principal_id": t.initiator_principal_id,
                    "owner_agent_id": t.owner_agent_id,
                    "parent_task_id": t.parent_task_id,
                    "status": t.status,
                    "round_count": t.round_count,
                    "delegation_depth": t.delegation_depth,
                    "max_rounds": t.max_rounds,
                    "max_depth": t.max_depth,
                    "run_id": t.run_id,
                    "error_message": t.error_message,
                    "latest_summary": latest_summary,
                    "has_trace": has_trace,
                    "created_at": t.created_at.isoformat(),
                    "updated_at": t.updated_at.isoformat(),
                }
            )
        return enriched, has_more

    def get_task_trace(self, ctx: TenantContext, group_id: str, task_id: str) -> dict[str, Any]:
        """Return strictly authorized Level-1 chronological execution trace for a single GroupTask."""
        group, _ = self._require_group_member(ctx, group_id)
        task = self._repo.get_task(ctx, task_id)
        if task is None or task.group_id != group_id:
            raise ResourceNotFoundError(f"Group task '{task_id}' not found")
        active_statuses = {"RUNNING", "WAITING_APPROVAL", "WAITING_INPUT"}
        is_active = task.status in active_statuses
        steps: list[dict[str, Any]] = []
        latest_summary: str | None = None
        if task.run_id and hasattr(self._agent_runs, "list_group_run_events"):
            events = self._agent_runs.list_group_run_events(
                ctx, task.run_id, expected_conversation_id=group.conversation_id
            )
            steps, latest_summary = self._extract_level1_steps(events, is_active=is_active)
        return {
            "task_id": task.task_id,
            "group_id": task.group_id,
            "run_id": task.run_id,
            "status": task.status,
            "error_message": task.error_message,
            "latest_summary": latest_summary,
            "has_trace": len(steps) > 0,
            "steps": steps,
            "created_at": task.created_at.isoformat(),
            "updated_at": task.updated_at.isoformat(),
        }

    def stop_active_tasks(self, ctx: TenantContext, group_id: str) -> list[GroupTaskRecord]:
        """Cancel all active (RUNNING / WAITING_APPROVAL / WAITING_INPUT) tasks in this group."""
        self._require_group_member(ctx, group_id)
        tasks = self._repo.list_tasks(ctx, group_id, limit=50)
        cancelled: list[GroupTaskRecord] = []
        active_statuses = {"RUNNING", "WAITING_APPROVAL", "WAITING_INPUT"}
        for task in tasks:
            if task.status not in active_statuses:
                continue
            if task.run_id and hasattr(self._agent_runs, "send_command"):
                try:
                    self._agent_runs.send_command(ctx, task.run_id, "stop", {})
                except Exception as exc:  # noqa: BLE001
                    logger.debug("group.stop_task_command_failed", run_id=task.run_id, error=str(exc))
            updated = self._repo.update_task(ctx, task.task_id, status="CANCELLED")
            cancelled.append(updated)
            self._publish_group_event(
                ctx.tenant_id,
                group_id,
                "task_updated",
                {"task_id": updated.task_id, "status": updated.status, "owner_agent_id": updated.owner_agent_id},
            )
        return cancelled

    def post_message(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        content: str,
        reply_to_node_id: str | None = None,
        attachment_ids: Sequence[str] = (),
        trigger_agents: bool = True,
    ) -> dict[str, Any]:
        """Post a human message into the group's shared Conversation, then run controlled Agent routing."""
        group, member = self._require_group_member(ctx, group_id)
        if group.archived:
            raise RunConflictError("Group is archived")
        clean_text = content.strip()
        if not clean_text and not attachment_ids:
            raise ValueError("Message content or attachments required")

        mentions = extract_mentions(clean_text)
        user_node = self._agent_runs.append_group_message(
            ctx,
            conversation_id=group.conversation_id,
            branch_id=group.default_branch_id,
            role="user",
            content=clean_text,
            attachment_ids=attachment_ids,
        )
        user_meta = self._repo.put_message_meta(
            ctx,
            GroupMessageMeta(
                node_id=user_node.node_id,
                tenant_id=ctx.tenant_id,
                group_id=group_id,
                sender_kind="user",
                sender_id=ctx.principal_id,
                sender_name=member.display_name or member.email or ctx.principal_id,
                sender_avatar="",
                reply_to_node_id=reply_to_node_id,
                mentions=mentions,
                proactive=False,
                created_at=user_node.created_at,
            ),
        )

        self._publish_group_event(
            ctx.tenant_id,
            group_id,
            "message_created",
            {"node_id": user_node.node_id, "sender_kind": "user"},
        )

        agents = self._repo.list_agents(ctx, group_id)
        members = self._repo.list_members(ctx, group_id)
        routing = resolve_group_routing(
            clean_text,
            agents,
            members,
            default_agent_id=group.default_agent_id,
        )

        triggered_tasks: list[dict[str, Any]] = []
        agent_replies: list[dict[str, Any]] = []
        max_turn_agents = min(6, max(1, group.max_collab_rounds, group.max_concurrency))
        selected_agents = routing.target_agents[:max_turn_agents] if (trigger_agents and routing.target_agents) else []

        if selected_agents:
            turn_order_names = [a.name for a in selected_agents]
            turn_token = user_node.node_id
            with self._turn_lock:
                self._turn_handled_agents[turn_token] = set()
            try:
                for idx, agent in enumerate(selected_agents, start=1):
                    with self._turn_lock:
                        handled = self._turn_handled_agents.get(turn_token, set())
                        if agent.agent_id in handled:
                            continue
                        handled.add(agent.agent_id)
                    task, reply_msg = self._execute_agent_for_group(
                        ctx,
                        group=group,
                        agent=agent,
                        trigger_message_id=user_node.node_id,
                        prompt=clean_text,
                        reply_to_node_id=user_node.node_id,
                        quoted_node_id=reply_to_node_id,
                        parent_task_id=None,
                        round_count=1,
                        delegation_depth=0,
                        proactive=False,
                        turn_order_names=turn_order_names,
                        turn_index=idx,
                        turn_token=turn_token,
                    )
                    triggered_tasks.append(
                        {
                            "task_id": task.task_id,
                            "owner_agent_id": task.owner_agent_id,
                            "status": task.status,
                            "round_count": task.round_count,
                            "delegation_depth": task.delegation_depth,
                            "run_id": task.run_id,
                            "error_message": task.error_message,
                        }
                    )
                    if reply_msg is not None:
                        agent_replies.append(reply_msg)
                        self._publish_group_event(
                            ctx.tenant_id,
                            group_id,
                            "message_created",
                            {"node_id": reply_msg["node_id"], "sender_kind": "agent"},
                        )
            finally:
                with self._turn_lock:
                    self._turn_handled_agents.pop(turn_token, None)
                    stale_task_ids = [tid for tid, tok in self._task_turn_token.items() if tok == turn_token]
                    for tid in stale_task_ids:
                        self._task_turn_token.pop(tid, None)

        return {
            "message": {
                "node_id": user_node.node_id,
                "branch_id": user_node.branch_id,
                "role": user_node.role,
                "content": user_node.content,
                "created_at": user_node.created_at.isoformat(),
                "sender_kind": user_meta.sender_kind,
                "sender_id": user_meta.sender_id,
                "sender_name": user_meta.sender_name,
                "reply_to_node_id": user_meta.reply_to_node_id,
                "mentions": user_meta.mentions,
            },
            "routing_mode": routing.mode,
            "triggered_agent_ids": [a.agent_id for a in selected_agents],
            "tasks": triggered_tasks,
            "replies": agent_replies,
        }

    def delegate_to_agent(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        target_agent_id: str,
        instruction: str,
        parent_task_id: str | None = None,
    ) -> dict[str, Any]:
        """Bounded agent-to-agent delegation enforcing max_delegation_depth and max_collab_rounds (anti-loop)."""
        group, _ = self._require_group_member(ctx, group_id)
        target = self._repo.get_agent(ctx, target_agent_id)
        if target is None or target.group_id != group_id or not target.enabled:
            raise ResourceNotFoundError(f"Enabled agent '{target_agent_id}' not found in group '{group_id}'")

        next_depth = 1
        next_round = 1
        parent_run_id: str | None = None
        parent_initiator_principal_id: str | None = None
        parent_allowed_space_ids: list[str] | None = None
        parent_allowed_connector_ids: list[str] | None = None
        if parent_task_id:
            parent = self._repo.get_task(ctx, parent_task_id)
            if parent is None or parent.group_id != group_id:
                raise ResourceNotFoundError(f"Parent task '{parent_task_id}' not found")
            parent_run_id = parent.run_id
            parent_initiator_principal_id = parent.initiator_principal_id
            parent_agent = self._repo.get_agent(ctx, parent.owner_agent_id)
            if parent_agent is not None:
                parent_allowed_space_ids = self._resolve_live_group_spaces(
                    ctx,
                    list(dict.fromkeys([*group.knowledge_space_ids, *parent_agent.knowledge_space_ids])),
                    project_id=group.project_id,
                )
                parent_allowed_connector_ids = self._resolve_live_group_connectors(
                    ctx,
                    list(dict.fromkeys([*group.connector_ids, *parent_agent.connector_ids])),
                    project_id=group.project_id,
                )
            next_depth = parent.delegation_depth + 1
            next_round = parent.round_count + 1
            if next_depth > group.max_delegation_depth:
                raise RunConflictError(
                    f"Delegation depth limit exceeded ({next_depth} > {group.max_delegation_depth}); stopped to prevent infinite agent loop"
                )
            if next_round > group.max_collab_rounds:
                raise RunConflictError(
                    f"Collaboration round limit exceeded ({next_round} > {group.max_collab_rounds})"
                )

        inherited_turn_token: str | None = None
        if parent_task_id:
            with self._turn_lock:
                inherited_turn_token = self._task_turn_token.get(parent_task_id)
                if inherited_turn_token and inherited_turn_token in self._turn_handled_agents:
                    self._turn_handled_agents[inherited_turn_token].add(target.agent_id)

        task, reply_msg = self._execute_agent_for_group(
            ctx,
            group=group,
            agent=target,
            trigger_message_id=None,
            prompt=instruction.strip(),
            reply_to_node_id=None,
            parent_task_id=parent_task_id,
            round_count=next_round,
            delegation_depth=next_depth,
            proactive=False,
            turn_token=inherited_turn_token,
            parent_run_id=parent_run_id,
            initiator_principal_id=parent_initiator_principal_id,
            parent_allowed_space_ids=parent_allowed_space_ids,
            parent_allowed_connector_ids=parent_allowed_connector_ids,
        )
        if reply_msg is not None:
            self._publish_group_event(
                ctx.tenant_id,
                group_id,
                "message_created",
                {"node_id": reply_msg["node_id"], "sender_kind": "agent"},
            )
        return {
            "task_id": task.task_id,
            "status": task.status,
            "round_count": task.round_count,
            "delegation_depth": task.delegation_depth,
            "error_message": task.error_message,
            "reply": reply_msg,
        }

    def post_proactive_update(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        agent_id: str,
        content: str,
    ) -> dict[str, Any]:
        """Post a meaningful proactive update (background/scheduled completion, confirmation needed, or alert)."""
        group, _ = self._require_group_member(ctx, group_id)
        agent = self._repo.get_agent(ctx, agent_id)
        if agent is None or agent.group_id != group_id:
            raise ResourceNotFoundError(f"Agent '{agent_id}' not found in group")
        node = self._agent_runs.append_group_message(
            ctx,
            conversation_id=group.conversation_id,
            branch_id=group.default_branch_id,
            role="assistant",
            content=content.strip(),
        )
        meta = self._repo.put_message_meta(
            ctx,
            GroupMessageMeta(
                node_id=node.node_id,
                tenant_id=ctx.tenant_id,
                group_id=group_id,
                sender_kind="agent",
                sender_id=agent.agent_id,
                sender_name=agent.name,
                sender_avatar=agent.avatar,
                reply_to_node_id=None,
                mentions=[],
                proactive=True,
                created_at=node.created_at,
            ),
        )
        self._publish_group_event(
            ctx.tenant_id,
            group_id,
            "message_created",
            {"node_id": node.node_id, "sender_kind": "agent", "proactive": True},
        )
        return {
            "node_id": node.node_id,
            "content": node.content,
            "sender_name": meta.sender_name,
            "proactive": True,
            "created_at": node.created_at.isoformat(),
        }

    def _execute_agent_for_group(
        self,
        ctx: TenantContext,
        *,
        group: GroupRecord,
        agent: GroupAgentRecord,
        trigger_message_id: str | None,
        prompt: str,
        reply_to_node_id: str | None,
        parent_task_id: str | None,
        round_count: int,
        delegation_depth: int,
        proactive: bool,
        quoted_node_id: str | None = None,
        turn_order_names: Sequence[str] = (),
        turn_index: int = 0,
        turn_token: str | None = None,
        parent_run_id: str | None = None,
        initiator_principal_id: str | None = None,
        parent_allowed_space_ids: Sequence[str] | None = None,
        parent_allowed_connector_ids: Sequence[str] | None = None,
    ) -> tuple[GroupTaskRecord, dict[str, Any] | None]:
        if self._quota_check is not None:
            self._quota_check(ctx, "group_concurrency")
        active_count = self._repo.count_active_tasks(ctx, group.group_id)
        waiting_ancestors = 0
        cur_parent_id = parent_task_id
        for _ in range(max(1, group.max_delegation_depth + 1)):
            if not cur_parent_id:
                break
            parent_rec = self._repo.get_task(ctx, cur_parent_id)
            if parent_rec is None:
                break
            if parent_rec.status in ("RUNNING", "WAITING_APPROVAL", "WAITING_INPUT"):
                waiting_ancestors += 1
            cur_parent_id = parent_rec.parent_task_id
        effective_active = max(0, active_count - waiting_ancestors)
        if effective_active >= group.max_concurrency:
            raise RunConflictError(f"Group concurrency limit reached ({effective_active}/{group.max_concurrency})")

        now = datetime.now(UTC)
        task = self._repo.create_task(
            ctx,
            GroupTaskRecord(
                task_id=f"gtk_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                group_id=group.group_id,
                trigger_message_id=trigger_message_id,
                initiator_principal_id=ctx.principal_id,
                owner_agent_id=agent.agent_id,
                parent_task_id=parent_task_id,
                status="RUNNING",
                round_count=round_count,
                delegation_depth=delegation_depth,
                max_rounds=group.max_collab_rounds,
                max_depth=group.max_delegation_depth,
                run_id=None,
                error_message=None,
                created_at=now,
                updated_at=now,
            ),
        )
        if turn_token:
            with self._turn_lock:
                self._task_turn_token[task.task_id] = turn_token
        self._publish_group_event(
            ctx.tenant_id,
            group.group_id,
            "task_updated",
            {"task_id": task.task_id, "status": task.status, "owner_agent_id": task.owner_agent_id},
        )

        # Build strictly group-scoped conversation history (ONLY messages visible inside this group!)
        recent_msgs = self.list_messages(ctx, group.group_id, limit=40)
        transcript_lines = [
            f"[node_id={m['node_id']}] [{m['sender_name']}]: {m['content'][:600]}"
            for m in recent_msgs[-12:]
            if m.get("content")
        ]
        quoted_block = ""
        if quoted_node_id:
            quoted_msg = next((m for m in recent_msgs if m["node_id"] == quoted_node_id), None)
            if quoted_msg is not None:
                quoted_block = (
                    f"\n\n用户引用的原消息（[node_id={quoted_msg['node_id']}] [{quoted_msg['sender_name']}]）：\n"
                    f"{quoted_msg['content'][:600]}"
                )
        # Re-check LIVE org/project/linked knowledge spaces & connectors — NEVER personal!
        # When delegated from a parent agent task, strictly intersect with parent's allowed envelope!
        live_spaces = self._resolve_live_group_spaces(
            ctx,
            list(dict.fromkeys([*group.knowledge_space_ids, *agent.knowledge_space_ids])),
            project_id=group.project_id,
        )
        if parent_allowed_space_ids is not None:
            parent_space_set = set(parent_allowed_space_ids)
            live_spaces = [sid for sid in live_spaces if sid in parent_space_set]
        live_connectors = self._resolve_live_group_connectors(
            ctx,
            list(dict.fromkeys([*group.connector_ids, *agent.connector_ids])),
            project_id=group.project_id,
        )
        if parent_allowed_connector_ids is not None:
            parent_conn_set = set(parent_allowed_connector_ids)
            live_connectors = [cid for cid in live_connectors if cid in parent_conn_set]

        all_group_agents = self._repo.list_agents(ctx, group.group_id)
        peer_agents = [a for a in all_group_agents if a.enabled and a.agent_id != agent.agent_id]
        roster_section = ""
        if peer_agents:
            peer_desc = "；".join(
                f"@{a.name}（{a.role_description[:48]}）" if a.role_description else f"@{a.name}"
                for a in peer_agents[:6]
            )
            roster_section = f"群内其他协作成员：{peer_desc}\n"

        turn_section = ""
        if len(turn_order_names) > 1 and turn_index > 0:
            seq_str = " → ".join(turn_order_names)
            prev_names = list(turn_order_names[: turn_index - 1])
            next_names = list(turn_order_names[turn_index:])
            parts = [f"本轮依次发言顺序：{seq_str}，你是第 {turn_index}/{len(turn_order_names)} 位。"]
            if prev_names:
                parts.append(
                    f"前序成员（{'、'.join(prev_names)}）已发言，请直接承接其结论，严禁复述或重做他们已完成的工作。"
                )
            if next_names:
                parts.append(
                    f"后续还有 {'、'.join(next_names)} 接力，请严格聚焦你自己的职责范围，不要越界替后续成员作答，也不要重复委派已排队的后续成员。"
                )
            turn_section = "协作分工要求：" + "".join(parts) + "\n"

        role_section = f"角色职责：{agent.role_description}\n" if agent.role_description else ""
        system_persona = (
            f"你是群组「{group.name}」中的协作成员「{agent.name}」。\n"
            f"{role_section}"
            f"{roster_section}"
            f"{turn_section}"
            f"群聊公共行为原则：\n{COMMON_GROUP_COLLAB_PRINCIPLE}\n"
            "若仅需通过表情回应或无需文字补充，直接输出 [NO_REPLY]，系统不会发送多余文本气泡。\n"
            "隐私约束：仅依据本群组对话、同工作空间工作流及群组明确授权的组织共享资料作答，"
            "绝不可推测、编造或引用任何成员的个人长期记忆、个人私有文件或个人凭证；"
            "群组共享范围内未找到依据时直接说明即可，无需主动展开权限边界。"
        )
        full_prompt = (
            "以下是本群组最近的对话上下文：\n"
            + ("\n".join(transcript_lines) if transcript_lines else "（暂无历史消息）")
            + quoted_block
            + f"\n\n当前需要你响应的任务：\n{prompt}"
        )

        def _on_run_created(bound_run_id: str) -> None:
            try:
                self._repo.update_task(ctx, task.task_id, run_id=bound_run_id)
                self._publish_group_event(
                    ctx.tenant_id,
                    group.group_id,
                    "task_updated",
                    {
                        "task_id": task.task_id,
                        "run_id": bound_run_id,
                        "status": "RUNNING",
                        "owner_agent_id": agent.agent_id,
                    },
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("group.bind_run_id_publish_failed", task_id=task.task_id, error=str(exc))

        def _on_activity_event(evt: Any) -> None:
            summary = str((getattr(evt, "payload", None) or {}).get("summary") or "").strip()
            self._publish_group_event(
                ctx.tenant_id,
                group.group_id,
                "task_activity",
                {
                    "task_id": task.task_id,
                    "run_id": getattr(evt, "run_id", None),
                    "owner_agent_id": agent.agent_id,
                    "summary": summary,
                },
            )

        try:
            turn_kwargs: dict[str, Any] = {
                "workspace_id": group.workspace_id,
                "conversation_id": group.conversation_id,
                "branch_id": group.default_branch_id,
                "group_id": group.group_id,
                "agent_id": agent.agent_id,
                "agent_instructions": system_persona,
                "prompt": full_prompt,
                "model_id": agent.model_id,
                "authorized_knowledge_space_ids": live_spaces,
                "authorized_connector_ids": live_connectors,
                "allowed_skill_ids": agent.skill_ids,
                "group_service": self,
                "parent_task_id": task.task_id,
            }
            import inspect

            sig = inspect.signature(self._agent_runs.execute_group_agent_turn)
            if "on_run_created" in sig.parameters:
                turn_kwargs["on_run_created"] = _on_run_created
            if "on_activity_event" in sig.parameters:
                turn_kwargs["on_activity_event"] = _on_activity_event
            if "project_id" in sig.parameters:
                turn_kwargs["project_id"] = group.project_id
            if "group_scope" in sig.parameters:
                turn_kwargs["group_scope"] = group.scope
            if "initiator_principal_id" in sig.parameters:
                turn_kwargs["initiator_principal_id"] = initiator_principal_id or task.initiator_principal_id
            if "parent_run_id" in sig.parameters and parent_run_id:
                turn_kwargs["parent_run_id"] = parent_run_id

            turn_res = self._agent_runs.execute_group_agent_turn(ctx, **turn_kwargs)
            if len(turn_res) == 5:
                output_text, run_id, artifact_ids, final_task_status, err_msg = turn_res
            else:
                output_text, run_id, artifact_ids = turn_res
                final_task_status, err_msg = "COMPLETED", None

            # Never overwrite a user-cancelled task with a late completion or post a stale reply.
            latest_task = self._repo.get_task(ctx, task.task_id)
            if latest_task is not None and latest_task.status == "CANCELLED":
                return latest_task, None

            if final_task_status == "FAILED":
                failed_task = self._repo.update_task(
                    ctx,
                    task.task_id,
                    status="FAILED",
                    run_id=run_id,
                    error_message=err_msg or "执行失败",
                    if_not_cancelled=True,
                )
                self._publish_group_event(
                    ctx.tenant_id,
                    group.group_id,
                    "task_updated",
                    {
                        "task_id": failed_task.task_id,
                        "run_id": failed_task.run_id,
                        "status": failed_task.status,
                        "owner_agent_id": failed_task.owner_agent_id,
                    },
                )
                return failed_task, None

            if final_task_status in ("WAITING_APPROVAL", "WAITING_INPUT", "CANCELLED"):
                paused_task = self._repo.update_task(
                    ctx,
                    task.task_id,
                    status=final_task_status,
                    run_id=run_id,
                    if_not_cancelled=True,
                )
                self._publish_group_event(
                    ctx.tenant_id,
                    group.group_id,
                    "task_updated",
                    {
                        "task_id": paused_task.task_id,
                        "run_id": paused_task.run_id,
                        "status": paused_task.status,
                        "owner_agent_id": paused_task.owner_agent_id,
                    },
                )
                return paused_task, None

            clean_output = (output_text or "").strip()
            if clean_output in {"", "[NO_REPLY]", "[SILENT]", "NO_REPLY"} and not artifact_ids:
                done_task = self._repo.update_task(
                    ctx,
                    task.task_id,
                    status="COMPLETED",
                    run_id=run_id,
                    if_not_cancelled=True,
                )
                self._publish_group_event(
                    ctx.tenant_id,
                    group.group_id,
                    "task_updated",
                    {
                        "task_id": done_task.task_id,
                        "run_id": done_task.run_id,
                        "status": done_task.status,
                        "owner_agent_id": done_task.owner_agent_id,
                    },
                )
                return done_task, None

            node = self._agent_runs.append_group_message(
                ctx,
                conversation_id=group.conversation_id,
                branch_id=group.default_branch_id,
                role="assistant",
                content=clean_output or "已生成交付文件。",
                run_id=run_id,
            )
            meta = self._repo.put_message_meta(
                ctx,
                GroupMessageMeta(
                    node_id=node.node_id,
                    tenant_id=ctx.tenant_id,
                    group_id=group.group_id,
                    sender_kind="agent",
                    sender_id=agent.agent_id,
                    sender_name=agent.name,
                    sender_avatar=agent.avatar,
                    reply_to_node_id=reply_to_node_id,
                    mentions=[],
                    proactive=proactive,
                    created_at=node.created_at,
                ),
            )
            done_task = self._repo.update_task(
                ctx,
                task.task_id,
                status="COMPLETED",
                run_id=run_id,
                if_not_cancelled=True,
            )
            self._publish_group_event(
                ctx.tenant_id,
                group.group_id,
                "task_updated",
                {
                    "task_id": done_task.task_id,
                    "run_id": done_task.run_id,
                    "status": done_task.status,
                    "owner_agent_id": done_task.owner_agent_id,
                },
            )
            return done_task, {
                "node_id": node.node_id,
                "branch_id": node.branch_id,
                "role": node.role,
                "content": node.content,
                "run_id": run_id,
                "artifact_ids": artifact_ids,
                "sender_kind": meta.sender_kind,
                "sender_id": meta.sender_id,
                "sender_name": meta.sender_name,
                "sender_avatar": meta.sender_avatar,
                "reply_to_node_id": meta.reply_to_node_id,
                "proactive": meta.proactive,
                "created_at": node.created_at.isoformat(),
            }
        except Exception as exc:  # noqa: BLE001
            err = str(exc)[:300] or type(exc).__name__
            failed = self._repo.update_task(
                ctx,
                task.task_id,
                status="FAILED",
                error_message=err,
                if_not_cancelled=True,
            )
            self._publish_group_event(
                ctx.tenant_id,
                group.group_id,
                "task_updated",
                {
                    "task_id": failed.task_id,
                    "run_id": failed.run_id,
                    "status": failed.status,
                    "owner_agent_id": failed.owner_agent_id,
                },
            )
            logger.warning("group.agent_turn_failed", group_id=group.group_id, agent_id=agent.agent_id, error=err)
            return failed, None
