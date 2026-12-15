"""Unified ResourceScope, fine-grained ResourceAction, SecurityPolicy, and ExecutionAuthContext contracts.

Architectural invariants:
1. Organization, Personal, and Project share a unified ResourceScope protocol — NEVER an inheritance tree.
2. Resource Ownership, Resource Reference (ResourceLink), Resource Authorization (ResourceAction),
   and Resource Execution (ExecutionAuthContext) are strictly separated concerns.
3. Server-side code MUST resolve ResourceScope from trusted records and fail closed if missing;
   never silently fall back to `personal` or widen scope.
4. Downstream / nested executions strictly attenuate (narrow) parent effective authorization;
   a child run, subagent, group task, or workflow node can NEVER exceed its parent's effective capabilities.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Protocol

from packages.platform_core.domain.tenancy import TenantContext


class ScopeType(StrEnum):
    """Unified three-layer resource scope abstraction."""

    ORGANIZATION = "organization"
    PERSONAL = "personal"
    PROJECT = "project"


class ResourceType(StrEnum):
    """Canonical resource types governed by ResourceScope and ResourceLink."""

    KNOWLEDGE_SPACE = "knowledge_space"
    SKILL = "skill"
    CONNECTOR = "connector"
    CREDENTIAL = "credential"
    MODEL_CONFIG = "model_config"
    GROUP = "group"
    WORKFLOW = "workflow"
    CONVERSATION = "conversation"


class ResourceAction(StrEnum):
    """Fine-grained operation permissions orthogonal to fixed built-in RBAC roles."""

    DISCOVER = "discover"
    READ = "read"
    USE = "use"
    EDIT = "edit"
    MANAGE = "manage"
    SHARE = "share"
    REVEAL = "reveal"


class OrgPermission(StrEnum):
    """Organization-level RBAC permissions (TenantRole: org_owner > org_admin > member)."""

    TRANSFER_OWNERSHIP = "org.transfer_ownership"
    DELETE_ORG = "org.delete"
    MANAGE_MEMBERS = "org.manage_members"
    MANAGE_ADMINS = "org.manage_admins"
    MANAGE_PUBLIC_KNOWLEDGE = "org.manage_public_knowledge"
    MANAGE_PUBLIC_SKILLS = "org.manage_public_skills"
    MANAGE_PUBLIC_CONNECTORS = "org.manage_public_connectors"
    MANAGE_ORG_POLICIES = "org.manage_policies"
    USE_AUTHORIZED_RESOURCES = "org.use_authorized_resources"
    CREATE_PROJECT = "org.create_project"
    GOVERN_PROJECTS = "org.govern_projects"


class ProjectPermission(StrEnum):
    """Project-level RBAC permissions (ProjectRole: project_owner > project_admin > editor > viewer)."""

    TRANSFER_OWNERSHIP = "project.transfer_ownership"
    DELETE_PROJECT = "project.delete"
    MANAGE_MEMBERS = "project.manage_members"
    MANAGE_RESOURCES = "project.manage_resources"
    MANAGE_CONNECTORS = "project.manage_connectors"
    MANAGE_CREDENTIALS = "project.manage_credentials"
    MANAGE_POLICIES = "project.manage_policies"
    EDIT_WORKFLOWS = "project.edit_workflows"
    CREATE_COLLAB = "project.create_collab"
    EXECUTE_TASKS = "project.execute_tasks"
    VIEW_RESOURCES = "project.view_resources"


class ExecutionSource(StrEnum):
    """Origin of an execution request for runtime authorization & audit."""

    API = "api"
    CHAT = "chat"
    GROUP = "group"
    WORKFLOW = "workflow"
    SCHEDULE = "schedule"
    SUBAGENT = "subagent"


@dataclass(frozen=True)
class ResourceScope:
    """Trusted ownership scope of a resource entity (fail-closed validation)."""

    scope_type: ScopeType
    tenant_id: str
    owner_principal_id: str | None = None
    project_id: str | None = None

    def __post_init__(self) -> None:
        if not self.tenant_id or not self.tenant_id.strip():
            raise ValueError("ResourceScope requires non-empty tenant_id")
        if self.scope_type is ScopeType.PERSONAL:
            if not self.owner_principal_id or not self.owner_principal_id.strip():
                raise ValueError("Personal ResourceScope requires non-empty owner_principal_id")
        elif self.scope_type is ScopeType.PROJECT and (not self.project_id or not self.project_id.strip()):
            raise ValueError("Project ResourceScope requires non-empty project_id")

    @classmethod
    def organization(cls, tenant_id: str, *, owner_principal_id: str | None = None) -> ResourceScope:
        return cls(
            scope_type=ScopeType.ORGANIZATION,
            tenant_id=tenant_id,
            owner_principal_id=owner_principal_id,
        )

    @classmethod
    def personal(cls, tenant_id: str, owner_principal_id: str) -> ResourceScope:
        return cls(
            scope_type=ScopeType.PERSONAL,
            tenant_id=tenant_id,
            owner_principal_id=owner_principal_id,
        )

    @classmethod
    def project(
        cls,
        tenant_id: str,
        project_id: str,
        *,
        owner_principal_id: str | None = None,
    ) -> ResourceScope:
        return cls(
            scope_type=ScopeType.PROJECT,
            tenant_id=tenant_id,
            owner_principal_id=owner_principal_id,
            project_id=project_id,
        )

    @classmethod
    def from_record(
        cls,
        *,
        scope_value: str | None,
        tenant_id: str | None,
        owner_principal_id: str | None = None,
        project_id: str | None = None,
    ) -> ResourceScope:
        """Strictly parse a ResourceScope from a trusted DB record; never silently falls back."""
        if not tenant_id or not str(tenant_id).strip():
            raise ValueError("Missing tenant_id in resource record; refusing scope fallback")
        raw = (scope_value or "").strip().lower()
        if raw in {"tenant", "organization", "org"}:
            return cls.organization(str(tenant_id).strip(), owner_principal_id=owner_principal_id)
        if raw == "project":
            if not project_id or not str(project_id).strip():
                raise ValueError("Project-scoped resource record missing project_id")
            return cls.project(
                str(tenant_id).strip(),
                str(project_id).strip(),
                owner_principal_id=owner_principal_id,
            )
        if raw == "personal":
            if not owner_principal_id or not str(owner_principal_id).strip():
                raise ValueError("Personal-scoped resource record missing owner_principal_id")
            return cls.personal(str(tenant_id).strip(), str(owner_principal_id).strip())
        raise ValueError(f"Unrecognized or missing resource scope '{scope_value}'; fail-closed")


@dataclass(frozen=True)
class LinkSource:
    scope: ResourceScope
    browser_session: bool = False


@dataclass(frozen=True)
class ResourceLink:
    """Explicit same-tenant reference linking a resource to a target project.

    Linking a resource to a project does NOT automatically grant access:
    only actions explicitly present in `granted_actions` (and not revoked) are authorized.
    """

    link_id: str
    tenant_id: str
    resource_type: ResourceType
    resource_id: str
    target_project_id: str
    granted_actions: frozenset[ResourceAction] = field(default_factory=frozenset)
    pinned_version: str | None = None
    source_project_id: str | None = None
    created_by: str = ""
    revoked_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def is_active(self) -> bool:
        return self.revoked_at is None


@dataclass(frozen=True)
class SecurityPolicy:
    """Organization mandatory security guardrails or project-level monotonic tightening override."""

    tenant_id: str
    scope_type: ScopeType = ScopeType.ORGANIZATION
    project_id: str | None = None
    policy_id: str = ""
    allow_member_project_creation: bool = True
    allow_personal_connectors: bool = True
    allow_stdio_mcp: bool = False
    allowed_model_ids: tuple[str, ...] = ()  # empty means unrestricted at this layer
    blocked_tool_patterns: tuple[str, ...] = ()
    blocked_connector_targets: tuple[str, ...] = ("prod", "production")
    enforce_credential_reveal_ban: bool = True
    max_workflow_loop_iterations: int = 8
    updated_by: str | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @classmethod
    def default_org(cls, tenant_id: str) -> SecurityPolicy:
        return cls(tenant_id=tenant_id, scope_type=ScopeType.ORGANIZATION)


@dataclass(frozen=True)
class EffectivePolicy:
    """Resolved intersection of Organization mandatory policy + optional Project tightening override."""

    tenant_id: str
    project_id: str | None
    allow_member_project_creation: bool
    allow_personal_connectors: bool
    allow_stdio_mcp: bool
    allowed_model_ids: frozenset[str] | None  # None means unrestricted
    blocked_tool_patterns: frozenset[str]
    blocked_connector_targets: frozenset[str]
    enforce_credential_reveal_ban: bool
    max_workflow_loop_iterations: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "project_id": self.project_id,
            "allow_member_project_creation": self.allow_member_project_creation,
            "allow_personal_connectors": self.allow_personal_connectors,
            "allow_stdio_mcp": self.allow_stdio_mcp,
            "allowed_model_ids": sorted(self.allowed_model_ids) if self.allowed_model_ids is not None else [],
            "blocked_tool_patterns": sorted(self.blocked_tool_patterns),
            "blocked_connector_targets": sorted(self.blocked_connector_targets),
            "enforce_credential_reveal_ban": self.enforce_credential_reveal_ban,
            "max_workflow_loop_iterations": self.max_workflow_loop_iterations,
        }


def _norm_patterns(values: Iterable[str]) -> frozenset[str]:
    return frozenset(str(v).strip().lower() for v in values if str(v).strip())


def validate_project_policy_override(org_policy: SecurityPolicy, project_policy: SecurityPolicy) -> None:
    """Ensure a project security policy ONLY tightens (never relaxes) organization guardrails."""
    if project_policy.scope_type is not ScopeType.PROJECT or not project_policy.project_id:
        raise ValueError("Project policy override must have scope_type='project' and non-empty project_id")
    if project_policy.tenant_id != org_policy.tenant_id:
        raise ValueError("Cross-tenant policy override is prohibited")
    if not org_policy.allow_personal_connectors and project_policy.allow_personal_connectors:
        raise PermissionError("Project policy cannot relax organization ban on personal connectors")
    if not org_policy.allow_stdio_mcp and project_policy.allow_stdio_mcp:
        raise PermissionError("Project policy cannot enable stdio MCP when prohibited by organization policy")
    if org_policy.enforce_credential_reveal_ban and not project_policy.enforce_credential_reveal_ban:
        raise PermissionError("Project policy cannot disable credential REVEAL ban")
    if project_policy.max_workflow_loop_iterations > org_policy.max_workflow_loop_iterations:
        raise PermissionError(
            f"Project max_workflow_loop_iterations ({project_policy.max_workflow_loop_iterations}) "
            f"cannot exceed organization ceiling ({org_policy.max_workflow_loop_iterations})"
        )
    org_models = {m.strip() for m in org_policy.allowed_model_ids if m.strip()}
    proj_models = {m.strip() for m in project_policy.allowed_model_ids if m.strip()}
    if org_models and proj_models and not proj_models.issubset(org_models):
        disallowed = sorted(proj_models - org_models)
        raise PermissionError(
            f"Project policy cannot allow models outside organization allowlist: {', '.join(disallowed)}"
        )


def merge_policies(org_policy: SecurityPolicy, project_policy: SecurityPolicy | None = None) -> EffectivePolicy:
    """Compute mandatory intersection of org policy and optional project tightening policy."""
    org_models = frozenset(m.strip() for m in org_policy.allowed_model_ids if m.strip())
    effective_models: frozenset[str] | None = org_models if org_models else None

    if project_policy is None:
        return EffectivePolicy(
            tenant_id=org_policy.tenant_id,
            project_id=None,
            allow_member_project_creation=org_policy.allow_member_project_creation,
            allow_personal_connectors=org_policy.allow_personal_connectors,
            allow_stdio_mcp=org_policy.allow_stdio_mcp,
            allowed_model_ids=effective_models,
            blocked_tool_patterns=_norm_patterns(org_policy.blocked_tool_patterns),
            blocked_connector_targets=_norm_patterns(org_policy.blocked_connector_targets),
            enforce_credential_reveal_ban=True,
            max_workflow_loop_iterations=max(1, int(org_policy.max_workflow_loop_iterations)),
        )

    proj_models = frozenset(m.strip() for m in project_policy.allowed_model_ids if m.strip())
    if effective_models is not None and proj_models:
        effective_models = effective_models & proj_models
    elif proj_models:
        effective_models = proj_models

    return EffectivePolicy(
        tenant_id=org_policy.tenant_id,
        project_id=project_policy.project_id,
        allow_member_project_creation=org_policy.allow_member_project_creation,
        allow_personal_connectors=bool(
            org_policy.allow_personal_connectors and project_policy.allow_personal_connectors
        ),
        allow_stdio_mcp=bool(org_policy.allow_stdio_mcp and project_policy.allow_stdio_mcp),
        allowed_model_ids=effective_models,
        blocked_tool_patterns=_norm_patterns(org_policy.blocked_tool_patterns)
        | _norm_patterns(project_policy.blocked_tool_patterns),
        blocked_connector_targets=_norm_patterns(org_policy.blocked_connector_targets)
        | _norm_patterns(project_policy.blocked_connector_targets),
        enforce_credential_reveal_ban=True,
        max_workflow_loop_iterations=max(
            1,
            min(int(org_policy.max_workflow_loop_iterations), int(project_policy.max_workflow_loop_iterations)),
        ),
    )


@dataclass(frozen=True)
class EffectiveCapabilityEnvelope:
    """Monotonically attenuable runtime capability envelope for an execution or nested call."""

    tenant_id: str
    scope_type: ScopeType
    project_id: str | None = None
    allowed_actions: frozenset[ResourceAction] = field(
        default_factory=lambda: frozenset({ResourceAction.DISCOVER, ResourceAction.READ, ResourceAction.USE})
    )
    allowed_knowledge_space_ids: frozenset[str] | None = None  # None means unrestricted within scope
    allowed_skill_ids: frozenset[str] | None = None
    allowed_connector_ids: frozenset[str] | None = None
    allowed_model_ids: frozenset[str] | None = None
    blocked_tool_patterns: frozenset[str] = field(default_factory=frozenset)
    blocked_connector_targets: frozenset[str] = field(default_factory=lambda: frozenset({"prod", "production"}))
    allow_personal_memory: bool = False
    allow_credential_reveal: bool = False  # Hard invariant: ALWAYS False for runtime executions

    def __post_init__(self) -> None:
        if self.allow_credential_reveal:
            raise PermissionError("Runtime EffectiveCapabilityEnvelope MUST NEVER permit credential reveal")
        if ResourceAction.REVEAL in self.allowed_actions:
            raise PermissionError("Runtime allowed_actions MUST NEVER include ResourceAction.REVEAL")

    def attenuate_with_parent(self, parent: EffectiveCapabilityEnvelope | None) -> EffectiveCapabilityEnvelope:
        """Intersect child envelope with parent envelope so downstream calls NEVER widen privileges."""
        if parent is None:
            return self
        if parent.tenant_id != self.tenant_id:
            raise PermissionError("Cross-tenant nested execution attenuation denied")

        def _intersect_optional(
            a: frozenset[str] | None, b: frozenset[str] | None
        ) -> frozenset[str] | None:
            if a is None:
                return b
            if b is None:
                return a
            return a & b

        return EffectiveCapabilityEnvelope(
            tenant_id=self.tenant_id,
            scope_type=self.scope_type,
            project_id=self.project_id if self.project_id is not None else parent.project_id,
            allowed_actions=(self.allowed_actions & parent.allowed_actions) - {ResourceAction.REVEAL},
            allowed_knowledge_space_ids=_intersect_optional(
                self.allowed_knowledge_space_ids, parent.allowed_knowledge_space_ids
            ),
            allowed_skill_ids=_intersect_optional(self.allowed_skill_ids, parent.allowed_skill_ids),
            allowed_connector_ids=_intersect_optional(self.allowed_connector_ids, parent.allowed_connector_ids),
            allowed_model_ids=_intersect_optional(self.allowed_model_ids, parent.allowed_model_ids),
            blocked_tool_patterns=self.blocked_tool_patterns | parent.blocked_tool_patterns,
            blocked_connector_targets=self.blocked_connector_targets | parent.blocked_connector_targets,
            allow_personal_memory=bool(self.allow_personal_memory and parent.allow_personal_memory),
            allow_credential_reveal=False,
        )

    def to_metadata(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "scope_type": self.scope_type.value,
            "project_id": self.project_id,
            "allowed_actions": sorted(a.value for a in self.allowed_actions),
            "allowed_knowledge_space_ids": sorted(self.allowed_knowledge_space_ids)
            if self.allowed_knowledge_space_ids is not None
            else None,
            "allowed_skill_ids": sorted(self.allowed_skill_ids) if self.allowed_skill_ids is not None else None,
            "allowed_connector_ids": sorted(self.allowed_connector_ids)
            if self.allowed_connector_ids is not None
            else None,
            "allowed_model_ids": sorted(self.allowed_model_ids) if self.allowed_model_ids is not None else None,
            "blocked_tool_patterns": sorted(self.blocked_tool_patterns),
            "blocked_connector_targets": sorted(self.blocked_connector_targets),
            "allow_personal_memory": self.allow_personal_memory,
        }


@dataclass(frozen=True)
class ExecutionAuthContext:
    """Unified execution authorization context across Chat, Group, Workflow, Schedule, and Subagent runs."""

    tenant_id: str
    initiator_principal_id: str
    executor_principal_id: str
    resource_scope: ResourceScope
    execution_source: ExecutionSource = ExecutionSource.CHAT
    agent_id: str | None = None
    conversation_id: str | None = None
    group_id: str | None = None
    workflow_id: str | None = None
    schedule_id: str | None = None
    parent_run_id: str | None = None
    parent_envelope: EffectiveCapabilityEnvelope | None = None
    permission_mode: str = "allow"

    def __post_init__(self) -> None:
        if not self.tenant_id or not self.initiator_principal_id or not self.executor_principal_id:
            raise ValueError("ExecutionAuthContext requires tenant_id, initiator_principal_id, executor_principal_id")
        if self.resource_scope.tenant_id != self.tenant_id:
            raise ValueError("ExecutionAuthContext resource_scope tenant mismatch")

    def derive_child(
        self,
        *,
        execution_source: ExecutionSource,
        parent_run_id: str,
        parent_envelope: EffectiveCapabilityEnvelope,
        agent_id: str | None = None,
        resource_scope: ResourceScope | None = None,
        executor_principal_id: str | None = None,
        workflow_id: str | None = None,
        group_id: str | None = None,
    ) -> ExecutionAuthContext:
        """Create a child execution context carrying the parent's effective envelope for attenuation."""
        effective_parent = parent_envelope.attenuate_with_parent(self.parent_envelope)
        return ExecutionAuthContext(
            tenant_id=self.tenant_id,
            initiator_principal_id=self.initiator_principal_id,
            executor_principal_id=executor_principal_id or self.executor_principal_id,
            resource_scope=resource_scope or self.resource_scope,
            execution_source=execution_source,
            agent_id=agent_id if agent_id is not None else self.agent_id,
            conversation_id=self.conversation_id,
            group_id=group_id if group_id is not None else self.group_id,
            workflow_id=workflow_id if workflow_id is not None else self.workflow_id,
            schedule_id=self.schedule_id,
            parent_run_id=parent_run_id,
            parent_envelope=effective_parent,
            permission_mode=self.permission_mode,
        )


