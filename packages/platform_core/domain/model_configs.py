"""Domain records and persistence contracts for model configs."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Protocol

from packages.platform_core.domain.tenancy import TenantContext


class ModelScope(StrEnum):
    PERSONAL = "personal"
    ORGANIZATION = "organization"
    PROJECT = "project"


@dataclass(frozen=True)
class ModelConfig:
    config_id: str
    tenant_id: str
    owner_principal_id: str
    scope: ModelScope
    model_id: str
    display_name: str
    provider: str
    model_name: str
    api_format: str
    base_url: str
    project_id: str | None = None
    credential_id: str | None = None
    static_credential_key: str | None = None
    context_window: int = 128000
    input_modalities: tuple[str, ...] = ("text",)
    reasoning_efforts: tuple[str, ...] = ()
    is_default: bool = False
    enabled: bool = True
    last_test_status: str | None = None
    last_tested_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class ModelConfigRepository(Protocol):
    def create(self, ctx: TenantContext, config: ModelConfig) -> ModelConfig: ...
    def get(self, ctx: TenantContext, config_id: str) -> ModelConfig | None: ...
    def list(
        self, ctx: TenantContext, *, project_id: str | None = ..., enabled_only: bool = ...,
    ) -> list[ModelConfig]: ...
    def list_all_visible(self, ctx: TenantContext, *, project_id: str | None = ...) -> list[ModelConfig]: ...
    def update(self, ctx: TenantContext, config_id: str, patch: dict[str, Any]) -> ModelConfig | None: ...
    def delete(self, ctx: TenantContext, config_id: str) -> bool: ...
