"""Tenant-namespaced cache application service."""

from __future__ import annotations

from packages.platform_core.domain.ports import CachePort
from packages.platform_core.domain.tenancy import TenantContext


class TenantCacheService:
    """Guarantees every Redis cache key is isolated under `dap:t:{tenant_id}:`."""

    def __init__(self, cache: CachePort) -> None:
        self._cache = cache

    @staticmethod
    def _scoped_key(ctx: TenantContext, key: str) -> str:
        clean = key.strip()
        if not clean:
            raise ValueError("Cache key must not be empty")
        return f"dap:t:{ctx.tenant_id}:{clean}"

    def set(self, ctx: TenantContext, key: str, value: str, *, ttl_seconds: int = 300) -> None:
        self._cache.set_value(self._scoped_key(ctx, key), value, ttl_seconds=ttl_seconds)

    def get(self, ctx: TenantContext, key: str) -> str | None:
        return self._cache.get_value(self._scoped_key(ctx, key))

    def delete(self, ctx: TenantContext, key: str) -> None:
        self._cache.delete_value(self._scoped_key(ctx, key))
