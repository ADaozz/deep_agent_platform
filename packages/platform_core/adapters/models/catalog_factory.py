"""Platform model catalog and late credential resolution."""

from __future__ import annotations

from dataclasses import replace
from typing import Literal
from urllib.parse import urlparse

from agent.bootstrap.runtime_settings import Settings
from agent.models.client import build_chat_model
from agent.models.profile import ModelProfile
from pydantic import BaseModel, ConfigDict, Field, model_validator

from packages.contracts.runtime import RuntimeModel
from packages.platform_core.domain.conversations import ModelOption
from packages.platform_core.domain.ports import CredentialVaultPort
from packages.platform_core.domain.tenancy import TenantContext

_PROVIDER_LABELS = {
    "deepseek": "DeepSeek",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "google": "Google",
    "gemini": "Google",
    "openrouter": "OpenRouter",
    "azure": "Azure OpenAI",
    "local": "Local",
}


def _provider_label(profile: ModelProfile) -> str:
    """Return a human-readable provider instead of an internal adapter name."""
    source = profile.source.strip().lower()
    if source:
        return _PROVIDER_LABELS.get(source, source.replace("_", " ").title())
    prefix = profile.id.split("/", 1)[0].strip().lower()
    if prefix in _PROVIDER_LABELS:
        return _PROVIDER_LABELS[prefix]
    host = (urlparse(profile.base_url).hostname or "").lower()
    if host in {"localhost", "127.0.0.1", "::1"}:
        return "Local"
    return "Custom"


def _resolve_reasoning_effort(profile: ModelProfile, requested: str | None) -> str | None:
    """Map the PromptBox hold levels to the profile's provider-specific effort names."""
    if not requested or requested == "default":
        return None
    levels = [level for level in profile.reasoning_efforts if level and level != "default"]
    if not levels:
        return None
    if requested in levels:
        return requested
    index = {"quick": 0, "think": len(levels) // 2, "deep": len(levels) - 1}.get(requested)
    return levels[index] if index is not None else None


def _model_description(profile: ModelProfile) -> str:
    """Describe only user-relevant capabilities; never leak endpoint or credentials."""
    details: list[str] = []
    if profile.context_window > 0:
        details.append(f"{profile.context_window // 1000}K 上下文")
    if "image" in profile.input:
        details.append("图片输入")
    if profile.reasoning_efforts:
        details.append("推理")
    return " · ".join(details)


class PlatformModel(BaseModel):
    """Operator-managed profiles. Secret names are relative to a dedicated KV namespace."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(min_length=1, pattern=r"^[a-zA-Z0-9_.:/-]+$")
    model: str = Field(min_length=1)
    source: str = Field(min_length=1)
    base_url: str = Field(pattern=r"^https?://")
    credential: str = Field(pattern=r"^[a-zA-Z0-9_-]+$")
    api: Literal["responses", "chat_completions"] = "responses"
    input: tuple[Literal["text", "image"], ...] = ("text",)
    context_window: int = Field(default=0, ge=0)
    trust_env: bool = False
    max_retries: int = Field(default=5, ge=0, le=10)
    stream_chunk_timeout: float = Field(default=120, gt=0)
    reasoning_efforts: tuple[str, ...] = ()

    tenant_id: str | None = Field(default=None, min_length=1)
    principal_id: str | None = Field(default=None, min_length=1)
    project_id: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_scope(self) -> PlatformModel:
        if (self.principal_id or self.project_id) and not self.tenant_id:
            raise ValueError("Personal and project models require a tenant")
        if self.principal_id and self.project_id:
            raise ValueError("Select a personal or a project model scope")
        endpoint = urlparse(self.base_url)
        if not endpoint.hostname or endpoint.username is not None or endpoint.query or endpoint.fragment:
            raise ValueError("Expected a model endpoint without embedded credentials")
        return self

    def profile(self) -> ModelProfile:
        return ModelProfile(**self.model_dump(exclude={"credential", "trust_env", "tenant_id", "principal_id", "project_id"}), api_key="")


class DeepAgentModelFactory:
    def __init__(self, models: tuple[PlatformModel, ...], vault: CredentialVaultPort) -> None:
        self._models = {model.id: model for model in models}
        if len(self._models) != len(models) or "default" in self._models:
            raise ValueError("Model IDs must be unique and may not be 'default'")
        self._vault = vault

    def _visible(self, ctx: TenantContext, project_id: str | None) -> list[PlatformModel]:
        visible = [
            model for model in self._models.values()
            if model.tenant_id in (None, ctx.tenant_id)
            and model.principal_id in (None, ctx.principal_id)
            and model.project_id in (None, project_id)
        ]
        # Stable ordering preserves the configured default within a scope.
        return sorted(visible, key=lambda m: (not m.project_id, not m.principal_id, not m.tenant_id))

    def list_models(self, ctx: TenantContext, project_id: str | None = None) -> list[ModelOption]:
        profiles = (model.profile() for model in self._visible(ctx, project_id))
        return [
            ModelOption(
                model_id=profile.id,
                label=profile.model,
                provider=_provider_label(profile),
                description=_model_description(profile),
                supports_vision="image" in profile.input,
            )
            for profile in profiles
        ]

    def build_model(
        self,
        model_id: str,
        *,
        ctx: TenantContext,
        project_id: str | None = None,
        session_id: str | None = None,
        reasoning_effort: str | None = None,
    ) -> RuntimeModel:
        available = {m.id: m for m in self._visible(ctx, project_id)}
        target_id = next(iter(available), None) if model_id == "default" else model_id
        if target_id is None or target_id not in available:
            raise ValueError("Model is not configured")
        model = available[target_id]
        secret = self._vault.get_secret(f"platform/models/{model.credential}")
        key = (secret or {}).get("api_key")
        if not isinstance(key, str) or not key.strip():
            raise ValueError("Model credential is unavailable")
        headers = (secret or {}).get("headers", {})
        profile = replace(model.profile(), api_key=key, headers=tuple(headers.items()))
        settings = Settings(llm_default=profile.id, llm_profiles=(profile,))
        client = build_chat_model(
            profile,
            streaming=True,
            reasoning_effort=_resolve_reasoning_effort(profile, reasoning_effort),
            trust_env=model.trust_env,
            session_id=session_id,
        )
        return RuntimeModel(client=client, settings=settings)
