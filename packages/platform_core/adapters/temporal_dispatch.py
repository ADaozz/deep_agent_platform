"""Only opaque references cross the Temporal boundary."""
import asyncio
import hashlib
import logging
import threading
from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.client import Client
from temporalio.common import RetryPolicy, WorkflowIDReusePolicy
from temporalio.exceptions import ActivityError

logger = logging.getLogger(__name__)


class _PersistentTemporalClients:
    """Thread-safe persistent Temporal Client cache on a dedicated daemon event loop.

    Eliminates per-dispatch gRPC reconnects and avoids asyncio.run() collisions when called
    from threads that already have a running event loop.
    """

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._clients: dict[str, Client] = {}

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._guard:
            if self._loop is not None and not self._loop.is_closed():
                return self._loop
            loop = asyncio.new_event_loop()
            ready = threading.Event()

            def _runner() -> None:
                asyncio.set_event_loop(loop)
                ready.set()
                loop.run_forever()

            thread = threading.Thread(target=_runner, daemon=True, name="dap-temporal-dispatch")
            thread.start()
            ready.wait(timeout=5.0)
            self._loop = loop
            self._thread = thread
            return loop

    async def get_client(self, target: str) -> Client:
        client = self._clients.get(target)
        if client is not None:
            return client
        client = await Client.connect(target)
        self._clients[target] = client
        return client

    def invalidate(self, target: str) -> None:
        self._clients.pop(target, None)

    def run(self, coro: Any, *, timeout: float = 15.0) -> Any:
        loop = self._ensure_loop()
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        return future.result(timeout=timeout)


_CLIENTS = _PersistentTemporalClients()


@workflow.defn
class AgentTurn:
    @workflow.run
    async def run(self, ref: dict[str, str]) -> None:
        try:
            await workflow.execute_activity(
                "execute_agent_turn", ref, start_to_close_timeout=timedelta(hours=12),
                heartbeat_timeout=timedelta(seconds=20), retry_policy=RetryPolicy(maximum_attempts=1),
            )
        except ActivityError:
            await workflow.execute_activity(
                "quarantine_agent_turn", ref, start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=5),
            )
            raise


