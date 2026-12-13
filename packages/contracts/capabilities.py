"""Contracts for runtime dynamic capability discovery, activation state, and extension boundaries.

Keep Tool, Skill, Connector, and Credential distinct at the contract boundary:
- Tool: dynamically alters the model-visible tool set and instructions.
- Skill: lazily loads skill guidance, resources, and scripts.
- Connector: discovers authorized external services and exposes their tools on demand.
- Credential: consumed exclusively on the trusted execution side, never exposed to prompts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from packages.contracts.runtime import RuntimeScope


class CapabilityKind(StrEnum):
    """Distinct capability categories (never collapsed into one monolithic abstraction)."""

    TOOL = "tool"
    SKILL = "skill"
    CONNECTOR = "connector"
    CREDENTIAL = "credential"


class CapabilityActivationState(StrEnum):
    """Lifecycle states of a run-scoped dynamic capability."""

    DISCOVERED = "discovered"
    ACTIVATED = "activated"
    EXECUTING = "executing"
    DEACTIVATED = "deactivated"
    REVOKED = "revoked"


@dataclass(frozen=True)
class ToolCapabilityManifest:
    """Authorized metadata returned by discovery for a dynamic tool capability."""

    capability_id: str
    capability_version: str
    title: str
    description: str
    tool_summaries: tuple[tuple[str, str], ...]
    discovery_keywords: tuple[str, ...]
    scope_summary: str
    authorized_scope: Mapping[str, Any] = field(default_factory=dict)
    requires_approval: bool = False
    kind: CapabilityKind = CapabilityKind.TOOL

    @property
    def tool_names(self) -> tuple[str, ...]:
        return tuple(name for name, _ in self.tool_summaries)


@dataclass(frozen=True)
class SkillCapabilityRef:
    """Boundary contract for lazily loaded skills (distinct from dynamic model tools)."""

    skill_id: str
    version: str
    summary: str
    mount_path: str
    kind: CapabilityKind = CapabilityKind.SKILL


@dataclass(frozen=True)
class ConnectorCapabilityRef:
    """Boundary contract for authorized external connectors discovered on demand."""

    connector_id: str
    service_name: str
    summary: str
    authorized_tools: tuple[str, ...] = ()
    kind: CapabilityKind = CapabilityKind.CONNECTOR


@dataclass(frozen=True)
class CredentialConsumerRef:
    """Boundary contract for trusted-side credential consumption (never sent to models)."""

    credential_id: str
    consumer_id: str
    scope: str
    kind: CapabilityKind = CapabilityKind.CREDENTIAL


@dataclass(frozen=True)
class CapabilityStateRecord:
    """Serializable per-run, per-branch dynamic capability state stored in checkpoint state."""

    run_id: str
    branch_id: str
    capability_id: str
    capability_version: str
    activation_state: CapabilityActivationState
    authorized_scope: Mapping[str, Any] = field(default_factory=dict)
    remaining_budget: int | None = None
    tool_names: tuple[str, ...] = ()
    idle_steps: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "branch_id": self.branch_id,
            "capability_id": self.capability_id,
            "capability_version": self.capability_version,
            "activation_state": self.activation_state.value,
            "authorized_scope": dict(self.authorized_scope),
            "remaining_budget": self.remaining_budget,
            "tool_names": list(self.tool_names),
            "idle_steps": self.idle_steps,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> CapabilityStateRecord:
        raw_budget = raw.get("remaining_budget")
        budget = int(raw_budget) if isinstance(raw_budget, int) and not isinstance(raw_budget, bool) else None
        raw_idle = raw.get("idle_steps", 0)
        idle_steps = int(raw_idle) if isinstance(raw_idle, int) and not isinstance(raw_idle, bool) else 0
        raw_scope = raw.get("authorized_scope")
        return cls(
            run_id=str(raw.get("run_id") or ""),
            branch_id=str(raw.get("branch_id") or ""),
            capability_id=str(raw.get("capability_id") or ""),
            capability_version=str(raw.get("capability_version") or ""),
            activation_state=CapabilityActivationState(str(raw.get("activation_state") or "deactivated")),
            authorized_scope=dict(raw_scope) if isinstance(raw_scope, Mapping) else {},
            remaining_budget=budget,
            tool_names=tuple(str(t) for t in (raw.get("tool_names") or ()) if t),
            idle_steps=idle_steps,
        )


@runtime_checkable
class DynamicToolCapabilityProvider(Protocol):
    """Port implemented by platform capabilities that dynamically inject tools at runtime."""

    capability_id: str
    capability_version: str
    tool_names: tuple[str, ...]

    def describe(self, scope: RuntimeScope) -> ToolCapabilityManifest | None:
        """Return manifest if currently authorized for scope; None hides unauthorized tools."""
        ...

    def authorize(
        self,
        scope: RuntimeScope,
        record: CapabilityStateRecord | None = None,
    ) -> tuple[bool, dict[str, Any] | None, str | None]:
        """Live-verify identity, permissions, and scope before model injection or tool execution.

        Returns `(authorized, refreshed_scope, denial_reason)`.
        """
        ...

    def remaining_budget(self, scope: RuntimeScope) -> int | None:
        """Read authoritative remaining budget (e.g. persisted DB call quota)."""
        ...

    def build_tools(self, scope: RuntimeScope, record: CapabilityStateRecord) -> Sequence[Any]:
        """Lazily build concrete executable tool instances bound to trusted runtime context."""
        ...

    def instructions(self, scope: RuntimeScope, record: CapabilityStateRecord) -> str:
        """Return capability-specific instructions injected ONLY while capability is active."""
        ...

    def pre_discovery_hint(self, scope: RuntimeScope) -> str | None:
        """Optional concise scope constraint note when an explicit scope was pinned by the user."""
        ...
