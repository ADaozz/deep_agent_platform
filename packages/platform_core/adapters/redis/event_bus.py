"""Redis PubSub adapter for low-latency SSE RunEvent fan-out."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

import redis
import redis.asyncio as aioredis


class RedisRunEventBus:
    def __init__(self, redis_url: str) -> None:
        self._redis_url = redis_url
        self._client = redis.Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_timeout=5.0,
            socket_connect_timeout=3.0,
            retry_on_timeout=True,
            health_check_interval=30,
        )
        self._async_pool: aioredis.ConnectionPool | None = None

    def _get_async_pool(self) -> aioredis.ConnectionPool:
        if self._async_pool is None:
            self._async_pool = aioredis.ConnectionPool.from_url(
                self._redis_url,
                decode_responses=True,
                max_connections=128,
                socket_connect_timeout=2.0,
                socket_timeout=15.0,
                health_check_interval=30,
            )
        return self._async_pool

    @staticmethod
    def _channel(tenant_id: str, run_id: str) -> str:
        return f"dap:sse:t:{tenant_id}:run:{run_id}"

    @staticmethod
    def _attention_user_channel(tenant_id: str, principal_id: str) -> str:
        return f"dap:sse:t:{tenant_id}:att:u:{principal_id}"

    @staticmethod
    def _attention_tenant_channel(tenant_id: str) -> str:
        return f"dap:sse:t:{tenant_id}:att:all"

    def publish_event(self, tenant_id: str, run_id: str, event_json: str) -> None:
        try:
            self._client.publish(self._channel(tenant_id, run_id), event_json)
        except redis.RedisError as exc:
            raise ConnectionError("Run event notification unavailable") from exc

    def publish_attention_event(self, tenant_id: str, event_json: str, *, principal_id: str | None = None) -> None:
        channel = (
            self._attention_user_channel(tenant_id, principal_id)
            if principal_id
            else self._attention_tenant_channel(tenant_id)
        )
        try:
            self._client.publish(channel, event_json)
        except redis.RedisError as exc:
            raise ConnectionError("Attention notification unavailable") from exc

    def subscribe_attention(
        self, tenant_id: str, principal_id: str, *, poll_timeout: float = 15.0,
    ) -> AsyncGenerator[str | None]:
        return self._subscribe(
            self._attention_user_channel(tenant_id, principal_id),
            self._attention_tenant_channel(tenant_id),
            poll_timeout=poll_timeout,
        )

    def subscribe_run(
        self, tenant_id: str, run_id: str, *, poll_timeout: float = 1.0,
    ) -> AsyncGenerator[str | None]:
        return self._subscribe(self._channel(tenant_id, run_id), poll_timeout=poll_timeout)

    async def _subscribe(self, *channels: str, poll_timeout: float) -> AsyncGenerator[str | None]:
        """Waiting for PubSub must never occupy the API's synchronous worker pool."""
        client = aioredis.Redis(connection_pool=self._get_async_pool())
        try:
            while True:
                try:
                    async with client.pubsub(ignore_subscribe_messages=True) as sub:
                        await sub.subscribe(*channels)
                        while True:
                            msg = await sub.get_message(timeout=poll_timeout)
                            if msg is None:
                                yield None
                            elif msg["type"] == "message" and isinstance(msg["data"], str):
                                yield msg["data"]
                except redis.RedisError:
                    # Committed state remains available in PostgreSQL. Keep ticking during outages.
                    await asyncio.sleep(poll_timeout)
                    yield None
        finally:
            await client.aclose()

    def close(self) -> None:
        self._client.close()
