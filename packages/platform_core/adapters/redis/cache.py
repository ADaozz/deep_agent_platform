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

    def ping(self) -> bool:
        return bool(self._client.ping())

    def close(self) -> None:
        self._client.close()
