"""Group agent execution with separate runtime threads and live cancellation."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Thread
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from langchain_core.tools import BaseTool, tool

from packages.contracts.capabilities import (
    CapabilityActivationState,
    CapabilityStateRecord,
    DynamicToolCapabilityProvider,
)
from packages.contracts.runtime import RUN_FAILURE_MESSAGE, PlatformRunStatus, PresentationEvent, RuntimeScope
from packages.platform_core.application.agent_groups import GroupCapabilityProvider
from packages.platform_core.application.agent_knowledge import KnowledgeRagCapabilityProvider
from packages.platform_core.application.agent_managed_sessions import ManagedSessionCapabilityProvider
from packages.platform_core.application.agent_runtime import AgentHandle, AgentRuntime
from packages.platform_core.application.agent_web import DEFAULT_PARALLEL_MCP_URL
from packages.platform_core.application.agent_workflows import WorkflowCapabilityProvider
from packages.platform_core.application.connector_service import ConnectorService
from packages.platform_core.application.file_service import LibraryFileService
from packages.platform_core.application.knowledge_service import KnowledgeService
from packages.platform_core.application.model_resolution import resolve_model
from packages.platform_core.application.policy_service import PolicyService
from packages.platform_core.application.run_events import CoalescingRunEventSink
from packages.platform_core.application.skill_service import SkillService
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.domain.conversations import Branch, RunConflictError, RunRecord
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

# Group Bots operate as lightweight async coordinators/dispatchers:
# they query/locate status and dispatch async Agent task sessions (which run with the full
# sandbox/files/connectors/workflows environment in /chat/:conversationId), rather than
# running direct shell, file-mutation, web-scraping, or external-mutation tools inline.
BOT_COORDINATOR_BLOCKED_TOOLS: tuple[str, ...] = (
    "execute",
    "write_stdin",
    "write",
    "edit",
    "delete",
    "ls",
    "read",
    "read_video",
    "web_search",
    "web_fetch",
    "ssh_upload",
    "ssh_download",
    "start_task",
    "read_task",
    "cancel_task",
    "request_human_input",
)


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
        self,
        scope: RuntimeScope,
        *,
        group: GroupRecord,
        authorized_spaces: Sequence[str],
        authorized_connectors: set[str],
    ) -> tuple[BaseTool, ...]:
        resolve_ctx = self.resolve_context
        attention_service = self.attention
        knowledge_service = self.knowledge
        connector_service = self.connectors
        group_id = group.group_id
        project_id = group.project_id
        allowed_space_ids = set(authorized_spaces)
        allowed_connector_ids = set(authorized_connectors)

        @tool
        def query_attention_inbox(item_type: str = "all") -> dict[str, Any]:
            """查询当前群组/项目/组织作用域下的待处理事项（失败任务、待人工审批、连接器授权失效等），不含任何成员个人私有事项。item_type 可选 all / human_approval / human_input / execution_failed / connector_auth。"""
            if attention_service is None:
                return {"items": [], "total": 0}
            ctx = resolve_ctx(scope.principal_id, scope.tenant_id)
            raw_items = attention_service.list_items(ctx)
            wanted_type = str(item_type or "all").strip().lower()
            visible: list[dict[str, Any]] = []
            for item in raw_items:
                # Strict group privacy boundary: NEVER leak private personal items into a group Bot!
                if item.is_personal or item.visibility_scope == "personal":
                    continue
                if project_id:
                    if item.project_id and item.project_id != project_id and item.group_id != group_id:
                        continue
                elif item.project_id and item.group_id != group_id:
                    continue
                if wanted_type != "all" and item.type != wanted_type:
                    continue
                visible.append({
                    "id": item.id,
                    "type": item.type,
                    "severity": item.severity,
                    "title": item.title,
                    "description": item.description[:300],
                    "project_id": item.project_id,
                    "project_name": item.project_name,
                    "group_id": item.group_id,
                    "group_name": item.group_name,
                    "conversation_id": item.session_id,
                    "workflow_id": item.workflow_id,
                    "workflow_name": item.workflow_name,
                    "workflow_run_id": item.workflow_run_id,
                    "node_id": item.node_id,
                    "node_title": item.node_title,
                    "installation_id": item.installation_id,
                    "updated_at": item.updated_at.isoformat(),
                })
            return {"total": len(visible), "items": visible[:30]}

        @tool
        def query_group_resources() -> dict[str, Any]:
            """只读查询本群组当前已授权的知识库空间与连接器清单（含连接器授权健康状态），不执行外部写操作。"""
            ctx = resolve_ctx(scope.principal_id, scope.tenant_id)
            spaces_out: list[dict[str, Any]] = []
            if allowed_space_ids and knowledge_service is not None:
                try:
                    for sp in knowledge_service.list_spaces(ctx, project_id=project_id):
                        if sp.space_id in allowed_space_ids:
                            spaces_out.append({
                                "space_id": sp.space_id,
                                "name": sp.name,
                                "visibility": sp.visibility,
                                "project_id": sp.project_id,
                            })
                except Exception:  # noqa: BLE001
                    spaces_out = [{"space_id": sid} for sid in sorted(allowed_space_ids)]
            connectors_out: list[dict[str, Any]] = []
            if allowed_connector_ids and connector_service is not None:
                try:
                    for inst in connector_service.list_installations(ctx, project_id=project_id):
                        if inst.installation_id in allowed_connector_ids:
                            connectors_out.append({
                                "installation_id": inst.installation_id,
                                "name": inst.name,
                                "scope": inst.scope,
                                "status": inst.status,
                                "project_id": inst.project_id,
                                "last_error": inst.last_error,
                            })
                except Exception:  # noqa: BLE001
                    connectors_out = [{"installation_id": cid} for cid in sorted(allowed_connector_ids)]
            return {
                "group_id": group_id,
                "project_id": project_id,
                "knowledge_spaces": spaces_out,
                "connectors": connectors_out,
            }

        return (query_attention_inbox, query_group_resources)

    def _branch(self, ctx: TenantContext, group: GroupRecord, agent_id: str) -> Branch:
        # Every persistent agent needs an independent branch for the unique active-run constraint.
        branch_id = f"gbr_{agent_id}"
        current = self.conversations.get_branch(ctx, branch_id)
        if current is None:
            current = self.conversations.ensure_branch(ctx, Branch(
                branch_id=branch_id, conversation_id=group.conversation_id, tenant_id=ctx.tenant_id,
                name=f"agent:{agent_id}", runtime_thread_id=f"gth_{group.group_id}_{agent_id}",
                parent_branch_id=group.default_branch_id,
            ))
        if current.conversation_id != group.conversation_id or current.archived:
            raise RunConflictError("Group agent branch unavailable")
        return current

    def _authority(
        self, ctx: TenantContext, group: GroupRecord, agent_id: str, initiator: str, parent: str | None,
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
            conversation_id=group.conversation_id, group_id=group.group_id, parent_run_id=parent, permission_mode="allow",
        )
        return AuthorizationResolver.resolve_effective_envelope(
            ctx, execution_ctx=auth, project_membership=member, org_policy=self.policies.get_org_policy(ctx),
            project_policy=self.policies.get_project_policy(ctx, group.project_id) if group.project_id else None,
            allowed_knowledge_space_ids=spaces, allowed_connector_ids=connectors,
        )

    def __call__(
        self, ctx: TenantContext, *, group: GroupRecord, agent: GroupAgentRecord, group_service: GroupService,
        agent_instructions: str, prompt: str, authorized_knowledge_space_ids: Sequence[str],
        authorized_connector_ids: Sequence[str], parent_task_id: str, parent_run_id: str | None,
        initiator_principal_id: str, on_run_created: Callable[[str], None], on_activity_event: Callable[[PresentationEvent], None],
        active: Callable[[], bool],
    ) -> tuple[str, str, list[str], str, str | None]:
        envelope = self._authority(ctx, group, agent.agent_id, initiator_principal_id, parent_run_id,
                                   authorized_knowledge_space_ids, authorized_connector_ids)
        spaces = tuple(s for s in authorized_knowledge_space_ids
                       if envelope.allowed_knowledge_space_ids is None or s in envelope.allowed_knowledge_space_ids)
        connectors = {c for c in authorized_connector_ids
                      if envelope.allowed_connector_ids is None or c in envelope.allowed_connector_ids}
        branch = self._branch(ctx, group, agent.agent_id)
        root = self.runtime.workspace(ctx.tenant_id, f"grp_{group.group_id}_{agent.agent_id}")
        bot_blocked_patterns = tuple(sorted(set(envelope.blocked_tool_patterns) | set(BOT_COORDINATOR_BLOCKED_TOOLS)))
        scope = RuntimeScope(
            tenant_id=ctx.tenant_id, principal_id=ctx.principal_id, workspace_id=group.workspace_id,
            conversation_id=group.conversation_id, branch_id=branch.branch_id,
            runtime_thread_id=branch.runtime_thread_id, run_id=f"grun_{uuid4().hex[:20]}",
            workspace_root=root, skill_pins=self.skills.group_pins(ctx, group.project_id, agent.skill_ids),
            memory_policy=GROUP_SAFE_MEMORY_POLICY, scope_type=group.scope, project_id=group.project_id,
            execution_source=ExecutionSource.GROUP.value, initiator_principal_id=initiator_principal_id,
            agent_id=agent.agent_id, parent_run_id=parent_run_id,
            blocked_tool_patterns=bot_blocked_patterns,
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
            knowledge_space_id=spaces[0] if len(spaces) == 1 else None,
        ))
        sink = CoalescingRunEventSink(
            ctx=ctx, run_id=run.run_id, conversation_id=group.conversation_id, branch_id=branch.branch_id,
            runs=self.runs, event_bus=self.bus, on_activity=on_activity_event,
        )
        try:
            on_run_created(run.run_id)
            with ExitStack() as cleanup:
                providers: list[DynamicToolCapabilityProvider] = []
                if spaces:
                    providers.append(KnowledgeRagCapabilityProvider(
                        service=self.knowledge, run=run, resolve_context=self.resolve_context,
                        project_id="__group__" if len(spaces) > 1 else None,
                        project_space_resolver=lambda _c, _p: spaces,
                    ))
                # Eager Bot coordinator tools: query/locate status + dispatch/control async Agent task sessions
                # & workflow runs (org/project blocked_tool_patterns are still enforced inside RunnerFactory).
                eager_providers: list[DynamicToolCapabilityProvider] = [
                    ManagedSessionCapabilityProvider(
                        group_service=group_service, group_id=group.group_id, agent_id=agent.agent_id,
                        resolve_context=self.resolve_context,
                    ),
                    GroupCapabilityProvider(
                        group_service=group_service, group_id=group.group_id, current_agent_id=agent.agent_id,
                        parent_task_id=parent_task_id, resolve_context=self.resolve_context,
                    ),
                    WorkflowCapabilityProvider(
                        workflow_service=self.workflows, workspace_id=group.workspace_id, project_id=group.project_id,
                        conversation_id=group.conversation_id, branch_id=group.default_branch_id,
                        resolve_context=self.resolve_context, restrict_to_workspace=True, attach_source_conversation=False,
                        allowed_knowledge_space_ids=spaces, allowed_connector_ids=tuple(sorted(connectors)),
                        coordinator_only=True,
                    ),
                ]
                bot_tools: list[BaseTool] = list(
                    self._build_bot_locator_tools(
                        scope, group=group, authorized_spaces=spaces, authorized_connectors=connectors,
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
                runner = self.runtime.create_runner(
                    ctx, scope, model, providers=providers, event_sink=sink, instructions=agent_instructions,
                    extra_tools=bot_tools,
                )
                cleanup.callback(runner.close)
                fencing_token = int(getattr(getattr(runner, "lease", None), "fencing_token", 0) or 0) or None
                if fencing_token is not None:
                    self.runs.update_run_state(
                        ctx, run.run_id, status=PlatformRunStatus.RUNNING, claim_fencing_token=fencing_token,
                    )
                status, output, artifacts = self._invoke(ctx, scope, runner, prompt, active)
                error = RUN_FAILURE_MESSAGE if status is PlatformRunStatus.FAILED else None
                sink.flush_terminal()
                self.runs.update_run_state(
                    ctx, run.run_id, status=status, output_text=output, error_message=error,
                    completed=status not in {PlatformRunStatus.WAITING_APPROVAL, PlatformRunStatus.WAITING_INPUT},
                    fencing_token=fencing_token,
                )
                return output, run.run_id, artifacts, status.value, error
        except Exception:
            self.runs.update_run_state(ctx, run.run_id, status=PlatformRunStatus.FAILED, completed=True, error_message=RUN_FAILURE_MESSAGE)
            raise

    def _invoke(self, ctx: TenantContext, scope: RuntimeScope, runner: AgentHandle, prompt: str, active: Callable[[], bool]):
        root = scope.workspace_root
        baseline = self.files.workspace.snapshot(root)
        if not active():
            return PlatformRunStatus.CANCELLED, "", []
        with _monitor(runner, active) as cancelled:
            result = runner.invoke(prompt)
        if cancelled.is_set() or not active():
            return PlatformRunStatus.CANCELLED, "", []
        if runner.status not in {PlatformRunStatus.COMPLETED, PlatformRunStatus.WAITING_APPROVAL,
                                 PlatformRunStatus.WAITING_INPUT, PlatformRunStatus.CANCELLED}:
            return PlatformRunStatus.FAILED, "", []
        artifacts: list[str] = []
        for relative, digest in self.files.workspace.snapshot(root).items():
            if baseline.get(relative) == digest:
                continue
            data = self.files.workspace.read(root, relative, digest, limit=self.files.max_upload_bytes)
            if data:
                item = self.files.upload_file(
                    ctx, workspace_id=scope.workspace_id, filename=Path(relative).name,
                    content_type="application/octet-stream", data=data, source="artifact",
                )
                artifacts.append(item.file_id)
        return runner.status, result.output or "", artifacts
