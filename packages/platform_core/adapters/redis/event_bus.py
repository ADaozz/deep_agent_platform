"""Redis PubSub adapter for low-latency SSE RunEvent fan-out."""

from __future__ import annotations

from collections.abc import Iterator

import redis


class RedisRunEventBus:
    def __init__(self, redis_url: str) -> None:
        self._redis_url = redis_url
        self._client = redis.Redis.from_url(redis_url, decode_responses=True)

    @staticmethod
    def _channel(tenant_id: str, run_id: str) -> str:
        return f"dap:sse:t:{tenant_id}:run:{run_id}"

    def publish_event(self, tenant_id: str, run_id: str, event_json: str) -> None:
        self._client.publish(self._channel(tenant_id, run_id), event_json)

    def subscribe_run(self, tenant_id: str, run_id: str, *, poll_timeout: float = 1.0) -> Iterator[str | None]:
        sub_client = redis.Redis.from_url(self._redis_url, decode_responses=True)
        pubsub = sub_client.pubsub(ignore_subscribe_messages=True)
        channel = self._channel(tenant_id, run_id)
        pubsub.subscribe(channel)
        try:
            while True:
                msg = pubsub.get_message(timeout=poll_timeout)
                if msg is None:
                    yield None
                elif msg.get("type") == "message" and isinstance(msg.get("data"), str):
                    yield msg["data"]
        finally:
            try:
                pubsub.unsubscribe(channel)
                pubsub.close()
            finally:
                sub_client.close()

    def close(self) -> None:
        self._client.close()
