"""Online Model Catalog Service unifying PostgreSQL model configs with static DAP_MODELS."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from agent.bootstrap.runtime_settings import Settings
from agent.models.client import build_chat_model
from agent.models.profile import ModelProfile
from langchain_core.messages import HumanMessage

from packages.contracts.runtime import RuntimeModel
from packages.platform_core.adapters.models.catalog_factory import (
    DeepAgentModelFactory,
    PlatformModel,
    _model_description,
    _provider_label,
    _resolve_reasoning_effort,
)
from packages.platform_core.adapters.postgres.model_configs import (
    ModelConfig,
    ModelScope,
    PostgresModelConfigRepository,
)
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.application.vault_service import CredentialVaultService
from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.conversations import ModelOption
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.network_policy import validate_outbound_http_url
from packages.platform_core.domain.ports import AuditRepository, CredentialVaultPort
from packages.platform_core.domain.rbac import require_org_admin
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext


def _validate_base_url(base_url: str) -> str:
    return validate_outbound_http_url(base_url, purpose="Model base_url", allow_query=False).rstrip("/")


def _to_profile(cfg: ModelConfig, *, api_key: str, headers: dict[str, str] | None = None) -> ModelProfile:
    modalities = tuple(m for m in cfg.input_modalities if m in {"text", "image"}) or ("text",)
    source = cfg.provider
    if source == "openai_compatible" and "opencode.ai/inference/go" in cfg.base_url:
        source = "opencode-go"
    effective_headers = dict(headers or {})
    if source == "opencode-go":
        lower_keys = {k.lower() for k in effective_headers}
        if "x-opencode-session" not in lower_keys:
            effective_headers["x-opencode-session"] = "{session_id}"
        if "user-agent" not in lower_keys:
            effective_headers["User-Agent"] = "deep-agent/0.4.0"
    return ModelProfile(
        id=cfg.model_id,
        model=cfg.model_name,
        source=source,
        base_url=cfg.base_url,
        api=cfg.api_format,  # type: ignore[arg-type]
        api_key=api_key,
        input=modalities,  # type: ignore[arg-type]
        context_window=cfg.context_window,
        reasoning_efforts=tuple(cfg.reasoning_efforts),
        headers=tuple(effective_headers.items()),
    )


class ModelCatalogService:
    """Implements ModelFactoryPort by combining online DB model_configs + OpenBao credentials + static DAP_MODELS."""

    def __init__(
        self,
        *,
        repo: PostgresModelConfigRepository,
        vault_service: CredentialVaultService,
        vault_port: CredentialVaultPort,
        static_models: tuple[PlatformModel, ...],
        tenancy: TenancyService | None = None,
        audits: AuditRepository | None = None,
    ) -> None:
        self._repo = repo
        self._vault_service = vault_service
        self._vault_port = vault_port
        self._static = DeepAgentModelFactory(static_models, vault_port)
        self._tenancy = tenancy
        self._audits = audits

    def _audit(self, ctx: TenantContext, action: str, config_id: str, metadata: dict[str, Any] | None = None) -> None:
        if self._audits is None:
            return
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action=action,
                resource_type="model_config",
                resource_id=config_id,
                outcome=AuditOutcome.ALLOW,
                metadata=metadata or {},
            ),
        )

    def _authorize_write(self, ctx: TenantContext, scope: ModelScope, project_id: str | None, owner_id: str | None = None) -> None:
        if scope is ModelScope.ORGANIZATION:
            require_org_admin(ctx, action="model_config.manage_org")
        elif scope is ModelScope.PROJECT:
            if not project_id:
                raise ValueError("Project model config requires project_id")
            if self._tenancy is not None:
                self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.PROJECT_ADMIN)
        elif owner_id is not None and owner_id != ctx.principal_id:
            raise AuthorizationError("Cannot modify another user's personal model config")

    def create_config(
        self,
        ctx: TenantContext,
        *,
        scope: ModelScope,
        model_id: str,
        display_name: str,
        provider: str,
        model_name: str,
        base_url: str,
        api_format: str = "chat_completions",
        credential_id: str | None = None,
        project_id: str | None = None,
        context_window: int = 128000,
        input_modalities: tuple[str, ...] = ("text",),
        reasoning_efforts: tuple[str, ...] = (),
        is_default: bool = False,
        enabled: bool = True,
    ) -> ModelConfig:
        clean_id = model_id.strip()
        if not clean_id or clean_id == "default":
            raise ValueError("model_id must be non-empty and cannot be 'default'")
        clean_url = _validate_base_url(base_url)
        self._authorize_write(ctx, scope, project_id)
        if credential_id:
            self._vault_service.authorize_binding(ctx, credential_id)

        cfg = ModelConfig(
            config_id=f"mdl_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            owner_principal_id=ctx.principal_id,
            scope=scope,
            project_id=project_id if scope is ModelScope.PROJECT else None,
            model_id=clean_id,
            display_name=display_name.strip() or model_name.strip(),
            provider=provider.strip() or "openai_compatible",
            model_name=model_name.strip(),
            api_format=api_format if api_format in {"responses", "chat_completions"} else "chat_completions",
            base_url=clean_url,
            credential_id=credential_id,
            context_window=max(0, int(context_window)),
            input_modalities=tuple(m for m in input_modalities if m in {"text", "image"}) or ("text",),
            reasoning_efforts=tuple(e.strip() for e in reasoning_efforts if e.strip()),
            is_default=is_default,
            enabled=enabled,
        )
        created = self._repo.create(ctx, cfg)
        self._audit(ctx, "model_config.create", created.config_id, {"model_id": created.model_id, "scope": scope.value})
        return created

    def list_configs(self, ctx: TenantContext, *, project_id: str | None = None) -> list[ModelConfig]:
        if project_id and self._tenancy is not None:
            self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.VIEWER)
        return self._repo.list_all_visible(ctx, project_id=project_id)

    def get_config(self, ctx: TenantContext, config_id: str) -> ModelConfig:
        cfg = self._repo.get(ctx, config_id)
        if cfg is None:
            raise ResourceNotFoundError(f"Model config '{config_id}' not found")
        if cfg.project_id and self._tenancy is not None:
            self._tenancy.require_project_access(ctx, cfg.project_id, minimum_role=ProjectRole.VIEWER)
        return cfg

    def update_config(self, ctx: TenantContext, config_id: str, patch: dict[str, Any]) -> ModelConfig:
        existing = self.get_config(ctx, config_id)
        self._authorize_write(ctx, existing.scope, existing.project_id, owner_id=existing.owner_principal_id)
        clean_patch: dict[str, Any] = {}
        if "display_name" in patch and patch["display_name"] is not None:
            clean_patch["display_name"] = str(patch["display_name"]).strip()
        if "provider" in patch and patch["provider"] is not None:
            clean_patch["provider"] = str(patch["provider"]).strip()
        if "model_name" in patch and patch["model_name"] is not None:
            clean_patch["model_name"] = str(patch["model_name"]).strip()
        if "api_format" in patch and patch["api_format"] in {"responses", "chat_completions"}:
            clean_patch["api_format"] = patch["api_format"]
        if "base_url" in patch and patch["base_url"] is not None:
            clean_patch["base_url"] = _validate_base_url(str(patch["base_url"]))
        if "credential_id" in patch:
            cid = patch["credential_id"]
            if cid:
                self._vault_service.authorize_binding(ctx, str(cid))
            clean_patch["credential_id"] = cid
        if "context_window" in patch and patch["context_window"] is not None:
            clean_patch["context_window"] = max(0, int(patch["context_window"]))
        if "input_modalities" in patch and patch["input_modalities"] is not None:
            clean_patch["input_modalities"] = [m for m in patch["input_modalities"] if m in {"text", "image"}] or ["text"]
        if "reasoning_efforts" in patch and patch["reasoning_efforts"] is not None:
            clean_patch["reasoning_efforts"] = [str(e).strip() for e in patch["reasoning_efforts"] if str(e).strip()]
        if "is_default" in patch and patch["is_default"] is not None:
            clean_patch["is_default"] = bool(patch["is_default"])
        if "enabled" in patch and patch["enabled"] is not None:
            clean_patch["enabled"] = bool(patch["enabled"])

        updated = self._repo.update(ctx, config_id, clean_patch)
        assert updated is not None
        self._audit(ctx, "model_config.update", config_id, {"fields": sorted(clean_patch)})
        return updated

    def delete_config(self, ctx: TenantContext, config_id: str) -> bool:
        existing = self.get_config(ctx, config_id)
        self._authorize_write(ctx, existing.scope, existing.project_id, owner_id=existing.owner_principal_id)
        deleted = self._repo.delete(ctx, config_id)
        if deleted:
            self._audit(ctx, "model_config.delete", config_id, {"model_id": existing.model_id})
        return deleted

    def _ordered_db_configs(self, ctx: TenantContext, project_id: str | None) -> list[ModelConfig]:
        if project_id and self._tenancy is not None:
            try:
                self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.VIEWER)
            except (AuthorizationError, ResourceNotFoundError):
                project_id = None
        rows = self._repo.list(ctx, project_id=project_id, enabled_only=True)
        # Priority: project default -> project -> personal default -> personal -> org default -> org.
        scope_rank = {ModelScope.PROJECT: 0, ModelScope.PERSONAL: 1, ModelScope.ORGANIZATION: 2}
        return sorted(rows, key=lambda c: (scope_rank[c.scope], not c.is_default, -c.updated_at.timestamp()))

    def list_models(self, ctx: TenantContext, project_id: str | None = None) -> list[ModelOption]:
        seen: set[str] = set()
        options: list[ModelOption] = []
        for cfg in self._ordered_db_configs(ctx, project_id):
            if cfg.model_id in seen:
                continue
            seen.add(cfg.model_id)
            profile = _to_profile(cfg, api_key="")
            options.append(
                ModelOption(
                    model_id=cfg.model_id,
                    label=cfg.display_name or cfg.model_name,
                    provider=_provider_label(profile),
                    description=_model_description(profile),
                    supports_vision="image" in profile.input,
                )
            )
        for static_opt in self._static.list_models(ctx, project_id=project_id):
            if static_opt.model_id not in seen:
                seen.add(static_opt.model_id)
                options.append(static_opt)
        return options

    def _resolve_secret(self, ctx: TenantContext, cfg: ModelConfig) -> tuple[str, dict[str, str]]:
        if cfg.credential_id:
            secret = self._vault_service.resolve_for_runtime_use(ctx, cfg.credential_id)
            key = secret.get("api_key") or secret.get("token") or secret.get("bearer_token") or ""
            if not key.strip():
                raise ValueError("Bound credential does not contain an api_key or token")
            headers: dict[str, str] = {}
            raw_headers = secret.get("headers")
            if isinstance(raw_headers, dict):
                headers = {str(k): str(v) for k, v in raw_headers.items()}
            elif isinstance(raw_headers, str) and raw_headers.strip().startswith("{"):
                import json

                try:
                    parsed = json.loads(raw_headers)
                    if isinstance(parsed, dict):
                        headers = {str(k): str(v) for k, v in parsed.items()}
                except ValueError:
                    pass
            return key.strip(), headers
        if cfg.static_credential_key:
            secret = self._vault_port.get_secret(f"platform/models/{cfg.static_credential_key}") or {}
            key = str(secret.get("api_key") or "")
            if not key.strip():
                raise ValueError("Static model credential is unavailable")
            raw_headers = secret.get("headers")
            headers = {str(k): str(v) for k, v in raw_headers.items()} if isinstance(raw_headers, dict) else {}
            return key.strip(), headers
        # Allow local OpenAI-compatible endpoints (e.g. Ollama / vLLM) with a placeholder key.
        return "not-required", {}

    def _build_from_config(
        self,
        ctx: TenantContext,
        cfg: ModelConfig,
        *,
        session_id: str | None = None,
        reasoning_effort: str | None = None,
        streaming: bool = True,
    ) -> RuntimeModel:
        api_key, headers = self._resolve_secret(ctx, cfg)
        profile = _to_profile(cfg, api_key=api_key, headers=headers)
        settings = Settings(llm_default=profile.id, llm_profiles=(profile,))
        host = (urlparse(cfg.base_url).hostname or "").lower()
        use_env_proxy = host not in {"127.0.0.1", "localhost", "::1"}
        client = build_chat_model(
            profile,
            streaming=streaming,
            reasoning_effort=_resolve_reasoning_effort(profile, reasoning_effort),
            trust_env=use_env_proxy,
            session_id=session_id,
        )
        return RuntimeModel(client=client, settings=settings)

    def build_model(
        self,
        model_id: str,
        *,
        ctx: TenantContext,
        project_id: str | None = None,
        session_id: str | None = None,
        reasoning_effort: str | None = None,
    ) -> RuntimeModel:
        ordered = self._ordered_db_configs(ctx, project_id)
        if model_id == "default":
            if ordered:
                return self._build_from_config(
                    ctx, ordered[0], session_id=session_id, reasoning_effort=reasoning_effort
                )
            return self._static.build_model(
                "default",
                ctx=ctx,
                project_id=project_id,
                session_id=session_id,
                reasoning_effort=reasoning_effort,
            )
        for cfg in ordered:
            if cfg.model_id == model_id:
                return self._build_from_config(
                    ctx, cfg, session_id=session_id, reasoning_effort=reasoning_effort
                )
        return self._static.build_model(
            model_id,
            ctx=ctx,
            project_id=project_id,
            session_id=session_id,
            reasoning_effort=reasoning_effort,
        )

    def test_connectivity(self, ctx: TenantContext, config_id: str) -> dict[str, Any]:
        """Run a real minimal connectivity probe through Core build_chat_model without leaking secrets."""
        cfg = self.get_config(ctx, config_id)
        started = time.perf_counter()
        try:
            runtime_model = self._build_from_config(
                ctx,
                cfg,
                session_id=f"probe-{config_id}",
                streaming=False,
            )
            bound = runtime_model.client.bind(max_tokens=12)
            resp = bound.invoke([HumanMessage(content="Reply with OK.")])
            latency_ms = int((time.perf_counter() - started) * 1000)
            text_out = str(getattr(resp, "content", "") or "").strip()[:80]
            self._repo.update(
                ctx,
                config_id,
                {"last_test_status": "ok", "last_tested_at": datetime.now(UTC)},
            )
            self._audit(ctx, "model_config.test", config_id, {"ok": True, "latency_ms": latency_ms})
            return {
                "ok": True,
                "config_id": config_id,
                "model_id": cfg.model_id,
                "latency_ms": latency_ms,
                "message": text_out or "连接成功",
            }
        except Exception as exc:  # noqa: BLE001 - sanitize provider errors
            latency_ms = int((time.perf_counter() - started) * 1000)
            safe_err = f"{type(exc).__name__}: {str(exc)[:180]}"
            self._repo.update(
                ctx,
                config_id,
                {"last_test_status": "error", "last_tested_at": datetime.now(UTC)},
            )
            self._audit(ctx, "model_config.test", config_id, {"ok": False, "error_type": type(exc).__name__})
            return {
                "ok": False,
                "config_id": config_id,
                "model_id": cfg.model_id,
                "latency_ms": latency_ms,
                "message": safe_err,
            }
