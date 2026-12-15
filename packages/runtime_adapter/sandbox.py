"""Tenant execution requires an isolated Bubblewrap workspace."""

from agent.execution.backend import BackendSelection, BubblewrapBackend, select_backend
from agent.execution.policy import SandboxConfig
from agent.execution.types import SandboxUnavailableError


def tenant_backend(config: SandboxConfig) -> BackendSelection:
    # Configure both shell mounts and file-tool routing before the first worker starts.
    selected = select_backend(config, check=False)
    executor = getattr(selected.backend, "executor", None)
    if not isinstance(executor, BubblewrapBackend):
        raise SandboxUnavailableError("Tenant execution requires Bubblewrap")
    try:
        probe = executor.execute("test ! -e /skills", timeout=5)
        if probe.exit_code != 0:
            raise SandboxUnavailableError("Tenant sandbox failed its isolation check")
    finally:
        if not executor.pool.shutdown("tenant preflight finished"):
            raise SandboxUnavailableError("Sandbox preflight did not terminate")
    return selected
