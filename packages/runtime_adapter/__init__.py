"""Runtime adapter package wrapping deep_agent_cli for multi-tenant platform execution."""

from packages.runtime_adapter.context_archive_hook import attach_context_archive_sink
from packages.runtime_adapter.event_projector import PresentationProjector, map_run_result_status
from packages.runtime_adapter.leases import InMemoryExecutionLease, InMemoryExecutionLeaseProvider, LeaseConflictError
from packages.runtime_adapter.runner_factory import PlatformRunnerFactory, ScopedAgentRunner
from packages.runtime_adapter.session_store import PlatformSessionStoreAdapter
from packages.runtime_adapter.skills_mount import (
    PLATFORM_SKILLS_MOUNT_POINT,
    SkillSnapshotError,
    SkillSnapshotMaterializer,
)

__all__ = [
    "PLATFORM_SKILLS_MOUNT_POINT",
    "InMemoryExecutionLease",
    "InMemoryExecutionLeaseProvider",
    "LeaseConflictError",
    "PlatformRunnerFactory",
    "PlatformSessionStoreAdapter",
    "PresentationProjector",
    "ScopedAgentRunner",
    "SkillSnapshotError",
    "SkillSnapshotMaterializer",
    "attach_context_archive_sink",
    "map_run_result_status",
]
