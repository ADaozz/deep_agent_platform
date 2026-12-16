"""Online Model Catalog Service unifying PostgreSQL model configs with static DAP_MODELS."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from typing import Any, Protocol

from packages.contracts.runtime import RuntimeModel
from packages.platform_core.application.audit import audit
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.application.vault_service import CredentialVaultService
from packages.platform_core.domain.conversations import ModelOption
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.model_configs import (
    ModelConfig,
    ModelConfigRepository,
    ModelScope,
)
from packages.platform_core.domain.network_policy import validate_outbound_http_url
from packages.platform_core.domain.ports import AuditRepository, ModelFactoryPort
from packages.platform_core.domain.rbac import require_org_admin
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext


def _validate_base_url(base_url: str) -> str:
    return validate_outbound_http_url(base_url, purpose="Model base_url", allow_query=False).rstrip("/")


class CatalogProvider(ModelFactoryPort, Protocol):
    """Static models and the runtime translation of authorized online profiles."""

    def option(self, config: ModelConfig) -> ModelOption: ...

    def configure(
        self, config: ModelConfig, secret: dict[str, str] | None, *,
        session_id: str | None, reasoning_effort: str | None, streaming: bool,
    ) -> RuntimeModel: ...

    def probe(self, model: RuntimeModel) -> None: ...


class ModelCatalogService:
    """Implements ModelFactoryPort by combining online DB model_configs + OpenBao credentials + static DAP_MODELS."""

    def __init__(
        self,
        *,
        repo: ModelConfigRepository,
        vault_service: CredentialVaultService,
        provider: CatalogProvider,
        tenancy: TenancyService,
        audits: AuditRepository | None = None,
    ) -> None:
        self._repo = repo
        self._vault_service = vault_service
        self._provider = provider
        self._tenancy = tenancy
        self._audits = audits


    def _authorize_write(self, ctx: TenantContext, scope: ModelScope, project_id: str | None, owner_id: str | None = None) -> None:
        if scope is ModelScope.ORGANIZATION:
            require_org_admin(ctx, action="model_config.manage_org")
        elif scope is ModelScope.PROJECT:
            if not project_id:
                raise ValueError("Project model config requires project_id")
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
        audit(
            self._audits, ctx, "model_config.create", "model_config", created.config_id,
            metadata={"model_id": created.model_id, "scope": scope.value},
        )
        return created

    def list_configs(self, ctx: TenantContext, *, project_id: str | None = None) -> list[ModelConfig]:
        if project_id:
            self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.VIEWER)
        return self._repo.list_all_visible(ctx, project_id=project_id)

    def get_config(self, ctx: TenantContext, config_id: str) -> ModelConfig:
        cfg = self._repo.get(ctx, config_id)
        if cfg is None:
            raise ResourceNotFoundError(f"Model config '{config_id}' not found")
        if cfg.project_id:
            self._tenancy.require_project_access(ctx, cfg.project_id, minimum_role=ProjectRole.VIEWER)
        return cfg

    def update_config(self, ctx: TenantContext, config_id: str, patch: dict[str, Any]) -> ModelConfig:
        existing = self.get_config(ctx, config_id)
        self._authorize_write(ctx, existing.scope, existing.project_id, owner_id=existing.owner_principal_id)
        clean_patch: dict[str, Any] = {
            name: str(patch[name]).strip()
            for name in ("display_name", "provider", "model_name") if patch.get(name) is not None
        }
        if "api_format" in patch and patch["api_format"] in {"responses", "chat_completions"}:
            clean_patch["api_format"] = patch["api_format"]
        if patch.get("base_url") is not None:
            clean_patch["base_url"] = _validate_base_url(str(patch["base_url"]))
        if "credential_id" in patch:
            cid = patch["credential_id"]
            if cid:
                self._vault_service.authorize_binding(ctx, str(cid))
            clean_patch["credential_id"] = cid
        if patch.get("context_window") is not None:
            clean_patch["context_window"] = max(0, int(patch["context_window"]))
        if patch.get("input_modalities") is not None:
            clean_patch["input_modalities"] = [m for m in patch["input_modalities"] if m in {"text", "image"}] or ["text"]
        if patch.get("reasoning_efforts") is not None:
            clean_patch["reasoning_efforts"] = [str(e).strip() for e in patch["reasoning_efforts"] if str(e).strip()]
        for name in ("is_default", "enabled"):
            if patch.get(name) is not None:
                clean_patch[name] = bool(patch[name])
        updated = self._repo.update(ctx, config_id, clean_patch)
        if updated is None:
            raise ResourceNotFoundError(f"Model config '{config_id}' not found")
        audit(
            self._audits, ctx, "model_config.update", "model_config", config_id,
            metadata={"fields": sorted(clean_patch)},
        )
        return updated

    def delete_config(self, ctx: TenantContext, config_id: str) -> bool:
        existing = self.get_config(ctx, config_id)
        self._authorize_write(ctx, existing.scope, existing.project_id, owner_id=existing.owner_principal_id)
        deleted = self._repo.delete(ctx, config_id)
        if deleted:
            audit(
                self._audits, ctx, "model_config.delete", "model_config", config_id,
                metadata={"model_id": existing.model_id},
            )
        return deleted

    def _catalog(
        self, ctx: TenantContext, project_id: str | None,
    ) -> tuple[str | None, list[ModelConfig]]:
        if project_id:
            try:
                self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.VIEWER)
            except (AuthorizationError, ResourceNotFoundError):
                project_id = None
        rows = self._repo.list(ctx, project_id=project_id, enabled_only=True)
        # Priority: project default -> project -> personal default -> personal -> org default -> org.
        scope_rank = {ModelScope.PROJECT: 0, ModelScope.PERSONAL: 1, ModelScope.ORGANIZATION: 2}
        return project_id, sorted(rows, key=lambda c: (scope_rank[c.scope], not c.is_default, -c.updated_at.timestamp()))

    def list_models(self, ctx: TenantContext, project_id: str | None = None) -> list[ModelOption]:
        project_id, configs = self._catalog(ctx, project_id)
        options: dict[str, ModelOption] = {}
        for config in configs:
            if config.model_id not in options:
                options[config.model_id] = self._provider.option(config)
        for option in self._provider.list_models(ctx, project_id=project_id):
            options.setdefault(option.model_id, option)
        return list(options.values())

    def _build_from_config(
        self, ctx: TenantContext, cfg: ModelConfig, *, session_id: str | None,
        reasoning_effort: str | None = None, streaming: bool = True,
    ) -> RuntimeModel:
        secret = self._vault_service.resolve_for_runtime_use(ctx, cfg.credential_id) if cfg.credential_id else None
        return self._provider.configure(
            cfg, secret, session_id=session_id, reasoning_effort=reasoning_effort, streaming=streaming,
        )

    def build_model(
        self,
        model_id: str,
        *,
        ctx: TenantContext,
        project_id: str | None = None,
        session_id: str | None = None,
        reasoning_effort: str | None = None,
    ) -> RuntimeModel:
        project_id, configs = self._catalog(ctx, project_id)
        for cfg in configs:
            if model_id in ("default", cfg.model_id):
                return self._build_from_config(ctx, cfg, session_id=session_id, reasoning_effort=reasoning_effort)
        return self._provider.build_model(
            model_id, ctx=ctx, project_id=project_id, session_id=session_id, reasoning_effort=reasoning_effort,
        )

    def test_connectivity(self, ctx: TenantContext, config_id: str) -> dict[str, Any]:
        cfg = self.get_config(ctx, config_id)
        self._authorize_write(ctx, cfg.scope, owner_id=cfg.owner_principal_id, project_id=cfg.project_id)
        started = time.perf_counter()
        failure = None
        try:
            runtime = self._build_from_config(ctx, cfg, session_id=f"probe-{config_id}", streaming=False)
            self._provider.probe(runtime)
        except Exception as exc:  # noqa: BLE001 - errors vary by provider
            # Even a successful response can contain arbitrary provider data. Keep it out of HTTP and audit records.
            failure = type(exc).__name__
        latency_ms = int((time.perf_counter() - started) * 1000)
        ok = failure is None
        self._repo.update(ctx, config_id, {"last_test_status": "ok" if ok else "error", "last_tested_at": datetime.now(UTC)})
        details = {"error_type": failure} if failure else {"latency_ms": latency_ms}
        audit(self._audits, ctx, "model_config.test", "model_config", config_id, metadata={"ok": ok, **details})
        return {
            "ok": ok, "config_id": config_id, "model_id": cfg.model_id, "latency_ms": latency_ms,
            "message": "连接成功" if ok else "连接失败，请检查模型配置和凭证。",
        }
