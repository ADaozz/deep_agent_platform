"""Execute a queued group coordinator turn with live authorization and cancellation."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from threading import Event, Thread
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from langchain_core.tools import BaseTool, tool

from packages.contracts.capabilities import (
    CapabilityActivationState,
    CapabilityStateRecord,
    DynamicToolCapabilityProvider,
)
from packages.contracts.runtime import RUN_FAILURE_MESSAGE, PlatformRunStatus, RuntimeScope
from packages.platform_core.application.agent_groups import CoordinatorReceipt, group_roster_tool
from packages.platform_core.application.agent_managed_sessions import ManagedSessionCapabilityProvider
from packages.platform_core.application.agent_runtime import AgentHandle, AgentRuntime
from packages.platform_core.application.agent_web import DEFAULT_PARALLEL_MCP_URL
from packages.platform_core.application.agent_workflows import WorkflowCapabilityProvider
from packages.platform_core.application.audit import audit
from packages.platform_core.application.connector_service import ConnectorService
from packages.platform_core.application.coordinator_tools import CoordinatorTool, coordinator_allows
from packages.platform_core.application.file_service import LibraryFileService
from packages.platform_core.application.knowledge_service import KnowledgeService
from packages.platform_core.application.model_resolution import resolve_model
from packages.platform_core.application.policy_service import PolicyService
from packages.platform_core.application.run_events import CoalescingRunEventSink
from packages.platform_core.application.skill_service import SkillService
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.domain.audit import AuditOutcome
from packages.platform_core.domain.conversations import Branch, RunConflictError, RunRecord
from packages.platform_core.domain.group_execution import reference_id
from packages.platform_core.domain.groups import GROUP_SAFE_MEMORY_POLICY, GroupAgentRecord, GroupRecord
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.ports import (
    AuditRepository,
    ConversationRepository,
    ModelFactoryPort,
    RunEventBusPort,
    RunRepository,
)
from packages.platform_core.domain.rbac import AuthorizationResolver
from packages.platform_core.domain.scope import ExecutionAuthContext, ExecutionSource, ResourceScope
from packages.platform_core.domain.tenancy import TenantContext

if TYPE_CHECKING:
    from packages.platform_core.application.attention_service import AttentionService
    from packages.platform_core.application.group_service import GroupService
    from packages.platform_core.application.workflow_service import WorkflowService

logger = logging.getLogger(__name__)


@contextmanager
def _monitor(runner: AgentHandle, active: Callable[[], bool]):
    finished = Event()
    cancelled = Event()

    def watch():
        ticks = 0
        while not finished.wait(0.25):
            ticks += 1
            try:
                if ticks % 20 == 0 and getattr(runner, "lease", None) is not None and not runner.lease.heartbeat():
                    raise RuntimeError("Group lease expired")
                if active():
                    continue
            except Exception:  # noqa: BLE001 - loss of authority or lease stops execution
                logger.warning("Group task state or lease unavailable")
            if not finished.is_set():
                cancelled.set()
                runner.request_cancel()
            return

    thread = Thread(target=watch, daemon=True, name="group-task-monitor")
    thread.start()
    try:
        yield cancelled
    finally:
        finished.set()
        thread.join()


@dataclass(frozen=True)
class GroupTurnExecutor:
    conversations: ConversationRepository
    runs: RunRepository
    audits: AuditRepository
    bus: RunEventBusPort
    tenancy: TenancyService
    policies: PolicyService
    skills: SkillService
    knowledge: KnowledgeService
    connectors: ConnectorService
    files: LibraryFileService
    models: ModelFactoryPort
    runtime: AgentRuntime
    workflows: WorkflowService
    resolve_context: Callable[[str, str], TenantContext]
    web_search_enabled_resolver: Callable[[TenantContext], bool] | None = None
    web_search_mcp_url: str = DEFAULT_PARALLEL_MCP_URL
    web_search_api_key_resolver: Callable[[TenantContext], str | None] | None = None
    web_search_trust_env: bool = False
    attention: AttentionService | None = None

    def _build_bot_locator_tools(
        self, scope: RuntimeScope, *, group: GroupRecord, group_service: GroupService,
        live_resources: Callable[[TenantContext], tuple[set[str], set[str]]],
    ) -> tuple[BaseTool, ...]:
        group_id = group.group_id
        project_id = group.project_id

        @tool
        def discover_platform_capabilities(query: str = "") -> list[dict[str, Any]]:
            """查找本群组当前可用的平台能力和资源，仅返回定位信息。"""
            ctx = self.resolve_context(scope.principal_id, scope.tenant_id)
            return group_service.discover_platform_capabilities(ctx, group_id, scope.agent_id, query=query)

        @tool
        def query_attention_inbox(item_type: str = "all") -> dict[str, Any]:
            """查询本群或同项目共享工作流的待处理事项，仅返回标识和状态。"""
            if self.attention is None:
                return {"items": [], "total": 0}
            ctx = self.resolve_context(scope.principal_id, scope.tenant_id)
            wanted_type = item_type.strip().lower()
            visible = []
            for item in self.attention.list_items(ctx):
                if (
                    item.tenant_id != scope.tenant_id or item.is_personal
                    or item.visibility_scope in {"personal", "assignee"}
                    or item.project_id != project_id
                    or (wanted_type != "all" and item.type != wanted_type)
                ):
                    continue
                if item.group_id != group_id and not (
                    item.group_id is None and project_id and item.workflow_id
                    and item.visibility_scope in {"workflow_reviewers", "project"}
                ):
                    continue
                visible.append({
                    "id": item.id, "type": item.type, "status": item.status, "severity": item.severity,
                    "group_id": item.group_id, "project_id": item.project_id,
                    "workflow_id": item.workflow_id, "workflow_run_id": item.workflow_run_id,
                    "node_id": item.node_id, "updated_at": item.updated_at.isoformat(),
                })
            return {"total": len(visible), "items": visible[:30]}

        @tool
        def query_group_resources() -> dict[str, Any]:
            """列出本群当前授权的知识库和连接器名称及状态。"""
            ctx = self.resolve_context(scope.principal_id, scope.tenant_id)
            spaces, connectors = live_resources(ctx)
            available = []
            for entry in self.connectors.list_installations(ctx) if connectors else ():
                inst, connection = entry["installation"], entry["my_connection"]
                if inst.installation_id not in connectors or inst.scope == "personal" or not inst.enabled or inst.revoked_at:
                    continue
                needs_auth = inst.auth_mode in {"member_personal", "member_oauth", "personal_secret"}
                available.append({
                    "installation_id": inst.installation_id, "name": entry["definition"].display_name,
                    "scope": inst.scope, "project_id": inst.project_id,
                    "status": "needs_reauth" if needs_auth and (not connection or connection.status != "active") else "active",
                })
            return {
                "group_id": group_id, "project_id": project_id,
                "knowledge_spaces": [
                    {key: sp.get(key) for key in ("space_id", "name", "visibility", "project_id")}
                    for sp in self.knowledge.list_spaces(ctx)
                    if sp["space_id"] in spaces and sp["visibility"] != "personal"
                ][:30] if spaces else [],
                "connectors": available[:30],
            }

        def roster() -> Sequence[GroupAgentRecord]:
            ctx = self.resolve_context(scope.principal_id, scope.tenant_id)
            return group_service.get_group_detail(ctx, group_id)["agents"]

        return discover_platform_capabilities, query_attention_inbox, query_group_resources, group_roster_tool(
            scope, group_id, roster,
        )

    def _branch(self, ctx: TenantContext, group: GroupRecord, agent_id: str, task_id: str) -> Branch:
        # Coordinator history comes from the shared transcript. Parallel turns never share a checkpoint.
        branch_id = reference_id("gbr", ctx.tenant_id, ctx.principal_id, group.group_id, agent_id, task_id)
        current = self.conversations.get_branch(ctx, branch_id)
        if current is None:
            current = self.conversations.ensure_branch(ctx, Branch(
                branch_id=branch_id, conversation_id=group.conversation_id, tenant_id=ctx.tenant_id,
                name=f"agent:{agent_id}", runtime_thread_id=f"gth_{branch_id}",
                parent_branch_id=group.default_branch_id,
            ))
        if current.conversation_id != group.conversation_id or current.archived:
            raise RunConflictError("Group agent branch unavailable")
        return current

    def _authority(
        self, ctx: TenantContext, group: GroupRecord, agent_id: str, initiator: str,
        spaces: Sequence[str], connectors: Sequence[str],
    ):
        member = None
        if group.scope == "project" or group.project_id:
            if not group.project_id:
                raise AuthorizationError("Project group execution missing project_id")
            member = self.tenancy.get_project_member(ctx, group.project_id, ctx.principal_id)
            if member is None:
                raise AuthorizationError("Project membership revoked")
            resource = ResourceScope.project(ctx.tenant_id, group.project_id)
        elif group.scope == "personal":
            resource = ResourceScope.personal(ctx.tenant_id, ctx.principal_id)
        else:
            resource = ResourceScope.organization(ctx.tenant_id)
        auth = ExecutionAuthContext(
            tenant_id=ctx.tenant_id, initiator_principal_id=initiator, executor_principal_id=ctx.principal_id,
            resource_scope=resource, execution_source=ExecutionSource.GROUP, agent_id=agent_id,
            conversation_id=group.conversation_id, group_id=group.group_id, permission_mode="allow",
        )
        return AuthorizationResolver.resolve_effective_envelope(
            ctx, execution_ctx=auth, project_membership=member, org_policy=self.policies.get_org_policy(ctx),
            project_policy=self.policies.get_project_policy(ctx, group.project_id) if group.project_id else None,
            allowed_knowledge_space_ids=spaces, allowed_connector_ids=connectors,
        )

    def _coordinator_tools(
        self, scope: RuntimeScope, group: GroupRecord, agent: GroupAgentRecord, group_service: GroupService,
        *, spaces: Sequence[str], connectors: set[str], parent_task_id: str, active: Callable[[], bool],
        on_result: Callable[[CoordinatorReceipt], None],
    ) -> list[BaseTool]:
        def live_access(current: TenantContext, name: str):
            if (
                current.principal_id != scope.principal_id or current.tenant_id != scope.tenant_id
                or not active()
            ):
                raise AuthorizationError("Group task unavailable")
            detail = group_service.get_group_detail(current, group.group_id)
            live_group = detail["group"]
            live_agent = next((a for a in detail["agents"] if a.agent_id == agent.agent_id and a.enabled), None)
            if (
                live_agent is None or live_group.archived or live_group.group_id != group.group_id
                or live_agent.group_id != group.group_id or live_agent.tenant_id != scope.tenant_id
                or live_group.tenant_id != scope.tenant_id or live_group.workspace_id != scope.workspace_id
                or live_group.project_id != scope.project_id or live_group.scope != scope.scope_type
                or live_group.conversation_id != scope.conversation_id
            ):
                raise AuthorizationError("Group agent unavailable")
            current_policy = self._authority(
                current, live_group, agent.agent_id, scope.initiator_principal_id or scope.principal_id,
                spaces, tuple(connectors),
            )
            if AuthorizationResolver.is_tool_blocked(name, current_policy):
                raise AuthorizationError("Operation unavailable")
            return live_group, live_agent, current_policy

        def authorize(name: str) -> None:
            live_access(self.resolve_context(scope.principal_id, scope.tenant_id), name)

        def live_resources(current: TenantContext) -> tuple[set[str], set[str]]:
            live_group, live_agent, grants = live_access(current, "query_group_resources")
            live_spaces, live_connectors = group_service.resolve_group_agent_resources(current, live_group, live_agent)
            return (
                set(spaces).intersection(live_spaces, grants.allowed_knowledge_space_ids
                                         if grants.allowed_knowledge_space_ids is not None else spaces),
                connectors.intersection(live_connectors, grants.allowed_connector_ids
                                        if grants.allowed_connector_ids is not None else connectors),
            )

        eager_providers: list[DynamicToolCapabilityProvider] = [
            ManagedSessionCapabilityProvider(
                group_service=group_service, group_id=group.group_id, agent_id=agent.agent_id,
                parent_task_id=parent_task_id, resolve_context=self.resolve_context,
            ),
            WorkflowCapabilityProvider(
                workflow_service=self.workflows, workspace_id=group.workspace_id, project_id=group.project_id,
                conversation_id=group.conversation_id, branch_id=scope.branch_id,
                resolve_context=self.resolve_context, restrict_to_workspace=True, attach_source_conversation=False,
                allowed_knowledge_space_ids=spaces, allowed_connector_ids=tuple(sorted(connectors)),
                coordinator_only=True,
            ),
        ]
        bot_tools: list[BaseTool] = list(
            self._build_bot_locator_tools(
                scope, group=group, group_service=group_service, live_resources=live_resources,
            )
        )
        for provider in eager_providers:
            ok, auth_scope, _reason = provider.authorize(scope)
            if not ok:
                continue
            rec = CapabilityStateRecord(
                capability_id=provider.capability_id,
                capability_version=provider.capability_version,
                run_id=scope.run_id,
                branch_id=scope.branch_id,
                activation_state=CapabilityActivationState.ACTIVATED,
                authorized_scope=auth_scope or {},
            )
            bot_tools.extend(provider.build_tools(scope, rec))
        return [
            CoordinatorTool(scope, op, authorize, on_result=on_result)
            for op in bot_tools if coordinator_allows(scope, op.name)
        ]

    def __call__(
        self, ctx: TenantContext, *, group: GroupRecord, agent: GroupAgentRecord, group_service: GroupService,
        agent_instructions: str, prompt: str, authorized_knowledge_space_ids: Sequence[str],
        authorized_connector_ids: Sequence[str], parent_task_id: str,
        initiator_principal_id: str, on_run_created: Callable[[str], None],
        active: Callable[[], bool],
    ) -> tuple[str, str, list[CoordinatorReceipt], str, str | None]:
        envelope = self._authority(ctx, group, agent.agent_id, initiator_principal_id,
                                   authorized_knowledge_space_ids, authorized_connector_ids)
        spaces = tuple(s for s in authorized_knowledge_space_ids
                       if envelope.allowed_knowledge_space_ids is None or s in envelope.allowed_knowledge_space_ids)
        connectors = {c for c in authorized_connector_ids
                      if envelope.allowed_connector_ids is None or c in envelope.allowed_connector_ids}
        branch = self._branch(ctx, group, agent.agent_id, parent_task_id)
        root = self.runtime.workspace(ctx.tenant_id, branch.runtime_thread_id)
        scope = RuntimeScope(
            tenant_id=ctx.tenant_id, principal_id=ctx.principal_id, workspace_id=group.workspace_id,
            conversation_id=group.conversation_id, branch_id=branch.branch_id,
            runtime_thread_id=branch.runtime_thread_id, run_id=f"grun_{uuid4().hex[:20]}",
            workspace_root=root, execution_role="group_coordinator", token_budget=min(group.token_budget, agent.max_tokens),
            memory_policy=GROUP_SAFE_MEMORY_POLICY, scope_type=group.scope, project_id=group.project_id,
            execution_source=ExecutionSource.GROUP.value, initiator_principal_id=initiator_principal_id,
            agent_id=agent.agent_id,
            blocked_tool_patterns=tuple(sorted(envelope.blocked_tool_patterns)),
            allowed_model_ids=tuple(sorted(envelope.allowed_model_ids)) if envelope.allowed_model_ids is not None else None,
        )
        model = resolve_model(
            self.models, agent.model_id, ctx=ctx, project_id=scope.project_id, session_id=scope.runtime_thread_id,
            reasoning_effort="quick", allowed=scope.allowed_model_ids,
        )
        run = self.runs.create_run(ctx, RunRecord(
            run_id=scope.run_id, tenant_id=ctx.tenant_id, principal_id=ctx.principal_id,
            conversation_id=group.conversation_id, branch_id=branch.branch_id, runtime_thread_id=branch.runtime_thread_id,
            status=PlatformRunStatus.RUNNING, model_id=model.model_id or agent.model_id,
            permission_mode="allow", reasoning_effort="quick", prompt_text=prompt[:4000],
        ))
        sink = CoalescingRunEventSink(
            ctx=ctx, run_id=run.run_id, conversation_id=group.conversation_id, branch_id=branch.branch_id,
            runs=self.runs, event_bus=self.bus, execution_role=scope.execution_role,
        )
        try:
            on_run_created(run.run_id)
            with ExitStack() as cleanup:
                receipts: list[CoordinatorReceipt] = []

                def record(receipt: CoordinatorReceipt) -> None:
                    receipts.append(receipt)
                    if not receipt.ok:
                        audit(self.audits, ctx, "coordinator.operation_rejected", "run", run.run_id,
                              outcome=AuditOutcome.DENY, metadata={"operation": receipt.name})

                tools = self._coordinator_tools(
                    scope, group, agent, group_service, spaces=spaces, connectors=connectors,
                    parent_task_id=parent_task_id, active=active, on_result=record,
                )
                runner = self.runtime.create_runner(
                    ctx, scope, model, providers=(), event_sink=sink, instructions=agent_instructions,
                    extra_tools=tools,
                )
                cleanup.callback(runner.close)
                fencing_token = int(getattr(getattr(runner, "lease", None), "fencing_token", 0) or 0) or None
                if fencing_token is not None:
                    self.runs.update_run_state(
                        ctx, run.run_id, status=PlatformRunStatus.RUNNING, claim_fencing_token=fencing_token,
                    )
                status, output = self._invoke(runner, prompt, active)
                if getattr(runner, "policy_denied", False):
                    audit(self.audits, ctx, "coordinator.policy", "run", run.run_id, outcome=AuditOutcome.DENY)
                error = RUN_FAILURE_MESSAGE if status is PlatformRunStatus.FAILED else None
                sink.flush_terminal()
                self.runs.update_run_state(
                    ctx, run.run_id, status=status, error_message=error,
                    completed=status not in {PlatformRunStatus.WAITING_APPROVAL, PlatformRunStatus.WAITING_INPUT},
                    fencing_token=fencing_token,
                )
                return output, run.run_id, receipts, status.value, error
        except Exception:
            self.runs.update_run_state(ctx, run.run_id, status=PlatformRunStatus.FAILED, completed=True, error_message=RUN_FAILURE_MESSAGE)
            raise

    @staticmethod
    def _invoke(runner: AgentHandle, prompt: str, active: Callable[[], bool]):
        if not active():
            return PlatformRunStatus.CANCELLED, ""
        with _monitor(runner, active) as cancelled:
            result = runner.invoke(prompt)
        if cancelled.is_set() or not active():
            return PlatformRunStatus.CANCELLED, ""
        if runner.status not in {PlatformRunStatus.COMPLETED, PlatformRunStatus.WAITING_APPROVAL,
                                 PlatformRunStatus.WAITING_INPUT, PlatformRunStatus.CANCELLED}:
            return PlatformRunStatus.FAILED, ""
        return runner.status, result.output or ""
