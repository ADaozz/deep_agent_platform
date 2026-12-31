"""Group membership, human message routing and coordinator turns.

Only user messages select speaking roles. Assignments run in separate, initiator-owned
sessions with live grants. The group transcript contains shared text and server-owned
block descriptors. Each reader gets an independently authorized projection.
"""

from __future__ import annotations

import json
import secrets
import uuid
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import structlog

from packages.contracts.runtime import PlatformRunStatus
from packages.platform_core.application.agent_groups import CoordinatorReceipt, coordinator_summary
from packages.platform_core.application.audit import audit
from packages.platform_core.application.execution_authority import ExecutionAuthority
from packages.platform_core.application.group_blocks import GroupBlocks
from packages.platform_core.application.group_execution import GroupExecutionService
from packages.platform_core.application.group_messages import GroupMessages
from packages.platform_core.application.project_references import ProjectReferences, visible_links
from packages.platform_core.application.session_control import SessionControl
from packages.platform_core.domain.audit import AuditOutcome
from packages.platform_core.domain.conversations import RunCommandType, RunConflictError
from packages.platform_core.domain.group_execution import ExecutionRepository, ExpectedOutput, reference_id
from packages.platform_core.domain.groups import (
    COMMON_GROUP_COLLAB_PRINCIPLE,
    DEFAULT_GROUP_ROLES,
    DEFAULT_GROUP_ROLES_BY_ID,
    DEFAULT_GROUP_TEAMS,
    DEFAULT_GROUP_TEAMS_BY_ID,
    GROUP_SAFE_MEMORY_POLICY,
    CustomRoleRecord,
    CustomTeamRecord,
    GroupAgentRecord,
    GroupInviteRecord,
    GroupMemberRecord,
    GroupRecord,
    GroupRepositoryPort,
    GroupTaskRecord,
    can_manage_group,
    resolve_group_routing,
)
from packages.platform_core.domain.identity import AuthorizationError, Principal, ResourceNotFoundError
from packages.platform_core.domain.rbac import authorize_workspace_access
from packages.platform_core.domain.run_trace import project_run_trace
from packages.platform_core.domain.scope import ResourceType
from packages.platform_core.domain.tenancy import TenantContext, TenantRole, WorkspaceKind

logger = structlog.get_logger(__name__)