@workflow.defn
class WorkflowExecution:
    """Durable multi-node DAG workflow orchestrator executing waves in parallel across Worker crashes.

    Supports per-node activity timeouts and Continue-As-New rollover so long loops/large DAGs
    never bloat Temporal Event History.
    """

    @workflow.run
    async def run(self, ref: dict[str, str]) -> None:
        waves_done = int(ref.get("waves_done") or "0")
        max_total_waves = 500
        rollover_batch = 40
        try:
            for local_wave in range(rollover_batch):
                if waves_done >= max_total_waves:
                    await workflow.execute_activity(
                        "fail_workflow_run",
                        {**ref, "error_message": f"Workflow exceeded maximum wave cap ({max_total_waves})"},
                        start_to_close_timeout=timedelta(seconds=30),
                        retry_policy=RetryPolicy(maximum_attempts=3),
                    )
                    return
                plan: dict = await workflow.execute_activity(
                    "plan_workflow_wave",
                    ref,
                    start_to_close_timeout=timedelta(seconds=30),
                    retry_policy=RetryPolicy(maximum_attempts=3),
                )
                action = str(plan.get("action") or "stop")
                if action in {"complete", "wait", "stop"}:
                    return
                ready_nodes: list[str] = list(plan.get("ready_nodes") or [])
                if not ready_nodes:
                    return
                node_timeouts: dict[str, Any] = dict(plan.get("node_timeouts") or {})
                results = await asyncio.gather(
                    *[
                        workflow.execute_activity(
                            "execute_workflow_node",
                            {**ref, "node_id": nid},
                            start_to_close_timeout=timedelta(
                                seconds=max(30, min(7200, int(node_timeouts.get(nid) or 300)))
                            ),
                            heartbeat_timeout=timedelta(seconds=30),
                            retry_policy=RetryPolicy(maximum_attempts=1),
                        )
                        for nid in ready_nodes
                    ],
                    return_exceptions=True,
                )
                for res in results:
                    if isinstance(res, BaseException):
                        raise res
                waves_done += 1
                if local_wave + 1 >= rollover_batch or workflow.info().is_continue_as_new_suggested():
                    workflow.continue_as_new({**ref, "waves_done": str(waves_done)})
        except ActivityError as exc:
            detail = str(getattr(exc, "cause", None) or exc)[:800]
            await workflow.execute_activity(
                "fail_workflow_run",
                {**ref, "error_message": detail},
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
            raise


@workflow.defn
class GroupTurn:
    """Durable async execution of a GroupTask decoupled from HTTP message submission."""

    @workflow.run
    async def run(self, ref: dict[str, str]) -> None:
        try:
            await workflow.execute_activity(
                "execute_group_task",
                ref,
                start_to_close_timeout=timedelta(hours=4),
                heartbeat_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
        except ActivityError as exc:
            detail = str(getattr(exc, "cause", None) or exc)[:600]
            await workflow.execute_activity(
                "fail_group_task",
                {**ref, "error_message": detail},
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=3),
            )
            raise


class TemporalDispatch:
    def __init__(self, target: str, queue: str):
        self.target = target
        self.queue = queue

    def __call__(self, ref: dict[str, str]) -> None:
        _CLIENTS.run(asyncio.wait_for(self.start(ref), timeout=15.0), timeout=16.0)

    async def start(self, ref: dict[str, str]) -> None:
        digest = hashlib.sha256(f"{self.queue}/{ref['run']}/{ref['revision']}".encode()).hexdigest()
        try:
            client = await _CLIENTS.get_client(self.target)
            await client.start_workflow(
                AgentTurn.run, ref, id=f"agent-{digest}", task_queue=self.queue,
                # A failed activity can precede the DB claim. execute_turn still requires
                # the original pending revision and atomically claims it before any work.
                id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE_FAILED_ONLY,
            )
        except Exception as exc:
            if type(exc).__name__ != "WorkflowAlreadyStartedError":
                _CLIENTS.invalidate(self.target)
            raise


class TemporalWorkflowDispatch:
    def __init__(self, target: str, queue: str):
        self.target = target
        self.queue = queue

    def __call__(self, ref: dict[str, str]) -> None:
        _CLIENTS.run(asyncio.wait_for(self.start(ref), timeout=15.0), timeout=16.0)

    async def start(self, ref: dict[str, str]) -> None:
        fencing = str(ref.get("fencing_token") or ref.get("revision") or "1")
        digest = hashlib.sha256(f"{self.queue}/wf/{ref['workflow_run_id']}/f{fencing}".encode()).hexdigest()
        try:
            client = await _CLIENTS.get_client(self.target)
            await client.start_workflow(
                WorkflowExecution.run,
                ref,
                id=f"wf-{digest}",
                task_queue=self.queue,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            )
        except Exception as exc:
            if type(exc).__name__ != "WorkflowAlreadyStartedError":
                _CLIENTS.invalidate(self.target)
            raise


class TemporalGroupDispatch:
    def __init__(self, target: str, queue: str):
        self.target = target
        self.queue = queue

    def __call__(self, ref: dict[str, str]) -> None:
        _CLIENTS.run(asyncio.wait_for(self.start(ref), timeout=15.0), timeout=16.0)

    async def start(self, ref: dict[str, str]) -> None:
        digest = hashlib.sha256(
            f"{self.queue}/grp/{ref['task_id']}/{ref.get('fencing_token', '1')}".encode()
        ).hexdigest()
        try:
            client = await _CLIENTS.get_client(self.target)
            await client.start_workflow(
                GroupTurn.run,
                ref,
                id=f"grp-{digest}",
                task_queue=self.queue,
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            )
        except Exception as exc:
            if type(exc).__name__ != "WorkflowAlreadyStartedError":
                _CLIENTS.invalidate(self.target)
            raise
