"""Unit tests for the platform model catalog adapter (no network / no model calls)."""

from __future__ import annotations

from unittest.mock import Mock, patch

import pytest

from packages.platform_core.adapters.models.catalog_factory import (
    DeepAgentModelFactory,
    PlatformModel,
    _resolve_reasoning_effort,
)
from packages.platform_core.domain.tenancy import TenantContext, TenantRole

CTX = TenantContext("org", "user", TenantRole.MEMBER)


def _models():
    return tuple(
        PlatformModel(
            id=f"{provider}/{name}", source=provider, model=name, context_window=128000,
            input=("text", "image") if vision else ("text",),
            base_url="https://provider.invalid/v1", credential=provider,
            reasoning_efforts=("minimal", "low", "medium", "high") if provider == "deepseek" else (),
        )
        for provider, name, vision in (
            ("deepseek", "deepseek-chat", False), ("deepseek", "deepseek-vl", True), ("openai", "gpt-4o", True)
        )
    )


def _factory():
    vault = Mock()
    vault.get_secret.return_value = {"api_key": "test-key"}
    return DeepAgentModelFactory(_models(), vault)


def test_catalog_never_reads_credentials_and_revocation_fails_closed():
    vault = Mock()
    factory = DeepAgentModelFactory(_models(), vault)
    factory.list_models(CTX)
    vault.get_secret.assert_not_called()
    vault.get_secret.return_value = None
    with pytest.raises(ValueError, match="unavailable"):
        factory.build_model("default", ctx=CTX)
    vault.get_secret.assert_called_once_with("platform/models/deepseek")
    with pytest.raises(ValueError, match="not configured"):
        factory.build_model("deepseek", ctx=CTX)
    vault.get_secret.assert_called_once()


def test_lists_real_provider_labels_and_capabilities() -> None:
    options = _factory().list_models(CTX)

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
    options = _factory().list_models(CTX)

    assert all(option.provider != "deep-agent-cli" for option in options)
    assert all("localhost" not in option.description for option in options)


def test_configured_default_is_listed_first() -> None:
    settings = tuple(reversed(_models()))
    options = DeepAgentModelFactory(settings, Mock()).list_models(CTX)

    assert options[0].model_id == "openai/gpt-4o"
    assert options[0].provider == "OpenAI"


def test_promptbox_effort_maps_to_profile_reasoning_levels() -> None:
    profile = _models()[0].profile()

    assert _resolve_reasoning_effort(profile, "quick") == "minimal"
    assert _resolve_reasoning_effort(profile, "think") == "medium"
    assert _resolve_reasoning_effort(profile, "deep") == "high"
    assert _resolve_reasoning_effort(profile, "default") is None
    assert _resolve_reasoning_effort(_models()[2].profile(), "deep") is None


def test_build_model_passes_mapped_effort_to_the_provider() -> None:
    with patch(
        "packages.platform_core.adapters.models.catalog_factory.build_chat_model",
        return_value=object(),
    ) as build:
        binding = _factory().build_model("deepseek/deepseek-chat", ctx=CTX, reasoning_effort="deep")
    assert binding.settings.active_profile is build.call_args.args[0]
    assert "test-key" not in repr(binding)

    assert build.call_args.kwargs["reasoning_effort"] == "high"

def test_scoped_defaults_and_unauthorized_selection():
    vault = Mock()
    base = _models()[0]
    personal = base.model_copy(update={"id": "mine", "tenant_id": "org", "principal_id": "user"})
    project = base.model_copy(update={"id": "project", "tenant_id": "org", "project_id": "p"})
    factory = DeepAgentModelFactory((base, personal, project), vault)
    assert factory.list_models(CTX)[0].model_id == "mine"
    assert factory.list_models(CTX, "p")[0].model_id == "project"
    for other in (TenantContext("other", "user", TenantRole.MEMBER), TenantContext("org", "bob", TenantRole.ORG_ADMIN)):
        assert [m.model_id for m in factory.list_models(other)] == [base.id]
        with pytest.raises(ValueError):
            factory.build_model("mine", ctx=other)
    with pytest.raises(ValueError):
        factory.build_model("project", ctx=CTX)
    vault.get_secret.assert_not_called()


def test_online_opencode_go_profile_supplies_required_session_header() -> None:
    from datetime import UTC, datetime

    from packages.platform_core.adapters.models.catalog_factory import _to_profile
    from packages.platform_core.domain.model_configs import ModelConfig, ModelScope

    now = datetime.now(UTC)
    cfg = ModelConfig(
        config_id="mdl_test",
        tenant_id="org",
        owner_principal_id="user",
        scope=ModelScope.ORGANIZATION,
        project_id=None,
        model_id="opencode-go/deepseek-v4.1-flash",
        display_name="deepseek-v4.1-flash",
        provider="openai_compatible",
        model_name="deepseek-v4.1-flash",
        api_format="chat_completions",
        base_url="https://opencode.ai/inference/go/openai/v1",
        credential_id=None,
        context_window=1000000,
        input_modalities=("text", "image"),
        reasoning_efforts=("low", "high", "max"),
        is_default=True,
        enabled=True,
        created_at=now,
        updated_at=now,
    )
    profile = _to_profile(cfg, api_key="k-test")
    assert profile.source == "opencode-go"
    assert profile.resolved_headers("sess-123")["x-opencode-session"] == "sess-123"
    assert "User-Agent" in profile.resolved_headers("sess-123")

    custom = _to_profile(cfg, api_key="k-test", headers={"x-opencode-session": "fixed-id", "User-Agent": "custom/1"})
    assert custom.resolved_headers("sess-123") == {"x-opencode-session": "fixed-id", "User-Agent": "custom/1"}


