"""Background Web Agent Run orchestration service wrapping Core (One Harness)."""

from __future__ import annotations

import hashlib
import json
import shutil
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from threading import Lock, Thread
from typing import Any, Never

import structlog
from agent.runtime.contracts import RunResult
from agent.tools.human_input import validate_human_input_values

from packages.contracts.capabilities import DynamicToolCapabilityProvider
from packages.contracts.runtime import (
    RUN_FAILURE_MESSAGE,
    ContextArchiveSink,
    MemoryPolicy,
    PlatformRunStatus,
    PresentationEvent,
    PresentationEventType,
    RuntimeScope,
    SkillPin,
)
from packages.platform_core.application.agent_connectors import (
    ConnectorCapabilityProvider,
    build_connector_providers,
)
from packages.platform_core.application.agent_knowledge import (
    KnowledgeRagCapabilityProvider,
    resolve_knowledge_scope,
)
from packages.platform_core.application.agent_memory import MemoryCapabilityProvider
from packages.platform_core.application.agent_skill_builder import SkillBuilderCapabilityProvider
from packages.platform_core.application.agent_web import WebSearchCapabilityProvider
from packages.platform_core.application.agent_workflows import WorkflowCapabilityProvider
from packages.platform_core.application.artifact_service import ArtifactService
from packages.platform_core.application.branch_convergence import (
    BranchConvergenceCapabilityProvider,
    BranchConvergenceRepositoryPort,
    deterministic_convergence_node_id,
    prepare_branch_convergence_record,
    resolve_conflicts_into_file_plan,
)
from packages.platform_core.application.connector_service import ConnectorService
from packages.platform_core.application.file_service import LibraryFileService
from packages.platform_core.application.knowledge_service import KnowledgeService
from packages.platform_core.application.memory_service import MemoryService
from packages.platform_core.application.skill_service import SkillService
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.conversations import (
    Branch,
    Conversation,
    FileAttachmentRef,
    GraphNode,
    MessageNode,
    ModelOption,
    RunCommand,
    RunCommandType,
    RunConflictError,
    RunRecord,
)
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.ports import (
    AuditRepository,
    ConversationRepository,
    CredentialVaultPort,
    ModelFactoryPort,
    RunEventBusPort,
    RunRepository,
    WorkspaceRepository,
)
from packages.platform_core.domain.rbac import authorize_workspace_access
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext
from packages.runtime_adapter import (
    DynamicCapabilityMiddleware,
    PlatformRunnerFactory,
    ScopedAgentRunner,
    extract_summary_profile,
    fallback_conversation_title,
    generate_core_conversation_title,
    map_run_result_status,
)
from packages.runtime_adapter.event_projector import approval_risk_level, approval_summary

logger = structlog.get_logger(__name__)

_DELTA_FLUSH_CHARS = 32
_DELTA_FLUSH_INTERVAL_SEC = 0.06
_DEFAULT_CONVERSATION_TITLES = frozenset({"New Conversation", "新对话", ""})


def serialize_presentation_event(event: PresentationEvent) -> str:
    return json.dumps(
        {
            "event_id": event.event_id,
            "sequence": event.sequence,
            "schema_version": event.schema_version,
            "tenant_id": event.tenant_id,
            "conversation_id": event.conversation_id,
            "branch_id": event.branch_id,
            "run_id": event.run_id,
            "event_type": event.event_type.value,
            "payload": dict(event.payload),
            "timestamp": event.timestamp.isoformat(),
        },
        ensure_ascii=False,
    )


class _CoalescingRunEventSink:
    """Persists PresentationEvents to PostgreSQL + Redis PubSub without per-token DB transactions."""

    def __init__(
        self,
        *,
        ctx: TenantContext,
        run_id: str,
        conversation_id: str,
        branch_id: str,
        runs: RunRepository,
        event_bus: RunEventBusPort,
        initial_sequence: int = 0,
    ) -> None:
        self._ctx = ctx
        self._run_id = run_id
        self._conversation_id = conversation_id
        self._branch_id = branch_id
        self._runs = runs
        self._bus = event_bus
        self._seq = initial_sequence
        self._lock = Lock()
        self._delta_buf: list[str] = []
        self._delta_reset = False
        self._thinking_buf: list[str] = []
        self._thinking_round: int | None = None
        self._thinking_reset = False
        self._deferred_terminal: PresentationEvent | None = None
        now = time.monotonic()
        self._last_flush = now
        self._last_thinking_flush = now

    def _persist_and_publish(self, event: PresentationEvent) -> None:
        self._seq += 1
        numbered = replace(event, sequence=self._seq)
        self._runs.append_event(self._ctx, numbered)
        self._bus.publish_event(self._ctx.tenant_id, self._run_id, serialize_presentation_event(numbered))

    def emit(self, event: PresentationEvent) -> None:
        with self._lock:
            if event.event_type is PresentationEventType.MESSAGE_DELTA:
                self._flush_thinking_locked()
                text = str(event.payload.get("text") or "")
                did_reset = bool(event.payload.get("reset", False))
                if not text and not did_reset:
                    return
                if did_reset:
                    self._delta_buf.clear()
                    self._delta_reset = True
                    if not text:
                        self._flush_delta_locked()
                        return
                if text:
                    self._delta_buf.append(text)
                buf_len = sum(len(x) for x in self._delta_buf)
                now = time.monotonic()
                if buf_len >= _DELTA_FLUSH_CHARS or (now - self._last_flush) >= _DELTA_FLUSH_INTERVAL_SEC:
                    self._flush_delta_locked()
                return

            if event.event_type is PresentationEventType.THINKING_DELTA:
                self._flush_delta_locked()
                round_num = int(event.payload.get("round") or 1)
                text = str(event.payload.get("text") or "")
                did_reset = bool(event.payload.get("reset", False))
                done = bool(event.payload.get("done", False))
                if self._thinking_round is not None and self._thinking_round != round_num:
                    self._flush_thinking_locked()
                if did_reset:
                    self._thinking_buf.clear()
                    self._thinking_round = round_num
                    self._thinking_reset = True
                    if not text and not done:
                        self._flush_thinking_locked()
                        return
                if text:
                    self._thinking_round = round_num
                    self._thinking_buf.append(text)
                if done:
                    self._flush_thinking_locked()
                    self._persist_and_publish(
                        PresentationEvent(
                            event_id=f"evt_{uuid.uuid4().hex[:16]}",
                            sequence=0,
                            schema_version="1.0",
                            tenant_id=self._ctx.tenant_id,
                            conversation_id=self._conversation_id,
                            branch_id=self._branch_id,
                            run_id=self._run_id,
                            event_type=PresentationEventType.THINKING_DELTA,
                            payload={"text": "", "round": round_num, "done": True},
                        )
                    )
                    return
                buf_len = sum(len(x) for x in self._thinking_buf)
                now = time.monotonic()
                if buf_len >= _DELTA_FLUSH_CHARS or (now - self._last_thinking_flush) >= _DELTA_FLUSH_INTERVAL_SEC:
                    self._flush_thinking_locked()
                return

            # Defer terminal / interrupt boundary events until artifacts & DB state are committed.
            if event.event_type in {
                PresentationEventType.RUN_COMPLETED,
                PresentationEventType.APPROVAL_REQUIRED,
                PresentationEventType.HUMAN_INPUT_REQUIRED,
            }:
                self._flush_all_locked()
                self._deferred_terminal = event
                return
            self._flush_all_locked()
            self._persist_and_publish(event)

    def flush_terminal(self, extra_payload: Mapping[str, Any] | None = None) -> None:
        with self._lock:
            self._flush_all_locked()
            if self._deferred_terminal is not None:
                evt = self._deferred_terminal
                self._deferred_terminal = None
                if extra_payload:
                    merged = {**dict(evt.payload), **dict(extra_payload)}
                    evt = replace(evt, payload=merged)
                self._persist_and_publish(evt)

    def _flush_all_locked(self) -> None:
        self._flush_thinking_locked()
        self._flush_delta_locked()

    def _flush_thinking_locked(self) -> None:
        if not self._thinking_buf and not self._thinking_reset:
            return
        merged = "".join(self._thinking_buf)
        round_num = self._thinking_round or 1
        did_reset = self._thinking_reset
        self._thinking_buf.clear()
        self._thinking_reset = False
        self._last_thinking_flush = time.monotonic()
        payload: dict[str, Any] = {"text": merged, "round": round_num}
        if did_reset:
            payload["reset"] = True
        evt = PresentationEvent(
            event_id=f"evt_{uuid.uuid4().hex[:16]}",
            sequence=0,
            schema_version="1.0",
            tenant_id=self._ctx.tenant_id,
            conversation_id=self._conversation_id,
            branch_id=self._branch_id,
            run_id=self._run_id,
            event_type=PresentationEventType.THINKING_DELTA,
            payload=payload,
        )
        self._persist_and_publish(evt)

    def _flush_delta_locked(self) -> None:
        if not self._delta_buf and not self._delta_reset:
            return
        merged = "".join(self._delta_buf)
        did_reset = self._delta_reset
        self._delta_buf.clear()
        self._delta_reset = False
        self._last_flush = time.monotonic()
        payload: dict[str, Any] = {"text": merged}
        if did_reset:
            payload["reset"] = True
        evt = PresentationEvent(
            event_id=f"evt_{uuid.uuid4().hex[:16]}",
            sequence=0,
            schema_version="1.0",
            tenant_id=self._ctx.tenant_id,
            conversation_id=self._conversation_id,
            branch_id=self._branch_id,
            run_id=self._run_id,
            event_type=PresentationEventType.MESSAGE_DELTA,
            payload=payload,
        )
        self._persist_and_publish(evt)

    def flush(self) -> None:
        with self._lock:
            self._flush_all_locked()

    def emit_custom(self, event_type: PresentationEventType, payload: Mapping[str, Any]) -> None:
        with self._lock:
            self._flush_all_locked()
            evt = PresentationEvent(
                event_id=f"evt_{uuid.uuid4().hex[:16]}",
                sequence=0,
                schema_version="1.0",
                tenant_id=self._ctx.tenant_id,
                conversation_id=self._conversation_id,
                branch_id=self._branch_id,
                run_id=self._run_id,
                event_type=event_type,
                payload=dict(payload),
            )
            self._persist_and_publish(evt)


