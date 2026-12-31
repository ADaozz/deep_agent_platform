"""Redis 7 cache adapter implementing CachePort."""

from __future__ import annotations

import redis


class RedisCacheAdapter:
    def __init__(self, redis_url: str) -> None:
        self._client = redis.Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_timeout=5.0,
            socket_connect_timeout=3.0,
            retry_on_timeout=True,
            health_check_interval=30,
        )

    def set_value(self, key: str, value: str, *, ttl_seconds: int = 300) -> None:
        self._client.set(name=key, value=value, ex=ttl_seconds)

    def get_value(self, key: str) -> str | None:
        val = self._client.get(name=key)
        return str(val) if val is not None else None

    def delete_value(self, key: str) -> None:
        self._client.delete(key)

    def pop_value(self, key: str) -> str | None:
        val = self._client.getdel(key)
        return str(val) if val is not None else None

    def increment_with_ttl(self, key: str, *, ttl_seconds: int) -> int:
        pipe = self._client.pipeline()
        pipe.incr(key)
        pipe.ttl(key)
        count, current_ttl = pipe.execute()
        if int(current_ttl) < 0:
            self._client.expire(key, ttl_seconds)
        return int(count)

    def publish(self, channel: str, message: str) -> int:
        return int(self._client.publish(channel, message))

    def wait_for_channel_message(self, channel: str, *, timeout_seconds: float) -> str | None:
        ps = self._client.pubsub(ignore_subscribe_messages=True)
        try:
            ps.subscribe(channel)
            msg = ps.get_message(timeout=max(0.05, float(timeout_seconds)))
            if msg and msg.get("type") == "message":
                return str(msg.get("data") or "")
            return None
        finally:
            try:
                ps.unsubscribe(channel)
            except Exception:  # noqa: BLE001
                pass
            ps.close()

    def ping(self) -> bool:
        return bool(self._client.ping())

    def close(self) -> None:
        self._client.close()
