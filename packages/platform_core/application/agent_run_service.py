"""Background Web Agent Run orchestration service wrapping Core (One Harness)."""

from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from threading import Lock, Thread
from typing import Any, Never

import structlog
from agent.runtime.contracts import RunResult
from agent.tools.human_input import validate_human_input_values

from packages.contracts.capabilities import DynamicToolCapabilityProvider
from packages.contracts.runtime import (
    RUN_FAILURE_MESSAGE,
    ContextArchiveRecord,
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
from packages.platform_core.application.agent_runtime import AgentHandle, AgentRuntime
from packages.platform_core.application.agent_skill_builder import SkillBuilderCapabilityProvider
from packages.platform_core.application.agent_web import WebSearchCapabilityProvider
from packages.platform_core.application.agent_workflows import WorkflowCapabilityProvider
from packages.platform_core.application.artifact_service import ArtifactService
from packages.platform_core.application.audit import audit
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
from packages.platform_core.application.model_resolution import resolve_model
from packages.platform_core.application.run_events import CoalescingRunEventSink
from packages.platform_core.application.skill_service import SkillService
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.domain.conversations import (
    Branch,
    Conversation,
    ConversationSummary,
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
from packages.platform_core.domain.search_sources import needs_file_sources, with_live_sources
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext

logger = structlog.get_logger(__name__)

_DEFAULT_CONVERSATION_TITLES = frozenset({"New Conversation", "新对话", ""})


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
        runtime: AgentRuntime,
        branch_convergences: BranchConvergenceRepositoryPort | None = None,
        policy_service: Any = None,
        dispatch: Callable[[dict[str, str]], None],
        vault: CredentialVaultPort,
        quota_check: Callable[[TenantContext, str], None] | None = None,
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
        self._builtin_skills = builtin_skills
        self._runtime = runtime
        self._branch_convergences = branch_convergences
        self._dispatch = dispatch
        self._vault = vault
        self._quota_check = quota_check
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

    def create_conversation(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str,
        title: str = "New Conversation",
        model_id: str = "default",
        permission_mode: str = "allow",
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
        # Platform runs execute authorized tools autonomously; CLI-style ask mode is disabled.
        if permission_mode not in {"ask", "auto", "allow"}:
            raise ValueError(f"Unsupported permission_mode: {permission_mode!r}")
        normalized_perm = "allow"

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
            permission_mode=normalized_perm,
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
        audit(self._audits, ctx, "conversation.create", "conversation", created_conv.conversation_id)
        return created_conv, created_branch

    def list_conversations(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        limit: int = 50,
        include_archived: bool = False,
        include_internal: bool = False,
    ) -> list[ConversationSummary]:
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
            include_internal=include_internal,
        )

    def get_conversation(self, ctx: TenantContext, conversation_id: str) -> tuple[Conversation, list[Branch]]:
        return self._require_conversation(ctx, conversation_id), self._conversations.list_branches(ctx, conversation_id)

    def _require_conversation(self, ctx: TenantContext, conversation_id: str) -> Conversation:
        conv = self._conversations.get_conversation(ctx, conversation_id)
        if conv is None:
            raise ResourceNotFoundError(f"Conversation '{conversation_id}' not found")
        ws = self._workspaces.get_workspace(ctx, conv.workspace_id)
        if ws is None:
            raise ResourceNotFoundError(f"Workspace '{conv.workspace_id}' not found")
        authorize_workspace_access(ctx, ws, write=False)
        if conv.project_id is not None and self._tenancy.get_project(ctx, conv.project_id).workspace_id != ws.workspace_id:
            raise AuthorizationError("Project does not belong to this workspace")
        return conv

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
        audit(
            self._audits, ctx, "conversation.update_memory_policy", "conversation", conv.conversation_id,
            metadata={
                "global_read": policy.global_read,
                "global_write": policy.global_write,
                "archive_recall": policy.archive_recall,
                "project_memory": policy.project_memory,
            },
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
        audit(
            self._audits, ctx, "conversation.update", "conversation", conv.conversation_id,
            metadata={
                "title_updated": clean_title is not None,
                "project_updated": update_project_id,
                "status": updated.status,
            },
        )
        return updated

    def delete_conversation(self, ctx: TenantContext, conversation_id: str) -> None:
        conv, _ = self.get_conversation(ctx, conversation_id)
        if conv.owner_principal_id != ctx.principal_id:
            raise AuthorizationError("Only the conversation owner can delete this conversation")
        self._conversations.delete_conversation(ctx, conv.conversation_id)
        audit(self._audits, ctx, "conversation.delete", "conversation", conv.conversation_id)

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
            summary = self._runtime.generate_title(
                thread_id=thread_id,
                user_request=user_request,
                model_id=model_id,
                settings=settings,
                summary_request=summary_request,
            )
            if not summary or summary == expected_title:
                return None
            if not self._conversations.update_conversation_title(ctx, conversation_id, summary, expected=expected_title):
                return None
            if session_store is not None:
                try:
                    session_store.set_summary_if_empty(thread_id, summary)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("conversation.session_summary_sync_skipped", error=str(exc))
            return summary
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "conversation.core_summary_failed",
                conversation_id=conversation_id,
                error_type=type(exc).__name__,
            )
            return None

    def graph_nodes(self, ctx: TenantContext, conversation_id: str) -> list[GraphNode]:
        self._require_conversation(ctx, conversation_id)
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
        # Authorize target branch ownership BEFORE reading or exposing any convergence metadata.
        target_branch = self._conversations.get_branch(ctx, target_branch_id)
        if target_branch is None:
            raise ResourceNotFoundError(f"Branch '{target_branch_id}' not found")
        self._require_conversation(ctx, target_branch.conversation_id)

        repo = self._convergence_repo()
        rec = repo.get(ctx, convergence_id)
        if rec is None or rec["target_branch_id"] != target_branch_id or rec["conversation_id"] != target_branch.conversation_id:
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
            repo.mark_status(ctx, convergence_id, status="stale", expected_status="prepared")
            raise RunConflictError("Target branch head changed since prepare; please re-prepare")
        for sid, expected_head in source_heads.items():
            cur_src = self._conversations.list_messages(ctx, sid, limit=1)
            if not cur_src or cur_src[0].node_id != expected_head:
                repo.mark_status(ctx, convergence_id, status="stale", expected_status="prepared")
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

        effective_summary = summary.strip() or str(rec["summary"] or "").strip() or f"分支收束（{rec['mode']}）"
        node_id = deterministic_convergence_node_id(ctx.tenant_id, target_branch_id, convergence_id)
        # Commit DB state under branch lock BEFORE mutating workspace files on disk so a head conflict never leaves dirty files.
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
        transitioned = repo.mark_status(
            ctx,
            convergence_id,
            status="committed",
            expected_status="prepared",
            commit_node_id=node.node_id,
            summary=effective_summary,
            file_plan=final_plan,
        )
        if not transitioned:
            winner = repo.get(ctx, convergence_id)
            if winner and winner["status"] == "committed":
                return {
                    "convergence_id": convergence_id,
                    "status": "committed",
                    "mode": winner["mode"],
                    "commit_node_id": winner["commit_node_id"],
                    "source_heads": dict(winner["source_heads"] or {}),
                    "file_plan": dict(winner["file_plan"] or {}),
                }
            raise RunConflictError(f"Convergence '{convergence_id}' was concurrently modified")

        # Apply file snapshot to target branch sandbox workspace ONLY after winning the DB commit, pruning removed files.
        if rec["mode"] in {"adopt", "apply"}:
            root = self._runtime.workspace(ctx.tenant_id, target_branch_id)
            self._files.apply_snapshot(ctx, root, final_plan, prune_missing=True)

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
        self._require_conversation(ctx, branch.conversation_id)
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
        root = self._runtime.workspace(ctx.tenant_id, branch.branch_id)
        try:
            self._files.apply_snapshot(ctx, root, node.file_snapshot or {}, exclusive=True)
            return self._conversations.create_branch(ctx, branch)
        except Exception:
            shutil.rmtree(root, ignore_errors=True)
            raise

    def list_messages(self, ctx: TenantContext, branch_id: str) -> list[MessageNode]:
        branch = self._conversations.get_branch(ctx, branch_id)
        if branch is None:
            raise ResourceNotFoundError(f"Branch '{branch_id}' not found")
        self._require_conversation(ctx, branch.conversation_id)
        return self._conversations.list_messages(ctx, branch.branch_id)

    def get_run(self, ctx: TenantContext, run_id: str) -> RunRecord:
        run = self._runs.get_run(ctx, run_id)
        if run is None:
            raise ResourceNotFoundError(f"Run '{run_id}' not found")
        self._require_conversation(ctx, run.conversation_id)
        return run

    def resolve_run_knowledge_spaces(self, ctx: TenantContext, run: RunRecord) -> tuple[str, ...]:
        """Resolve the authorized knowledge spaces for a run (explicit constraint or default Base + project)."""
        if not self._knowledge:
            return ()
        conv, _ = self.get_conversation(ctx, run.conversation_id)
        memory_policy = (
            self._memory_policy_resolver(ctx, conv)
            if self._memory_policy_resolver
            else conv.memory_policy
        )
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
        self._require_conversation(ctx, branch.conversation_id)
        return self._runs.list_runs_for_branch(ctx, branch_id)

    def run_sources(self, ctx: TenantContext, run: RunRecord) -> list[dict[str, Any]]:
        spaces = self.resolve_run_knowledge_spaces(ctx, run)
        return self._knowledge.index.sources(ctx, run.run_id, allowed_spaces=spaces) if spaces else []

    def _visible_events(self, ctx, run, events):
        # A replay page with one or many file searches needs just one lookup of live sources.
        hits = None
        for i, event in enumerate(events):
            if needs_file_sources(event):
                if hits is None:
                    hits = self.run_sources(ctx, run)
                events[i] = with_live_sources(event, hits)
        return run, events

    def run_event_page(
        self, ctx: TenantContext, run_id: str, *, after_sequence: int, limit: int,
    ) -> tuple[RunRecord, list[PresentationEvent]]:
        # Terminal state is committed after the final event. Read state first to avoid a lost tail.
        run = self.get_run(ctx, run_id)
        events = self._runs.list_events(ctx, run_id, after_sequence=after_sequence, limit=limit)
        return self._visible_events(ctx, run, events)

    def run_trace(self, ctx: TenantContext, run_id: str) -> tuple[RunRecord, list[PresentationEvent]]:
        run = self.get_run(ctx, run_id)
        events = self._runs.trace_events(ctx, run.conversation_id, [run_id]).get(run_id, [])
        return self._visible_events(ctx, run, events)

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
        idempotency_key: str | None = None,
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
        clean_idem = (idempotency_key or "").strip()
        if clean_idem:
            run_id = f"run_{uuid.uuid5(uuid.NAMESPACE_URL, f'{ctx.tenant_id}:{branch.branch_id}:{clean_idem}').hex[:20]}"
            existing_run = self._runs.get_run(ctx, run_id)
            if existing_run is not None:
                if existing_run.branch_id != branch.branch_id or existing_run.principal_id != ctx.principal_id:
                    raise RunConflictError("Idempotency key already used for another branch or principal")
                return existing_run
        else:
            run_id = f"run_{uuid.uuid4().hex[:20]}"
        if self._quota_check is not None:
            self._quota_check(ctx, "active_runs")
        effective_model = model_id or conv.model_id
        options = self.list_models(ctx, conv.project_id)
        if effective_model == "default" and options:
            effective_model = options[0].model_id
        if effective_model not in {option.model_id for option in options}:
            raise ValueError("Model is not configured")
        requested_perm = permission_mode or conv.permission_mode or "allow"
        if requested_perm not in {"ask", "auto", "allow"}:
            raise ValueError(f"Unsupported permission_mode: {requested_perm!r}")
        effective_perm = "allow"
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
        try:
            created_run = self._runs.create_run(ctx, run)
        except Exception:
            if clean_idem:
                existing_run = self._runs.get_run(ctx, run_id)
                if existing_run is not None and existing_run.branch_id == branch.branch_id:
                    return existing_run
            raise

        try:
            # The previous turn could have committed a new head during model resolution.
            branch = self._conversations.get_branch(ctx, branch_id)
            if branch is None:
                raise ResourceNotFoundError("Branch no longer available")
            sandbox_root = self._runtime.workspace(ctx.tenant_id, branch.branch_id)
            effective_attachment_ids = list(attachment_ids)
            if conv.project_id:
                for pfid in self._files.list_project_file_ids(ctx, conv.project_id):
                    if pfid not in effective_attachment_ids:
                        effective_attachment_ids.append(pfid)
            attachment_refs, paths = self._files.materialize_attachments_to_workspace(
                ctx,
                workspace_id=conv.workspace_id,
                attachment_ids=effective_attachment_ids,
                sandbox_workspace_root=sandbox_root,
            )

            # Auto-title new conversations and newly forked branches using Core's redacted fallback;
            # Core's session summary model call refines the title asynchronously during execution.
            if conv.title in _DEFAULT_CONVERSATION_TITLES and clean_prompt:
                initial_title = self._runtime.fallback_title(clean_prompt) or clean_prompt[:48]
                self._conversations.update_conversation_title(ctx, conv.conversation_id, initial_title, expected=conv.title)
            if not branch.is_default and branch.name == "新分支" and clean_prompt:
                branch_title = self._runtime.fallback_title(clean_prompt) or clean_prompt[:32]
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
                file_snapshot={key: value for key, value in snapshot.items() if key in paths},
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
            RunCommandType.PAUSE: set(),
            RunCommandType.CANCEL: set(),
            RunCommandType.CONTINUE: set(),
        }
        if command_type not in allowed or data.keys() - allowed[command_type]:
            raise ValueError("Invalid control payload")
        if not all(isinstance(value, str) for value in data.values()):
            raise ValueError("Invalid control value")

        if command_type in {RunCommandType.STEER, RunCommandType.FOLLOW_UP} and not data.get("text", "").strip():
            raise ValueError("Control command requires non-empty text")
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
            if run.status in {PlatformRunStatus.RUNNING, PlatformRunStatus.PREPARING}:
                return stored
            elif run.status in {
                PlatformRunStatus.PAUSED,
                PlatformRunStatus.WAITING_INPUT,
                PlatformRunStatus.QUEUED,
                PlatformRunStatus.RECOVERING,
            }:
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
            conflict()

        # Resume command (continue)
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
        audit(
            self._audits, ctx, "run.human_input", "run", run.run_id,
            metadata={"secret_fields": sorted(secret_map)},
        )

    @staticmethod
    def _build_resume_action(
        command_type: RunCommandType,
        payload: Mapping[str, Any],
    ) -> Callable[[AgentHandle], RunResult]:
        del payload
        if command_type is RunCommandType.CONTINUE:
            return lambda r: r.continue_run()
        raise ValueError(f"Unsupported resume command: {command_type}")

    def deliver_controls(self, ctx: TenantContext, runner: AgentHandle) -> None:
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
        self, ctx: TenantContext, ref: dict[str, str], monitor: Callable[[AgentHandle], Any],
    ) -> None:

        run = self.get_run(ctx, ref["run"])
        if run.principal_id != ctx.principal_id or run.updated_at.isoformat() != ref["revision"]:
            return
        if run.status not in (PlatformRunStatus.QUEUED, PlatformRunStatus.RECOVERING):
            return
        command_id = ref["command"] or None
        initial_seq = self._runs.get_last_sequence(ctx, run.run_id)
        sink = CoalescingRunEventSink(
            ctx=ctx,
            run_id=run.run_id,
            conversation_id=run.conversation_id,
            branch_id=run.branch_id,
            runs=self._runs,
            event_bus=self._bus,
            initial_sequence=initial_seq,
        )
        runner: AgentHandle | None = None
        connector_providers: list[ConnectorCapabilityProvider] = []
        claimed_fencing_token: int | None = None
        human_input_secret_path: str | None = None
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
            sandbox_root = self._runtime.workspace(ctx.tenant_id, branch.branch_id)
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
                human_input_secret_path = path
                action = lambda r: r.submit_human_input(form["values"], secrets=form["secrets"] or None)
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
                permission_mode="allow",
            )
            envelope = AuthorizationResolver.resolve_effective_envelope(
                ctx,
                execution_ctx=exec_auth,
                project_membership=proj_member,
                org_policy=org_pol,
                project_policy=proj_pol,
            )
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
                permission_mode="allow",
                skill_pins=pins,
                memory_policy=memory_policy,
                scope_type=res_scope.scope_type.value,
                project_id=conv.project_id,
                execution_source=ExecutionSource.CHAT.value,
                initiator_principal_id=ctx.principal_id,
                blocked_tool_patterns=tuple(sorted(envelope.blocked_tool_patterns)),
                allowed_model_ids=tuple(sorted(envelope.allowed_model_ids)) if envelope.allowed_model_ids is not None else None,
            )
            model = resolve_model(
                self._models, run.model_id, ctx=ctx, project_id=scope.project_id, session_id=scope.runtime_thread_id,
                reasoning_effort=run.reasoning_effort, allowed=scope.allowed_model_ids,
            )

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
                chat_allowed_spaces = (
                    self.resolve_run_knowledge_spaces(ctx, run)
                    if self._knowledge is not None
                    else None
                )
                chat_allowed_conns = (
                    tuple(getattr(cp, "installation_id", "") for cp in connector_providers if getattr(cp, "installation_id", ""))
                    if self._connector_service is not None
                    else None
                )
                providers.append(
                    WorkflowCapabilityProvider(
                        workflow_service=self._workflow_service,
                        workspace_id=conv.workspace_id,
                        project_id=conv.project_id,
                        conversation_id=conv.conversation_id,
                        branch_id=branch.branch_id,
                        resolve_context=self._resolve_context,
                        allowed_knowledge_space_ids=chat_allowed_spaces,
                        allowed_connector_ids=chat_allowed_conns,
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

            def on_archive(record: ContextArchiveRecord) -> None:
                if self._memory is not None:
                    live_policy, project = _resolve_live_memory_policy(ctx)
                    self._memory.extract_from_archive(ctx, record=record, policy=live_policy, project_id=project)

            summary_lock = Lock()
            summary_dispatched = False
            expected_summary_title = conv.title
            needs_core_summary = False
            if (
                first_turn_prompt
                and not (conv.title or "").startswith(("群组 · ", "工作流 · "))
                and self._runtime.can_summarize(model)
            ):
                fallback_title = self._runtime.fallback_title(first_turn_prompt) or first_turn_prompt[:48]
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

            runner = self._runtime.create_runner(
                ctx, scope, model, providers=providers, event_sink=sink, on_archive=on_archive,
                on_summary=_dispatch_core_summary if needs_core_summary else None,
            )
            if branch.fork_from_node_id and run.status is PlatformRunStatus.QUEUED and not runner.has_checkpoint():
                history = self._conversations.list_messages(ctx, branch.branch_id)
                if not history or history[-1].node_id != message.node_id:
                    raise RunConflictError("Fork head changed")
                runner.seed_history([(m.node_id, m.role, m.content) for m in history[:-1]])
            baseline_hashes = self._files.workspace.snapshot(sandbox_root)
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
            claimed_fencing_token = fencing_token
            with monitor(runner):
                result = action(runner)
            if human_input_secret_path is not None:
                try:
                    self._vault.delete_secret(human_input_secret_path)
                except Exception as del_exc:  # noqa: BLE001
                    logger.warning("agent_run.human_input_secret_cleanup_failed", run_id=run.run_id, error=str(del_exc))
                human_input_secret_path = None
            if needs_core_summary and not summary_dispatched:
                _dispatch_core_summary(None)
            if not runner.lease.heartbeat():
                raise RuntimeError("Execution ownership lost")
            sink.flush()

            # Capture any new/modified deliverables in `<workspace>/files/` as versioned Artifacts.
            hashes = self._files.workspace.snapshot(sandbox_root)
            captured = self._artifacts.capture_workspace_deliverables(
                ctx,
                workspace_id=conv.workspace_id,
                conversation_id=conv.conversation_id,
                branch_id=branch.branch_id,
                run_id=run.run_id,
                sandbox_workspace_root=sandbox_root,
                baseline_hashes=baseline_hashes, current_hashes=hashes,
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

            final_status = runner.status
            pending_interaction: dict[str, Any] | None = None
            if final_status is PlatformRunStatus.WAITING_INPUT:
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
            updated_fail = None
            try:
                updated_fail = self._runs.update_run_state(
                    ctx,
                    run.run_id,
                    status=PlatformRunStatus.FAILED,
                    error_message=RUN_FAILURE_MESSAGE,
                    completed=True,
                    fencing_token=claimed_fencing_token,
                )
            except Exception as upd_exc:  # noqa: BLE001
                logger.warning("agent_run.fail_state_persist_error", run_id=run.run_id, error=str(upd_exc))
            # Only emit terminal FAILED SSE event if THIS worker actually owned the run state transition.
            if updated_fail is not None:
                try:
                    sink.emit_custom(
                        PresentationEventType.RUN_COMPLETED,
                        {"status": PlatformRunStatus.FAILED.value, "output": "", "error": RUN_FAILURE_MESSAGE},
                    )
                except Exception as emit_exc:  # noqa: BLE001
                    logger.warning("agent_run.fail_event_emit_error", run_id=run.run_id, error=str(emit_exc))
            if command_id is not None:
                try:
                    self._runs.mark_command_processed(ctx, command_id, status="failed")
                except Exception as cmd_exc:  # noqa: BLE001
                    logger.warning("agent_run.fail_command_mark_error", run_id=run.run_id, error=str(cmd_exc))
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

    def group_run_summaries(
        self, ctx: TenantContext, run_ids: Sequence[str], *, expected_conversation_id: str,
    ) -> dict[str, list[PresentationEvent]]:
        """The caller verifies group membership. Only Level-1 summaries enter a group trace."""
        return self._runs.trace_events(ctx, expected_conversation_id, run_ids, summaries_only=True)
