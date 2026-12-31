"""Per-key/application sliding-window API rate limiter and Redis Pub/Sub wake bus for sync workflow waits."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)


class RateLimitExceededError(RuntimeError):
    """Raised when an API key or application exceeds its configured workflow request budget."""

    def __init__(self, message: str, *, retry_after_seconds: int = 5) -> None:
        super().__init__(message)
        self.retry_after_seconds = max(1, int(retry_after_seconds))


class WorkflowApiRateLimiter:
    """Fixed-window (60s) Redis rate limiter scoped by tenant + workflow + caller bucket.

    Fails open when Redis is unavailable (e.g. isolated unit tests) so core execution is never bricked.
    """

    def __init__(self, cache: Any | None, *, requests_per_minute: int = 300) -> None:
        self._cache = cache
        self._rpm = max(10, int(requests_per_minute))

    def check(self, *, tenant_id: str, workflow_id: str, bucket_id: str, cost: int = 1) -> None:
        if self._cache is None or not hasattr(self._cache, "increment_with_ttl"):
            return
        minute_bucket = int(time.time() // 60)
        key = f"wf:rl:{tenant_id}:{workflow_id}:{bucket_id}:{minute_bucket}"
        try:
            count = int(self._cache.increment_with_ttl(key, ttl_seconds=65))
            if cost > 1:
                for _ in range(cost - 1):
                    count = int(self._cache.increment_with_ttl(key, ttl_seconds=65))
        except Exception as exc:  # noqa: BLE001 - fail open on transient Redis blips
            logger.debug("workflow.rate_limit_redis_unavailable error=%s", type(exc).__name__)
            return
        if count > self._rpm:
            retry_after = max(1, 60 - int(time.time() % 60))
            raise RateLimitExceededError(
                f"API 请求频率超限（上限 {self._rpm} 次/分钟），请在 {retry_after} 秒后重试",
                retry_after_seconds=retry_after,
            )


class WorkflowRunWakeBus:
    """Event-driven wake bus replacing high-frequency DB polling during sync workflow API calls."""

    def __init__(self, cache: Any | None) -> None:
        self._cache = cache

    @staticmethod
    def _channel(workflow_run_id: str) -> str:
        return f"wf:run:settled:{workflow_run_id}"

    def publish_settled(self, workflow_run_id: str, status: str) -> None:
        if self._cache is None or not hasattr(self._cache, "publish"):
            return
        try:
            self._cache.publish(self._channel(workflow_run_id), str(status))
        except Exception as exc:  # noqa: BLE001 - best-effort wakeup hint
            logger.debug("workflow.wake_publish_ignored run_id=%s error=%s", workflow_run_id, type(exc).__name__)

    def wait_for_settle(
        self,
        workflow_run_id: str,
        *,
        fetch_run: Callable[[], Any],
        settle_states: set[Any],
        timeout_seconds: float,
    ) -> Any:
        deadline = time.monotonic() + max(0.5, float(timeout_seconds))
        run = fetch_run()
        if run.status in settle_states:
            return run

        has_pubsub = self._cache is not None and hasattr(self._cache, "wait_for_channel_message")
        channel = self._channel(workflow_run_id)
        while run.status not in settle_states:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if has_pubsub:
                try:
                    self._cache.wait_for_channel_message(channel, timeout_seconds=min(1.0, remaining))
                except Exception:  # noqa: BLE001
                    time.sleep(min(0.5, remaining))
            else:
                time.sleep(min(0.35, remaining))
            run = fetch_run()
        return run
