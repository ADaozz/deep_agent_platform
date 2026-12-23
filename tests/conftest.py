"""Pytest configuration: keep dev-token enabled ONLY inside automated tests and reset auth rate-limit keys."""

from __future__ import annotations

import os

import pytest
import redis

os.environ.setdefault("DAP_ENABLE_DEV_AUTH", "true")


@pytest.fixture(scope="session", autouse=True)
def _reset_auth_rate_limits() -> None:
    """Clear testclient auth rate-limit buckets before a pytest session starts."""
    try:
        r = redis.Redis.from_url(os.environ.get("DAP_REDIS_URL", "redis://127.0.0.1:26379/0"), decode_responses=True)
        for pattern in ("auth:rl:reg:testclient", "auth:rl:login:ip:testclient", "auth:rl:login:acct:testclient:*"):
            keys = list(r.scan_iter(match=pattern))
            if keys:
                r.delete(*keys)
        r.close()
    except Exception:
        pass
