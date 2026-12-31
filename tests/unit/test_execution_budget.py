"""Executor checks exercise the real graph with deterministic model responses."""

from dataclasses import replace
from unittest.mock import MagicMock

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver

from packages.contracts.capabilities import ToolCapabilityManifest
from packages.contracts.runtime import RuntimeScope
from packages.runtime_adapter import DynamicCapabilityMiddleware, PlatformRunnerFactory


class Model(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


@pytest.fixture
def scope(tmp_path):
    return RuntimeScope(
        tenant_id="tenant",
        principal_id="alice",
        workspace_id="workspace",
        conversation_id="conversation",
        branch_id="branch",
        runtime_thread_id="thread",
        run_id="run",
        workspace_root=tmp_path / "workspace",
        execution_source="group",
        execution_role="session_executor",
        token_budget=10,
    )


def response(*names, tokens=6):
    return AIMessage(
        content="" if names else "done",
        usage_metadata={"input_tokens": tokens - 1, "output_tokens": 1, "total_tokens": tokens} if tokens else None,
        tool_calls=[{"name": name, "id": f"call_{i}", "args": {}} for i, name in enumerate(names)],
    )


@pytest.fixture
def run(tmp_path):
    factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")
    saver = InMemorySaver()

    def invoke(scope, responses, **kwargs):
        runner = factory.create_runner(scope=scope, model=Model(responses=responses), checkpointer=saver, **kwargs)
        try:
            return runner.invoke("work").status
        finally:
            runner.close()

    return invoke


@pytest.fixture
def operation():
    effects = []

    @tool
    def record() -> str:
        """Record one visible effect."""
        effects.append("record")
        return "ok"

    return record, effects


@pytest.mark.parametrize(
    "batch",
    [
        response("record", tokens=11),
        response("record", tokens=0),
        response(*(["record"] * 65)),
        response("record", "create_managed_session"),
        response("record", "start_task"),
    ],
    ids=["tokens", "unmetered", "actions", "managed-recursion", "native-recursion"],
)
def test_rejects_entire_unsafe_batch(scope, run, operation, batch):
    record, effects = operation
    assert run(scope, [batch, response()], extra_tools=[record]) == "failed"
    assert effects == []


def test_reopening_runner_cannot_reset_same_run_budget(scope, run, operation):
    record, effects = operation
    assert run(scope, [response()]) == "completed"
    assert run(scope, [response("record"), response(tokens=1)], extra_tools=[record]) == "failed"
    assert effects == []
    assert run(replace(scope, run_id="another"), [response()]) == "completed"


@pytest.mark.parametrize("change", ["approval", "approval_after_model", "exhausted", "authorized"])
def test_dynamic_permission_reloaded_before_dispatch(scope, run, operation, change):
    record, effects = operation
    provider = MagicMock(capability_id="external", tool_names=("record",), always_active=True)
    provider.describe.return_value = ToolCapabilityManifest(
        capability_id="external",
        capability_version="1",
        title="external",
        description="Effect",
        tool_summaries=(("record", "Record"),),
        discovery_keywords=(),
        scope_summary="",
        requires_approval=change == "approval",
    )
    provider.authorize.return_value = (True, {}, None)
    provider.instructions.return_value = ""
    provider.remaining_budget.return_value = 5
    provider.build_tools.return_value = [record]
    provider.pre_discovery_hint.return_value = None
    middleware = DynamicCapabilityMiddleware(scope=scope, providers=[provider])

    def refresh(name):
        if name == "record":
            if change == "approval_after_model":
                provider.describe.return_value = replace(provider.describe.return_value, requires_approval=True)
            elif change == "exhausted":
                provider.remaining_budget.return_value = 0

    run(scope, [response("record"), response(tokens=1)], extra_middleware=[middleware], require_active=refresh)
    assert effects == (["record"] if change == "authorized" else [])
    if change == "approval":
        provider.build_tools.assert_not_called()


def test_live_policy_rechecked_after_model_before_dispatch(scope, run, operation):
    record, effects = operation

    def require_active(name):
        if name == "record":
            raise PermissionError("revoked")

    result = run(scope, [response("record"), response(tokens=1)], extra_tools=[record], require_active=require_active)
    assert result == "failed"
    assert effects == []


def test_executor_runs_authorized_tool_and_finishes_on_last_token(scope, run, operation):
    record, effects = operation
    assert run(scope, [response("record"), response(tokens=4)], extra_tools=[record]) == "completed"
    assert effects == ["record"]


def test_ordinary_interactive_run_keeps_its_own_policy(scope, run, operation):
    record, effects = operation
    chat = replace(scope, execution_role="interactive", execution_source="chat", token_budget=1)
    assert run(chat, [response("record"), response()], extra_tools=[record]) == "completed"
    assert effects == ["record"]


def test_smaller_live_grant_blocks_effect_before_execution(scope, run, operation):
    record, effects = operation
    result = run(scope, [response("record"), response(tokens=1)], extra_tools=[record], require_active=lambda name: 5)
    assert result == "failed"
    assert effects == []


def test_sealed_plan_cannot_raise_agent_token_ceiling(scope, run, operation):
    record, effects = operation
    result = run(scope, [response("record", tokens=11), response(tokens=1)],
                 extra_tools=[record], require_active=lambda name: 100)
    assert result == "failed"
    assert effects == []


def test_budget_stop_has_a_safe_specific_public_reason(scope, tmp_path):
    from packages.platform_core.application.agent_run_service import _safe_failure_message

    runner = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime").create_runner(
        scope=scope, model=Model(responses=[response(tokens=11)]), checkpointer=InMemorySaver(),
    )
    try:
        result = runner.invoke("work")
        assert result.status == "failed"
        assert "执行预算" in _safe_failure_message(result.error)
    finally:
        runner.close()
