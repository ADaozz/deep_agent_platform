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
