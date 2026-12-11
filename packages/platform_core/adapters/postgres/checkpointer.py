"""Tenant-scoped wrapper around LangGraph PostgresSaver enforcing RLS thread ownership."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Sequence
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
)

from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.ports import RuntimeThreadRegistryPort
from packages.platform_core.domain.tenancy import TenantContext


class TenantScopedCheckpointer(BaseCheckpointSaver[str]):
    """Subclasses LangGraph BaseCheckpointSaver to enforce strict multi-tenant RLS thread isolation.

    - Every write registers `(tenant_id, runtime_thread_id -> {tenant_id}:{runtime_thread_id})`
      inside RLS-protected `runtime.runtime_threads`.
    - Every read verifies ownership via RLS before translating `thread_id` to the tenant-prefixed key.
    - Returned configs are translated back to the logical `runtime_thread_id` so LangGraph never
      double-prefixes checkpoint thread keys across supersteps.
    """

    def __init__(
        self,
        *,
        inner: BaseCheckpointSaver[Any],
        registry: RuntimeThreadRegistryPort,
        ctx: TenantContext,
        visibility: str = "private",
    ) -> None:
        super().__init__(serde=inner.serde)
        self._inner = inner
        self._registry = registry
        self._ctx = ctx
        self._visibility = visibility

    def _scoped_key(self, runtime_thread_id: str) -> str:
        return f"{self._ctx.tenant_id}:{runtime_thread_id}"

    def _restore_config(self, config: RunnableConfig, logical_tid: str) -> RunnableConfig:
        configurable = dict(config.get("configurable") or {})
        configurable["thread_id"] = logical_tid
        return {**config, "configurable": configurable}  # type: ignore[return-value]

    def _restore_tuple(self, tup: CheckpointTuple | None, logical_tid: str) -> CheckpointTuple | None:
        if tup is None:
            return None
        return CheckpointTuple(
            config=self._restore_config(tup.config, logical_tid),
            checkpoint=tup.checkpoint,
            metadata=tup.metadata,
            parent_config=(
                self._restore_config(tup.parent_config, logical_tid) if tup.parent_config is not None else None
            ),
            pending_writes=tup.pending_writes,
        )

    def _rewrite_config(self, config: RunnableConfig, *, register_if_missing: bool) -> tuple[str, RunnableConfig]:
        configurable = dict(config.get("configurable") or {})
        raw_tid = configurable.get("thread_id")
        if not isinstance(raw_tid, str) or not raw_tid:
            raise AuthorizationError("Checkpoint operation requires an explicit thread_id")

        own_prefix = f"{self._ctx.tenant_id}:"
        logical_tid = raw_tid.removeprefix(own_prefix) if raw_tid.startswith(own_prefix) else raw_tid
        expected_key = self._scoped_key(logical_tid)

        resolved = self._registry.resolve_scoped_thread_key(self._ctx, logical_tid)
        if resolved is None:
            if not register_if_missing:
                configurable["thread_id"] = f"__denied__:{self._ctx.tenant_id}:{logical_tid}"
                return logical_tid, {**config, "configurable": configurable}  # type: ignore[return-value]
            self._registry.register_thread(
                self._ctx,
                runtime_thread_id=logical_tid,
                scoped_thread_key=expected_key,
                visibility=self._visibility,
            )
            resolved = expected_key
        elif resolved != expected_key:
            raise AuthorizationError("Cross-tenant checkpoint thread mismatch")

        configurable["thread_id"] = resolved
        return logical_tid, {**config, "configurable": configurable}  # type: ignore[return-value]

    def get_next_version(self, current: str | None, channel: None) -> str:
        return str(self._inner.get_next_version(current, channel))

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        logical_tid, scoped = self._rewrite_config(config, register_if_missing=False)
        return self._restore_tuple(self._inner.get_tuple(scoped), logical_tid)

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        if config is None:
            return iter(())
        logical_tid, scoped = self._rewrite_config(config, register_if_missing=False)
        for item in self._inner.list(scoped, filter=filter, before=before, limit=limit):
            restored = self._restore_tuple(item, logical_tid)
            if restored is not None:
                yield restored

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        logical_tid, scoped = self._rewrite_config(config, register_if_missing=True)
        out = self._inner.put(scoped, checkpoint, metadata, new_versions)
        return self._restore_config(out, logical_tid)

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        _logical_tid, scoped = self._rewrite_config(config, register_if_missing=True)
        self._inner.put_writes(scoped, writes, task_id, task_path)

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return self.get_tuple(config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        for item in self.list(config, filter=filter, before=before, limit=limit):
            yield item

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return self.put(config, checkpoint, metadata, new_versions)

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        self.put_writes(config, writes, task_id, task_path)
