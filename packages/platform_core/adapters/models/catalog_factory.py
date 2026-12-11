"""Model Factory adapter reusing deep_agent_cli Settings and build_chat_model."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

from agent.bootstrap.config import ModelProfile, Settings
from agent.models.client import build_chat_model

from packages.platform_core.domain.conversations import ModelOption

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


class DeepAgentModelFactory:
    """Resolves configured LLM profiles through deep_agent_cli without duplicating client logic."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings

    def _load_settings(self) -> Settings:
        if self._settings is not None:
            return self._settings
        try:
            return Settings.load()
        except Exception:  # noqa: BLE001
            return Settings()

    def list_models(self) -> list[ModelOption]:
        cfg = self._load_settings()
        profiles = tuple(cfg.list_profiles()) or (cfg.active_profile,)
        # Keep the configured default first so a fresh client (which starts on "default")
        # displays exactly the model that build_model will resolve.
        profiles = tuple(sorted(profiles, key=lambda profile: (profile.id != cfg.llm_default, profile.id)))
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
        session_id: str | None = None,
        reasoning_effort: str | None = None,
    ) -> Any:
        cfg = self._load_settings()
        target_id = cfg.llm_default if model_id == "default" else model_id
        profile = cfg.get_profile(target_id)
        return build_chat_model(
            profile,
            streaming=True,
            reasoning_effort=_resolve_reasoning_effort(profile, reasoning_effort),
            trust_env=cfg.trust_env,
            timeout=cfg.request_timeout,
            http_proxy_mode=cfg.http_proxy_mode,
            session_id=session_id,
        )
