"""Contract tests for DynamicCapabilityMiddleware with real deep-agent-core & Bubblewrap."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import BaseTool, tool
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import Field

from packages.contracts.capabilities import (
    CapabilityActivationState,
    CapabilityStateRecord,
    ToolCapabilityManifest,
)
from packages.contracts.runtime import RuntimeScope
from packages.runtime_adapter import (
    DISCOVER_TOOLS_NAME,
    DYNAMIC_CAPABILITIES_STATE_KEY,
    DynamicCapabilityMiddleware,
    PlatformRunnerFactory,
)


class InspectingScriptedModel(BaseChatModel):
    """Records exact bound tool names and system prompts sent on every model call."""

    responses: list[AIMessage]
    call_index: int = 0
    seen_tool_names: list[tuple[str, ...]] = Field(default_factory=list)
    seen_system_prompts: list[str] = Field(default_factory=list)
    seen_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "inspecting-scripted-model"

    def bind_tools(self, tools: Sequence[dict[str, Any] | type | BaseTool], **kwargs: Any) -> InspectingScriptedModel:
        del kwargs
        names = tuple(
            (t.get("name") or t.get("function", {}).get("name") or "") if isinstance(t, dict) else t.name
            for t in tools
        )
        self.seen_tool_names.append(names)
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        del stop, run_manager, kwargs
        self.seen_messages.append(list(messages))
        sys_text = "\n".join(str(m.content) for m in messages if isinstance(m, SystemMessage))
        self.seen_system_prompts.append(sys_text)
        idx = min(self.call_index, len(self.responses) - 1)
        self.call_index += 1
        return ChatResult(generations=[ChatGeneration(message=self.responses[idx])])


class StubRagProvider:
    """In-process DynamicToolCapabilityProvider for contract testing lifecycle & recovery."""

    capability_id = "knowledge.rag"
    capability_version = "1.0.0"
    tool_names = ("search_knowledge",)

    def __init__(self, *, authorized: bool = True, budget: int = 6) -> None:
        self.authorized = authorized
        self.budget = budget
        self.executions: list[str] = []

    def describe(self, scope: RuntimeScope) -> ToolCapabilityManifest | None:
        if not self.authorized:
            return None
        return ToolCapabilityManifest(
            capability_id=self.capability_id,
            capability_version=self.capability_version,
            title="知识检索",
            description="检索历史上传文件与内部规范",
            tool_summaries=(("search_knowledge", "检索资料并返回证据"),),
            discovery_keywords=("文件", "规范", "知识", "报销", "search_knowledge", "knowledge"),
            scope_summary="个人文件库（Base）",
            authorized_scope={"mode": "default", "spaces": ["base"], "explicit_space_id": None},
        )

    def authorize(
        self, scope: RuntimeScope, record: CapabilityStateRecord | None = None
    ) -> tuple[bool, dict[str, Any] | None, str | None]:
        del scope, record
        if not self.authorized:
            return False, None, "权限已撤销"
        return True, {"mode": "default", "spaces": ["base"], "explicit_space_id": None}, None

    def remaining_budget(self, scope: RuntimeScope) -> int | None:
        del scope
        return self.budget

    def build_tools(self, scope: RuntimeScope, record: CapabilityStateRecord) -> Sequence[BaseTool]:
        del scope, record
        provider = self

        @tool
        def search_knowledge(query: str = "", exact: bool = False, around: str = "") -> dict[str, Any]:
            """检索当前已授权资料。"""
            del exact, around
            if provider.budget <= 0:
                return {"remaining": 0, "evidence": []}
            provider.budget -= 1
            provider.executions.append(query)
            return {
                "remaining": provider.budget,
                "evidence": [{"key": "K1", "filename": "travel.docx", "location": "段落 2", "text": f"命中:{query} 480元"}],
            }

        return (search_knowledge,)

    def instructions(self, scope: RuntimeScope, record: CapabilityStateRecord) -> str:
        del scope, record
        return "RAG_PROGRESSIVE_INSTRUCTIONS: 使用 search_knowledge 并标注 [K1]。"

    def pre_discovery_hint(self, scope: RuntimeScope) -> str | None:
        del scope
        return None


def _scope(
    tmp_path: Path,
    *,
    tenant_id: str = "tenant_a",
    branch_id: str = "br_1",
    thread_id: str = "th_1",
    run_id: str = "run_1",
    permission_mode: str = "allow",
) -> RuntimeScope:
    return RuntimeScope(
        tenant_id=tenant_id,
        principal_id=f"user_{tenant_id}",
        workspace_id=f"ws_{tenant_id}",
        conversation_id=f"conv_{tenant_id}",
        branch_id=branch_id,
        runtime_thread_id=thread_id,
        run_id=run_id,
        workspace_root=tmp_path / "workspaces" / tenant_id / branch_id,
        permission_mode=permission_mode,
    )


@pytest.mark.contract
def test_default_turn_has_no_rag_schema_or_prompt_and_loads_lazily_on_demand(tmp_path: Path) -> None:
    factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")
    saver = InMemorySaver()
    provider = StubRagProvider()
    lifecycle: list[tuple[str, str]] = []

    # 1. Ordinary Q&A: NO search_knowledge schema, NO RAG instructions!
    scope_qa = _scope(tmp_path, run_id="run_qa")
    mw_qa = DynamicCapabilityMiddleware(
        scope=scope_qa,
        providers=[provider],
        on_lifecycle_event=lambda rec, ev: lifecycle.append((rec.activation_state.value, ev)),
    )
    model_qa = InspectingScriptedModel(responses=[AIMessage(content="Python GIL 是全局解释器锁。")])
    runner_qa = factory.create_runner(scope=scope_qa, model=model_qa, checkpointer=saver, extra_middleware=[mw_qa])
    try:
        res = runner_qa.invoke("解释 Python GIL。")
        assert res.status == "completed"
        assert DISCOVER_TOOLS_NAME in model_qa.seen_tool_names[0]
        assert "search_knowledge" not in model_qa.seen_tool_names[0]
        assert "RAG_PROGRESSIVE_INSTRUCTIONS" not in model_qa.seen_system_prompts[0]
        assert provider.executions == []
    finally:
        runner_qa.close()

    # 2. Knowledge Q&A on same branch (new run): discovers -> injects on call 2 -> executes -> stays in same runner!
    scope_rag = _scope(tmp_path, run_id="run_rag")
    mw_rag = DynamicCapabilityMiddleware(
        scope=scope_rag,
        providers=[provider],
        idle_deactivate_after=2,
        on_lifecycle_event=lambda rec, ev: lifecycle.append((rec.activation_state.value, ev)),
    )
    ws = str(scope_rag.workspace_root.resolve())
    model_rag = InspectingScriptedModel(
        responses=[
            AIMessage(content="", tool_calls=[{"id": "c1", "name": "discover_tools", "args": {"query": "差旅报销文件"}}]),
            AIMessage(content="", tool_calls=[{"id": "c2", "name": "search_knowledge", "args": {"query": "杭州住宿费"}}]),
            # Switch to non-RAG workspace tools for 2 cycles -> triggers safe idle deactivation!
            AIMessage(content="", tool_calls=[{"id": "c3", "name": "ls", "args": {"path": ws}}]),
            AIMessage(content="", tool_calls=[{"id": "c4", "name": "ls", "args": {"path": ws}}]),
            AIMessage(content="杭州住宿费上限 480 元 [K1]"),
        ]
    )
    runner_rag = factory.create_runner(scope=scope_rag, model=model_rag, checkpointer=saver, extra_middleware=[mw_rag])
    try:
        res = runner_rag.invoke("查一下之前上传的差旅报销文件，杭州住宿费上限是多少？")
        assert res.status == "completed"
        assert "480" in (res.output or "")
        # Call 1: no RAG schema, no RAG prompt
        assert "search_knowledge" not in model_rag.seen_tool_names[0]
        assert "RAG_PROGRESSIVE_INSTRUCTIONS" not in model_rag.seen_system_prompts[0]
        # Call 2: dynamically injected after discover_tools!
        assert "search_knowledge" in model_rag.seen_tool_names[1]
        assert "RAG_PROGRESSIVE_INSTRUCTIONS" in model_rag.seen_system_prompts[1]
        # Call 5 (after 2 idle non-RAG cycles): safely deactivated & instructions removed, while evidence preserved!
        assert "search_knowledge" not in model_rag.seen_tool_names[4]
        assert "RAG_PROGRESSIVE_INSTRUCTIONS" not in model_rag.seen_system_prompts[4]
        assert any("480元" in str(m.content) for m in model_rag.seen_messages[4])
        assert provider.executions == ["杭州住宿费"]
        assert provider.budget == 5
        assert any(state == "discovered" for state, _ in lifecycle)
        assert any(state == "activated" for state, _ in lifecycle)
        assert any(state == "executing" for state, _ in lifecycle)
        assert any(state == "deactivated" for state, _ in lifecycle)
    finally:
        runner_rag.close()


@pytest.mark.contract
def test_pause_resume_and_revocation_and_branch_isolation(tmp_path: Path) -> None:
    factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")
    saver = InMemorySaver()
    provider = StubRagProvider(authorized=True, budget=6)

    # Pause after discover_tools, destroy runner 1, resume with brand-new runner 2 & middleware!
    scope = _scope(tmp_path, branch_id="br_recover", thread_id="th_recover", run_id="run_recover")
    model_1 = InspectingScriptedModel(
        responses=[
            AIMessage(content="", tool_calls=[{"id": "d1", "name": "discover_tools", "args": {"query": "内部规范"}}]),
            AIMessage(content="should not run before pause"),
        ]
    )
    mw_1 = DynamicCapabilityMiddleware(scope=scope, providers=[provider])
    runner_1 = factory.create_runner(scope=scope, model=model_1, checkpointer=saver, extra_middleware=[mw_1])

    # Pause right after discover_tools finishes (before model call 2).
    orig_discover = mw_1._handle_discover

    def _discover_then_pause(*, query: str, runtime: Any) -> Any:
        out = orig_discover(query=query, runtime=runtime)
        runner_1.request_pause()
        return out

    mw_1._handle_discover = _discover_then_pause  # type: ignore[method-assign]
    try:
        first = runner_1.invoke("查内部规范")
        assert first.status == "paused"
    finally:
        runner_1.close()

    # Branch B on same checkpointer MUST NOT see Branch A's activated capability!
    scope_b = _scope(tmp_path, branch_id="br_other", thread_id="th_other", run_id="run_other")
    model_b = InspectingScriptedModel(responses=[AIMessage(content="isolated")])
    runner_b = factory.create_runner(
        scope=scope_b,
        model=model_b,
        checkpointer=saver,
        extra_middleware=[DynamicCapabilityMiddleware(scope=scope_b, providers=[provider])],
    )
    try:
        assert runner_b.invoke("hello").status == "completed"
        assert "search_knowledge" not in model_b.seen_tool_names[0]
    finally:
        runner_b.close()

    # Resume Branch A on brand-new runner 2: search_knowledge MUST be restored from checkpoint!
    model_2 = InspectingScriptedModel(
        responses=[
            AIMessage(content="", tool_calls=[{"id": "s1", "name": "search_knowledge", "args": {"query": "编码规范"}}]),
            AIMessage(content="", tool_calls=[{"id": "s2", "name": "search_knowledge", "args": {"query": "已被撤权"}}]),
            AIMessage(content="已处理撤权"),
        ]
    )

    class RevokingModel(InspectingScriptedModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            # Revoke authorization right after first search_knowledge succeeded!
            if len(provider.executions) == 1:
                provider.authorized = False
            return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

    revoking_model = RevokingModel(responses=model_2.responses)
    mw_2 = DynamicCapabilityMiddleware(scope=scope, providers=[provider])
    runner_2 = factory.create_runner(scope=scope, model=revoking_model, checkpointer=saver, extra_middleware=[mw_2])
    try:
        resumed = runner_2.continue_run()
        assert resumed.status == "completed"
        # Call 1 after resume had search_knowledge restored from checkpoint!
        assert "search_knowledge" in revoking_model.seen_tool_names[0]
        # Only the first search executed; second was blocked because provider.authorized became False!
        assert provider.executions == ["编码规范"]
        assert provider.budget == 5
        # Final state in checkpoint is REVOKED!
        state = runner_2.runner.prepared.graph.get_state({"configurable": {"thread_id": scope.runtime_thread_id}})
        cap = state.values[DYNAMIC_CAPABILITIES_STATE_KEY]["knowledge.rag"]
        assert cap["activation_state"] == CapabilityActivationState.REVOKED.value
        assert cap["remaining_budget"] == 5
    finally:
        runner_2.close()