def _catalog(model):
    from packages.platform_core.application.model_catalog_service import ModelCatalogService
    from packages.platform_core.domain.identity import AuthorizationError

    tenancy = Mock()
    tenancy.require_project_access.side_effect = AuthorizationError("denied")
    repo = Mock()
    repo.list.return_value = []
    return ModelCatalogService(repo=repo, provider=DeepAgentModelFactory((model,), Mock()),
                               vault_service=Mock(), tenancy=tenancy), repo


def test_denied_project_never_reaches_operator_catalog():
    project = _models()[0].model_copy(update={"tenant_id": "org", "project_id": "p"})
    catalog, repo = _catalog(project)
    assert catalog.list_models(CTX, "p") == []
    repo.list.assert_called_once_with(CTX, project_id=None, enabled_only=True)
    with pytest.raises(ValueError, match="not configured"):
        catalog.build_model(project.id, ctx=CTX, project_id="p")


@pytest.mark.parametrize("failed", [True, False])
def test_probe_never_reflects_provider_text_or_exception(failed):
    from packages.platform_core.domain.model_configs import ModelConfig, ModelScope

    catalog, repo = _catalog(_models()[0])
    repo.get.return_value = ModelConfig("cfg", "org", "user", ModelScope.PERSONAL,
                                       "id", "label", "provider", "name", "responses", "https://test.invalid")
    with patch("packages.platform_core.adapters.models.catalog_factory.build_chat_model") as build:
        call = build.return_value.bind.return_value.invoke
        if failed:
            call.side_effect = ValueError("arbitrary provider details")
        else:
            call.return_value.content = "arbitrary provider details"
        result = catalog.test_connectivity(CTX, "cfg")
    assert result["ok"] is (not failed)
    assert "arbitrary provider details" not in str(result)
    assert repo.update.call_args.args[2]["last_test_status"] == ("error" if failed else "ok")


@pytest.mark.parametrize("allowed", [(), ("other",), ("ALLOWED",)])
def test_restricted_default_is_checked_before_credential_lookup(allowed):
    from packages.platform_core.application.model_resolution import resolve_model
    from packages.platform_core.domain.identity import AuthorizationError

    factory = Mock()
    factory.list_models.return_value = [Mock(model_id="allowed")]
    with pytest.raises(AuthorizationError):
        resolve_model(factory, "default", ctx=CTX, project_id="p", allowed=allowed, session_id="s")
    factory.build_model.assert_not_called()


def test_restricted_default_is_pinned_and_rechecked_on_binding():
    from packages.contracts.runtime import RuntimeModel
    from packages.platform_core.application.model_resolution import resolve_model
    from packages.platform_core.domain.identity import AuthorizationError

    factory = Mock()
    factory.list_models.return_value = [Mock(model_id="allowed")]
    factory.build_model.return_value = RuntimeModel(Mock(), model_id="changed")
    kwargs = {"ctx": CTX, "project_id": "p", "allowed": ("allowed",), "session_id": "s"}
    with pytest.raises(AuthorizationError):
        resolve_model(factory, "default", **kwargs)
    factory.build_model.assert_called_once_with("allowed", ctx=CTX, project_id="p", session_id="s", reasoning_effort=None)
    factory.build_model.return_value = RuntimeModel(Mock(), model_id="allowed")
    assert resolve_model(factory, "default", **kwargs).model_id == "allowed"


@pytest.mark.parametrize("level", ["quick", "default"])
def test_go_flash_non_thinking_profile_disables_thinking_on_coordinator_and_executor(level):
    model = PlatformModel(
        id="opencode-go/deepseek-v4.1-flash", source="opencode-go", model="deepseek-v4.1-flash",
        base_url="https://opencode.ai/inference/go/openai/v1", api="chat_completions",
        credential="go", reasoning_efforts=("none",),
    )
    vault = Mock()
    vault.get_secret.return_value = {"api_key": "offline", "headers": {"x-opencode-session": "{session_id}"}}
    runtime = DeepAgentModelFactory((model,), vault).build_model(
        model.id, ctx=CTX, reasoning_effort=level, session_id="test-session"
    )
    payload = runtime.client._get_request_payload("审批核对")
    assert payload.get("extra_body") == {"thinking": {"type": "disabled"}}
    assert "reasoning_effort" not in payload
    assert runtime.client.default_headers["x-opencode-session"] == "test-session"
