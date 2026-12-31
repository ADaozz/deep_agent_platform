"""Platform Runner Factory & ScopedAgentRunner wrapping deep-agent-core without rewriting the loop."""

from __future__ import annotations

import logging
import shutil
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from agent import AgentRunner, create_agent
from agent.bootstrap.runtime_settings import Settings
from agent.execution.policy import BindMount, SandboxConfig
from agent.runtime.contracts import RunResult
from agent.secrets.store import SecretStore
from agent.sessions.contracts import StopReason
from langchain.agents.middleware import AgentMiddleware
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import BaseTool
from langgraph.checkpoint.memory import InMemorySaver

from packages.contracts.runtime import (
    ContextArchiveSink,
    ExecutionCheck,
    ExecutionLease,
    ExecutionLeaseProvider,
    PlatformRunStatus,
    RunEventSink,
    RuntimeScope,
)
from packages.runtime_adapter.context_archive_hook import sync_archives
from packages.runtime_adapter.coordinator_runner import CoordinatorRunner
from packages.runtime_adapter.event_projector import PresentationProjector, map_run_result_status
from packages.runtime_adapter.execution_budget import EXECUTOR_FORBIDDEN_TOOLS, SessionExecutionGuard
from packages.runtime_adapter.leases import InMemoryExecutionLeaseProvider, LeaseConflictError
from packages.runtime_adapter.sandbox import tenant_backend
from packages.runtime_adapter.session_store import PlatformSessionStoreAdapter
from packages.runtime_adapter.skills_mount import (
    PLATFORM_SKILLS_MOUNT_POINT,
    SkillSnapshotMaterializer,
    acquire_snapshot_lock,
    release_snapshot_lock,
)

logger = logging.getLogger(__name__)