def serialize_resource_link(link: ResourceLink) -> dict[str, Any]:
    return {
        "link_id": link.link_id,
        "tenant_id": link.tenant_id,
        "resource_type": link.resource_type.value,
        "resource_id": link.resource_id,
        "target_project_id": link.target_project_id,
        "granted_actions": sorted(a.value for a in link.granted_actions),
        "pinned_version": link.pinned_version,
        "source_scope_type": "project" if link.source_project_id else "organization",
        "source_project_id": link.source_project_id,
        "created_by": link.created_by,
        "revoked_at": link.revoked_at.isoformat() if link.revoked_at else None,
        "created_at": link.created_at.isoformat(),
        "updated_at": link.updated_at.isoformat(),
    }


def serialize_security_policy(policy: SecurityPolicy) -> dict[str, Any]:
    return {
        "policy_id": policy.policy_id,
        "tenant_id": policy.tenant_id,
        "scope_type": policy.scope_type.value,
        "project_id": policy.project_id,
        "allow_member_project_creation": policy.allow_member_project_creation,
        "allow_personal_connectors": policy.allow_personal_connectors,
        "allow_stdio_mcp": policy.allow_stdio_mcp,
        "allowed_model_ids": list(policy.allowed_model_ids),
        "blocked_tool_patterns": list(policy.blocked_tool_patterns),
        "blocked_connector_targets": list(policy.blocked_connector_targets),
        "enforce_credential_reveal_ban": policy.enforce_credential_reveal_ban,
        "max_workflow_loop_iterations": policy.max_workflow_loop_iterations,
        "updated_by": policy.updated_by,
        "updated_at": policy.updated_at.isoformat() if policy.updated_at else None,
    }