class AgentRunService:
    """Manages conversations, background Core runs, HITL controls, and SSE replay."""

    def __init__(
        self,
        *,
        tenancy: TenancyService,
        conversations: ConversationRepository,
        runs: RunRepository,
        workspaces: WorkspaceRepository,
        audits: AuditRepository,
        file_service: LibraryFileService,
        artifact_service: ArtifactService,
        event_bus: RunEventBusPort,
        model_factory: ModelFactoryPort,
        runtime_data_dir: Path,
        knowledge: KnowledgeService | None = None,
        memory_service: MemoryService | None = None,
        skill_service: SkillService | None = None,
        connector_service: ConnectorService | None = None,
        resolve_context: Callable[[str, str], TenantContext] | None = None,
        project_space_resolver: Callable[[TenantContext, str], Sequence[str]] | None = None,
        web_search_api_key_resolver: Callable[[TenantContext], str | None] | None = None,
        web_search_trust_env: bool = False,
        extra_capability_providers: (
            Callable[[TenantContext, RunRecord, RuntimeScope], Sequence[DynamicToolCapabilityProvider]] | None
        ) = None,
        memory_policy_resolver: Callable[[TenantContext, Conversation], MemoryPolicy] | None = None,
        builtin_skills: tuple[SkillPin, ...] = (),
        sandbox_toolchain_mounts: tuple[Any, ...] = (),
        sandbox_env_set: Mapping[str, str] | None = None,
        checkpointer_factory: Callable[[TenantContext], Any] | None = None,
        archive_sink_factory: Callable[[TenantContext], ContextArchiveSink] | None = None,
        lease_provider_factory: Callable[[TenantContext], Any] | None = None,
        branch_convergences: BranchConvergenceRepositoryPort | None = None,
        policy_service: Any = None,
        dispatch: Callable[[dict[str, str]], None],
        vault: CredentialVaultPort,
    ) -> None:
        self._knowledge = knowledge
        self._memory = memory_service
        self._skill_service = skill_service
        self._connector_service = connector_service
        self._policy_service = policy_service
        self._resolve_context = resolve_context
        self._project_space_resolver = project_space_resolver
        self._web_search_api_key_resolver = web_search_api_key_resolver
        self._web_search_trust_env = web_search_trust_env
        self._extra_capability_providers = extra_capability_providers
        self._memory_policy_resolver = memory_policy_resolver
        self._tenancy = tenancy
        self._conversations = conversations
        self._runs = runs
        self._workspaces = workspaces
        self._audits = audits
        self._files = file_service
        self._artifacts = artifact_service
        self._bus = event_bus
        self._models = model_factory
        self._runtime_data_dir = runtime_data_dir
        self._builtin_skills = builtin_skills
        self._sandbox_toolchain_mounts = sandbox_toolchain_mounts
        self._sandbox_env_set = dict(sandbox_env_set or {})
        self._checkpointer_factory = checkpointer_factory
        self._archive_sink_factory = archive_sink_factory
        self._lease_provider_factory = lease_provider_factory
        self._branch_convergences = branch_convergences
        self._dispatch = dispatch
        self._vault = vault
        self._workflow_service: Any = None
        self._skill_builder_service: Any = None

    def set_workflow_service(self, service: Any) -> None:
        self._workflow_service = service

    def set_skill_builder_service(self, service: Any) -> None:
        self._skill_builder_service = service

    @staticmethod
    def _ref(run: RunRecord, command: str = "") -> dict[str, str]:
        return {"tenant": run.tenant_id, "principal": run.principal_id, "run": run.run_id,
                "revision": run.updated_at.isoformat(), "command": command}

    @staticmethod
    def _input_path(run: RunRecord) -> str:
        return f"platform/inputs/{run.tenant_id}/{run.principal_id}/{run.run_id}/{run.updated_at.isoformat()}"

    def list_models(self, ctx: TenantContext, project_id: str | None = None) -> list[ModelOption]:
        if project_id is not None:
            self._tenancy.get_project(ctx, project_id)
        return self._models.list_models(ctx, project_id)

    def _workspace_sandbox_root(self, tenant_id: str, branch_id: str) -> Path:
        root = self._runtime_data_dir / "workspaces" / tenant_id / branch_id
        root.mkdir(parents=True, exist_ok=True)
        (root / "files").mkdir(parents=True, exist_ok=True)
        (root / "tmp").mkdir(parents=True, exist_ok=True)
        return root

    def create_conversation(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str,
        title: str = "New Conversation",
        model_id: str = "default",
        permission_mode: str = "ask",
        project_id: str | None = None,
        memory_policy: MemoryPolicy | None = None,
    ) -> tuple[Conversation, Branch]:
        ws = self._workspaces.get_workspace(ctx, workspace_id)
        if ws is None:
            raise ResourceNotFoundError(f"Workspace '{workspace_id}' not found")
        if project_id is not None:
            authorize_workspace_access(ctx, ws, write=False)
            proj = self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.EDITOR)
            if proj.workspace_id != workspace_id:
                raise AuthorizationError("Project does not belong to this workspace")
            if proj.archived:
                raise AuthorizationError("Project is archived")
            if model_id == "default" and self._models is not None:
                project_models = self._models.list_models(ctx, project_id=project_id)
                if project_models:
                    model_id = project_models[0].model_id
        else:
            authorize_workspace_access(ctx, ws, write=True)
        if permission_mode not in {"ask", "auto", "allow"}:
            raise ValueError(f"Unsupported permission_mode: {permission_mode!r}")

        conv_id = f"conv_{uuid.uuid4().hex[:20]}"
        branch_id = f"br_{uuid.uuid4().hex[:20]}"
        thread_id = f"th_{uuid.uuid4().hex[:20]}"
        conv = Conversation(
            conversation_id=conv_id,
            tenant_id=ctx.tenant_id,
            workspace_id=ws.workspace_id,
            project_id=project_id,
            owner_principal_id=ctx.principal_id,
            title=title.strip() or "New Conversation",
            default_branch_id=branch_id,
            model_id=model_id,
            permission_mode=permission_mode,
            memory_policy=memory_policy or MemoryPolicy(),
        )
        branch = Branch(
            branch_id=branch_id,
            conversation_id=conv_id,
            tenant_id=ctx.tenant_id,
            name="main",
            runtime_thread_id=thread_id,
            is_default=True,
        )
        created_conv, created_branch = self._conversations.create_conversation(ctx, conv, branch)
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action="conversation.create",
                resource_type="conversation",
                resource_id=created_conv.conversation_id,
                outcome=AuditOutcome.ALLOW,
            ),
        )
        return created_conv, created_branch

    def list_conversations(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        limit: int = 50,
        include_archived: bool = False,
    ) -> list[Conversation]:
        if workspace_id is not None:
            ws = self._workspaces.get_workspace(ctx, workspace_id)
            if ws is None:
                raise ResourceNotFoundError(f"Workspace '{workspace_id}' not found")
            authorize_workspace_access(ctx, ws, write=False)
        return self._conversations.list_conversations(
            ctx,
            workspace_id=workspace_id,
            limit=limit,
            include_archived=include_archived,
        )

    def get_conversation(self, ctx: TenantContext, conversation_id: str) -> tuple[Conversation, list[Branch]]:
        conv = self._conversations.get_conversation(ctx, conversation_id)
        if conv is None:
            raise ResourceNotFoundError(f"Conversation '{conversation_id}' not found")
        ws = self._workspaces.get_workspace(ctx, conv.workspace_id)
        if ws is None:
            raise ResourceNotFoundError(f"Workspace '{conv.workspace_id}' not found")
        authorize_workspace_access(ctx, ws, write=False)
        if conv.project_id is not None and self._tenancy.get_project(ctx, conv.project_id).workspace_id != ws.workspace_id:
            raise AuthorizationError("Project does not belong to this workspace")
        return conv, self._conversations.list_branches(ctx, conv.conversation_id)

    def update_conversation_memory_policy(
        self,
        ctx: TenantContext,
        conversation_id: str,
        policy: MemoryPolicy,
    ) -> Conversation:
        conv, _ = self.get_conversation(ctx, conversation_id)
        if conv.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Only the conversation owner can update memory policy")
        updated = self._conversations.update_conversation_memory_policy(ctx, conv.conversation_id, policy)
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action="conversation.update_memory_policy",
                resource_type="conversation",
                resource_id=conv.conversation_id,
                outcome=AuditOutcome.ALLOW,
                metadata={
                    "global_read": policy.global_read,
                    "global_write": policy.global_write,
                    "archive_recall": policy.archive_recall,
                    "project_memory": policy.project_memory,
                },
            ),
        )
        return updated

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
        conv, _ = self.get_conversation(ctx, conversation_id)
        if conv.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Only the conversation owner can update this conversation")
        clean_title: str | None = None
        if title is not None:
            clean_title = title.strip()
            if not clean_title:
                raise ValueError("Conversation title cannot be empty")
            clean_title = clean_title[:120]
        if update_project_id and project_id is not None:
            proj = self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.EDITOR)
            if proj.workspace_id != conv.workspace_id:
                raise AuthorizationError("Project does not belong to this workspace")
            if proj.archived:
                raise AuthorizationError("Project is archived")
        if status is not None and status not in {"active", "archived"}:
            raise ValueError(f"Unsupported conversation status: {status!r}")
        updated = self._conversations.update_conversation(
            ctx,
            conv.conversation_id,
            title=clean_title,
            project_id=project_id,
            update_project_id=update_project_id,
            status=status,
        )
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action="conversation.update",
                resource_type="conversation",
                resource_id=conv.conversation_id,
                outcome=AuditOutcome.ALLOW,
                metadata={
                    "title_updated": clean_title is not None,
                    "project_updated": update_project_id,
                    "status": updated.status,
                },
            ),
        )
        return updated

    def delete_conversation(self, ctx: TenantContext, conversation_id: str) -> None:
        conv, _ = self.get_conversation(ctx, conversation_id)
        if conv.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Only the conversation owner can delete this conversation")
        self._conversations.delete_conversation(ctx, conv.conversation_id)
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action="conversation.delete",
                resource_type="conversation",
                resource_id=conv.conversation_id,
                outcome=AuditOutcome.ALLOW,
            ),
        )

    def _generate_and_apply_core_title(
        self,
        ctx: TenantContext,
        *,
        conversation_id: str,
        expected_title: str,
        thread_id: str,
        user_request: str,
        model_id: str,
        settings: Any,
        summary_request: Any = None,
        session_store: Any = None,
    ) -> str | None:
        try:
            summary = generate_core_conversation_title(
                thread_id=thread_id,
                user_request=user_request,
                model_id=model_id,
                settings=settings,
                summary_request=summary_request,
            )
            if not summary:
                return None
            latest = self._conversations.get_conversation(ctx, conversation_id)
            if latest is None:
                return None
            if latest.title != expected_title or summary == latest.title:
                return None
            self._conversations.update_conversation_title(ctx, conversation_id, summary)
            if session_store is not None:
                try:
                    session_store.set_summary_if_empty(thread_id, summary)
                except Exception:  # noqa: BLE001
                    pass
            return summary
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "conversation.core_summary_failed",
                conversation_id=conversation_id,
                error_type=type(exc).__name__,
            )
            return None

    def graph_nodes(self, ctx: TenantContext, conversation_id: str) -> list[GraphNode]:
        self.get_conversation(ctx, conversation_id)
        return self._conversations.graph_nodes(ctx, conversation_id)

    def _reference_scope(self, ctx: TenantContext, target: str, sources: Sequence[str]) -> dict[str, Branch]:
        if not sources or target in sources or len(set(sources)) != len(sources):
            raise ValueError("Select distinct source branches")
        branch = self._conversations.get_branch(ctx, target)
        if branch is None:
            raise ResourceNotFoundError("Target unavailable")
        conv, branches = self.get_conversation(ctx, branch.conversation_id)
        authorize_workspace_access(ctx, self._tenancy.get_workspace(ctx, conv.workspace_id), write=True)
        if conv.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Cannot change this conversation")
        by_id = {b.branch_id: b for b in branches}
        if any(key not in by_id for key in sources):
            raise ResourceNotFoundError("Source unavailable")
        return by_id

    def compare_branches(self, ctx: TenantContext, target: str, sources: Sequence[str]) -> dict[str, Any]:
        branches = self._reference_scope(ctx, target, sources)
        heads: dict[str, MessageNode] = {}
        versions: dict[str, set[str]] = {}
        for key in (target, *sources):
            messages = self._conversations.list_messages(ctx, key, limit=1)
            if not messages:
                raise RunConflictError("Empty branch")
            heads[key] = messages[0]
            for path, file_id in (messages[0].file_snapshot or {}).items():
                versions.setdefault(path, set()).add(file_id)

        def preview(key: str) -> dict[str, Any]:
            return {"branch_id": key, "name": branches[key].name, "content": heads[key].content,
                    "files": sorted(heads[key].file_snapshot or {})}

        return {
            "target": preview(target), "sources": [preview(key) for key in sources],
            "conflicts": sorted(path for path, ids in versions.items() if len(ids) > 1),
            "revision": {"target_head": heads[target].node_id,
                         "sources": {key: heads[key].node_id for key in sources}},
        }

    def commit_reference(
        self, ctx: TenantContext, target: str, target_head: str, sources: Mapping[str, str],
    ) -> MessageNode:
        branches = self._reference_scope(ctx, target, list(sources))
        revision = json.dumps([ctx.tenant_id, target, target_head, sorted(sources.items())])
        node_id = "ref_" + hashlib.sha256(revision.encode()).hexdigest()
        latest = self._conversations.list_messages(ctx, target, limit=1)
        if not latest:
            raise RunConflictError("Empty branch")
        return self._conversations.append_message(ctx, MessageNode(
            node_id=node_id, tenant_id=ctx.tenant_id, conversation_id=branches[target].conversation_id,
            branch_id=target, parent_node_id=target_head, role="system", source_heads=sources,
            content="引用分支", file_snapshot=latest[0].file_snapshot,
        ))

    def _convergence_repo(self) -> BranchConvergenceRepositoryPort:
        if self._branch_convergences is None:
            raise RuntimeError("Branch convergence repository unavailable")
        return self._branch_convergences

    def prepare_convergence(
        self,
        ctx: TenantContext,
        *,
        target_branch_id: str,
        source_branch_ids: Sequence[str],
        mode: str = "synthesis",
        summary: str = "",
    ) -> dict[str, Any]:
        clean_sources = list(dict.fromkeys(s for s in source_branch_ids if s and s != target_branch_id))
        if not clean_sources:
            raise ValueError("At least one distinct source branch is required")
        branches = self._reference_scope(ctx, target_branch_id, clean_sources)
        target_msgs = self._conversations.list_messages(ctx, target_branch_id, limit=1)
        if not target_msgs:
            raise RunConflictError("Target branch is empty")
        target_head = target_msgs[0]
        source_heads: dict[str, MessageNode] = {}
        for sid in clean_sources:
            s_msgs = self._conversations.list_messages(ctx, sid, limit=1)
            if not s_msgs:
                raise RunConflictError(f"Source branch '{sid}' is empty")
            source_heads[sid] = s_msgs[0]
        return prepare_branch_convergence_record(
            self._convergence_repo(),
            ctx,
            conversation_id=branches[target_branch_id].conversation_id,
            target_branch=branches[target_branch_id],
            target_head=target_head,
            source_branches=[branches[sid] for sid in clean_sources],
            source_heads=source_heads,
            mode=mode,
            summary=summary,
        )

    def commit_convergence(
        self,
        ctx: TenantContext,
        *,
        target_branch_id: str,
        convergence_id: str,
        summary: str = "",
        conflict_resolutions: Mapping[str, str] | None = None,
        calling_run_id: str | None = None,
    ) -> dict[str, Any]:
        repo = self._convergence_repo()
        rec = repo.get(ctx, convergence_id)
        if rec is None or rec["target_branch_id"] != target_branch_id:
            raise ResourceNotFoundError(f"Convergence '{convergence_id}' not found")
        if rec["status"] == "committed":
            return {
                "convergence_id": convergence_id,
                "status": "committed",
                "mode": rec["mode"],
                "commit_node_id": rec["commit_node_id"],
                "source_heads": dict(rec["source_heads"] or {}),
                "file_plan": dict(rec["file_plan"] or {}),
            }
        if rec["status"] != "prepared":
            raise RunConflictError(f"Convergence '{convergence_id}' is {rec['status']}")

        source_heads: dict[str, str] = dict(rec["source_heads"] or {})
        branches = self._reference_scope(ctx, target_branch_id, list(source_heads.keys()))

        # Concurrency check: verify target head and every source head are unchanged since Prepare.
        cur_target = self._conversations.list_messages(ctx, target_branch_id, limit=1)
        if not cur_target or cur_target[0].node_id != rec["target_head_node_id"]:
            repo.mark_status(ctx, convergence_id, status="stale")
            raise RunConflictError("Target branch head changed since prepare; please re-prepare")
        for sid, expected_head in source_heads.items():
            cur_src = self._conversations.list_messages(ctx, sid, limit=1)
            if not cur_src or cur_src[0].node_id != expected_head:
                repo.mark_status(ctx, convergence_id, status="stale")
                raise RunConflictError(f"Source branch '{sid}' head changed since prepare; please re-prepare")

        conflicts = list(rec["conflicts"] or [])
        base_plan = dict(rec["file_plan"] or {})
        final_plan, unresolved = resolve_conflicts_into_file_plan(
            base_plan=base_plan,
            conflicts=conflicts,
            conflict_resolutions=conflict_resolutions or {},
        )
        if unresolved and rec["mode"] in {"adopt", "apply"}:
            raise RunConflictError(f"Unresolved file conflicts: {', '.join(unresolved)}")

        # Apply file snapshot to target branch sandbox workspace when mutating files.
        if rec["mode"] in {"adopt", "apply"}:
            root = self._workspace_sandbox_root(ctx.tenant_id, target_branch_id)
            self._files.apply_snapshot(ctx, root, final_plan)

        effective_summary = summary.strip() or str(rec["summary"] or "").strip() or f"分支收束（{rec['mode']}）"
        node_id = deterministic_convergence_node_id(ctx.tenant_id, target_branch_id, convergence_id)
        node = self._conversations.append_message(
            ctx,
            MessageNode(
                node_id=node_id,
                tenant_id=ctx.tenant_id,
                conversation_id=branches[target_branch_id].conversation_id,
                branch_id=target_branch_id,
                parent_node_id=rec["target_head_node_id"],
                role="system",
                run_id=calling_run_id,
                source_heads=source_heads,
                content=effective_summary,
                file_snapshot=final_plan,
            ),
        )
        repo.mark_status(
            ctx,
            convergence_id,
            status="committed",
            commit_node_id=node.node_id,
            summary=effective_summary,
            file_plan=final_plan,
        )
        return {
            "convergence_id": convergence_id,
            "status": "committed",
            "mode": rec["mode"],
            "commit_node_id": node.node_id,
            "source_heads": source_heads,
            "file_plan": final_plan,
        }

    def list_convergences(self, ctx: TenantContext, branch_id: str) -> list[dict[str, Any]]:
        branch = self._conversations.get_branch(ctx, branch_id)
        if branch is None:
            raise ResourceNotFoundError(f"Branch '{branch_id}' not found")
        self.get_conversation(ctx, branch.conversation_id)
        return self._convergence_repo().list_for_branch(ctx, target_branch_id=branch_id)

    def update_branch(
        self, ctx: TenantContext, branch_id: str, *, name: str | None, archived: bool | None,
    ) -> Branch:
        branch = self._conversations.get_branch(ctx, branch_id)
        if branch is None:
            raise ResourceNotFoundError("Branch unavailable")
        conv, _ = self.get_conversation(ctx, branch.conversation_id)
        authorize_workspace_access(ctx, self._tenancy.get_workspace(ctx, conv.workspace_id), write=True)
        if conv.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Cannot change this branch")
        if (name is None and archived is None) or (name is not None and not name.strip()):
            raise ValueError("Missing branch changes")
        return self._conversations.update_branch(
            ctx, branch_id, name=name.strip() if name else None, archived=archived,
        )

    def fork_branch(self, ctx: TenantContext, branch_id: str, node_id: str, name: str) -> Branch:
        lineage = self.list_messages(ctx, branch_id)
        node = next((m for m in lineage if m.node_id == node_id and m.role in {"user", "assistant"}), None)
        if node is None:
            raise ResourceNotFoundError("Message not on this branch")
        conv, _branches = self.get_conversation(ctx, node.conversation_id)
        authorize_workspace_access(ctx, self._tenancy.get_workspace(ctx, conv.workspace_id), write=True)
        if conv.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Cannot fork this conversation")
        branch = Branch(
            branch_id=f"br_{uuid.uuid4().hex[:20]}", conversation_id=conv.conversation_id,
            tenant_id=ctx.tenant_id, name=name.strip() or "新分支",
            runtime_thread_id=f"th_{uuid.uuid4().hex[:20]}", parent_branch_id=branch_id,
            fork_from_node_id=node_id, head_node_id=node_id,
        )
        root = self._workspace_sandbox_root(ctx.tenant_id, branch.branch_id)
        try:
            self._files.restore_snapshot(ctx, root, node.file_snapshot or {})
            return self._conversations.create_branch(ctx, branch)
        except Exception:
            shutil.rmtree(root, ignore_errors=True)
            raise

    def list_messages(self, ctx: TenantContext, branch_id: str) -> list[MessageNode]:
        branch = self._conversations.get_branch(ctx, branch_id)
        if branch is None:
            raise ResourceNotFoundError(f"Branch '{branch_id}' not found")
        self.get_conversation(ctx, branch.conversation_id)
        return self._conversations.list_messages(ctx, branch.branch_id)

    def get_run(self, ctx: TenantContext, run_id: str) -> RunRecord:
        run = self._runs.get_run(ctx, run_id)
        if run is None:
            raise ResourceNotFoundError(f"Run '{run_id}' not found")
        self.get_conversation(ctx, run.conversation_id)
        return run

    def resolve_run_knowledge_spaces(self, ctx: TenantContext, run: RunRecord) -> tuple[str, ...]:
        """Resolve the authorized knowledge spaces for a run (explicit constraint or default Base + project)."""
        if not self._knowledge:
            return ()
        conv, _ = self.get_conversation(ctx, run.conversation_id)
        memory_policy = self._memory_policy_resolver(ctx, conv) if self._memory_policy_resolver else MemoryPolicy()
        try:
            resolved = resolve_knowledge_scope(
                service=self._knowledge,
                ctx=ctx,
                explicit_space_id=run.knowledge_space_id,
                memory_policy=memory_policy,
                project_id=conv.project_id,
                project_space_resolver=self._project_space_resolver,
            )
            return resolved.spaces
        except (AuthorizationError, ResourceNotFoundError):
            return ()

    def list_runs_for_branch(self, ctx: TenantContext, branch_id: str) -> list[RunRecord]:
        branch = self._conversations.get_branch(ctx, branch_id)
        if branch is None:
            raise ResourceNotFoundError(f"Branch '{branch_id}' not found")
        self.get_conversation(ctx, branch.conversation_id)
        return self._runs.list_runs_for_branch(ctx, branch_id)

    def list_run_events(
        self,
        ctx: TenantContext,
        run_id: str,
        *,
        after_sequence: int = 0,
        limit: int = 500,
    ) -> list[PresentationEvent]:
        self.get_run(ctx, run_id)
        return self._runs.list_events(ctx, run_id, after_sequence=after_sequence, limit=limit)

    def start_run(
        self,
        ctx: TenantContext,
        *,
        branch_id: str,
        prompt: str,
        attachment_ids: Sequence[str] = (),
        model_id: str | None = None,
        permission_mode: str | None = None,
        reasoning_effort: str | None = None,
        knowledge_space_id: str | None = None,
    ) -> RunRecord:
        clean_prompt = prompt.strip()
        if not clean_prompt and not attachment_ids:
            raise ValueError("Prompt or attachments required")
        branch = self._conversations.get_branch(ctx, branch_id)
        if branch is None:
            raise ResourceNotFoundError(f"Branch '{branch_id}' not found")
        conv, _branches = self.get_conversation(ctx, branch.conversation_id)

        if ctx.principal_id != conv.owner_principal_id:
            raise AuthorizationError("Only the conversation owner can start a private run")
        effective_model = model_id or conv.model_id
        options = self.list_models(ctx, conv.project_id)
        if effective_model == "default" and options:
            effective_model = options[0].model_id
        if effective_model not in {option.model_id for option in options}:
            raise ValueError("Model is not configured")
        effective_perm = permission_mode or conv.permission_mode
        if effective_perm not in {"ask", "auto", "allow"}:
            raise ValueError(f"Unsupported permission_mode: {effective_perm!r}")
        effective_effort = reasoning_effort or "default"
        if effective_effort not in {"default", "quick", "think", "deep"}:
            raise ValueError(f"Unsupported reasoning_effort: {effective_effort!r}")

        if knowledge_space_id is not None:
            if not self._knowledge or not self._resolve_context:
                raise ValueError("Knowledge access not configured")
            if knowledge_space_id != "base":
                self._knowledge.index.require_space(ctx, knowledge_space_id)
        skill_versions = (
            self._skill_service.resolve_active_skill_pins(ctx, project_id=conv.project_id)
            if self._skill_service is not None
            else {pin.skill_id: pin.version for pin in self._builtin_skills}
        )
        run_id = f"run_{uuid.uuid4().hex[:20]}"
        run = RunRecord(
            run_id=run_id,
            tenant_id=ctx.tenant_id,
            principal_id=ctx.principal_id,
            conversation_id=conv.conversation_id,
            branch_id=branch.branch_id,
            runtime_thread_id=branch.runtime_thread_id,
            status=PlatformRunStatus.QUEUED,
            model_id=effective_model,
            permission_mode=effective_perm,
            reasoning_effort=effective_effort,
            knowledge_space_id=knowledge_space_id,
            skill_versions=skill_versions,
            prompt_text=clean_prompt,
        )
        created_run = self._runs.create_run(ctx, run)

        try:
            # The previous turn could have committed a new head during model resolution.
            branch = self._conversations.get_branch(ctx, branch_id)
            if branch is None:
                raise ResourceNotFoundError("Branch no longer available")
            sandbox_root = self._workspace_sandbox_root(ctx.tenant_id, branch.branch_id)
            effective_attachment_ids = list(attachment_ids)
            if conv.project_id:
                for pfid in self._files.list_project_file_ids(ctx, conv.project_id):
                    if pfid not in effective_attachment_ids:
                        effective_attachment_ids.append(pfid)
            attachment_refs, hashes = self._files.materialize_attachments_to_workspace(
                ctx,
                workspace_id=conv.workspace_id,
                attachment_ids=effective_attachment_ids,
                sandbox_workspace_root=sandbox_root,
            )

            # Auto-title new conversations and newly forked branches using Core's redacted fallback;
            # Core's session summary model call refines the title asynchronously during execution.
            if conv.title in _DEFAULT_CONVERSATION_TITLES and clean_prompt:
                initial_title = fallback_conversation_title(clean_prompt) or clean_prompt[:48]
                self._conversations.update_conversation_title(ctx, conv.conversation_id, initial_title)
            if not branch.is_default and branch.name == "新分支" and clean_prompt:
                branch_title = fallback_conversation_title(clean_prompt) or clean_prompt[:32]
                self._conversations.update_branch(ctx, branch.branch_id, name=branch_title, archived=None)

            previous = self._conversations.list_messages(ctx, branch_id, limit=1)
            snapshot = dict(previous[0].file_snapshot or {}) if previous else {}
            snapshot.update({f"files/{a.filename}": a.file_id for a in attachment_refs})
            user_msg = MessageNode(
                node_id=f"msg_{uuid.uuid4().hex[:20]}",
                conversation_id=conv.conversation_id,
                branch_id=branch.branch_id,
                tenant_id=ctx.tenant_id,
                parent_node_id=branch.head_node_id,
                role="user",
                content=clean_prompt,
                attachments=attachment_refs,
                file_snapshot={key: value for key, value in snapshot.items() if key in hashes},
                run_id=run_id,
            )
            self._conversations.append_message(ctx, user_msg)

            self._dispatch(self._ref(created_run))
        except Exception:
            self._runs.update_run_state(
                ctx, run_id, status=PlatformRunStatus.FAILED, error_message=RUN_FAILURE_MESSAGE, completed=True, expected=created_run,
            )
            raise
        return created_run

    def submit_command(
        self,
        ctx: TenantContext,
        *,
        run_id: str,
        command_type: RunCommandType,
        idempotency_key: str,
        payload: Mapping[str, Any] | None = None,
    ) -> RunCommand:
        run = self.get_run(ctx, run_id)
        if run.principal_id != ctx.principal_id:
            raise AuthorizationError("Only the run owner can control this run")

        # Only persist structured control data. Form submissions use the non-persisted channel.
        data = dict(payload or {})
        allowed = {
            RunCommandType.STEER: {"text"},
            RunCommandType.FOLLOW_UP: {"text"},
            RunCommandType.APPROVE_TOOL: {"tool_call_id"},
            RunCommandType.REJECT_TOOL: {"tool_call_id", "message"},
            RunCommandType.DECIDE_TOOLS: {"decisions"},
            RunCommandType.PAUSE: set(),
            RunCommandType.CANCEL: set(),
            RunCommandType.CONTINUE: set(),
        }
        if command_type not in allowed or data.keys() - allowed[command_type]:
            raise ValueError("Invalid control payload")
        if command_type is RunCommandType.DECIDE_TOOLS:
            decisions = data.get("decisions")
            if not isinstance(decisions, list) or not decisions or any(
                not isinstance(item, dict)
                or item.keys() - {"decision", "message", "tool_call_id"}
                or not all(isinstance(v, str) for v in item.values())
                or not item.get("tool_call_id")
                or item.get("decision") not in ("approve", "reject")
                for item in decisions
            ):
                raise ValueError("Invalid tool decisions")
        elif not all(isinstance(value, str) for value in data.values()):
            raise ValueError("Invalid control value")

        if command_type in {RunCommandType.STEER, RunCommandType.FOLLOW_UP} and not data.get("text", "").strip():
            raise ValueError("Control command requires non-empty text")
        if command_type in {RunCommandType.APPROVE_TOOL, RunCommandType.REJECT_TOOL} and not data.get("tool_call_id"):
            raise ValueError("Approval requires a tool call ID")
        if not idempotency_key.strip():
            raise ValueError("Missing idempotency key")

        cmd = RunCommand(
            command_id=f"cmd_{uuid.uuid4().hex[:20]}",
            run_id=run.run_id,
            tenant_id=ctx.tenant_id,
            principal_id=ctx.principal_id,
            idempotency_key=idempotency_key.strip(),
            command_type=command_type,
            payload=data,
        )
        stored, created = self._runs.record_command(ctx, cmd)
        if not created:
            if stored.command_type != command_type or stored.payload != data or stored.status == "failed":
                raise RunConflictError("Command key already used or rejected")
            return stored

        def conflict() -> Never:
            self._runs.mark_command_processed(ctx, stored.command_id, status="failed")
            raise RunConflictError("Command does not match the current run state")

        if run.completed_at is not None:
            conflict()
        if command_type is RunCommandType.CANCEL:
            if run.status is PlatformRunStatus.RUNNING:
                return stored
            elif run.status in {PlatformRunStatus.PAUSED, PlatformRunStatus.WAITING_INPUT,
                                PlatformRunStatus.WAITING_APPROVAL, PlatformRunStatus.QUEUED}:
                if self._runs.update_run_state(
                    ctx, run.run_id, status=PlatformRunStatus.CANCELLED, completed=True, expected=run,
                ) is None:
                    conflict()
            else:
                conflict()
            self._runs.mark_command_processed(ctx, stored.command_id)
            return stored

        if command_type in {RunCommandType.PAUSE, RunCommandType.STEER, RunCommandType.FOLLOW_UP}:
            if run.status is not PlatformRunStatus.RUNNING:
                conflict()
            return stored

        if command_type is RunCommandType.CONTINUE:
            if run.status is not PlatformRunStatus.PAUSED:
                conflict()
        else:
            pending = (run.pending_interaction or {}).get("pending_tool_calls", [])
            pending_ids = {item["tool_call_id"] for item in pending}
            requested = [item["tool_call_id"] for item in data.get("decisions", [data])]
            if run.status is not PlatformRunStatus.WAITING_APPROVAL or not set(requested) <= pending_ids:
                conflict()
            if command_type is RunCommandType.DECIDE_TOOLS and (
                len(requested) != len(pending_ids) or set(requested) != pending_ids
            ):
                conflict()

        # Resume commands (approve_tool, reject_tool, decide_tools, continue)
        self._queue_resume(ctx=ctx, run=run, command_id=stored.command_id)
        return stored

    def _queue_resume(
        self, *, ctx: TenantContext, run: RunRecord, command_id: str = "",
        form: dict[str, Any] | None = None,
    ) -> None:
        claimed = self._runs.update_run_state(
            ctx, run.run_id, status=PlatformRunStatus.RECOVERING, expected=run,
        )
        if claimed is None:
            if command_id:
                self._runs.mark_command_processed(ctx, command_id, status="failed")
            raise RunConflictError("This interaction has already changed")
        try:
            if form is not None:
                self._vault.put_secret(self._input_path(claimed), form)
            self._dispatch(self._ref(claimed, command_id))
        except Exception:
            restored = self._runs.update_run_state(
                ctx, run.run_id, status=run.status, pending_interaction=run.pending_interaction,
                expected=claimed,
            )
            if restored and form is not None:
                self._vault.delete_secret(self._input_path(claimed))
            raise

    def submit_human_input_secure(
        self,
        ctx: TenantContext,
        *,
        run_id: str,
        values: Mapping[str, Any],
        secrets: Mapping[str, str] | None = None,
    ) -> None:
        """Resume a human-input interrupt without persisting secret values.

        Secret fields travel separately to Core's SecretStore; they are never written
        to run_commands, chat messages, audit metadata, or the ordinary run event stream.
        """
        run = self.get_run(ctx, run_id)
        if run.principal_id != ctx.principal_id:
            raise AuthorizationError("Only the run owner can submit input for this run")
        if run.status is not PlatformRunStatus.WAITING_INPUT:
            raise ValueError("Run is not waiting for human input")

        secret_map = {str(key): str(value) for key, value in (secrets or {}).items()}
        prompt = (run.pending_interaction or {}).get("prompt") or {}
        fields = prompt.get("fields") or []
        secret_ids = {f["id"] for f in fields if f["type"] == "secret"}
        public_ids = {f["id"] for f in fields if f["type"] != "secret"}
        if secret_map.keys() - secret_ids or values.keys() - public_ids or secret_ids & public_ids:
            raise ValueError("Input fields do not match the pending form")
        validate_human_input_values({**values, **secret_map}, prompt)

        self._queue_resume(
            ctx=ctx,
            run=run,
            form={"values": dict(values), "secrets": secret_map},
        )
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action="run.human_input",
                resource_type="run",
                resource_id=run.run_id,
                outcome=AuditOutcome.ALLOW,
                metadata={"secret_fields": sorted(secret_map)},
            ),
        )

    @staticmethod
    def _build_resume_action(
        command_type: RunCommandType,
        payload: Mapping[str, Any],
    ) -> Callable[[ScopedAgentRunner], RunResult]:
        if command_type is RunCommandType.APPROVE_TOOL:
            tcid = str(payload.get("tool_call_id") or "")
            return lambda r: r.approve_tool(tcid)
        if command_type is RunCommandType.REJECT_TOOL:
            tcid = str(payload.get("tool_call_id") or "")
            msg = payload.get("message")
            return lambda r: r.reject_tool(tcid, str(msg) if msg else None)
        if command_type is RunCommandType.DECIDE_TOOLS:
            decisions = list(payload.get("decisions") or [])
            return lambda r: r.decide_tools(decisions)
        if command_type is RunCommandType.CONTINUE:
            return lambda r: r.continue_run()
        raise ValueError(f"Unsupported resume command: {command_type}")

    def deliver_controls(self, ctx: TenantContext, runner: ScopedAgentRunner) -> None:
        for cmd in self._runs.controls(ctx, runner.scope.run_id):
            if cmd.command_type is RunCommandType.CANCEL:
                runner.request_cancel()
            elif cmd.command_type is RunCommandType.PAUSE:
                runner.request_pause()
            elif cmd.command_type is RunCommandType.STEER:
                runner.steer(cmd.payload["text"])
            elif cmd.command_type is RunCommandType.FOLLOW_UP:
                runner.follow_up(cmd.payload["text"])
            self._runs.mark_command_processed(ctx, cmd.command_id)

    def execute_turn(
        self, ctx: TenantContext, ref: dict[str, str], monitor: Callable[[ScopedAgentRunner], Any],
    ) -> None:
        from packages.platform_core.application.file_service import snapshot_workspace_files_hashes

        run = self.get_run(ctx, ref["run"])
        if run.principal_id != ctx.principal_id or run.updated_at.isoformat() != ref["revision"]:
            return
        if run.status not in (PlatformRunStatus.QUEUED, PlatformRunStatus.RECOVERING):
            return
        command_id = ref["command"] or None
        initial_seq = self._runs.get_last_sequence(ctx, run.run_id)
        sink = _CoalescingRunEventSink(
            ctx=ctx,
            run_id=run.run_id,
            conversation_id=run.conversation_id,
            branch_id=run.branch_id,
            runs=self._runs,
            event_bus=self._bus,
            initial_sequence=initial_seq,
        )
        runner: ScopedAgentRunner | None = None
        connector_providers: list[ConnectorCapabilityProvider] = []
        try:
            if self._runs.update_run_state(
                ctx, run.run_id, status=PlatformRunStatus.PREPARING, started=True, expected=run,
            ) is None:
                return
            conv, branches = self.get_conversation(ctx, run.conversation_id)
            branch = next(b for b in branches if b.branch_id == run.branch_id)
            ws = self._tenancy.get_workspace(ctx, conv.workspace_id)
            authorize_workspace_access(ctx, ws, write=True)
            if conv.owner_principal_id != ctx.principal_id or branch.runtime_thread_id != run.runtime_thread_id:
                raise AuthorizationError("Invalid execution scope")
            sandbox_root = self._workspace_sandbox_root(ctx.tenant_id, branch.branch_id)
            if self._skill_service is not None:
                pins = self._skill_service.materialize_pinned_skills(ctx, run.skill_versions)
            else:
                pins = tuple(
                    pin for pin in self._builtin_skills if run.skill_versions.get(pin.skill_id) == pin.version
                )
                if len(pins) != len(run.skill_versions):
                    raise AuthorizationError("Pinned skill version unavailable")
            first_turn_prompt: str | None = None
            if run.status is PlatformRunStatus.QUEUED:
                message = self._runs.input_message(ctx, run.run_id)
                if branch.is_default and message.parent_node_id is None and run.prompt_text.strip():
                    first_turn_prompt = run.prompt_text.strip()
                prompt = run.prompt_text
                if message.attachments:
                    listed = "\n".join(
                        f"- files/{a.filename} ({a.content_type}, {a.size_bytes} bytes)" for a in message.attachments
                    )
                    prompt += f"\n\n[Attached files available in workspace]:\n{listed}"
                action = lambda r: r.invoke(prompt)
            elif command_id:
                cmd = self._runs.get_command(ctx, run.run_id, command_id)
                action = self._build_resume_action(cmd.command_type, cmd.payload)
            else:
                path = self._input_path(run)
                form = self._vault.get_secret(path)
                if form is None:
                    raise ValueError("Missing form")
                self._vault.delete_secret(path)
                action = lambda r: r.submit_human_input(form["values"], secrets=form["secrets"] or None)
            lease_provider = self._lease_provider_factory(ctx) if self._lease_provider_factory else None
            factory = PlatformRunnerFactory(
                runtime_data_dir=self._runtime_data_dir,
                lease_provider=lease_provider,
                owner_id=f"agent-worker-{run.run_id}",
            )
            memory_policy = (
                self._memory_policy_resolver(ctx, conv) if self._memory_policy_resolver else conv.memory_policy
            )
            from packages.platform_core.domain.rbac import AuthorizationResolver
            from packages.platform_core.domain.scope import (
                ExecutionAuthContext,
                ExecutionSource,
                ResourceScope,
            )

            proj_member = None
            if conv.project_id:
                proj_member = self._tenancy.get_project_member(ctx, conv.project_id, ctx.principal_id)
                if proj_member is None:
                    raise AuthorizationError("Project membership revoked; cannot execute run in this project")
                res_scope = ResourceScope.project(ctx.tenant_id, conv.project_id, owner_principal_id=conv.owner_principal_id)
            else:
                res_scope = ResourceScope.personal(ctx.tenant_id, conv.owner_principal_id)
            org_pol = self._policy_service.get_org_policy(ctx) if self._policy_service is not None else None
            proj_pol = (
                self._policy_service.get_project_policy(ctx, conv.project_id)
                if (self._policy_service is not None and conv.project_id)
                else None
            )
            exec_auth = ExecutionAuthContext(
                tenant_id=ctx.tenant_id,
                initiator_principal_id=ctx.principal_id,
                executor_principal_id=ctx.principal_id,
                resource_scope=res_scope,
                execution_source=ExecutionSource.CHAT,
                conversation_id=conv.conversation_id,
                permission_mode=run.permission_mode,
            )
            envelope = AuthorizationResolver.resolve_effective_envelope(
                ctx,
                execution_ctx=exec_auth,
                project_membership=proj_member,
                org_policy=org_pol,
                project_policy=proj_pol,
            )
            if (
                envelope.allowed_model_ids is not None
                and run.model_id
                and run.model_id != "default"
                and run.model_id not in envelope.allowed_model_ids
            ):
                raise AuthorizationError(f"Model '{run.model_id}' is not allowed by organization/project security policy")

            scope = RuntimeScope(
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                workspace_id=conv.workspace_id,
                conversation_id=conv.conversation_id,
                branch_id=branch.branch_id,
                runtime_thread_id=branch.runtime_thread_id,
                run_id=run.run_id,
                workspace_root=sandbox_root,
                sandbox_mode="restricted",
                permission_mode=run.permission_mode,
                skill_pins=pins,
                memory_policy=memory_policy,
                scope_type=res_scope.scope_type.value,
                project_id=conv.project_id,
                execution_source=ExecutionSource.CHAT.value,
                initiator_principal_id=ctx.principal_id,
                blocked_tool_patterns=tuple(sorted(envelope.blocked_tool_patterns)),
                require_approval_tool_patterns=tuple(sorted(envelope.require_approval_tool_patterns)),
                allowed_model_ids=tuple(sorted(envelope.allowed_model_ids)) if envelope.allowed_model_ids is not None else None,
            )
            model = self._models.build_model(
                run.model_id,
                ctx=ctx,
                project_id=conv.project_id,
                session_id=branch.runtime_thread_id,
                reasoning_effort=run.reasoning_effort,
            )
            checkpointer = self._checkpointer_factory(ctx) if self._checkpointer_factory else None

            if run.knowledge_space_id:
                if not self._knowledge or not self._resolve_context:
                    raise AuthorizationError("Knowledge access unavailable")
                if run.knowledge_space_id != "base":
                    self._knowledge.index.require_space(ctx, run.knowledge_space_id)

            providers: list[DynamicToolCapabilityProvider] = []
            if self._knowledge and self._resolve_context:
                providers.append(
                    KnowledgeRagCapabilityProvider(
                        service=self._knowledge,
                        run=run,
                        resolve_context=self._resolve_context,
                        project_id=conv.project_id,
                        project_space_resolver=self._project_space_resolver,
                    )
                )
            def _resolve_live_memory_policy(live_ctx: TenantContext) -> tuple[MemoryPolicy, str | None]:
                live_conv = self._conversations.get_conversation(live_ctx, conv.conversation_id)
                if live_conv is None:
                    return (
                        MemoryPolicy(
                            global_read=False,
                            global_write=False,
                            archive_recall=False,
                            project_memory=False,
                        ),
                        None,
                    )
                eff = (
                    self._memory_policy_resolver(live_ctx, live_conv)
                    if self._memory_policy_resolver
                    else live_conv.memory_policy
                )
                return eff, live_conv.project_id

            if self._memory and self._resolve_context:
                providers.append(
                    MemoryCapabilityProvider(
                        memory_service=self._memory,
                        resolve_context=self._resolve_context,
                        resolve_live_policy=_resolve_live_memory_policy,
                    )
                )
            if self._web_search_api_key_resolver and self._resolve_context:
                providers.append(
                    WebSearchCapabilityProvider(
                        resolve_context=self._resolve_context,
                        api_key_resolver=self._web_search_api_key_resolver,
                        trust_env=self._web_search_trust_env,
                    )
                )
            if self._connector_service and self._resolve_context:
                connector_providers = build_connector_providers(
                    service=self._connector_service,
                    ctx=ctx,
                    project_id=conv.project_id,
                    resolve_context=self._resolve_context,
                    runs=self._runs,
                    audits=self._audits,
                )
                providers.extend(connector_providers)
            if self._resolve_context and len([b for b in branches if not b.archived]) > 1:
                providers.append(
                    BranchConvergenceCapabilityProvider(
                        run_service=self,
                        conversation_id=conv.conversation_id,
                        target_branch_id=branch.branch_id,
                        resolve_context=self._resolve_context,
                    )
                )
            if self._workflow_service and self._resolve_context:
                providers.append(
                    WorkflowCapabilityProvider(
                        workflow_service=self._workflow_service,
                        workspace_id=conv.workspace_id,
                        project_id=conv.project_id,
                        conversation_id=conv.conversation_id,
                        branch_id=branch.branch_id,
                        resolve_context=self._resolve_context,
                    )
                )
            if self._skill_builder_service and self._resolve_context:
                providers.append(
                    SkillBuilderCapabilityProvider(
                        skill_builder_service=self._skill_builder_service,
                        conversation_id=conv.conversation_id,
                        branch_id=branch.branch_id,
                        resolve_context=self._resolve_context,
                    )
                )
            if self._extra_capability_providers is not None:
                providers.extend(self._extra_capability_providers(ctx, run, scope))

            extra_middleware = (
                [DynamicCapabilityMiddleware(scope=scope, providers=providers)] if providers else None
            )
            dynamic_approval_tools = [
                t
                for provider in providers
                for t in getattr(provider, "approval_tool_names", ())
            ]
            interrupt_on_override: dict[str, Any] | None = None
            if dynamic_approval_tools and scope.permission_mode == "ask":
                from agent.mcp.contracts import host_interrupt_on
                from agent.runtime.permissions import PermissionMode, interrupt_on_for_mode

                interrupt_on_override = {
                    **(interrupt_on_for_mode(PermissionMode.ASK) or {}),
                    **host_interrupt_on(dynamic_approval_tools),
                }
            archive_sink = None
            if self._archive_sink_factory:
                archive_sink = self._archive_sink_factory(ctx)
                if hasattr(archive_sink, "_project_id"):
                    archive_sink._project_id = conv.project_id
                if self._memory is not None and hasattr(archive_sink, "_on_archive_written"):
                    mem_svc = self._memory

                    def _on_archive_committed(rec: Any) -> None:
                        live_pol, live_proj = _resolve_live_memory_policy(ctx)
                        mem_svc.extract_from_archive(ctx, record=rec, policy=live_pol, project_id=live_proj)

                    archive_sink._on_archive_written = _on_archive_committed
            summary_lock = Lock()
            summary_dispatched = False
            expected_summary_title = conv.title
            needs_core_summary = False
            if (
                first_turn_prompt
                and not (conv.title or "").startswith(("群组 · ", "工作流 · "))
                and extract_summary_profile(model.settings) is not None
            ):
                fallback_title = fallback_conversation_title(first_turn_prompt) or first_turn_prompt[:48]
                if conv.title in _DEFAULT_CONVERSATION_TITLES or conv.title == fallback_title:
                    needs_core_summary = True

            def _dispatch_core_summary(summary_request: Any = None) -> None:
                nonlocal summary_dispatched
                if not needs_core_summary or not first_turn_prompt:
                    return
                with summary_lock:
                    if summary_dispatched:
                        return
                    summary_dispatched = True
                active_store = runner.session_store if runner is not None else None
                Thread(
                    target=self._generate_and_apply_core_title,
                    kwargs={
                        "ctx": ctx,
                        "conversation_id": conv.conversation_id,
                        "expected_title": expected_summary_title,
                        "thread_id": branch.runtime_thread_id,
                        "user_request": first_turn_prompt,
                        "model_id": run.model_id,
                        "settings": model.settings,
                        "summary_request": summary_request,
                        "session_store": active_store,
                    },
                    daemon=True,
                ).start()

            runner = factory.create_runner(
                extra_middleware=extra_middleware,
                interrupt_on=interrupt_on_override,
                instructions=model.settings.agent_instructions if model.settings else None,
                scope=scope,
                model=model.client,
                settings=model.settings,
                checkpointer=checkpointer,
                archive_sink=archive_sink,
                event_sink=sink,
                extra_read_only_mounts=self._sandbox_toolchain_mounts,
                sandbox_env_set=self._sandbox_env_set,
                on_session_summary_requested=_dispatch_core_summary if needs_core_summary else None,
            )
            if branch.fork_from_node_id and run.status is PlatformRunStatus.QUEUED and not runner.has_checkpoint():
                history = self._conversations.list_messages(ctx, branch.branch_id)
                if not history or history[-1].node_id != message.node_id:
                    raise RunConflictError("Fork head changed")
                runner.seed_history([(m.node_id, m.role, m.content) for m in history[:-1]])
            baseline_hashes = snapshot_workspace_files_hashes(sandbox_root)
            fencing_token = int(getattr(runner.lease, "fencing_token", 0) or 0) or None
            if (
                self._runs.update_run_state(
                    ctx,
                    run.run_id,
                    status=PlatformRunStatus.RUNNING,
                    claim_fencing_token=fencing_token,
                )
                is None
            ):
                raise RuntimeError("Execution ownership lost (fencing token rejected)")
            with monitor(runner):
                result = action(runner)
            if needs_core_summary and not summary_dispatched:
                _dispatch_core_summary(None)
            if not runner.lease.heartbeat():
                raise RuntimeError("Execution ownership lost")
            sink.flush()

            # Capture any new/modified deliverables in `<workspace>/files/` as versioned Artifacts.
            captured = self._artifacts.capture_workspace_deliverables(
                ctx,
                workspace_id=conv.workspace_id,
                conversation_id=conv.conversation_id,
                branch_id=branch.branch_id,
                run_id=run.run_id,
                sandbox_workspace_root=sandbox_root,
                baseline_hashes=baseline_hashes,
            )
            for art, ver in captured:
                sink.emit_custom(
                    PresentationEventType.ARTIFACT_AVAILABLE,
                    {
                        "artifact_id": art.artifact_id,
                        "filename": art.filename,
                        "content_type": art.content_type,
                        "version_number": ver.version_number,
                        "size_bytes": ver.size_bytes,
                        "has_preview": bool(ver.preview_object_key),
                    },
                )

            final_status = map_run_result_status(result.status)
            pending_interaction: dict[str, Any] | None = None
            if final_status is PlatformRunStatus.WAITING_APPROVAL:
                pending_interaction = {
                    "kind": "approval",
                    "pending_tool_calls": [
                        {
                            "tool_call_id": c.get("toolCallId") or c.get("tool_call_id") or "",
                            "name": c.get("name") or "",
                            "description": approval_summary(c),
                            "risk_level": approval_risk_level(c),
                        }
                        for c in (result.pending_tool_calls or ())
                    ],
                }
            elif final_status is PlatformRunStatus.WAITING_INPUT:
                pending_interaction = {
                    "kind": "human_input",
                    "prompt": result.human_input or {},
                }

            terminal = final_status in {
                PlatformRunStatus.COMPLETED,
                PlatformRunStatus.FAILED,
                PlatformRunStatus.CANCELLED,
            }

            if final_status is PlatformRunStatus.COMPLETED and (result.output or captured):
                source = self._runs.input_message(ctx, run.run_id)
                live_mem_policy, live_proj_id = _resolve_live_memory_policy(ctx)
                if self._memory is not None and live_mem_policy.global_write:
                    source_files = [a.file_id for a in source.attachments]
                    if self._knowledge is not None:
                        allowed = self.resolve_run_knowledge_spaces(ctx, run)
                        if allowed:
                            for hit in self._knowledge.index.sources(ctx, run.run_id, allowed_spaces=allowed):
                                if hit.get("file_id"):
                                    source_files.append(str(hit["file_id"]))
                    try:
                        self._memory.extract_from_turn(
                            ctx,
                            conversation=replace(conv, project_id=live_proj_id, memory_policy=live_mem_policy),
                            branch_id=branch.branch_id,
                            run_id=run.run_id,
                            user_prompt=source.content,
                            source_file_ids=source_files,
                        )
                    except (AuthorizationError, ResourceNotFoundError, ValueError, RuntimeError) as mem_exc:
                        logger.warning("memory.extract_turn_failed", run_id=run.run_id, error=str(mem_exc))
                latest_nodes = self._conversations.list_messages(ctx, branch.branch_id, limit=1)
                latest_head = latest_nodes[0] if latest_nodes else source
                snapshot = dict(latest_head.file_snapshot or source.file_snapshot or {})
                snapshot.update({art.relative_path: ver.file_id for art, ver in captured})
                hashes = snapshot_workspace_files_hashes(sandbox_root)
                assistant_msg = MessageNode(
                    node_id=f"msg_{uuid.uuid4().hex[:20]}",
                    conversation_id=conv.conversation_id,
                    branch_id=branch.branch_id,
                    tenant_id=ctx.tenant_id,
                    parent_node_id=latest_head.node_id,
                    file_snapshot={key: value for key, value in snapshot.items() if key in hashes},
                    role="assistant",
                    content=result.output or "已生成产物文件。",
                    run_id=run.run_id,
                )
                self._conversations.append_message(ctx, assistant_msg, expected_fencing_token=fencing_token)

            # Publish the terminal/interrupt boundary event before exposing the terminal status.
            # Otherwise an SSE reconnect can observe WAITING_APPROVAL/COMPLETED while the event
            # row is still uncommitted, return without a boundary event, and leave the UI active.
            sink.flush_terminal(extra_payload=pending_interaction)
            if (
                self._runs.update_run_state(
                    ctx,
                    run.run_id,
                    status=final_status,
                    output_text=result.output or "",
                    error_message=RUN_FAILURE_MESSAGE if final_status is PlatformRunStatus.FAILED else None,
                    pending_interaction=pending_interaction,
                    completed=terminal,
                    fencing_token=fencing_token,
                )
                is None
            ):
                raise RuntimeError("Execution ownership lost before commit (fencing token rejected)")

            if command_id is not None:
                self._runs.mark_command_processed(ctx, command_id, status="processed")
        except Exception as exc:  # noqa: BLE001 - sanitize all worker failures at this boundary
            logger.error("agent_run.failed", run_id=run.run_id, error_type=type(exc).__name__)
            active_ftok = int(getattr(runner.lease, "fencing_token", 0) or 0) or None if runner is not None else None
            sink.emit_custom(
                PresentationEventType.RUN_COMPLETED,
                {"status": PlatformRunStatus.FAILED.value, "output": "", "error": RUN_FAILURE_MESSAGE},
            )
            self._runs.update_run_state(
                ctx,
                run.run_id,
                status=PlatformRunStatus.FAILED,
                error_message=RUN_FAILURE_MESSAGE,
                completed=True,
                fencing_token=active_ftok,
            )
            if command_id is not None:
                self._runs.mark_command_processed(ctx, command_id, status="failed")
        finally:
            for cp in connector_providers:
                try:
                    cp.close()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("agent_run.connector_close_failed", run_id=run.run_id, error_type=type(exc).__name__)
            if runner is not None:
                try:
                    runner.close()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("agent_run.runner_close_failed", run_id=run.run_id, error_type=type(exc).__name__)

    def execute_workflow_llm_node(
        self,
        ctx: TenantContext,
        *,
        runtime_thread_id: str,
        workflow_run_id: str,
        node_id: str,
        user_prompt: str,
        system_prompt: str = "",
        model_id: str = "default",
        project_id: str | None = None,
        allowed_model_ids: Sequence[str] | None = None,
        reasoning_effort: str = "quick",
        temperature: float | None = None,
        response_format: str = "text",
        output_schema: Mapping[str, Any] | None = None,
    ) -> tuple[str, dict[str, Any], str]:
        """Execute a lightweight, deterministic-friendly workflow LLM node directly via the unified model catalog."""
        from langchain_core.messages import HumanMessage, SystemMessage

        llm_run_id = f"wfl_{uuid.uuid4().hex[:20]}"
        allowed_set = (
            {str(m).strip().lower() for m in allowed_model_ids if str(m).strip()}
            if allowed_model_ids is not None
            else None
        )
        req_model = (model_id or "default").strip()
        if allowed_set is not None and req_model.lower() != "default" and req_model.lower() not in allowed_set:
            raise AuthorizationError(f"模型 '{req_model}' 不在组织或项目安全策略允许的模型白名单内")
        runtime_model = self._models.build_model(
            req_model,
            ctx=ctx,
            project_id=project_id,
            session_id=runtime_thread_id,
            reasoning_effort=reasoning_effort,
        )
        if allowed_set is not None:
            resolved_candidates = {
                str(getattr(getattr(runtime_model, "option", None), "model_id", "") or "").strip().lower(),
                str(getattr(getattr(runtime_model, "option", None), "model_name", "") or "").strip().lower(),
                req_model.lower(),
            } - {"", "default"}
            if resolved_candidates and not (resolved_candidates & allowed_set):
                resolved_label = (
                    getattr(getattr(runtime_model, "option", None), "model_id", None) or req_model
                )
                raise AuthorizationError(
                    f"模型 '{resolved_label}' 不在组织或项目安全策略允许的模型白名单内"
                )
        client = runtime_model.client
        if temperature is not None and hasattr(client, "bind"):
            try:
                client = client.bind(temperature=float(temperature))
            except Exception as exc:  # noqa: BLE001
                logger.debug("workflow_llm_node.bind_temperature_skipped", error=str(exc))

        sys_parts: list[str] = []
        if system_prompt.strip():
            sys_parts.append(system_prompt.strip())

        want_json = response_format == "json_schema" and bool(output_schema)
        if want_json and output_schema:
            schema_lines = []
            for fname, fspec in output_schema.items():
                spec_dict = fspec.model_dump() if hasattr(fspec, "model_dump") else dict(fspec)
                ftype = spec_dict.get("type", "string")
                fdesc = spec_dict.get("description", "")
                req_flag = "必填" if spec_dict.get("required", True) else "可选"
                enum_vals = spec_dict.get("enum") or []
                enum_hint = f"，允许值={enum_vals}" if enum_vals else ""
                schema_lines.append(f'- "{fname}" ({ftype}, {req_flag}{enum_hint}): {fdesc}')
            sys_parts.append(
                "你必须严格只输出一个合法 JSON 对象（不要包含 Markdown 代码块或任何额外解释文字），字段契约如下：\n"
                + "\n".join(schema_lines)
            )

        messages: list[Any] = []
        if sys_parts:
            messages.append(SystemMessage(content="\n\n".join(sys_parts)))
        messages.append(HumanMessage(content=user_prompt))

        def _extract_text(resp: Any) -> str:
            content = getattr(resp, "content", resp)
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                chunks: list[str] = []
                for item in content:
                    if isinstance(item, str):
                        chunks.append(item)
                    elif isinstance(item, dict) and item.get("type") == "text":
                        chunks.append(str(item.get("text") or ""))
                return "".join(chunks)
            return str(content or "")

        def _parse_json_obj(raw: str) -> dict[str, Any] | None:
            cleaned = raw.strip()
            if cleaned.startswith("```"):
                lines = cleaned.splitlines()
                if len(lines) >= 2:
                    cleaned = "\n".join(lines[1:-1] if lines[-1].strip().startswith("```") else lines[1:]).strip()
            try:
                parsed = json.loads(cleaned)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                start = cleaned.find("{")
                end = cleaned.rfind("}")
                if start != -1 and end > start:
                    try:
                        parsed = json.loads(cleaned[start : end + 1])
                        if isinstance(parsed, dict):
                            return parsed
                    except json.JSONDecodeError:
                        return None
            return None

        def _extract_usage(resp_obj: Any) -> dict[str, int] | None:
            meta = getattr(resp_obj, "usage_metadata", None)
            resp_meta = getattr(resp_obj, "response_metadata", None) or {}
            token_usage = resp_meta.get("token_usage") or resp_meta.get("usage") if isinstance(resp_meta, dict) else None
            src = meta if isinstance(meta, dict) and meta else (token_usage if isinstance(token_usage, dict) and token_usage else None)
            if not src:
                return None

            def _as_int(val: Any) -> int | None:
                return int(val) if isinstance(val, (int, float)) and not isinstance(val, bool) and val >= 0 else None

            inp = _as_int(src.get("input_tokens") if "input_tokens" in src else src.get("prompt_tokens"))
            out = _as_int(src.get("output_tokens") if "output_tokens" in src else src.get("completion_tokens"))
            tot = _as_int(src.get("total_tokens"))
            if tot is None and inp is not None and out is not None:
                tot = inp + out
            if inp is None and out is None and tot is None:
                return None
            cached: int | None = None
            details = src.get("input_token_details") or src.get("prompt_tokens_details")
            if isinstance(details, dict):
                cached = _as_int(details.get("cache_read") if "cache_read" in details else details.get("cached_tokens"))
            if cached is None and "cached_tokens" in src:
                cached = _as_int(src.get("cached_tokens"))
            result: dict[str, int] = {}
            if inp is not None:
                result["input_tokens"] = inp
            if out is not None:
                result["output_tokens"] = out
            if tot is not None:
                result["total_tokens"] = tot
            if cached is not None and cached > 0:
                result["cached_tokens"] = cached
            return result or None

        def _merge_usage(a: dict[str, int] | None, b: dict[str, int] | None) -> dict[str, int] | None:
            if not a:
                return b
            if not b:
                return a
            merged: dict[str, int] = {}
            for key in ("input_tokens", "output_tokens", "total_tokens", "cached_tokens"):
                if key in a or key in b:
                    merged[key] = int(a.get(key, 0)) + int(b.get(key, 0))
            return merged or None

        settings_obj = getattr(runtime_model, "settings", None)
        profiles = tuple(getattr(settings_obj, "llm_profiles", ()) or ()) if settings_obj is not None else ()
        profile_model_id = getattr(profiles[0], "id", None) or getattr(profiles[0], "model", None) if profiles else None
        resolved_model = (
            profile_model_id
            or getattr(runtime_model, "model_name", None)
            or getattr(runtime_model, "display_name", None)
            or getattr(runtime_model, "model_id", None)
            or model_id
            or "default"
        )

        def _validate_schema_payload(obj: dict[str, Any]) -> list[str]:
            errs: list[str] = []
            for fname, fspec in (output_schema or {}).items():
                spec_dict = fspec.model_dump() if hasattr(fspec, "model_dump") else dict(fspec)
                if fname not in obj or obj[fname] is None:
                    if spec_dict.get("required", True):
                        errs.append(f"缺少必填字段 '{fname}'")
                    continue
                val = obj[fname]
                ftype = spec_dict.get("type", "string")
                if ftype == "string" and not isinstance(val, str):
                    errs.append(f"字段 '{fname}' 必须为 string")
                elif ftype == "number" and (isinstance(val, bool) or not isinstance(val, (int, float))):
                    errs.append(f"字段 '{fname}' 必须为 number")
                elif ftype == "boolean" and not isinstance(val, bool):
                    errs.append(f"字段 '{fname}' 必须为 boolean")
                elif ftype == "array" and not isinstance(val, list):
                    errs.append(f"字段 '{fname}' 必须为 array")
                elif ftype == "object" and not isinstance(val, dict):
                    errs.append(f"字段 '{fname}' 必须为 object")
                enum_vals = spec_dict.get("enum") or []
                if enum_vals and val not in enum_vals:
                    errs.append(f"字段 '{fname}' 值 {val!r} 不在允许集合 {enum_vals} 中")
            return errs

        resp = client.invoke(messages)
        usage = _extract_usage(resp)
        text = _extract_text(resp).strip()
        if not want_json:
            meta_out: dict[str, Any] = {"_model": str(resolved_model)}
            if usage:
                meta_out["_usage"] = usage
            return text, meta_out, llm_run_id

        parsed = _parse_json_obj(text)
        schema_errors = _validate_schema_payload(parsed) if parsed is not None else ["输出不是合法 JSON 对象"]
        if parsed is None or schema_errors:
            repair_msgs = [
                *messages,
                HumanMessage(
                    content=(
                        f"上一次输出未满足 JSON 字段契约（问题：{'; '.join(schema_errors)}）：\n{text[:1800]}\n\n"
                        "请修复上述问题并严格仅输出一个合法 JSON 对象，不要包含任何其他文字或 Markdown 代码块。"
                    )
                ),
            ]
            repaired_resp = client.invoke(repair_msgs)
            usage = _merge_usage(usage, _extract_usage(repaired_resp))
            repaired_text = _extract_text(repaired_resp).strip()
            parsed = _parse_json_obj(repaired_text)
            if parsed is None:
                raise ValueError(f"LLM node '{node_id}' failed to produce valid JSON matching output_schema")
            schema_errors = _validate_schema_payload(parsed)
            if schema_errors:
                raise ValueError(f"LLM node '{node_id}' JSON output failed schema validation: {'; '.join(schema_errors)}")
            text = repaired_text

        out_payload: dict[str, Any] = {**parsed, "_model": str(resolved_model)}
        if usage:
            out_payload["_usage"] = usage
        return json.dumps(parsed, ensure_ascii=False), out_payload, llm_run_id

    def append_group_message(
        self,
        ctx: TenantContext,
        *,
        conversation_id: str,
        branch_id: str,
        role: str,
        content: str,
        run_id: str | None = None,
        attachment_ids: Sequence[str] = (),
    ) -> MessageNode:
        """Append a message node directly onto a group's backing conversation branch."""
        existing = self._conversations.list_messages(ctx, branch_id, limit=1)
        parent_id = existing[-1].node_id if existing else None
        atts: list[FileAttachmentRef] = []
        for fid in attachment_ids:
            f = self._files.get_file(ctx, fid)
            atts.append(
                FileAttachmentRef(
                    file_id=f.file_id,
                    filename=f.filename,
                    content_type=f.content_type,
                    size_bytes=f.size_bytes,
                )
            )
        return self._conversations.append_message(
            ctx,
            MessageNode(
                node_id=f"msg_{uuid.uuid4().hex[:20]}",
                conversation_id=conversation_id,
                branch_id=branch_id,
                tenant_id=ctx.tenant_id,
                role=role,
                content=content,
                parent_node_id=parent_id,
                attachments=tuple(atts),
                run_id=run_id,
            ),
        )

    def list_group_branch_messages(self, ctx: TenantContext, branch_id: str, *, limit: int = 200) -> list[MessageNode]:
        """List messages for a group's shared branch (caller MUST verify group membership first)."""
        return self._conversations.list_messages(ctx, branch_id, limit=limit)

    def get_group_run(
        self,
        ctx: TenantContext,
        run_id: str,
        *,
        expected_conversation_id: str,
    ) -> RunRecord | None:
        """Fetch a Run strictly belonging to a group's shared conversation (caller MUST verify group membership)."""
        run = self._runs.get_run(ctx, run_id)
        if run is None or run.conversation_id != expected_conversation_id:
            return None
        return run

    def list_group_run_events(
        self,
        ctx: TenantContext,
        run_id: str,
        *,
        expected_conversation_id: str,
    ) -> list[PresentationEvent]:
        """List persisted PresentationEvents for a group run after verifying conversation ownership."""
        run = self.get_group_run(ctx, run_id, expected_conversation_id=expected_conversation_id)
        if run is None:
            return []
        return self._runs.list_events(ctx, run.run_id, after_sequence=0)

    def execute_group_agent_turn(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str,
        conversation_id: str,
        branch_id: str,
        group_id: str,
        agent_id: str,
        agent_instructions: str,
        prompt: str,
        model_id: str = "default",
        authorized_knowledge_space_ids: Sequence[str] = (),
        authorized_connector_ids: Sequence[str] = (),
        allowed_skill_ids: Sequence[str] = (),
        group_service: Any = None,
        parent_task_id: str | None = None,
        project_id: str | None = None,
        group_scope: str = "organization",
        initiator_principal_id: str | None = None,
        parent_run_id: str | None = None,
        parent_envelope: Any = None,
        on_run_created: Callable[[str], None] | None = None,
        on_activity_event: Callable[[PresentationEvent], None] | None = None,
    ) -> tuple[str, str, list[str], str, str | None]:
        """Execute a persistent Group Agent strictly through unified Core AgentRunner with Group Privacy & Attenuation."""
        from packages.platform_core.application.agent_groups import GroupCapabilityProvider
        from packages.platform_core.application.file_service import snapshot_workspace_files_hashes
        from packages.platform_core.domain.groups import GROUP_SAFE_MEMORY_POLICY
        from packages.platform_core.domain.rbac import AuthorizationResolver
        from packages.platform_core.domain.scope import (
            ExecutionAuthContext,
            ExecutionSource,
            ResourceScope,
        )

        # Build server-trusted ResourceScope & attenuated EffectiveCapabilityEnvelope
        proj_member = None
        if group_scope == "project" or project_id:
            if not project_id:
                raise AuthorizationError("Project group execution missing project_id; fail-closed")
            proj_member = self._tenancy.get_project_member(ctx, project_id, ctx.principal_id)
            if proj_member is None:
                raise AuthorizationError("Project membership revoked; cannot execute group agent in this project")
            res_scope = ResourceScope.project(ctx.tenant_id, project_id)
        elif group_scope == "personal":
            res_scope = ResourceScope.personal(ctx.tenant_id, ctx.principal_id)
        else:
            res_scope = ResourceScope.organization(ctx.tenant_id)

        org_pol = self._policy_service.get_org_policy(ctx) if self._policy_service is not None else None
        proj_pol = (
            self._policy_service.get_project_policy(ctx, project_id)
            if (self._policy_service is not None and project_id)
            else None
        )
        exec_auth = ExecutionAuthContext(
            tenant_id=ctx.tenant_id,
            initiator_principal_id=initiator_principal_id or ctx.principal_id,
            executor_principal_id=ctx.principal_id,
            resource_scope=res_scope,
            execution_source=ExecutionSource.GROUP,
            agent_id=agent_id,
            conversation_id=conversation_id,
            group_id=group_id,
            parent_run_id=parent_run_id,
            parent_envelope=parent_envelope,
            permission_mode="allow",
        )
        envelope = AuthorizationResolver.resolve_effective_envelope(
            ctx,
            execution_ctx=exec_auth,
            project_membership=proj_member,
            org_policy=org_pol,
            project_policy=proj_pol,
            allowed_knowledge_space_ids=authorized_knowledge_space_ids,
            allowed_connector_ids=authorized_connector_ids,
        )
        if (
            envelope.allowed_model_ids is not None
            and model_id
            and model_id != "default"
            and model_id not in envelope.allowed_model_ids
        ):
            raise AuthorizationError(f"Model '{model_id}' is not allowed by organization/project security policy")

        # Intersect spaces & connectors with attenuated parent envelope (downstream NEVER widens upstream!)
        if envelope.allowed_knowledge_space_ids is not None:
            authorized_knowledge_space_ids = [
                sid for sid in authorized_knowledge_space_ids if sid in envelope.allowed_knowledge_space_ids
            ]
        if envelope.allowed_connector_ids is not None:
            authorized_connector_ids = [
                cid for cid in authorized_connector_ids if cid in envelope.allowed_connector_ids
            ]

        sandbox_dir = self._workspace_sandbox_root(ctx.tenant_id, f"grp_{group_id}_{agent_id}")
        agent_run_id = f"grun_{uuid.uuid4().hex[:20]}"
        branch = self._conversations.get_branch(ctx, branch_id)
        agent_branch_id = branch_id
        db_thread_id = branch.runtime_thread_id if branch is not None else f"gth_{group_id}_{agent_id}_{uuid.uuid4().hex[:10]}"
        if branch is not None and hasattr(self._conversations, "create_branch"):
            # Isolate each persistent Group Agent onto its own execution lane branch inside the
            # group's shared conversation so multi-agent parallel execution and nested delegation
            # never collide on the single-active-run-per-branch unique index, while preserving
            # single-active-run protection for 1-on-1 chats and conversation-level RLS isolation.
            lane_branch_id = f"gbr_{agent_id}"
            lane_branch = self._conversations.get_branch(ctx, lane_branch_id)
            if lane_branch is None:
                try:
                    lane_branch = self._conversations.create_branch(
                        ctx,
                        Branch(
                            branch_id=lane_branch_id,
                            conversation_id=conversation_id,
                            tenant_id=ctx.tenant_id,
                            name=f"agent:{agent_id}",
                            runtime_thread_id=f"gth_{group_id}_{agent_id}",
                            parent_branch_id=branch_id,
                            is_default=False,
                        ),
                    )
                except Exception:  # noqa: BLE001 - concurrent first turn on same agent
                    lane_branch = self._conversations.get_branch(ctx, lane_branch_id)
            if lane_branch is not None:
                agent_branch_id = lane_branch.branch_id
                db_thread_id = lane_branch.runtime_thread_id
        runtime_thread_id = f"gth_{group_id}_{agent_id}_{uuid.uuid4().hex[:10]}"

        # Filter skills strictly: ONLY built-in skills or explicitly allowed tenant/project skills (NEVER personal private skills!)
        if self._skill_service:
            pin_map = self._skill_service.resolve_active_skill_pins(ctx, project_id=project_id)
            all_pins = self._skill_service.materialize_pinned_skills(ctx, pin_map)
        else:
            all_pins = self._builtin_skills
        allowed_set = set(allowed_skill_ids)
        if allowed_set:
            pins = tuple(p for p in all_pins if p.skill_id in allowed_set)
        else:
            pins = self._builtin_skills

        scope = RuntimeScope(
            tenant_id=ctx.tenant_id,
            principal_id=ctx.principal_id,
            workspace_id=workspace_id,
            conversation_id=conversation_id,
            branch_id=branch_id,
            runtime_thread_id=runtime_thread_id,
            run_id=agent_run_id,
            workspace_root=sandbox_dir,
            sandbox_mode="restricted",
            permission_mode="allow",
            skill_pins=pins,
            memory_policy=GROUP_SAFE_MEMORY_POLICY,
            scope_type=res_scope.scope_type.value,
            project_id=project_id,
            execution_source=ExecutionSource.GROUP.value,
            initiator_principal_id=initiator_principal_id or ctx.principal_id,
            agent_id=agent_id,
            parent_run_id=parent_run_id,
            blocked_tool_patterns=tuple(sorted(envelope.blocked_tool_patterns)),
            require_approval_tool_patterns=tuple(sorted(envelope.require_approval_tool_patterns)),
            allowed_model_ids=tuple(sorted(envelope.allowed_model_ids)) if envelope.allowed_model_ids is not None else None,
        )
        model = self._models.build_model(
            model_id,
            ctx=ctx,
            project_id=project_id,
            session_id=runtime_thread_id,
            reasoning_effort="quick",
        )
        resolved_model_id = getattr(getattr(model, "option", None), "model_id", None) or model_id
        explicit_kb = authorized_knowledge_space_ids[0] if len(authorized_knowledge_space_ids) == 1 else None
        persisted_run: RunRecord | None = None
        if branch is not None:
            persisted_run = self._runs.create_run(
                ctx,
                RunRecord(
                    run_id=agent_run_id,
                    tenant_id=ctx.tenant_id,
                    principal_id=ctx.principal_id,
                    conversation_id=conversation_id,
                    branch_id=agent_branch_id,
                    runtime_thread_id=db_thread_id,
                    status=PlatformRunStatus.RUNNING,
                    model_id=resolved_model_id,
                    permission_mode="allow",
                    reasoning_effort="quick",
                    prompt_text=prompt[:4000],
                    knowledge_space_id=explicit_kb,
                ),
            )
            self._runs.update_run_state(ctx, agent_run_id, status=PlatformRunStatus.RUNNING)
        if on_run_created is not None:
            on_run_created(agent_run_id)

        sink = _CoalescingRunEventSink(
            ctx=ctx,
            run_id=agent_run_id,
            conversation_id=conversation_id,
            branch_id=agent_branch_id,
            runs=self._runs,
            event_bus=self._bus,
            initial_sequence=0,
        )

        class _ForwardingGroupEventSink:
            def emit(self, event: PresentationEvent) -> None:
                sink.emit(event)
                if on_activity_event is not None and event.event_type in (
                    PresentationEventType.ACTIVITY_SUMMARY_UPDATED,
                    PresentationEventType.APPROVAL_REQUIRED,
                    PresentationEventType.HUMAN_INPUT_REQUIRED,
                    PresentationEventType.RUN_STATE_CHANGED,
                    PresentationEventType.RUN_COMPLETED,
                ):
                    try:
                        on_activity_event(event)
                    except Exception:  # noqa: BLE001
                        pass

        event_sink = _ForwardingGroupEventSink() if persisted_run is not None else None

        providers: list[DynamicToolCapabilityProvider] = []

        # ONLY enable knowledge retrieval if the group explicitly authorized tenant-shared spaces!
        # GROUP_SAFE_MEMORY_POLICY.base_library_search=False guarantees personal Base is NEVER reachable.
        if authorized_knowledge_space_ids and self._knowledge and self._resolve_context:
            allowed_spaces_tuple = tuple(authorized_knowledge_space_ids)
            run_for_kb = persisted_run or RunRecord(
                run_id=agent_run_id,
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                conversation_id=conversation_id,
                branch_id=branch_id,
                runtime_thread_id=db_thread_id,
                status=PlatformRunStatus.RUNNING,
                model_id=resolved_model_id,
                permission_mode="allow",
                reasoning_effort="quick",
                knowledge_space_id=explicit_kb,
            )
            providers.append(
                KnowledgeRagCapabilityProvider(
                    service=self._knowledge,
                    run=run_for_kb,
                    resolve_context=self._resolve_context,
                    project_id="__group__" if len(allowed_spaces_tuple) > 1 else None,
                    project_space_resolver=(lambda _c, _p: allowed_spaces_tuple) if len(allowed_spaces_tuple) > 1 else None,
                )
            )

        # ONLY enable explicitly authorized organization/project connectors! NEVER personal connectors!
        connector_providers: list[Any] = []
        if authorized_connector_ids and self._connector_service and self._resolve_context:
            allowed_conn_set = set(authorized_connector_ids)
            all_cp = build_connector_providers(
                service=self._connector_service,
                ctx=ctx,
                project_id=project_id,
                resolve_context=self._resolve_context,
                runs=self._runs,
                audits=self._audits,
            )
            for cp in all_cp:
                if getattr(cp, "installation_id", None) in allowed_conn_set:
                    connector_providers.append(cp)
                else:
                    try:
                        cp.close()
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("group_agent.unused_connector_close", error=str(exc))
            providers.extend(connector_providers)

        if group_service is not None and self._resolve_context is not None:
            providers.append(
                GroupCapabilityProvider(
                    group_service=group_service,
                    group_id=group_id,
                    current_agent_id=agent_id,
                    parent_task_id=parent_task_id,
                    resolve_context=self._resolve_context,
                )
            )
        if self._workflow_service is not None and self._resolve_context is not None:
            providers.append(
                WorkflowCapabilityProvider(
                    workflow_service=self._workflow_service,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    conversation_id=conversation_id,
                    branch_id=branch_id,
                    resolve_context=self._resolve_context,
                    restrict_to_workspace=True,
                    attach_source_conversation=False,
                    allowed_knowledge_space_ids=tuple(authorized_knowledge_space_ids),
                    allowed_connector_ids=tuple(authorized_connector_ids),
                )
            )

        extra_middleware = [DynamicCapabilityMiddleware(scope=scope, providers=providers)] if providers else None
        base_instr = (model.settings.agent_instructions or "") if model.settings else ""
        merged_instr = f"{base_instr}\n\n{agent_instructions}".strip() if base_instr else agent_instructions

        factory = PlatformRunnerFactory(
            runtime_data_dir=self._runtime_data_dir,
            lease_provider=None,
            owner_id=f"grp-worker-{agent_run_id}",
        )
        runner = factory.create_runner(
            extra_middleware=extra_middleware,
            instructions=merged_instr,
            scope=scope,
            model=model.client,
            settings=model.settings,
            checkpointer=None,
            event_sink=event_sink,
            extra_read_only_mounts=self._sandbox_toolchain_mounts,
            sandbox_env_set=self._sandbox_env_set,
        )
        baseline = snapshot_workspace_files_hashes(sandbox_dir)
        try:
            result = runner.invoke(prompt)
            if persisted_run is not None:
                sink.flush()
            after = snapshot_workspace_files_hashes(sandbox_dir)
            artifact_file_ids: list[str] = []
            for rel_path, digest in after.items():
                if baseline.get(rel_path) == digest:
                    continue
                fp = sandbox_dir / rel_path
                if fp.is_file():
                    stored = self._files.upload_file(
                        ctx,
                        workspace_id=workspace_id,
                        filename=fp.name,
                        content_type="application/octet-stream",
                        data=fp.read_bytes(),
                        source="artifact",
                    )
                    artifact_file_ids.append(stored.file_id)
            out_text = result.output or ""
            raw_status = str(getattr(result, "status", "completed") or "completed").lower()
            err_msg = (getattr(result, "error", None) or None)
            if raw_status == "failed":
                final_run_status = PlatformRunStatus.FAILED
                final_task_status = "FAILED"
                err_msg = str(err_msg or "执行失败")[:300]
            elif raw_status == "cancelled":
                final_run_status = PlatformRunStatus.CANCELLED
                final_task_status = "CANCELLED"
            elif raw_status == "interrupted":
                final_run_status = PlatformRunStatus.WAITING_APPROVAL
                final_task_status = "WAITING_APPROVAL"
            else:
                final_run_status = PlatformRunStatus.COMPLETED
                final_task_status = "COMPLETED"

            if persisted_run is not None:
                sink.flush_terminal()
                self._runs.update_run_state(
                    ctx,
                    agent_run_id,
                    status=final_run_status,
                    output_text=out_text,
                    error_message=err_msg,
                )
            return out_text, agent_run_id, artifact_file_ids, final_task_status, err_msg
        except Exception as exc:
            if persisted_run is not None:
                sink.flush()
                self._runs.update_run_state(
                    ctx,
                    agent_run_id,
                    status=PlatformRunStatus.FAILED,
                    error_message=str(exc)[:300],
                )
            raise
        finally:
            for cp in connector_providers:
                try:
                    cp.close()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("group_agent.connector_close_failed", error=str(exc))
            runner.close()
