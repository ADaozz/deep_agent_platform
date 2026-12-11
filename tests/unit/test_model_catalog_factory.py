"""Unit tests for the platform model catalog adapter (no network / no model calls)."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import patch

from agent.bootstrap.config import Settings

from packages.platform_core.adapters.models.catalog_factory import (
    DeepAgentModelFactory,
    _resolve_reasoning_effort,
)


def _settings() -> Settings:
    return Settings.from_mapping(
        {
            "llm": {
                "default": "deepseek/deepseek-chat",
                "models": {
                    "deepseek": {
                        "api_key": "sk-test",
                        "reasoning_efforts": ["minimal", "low", "medium", "high"],
                        "models": {
                            "deepseek-chat": {
                                "model": "deepseek-chat",
                                "context_window": 128000,
                            },
                            "deepseek-vl": {
                                "model": "deepseek-vl",
                                "input": ["text", "image"],
                            },
                        }
                    },
                    "openai": {
                        "models": {
                            "gpt-4o": {
                                "model": "gpt-4o",
                                "context_window": 128000,
                                "input": ["text", "image"],
                                "api_key": "sk-test",
                            }
                        }
                    },
                },
            }
        }
    )


def test_lists_real_provider_labels_and_capabilities() -> None:
    options = DeepAgentModelFactory(_settings()).list_models()

    assert [option.model_id for option in options] == [
        "deepseek/deepseek-chat",
        "deepseek/deepseek-vl",
        "openai/gpt-4o",
    ]
    assert [option.provider for option in options] == ["DeepSeek", "DeepSeek", "OpenAI"]
    assert [option.label for option in options] == ["deepseek-chat", "deepseek-vl", "gpt-4o"]
    assert options[0].description == "128K 上下文 · 推理"
    assert options[2].description == "128K 上下文 · 图片输入"
    assert options[1].supports_vision is True
    assert options[0].supports_vision is False


def test_never_exposes_internal_adapter_name_as_provider() -> None:
    options = DeepAgentModelFactory(_settings()).list_models()

    assert all(option.provider != "deep-agent-cli" for option in options)
    assert all("localhost" not in option.description for option in options)


def test_configured_default_is_listed_first() -> None:
    settings = replace(_settings(), llm_default="openai/gpt-4o")
    options = DeepAgentModelFactory(settings).list_models()

    assert options[0].model_id == "openai/gpt-4o"
    assert options[0].provider == "OpenAI"


def test_promptbox_effort_maps_to_profile_reasoning_levels() -> None:
    settings = _settings()
    profile = settings.get_profile("deepseek/deepseek-chat")

    assert _resolve_reasoning_effort(profile, "quick") == "minimal"
    assert _resolve_reasoning_effort(profile, "think") == "medium"
    assert _resolve_reasoning_effort(profile, "deep") == "high"
    assert _resolve_reasoning_effort(profile, "default") is None
    assert _resolve_reasoning_effort(settings.get_profile("openai/gpt-4o"), "deep") is None


def test_build_model_passes_mapped_effort_to_the_provider() -> None:
    with patch(
        "packages.platform_core.adapters.models.catalog_factory.build_chat_model",
        return_value=object(),
    ) as build:
        DeepAgentModelFactory(_settings()).build_model("deepseek/deepseek-chat", reasoning_effort="deep")

    assert build.call_args.kwargs["reasoning_effort"] == "high"
