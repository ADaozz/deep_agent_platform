"""Keep provider exception text and its chain outside the Temporal activity boundary."""

from collections.abc import Awaitable, Callable
from functools import wraps
from typing import TypeVar

import structlog
from temporalio import activity
from temporalio.exceptions import ApplicationError, CancelledError

logger = structlog.get_logger(__name__)
T = TypeVar("T")


def worker_activity(name: str, *, non_retryable: bool = False):
    def define(operation: Callable[[dict[str, str]], Awaitable[T]]):
        @wraps(operation)
        async def invoke(ref: dict[str, str]) -> T:
            try:
                return await operation(ref)
            except CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - persist only stable identity and error class
                terminal = non_retryable or (isinstance(exc, ApplicationError) and exc.non_retryable)
                logger.error(
                    "worker.activity_failed", operation=name, error_type=type(exc).__name__,
                    run_id=ref.get("run") or ref.get("workflow_run_id"), task_id=ref.get("task_id"),
                )
            # Raising outside the handler also discards __context__, which a failure converter can serialize.
            raise ApplicationError(f"{name} unavailable", non_retryable=terminal)

        return activity.defn(name=name)(invoke)

    return define
