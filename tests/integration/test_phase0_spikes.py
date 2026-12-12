"""Phase 0 real technical verification spikes: PostgreSQL 17 PostgresSaver & Temporal Python SDK."""

from __future__ import annotations

import os
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import BaseTool
from langgraph.checkpoint.postgres import PostgresSaver
from temporalio import activity
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from packages.contracts.runtime import RuntimeScope
from packages.runtime_adapter import PlatformRunnerFactory
from tests.integration._temporal_workflow import AgentNodeVerificationWorkflow


class EchoHistoryChatModel(BaseChatModel):
    """Echoes the count and text of prior human messages to prove checkpoint recovery."""

    @property
    def _llm_type(self) -> str:
        return "echo-history-model"

    def bind_tools(self, tools: Sequence[dict[str, Any] | type | BaseTool], **kwargs: Any) -> EchoHistoryChatModel:
        del tools, kwargs
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        del stop, run_manager, kwargs
        humans = [str(m.content) for m in messages if m.type == "human"]
        reply = f"turns={len(humans)}|history={' -> '.join(humans)}"
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=reply))])


@pytest.mark.integration
def test_postgres_checkpointer_persistence_and_recovery(tmp_path: Path) -> None:
    pg_uri = os.environ.get("TEST_POSTGRES_URI")
    if not pg_uri:
        pytest.skip("Set TEST_POSTGRES_URI to run PostgreSQL 17 checkpointer verification")

    with PostgresSaver.from_conn_string(pg_uri) as saver:
        assert saver.conn.info.server_version // 10000 == 17
        saver.setup()

        factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")
        thread_id = f"pg_thread_{uuid4().hex}"
        scope_1 = RuntimeScope(
            tenant_id="tenant_pg",
            principal_id="user_pg",
            workspace_id="ws_pg",
            conversation_id="conv_pg",
            branch_id="branch_pg",
            runtime_thread_id=thread_id,
            run_id="run_pg_1",
            workspace_root=tmp_path / "ws_pg",
        )

        # Turn 1 on Runner #1
        runner_1 = factory.create_runner(scope=scope_1, model=EchoHistoryChatModel(), checkpointer=saver)
        try:
            res_1 = runner_1.invoke("first_constraint_alpha")
            assert res_1.status == "completed"
            assert "turns=1" in (res_1.output or "")
            assert "first_constraint_alpha" in (res_1.output or "")
        finally:
            runner_1.close()

    # Reopen the connection as well as the Runner to rule out process-local state.
    with PostgresSaver.from_conn_string(pg_uri) as saver:
        scope_2 = RuntimeScope(
            tenant_id="tenant_pg",
            principal_id="user_pg",
            workspace_id="ws_pg",
            conversation_id="conv_pg",
            branch_id="branch_pg",
            runtime_thread_id=thread_id,
            run_id="run_pg_2",
            workspace_root=tmp_path / "ws_pg",
        )
        runner_2 = factory.create_runner(scope=scope_2, model=EchoHistoryChatModel(), checkpointer=saver)
        try:
            assert runner_2.session_store.has_checkpoint(thread_id)
            res_2 = runner_2.invoke("second_turn_beta")
            assert res_2.status == "completed"
            assert "turns=2" in (res_2.output or "")
            assert "first_constraint_alpha" in (res_2.output or "")
            assert "second_turn_beta" in (res_2.output or "")
        finally:
            runner_2.close()


@activity.defn(name="run_agent_node_activity")
def run_agent_node_activity(payload: dict[str, str]) -> dict[str, str]:
    """Temporal Activity invoking deep_agent_cli via PlatformRunnerFactory (One Harness)."""
    runtime_dir = Path(payload["runtime_dir"])
    workspace_dir = Path(payload["workspace_dir"])
    factory = PlatformRunnerFactory(runtime_data_dir=runtime_dir)
    scope = RuntimeScope(
        tenant_id=payload["tenant_id"],
        principal_id=payload["principal_id"],
        workspace_id="ws_temporal",
        conversation_id="conv_temporal",
        branch_id="branch_temporal",
        runtime_thread_id=payload["thread_id"],
        run_id=payload["run_id"],
        workspace_root=workspace_dir,
    )
    runner = factory.create_runner(scope=scope, model=EchoHistoryChatModel())
    try:
        result = runner.invoke(payload["prompt"])
        return {"status": result.status, "output": result.output or ""}
    finally:
        runner.close()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_temporal_workflow_executes_agent_runner_activity(tmp_path: Path) -> None:
    async with await WorkflowEnvironment.start_time_skipping() as env:
        task_queue = "phase0-agent-verify"
        payload = {
            "runtime_dir": str(tmp_path / "runtime"),
            "workspace_dir": str(tmp_path / "ws"),
            "tenant_id": "tenant_temporal",
            "principal_id": "user_temporal",
            "thread_id": "thread_temporal_1",
            "run_id": "run_temporal_1",
            "prompt": "temporal_durable_hello",
        }
        with ThreadPoolExecutor(max_workers=4) as executor:
            async with Worker(
                env.client,
                task_queue=task_queue,
                workflows=[AgentNodeVerificationWorkflow],
                activities=[run_agent_node_activity],
                activity_executor=executor,
            ):
                result = await env.client.execute_workflow(
                    AgentNodeVerificationWorkflow.run,
                    payload,
                    id="wf-phase0-verify-1",
                    task_queue=task_queue,
                )
        assert result["status"] == "completed"
        assert "temporal_durable_hello" in result["output"]
