"""Runtime adapter package wrapping deep-agent-core for multi-tenant platform execution."""

from packages.runtime_adapter.context_archive_hook import sync_archives
from packages.runtime_adapter.dynamic_capabilities import (
    DISCOVER_TOOLS_NAME,
    DYNAMIC_CAPABILITIES_STATE_KEY,
    CapabilityDiscoveryService,
    DynamicCapabilityMiddleware,
)
from packages.runtime_adapter.event_projector import PresentationProjector, map_run_result_status, project_run_trace
from packages.runtime_adapter.leases import InMemoryExecutionLease, InMemoryExecutionLeaseProvider, LeaseConflictError
from packages.runtime_adapter.runner_factory import PlatformRunnerFactory, ScopedAgentRunner
from packages.runtime_adapter.session_store import PlatformSessionStoreAdapter
from packages.runtime_adapter.session_summary import (
    extract_summary_profile,
    fallback_conversation_title,
    generate_core_conversation_title,
)
from packages.runtime_adapter.skills_mount import (
    PLATFORM_SKILLS_MOUNT_POINT,
    SkillSnapshotError,
    SkillSnapshotMaterializer,
)

__all__ = [
    "DISCOVER_TOOLS_NAME",
    "DYNAMIC_CAPABILITIES_STATE_KEY",
    "PLATFORM_SKILLS_MOUNT_POINT",
    "CapabilityDiscoveryService",
    "DynamicCapabilityMiddleware",
    "InMemoryExecutionLease",
    "InMemoryExecutionLeaseProvider",
    "LeaseConflictError",
    "PlatformRunnerFactory",
    "PlatformSessionStoreAdapter",
    "PresentationProjector",
    "ScopedAgentRunner",
    "SkillSnapshotError",
    "SkillSnapshotMaterializer",
    "extract_summary_profile",
    "fallback_conversation_title",
    "generate_core_conversation_title",
    "map_run_result_status",
    "project_run_trace",
    "sync_archives",
]
