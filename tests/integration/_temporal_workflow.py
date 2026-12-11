"""Pure deterministic Temporal workflow module (zero langchain/deep_agent_cli imports)."""

from __future__ import annotations

from datetime import timedelta

from temporalio import workflow


@workflow.defn
class AgentNodeVerificationWorkflow:
    @workflow.run
    async def run(self, payload: dict[str, str]) -> dict[str, str]:
        return await workflow.execute_activity(
            "run_agent_node_activity",
            payload,
            start_to_close_timeout=timedelta(seconds=30),
        )
