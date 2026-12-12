"""Platform Runner Factory & ScopedAgentRunner wrapping deep_agent_cli without rewriting the loop."""

from __future__ import annotations

import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from agent import AgentRunner, create_agent
from agent.bootstrap.config import Settings
from agent.execution.backend import BackendSelection, BubblewrapBackend, WorkspaceCompositeBackend, select_backend
from agent.execution.layout import sandbox_environment
from agent.execution.policy import BindMount, SandboxConfig
from agent.execution.types import ExecutionMode, SandboxUnavailableError
from agent.runtime.contracts import RunResult
from agent.secrets.store import SecretStore
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.checkpoint.memory import InMemorySaver

from packages.contracts.runtime import (
    ContextArchiveSink,
    ExecutionLease,
    ExecutionLeaseProvider,
    PlatformRunStatus,
    RunEventSink,
    RuntimeScope,
)
from packages.runtime_adapter.context_archive_hook import attach_context_archive_sink
from packages.runtime_adapter.event_projector import PresentationProjector, map_run_result_status
from packages.runtime_adapter.leases import InMemoryExecutionLeaseProvider, LeaseConflictError
from packages.runtime_adapter.session_store import PlatformSessionStoreAdapter
from packages.runtime_adapter.skills_mount import PLATFORM_SKILLS_MOUNT_POINT, SkillSnapshotMaterializer


class _TenantBackend(WorkspaceCompositeBackend):
    def apply_sandbox_mode(self, mode: str) -> None:
        # Upstream mode changes reattach the CLI user's writable skills directory.
        raise PermissionError("Sandbox mode is fixed for the lifetime of a tenant run")


def _tenant_backend(config: SandboxConfig) -> BackendSelection:
    # Configure both shell mounts and file-tool routing before the first worker starts.
    selected = select_backend(config, check=False)
    executor = getattr(selected.backend, "executor", None)
    if not isinstance(executor, BubblewrapBackend):
        raise SandboxUnavailableError("Tenant execution requires Bubblewrap")
    executor.reconfigure(executor.config, None, sandbox_environment(executor.config))
    try:
        probe = executor.execute("test ! -e /skills", timeout=5)
        if probe.exit_code != 0:
            raise SandboxUnavailableError("Tenant sandbox failed its isolation check")
    finally:
        if not executor.pool.shutdown("tenant preflight finished"):
            raise SandboxUnavailableError("Sandbox preflight did not terminate")
    return BackendSelection(_TenantBackend(executor, skills_dir=None), ExecutionMode.SANDBOXED)


class ScopedAgentRunner:
    """Platform-scoped handle around a single deep_agent_cli AgentRunner instance.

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
    ) -> None:
        self.scope = scope
        self.runner = runner
        self.session_store = session_store
        self.lease = lease
        self.projector = projector
        self.skill_snapshot_dir = skill_snapshot_dir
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
            on_event=self.projector.on_event,
            **kwargs,
        )
        self._status = map_run_result_status(result.status)
        self.projector.on_run_result(result)
        return result

    def invoke(self, text: str) -> RunResult:
        return self._run_and_project(self.runner.invoke, text)

    def approve_tool(self, tool_call_id: str) -> RunResult:
        return self._run_and_project(self.runner.approve_tool, tool_call_id)

    def reject_tool(self, tool_call_id: str, message: str | None = None) -> RunResult:
        return self._run_and_project(self.runner.reject_tool, tool_call_id, message)

    def decide_tools(self, decisions: Sequence[dict[str, Any]]) -> RunResult:
        return self._run_and_project(self.runner.decide_tools, decisions)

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
            on_event=self.projector.on_event,
        )

    def close(self) -> None:
        if self._closed:
            return
        self._status = PlatformRunStatus.CLEANUP_PENDING
        # AgentRunner.close() can refuse to release a still-active sandbox. Allow retry.
        self.runner.close()
        self.session_store.close()
        if self.skill_snapshot_dir is not None:
            shutil.rmtree(self.skill_snapshot_dir)
            self.skill_snapshot_dir = None
        self.lease.release()
        self._closed = True


class PlatformRunnerFactory:
    """Creates isolated ScopedAgentRunner instances backed by deep_agent_cli."""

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
        interrupt_on: dict[str, Any] | None = None,
        instructions: str | None = None,
        settings: Settings | None = None,
        mcp_manager: Any | None = None,
        secret_store: SecretStore | None = None,
        archive_sink: ContextArchiveSink | None = None,
        event_sink: RunEventSink | None = None,
        env_overrides: Mapping[str, str] | None = None,
        extra_read_only_mounts: tuple[BindMount, ...] = (),
        sandbox_env_set: Mapping[str, str] | None = None,
    ) -> ScopedAgentRunner:
        lease = self._lease_provider.try_acquire(scope.runtime_thread_id, owner_id=self._owner_id)
        if lease is None:
            raise LeaseConflictError(f"Runtime thread already leased: {scope.runtime_thread_id}")

        skill_snapshot_dir = None
        try:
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

            sandbox_cfg = SandboxConfig(
                workspace=scope.workspace_root,
                mode=scope.sandbox_mode,  # type: ignore[arg-type]
                extra_read_only_mounts=(*skill_ro_mounts, *extra_read_only_mounts),
                env_set=dict(sandbox_env_set or {}),
                protected_config_dir=isolated_config_dir,
            )

            backend_selection = _tenant_backend(sandbox_cfg)
            effective_settings = settings or Settings(config_dir=isolated_config_dir)
            effective_saver = checkpointer if checkpointer is not None else InMemorySaver()
            session_store = PlatformSessionStoreAdapter(
                checkpointer=effective_saver,
                state_dir=tenant_state_dir,
                lease_provider=InMemoryExecutionLeaseProvider(),  # Outer lease already enforces exclusivity.
                owner_id=self._owner_id,
            )

            skills_arg = [PLATFORM_SKILLS_MOUNT_POINT] if skill_ro_mounts else None
            prepared = create_agent(
                model=model,
                checkpointer=effective_saver,
                instructions=instructions,
                extra_tools=extra_tools,
                interrupt_on=interrupt_on,
                skills=skills_arg,
                settings=effective_settings,
                backend=backend_selection.backend,
                backend_selection=backend_selection,
                sandbox_config=sandbox_cfg,
                mcp=mcp_manager,
                permission_mode=scope.permission_mode,
                thread_id=scope.runtime_thread_id,
            )

            if archive_sink is not None and prepared.context_manager is not None:
                attach_context_archive_sink(prepared.context_manager, scope=scope, sink=archive_sink)

            projector = PresentationProjector(scope=scope, sink=event_sink)
            effective_secrets = secret_store or SecretStore(isolated_config_dir, environ=dict(env_overrides or {}))

            runner = AgentRunner(
                prepared=prepared,
                model=model,
                checkpointer=effective_saver,
                thread_id=scope.runtime_thread_id,
                on_delta=projector.on_delta,
                on_event=projector.on_event,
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
                skill_snapshot_dir=skill_snapshot_dir,
            )
        except BaseException:
            lease.release()
            if skill_snapshot_dir is not None:
                shutil.rmtree(skill_snapshot_dir)
            raise
