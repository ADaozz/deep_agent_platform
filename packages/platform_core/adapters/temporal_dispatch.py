"""Only opaque references cross the Temporal boundary."""
import asyncio
import hashlib
from datetime import timedelta

from temporalio import workflow
from temporalio.client import Client
from temporalio.common import RetryPolicy, WorkflowIDReusePolicy
from temporalio.exceptions import ActivityError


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
    """Durable multi-node DAG workflow orchestrator executing waves in parallel across Worker crashes."""

    @workflow.run
    async def run(self, ref: dict[str, str]) -> None:
        try:
            for _ in range(100):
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
                await asyncio.gather(
                    *[
                        workflow.execute_activity(
                            "execute_workflow_node",
                            {**ref, "node_id": nid},
                            start_to_close_timeout=timedelta(hours=2),
                            heartbeat_timeout=timedelta(seconds=30),
                            retry_policy=RetryPolicy(maximum_attempts=1),
                        )
                        for nid in ready_nodes
                    ]
                )
        except ActivityError as exc:
            detail = str(getattr(exc, "cause", None) or exc)[:800]
            await workflow.execute_activity(
                "fail_workflow_run",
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
        asyncio.run(asyncio.wait_for(self.start(ref), timeout=15))

    async def start(self, ref: dict[str, str]) -> None:
        client = await Client.connect(self.target)
        digest = hashlib.sha256(f"{self.queue}/{ref['run']}/{ref['revision']}".encode()).hexdigest()
        await client.start_workflow(
            AgentTurn.run, ref, id=f"agent-{digest}", task_queue=self.queue,
            id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
        )


class TemporalWorkflowDispatch:
    def __init__(self, target: str, queue: str):
        self.target = target
        self.queue = queue

    def __call__(self, ref: dict[str, str]) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None and loop.is_running():
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(lambda: asyncio.run(asyncio.wait_for(self.start(ref), timeout=15))).result()
            return
        asyncio.run(asyncio.wait_for(self.start(ref), timeout=15))

    async def start(self, ref: dict[str, str]) -> None:
        client = await Client.connect(self.target)
        digest = hashlib.sha256(f"{self.queue}/wf/{ref['workflow_run_id']}/{ref['revision']}".encode()).hexdigest()
        await client.start_workflow(
            WorkflowExecution.run,
            ref,
            id=f"wf-{digest}",
            task_queue=self.queue,
            id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE,
        )