class ScopedAgentRunner:
    """Platform-scoped handle around a single deep-agent-core AgentRunner instance.

    Enforces:
    - Exclusive branch/thread lease (one active main runner per runtime_thread_id).
    - Read-only pinned skill mounts via extra_read_only_mounts.
    - ContextArchiveSink attachment for Base / Context Archive persistence.
    - Deterministic PresentationProjector for Level 0/1 Web UI events.
    """

    def __init__(
        self,
        *,
        scope: RuntimeScope,
        runner: AgentRunner,
        session_store: PlatformSessionStoreAdapter,
        lease: ExecutionLease,
        projector: PresentationProjector,
        skill_snapshot_dir: Path | None = None,
        skill_snapshot_lock: Any | None = None,
        archive_sink: ContextArchiveSink | None = None,
        on_event_callback: Callable[[Any], None] | None = None,
    ) -> None:
        self.scope = scope
        self.archive_sink = archive_sink
        self.runner = runner
        self.session_store = session_store
        self.lease = lease
        self.projector = projector
        self._on_event = on_event_callback or projector.on_event
        self.skill_snapshot_dir = skill_snapshot_dir
        self._skill_snapshot_lock = skill_snapshot_lock
        self._status = PlatformRunStatus.PREPARING
        self._closed = False

    @property
    def status(self) -> PlatformRunStatus:
        return self._status

    def _run_and_project(self, fn: Any, *args: Any, **kwargs: Any) -> RunResult:
        self._status = PlatformRunStatus.RUNNING
        self.projector.emit_state(PlatformRunStatus.RUNNING)
        result: RunResult = fn(
            *args,
            on_delta=self.projector.on_delta,
            on_event=self._on_event,
            **kwargs,
        )
        self.sync_archives()
        self._status = map_run_result_status(result.status)
        self.projector.on_run_result(result)
        return result

    def sync_archives(self) -> None:
        if self.archive_sink is not None:
            sync_archives(self.runner.prepared.graph, self.session_store.checkpointer, self.scope, self.archive_sink)

    def compact_context(self, *, force: bool = False) -> Any:
        outcome = self.runner.compact_context(reason="manual", force=force)
        self.sync_archives()
        return outcome

    def has_checkpoint(self) -> bool:
        config = {"configurable": {"thread_id": self.scope.runtime_thread_id, "checkpoint_ns": ""}}
        return self.session_store.checkpointer.get_tuple(config) is not None

    def has_resumable_checkpoint(self) -> bool:
        """True when LangGraph checkpoint holds unfinished pending nodes without an active interrupt."""
        state = self.runner.prepared.graph.get_state({"configurable": {"thread_id": self.scope.runtime_thread_id}})
        if state is None or not getattr(state, "next", None):
            return False
        return self.runner.current_interrupt() is None

    def seed_history(self, history: Sequence[tuple[str, str, str]]) -> None:
        """Initialize an empty thread with visible text only, without resuming any source task."""
        graph = self.runner.prepared.graph
        config = {"configurable": {"thread_id": self.scope.runtime_thread_id}}
        if self.has_checkpoint():
            raise RuntimeError("Cannot seed an existing runtime thread")
        types = {"user": HumanMessage, "assistant": AIMessage, "system": AIMessage}
        messages = [types[role](id=node_id, content=text) for node_id, role, text in history if role in types and text]
        if messages:
            graph.update_state(config, {"messages": messages}, as_node="__start__")

    def invoke(self, text: str) -> RunResult:
        return self._run_and_project(self.runner.invoke, text)

    def resume_or_invoke(self, text: str) -> RunResult:
        """Resume from an unfinished LangGraph checkpoint if available; otherwise re-run the prompt without duplicating user messages."""
        if self.has_resumable_checkpoint():
            def _resume_checkpoint(*, on_delta: Any = None, on_event: Any = None) -> RunResult:
                self.runner._require_active_session()
                self.runner.control.set_defer_steering(False)
                if self.runner._resume_context is not None:
                    self.runner._resume_context.armed = True
                if self.runner.session_store is not None:
                    self.runner.session_store.touch(self.runner.thread_id, last_run_status=StopReason.PENDING)
                return self.runner._stream(None, on_delta=on_delta, on_event=on_event)

            return self._run_and_project(_resume_checkpoint)
        return self.invoke(text)

    def submit_human_input(
        self,
        values: dict[str, Any],
        *,
        secrets: Mapping[str, Any] | None = None,
        overwrite_secrets: bool = False,
    ) -> RunResult:
        return self._run_and_project(
            self.runner.submit_human_input,
            values,
            secrets=secrets,
            overwrite_secrets=overwrite_secrets,
        )

    def continue_run(self) -> RunResult:
        return self._run_and_project(self.runner.continue_run)

    def request_pause(self) -> None:
        self.runner.request_pause()

    def request_cancel(self) -> None:
        self._status = PlatformRunStatus.CANCELLING
        self.projector.emit_state(PlatformRunStatus.CANCELLING)
        self.runner.request_cancel()

    def steer(self, text: str) -> None:
        self.runner.steer(text)

    def follow_up(self, text: str) -> None:
        self.runner.follow_up(text)

    def deliver_notifications(self) -> RunResult | None:
        return self.runner.deliver_notifications(
            on_delta=self.projector.on_delta,
            on_event=self._on_event,
        )

    def close(self) -> None:
        if self._closed:
            return
        self._status = PlatformRunStatus.CLEANUP_PENDING
        # AgentRunner.close() can refuse to release a still-active sandbox: keep the lease held until it succeeds.
        self.runner.close()
        first_err: Exception | None = None
        try:
            self.session_store.close()
        except Exception as exc:  # noqa: BLE001
            first_err = exc
        finally:
            if self.skill_snapshot_dir is not None:
                snap_dir = self.skill_snapshot_dir
                self.skill_snapshot_dir = None
                try:
                    shutil.rmtree(snap_dir, ignore_errors=True)
                finally:
                    release_snapshot_lock(snap_dir, self._skill_snapshot_lock)
                    self._skill_snapshot_lock = None
            try:
                self.lease.release()
            except Exception as exc:  # noqa: BLE001
                first_err = first_err or exc
            self._closed = True
        if first_err is not None:
            raise first_err


