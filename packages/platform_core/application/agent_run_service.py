"""Background Web Agent Run orchestration service wrapping deep_agent_cli (One Harness)."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Lock
from typing import Any

import structlog
from agent.runtime.contracts import RunResult

from packages.contracts.runtime import (
    RUN_FAILURE_MESSAGE,
    PlatformRunStatus,
    PresentationEvent,
    PresentationEventType,
    RuntimeScope,
    SkillPin,
)
from packages.platform_core.application.artifact_service import ArtifactService
from packages.platform_core.application.file_service import LibraryFileService
from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.conversations import (
    Branch,
    Conversation,
    MessageNode,
    ModelOption,
    RunCommand,
    RunCommandType,
    RunRecord,
)
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.ports import (
    AuditRepository,
    ConversationRepository,
    ModelFactoryPort,
    RunEventBusPort,
    RunRepository,
    WorkspaceRepository,
)
from packages.platform_core.domain.rbac import authorize_workspace_access
from packages.platform_core.domain.tenancy import TenantContext
from packages.runtime_adapter import PlatformRunnerFactory, ScopedAgentRunner, map_run_result_status

logger = structlog.get_logger(__name__)

_DELTA_FLUSH_CHARS = 256
_DELTA_FLUSH_INTERVAL_SEC = 0.15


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
        self._deferred_terminal: PresentationEvent | None = None
        self._last_flush = time.monotonic()

    def _persist_and_publish(self, event: PresentationEvent) -> None:
        self._seq += 1
        numbered = replace(event, sequence=self._seq)
        self._runs.append_event(self._ctx, numbered)
        self._bus.publish_event(self._ctx.tenant_id, self._run_id, serialize_presentation_event(numbered))

    def emit(self, event: PresentationEvent) -> None:
        with self._lock:
            if event.event_type is PresentationEventType.MESSAGE_DELTA:
                text = str(event.payload.get("text") or "")
                if not text:
                    return
                self._delta_buf.append(text)
                buf_len = sum(len(x) for x in self._delta_buf)
                now = time.monotonic()
                if buf_len >= _DELTA_FLUSH_CHARS or (now - self._last_flush) >= _DELTA_FLUSH_INTERVAL_SEC:
                    self._flush_delta_locked()
                return
            # Defer terminal / interrupt boundary events until artifacts & DB state are committed.
            if event.event_type in {
                PresentationEventType.RUN_COMPLETED,
                PresentationEventType.APPROVAL_REQUIRED,
                PresentationEventType.HUMAN_INPUT_REQUIRED,
            }:
                self._flush_delta_locked()
                self._deferred_terminal = event
                return
            self._flush_delta_locked()
            self._persist_and_publish(event)

    def flush_terminal(self, extra_payload: Mapping[str, Any] | None = None) -> None:
        with self._lock:
            self._flush_delta_locked()
            if self._deferred_terminal is not None:
                evt = self._deferred_terminal
                self._deferred_terminal = None
                if extra_payload:
                    merged = {**dict(evt.payload), **dict(extra_payload)}
                    evt = replace(evt, payload=merged)
                self._persist_and_publish(evt)

    def _flush_delta_locked(self) -> None:
        if not self._delta_buf:
            return
        merged = "".join(self._delta_buf)
        self._delta_buf.clear()
        self._last_flush = time.monotonic()
        evt = PresentationEvent(
            event_id=f"evt_{uuid.uuid4().hex[:16]}",
            sequence=0,
            schema_version="1.0",
            tenant_id=self._ctx.tenant_id,
            conversation_id=self._conversation_id,
            branch_id=self._branch_id,
            run_id=self._run_id,
            event_type=PresentationEventType.MESSAGE_DELTA,
            payload={"text": merged},
        )
        self._persist_and_publish(evt)

    def flush(self) -> None:
        with self._lock:
            self._flush_delta_locked()

    def emit_custom(self, event_type: PresentationEventType, payload: Mapping[str, Any]) -> None:
        with self._lock:
            self._flush_delta_locked()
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
    """Manages conversations, background deep_agent_cli runs, HITL controls, and SSE replay."""

    def __init__(
        self,
        *,
        conversations: ConversationRepository,
        runs: RunRepository,
        workspaces: WorkspaceRepository,
        audits: AuditRepository,
        file_service: LibraryFileService,
        artifact_service: ArtifactService,
        event_bus: RunEventBusPort,
        model_factory: ModelFactoryPort,
        runtime_data_dir: Path,
        builtin_skills: tuple[SkillPin, ...] = (),
        sandbox_toolchain_mounts: tuple[Any, ...] = (),
        sandbox_env_set: Mapping[str, str] | None = None,
        checkpointer_factory: Callable[[TenantContext], Any] | None = None,
        lease_provider_factory: Callable[[TenantContext], Any] | None = None,
        max_workers: int = 8,
    ) -> None:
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
        self._lease_provider_factory = lease_provider_factory
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="dap-agent-run")
        self._active_lock = Lock()
        self._active_runners: dict[str, ScopedAgentRunner] = {}

    def close(self) -> None:
        with self._active_lock:
            runners = list(self._active_runners.values())
        for r in runners:
            try:
                r.request_cancel()
            except Exception as exc:  # noqa: BLE001
                logger.warning("agent_run.shutdown_cancel_failed", error_type=type(exc).__name__)
        self._executor.shutdown(wait=True, cancel_futures=False)

    def list_models(self) -> list[ModelOption]:
        return self._models.list_models()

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
    ) -> tuple[Conversation, Branch]:
        ws = self._workspaces.get_workspace(ctx, workspace_id)
        if ws is None:
            raise ResourceNotFoundError(f"Workspace '{workspace_id}' not found")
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
    ) -> list[Conversation]:
        if workspace_id is not None:
            ws = self._workspaces.get_workspace(ctx, workspace_id)
            if ws is None:
                raise ResourceNotFoundError(f"Workspace '{workspace_id}' not found")
            authorize_workspace_access(ctx, ws, write=False)
        return self._conversations.list_conversations(ctx, workspace_id=workspace_id, limit=limit)

    def get_conversation(self, ctx: TenantContext, conversation_id: str) -> tuple[Conversation, list[Branch]]:
        conv = self._conversations.get_conversation(ctx, conversation_id)
        if conv is None:
            raise ResourceNotFoundError(f"Conversation '{conversation_id}' not found")
        ws = self._workspaces.get_workspace(ctx, conv.workspace_id)
        if ws is None:
            raise ResourceNotFoundError(f"Workspace '{conv.workspace_id}' not found")
        authorize_workspace_access(ctx, ws, write=False)
        return conv, self._conversations.list_branches(ctx, conv.conversation_id)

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
        return run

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
    ) -> RunRecord:
        clean_prompt = prompt.strip()
        if not clean_prompt and not attachment_ids:
            raise ValueError("Prompt or attachments required")
        branch = self._conversations.get_branch(ctx, branch_id)
        if branch is None:
            raise ResourceNotFoundError(f"Branch '{branch_id}' not found")
        conv, _branches = self.get_conversation(ctx, branch.conversation_id)

        effective_model = model_id or conv.model_id
        effective_perm = permission_mode or conv.permission_mode
        if effective_perm not in {"ask", "auto", "allow"}:
            raise ValueError(f"Unsupported permission_mode: {effective_perm!r}")
        effective_effort = reasoning_effort or "default"
        if effective_effort not in {"default", "quick", "think", "deep"}:
            raise ValueError(f"Unsupported reasoning_effort: {effective_effort!r}")

        sandbox_root = self._workspace_sandbox_root(ctx.tenant_id, branch.branch_id)
        attachment_refs, baseline_hashes = self._files.materialize_attachments_to_workspace(
            ctx,
            workspace_id=conv.workspace_id,
            attachment_ids=attachment_ids,
            sandbox_workspace_root=sandbox_root,
        )

        # Auto-title new conversations from the first user prompt.
        if conv.title == "New Conversation" and clean_prompt:
            self._conversations.update_conversation_title(ctx, conv.conversation_id, clean_prompt[:48])

        run_id = f"run_{uuid.uuid4().hex[:20]}"
        user_msg = MessageNode(
            node_id=f"msg_{uuid.uuid4().hex[:20]}",
            conversation_id=conv.conversation_id,
            branch_id=branch.branch_id,
            tenant_id=ctx.tenant_id,
            parent_node_id=branch.head_node_id,
            role="user",
            content=clean_prompt,
            attachments=attachment_refs,
            run_id=run_id,
        )
        self._conversations.append_message(ctx, user_msg)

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
            prompt_text=clean_prompt,
        )
        created_run = self._runs.create_run(ctx, run)

        # Enrich prompt with materialized file locations (clean references, no raw base64).
        effective_input = clean_prompt
        if attachment_refs:
            listed = "\n".join(f"- files/{ref.filename} ({ref.content_type}, {ref.size_bytes} bytes)" for ref in attachment_refs)
            effective_input = f"{clean_prompt}\n\n[Attached files available in workspace]:\n{listed}"

        self._executor.submit(
            self._execute_turn_background,
            ctx=ctx,
            conv=conv,
            branch=branch,
            run=created_run,
            sandbox_root=sandbox_root,
            baseline_hashes=baseline_hashes,
            action=lambda runner: runner.invoke(effective_input),
        )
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
        if run.principal_id != ctx.principal_id and ctx.role.value != "org_admin":
            raise AuthorizationError("Only the run owner or org_admin can control this run")

        cmd = RunCommand(
            command_id=f"cmd_{uuid.uuid4().hex[:20]}",
            run_id=run.run_id,
            tenant_id=ctx.tenant_id,
            principal_id=ctx.principal_id,
            idempotency_key=idempotency_key.strip(),
            command_type=command_type,
            payload=dict(payload or {}),
        )
        stored, created = self._runs.record_command(ctx, cmd)
        if not created:
            return stored  # Idempotent replay — never execute duplicate side effects.

        with self._active_lock:
            live_runner = self._active_runners.get(run.run_id)

        # Immediate in-flight commands
        if command_type is RunCommandType.CANCEL:
            if live_runner is not None:
                live_runner.request_cancel()
            else:
                self._runs.update_run_state(ctx, run.run_id, status=PlatformRunStatus.CANCELLED, completed=True)
            self._runs.mark_command_processed(ctx, stored.command_id)
            return stored

        if command_type is RunCommandType.PAUSE:
            if live_runner is not None:
                live_runner.request_pause()
            self._runs.mark_command_processed(ctx, stored.command_id)
            return stored

        if command_type is RunCommandType.STEER:
            text = str((payload or {}).get("text") or "").strip()
            if not text:
                raise ValueError("steer command requires non-empty text")
            if live_runner is not None:
                live_runner.steer(text)
            self._runs.mark_command_processed(ctx, stored.command_id)
            return stored

        if command_type is RunCommandType.FOLLOW_UP:
            text = str((payload or {}).get("text") or "").strip()
            if not text:
                raise ValueError("follow_up command requires non-empty text")
            if live_runner is not None:
                live_runner.follow_up(text)
            self._runs.mark_command_processed(ctx, stored.command_id)
            return stored

        # Resume commands (approve_tool, reject_tool, decide_tools, submit_human_input, continue)
        action = self._build_resume_action(command_type, payload or {})
        self._queue_resume(ctx=ctx, run=run, action=action, command_id=stored.command_id)
        return stored

    def _queue_resume(
        self,
        *,
        ctx: TenantContext,
        run: RunRecord,
        action: Callable[[ScopedAgentRunner], RunResult],
        command_id: str | None = None,
    ) -> None:
        branch = self._conversations.get_branch(ctx, run.branch_id)
        if branch is None:
            raise ResourceNotFoundError(f"Branch '{run.branch_id}' not found")
        conv, _ = self.get_conversation(ctx, run.conversation_id)
        sandbox_root = self._workspace_sandbox_root(ctx.tenant_id, branch.branch_id)
        from packages.platform_core.application.file_service import snapshot_workspace_files_hashes

        baseline_hashes = snapshot_workspace_files_hashes(sandbox_root)
        self._executor.submit(
            self._execute_turn_background,
            ctx=ctx,
            conv=conv,
            branch=branch,
            run=run,
            sandbox_root=sandbox_root,
            baseline_hashes=baseline_hashes,
            action=action,
            command_id=command_id,
        )

    def submit_human_input_secure(
        self,
        ctx: TenantContext,
        *,
        run_id: str,
        values: Mapping[str, Any],
        secrets: Mapping[str, str] | None = None,
    ) -> None:
        """Resume a human-input interrupt without persisting secret values.

        Secret fields travel separately to deep_agent_cli's SecretStore; they are never written
        to run_commands, chat messages, audit metadata, or the ordinary run event stream.
        """
        run = self.get_run(ctx, run_id)
        if run.principal_id != ctx.principal_id and ctx.role.value != "org_admin":
            raise AuthorizationError("Only the run owner or org_admin can submit input for this run")
        if run.status is not PlatformRunStatus.WAITING_INPUT:
            raise ValueError("Run is not waiting for human input")

        secret_map = {str(key): str(value) for key, value in (secrets or {}).items()}
        if overlap := set(secret_map) & set(values):
            raise ValueError(f"Secret fields must not be submitted in plain values: {', '.join(sorted(overlap))}")

        self._queue_resume(
            ctx=ctx,
            run=run,
            action=lambda runner: runner.submit_human_input(
                dict(values),
                secrets=secret_map or None,
            ),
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
            if not tcid:
                raise ValueError("approve_tool requires tool_call_id")
            return lambda r: r.approve_tool(tcid)
        if command_type is RunCommandType.REJECT_TOOL:
            tcid = str(payload.get("tool_call_id") or "")
            if not tcid:
                raise ValueError("reject_tool requires tool_call_id")
            msg = payload.get("message")
            return lambda r: r.reject_tool(tcid, str(msg) if msg else None)
        if command_type is RunCommandType.DECIDE_TOOLS:
            decisions = list(payload.get("decisions") or [])
            if not decisions:
                raise ValueError("decide_tools requires non-empty decisions")
            return lambda r: r.decide_tools(decisions)
        if command_type is RunCommandType.SUBMIT_HUMAN_INPUT:
            values = dict(payload.get("values") or {})
            return lambda r: r.submit_human_input(values)
        if command_type is RunCommandType.CONTINUE:
            return lambda r: r.continue_run()
        raise ValueError(f"Unsupported resume command: {command_type}")

    def _execute_turn_background(
        self,
        *,
        ctx: TenantContext,
        conv: Conversation,
        branch: Branch,
        run: RunRecord,
        sandbox_root: Path,
        baseline_hashes: dict[str, str],
        action: Callable[[ScopedAgentRunner], RunResult],
        command_id: str | None = None,
    ) -> None:
        initial_seq = self._runs.get_last_sequence(ctx, run.run_id)
        sink = _CoalescingRunEventSink(
            ctx=ctx,
            run_id=run.run_id,
            conversation_id=conv.conversation_id,
            branch_id=branch.branch_id,
            runs=self._runs,
            event_bus=self._bus,
            initial_sequence=initial_seq,
        )
        runner: ScopedAgentRunner | None = None
        try:
            self._runs.update_run_state(ctx, run.run_id, status=PlatformRunStatus.PREPARING, started=True)
            lease_provider = self._lease_provider_factory(ctx) if self._lease_provider_factory else None
            factory = PlatformRunnerFactory(
                runtime_data_dir=self._runtime_data_dir,
                lease_provider=lease_provider,
                owner_id=f"api-worker-{run.run_id}",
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
                permission_mode=run.permission_mode,
                skill_pins=self._builtin_skills,
            )
            model = self._models.build_model(
                run.model_id,
                session_id=branch.runtime_thread_id,
                reasoning_effort=run.reasoning_effort,
            )
            checkpointer = self._checkpointer_factory(ctx) if self._checkpointer_factory else None

            runner = factory.create_runner(
                scope=scope,
                model=model,
                checkpointer=checkpointer,
                event_sink=sink,
                extra_read_only_mounts=self._sandbox_toolchain_mounts,
                sandbox_env_set=self._sandbox_env_set,
            )
            with self._active_lock:
                self._active_runners[run.run_id] = runner

            self._runs.update_run_state(ctx, run.run_id, status=PlatformRunStatus.RUNNING)
            result = action(runner)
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
                            "description": c.get("description") or f"操作：{c.get('name', 'tool')}",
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
                fresh_branch = self._conversations.get_branch(ctx, branch.branch_id)
                assistant_msg = MessageNode(
                    node_id=f"msg_{uuid.uuid4().hex[:20]}",
                    conversation_id=conv.conversation_id,
                    branch_id=branch.branch_id,
                    tenant_id=ctx.tenant_id,
                    parent_node_id=fresh_branch.head_node_id if fresh_branch else None,
                    role="assistant",
                    content=result.output or "已生成产物文件。",
                    run_id=run.run_id,
                )
                self._conversations.append_message(ctx, assistant_msg)

            # Publish the terminal/interrupt boundary event before exposing the terminal status.
            # Otherwise an SSE reconnect can observe WAITING_APPROVAL/COMPLETED while the event
            # row is still uncommitted, return without a boundary event, and leave the UI active.
            sink.flush_terminal(extra_payload=pending_interaction)
            self._runs.update_run_state(
                ctx,
                run.run_id,
                status=final_status,
                output_text=result.output or "",
                error_message=RUN_FAILURE_MESSAGE if final_status is PlatformRunStatus.FAILED else None,
                pending_interaction=pending_interaction,
                completed=terminal,
            )

            if command_id is not None:
                self._runs.mark_command_processed(ctx, command_id, status="processed")
        except Exception as exc:  # noqa: BLE001 - sanitize all worker failures at this boundary
            logger.error("agent_run.failed", run_id=run.run_id, error_type=type(exc).__name__)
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
            )
            if command_id is not None:
                self._runs.mark_command_processed(ctx, command_id, status="failed")
        finally:
            with self._active_lock:
                self._active_runners.pop(run.run_id, None)
            if runner is not None:
                try:
                    runner.close()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("agent_run.runner_close_failed", run_id=run.run_id, error_type=type(exc).__name__)