class GroupService:
    def __init__(
        self,
        *,
        repo: GroupRepositoryPort,
        tenancy: Any,
        agent_runs: Any,
        turn: Callable[..., tuple[str, str, list[CoordinatorReceipt], str, str | None]],
        audits: Any,
        knowledge: Any = None,
        connectors: Any = None,
        files: Any = None,
        event_bus: Any = None,
        quota_check: Callable[[TenantContext, str], None] | None = None,
        resource_links: Any = None,
        dispatch_group: Callable[[dict[str, str]], None] | None = None,
        execution_store: ExecutionRepository | None = None,
    ) -> None:
        self.authority = ExecutionAuthority(self)
        self.execution_store = execution_store
        self.executions = GroupExecutionService(self, execution_store) if execution_store else None
        self._repo = repo
        self._tenancy = tenancy
        self._agent_runs = agent_runs
        self._turn = turn
        self._audits = audits
        self._knowledge = knowledge
        self._connectors = connectors
        self.sessions = SessionControl(self)
        self.blocks = GroupBlocks(self)
        self._messages = GroupMessages(repo, files, self._publish_group_event, self.blocks.project)
        self._event_bus = event_bus
        self._quota_check = quota_check
        self._resource_links = resource_links
        self._dispatch_group = dispatch_group
        self._attention_notifier: Any = None

    def set_attention_notifier(self, notifier: Any) -> None:
        self._attention_notifier = notifier

    def _notify_activity_changed(self, ctx: TenantContext) -> None:
        notifier = self._attention_notifier
        if notifier is not None:
            notifier.notify_activity_changed(ctx)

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
            logger.debug("group.event_publish_failed", group_id=group_id, event_type=event_type, error_type=type(exc).__name__)

    def list_presets(self, ctx: TenantContext | None = None) -> dict[str, Any]:
        custom_roles_payload: list[dict[str, Any]] = []
        custom_teams_payload: list[dict[str, Any]] = []
        if ctx is not None and hasattr(self._repo, "list_custom_roles"):
            custom_roles = self._repo.list_custom_roles(ctx)
            custom_by_id = {r.role_id: r for r in custom_roles}
            custom_roles_payload = [
                {
                    "role_id": r.role_id,
                    "name": r.name,
                    "role_description": r.role_description,
                    "model_id": r.model_id,
                    "source": "custom",
                    "created_at": r.created_at.isoformat(),
                    "updated_at": r.updated_at.isoformat(),
                }
                for r in custom_roles
            ]
            if hasattr(self._repo, "list_custom_teams"):
                for t in self._repo.list_custom_teams(ctx):
                    resolved_members = self._hydrate_team_members(t.member_roles, custom_by_id)
                    default_member = next(
                        (m for m in resolved_members if m["role_id"] == t.default_role_id),
                        resolved_members[0] if resolved_members else None,
                    )
                    custom_teams_payload.append(
                        {
                            "team_id": t.team_id,
                            "name": t.name,
                            "source": "custom",
                            "goal": t.goal,
                            "role_ids": [m["role_id"] for m in resolved_members],
                            "role_names": [m["name"] for m in resolved_members],
                            "member_roles": resolved_members,
                            "default_role_id": default_member["role_id"] if default_member else "",
                            "default_role_name": default_member["name"] if default_member else "",
                            "created_at": t.created_at.isoformat(),
                            "updated_at": t.updated_at.isoformat(),
                        }
                    )
        return {
            "roles": [
                {
                    "role_id": r.role_id,
                    "name": r.name,
                    "role_description": r.role_description,
                    "source": "public",
                }
                for r in DEFAULT_GROUP_ROLES
            ],
            "teams": [
                {
                    "team_id": t.team_id,
                    "name": t.name,
                    "source": "public",
                    "role_ids": list(t.role_ids),
                    "role_names": [DEFAULT_GROUP_ROLES_BY_ID[rid].name for rid in t.role_ids],
                    "default_role_id": t.default_role_id,
                    "default_role_name": DEFAULT_GROUP_ROLES_BY_ID[t.default_role_id].name,
                    "goal": t.goal,
                }
                for t in DEFAULT_GROUP_TEAMS
            ],
            "custom_roles": custom_roles_payload,
            "custom_teams": custom_teams_payload,
        }

    @staticmethod
    def _hydrate_team_members(
        raw_members: Sequence[dict[str, Any]],
        custom_by_id: dict[str, CustomRoleRecord],
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for item in raw_members:
            source = str(item.get("source") or "public")
            role_id = str(item.get("role_id") or "").strip()
            if source == "public" and role_id in DEFAULT_GROUP_ROLES_BY_ID:
                pub = DEFAULT_GROUP_ROLES_BY_ID[role_id]
                out.append(
                    {
                        "source": "public",
                        "role_id": pub.role_id,
                        "name": pub.name,
                        "role_description": pub.role_description,
                        "model_id": "default",
                    }
                )
            elif source == "custom" and role_id in custom_by_id:
                cr = custom_by_id[role_id]
                out.append(
                    {
                        "source": "custom",
                        "role_id": cr.role_id,
                        "name": cr.name,
                        "role_description": cr.role_description,
                        "model_id": cr.model_id,
                    }
                )
            else:
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                out.append(
                    {
                        "source": "custom" if source == "custom" else "public",
                        "role_id": role_id or f"inline_{name}",
                        "name": name,
                        "role_description": str(item.get("role_description") or "").strip(),
                        "model_id": str(item.get("model_id") or "default").strip() or "default",
                    }
                )
        return out

    def _normalize_custom_team_members(
        self,
        ctx: TenantContext,
        member_roles: Sequence[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        custom_by_id = {r.role_id: r for r in self._repo.list_custom_roles(ctx)}
        cleaned: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        for raw in member_roles:
            source = str(raw.get("source") or "public").strip().lower()
            role_id = str(raw.get("role_id") or "").strip()
            if source == "public":
                preset = DEFAULT_GROUP_ROLES_BY_ID.get(role_id)
                if preset is None:
                    raise ValueError(f"Unknown public role '{role_id}'")
                entry = {
                    "source": "public",
                    "role_id": preset.role_id,
                    "name": preset.name,
                    "role_description": preset.role_description,
                    "model_id": "default",
                }
            elif source == "custom":
                cr = custom_by_id.get(role_id)
                if cr is not None:
                    entry = {
                        "source": "custom",
                        "role_id": cr.role_id,
                        "name": cr.name,
                        "role_description": cr.role_description,
                        "model_id": cr.model_id,
                    }
                else:
                    fallback_name = str(raw.get("name") or "").strip()
                    if not fallback_name:
                        raise ResourceNotFoundError(f"Custom role '{role_id}' not found")
                    entry = {
                        "source": "custom",
                        "role_id": role_id or f"cr_{uuid.uuid4().hex[:12]}",
                        "name": fallback_name[:60],
                        "role_description": str(raw.get("role_description") or "").strip()[:1000],
                        "model_id": str(raw.get("model_id") or "default").strip() or "default",
                    }
            else:
                raise ValueError(f"Unsupported role source: {source!r}")
            name_key = entry["name"].casefold()
            if name_key in seen_names:
                continue
            seen_names.add(name_key)
            cleaned.append(entry)
            if len(cleaned) >= 12:
                break
        if not cleaned:
            raise ValueError("团队至少需要包含 1 个角色成员")
        return cleaned

    def list_custom_roles(self, ctx: TenantContext) -> list[CustomRoleRecord]:
        return self._repo.list_custom_roles(ctx)

    def create_custom_role(
        self,
        ctx: TenantContext,
        *,
        name: str,
        role_description: str = "",
        model_id: str = "default",
    ) -> CustomRoleRecord:
        clean_name = name.strip()[:60]
        if not clean_name:
            raise ValueError("角色名称不能为空")
        now = datetime.now(UTC)
        rec = CustomRoleRecord(
            role_id=f"cr_{uuid.uuid4().hex[:18]}",
            tenant_id=ctx.tenant_id,
            owner_principal_id=ctx.principal_id,
            name=clean_name,
            role_description=role_description.strip()[:1000],
            model_id=model_id.strip() or "default",
            created_at=now,
            updated_at=now,
        )
        created = self._repo.create_custom_role(ctx, rec)
        audit(self._audits, ctx, "group.custom_role.create", "custom_role", created.role_id, metadata={"name": clean_name})
        return created

    def update_custom_role(
        self,
        ctx: TenantContext,
        role_id: str,
        *,
        name: str | None = None,
        role_description: str | None = None,
        model_id: str | None = None,
    ) -> CustomRoleRecord:
        clean_name = name.strip()[:60] if isinstance(name, str) else None
        if clean_name == "":
            raise ValueError("角色名称不能为空")
        clean_desc = role_description.strip()[:1000] if isinstance(role_description, str) else None
        clean_mid = (model_id.strip() or "default") if isinstance(model_id, str) else None
        updated = self._repo.update_custom_role(
            ctx, role_id, name=clean_name, role_description=clean_desc, model_id=clean_mid
        )
        audit(self._audits, ctx, "group.custom_role.update", "custom_role", role_id)
        return updated

    def delete_custom_role(self, ctx: TenantContext, role_id: str) -> bool:
        deleted = self._repo.delete_custom_role(ctx, role_id)
        if deleted:
            audit(self._audits, ctx, "group.custom_role.delete", "custom_role", role_id)
        return deleted

    def list_custom_teams(self, ctx: TenantContext) -> list[dict[str, Any]]:
        return self.list_presets(ctx)["custom_teams"]

    def create_custom_team(
        self,
        ctx: TenantContext,
        *,
        name: str,
        goal: str = "",
        member_roles: Sequence[dict[str, Any]],
        default_role_id: str = "",
    ) -> CustomTeamRecord:
        clean_name = name.strip()[:60]
        if not clean_name:
            raise ValueError("团队名称不能为空")
        normalized = self._normalize_custom_team_members(ctx, member_roles)
        valid_ids = {m["role_id"] for m in normalized}
        resolved_default = default_role_id.strip() if default_role_id and default_role_id.strip() in valid_ids else normalized[0]["role_id"]
        now = datetime.now(UTC)
        rec = CustomTeamRecord(
            team_id=f"ct_{uuid.uuid4().hex[:18]}",
            tenant_id=ctx.tenant_id,
            owner_principal_id=ctx.principal_id,
            name=clean_name,
            goal=goal.strip()[:300],
            member_roles=normalized,
            default_role_id=resolved_default,
            created_at=now,
            updated_at=now,
        )
        created = self._repo.create_custom_team(ctx, rec)
        audit(
            self._audits, ctx, "group.custom_team.create", "custom_team", created.team_id,
            metadata={"name": clean_name, "member_count": len(normalized)},
        )
        return created

    def update_custom_team(
        self,
        ctx: TenantContext,
        team_id: str,
        *,
        name: str | None = None,
        goal: str | None = None,
        member_roles: Sequence[dict[str, Any]] | None = None,
        default_role_id: str | None = None,
    ) -> CustomTeamRecord:
        existing = self._repo.get_custom_team(ctx, team_id)
        if existing is None:
            raise ResourceNotFoundError(f"Custom team '{team_id}' not found")
        clean_name = name.strip()[:60] if isinstance(name, str) else None
        if clean_name == "":
            raise ValueError("团队名称不能为空")
        clean_goal = goal.strip()[:300] if isinstance(goal, str) else None
        normalized = self._normalize_custom_team_members(ctx, member_roles) if member_roles is not None else None
        effective_members = normalized if normalized is not None else existing.member_roles
        valid_ids = {str(m.get("role_id") or "") for m in effective_members}
        resolved_default: str | None = None
        if default_role_id is not None:
            d = default_role_id.strip()
            resolved_default = d if d in valid_ids else (str(effective_members[0].get("role_id") or "") if effective_members else "")
        elif normalized is not None and existing.default_role_id not in valid_ids:
            resolved_default = str(effective_members[0].get("role_id") or "") if effective_members else ""
        updated = self._repo.update_custom_team(
            ctx,
            team_id,
            name=clean_name,
            goal=clean_goal,
            member_roles=normalized,
            default_role_id=resolved_default,
        )
        audit(self._audits, ctx, "group.custom_team.update", "custom_team", team_id)
        return updated

    def delete_custom_team(self, ctx: TenantContext, team_id: str) -> bool:
        deleted = self._repo.delete_custom_team(ctx, team_id)
        if deleted:
            audit(self._audits, ctx, "group.custom_team.delete", "custom_team", team_id)
        return deleted


    def require_group_member(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        require_owner_or_admin: bool = False,
    ) -> tuple[GroupRecord, GroupMemberRecord]:
        group = self._repo.get_group(ctx, group_id)
        if group is None:
            raise ResourceNotFoundError(f"Group '{group_id}' not found")
        member = self._repo.get_member(ctx, group_id, ctx.principal_id)
        if member is None:
            raise AuthorizationError("You are not a member of this group")
        pm = self._tenancy.get_project_member(ctx, group.project_id, ctx.principal_id) if group.project_id else None
        if group.project_id and not pm:
            raise AuthorizationError("Project membership revoked")
        if require_owner_or_admin and not can_manage_group(ctx, group.scope, owner=member.role == "owner", project_member=pm):
            raise AuthorizationError("Group management requires group owner or scope administrator")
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

    def resolve_group_agent_resources(
        self, ctx: TenantContext, group: GroupRecord, agent: GroupAgentRecord,
    ) -> tuple[list[str], list[str]]:
        if group.tenant_id != ctx.tenant_id or agent.group_id != group.group_id or not agent.enabled:
            raise AuthorizationError("Invalid group role")
        return (
            self._resolve_live_group_spaces(
                ctx, [*group.knowledge_space_ids, *agent.knowledge_space_ids], project_id=group.project_id,
            ),
            self._resolve_live_group_connectors(
                ctx, [*group.connector_ids, *agent.connector_ids], project_id=group.project_id,
            ),
        )

    def discover_platform_capabilities(
        self, ctx: TenantContext, group_id: str, agent_id: str, query: str = "",
    ) -> list[dict[str, Any]]:
        from packages.platform_core.application.platform_capabilities import discover_capabilities
        from packages.platform_core.domain.scope import merge_policies

        group, member = self.require_group_member(ctx, group_id)
        agent = self._repo.get_agent(ctx, agent_id)
        if group.archived or not agent or agent.group_id != group_id or not agent.enabled:
            raise AuthorizationError("Group role unavailable")
        pid = group.project_id
        policies = self._agent_runs._policy_service
        blocked = merge_policies(
            policies.get_org_policy(ctx), policies.get_project_policy(ctx, pid) if pid else None,
        ).blocked_tool_patterns
        return discover_capabilities(
            query, ctx=ctx, project_id=pid, blocked_tool_patterns=tuple(blocked), group_scope=group.scope,
            project_member=self._tenancy.get_project_member(ctx, pid, ctx.principal_id) if pid else None,
            group_owner=member.role == "owner", can_create_project=group.scope == "organization" and self._tenancy.can_create_project(ctx),
        )

    def dispatch_execution(self, ctx: TenantContext, group_id: str, **request: Any) -> dict[str, Any]:
        if self.executions is None:
            raise RunConflictError("Execution store unavailable")
        try:
            return self.executions.dispatch(ctx, group_id, **request)
        except (AuthorizationError, ResourceNotFoundError, RunConflictError):
            audit(self._audits, ctx, "execution.dispatch", "group", group_id, outcome=AuditOutcome.DENY)
            raise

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
                logger.debug("group.linked_spaces_lookup_failed", error_type=type(exc).__name__)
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
                logger.debug("group.linked_connectors_lookup_failed", error_type=type(exc).__name__)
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

    def _resolve_workspace(self, ctx: TenantContext, workspace_id: str | None, scope: str) -> str:
        kind = WorkspaceKind.PERSONAL if scope == "personal" else WorkspaceKind.TEAM
        if workspace_id:
            ws = self._tenancy.get_workspace(ctx, workspace_id)
        else:
            ws = next((w for w in self._tenancy.list_workspaces(ctx) if w.kind == kind), None)
        if not ws or ws.kind != kind:
            audit(self._audits, ctx, "group.workspace", "workspace", workspace_id or "", outcome=AuditOutcome.DENY)
            raise AuthorizationError("组织群需要团队工作空间，个人群需要本人工作空间")
        authorize_workspace_access(ctx, ws, write=True)
        return ws.workspace_id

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
        source_group_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> GroupRecord:
        from packages.platform_core.domain.tenancy import ProjectRole

        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Group name is required")
        clean_pid = project_id.strip() if project_id and project_id.strip() else None
        if not scope and not clean_pid:
            tenant = self._tenancy.get_tenant(ctx)
            scope = "personal" if tenant and tenant.is_personal else "organization"
        resolved_scope = (scope or "project").strip().lower()
        if resolved_scope not in {"personal", "project", "organization"}:
            raise ValueError("Group scope must be 'personal', 'project', or 'organization'")
        if resolved_scope == "project":
            if not clean_pid:
                raise ValueError("Project-scoped group requires project_id")
            proj = self._tenancy.require_project_access(ctx, clean_pid, minimum_role=ProjectRole.EDITOR)
            ws_id = proj.workspace_id
        else:
            clean_pid = None
            ws_id = self._resolve_workspace(ctx, workspace_id, resolved_scope)

        safe_spaces = self._validate_org_knowledge_spaces(ctx, knowledge_space_ids, project_id=clean_pid)
        safe_connectors = self._validate_org_connectors(ctx, connector_ids, project_id=clean_pid)

        creation_key = None
        if source_group_id is not None or idempotency_key is not None:
            if not source_group_id or not (idempotency_key or "").strip():
                raise ValueError("Group creation requires a source and an idempotency key")
            source, _ = self.require_group_member(ctx, source_group_id)
            if (source.archived or source.workspace_id != ws_id or source.project_id != clean_pid
                    or source.scope != resolved_scope or member_principal_ids or safe_spaces or safe_connectors):
                raise AuthorizationError("Only an empty group in the current scope may be created")
            creation_key = reference_id("conv", ctx.tenant_id, ctx.principal_id, source_group_id, idempotency_key.strip())
        conv, default_branch = self._agent_runs.conversation_records(
            ctx,
            workspace_id=ws_id,
            title=f"群组 · {clean_name}",
            project_id=clean_pid,
            memory_policy=GROUP_SAFE_MEMORY_POLICY,
        )
        if creation_key:
            conv = replace(conv, conversation_id=creation_key, execution_policy={
                "source_group_id": source_group_id, "request_key": reference_id("create", clean_name, description.strip()),
            })
            default_branch = replace(default_branch, conversation_id=creation_key)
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
        members = []
        for pid in dict.fromkeys([ctx.principal_id, *(p.strip() for p in member_principal_ids if p.strip())]):
            if pid != ctx.principal_id:
                self._verify_tenant_member(ctx, pid)
            members.append(GroupMemberRecord(
                group_id=group.group_id, tenant_id=ctx.tenant_id, principal_id=pid, joined_at=now,
                role="owner" if pid == ctx.principal_id else "member",
            ))
        created, inserted = self._repo.create_group(ctx, group, conv, default_branch, members)
        if not inserted:
            return self.require_group_member(ctx, created.group_id)[0]
        audit(self._audits, ctx, "conversation.create", "conversation", created.conversation_id)
        audit(
            self._audits, ctx, "group.create", "group", created.group_id,
            metadata={"name": created.name, "scope": created.scope, "project_id": created.project_id},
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
            linked_ids = visible_links(ctx, self._resource_links, ResourceType.GROUP, project_id)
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
        if not groups:
            return []
        projects = ProjectReferences.load(ctx, self._tenancy, self._resource_links, ResourceType.GROUP)
        activity = self._repo.list_activity(ctx, [g.group_id for g in groups])
        summaries = []
        for group in groups:
            item = activity.get(group.group_id)
            if not item:  # Membership may have been revoked since the list query.
                continue
            preview = " ".join((item.content or "").split())
            if len(preview) > 120:
                preview = preview[:120] + "…"
            running = item.running_agent_count
            summaries.append({
                "group": group,
                "scope": group.scope,
                **projects.describe(group.group_id, group.project_id),
                "execution_source_summary": (
                    f"{running} 个 Agent 执行中" if running else
                    f"最近任务：{item.task_status}" if item.task_status else "暂无执行记录"
                ),
                "agent_count": item.agent_count,
                "member_count": item.member_count,
                "last_message_preview": preview or ("（附件消息）" if item.has_attachments else None),
                "last_message_sender": item.sender_name or None,
                "last_activity_at": item.last_activity_at.isoformat(),
                "running_agent_count": running,
                "waiting_action_count": item.waiting_action_count,
            })
        summaries.sort(key=lambda item: item["last_activity_at"], reverse=True)
        return summaries

    def get_group_detail(self, ctx: TenantContext, group_id: str) -> dict[str, Any]:
        group, _ = self.require_group_member(ctx, group_id)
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
        expected_updated_at: datetime | None = None,
    ) -> GroupRecord:
        group, _ = self.require_group_member(ctx, group_id, require_owner_or_admin=True)
        safe_spaces = (
            self._validate_org_knowledge_spaces(ctx, knowledge_space_ids, project_id=group.project_id)
            if knowledge_space_ids is not None
            else None
        )
        safe_conns = (
            self._validate_org_connectors(ctx, connector_ids, project_id=group.project_id)
            if connector_ids is not None
            else None
        )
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
            archived=archived, expected_updated_at=expected_updated_at,
        )
        audit(self._audits, ctx, "group.update", "group", group_id, metadata={"archived": archived})
        return updated

    def invite_member(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        principal_id: str,
        role: str = "member",
    ) -> GroupMemberRecord:
        self.require_group_member(ctx, group_id, require_owner_or_admin=True)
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
        audit(self._audits, ctx, "group.member.invite", "group", group_id, metadata={"principal_id": principal_id})
        return member

    def remove_member(self, ctx: TenantContext, group_id: str, principal_id: str) -> bool:
        if principal_id != ctx.principal_id:
            group, _ = self.require_group_member(ctx, group_id, require_owner_or_admin=True)
        else:
            group, _ = self.require_group_member(ctx, group_id)
        if principal_id == group.created_by:
            raise ValueError("群聊创建者不可移出，请使用解散群聊")
        removed = self._repo.remove_member(ctx, group_id, principal_id)
        if removed:
            audit(
                self._audits, ctx, "group.member.remove", "group", group_id,
                metadata={"principal_id": principal_id},
            )
        return removed

    def dissolve_group(self, ctx: TenantContext, group_id: str) -> bool:
        """Permanently dissolve a group. Strictly restricted to the group's creator."""
        group, _ = self.require_group_member(ctx, group_id)
        if group.created_by != ctx.principal_id:
            raise AuthorizationError("仅群聊创建者可解散群聊")
        if hasattr(self._repo, "cancel_active_tasks"):
            self._repo.cancel_active_tasks(ctx, group_id)
        deleted = self._repo.delete_group(ctx, group_id)
        if deleted:
            audit(
                self._audits, ctx, "group.dissolve", "group", group_id,
                metadata={"name": group.name, "scope": group.scope},
            )
            self._publish_group_event(ctx.tenant_id, group_id, "group.dissolved", {"group_id": group_id})
        return deleted

    # ------------------------------------------------------------------
    # Shareable Group Invite Links
    # ------------------------------------------------------------------

    def create_invite(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        expires_hours: int = 168,
        max_uses: int | None = None,
        regenerate: bool = False,
    ) -> GroupInviteRecord:
        group, _ = self.require_group_member(ctx, group_id, require_owner_or_admin=True)
        if group.archived:
            raise ValueError("已归档群聊无法生成邀请链接")
        now = datetime.now(UTC)
        if not regenerate:
            for existing in self._repo.list_invites(ctx, group_id):
                if (
                    existing.revoked_at is None
                    and existing.expires_at > now
                    and (existing.max_uses is None or existing.use_count < existing.max_uses)
                ):
                    return existing
        ttl_hours = max(1, min(24 * 30, int(expires_hours)))
        invite = GroupInviteRecord(
            invite_id=f"ginv_{uuid.uuid4().hex[:18]}",
            tenant_id=ctx.tenant_id,
            group_id=group_id,
            token=secrets.token_urlsafe(24),
            created_by=ctx.principal_id,
            expires_at=now + timedelta(hours=ttl_hours),
            max_uses=max(1, int(max_uses)) if max_uses is not None else None,
            use_count=0,
            revoked_at=None,
            created_at=now,
        )
        created = self._repo.create_invite(ctx, invite)
        audit(
            self._audits, ctx, "group.invite.create", "group_invite", created.invite_id,
            metadata={"group_id": group_id, "expires_at": created.expires_at.isoformat()},
        )
        return created

    def list_invites(self, ctx: TenantContext, group_id: str) -> list[GroupInviteRecord]:
        self.require_group_member(ctx, group_id, require_owner_or_admin=True)
        return self._repo.list_invites(ctx, group_id)

    def revoke_invite(self, ctx: TenantContext, group_id: str, invite_id: str) -> bool:
        self.require_group_member(ctx, group_id, require_owner_or_admin=True)
        revoked = self._repo.revoke_invite(ctx, group_id, invite_id)
        if revoked:
            audit(
                self._audits, ctx, "group.invite.revoke", "group_invite", invite_id,
                metadata={"group_id": group_id},
            )
        return revoked

    def _evaluate_invite_access(self, principal: Principal, token: str) -> tuple[dict[str, Any], bool, str | None, bool, bool]:
        bundle = self._repo.lookup_invite_by_token(token)
        if bundle is None:
            raise ResourceNotFoundError("邀请链接不存在或已失效")
        invite: GroupInviteRecord = bundle["invite"]
        group: GroupRecord = bundle["group"]
        now = datetime.now(UTC)
        if invite.revoked_at is not None:
            raise ValueError("该邀请链接已被撤销")
        if invite.expires_at <= now:
            raise ValueError("该邀请链接已过期")
        if invite.max_uses is not None and invite.use_count >= invite.max_uses:
            raise ValueError("该邀请链接已达到使用上限")
        if group.archived:
            raise ValueError("该群聊已归档，无法加入")

        already_member = principal.principal_id in set(bundle.get("member_principal_ids") or ())
        membership = None
        tenants_repo = getattr(self._tenancy, "_tenants", None)
        if tenants_repo is not None and hasattr(tenants_repo, "get_membership"):
            membership = tenants_repo.get_membership(invite.tenant_id, principal.principal_id)
        has_tenant_membership = membership is not None

        is_personal_tenant = bool(bundle.get("is_personal_tenant", False))
        inviter_role = str(bundle.get("inviter_tenant_role") or "")
        tenant_name = str(bundle.get("tenant_name") or "")

        if already_member:
            return bundle, True, None, True, has_tenant_membership

        if not has_tenant_membership:
            if is_personal_tenant:
                return (
                    bundle,
                    False,
                    "这是个人空间内的群聊，仅支持空间成员加入；如需跨成员协作请在组织空间创建群聊",
                    False,
                    False,
                )
            if group.scope == "project" and group.project_id:
                return (
                    bundle,
                    False,
                    "该群聊属于特定项目，请联系组织及项目管理员先将你加入对应组织与项目",
                    False,
                    False,
                )
            if inviter_role not in {TenantRole.ORG_OWNER.value, TenantRole.ORG_ADMIN.value}:
                return (
                    bundle,
                    False,
                    f"请先加入「{tenant_name or '目标组织'}」后再通过邀请链接加入此群聊",
                    False,
                    False,
                )
            return bundle, True, None, False, False

        if group.scope == "project" and group.project_id:
            joiner_ctx = TenantContext(
                tenant_id=invite.tenant_id,
                principal_id=principal.principal_id,
                role=membership.role,
            )
            pm = self._tenancy.get_project_member(joiner_ctx, group.project_id, principal.principal_id)
            if pm is None:
                return (
                    bundle,
                    False,
                    "该群聊属于特定项目，请联系项目管理员先将你加入对应项目",
                    False,
                    True,
                )
        return bundle, True, None, False, True

    def preview_invite(self, principal: Principal, token: str) -> dict[str, Any]:
        bundle, can_join, reason, already_member, _ = self._evaluate_invite_access(principal, token)
        invite: GroupInviteRecord = bundle["invite"]
        group: GroupRecord = bundle["group"]
        return {
            "invite_id": invite.invite_id,
            "token": invite.token,
            "group_id": group.group_id,
            "group_name": group.name,
            "group_description": group.description,
            "scope": group.scope,
            "tenant_id": invite.tenant_id,
            "tenant_name": bundle.get("tenant_name") or "",
            "inviter_name": bundle.get("inviter_name") or "",
            "member_count": bundle.get("member_count") or 0,
            "agent_count": bundle.get("agent_count") or 0,
            "expires_at": invite.expires_at.isoformat(),
            "already_member": already_member,
            "can_join": can_join,
            "reason": reason,
        }

    def accept_invite(self, principal: Principal, token: str) -> dict[str, Any]:
        bundle, can_join, reason, already_member, has_tenant_membership = self._evaluate_invite_access(principal, token)
        invite: GroupInviteRecord = bundle["invite"]
        group: GroupRecord = bundle["group"]
        if not can_join:
            raise AuthorizationError(reason or "无权通过该邀请链接加入群聊")

        if already_member:
            return {
                "group_id": group.group_id,
                "tenant_id": invite.tenant_id,
                "workspace_id": group.workspace_id,
                "group_name": group.name,
                "already_member": True,
                "joined": False,
            }

        role_for_ctx = TenantRole.MEMBER
        if not has_tenant_membership:
            inviter_role = TenantRole(str(bundle["inviter_tenant_role"]))
            inviter_ctx = TenantContext(
                tenant_id=invite.tenant_id,
                principal_id=invite.created_by,
                role=inviter_role,
            )
            # Consume the invite atomically BEFORE granting organization membership so concurrent
            # max_uses exhaustion or revocation never leaves an orphaned tenant membership.
            consumed = self._repo.consume_invite(inviter_ctx, invite.invite_id)
            if consumed is None:
                raise ValueError("该邀请链接已失效或达到使用上限")
            membership, _ = self._tenancy.add_member(
                inviter_ctx,
                target_principal_id=principal.principal_id,
                role=TenantRole.MEMBER,
            )
            role_for_ctx = membership.role
            joiner_ctx = TenantContext(
                tenant_id=invite.tenant_id,
                principal_id=principal.principal_id,
                role=role_for_ctx,
            )
        else:
            tenants_repo = getattr(self._tenancy, "_tenants", None)
            mem = tenants_repo.get_membership(invite.tenant_id, principal.principal_id) if tenants_repo else None
            if mem is not None:
                role_for_ctx = mem.role
            joiner_ctx = TenantContext(
                tenant_id=invite.tenant_id,
                principal_id=principal.principal_id,
                role=role_for_ctx,
            )
            consumed = self._repo.consume_invite(joiner_ctx, invite.invite_id)
            if consumed is None:
                raise ValueError("该邀请链接已失效或达到使用上限")

        self._repo.add_member(
            joiner_ctx,
            GroupMemberRecord(
                group_id=group.group_id,
                tenant_id=invite.tenant_id,
                principal_id=principal.principal_id,
                role="member",
                joined_at=datetime.now(UTC),
            ),
        )
        audit(
            self._audits,
            joiner_ctx,
            "group.invite.accept",
            "group",
            group.group_id,
            metadata={"invite_id": invite.invite_id, "invited_by": invite.created_by},
        )
        self._publish_group_event(
            invite.tenant_id,
            group.group_id,
            "group.member.joined",
            {"principal_id": principal.principal_id, "display_name": principal.display_name or principal.email},
        )
        return {
            "group_id": group.group_id,
            "tenant_id": invite.tenant_id,
            "workspace_id": group.workspace_id,
            "group_name": group.name,
            "already_member": False,
            "joined": True,
        }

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
        group, _ = self.require_group_member(ctx, group_id, require_owner_or_admin=True)
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Agent name is required")
        safe_spaces = self._validate_org_knowledge_spaces(ctx, knowledge_space_ids, project_id=group.project_id)
        safe_conns = self._validate_org_connectors(ctx, connector_ids, project_id=group.project_id)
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
        audit(
            self._audits, ctx, "group.agent.add", "group_agent", agent.agent_id,
            metadata={"group_id": group_id, "name": agent.name},
        )
        return agent

    def apply_team_preset(self, ctx: TenantContext, group_id: str, team_id: str) -> list[GroupAgentRecord]:
        """Batch-add persistent Agent members from a built-in OR user custom team.

        Deduplicates existing members by name and preserves any existing default responder.
        Only assigns the team's default role as responder when the group has no default yet.
        """
        group, _ = self.require_group_member(ctx, group_id, require_owner_or_admin=True)
        team = DEFAULT_GROUP_TEAMS_BY_ID.get(team_id)
        role_entries: list[dict[str, Any]] = []
        default_role_id = ""
        if team is not None:
            for rid in team.role_ids:
                preset = DEFAULT_GROUP_ROLES_BY_ID[rid]
                role_entries.append(
                    {
                        "role_id": preset.role_id,
                        "name": preset.name,
                        "role_description": preset.role_description,
                        "model_id": "default",
                    }
                )
            default_role_id = team.default_role_id
        else:
            custom_team = self._repo.get_custom_team(ctx, team_id) if hasattr(self._repo, "get_custom_team") else None
            if custom_team is None:
                raise ResourceNotFoundError(f"Unknown team preset '{team_id}'")
            custom_by_id = {r.role_id: r for r in self._repo.list_custom_roles(ctx)}
            role_entries = self._hydrate_team_members(custom_team.member_roles, custom_by_id)
            default_role_id = custom_team.default_role_id or (role_entries[0]["role_id"] if role_entries else "")

        existing = self._repo.list_agents(ctx, group_id)
        existing_by_name = {a.name.strip().casefold(): a for a in existing}
        has_existing_default = bool(group.default_agent_id) or any(a.is_default for a in existing)
        chosen_default: GroupAgentRecord | None = None

        for entry in role_entries:
            role_name = str(entry["name"]).strip()
            if not role_name:
                continue
            want_default = (not has_existing_default) and (entry["role_id"] == default_role_id)
            found = existing_by_name.get(role_name.casefold())
            if found is not None:
                if want_default:
                    chosen_default = self.update_agent(ctx, group_id, found.agent_id, is_default=True, enabled=True)
                continue
            created = self.add_agent(
                ctx,
                group_id,
                name=role_name,
                role_description=str(entry.get("role_description") or ""),
                model_id=str(entry.get("model_id") or "default"),
                is_default=want_default,
            )
            existing_by_name[role_name.casefold()] = created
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
        group, _ = self.require_group_member(ctx, group_id, require_owner_or_admin=True)
        existing = self._repo.get_agent(ctx, agent_id)
        if existing is None or existing.group_id != group_id:
            raise ResourceNotFoundError(f"Agent '{agent_id}' not found in group '{group_id}'")
        if "knowledge_space_ids" in kwargs and kwargs["knowledge_space_ids"] is not None:
            kwargs["knowledge_space_ids"] = self._validate_org_knowledge_spaces(
                ctx, kwargs["knowledge_space_ids"], project_id=group.project_id
            )
        if "connector_ids" in kwargs and kwargs["connector_ids"] is not None:
            kwargs["connector_ids"] = self._validate_org_connectors(
                ctx, kwargs["connector_ids"], project_id=group.project_id
            )
        updated = self._repo.update_agent(ctx, agent_id, **kwargs)
        if updated.is_default:
            self._repo.clear_default_agents(ctx, group_id, except_agent_id=updated.agent_id)
            self._repo.update_group(ctx, group_id, default_agent_id=updated.agent_id)
        elif kwargs.get("is_default") is False and group.default_agent_id == updated.agent_id:
            self._repo.update_group(ctx, group_id, clear_default_agent=True)
        return updated

    def remove_agent(self, ctx: TenantContext, group_id: str, agent_id: str) -> bool:
        group, _ = self.require_group_member(ctx, group_id, require_owner_or_admin=True)
        existing = self._repo.get_agent(ctx, agent_id)
        if existing is None or existing.group_id != group_id:
            return False
        deleted = self._repo.delete_agent(ctx, agent_id)
        if deleted and group.default_agent_id == agent_id:
            self._repo.update_group(ctx, group_id, clear_default_agent=True)
        return deleted

    # ------------------------------------------------------------------
    # Group messages, reactions and coordinator routing
    # ------------------------------------------------------------------

    def list_messages(self, ctx: TenantContext, group_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
        group, _ = self.require_group_member(ctx, group_id)
        return self._messages.list(ctx, group, limit)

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
        group, member = self.require_group_member(ctx, group_id)
        return self._messages.react(ctx, group, member, node_id, emoji, action)

    def list_tasks(self, ctx: TenantContext, group_id: str, *, limit: int = 30) -> list[GroupTaskRecord]:
        self.require_group_member(ctx, group_id)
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
        group, _ = self.require_group_member(ctx, group_id)
        tasks, has_more = self._repo.list_tasks_page(ctx, group_id, limit=limit, offset=offset)
        active_statuses = {"QUEUED", "RUNNING", "WAITING_APPROVAL", "WAITING_INPUT"}
        run_ids = [task.run_id for task in tasks if task.run_id]
        traces = self._agent_runs.group_run_summaries(
            ctx, run_ids, expected_conversation_id=group.conversation_id
        ) if run_ids else {}
        enriched: list[dict[str, Any]] = []
        for t in tasks:
            steps, latest_summary = self._extract_level1_steps(
                traces.get(t.run_id, ()), is_active=t.status in active_statuses
            )
            has_trace = bool(steps)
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
                    "managed_conversation_id": t.managed_conversation_id,
                    "managed_branch_id": t.managed_branch_id,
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
        group, _ = self.require_group_member(ctx, group_id)
        task = self._repo.get_task(ctx, task_id)
        if (task is None or task.group_id != group_id or task.payload.get("kind") not in {"coordinator", "execution"}
                or task.payload.get("kind") == "execution" and task.initiator_principal_id != ctx.principal_id):
            audit(self._audits, ctx, "execution.trace", "group_task", task_id, outcome=AuditOutcome.DENY)
            raise ResourceNotFoundError(f"Group task '{task_id}' not found")
        active_statuses = {"RUNNING", "WAITING_APPROVAL", "WAITING_INPUT"}
        is_active = task.status in active_statuses
        steps: list[dict[str, Any]] = []
        latest_summary: str | None = None
        if task.run_id:
            events = self._agent_runs.group_run_summaries(
                ctx, [task.run_id], expected_conversation_id=group.conversation_id
            )
            steps, latest_summary = self._extract_level1_steps(events.get(task.run_id, ()), is_active=is_active)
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
        """Stop this initiator's plan. A bound session owns its own terminal transition."""
        self.require_group_member(ctx, group_id)
        affected = self._repo.cancel_active_tasks(ctx, group_id)
        conflict = None
        for task in affected:
            if task.payload.get("kind") == "coordinator":
                self._notify_task(task)
            elif task.run_id:
                try:
                    conv, _ = self._agent_runs.get_conversation(ctx, task.managed_conversation_id)
                    if conv.manager_group_id != group_id or conv.owner_principal_id != ctx.principal_id:
                        raise AuthorizationError("Invalid session owner")
                    run = self._agent_runs.get_run(ctx, task.run_id)
                    if run.completed_at:
                        self.executions.on_run(ctx, run.run_id)
                        continue
                    self._agent_runs.submit_command(
                        ctx, run_id=task.run_id, command_type=RunCommandType.CANCEL,
                        expected_version=conv.control_version,
                        idempotency_key=reference_id("stop", task.task_id, task.run_id, str(conv.control_version)),
                    )
                except (RunConflictError, AuthorizationError, ResourceNotFoundError) as exc:
                    # A concurrent handover in one session must not prevent stopping the other sessions.
                    conflict = exc
        if affected:
            self._notify_activity_changed(ctx)
        if conflict:
            raise conflict
        return affected

    def _notify_task(self, task: GroupTaskRecord) -> None:
        self._publish_group_event(task.tenant_id, task.group_id, "task_updated", {
            "task_id": task.task_id, "status": task.status, "owner_agent_id": task.owner_agent_id, "run_id": task.run_id,
        })

    def post_message(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        content: str,
        reply_to_node_id: str | None = None,
        attachment_ids: Sequence[str] = (),
        trigger_agents: bool = True,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Post a human message into the group's shared Conversation, then dispatch controlled Agent routing."""
        group, member = self.require_group_member(ctx, group_id)
        if group.archived:
            raise RunConflictError("Group is archived")
        clean_text = content.strip()
        if not clean_text and not attachment_ids:
            raise ValueError("Message content or attachments required")

        key = (idempotency_key or "").strip()
        node_id = (reference_id("msg", ctx.tenant_id, group_id, ctx.principal_id, key)
                   if key else f"msg_{uuid.uuid4().hex[:20]}")
        replay = self._repo.get_user_post(ctx, group_id, node_id) if key else None
        if not replay:
            routing = resolve_group_routing(
                clean_text, self._repo.list_agents(ctx, group_id), self._repo.list_members(ctx, group_id),
                default_agent_id=group.default_agent_id,
            )
            selected = routing.target_agents[:min(6, group.max_collab_rounds)] if trigger_agents else []
            queued = self._coordinator_task(
                ctx, group=group, agent=selected[0], trigger_message_id=node_id, prompt=clean_text,
                quoted_node_id=reply_to_node_id, turn_agent_ids=[a.agent_id for a in selected],
            ) if selected else None
            user_node, user_meta, task = self._messages.append(
                ctx, group, member, clean_text, attachment_ids=attachment_ids,
                reply_to=reply_to_node_id, node_id=node_id, queued_task=queued,
            )
            if user_node is None:
                # A concurrent request committed while we waited for the shared branch lock.
                replay = self._repo.get_user_post(ctx, group_id, node_id)
                if not replay:
                    raise RunConflictError("Message unavailable")
            else:
                if task:
                    self._dispatch_coordinator(ctx, task)
                self._notify_activity_changed(ctx)
        if replay:
            user_node, user_meta, task = replay
            if (
                user_node.content != clean_text or user_meta.reply_to_node_id != reply_to_node_id
                or [a.file_id for a in user_node.attachments] != list(attachment_ids)
                or (task is not None and not trigger_agents)
            ):
                raise RunConflictError("Message key already used with different inputs")
        triggered_tasks = [{
            "task_id": task.task_id, "owner_agent_id": task.owner_agent_id, "status": task.status,
            "round_count": task.round_count, "delegation_depth": task.delegation_depth,
            "run_id": task.run_id, "error_message": task.error_message,
        }] if task else []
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
                "schema_version": 1, "blocks": [],
            },
            "routing_mode": "idempotent_replay" if replay else routing.mode,
            "triggered_agent_ids": task.payload["turn_agent_ids"] if task else [],
            "tasks": triggered_tasks,
        }

    def _coordinator_task(
        self,
        ctx: TenantContext,
        *,
        group: GroupRecord,
        agent: GroupAgentRecord,
        trigger_message_id: str,
        prompt: str,
        quoted_node_id: str | None,
        turn_agent_ids: Sequence[str],
    ) -> GroupTaskRecord:
        if self._quota_check is not None:
            self._quota_check(ctx, "group_concurrency")
        return GroupTaskRecord.coordinator(
            tenant_id=ctx.tenant_id, group_id=group.group_id, principal_id=ctx.principal_id,
            source=trigger_message_id, agent_id=agent.agent_id, prompt=prompt, quoted_node_id=quoted_node_id,
            order=turn_agent_ids, max_rounds=group.max_collab_rounds, max_depth=group.max_delegation_depth,
        )

    def _dispatch_coordinator(self, ctx: TenantContext, task: GroupTaskRecord) -> None:
        self._notify_task(task)
        if self._dispatch_group is not None and task.status == "QUEUED":
            try:
                self._dispatch_group(
                    {
                        "tenant": ctx.tenant_id,
                        "principal": ctx.principal_id,
                        "group_id": task.group_id,
                        "task_id": task.task_id,
                        "fencing_token": str(task.fencing_token),
                    }
                )
            except Exception as exc:  # noqa: BLE001 - Reconciler will retry orphaned QUEUED tasks
                logger.warning("group.async_dispatch_failed", task_id=task.task_id, error=type(exc).__name__)

    def execute_queued_task(
        self,
        ctx: TenantContext,
        group_id: str,
        task_id: str,
        *,
        fencing_token: int | None = None,
    ) -> GroupTaskRecord | None:
        """Claim only a human-triggered coordinator turn. Session workers own execution tasks."""
        group, _ = self.require_group_member(ctx, group_id)
        queued = self._repo.get_task(ctx, task_id)
        if (
            queued is None or queued.group_id != group_id or queued.tenant_id != ctx.tenant_id
            or queued.initiator_principal_id != ctx.principal_id or queued.status != "QUEUED"
            or not queued.is_coordinator()
        ):
            return None
        claimed = self._repo.claim_queued_task(ctx, task_id, expected_fencing_token=fencing_token)
        if claimed is None:
            return None
        self._notify_task(claimed)
        enabled = {
            a.agent_id: a for a in self._repo.list_agents(ctx, group_id)
            if a.enabled and a.group_id == group_id and a.tenant_id == ctx.tenant_id
        }
        order = [enabled[aid] for aid in claimed.payload["turn_agent_ids"] if aid in enabled]
        agent = enabled.get(claimed.owner_agent_id)
        if group.archived or agent is None or agent not in order:
            cancelled = self._repo.update_task(ctx, task_id, status="CANCELLED", if_not_cancelled=True)
            self._notify_task(cancelled)
            return cancelled

        index = order.index(agent)
        finished = self._run_claimed_task(
            ctx, group=group, agent=agent, task=claimed,
            peers=[a for a in enabled.values() if a != agent],
            turn_order_names=[a.name for a in order], turn_index=index + 1,
        )
        if finished.queued_successor:
            self._dispatch_coordinator(ctx, finished.queued_successor)
        return finished

    def fail_queued_task(self, ctx: TenantContext, group_id: str, task_id: str, error_message: str) -> None:
        try:
            self.require_group_member(ctx, group_id)
            task = self._repo.get_task(ctx, task_id)
            if (not task or task.group_id != group_id or task.initiator_principal_id != ctx.principal_id
                    or not task.is_coordinator()):
                return
            failed = self._repo.update_task(
                ctx, task_id, status="FAILED", error_message="执行失败", if_not_cancelled=True,
            )
            self._notify_task(failed)
        except Exception as exc:  # noqa: BLE001
            logger.warning("group.fail_queued_task_error", task_id=task_id, error_type=type(exc).__name__)

    # ------------------------------------------------------------------
    # Role-Managed Sessions (reuses Conversation / Branch / Run / Temporal)
    # ------------------------------------------------------------------

    def notify_managed_session_updated(self, ctx: TenantContext, conv: Any, *, run_id: str | None = None) -> None:
        if not getattr(conv, "manager_group_id", None):
            return
        self._publish_group_event(
            ctx.tenant_id,
            conv.manager_group_id,
            "managed_session_updated",
            {"project_id": conv.project_id},
        )
        self._notify_activity_changed(ctx)

    def _serialize_managed_session(
        self,
        ctx: TenantContext,
        conv: Any,
        *,
        group: GroupRecord,
        agents_by_id: dict[str, GroupAgentRecord],
        head: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        agent = agents_by_id.get(conv.manager_agent_id or "")
        if head is None:
            head = self.sessions.position(ctx, conv.conversation_id)
        return {
            "conversation_id": conv.conversation_id,
            "branch_id": conv.default_branch_id,
            "project_id": conv.project_id,
            "title": conv.title,
            "manager_kind": conv.manager_kind,
            "manager_group_id": conv.manager_group_id,
            "group_name": group.name,
            "manager_agent_id": conv.manager_agent_id,
            "agent_name": agent.name if agent else "已移除角色",
            "agent_avatar": agent.avatar if agent else "bot",
            "control_owner": conv.control_owner,
            "control_principal_id": conv.control_principal_id,
            "control_version": conv.control_version,
            "trigger_source": conv.trigger_source,
            **head,
            "last_summary": conv.last_summary,
            "coordinator_agent_id": conv.execution_policy.get("coordinator_agent_id"),
            "model_id": conv.model_id,
            "has_messages": bool(getattr(conv, "has_messages", False)),
            "created_at": conv.created_at.isoformat(),
            "updated_at": conv.updated_at.isoformat(),
        }

    def create_managed_session(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        agent_id: str,
        title: str,
        initial_instruction: str = "",
        trigger_source: str = "user",
        model_id: str | None = None,
        max_runs: int = 12,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        group, _member = self.require_group_member(ctx, group_id)
        if group.archived:
            raise RunConflictError("Group is archived")
        agent = self._repo.get_agent(ctx, agent_id)
        if agent is None or agent.group_id != group_id or not agent.enabled:
            raise ResourceNotFoundError(f"Enabled agent '{agent_id}' not found in group '{group_id}'")
        clean_title = title.strip()[:120]
        if not clean_title:
            raise ValueError("Managed session title is required")
        clean_idem = (idempotency_key or "").strip() or None
        policy = {
            **self.authority.snapshot(ctx, group, agent),
            "max_runs": max(1, min(50, int(max_runs))),
            "initiator_principal_id": ctx.principal_id, "coordinator_agent_id": agent.agent_id,
        }
        if clean_idem:
            policy["creation_key"] = reference_id("create", ctx.tenant_id, ctx.principal_id, group_id, agent_id, clean_idem)
            policy["request_key"] = reference_id(
                "args", clean_title, initial_instruction.strip(), model_id or agent.model_id, str(policy["max_runs"]),
            )
        conv, branch = self._agent_runs.create_managed_conversation(
            ctx,
            group_id=group.group_id,
            agent_id=agent.agent_id,
            workspace_id=group.workspace_id,
            project_id=group.project_id,
            title=clean_title,
            model_id=model_id or agent.model_id or "default",
            trigger_source=trigger_source,
            execution_policy=policy,
        )
        run = None
        if initial_instruction and initial_instruction.strip():
            run = self._agent_runs.start_run(
                ctx, branch_id=branch.branch_id, prompt=initial_instruction.strip(), model_id=conv.model_id,
                idempotency_key=f"init:{clean_idem}" if clean_idem else None, as_agent=True,
                expected_version=conv.control_version,
            )
            conv = self._agent_runs._conversations.get_conversation(ctx, conv.conversation_id) or conv
        self.notify_managed_session_updated(ctx, conv, run_id=run.run_id if run else None)
        dto = self._serialize_managed_session(ctx, conv, group=group, agents_by_id={agent.agent_id: agent})
        if run is not None:
            dto["run_id"] = run.run_id
        return dto

    def list_managed_sessions(
        self,
        ctx: TenantContext,
        group_id: str,
        *,
        agent_id: str | None = None,
        limit: int = 50,
        coordinator_agent_id: str | None = None,
    ) -> list[dict[str, Any]]:
        group, _member = self.require_group_member(ctx, group_id)
        agents = self._repo.list_agents(ctx, group_id)
        agents_by_id = {a.agent_id: a for a in agents}
        sessions = self._agent_runs._conversations.list_managed_sessions(
            ctx, group_id, agent_id=agent_id, limit=limit,
        )
        heads = self.execution_store.session_heads(ctx, [c.conversation_id for c in sessions])
        return [
            self._serialize_managed_session(ctx, c, group=group, agents_by_id=agents_by_id, head=heads[c.conversation_id])
            for c in sessions if not coordinator_agent_id or (
                c.owner_principal_id == ctx.principal_id
                and c.execution_policy.get("coordinator_agent_id") == coordinator_agent_id
            )
        ]

    def inspect_managed_session(
        self,
        ctx: TenantContext,
        group_id: str,
        conversation_id: str,
        *,
        expected_agent_id: str | None = None,
        include_messages: bool = True,
    ) -> dict[str, Any]:
        group, _member = self.require_group_member(ctx, group_id)
        conv, _branches = self._agent_runs.get_conversation(ctx, conversation_id)
        if conv.manager_kind != "group_agent" or conv.manager_group_id != group_id:
            raise ResourceNotFoundError(f"Managed session '{conversation_id}' not found in group '{group_id}'")
        if expected_agent_id and (
            conv.execution_policy.get("coordinator_agent_id") != expected_agent_id
            or conv.owner_principal_id != ctx.principal_id
        ):
            raise AuthorizationError("Cannot inspect a session managed by another role")
        agents = {a.agent_id: a for a in self._repo.list_agents(ctx, group_id)}
        dto = self._serialize_managed_session(ctx, conv, group=group, agents_by_id=agents)
        if not include_messages:
            return dto
        messages = self._agent_runs.list_messages(ctx, conv.default_branch_id)
        dto["recent_messages"] = [
            {"node_id": m.node_id, "role": m.role, "content": m.content[:800], "created_at": m.created_at.isoformat()}
            for m in messages[-8:]
        ]
        return dto

    def instruct_managed_session(
        self,
        ctx: TenantContext,
        group_id: str,
        conversation_id: str,
        *,
        instruction: str,
        expected_run_id: str | None,
        expected_agent_id: str | None = None,
        mode: str = "auto",
        expected_output: ExpectedOutput = "resource",
        draft_only: bool = False,
        idempotency_key: str | None = None,
        as_agent: bool = True,
        expected_version: int | None = None,
        parent_task_id: str | None = None,
    ) -> dict[str, Any]:
        conv, latest, head = self.sessions.authorize(
            ctx, group_id, conversation_id, as_agent=as_agent, expected_agent_id=expected_agent_id,
            expected_version=expected_version, parent_task_id=parent_task_id, expected_run_id=expected_run_id,
        )
        clean_inst = instruction.strip()
        if not clean_inst:
            raise ValueError("Instruction cannot be empty")
        if head["execution_status"] == "QUEUED":
            raise RunConflictError("Cannot skip a queued assignment")
        if latest is not None and latest.status is PlatformRunStatus.RUNNING and mode in {"auto", "steer", "follow_up"}:
            cmd_type = RunCommandType.FOLLOW_UP if mode == "follow_up" else RunCommandType.STEER
            cmd = self._agent_runs.submit_command(
                ctx,
                run_id=latest.run_id,
                command_type=cmd_type,
                idempotency_key=idempotency_key or reference_id("inst", parent_task_id, latest.run_id, mode, clean_inst),
                payload={"text": clean_inst, **({"draft_only": True} if draft_only else {})},
                as_agent=as_agent, expected_version=expected_version,
            )
            return {
                "conversation_id": conv.conversation_id,
                "run_id": latest.run_id,
                "action": cmd_type.value,
                "command_id": cmd.command_id,
                "status": latest.status.value,
            }
        if latest is not None and latest.status not in {
            PlatformRunStatus.COMPLETED,
            PlatformRunStatus.FAILED,
            PlatformRunStatus.CANCELLED,
        }:
            raise RunConflictError(f"托管会话当前处于 {latest.status.value} 状态，暂无法发起新轮次")
        if latest and head["execution_status"] == "RUNNING":
            self.executions.on_run(ctx, latest.run_id)
            if self.sessions.position(ctx, conversation_id)["execution_status"] == "RUNNING":
                raise RunConflictError("关联任务尚未结束")
        if as_agent:
            return self.dispatch_execution(
                ctx, group_id, parent_task_id=parent_task_id, coordinator_agent_id=expected_agent_id,
                executor_agent_id=conv.manager_agent_id, conversation_id=conv.conversation_id, title=conv.title,
                initial_instruction=clean_inst, expected_version=expected_version, idempotency_key=idempotency_key,
                expected_output=expected_output, expected_run_id=expected_run_id, draft_only=draft_only,
            )
        run = self._agent_runs.start_run(
            ctx,
            branch_id=conv.default_branch_id,
            prompt=clean_inst,
            idempotency_key=idempotency_key,
            as_agent=as_agent, expected_version=expected_version,
        )
        return {
            "conversation_id": conv.conversation_id,
            "run_id": run.run_id,
            "action": "started",
            "status": run.status.value,
        }

    def control_managed_session(
        self,
        ctx: TenantContext,
        group_id: str,
        conversation_id: str,
        *,
        action: str,
        idempotency_key: str | None = None,
        expected_run_id: str | None,
        expected_task_id: str | None = None,
        expected_agent_id: str | None = None,
        as_agent: bool = True,
        expected_version: int | None = None,
        parent_task_id: str | None = None,
    ) -> dict[str, Any]:
        conv, latest, head = self.sessions.authorize(
            ctx, group_id, conversation_id, as_agent=as_agent, expected_agent_id=expected_agent_id,
            expected_version=expected_version, parent_task_id=parent_task_id, expected_run_id=expected_run_id,
            cancel_task_id=expected_task_id if action.strip().lower() == "cancel" else None,
        )
        if ((latest is None and not expected_task_id)
                or (expected_task_id is not None and expected_task_id != head["task_id"])):
            audit(self._audits, ctx, "execution.control", "conversation", conversation_id, outcome=AuditOutcome.DENY)
            raise RunConflictError("Session assignment changed")
        act = action.strip().lower()
        mapping = {
            "pause": RunCommandType.PAUSE,
            "resume": RunCommandType.CONTINUE,
            "cancel": RunCommandType.CANCEL,
        }
        if act not in mapping:
            raise ValueError("action must be one of pause, resume, cancel")
        key = idempotency_key or reference_id("control", parent_task_id, conversation_id, expected_version, act)
        if latest is None:
            if act != "cancel":
                raise RunConflictError("No active run")
            self.sessions.cancel_queued(ctx, conv, head, key)
            return {"conversation_id": conversation_id, "run_id": None, "action": act, "status": "CANCELLED"}
        if act == "cancel" and latest.status == PlatformRunStatus.COMPLETED:
            return self.sessions.cancel_external(ctx, conv, latest, key)
        cmd = self._agent_runs.submit_command(
            ctx,
            run_id=latest.run_id,
            command_type=mapping[act],
            idempotency_key=key,
            as_agent=as_agent, expected_version=expected_version,
        )
        return {
            "conversation_id": conv.conversation_id,
            "run_id": latest.run_id,
            "action": act,
            "command_id": cmd.command_id,
            "status": cmd.status,
        }

    def _run_claimed_task(
        self,
        ctx: TenantContext,
        *,
        group: GroupRecord,
        agent: GroupAgentRecord,
        task: GroupTaskRecord,
        peers: Sequence[GroupAgentRecord],
        turn_order_names: Sequence[str],
        turn_index: int,
    ) -> GroupTaskRecord:
        try:
            prompt = task.payload["prompt"]
            quoted_node_id = task.payload["quoted_node_id"]
            # Build strictly group-scoped conversation history (ONLY messages visible inside this group!)
            recent_msgs = self._messages.shared_history(ctx, group, limit=40)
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
            live_spaces, live_connectors = self.resolve_group_agent_resources(ctx, group, agent)
            roster_section = ""
            if peers:
                peer_desc = "；".join(
                    f"@{a.name}（{a.role_description[:48]}）" if a.role_description else f"@{a.name}"
                    for a in peers[:6]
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
                        f"前序成员（{'、'.join(prev_names)}）如已发言，请承接其结论，不要重复已完成的工作。"
                    )
                if next_names:
                    parts.append(
                        f"后续还有 {'、'.join(next_names)} 接力，请严格聚焦你自己的职责范围，不要越界替后续成员作答，避免重复派发相同任务。"
                    )
                turn_section = "协作分工要求：" + "".join(parts) + "\n"

            role_section = f"角色职责：{agent.role_description}\n" if agent.role_description else ""
            system_persona = (
                f"{COMMON_GROUP_COLLAB_PRINCIPLE}\n\n"
                f"当前所在群组：「{group.name}」\n"
                f"你的成员名称：「{agent.name}」\n"
                f"{role_section}"
                f"{roster_section}"
                f"{turn_section}"
                "异步协作定位：\n"
                "- 你的定位是群组内的异步统筹与调度，只负责快速查询定位与派发/跟进异步 Agent 任务，不直接在群聊回合中阻塞执行重操作。\n"
                "- 当成员询问工作流异常、待人工审批、连接器授权状态或现有任务进展时，优先调用 query_attention_inbox、discover_workflows、list_workflow_runs、get_workflow_run、list_managed_sessions、inspect_managed_session、query_group_resources 快速定位并简洁回复。\n"
                "- 当需要实际执行任务（如代码编写、文件处理、深度调研、外部采集或连接器调用、工作流搭建/修改、多步分析）时，立即调用 create_managed_session 创建独立异步任务会话在后台执行；若已有相关会话则用 instruct_managed_session 或 control_managed_session 调整跟进。\n"
                "- 普通交流直接回复。用 discover_platform_capabilities、list_group_agents 定位能力和执行角色。\n"
                "- 需要本人操作时，用 discover_platform_capabilities 按具体操作名称或能力 ID 查找人工入口，不替用户确认。\n"
                "- 独立任务可并行，后续任务以 depends_on_task_ids 引用本轮已派发的任务。指定 expected_output 需要的产物类型，纯分析用 analysis。追加要求优先复用原会话。\n"
                "- 若只要求工作流草稿，派发或追加指令时传 draft_only=true。不得自行放宽用户约束。\n"
                "- 派发完成即结束本轮，平台会发送受理、状态与最终汇报。不要输出资源标识、链接或私有结果。\n"
                "无需发言时请直接输出 [NO_REPLY]。\n"
                "隐私约束：仅依据本群组对话、同工作空间工作流及群组明确授权的组织共享资料作答，"
                "绝不可推测、编造或引用任何成员的个人长期记忆、个人私有文件或个人凭证。"
            )
            full_prompt = (
                "以下是本群组最近的对话上下文：\n"
                + ("\n".join(transcript_lines) if transcript_lines else "（暂无历史消息）")
                + quoted_block
                + f"\n\n当前需要你响应的任务：\n{prompt}"
            )

            def _on_run_created(bound_run_id: str) -> None:
                bound = self._repo.update_task(ctx, task.task_id, run_id=bound_run_id, if_not_cancelled=True)
                self._notify_task(bound)

            output, run_id, receipts, status, error = self._turn(
                ctx, group=group, agent=agent, agent_instructions=system_persona, prompt=full_prompt,
                authorized_knowledge_space_ids=live_spaces, authorized_connector_ids=live_connectors,
                group_service=self, parent_task_id=task.task_id,
                initiator_principal_id=task.initiator_principal_id,
                on_run_created=_on_run_created,
                active=lambda: self._repo.task_active(ctx, task.task_id),
            )
            text = coordinator_summary(receipts) if receipts else output.strip()
            if self.executions and self.execution_store.children(ctx, group.group_id, task.task_id):
                _, _, done = self.executions.acknowledge(
                    ctx, group, agent, task, run_id=run_id, reply_to=task.trigger_message_id,
                )
            elif status != "COMPLETED" or text in {"", "[NO_REPLY]"}:
                done = self._repo.update_task(
                    ctx, task.task_id, status=status, run_id=run_id, if_not_cancelled=True,
                    error_message=(error or "执行失败") if status == "FAILED" else None,
                )
            else:
                _, _, done = self._messages.append(
                    ctx, group, agent, text, reply_to=task.trigger_message_id, run_id=run_id, task_id=task.task_id,
                    blocks=self.blocks.locators(ctx, group, task, receipts) if receipts else (),
                )
            assert done is not None
            self._notify_task(done)
            return done
        except Exception as exc:  # noqa: BLE001 - finalize the task even on provider failures
            raw_err = str(exc).strip()
            friendly_err = (
                "当前空间尚未配置可用模型，请先在设置或组织治理中配置模型。"
                if "Model is not configured" in raw_err
                else "执行失败"
            )
            failed = self._repo.update_task(
                ctx, task.task_id, status="FAILED", error_message=friendly_err, if_not_cancelled=True,
            )
            self._notify_task(failed)
            logger.warning("group.agent_turn_failed", group_id=group.group_id, agent_id=agent.agent_id, error_type=type(exc).__name__)
            return failed