class PlatformRunnerFactory:
    """Creates isolated ScopedAgentRunner instances backed by deep-agent-core."""

    def __init__(
        self,
        *,
        runtime_data_dir: Path,
        lease_provider: ExecutionLeaseProvider | None = None,
        owner_id: str = "platform-worker",
    ) -> None:
        self._runtime_data_dir = runtime_data_dir
        self._runtime_data_dir.mkdir(parents=True, exist_ok=True)
        self._lease_provider = lease_provider or InMemoryExecutionLeaseProvider()
        self._owner_id = owner_id
        self._skill_materializer = SkillSnapshotMaterializer(runtime_data_dir / "skill_snapshots")

    def create_runner(
        self,
        *,
        scope: RuntimeScope,
        model: BaseChatModel,
        checkpointer: Any | None = None,
        extra_tools: list[BaseTool] | None = None,
        extra_middleware: Sequence[AgentMiddleware] | None = None,
        instructions: str | None = None,
        settings: Settings | None = None,
        mcp_manager: Any | None = None,
        secret_store: SecretStore | None = None,
        archive_sink: ContextArchiveSink | None = None,
        event_sink: RunEventSink | None = None,
        env_overrides: Mapping[str, str] | None = None,
        extra_read_only_mounts: tuple[BindMount, ...] = (),
        sandbox_env_set: Mapping[str, str] | None = None,
        on_session_summary_requested: Callable[[Any], None] | None = None,
        require_active: ExecutionCheck | None = None,
    ) -> ScopedAgentRunner | CoordinatorRunner:
        lease = self._lease_provider.try_acquire(scope.runtime_thread_id, owner_id=self._owner_id)
        if lease is None:
            raise LeaseConflictError(f"Runtime thread already leased: {scope.runtime_thread_id}")

        skill_snapshot_dir = None
        skill_snapshot_lock = None
        try:
            if scope.is_coordinator:
                return CoordinatorRunner(
                    scope=scope, model=model, instructions=instructions, lease=lease,
                    tools=extra_tools or (), event_sink=event_sink,
                )
            scope.workspace_root.mkdir(parents=True, exist_ok=True)
            tenant_state_dir = self._runtime_data_dir / "tenants" / scope.tenant_id / scope.branch_id
            tenant_state_dir.mkdir(parents=True, exist_ok=True)

            # Separate config_dir per tenant/branch so SubAgent logs & secrets never cross tenant boundaries.
            isolated_config_dir = tenant_state_dir / "config"
            isolated_config_dir.mkdir(parents=True, exist_ok=True)

            skill_snapshot_dir, skill_ro_mounts = self._skill_materializer.materialize(
                run_id=scope.run_id,
                pins=scope.skill_pins,
            )
            if skill_snapshot_dir is not None:
                skill_snapshot_lock = acquire_snapshot_lock(skill_snapshot_dir)

            sandbox_cfg = SandboxConfig(
                workspace=scope.workspace_root,
                mode=scope.sandbox_mode,  # type: ignore[arg-type]
                extra_read_only_mounts=(*skill_ro_mounts, *extra_read_only_mounts),
                env_set=dict(sandbox_env_set or {}),
                protected_config_dir=isolated_config_dir,
                fixed_mode=True,
            )

            backend_selection = tenant_backend(sandbox_cfg)
            base_settings = settings or Settings()
            # Enforce blocked_tool_patterns across built-in tools so BOTH main agent and spawned SubAgents inherit hidden_tools.
            merged_hidden = list(base_settings.hidden_tools)
            if scope.blocked_tool_patterns:
                import fnmatch

                from agent.tools.catalog import node_tools

                builtin_names = set(node_tools("root")) | set(node_tools("sync")) | {
                    "execute", "read_file", "write_file", "edit_file", "ls", "glob", "grep",
                    "web_search", "web_fetch", "read_video", "task", "start_task",
                }
                for tname in sorted(builtin_names):
                    tl = tname.lower()
                    for raw_pat in scope.blocked_tool_patterns:
                        pat = str(raw_pat or "").strip().lower()
                        if not pat:
                            continue
                        if (("*" in pat or "?" in pat) and fnmatch.fnmatch(tl, pat)) or pat == tl or pat in tl:
                            if tname not in merged_hidden:
                                merged_hidden.append(tname)
                            break
            # Guard SubAgent model against scope.allowed_model_ids so subagents can NEVER bypass the org/project model whitelist.
            effective_subagents = base_settings.subagents
            if scope.execution_role == "session_executor":
                effective_subagents = replace(effective_subagents, enabled=False)
                merged_hidden.extend(sorted(EXECUTOR_FORBIDDEN_TOOLS.difference(merged_hidden)))
                extra_middleware = [SessionExecutionGuard(scope, lease, require_active), *(extra_middleware or ())]
            if scope.allowed_model_ids is not None and effective_subagents.model is not None:
                allowed_lower = {m.strip().lower() for m in scope.allowed_model_ids if m.strip()}
                sub_prof = next((p for p in base_settings.llm_profiles if p.id == effective_subagents.model), None)
                sub_candidates = {
                    effective_subagents.model.strip().lower(),
                    str(getattr(sub_prof, "model", "") or "").strip().lower(),
                } - {""}
                if not (sub_candidates & allowed_lower):
                    effective_subagents = replace(effective_subagents, model=None)
            effective_settings = replace(
                base_settings,
                config_dir=isolated_config_dir,
                sandbox=sandbox_cfg,
                hidden_tools=tuple(merged_hidden),
                subagents=effective_subagents,
            )
            effective_saver = checkpointer if checkpointer is not None else InMemorySaver()
            session_store = PlatformSessionStoreAdapter(
                checkpointer=effective_saver,
                state_dir=tenant_state_dir,
                lease_provider=InMemoryExecutionLeaseProvider(),  # Outer lease already enforces exclusivity.
                owner_id=self._owner_id,
            )

            filtered_extra_tools = extra_tools
            if extra_tools and scope.blocked_tool_patterns:
                import fnmatch

                def _is_tool_blocked(tool_name: str) -> bool:
                    tl = tool_name.strip().lower()
                    for raw_pat in scope.blocked_tool_patterns:
                        pat = str(raw_pat or "").strip().lower()
                        if not pat:
                            continue
                        if (("*" in pat or "?" in pat) and fnmatch.fnmatch(tl, pat)) or pat == tl or pat in tl:
                            return True
                    return False

                filtered_extra_tools = [t for t in extra_tools if not _is_tool_blocked(str(getattr(t, "name", "") or ""))]

            skills_arg = [PLATFORM_SKILLS_MOUNT_POINT] if skill_ro_mounts else None
            # Platform agents execute authorized tools autonomously without CLI tool-call approval prompts;
            # unauthorized or policy-blocked tools are excluded/rejected via hidden_tools and middleware.
            prepared = create_agent(
                model=model,
                checkpointer=effective_saver,
                instructions=instructions,
                extra_tools=filtered_extra_tools,
                extra_middleware=extra_middleware,
                interrupt_on=None,
                skills=skills_arg,
                settings=effective_settings,
                backend=backend_selection.backend,
                backend_selection=backend_selection,
                sandbox_config=sandbox_cfg,
                mcp=mcp_manager,
                permission_mode="allow",
                thread_id=scope.runtime_thread_id,
            )

            projector = PresentationProjector(scope=scope, sink=event_sink)
            effective_secrets = secret_store or SecretStore(isolated_config_dir, environ=dict(env_overrides or {}))

            def _on_event(event: Any) -> None:
                if (
                    on_session_summary_requested is not None
                    and getattr(event, "type", None) == "session_summary_requested"
                ):
                    try:
                        on_session_summary_requested(getattr(event, "result", None))
                    except Exception as exc:  # noqa: BLE001 - optional summary must not break execution
                        logger.debug("on_session_summary_requested callback failed: %s", type(exc).__name__)
                projector.on_event(event)

            runner = AgentRunner(
                prepared=prepared,
                model=model,
                checkpointer=effective_saver,
                thread_id=scope.runtime_thread_id,
                on_delta=projector.on_delta,
                on_event=_on_event,
                session_store=session_store,
                workspace=scope.workspace_root,
                settings=effective_settings,
                mcp_manager=mcp_manager,
                secret_store=effective_secrets,
            )

            return ScopedAgentRunner(
                scope=scope,
                runner=runner,
                session_store=session_store,
                lease=lease,
                projector=projector,
                archive_sink=archive_sink,
                skill_snapshot_dir=skill_snapshot_dir,
                skill_snapshot_lock=skill_snapshot_lock,
                on_event_callback=_on_event,
            )
        except BaseException:
            lease.release()
            if skill_snapshot_dir is not None:
                shutil.rmtree(skill_snapshot_dir, ignore_errors=True)
                release_snapshot_lock(skill_snapshot_dir, skill_snapshot_lock)
            raise
