"""Redis PubSub adapter for low-latency SSE RunEvent fan-out."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator

import redis
import redis.asyncio as aioredis


class RedisRunEventBus:
    def __init__(self, redis_url: str) -> None:
        self._redis_url = redis_url
        self._client = redis.Redis.from_url(redis_url, decode_responses=True)

    @staticmethod
    def _channel(tenant_id: str, run_id: str) -> str:
        return f"dap:sse:t:{tenant_id}:run:{run_id}"

    def publish_event(self, tenant_id: str, run_id: str, event_json: str) -> None:
        try:
            self._client.publish(self._channel(tenant_id, run_id), event_json)
        except redis.RedisError as exc:
            raise ConnectionError("Run event notification unavailable") from exc

    async def subscribe_run(
        self, tenant_id: str, run_id: str, *, poll_timeout: float = 1.0,
    ) -> AsyncGenerator[str | None]:
        """Waiting for PubSub must never occupy the API's synchronous worker pool."""
        channel = self._channel(tenant_id, run_id)
        async with aioredis.Redis.from_url(
            self._redis_url, decode_responses=True, socket_connect_timeout=min(1.0, poll_timeout),
        ) as client:
            while True:
                try:
                    async with client.pubsub(ignore_subscribe_messages=True) as sub:
                        await sub.subscribe(channel)
                        while True:
                            msg = await sub.get_message(timeout=poll_timeout)
                            if msg is None:
                                yield None
                            elif msg["type"] == "message" and isinstance(msg["data"], str):
                                yield msg["data"]
                except redis.RedisError:
                    # Committed run events remain available in PostgreSQL. Keep ticking during outages.
                    await asyncio.sleep(poll_timeout)
                    yield None

    def close(self) -> None:
        self._client.close()
