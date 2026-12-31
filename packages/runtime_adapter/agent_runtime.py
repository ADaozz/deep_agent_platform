"""Bind the platform execution scope to deep-agent-core at the worker boundary."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent.execution.policy import BindMount

from packages.contracts.capabilities import DynamicToolCapabilityProvider
from packages.contracts.runtime import (
    ContextArchiveRecord,
    ContextArchiveSink,
    ExecutionCheck,
    ExecutionLeaseProvider,
    RunEventSink,
    RuntimeModel,
    RuntimeScope,
)
from packages.platform_core.domain.scope import ExecutionSource
from packages.platform_core.domain.tenancy import TenantContext
from packages.runtime_adapter.coordinator_runner import CoordinatorRunner
from packages.runtime_adapter.dynamic_capabilities import DynamicCapabilityMiddleware
from packages.runtime_adapter.runner_factory import PlatformRunnerFactory, ScopedAgentRunner
from packages.runtime_adapter.session_summary import (
    extract_summary_profile,
    fallback_conversation_title,
    generate_core_conversation_title,
)


@dataclass(frozen=True)
class CoreRuntime:
    data_dir: Path
    toolchain_mounts: tuple[BindMount, ...]
    sandbox_env: Mapping[str, str]
    checkpointer: Callable[..., Any]
    leases: Callable[[TenantContext], ExecutionLeaseProvider]
    archives: Callable[[TenantContext, str | None, Callable[[ContextArchiveRecord], None] | None], ContextArchiveSink]

    fallback_title = staticmethod(fallback_conversation_title)
    generate_title = staticmethod(generate_core_conversation_title)

    @staticmethod
    def can_summarize(model: RuntimeModel) -> bool:
        return extract_summary_profile(model.settings) is not None

    def workspace(self, tenant_id: str, branch_id: str) -> Path:
        root = self.data_dir / "workspaces"
        for key in (tenant_id, branch_id):
            if not key or key in {".", ".."} or "/" in key or "\\" in key:
                raise ValueError("Invalid workspace scope")
            root /= key
            if root.is_symlink():
                raise ValueError("Invalid workspace directory")
        for name in ("files", "tmp"):
            if (root / name).is_symlink():
                raise ValueError("Invalid workspace directory")
            (root / name).mkdir(parents=True, exist_ok=True)
        return root

    def create_runner(
        self, ctx: TenantContext, scope: RuntimeScope, model: RuntimeModel, *,
        providers: Sequence[DynamicToolCapabilityProvider], event_sink: RunEventSink | None,
        instructions: str = "", on_archive: Callable[[ContextArchiveRecord], None] | None = None,
        on_summary: Callable[[Any], None] | None = None,
        extra_tools: Sequence[Any] | None = None,
        require_active: ExecutionCheck | None = None,
    ) -> ScopedAgentRunner | CoordinatorRunner:
        is_chat = scope.execution_source == ExecutionSource.CHAT
        is_group = scope.execution_source == ExecutionSource.GROUP
        persistent = is_chat or is_group
        factory = PlatformRunnerFactory(
            runtime_data_dir=self.data_dir, lease_provider=self.leases(ctx) if persistent else None,
            owner_id=f"{'agent' if is_chat else 'grp'}-worker-{scope.run_id}",
        )
        if scope.is_coordinator:
            return factory.create_runner(
                scope=scope, model=model.client, event_sink=event_sink,
                instructions=instructions, extra_tools=list(extra_tools or ()),
            )
        base = model.settings.agent_instructions if model.settings else None
        if instructions:
            base = f"{base}\n\n{instructions}".strip() if base else instructions
        saver = self.checkpointer(ctx, visibility="private") if is_group else self.checkpointer(ctx) if is_chat else None
        return factory.create_runner(
            scope=scope, model=model.client, settings=model.settings, event_sink=event_sink, instructions=base,
            checkpointer=saver,
            archive_sink=self.archives(ctx, scope.project_id, on_archive) if is_chat else None,
            extra_tools=list(extra_tools) if extra_tools else None,
            extra_middleware=[DynamicCapabilityMiddleware(scope=scope, providers=providers)] if providers else None,
            extra_read_only_mounts=self.toolchain_mounts, sandbox_env_set=self.sandbox_env,
            on_session_summary_requested=on_summary, require_active=require_active,
        )
