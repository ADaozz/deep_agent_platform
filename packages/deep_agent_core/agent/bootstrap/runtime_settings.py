"""Runtime configuration values without product configuration discovery."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from agent.context.contracts import CompactionConfig
from agent.execution.policy import (
    SandboxConfig,
)
from agent.models.catalog import ModelCatalog
from agent.models.profile import (
    DEFAULT_REQUEST_TIMEOUT,
    ModelProfile,
)
from agent.subagents.configuration import SubAgentConfig


def _default_profiles() -> tuple[ModelProfile, ...]:
    return (ModelProfile(id="default", model="qwen3.5-plus", api_key="sk-local", base_url="http://localhost:8000/v1"),)


@dataclass(frozen=True)
class Settings:
    llm_profiles: tuple[ModelProfile, ...] = field(default_factory=_default_profiles)
    llm_default: str = "default"
    subagents: SubAgentConfig = field(default_factory=SubAgentConfig)
    sandbox: SandboxConfig = field(default_factory=SandboxConfig)
    state_path: Path | None = None
    config_dir: Path | None = None
    source_path: Path | None = None
    agent_instructions: str | None = None
    ui_timezone: str = "UTC"
    hidden_tools: tuple[str, ...] = ()
    resolved_deepseek_api_key: str | None = field(default=None, repr=False)
    trust_env: bool = False
    http_proxy_mode: str = "inherit"
    request_timeout: float = DEFAULT_REQUEST_TIMEOUT
    compaction: CompactionConfig = field(default_factory=CompactionConfig)
    redaction_replacements: tuple[tuple[str, str], ...] = ()

    def effective_compaction_fraction(self, model_fraction: float | None = None) -> float:
        return self.compaction.effective_trigger_fraction(model_fraction)

    def __post_init__(self) -> None:
        if not isinstance(self.compaction, CompactionConfig):
            raise ValueError("agent.compaction must be a CompactionConfig")
        if not isinstance(self.trust_env, bool):
            raise ValueError("trust_env must be a boolean")
        if self.http_proxy_mode not in ("inherit", "auto"):
            raise ValueError("http_proxy_mode must be inherit or auto")
        profile = self.active_profile
        if self.subagents.model is not None:
            if (profile := next((p for p in self.llm_profiles if p.id == self.subagents.model), None)) is None:
                raise ValueError(f"Unknown subagents.model: {self.subagents.model}")
        if self.subagents.reasoning_effort != "default" and self.subagents.reasoning_effort not in profile.reasoning_efforts:
            raise ValueError(f"Unsupported subagents.reasoning_effort for {profile.id}: {self.subagents.reasoning_effort}")
        comp_profile = self.active_profile
        if self.compaction.model is not None:
            if (comp_profile := next((p for p in self.llm_profiles if p.id == self.compaction.model), None)) is None:
                raise ValueError(f"Unknown agent.compaction.model: {self.compaction.model}")
        if (
            self.compaction.reasoning_effort is not None
            and self.compaction.reasoning_effort != "default"
            and self.compaction.reasoning_effort not in comp_profile.reasoning_efforts
        ):
            raise ValueError(
                f"Unsupported agent.compaction.reasoning_effort for {comp_profile.id}: {self.compaction.reasoning_effort}"
            )
        object.__setattr__(self, "sandbox", replace(self.sandbox, trust_env=self.trust_env))
        object.__setattr__(self, "request_timeout", _model_request_timeout(self.request_timeout, field_name="llm.timeout"))

    @property
    def llm_model(self) -> str:
        return self.active_profile.model

    @property
    def llm_api_key(self) -> str:
        return self.active_profile.api_key

    @property
    def llm_base_url(self) -> str:
        return self.active_profile.base_url

    @property
    def active_profile(self) -> ModelProfile:
        return self.get_profile(self.llm_default)

    @property
    def model_catalog(self) -> ModelCatalog:
        return ModelCatalog(self.llm_profiles, self.llm_default)

    def get_profile(self, id_or_prefix: str) -> ModelProfile:
        return self.model_catalog.get_profile(id_or_prefix)

    def list_profiles(self) -> tuple[ModelProfile, ...]:
        return self.llm_profiles


def _model_request_timeout(value: Any, *, field_name: str) -> float:
    if value is None:
        return DEFAULT_REQUEST_TIMEOUT
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not (math.isfinite(n := float(value)) and n > 0):
        raise ValueError(f"{field_name} must be a positive number of seconds")
    return n
