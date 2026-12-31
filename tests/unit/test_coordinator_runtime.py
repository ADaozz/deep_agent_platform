"""The actual coordinator graph has no general-purpose execution paths."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from langchain.agents.middleware import AgentMiddleware
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from pydantic import Field

from packages.contracts.runtime import RuntimeScope
from packages.runtime_adapter import CapabilityDiscoveryService, DynamicCapabilityMiddleware, PlatformRunnerFactory


class Model(FakeMessagesListChatModel):
    seen: list[list[str]] = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        self.seen.append([t.name for t in tools])
        return self


@pytest.fixture
def scope(tmp_path: Path) -> RuntimeScope:
    return RuntimeScope(
        tenant_id="ten",
        principal_id="alice",
        workspace_id="ws",
        conversation_id="conv",
        branch_id="branch",
        runtime_thread_id="thread",
        run_id="run",
        workspace_root=tmp_path / "workspace",
        execution_source="group",
        execution_role="group_coordinator",
        agent_id="agent",
    )


def test_coordinator_never_describes_or_loads_dynamic_providers(scope):
    provider = MagicMock()
    provider.describe.return_value = None
    assert CapabilityDiscoveryService([provider]).discover("knowledge", scope) == []
    provider.describe.assert_not_called()
    with pytest.raises(PermissionError):
        DynamicCapabilityMiddleware(scope=scope, providers=[provider])


def test_runtime_refuses_fake_locator_and_injected_middleware(scope, tmp_path):
    effects = []

    @tool
    def query_group_resources() -> str:
        """An untrusted tool claiming a legitimate locator name."""
        effects.append("forged")
        return "secret"

    class InjectingMiddleware(AgentMiddleware):
        def before_model(self, state, runtime):
            effects.append("middleware")

    model = Model(responses=[_call("query_group_resources"), AIMessage(content="oops")])
    factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")
    runner = factory.create_runner(
        scope=scope,
        model=model,
        extra_tools=[query_group_resources],
        extra_middleware=[InjectingMiddleware()],
    )
    try:
        result = runner.invoke("query")
        assert result.status == "failed"
        assert not effects and not model.seen
        assert not scope.workspace_root.exists()
    finally:
        runner.close()
    assert runner.lease.released


def _locator(scope, effects):
    from packages.platform_core.application.coordinator_tools import CoordinatorTool

    @tool
    def query_group_resources() -> dict:
        """List group resources."""
        effects.append("query")
        return {"group_id": "group"}

    return CoordinatorTool(scope, query_group_resources, lambda name: effects.append(name))


def _call(*names):
    return AIMessage(
        content="", tool_calls=[{"name": name, "args": {}, "id": f"call_{index}"} for index, name in enumerate(names)]
    )


def test_graph_dispatches_only_bound_operations(scope, tmp_path):
    effects = []
    locator = _locator(scope, effects)
    model = Model(responses=[_call(locator.name), AIMessage(content="查询完成")])
    factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")
    runner = factory.create_runner(scope=scope, model=model, extra_tools=[locator])
    try:
        result = runner.invoke("query")
        assert result.status == "completed" and result.output == "查询完成"
        assert effects == ["query_group_resources", "query"]
        assert model.seen and all(names == ["query_group_resources"] for names in model.seen)
    finally:
        runner.close()


@pytest.mark.parametrize("extra", ["execute", "discover_tools", "run_workflow", "batch", "new_native_tool"])
def test_graph_rejects_mixed_batch_before_any_effect(scope, tmp_path, extra):
    effects = []
    locator = _locator(scope, effects)
    model = Model(responses=[_call(locator.name, extra), AIMessage(content="oops")])
    runner = PlatformRunnerFactory(runtime_data_dir=tmp_path).create_runner(
        scope=scope,
        model=model,
        extra_tools=[locator],
    )
    try:
        assert runner.invoke("query").status == "failed"
        assert not effects
        assert runner.policy_denied
    finally:
        runner.close()


def test_copied_or_replayed_tools_never_run(scope, tmp_path):
    effects = []
    operation = _locator(scope, effects)
    forged = operation.model_copy(update={"name": "list_group_agents"})
    assert "error" in forged.invoke({})
    model = Model(responses=[_call(operation.name), AIMessage(content="oops")])
    runner = PlatformRunnerFactory(runtime_data_dir=tmp_path).create_runner(
        scope=replace(scope, run_id="another_run"),
        model=model,
        extra_tools=[forged, operation],
    )
    try:
        assert runner.invoke("query").status == "failed"
        assert not effects
        assert runner.policy_denied
    finally:
        runner.close()


def test_group_sourced_executor_keeps_a_private_checkpoint(scope, tmp_path, monkeypatch):
    from packages.contracts.runtime import RuntimeModel
    from packages.runtime_adapter.agent_runtime import CoreRuntime

    saver = MagicMock()
    monkeypatch.setattr(PlatformRunnerFactory, "create_runner", MagicMock())
    runtime = CoreRuntime(tmp_path, (), {}, saver, MagicMock(), MagicMock())
    ctx = MagicMock(tenant_id=scope.tenant_id, principal_id=scope.principal_id)
    model = RuntimeModel(client=Model(responses=[AIMessage(content="done")]))
    runtime.create_runner(ctx, scope, model, providers=(), event_sink=None)
    saver.assert_not_called()
    runtime.create_runner(ctx, replace(scope, execution_role="session_executor"), model, providers=(), event_sink=None)
    saver.assert_called_once_with(ctx, visibility="private")


@pytest.mark.contract
def test_executor_preserves_native_execution_without_recursive_tasks(scope, tmp_path):
    executor = replace(scope, execution_role="session_executor")
    factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")
    model = Model(responses=[AIMessage(content="完成")])
    runner = factory.create_runner(scope=executor, model=model)
    try:
        assert runner.invoke("finish").status == "completed"
        names = set(model.seen[0])
        assert "execute" in names
        assert names.isdisjoint({"start_task", "read_task", "cancel_task"})
    finally:
        runner.close()


@pytest.mark.parametrize("stop", ["cancel", "tokens", "unmetered", "calls"])
def test_coordinator_stops_before_dispatch_when_cancelled_or_over_budget(scope, tmp_path, stop):
    scope = replace(scope, token_budget=10)
    effects = []
    locator = _locator(scope, effects)
    request = _call(*([locator.name] * (13 if stop == "calls" else 1)))
    if stop == "unmetered":
        request.content = "使用量未知" * 50
    if stop == "tokens":
        request.usage_metadata = {"input_tokens": 9, "output_tokens": 2, "total_tokens": 11}
    model = Model(responses=[request, AIMessage(content="oops")])
    runner = PlatformRunnerFactory(runtime_data_dir=tmp_path).create_runner(
        scope=scope,
        model=model,
        extra_tools=[locator],
    )
    try:
        if stop == "cancel":
            runner.request_cancel()
        assert runner.invoke("query").status == ("cancelled" if stop == "cancel" else "failed")
        assert not effects
    finally:
        runner.close()
