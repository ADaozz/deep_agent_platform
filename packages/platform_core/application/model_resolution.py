"""Resolve a model against the live execution policy before opening a client."""

from collections.abc import Collection
from dataclasses import replace

from packages.contracts.runtime import RuntimeModel
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.ports import ModelFactoryPort
from packages.platform_core.domain.tenancy import TenantContext


def resolve_model(
    factory: ModelFactoryPort, model_id: str, *, ctx: TenantContext, project_id: str | None, session_id: str,
    allowed: Collection[str] | None, reasoning_effort: str | None = None,
) -> RuntimeModel:
    requested = (model_id or "").strip() or "default"
    if allowed is not None:
        if requested == "default" and allowed:
            options = factory.list_models(ctx, project_id=project_id)
            requested = next((o.model_id for o in options if o.model_id in allowed), "default")
        if requested == "default" or requested not in allowed:
            raise AuthorizationError(f"Model '{requested}' is not allowed by organization/project security policy")

    binding = factory.build_model(
        requested, ctx=ctx, project_id=project_id, session_id=session_id, reasoning_effort=reasoning_effort,
    )
    resolved = binding.model_id or requested
    if allowed is not None and resolved not in allowed:
        raise AuthorizationError("Resolved model is not allowed by organization/project security policy")
    return binding if binding.model_id else replace(binding, model_id=resolved)