def matches_policy_pattern(target: str, patterns: Iterable[str]) -> bool:
    """Match a tool name, hostname, or target label against case-insensitive glob/substring patterns."""
    import fnmatch

    clean = (target or "").strip().lower()
    if not clean:
        return False
    for raw in patterns:
        pat = (raw or "").strip().lower()
        if not pat:
            continue
        if "*" in pat or "?" in pat:
            if fnmatch.fnmatch(clean, pat):
                return True
        elif pat == clean or pat in clean:
            return True
    return False


class ResourceLinkRepository(Protocol):
    def get_source(self, ctx: TenantContext, kind: ResourceType, resource_id: str) -> LinkSource | None: ...
    def upsert_link(
        self, ctx: TenantContext, *, resource_type: ResourceType, resource_id: str, target_project_id: str,
        granted_actions: Iterable[ResourceAction], pinned_version: str | None = ...,
        source_project_id: str | None = ...,
    ) -> ResourceLink: ...
    def get_link(self, ctx: TenantContext, link_id: str) -> ResourceLink | None: ...
    def list_links(
        self, ctx: TenantContext, *, resource_type: ResourceType | None = ..., resource_id: str | None = ...,
        target_project_id: str | None = ..., include_revoked: bool = ...,
    ) -> list[ResourceLink]: ...
    def update_link(
        self, ctx: TenantContext, link_id: str, *, expected_update: datetime, granted_actions: Iterable[ResourceAction] | None = ...,
        pinned_version: str | None = ..., update_pinned_version: bool = ...,
    ) -> ResourceLink | None: ...
    def revoke_link(self, ctx: TenantContext, link_id: str) -> bool: ...


class PolicyRepository(Protocol):
    def get_org_policy(self, ctx: TenantContext) -> SecurityPolicy | None: ...
    def get_project_policy(self, ctx: TenantContext, project_id: str) -> SecurityPolicy | None: ...
    def upsert_policy(self, ctx: TenantContext, policy: SecurityPolicy) -> SecurityPolicy: ...
