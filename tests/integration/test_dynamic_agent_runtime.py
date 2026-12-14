"""Integration tests for Dynamic Agent Runtime: Base/Explicit scopes, Multi-Tenant isolation, and Worker recovery."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import BaseTool
from pydantic import Field

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.contracts.runtime import RuntimeModel
from packages.platform_core.domain.conversations import ModelOption
from tests.integration.test_knowledge import login
from tests.integration.test_phase2_human_input import _wait_for_status
from tests.integration.worker_process import isolated_worker


class _DynamicScriptedModel(BaseChatModel):
    responses: list[AIMessage]
    call_index: int = 0
    seen_tools: list[tuple[str, ...]] = Field(default_factory=list)
    seen_prompts: list[str] = Field(default_factory=list)
    seen_messages: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "dynamic-integration-scripted"

    def bind_tools(self, tools: Sequence[dict[str, Any] | type | BaseTool], **kwargs: Any) -> _DynamicScriptedModel:
        del kwargs
        names = tuple(
            (t.get("name") or t.get("function", {}).get("name") or "") if isinstance(t, dict) else t.name
            for t in tools
        )
        self.seen_tools.append(names)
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
        self.seen_prompts.append("\n".join(str(m.content) for m in messages if isinstance(m, SystemMessage)))
        idx = min(self.call_index, len(self.responses) - 1)
        self.call_index += 1
        return ChatResult(generations=[ChatGeneration(message=self.responses[idx])])


class _TurnScriptFactory:
    def __init__(self, script: list[AIMessage]) -> None:
        self._script = script
        self.built_models: list[_DynamicScriptedModel] = []

    def list_models(self, ctx: Any, project_id: str | None = None) -> list[ModelOption]:
        del ctx, project_id
        return [ModelOption(model_id="scripted", label="Scripted", provider="Test")]

    def build_model(self, model_id: str, **kwargs: Any) -> RuntimeModel:
        del model_id, kwargs
        model = _DynamicScriptedModel(responses=list(self._script))
        self.built_models.append(model)
        return RuntimeModel(client=model, settings=None)


class _RecoveryWorkerModel(BaseChatModel):
    """Picklable multi-step model used across real Temporal worker restarts."""

    @property
    def _llm_type(self) -> str:
        return "dynamic-recovery-worker-model"

    def bind_tools(self, tools: Sequence[dict[str, Any] | type | BaseTool], **kwargs: Any) -> _RecoveryWorkerModel:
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
        tool_msgs = [m for m in messages if m.type == "tool"]
        names = [getattr(m, "name", "") for m in tool_msgs]
        if "discover_tools" not in names:
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="",
                            tool_calls=[{"id": "call_disc_1", "name": "discover_tools", "args": {"query": "差旅报销文件"}}],
                        )
                    )
                ]
            )
        search_count = names.count("search_knowledge")
        if search_count == 0:
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="",
                            tool_calls=[{"id": "call_sk_1", "name": "search_knowledge", "args": {"query": "HZ-480", "exact": True}}],
                        )
                    )
                ]
            )
        if "execute" not in names:
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "id": "call_exec_1",
                                    "name": "execute",
                                    "args": {"command": "echo ONCE >> side_effect.log"},
                                }
                            ],
                        )
                    )
                ]
            )
        if "request_human_input" not in names:
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "id": "call_hi_1",
                                    "name": "request_human_input",
                                    "args": {
                                        "reason": "确认复核杭州标准",
                                        "question": "请确认是否继续复核杭州标准",
                                        "interaction_type": "confirmation",
                                        "title": "确认城市",
                                        "fields": [{"id": "confirm", "type": "text", "label": "确认", "required": True}],
                                    },
                                }
                            ],
                        )
                    )
                ]
            )
        if search_count == 1:
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="",
                            tool_calls=[{"id": "call_sk_2", "name": "search_knowledge", "args": {"query": "HZ-480", "exact": True}}],
                        )
                    )
                ]
            )
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(content="恢复完成：杭州住宿费上限为 480 元 [K1]，预算未重置。")
                )
            ]
        )


class _RecoveryWorkerFactory:
    def list_models(self, ctx: Any, project_id: str | None = None) -> list[ModelOption]:
        del ctx, project_id
        return [ModelOption(model_id="recovery", label="Recovery", provider="Test")]

    def build_model(self, model_id: str, **kwargs: Any) -> RuntimeModel:
        del model_id, kwargs
        return RuntimeModel(client=_RecoveryWorkerModel(), settings=None)


@pytest.mark.integration
def test_default_base_dynamic_discovery_isolated_from_standalone_space_and_sources_endpoint():
    factory = _TurnScriptFactory(
        [
            AIMessage(content="", tool_calls=[{"id": "d1", "name": "discover_tools", "args": {"query": "差旅报销规定"}}]),
            AIMessage(content="", tool_calls=[{"id": "s1", "name": "search_knowledge", "args": {"query": "TB-480", "exact": True}}]),
            AIMessage(content="", tool_calls=[{"id": "s2", "name": "search_knowledge", "args": {"query": "SECRET-999", "exact": True}}]),
            AIMessage(content="杭州住宿费上限为 480 元 [K1]。"),
        ]
    )
    container = build_container(PlatformSettings(knowledge_model_id=None), model_factory=factory)
    try:
        with TestClient(create_app(container)) as client:
            ws = login(client)
            # Upload travel policy to Base (upload) and an unrelated secret to a standalone space.
            assert client.post(
                "/api/v1/files/uploads",
                data={"workspace_id": ws},
                files={"file": ("travel.txt", "TB-480 杭州出差住宿费上限为每人每晚 480 元。".encode())},
            ).status_code == 201
            space = client.post("/api/v1/knowledge/spaces", json={"name": "机密库"}).json()["space_id"]
            assert client.post(
                f"/api/v1/knowledge/spaces/{space}/uploads",
                data={"workspace_id": ws},
                files={"file": ("secret.txt", "SECRET-999 独立知识库机密数据。".encode())},
            ).status_code == 201

            conv = client.post("/api/v1/conversations", json={"workspace_id": ws, "model_id": "scripted", "permission_mode": "allow"}).json()
            branch_id = conv["default_branch_id"]
            # Notice: NO knowledge_space_id selected!
            run_resp = client.post(
                f"/api/v1/branches/{branch_id}/runs",
                json={"prompt": "我之前上传的差旅报销规定中，杭州住宿费上限是多少？"},
            )
            assert run_resp.status_code == 202
            run_id = run_resp.json()["run_id"]

            me = client.get("/api/v1/me").json()
            ctx = container.identity_service.worker_context(me["principal_id"], client.headers["X-Tenant-Id"])
            run_rec = container.agent_run_service.get_run(ctx, run_id)
            assert run_rec.knowledge_space_id is None

            from contextlib import nullcontext

            container.agent_run_service.execute_turn(
                ctx,
                container.agent_run_service._ref(run_rec),
                lambda _runner: nullcontext(),
            )

            finished = client.get(f"/api/v1/runs/{run_id}").json()
            assert finished["status"] == "COMPLETED"
            assert "480" in finished["output_text"]

            # Verify dynamic tool injection: Call 1 had NO search_knowledge; Call 2 had search_knowledge!
            model = factory.built_models[0]
            assert "discover_tools" in model.seen_tools[0]
            assert "search_knowledge" not in model.seen_tools[0]
            assert "search_knowledge" not in model.seen_prompts[0]
            assert "search_knowledge" in model.seen_tools[1]
            assert "search_knowledge" in model.seen_prompts[1]

            # Verify Base hit found and standalone space secret NOT leaked!
            tool_outputs = "\n".join(str(m.content) for m in model.seen_messages[-1] if m.type == "tool")
            assert "480 元" in tool_outputs
            assert "SECRET-999" not in tool_outputs

            # Verify /runs/{run_id}/sources works for default-scope dynamic RAG runs!
            sources = client.get(f"/api/v1/knowledge/runs/{run_id}/sources").json()
            assert len(sources) == 1
            assert sources[0]["key"] == "K1"
            assert "480" in sources[0]["text"]

            # Verify Level 0/1 SSE presentation events hide discover_tools & show clean summary!
            events_text = client.get(f"/api/v1/runs/{run_id}/events").text
            assert "正在检索相关资料" in events_text
            assert "已找到 1 条相关依据" in events_text
            assert "discover_tools" not in events_text
            assert "DynamicCapabilityMiddleware" not in events_text
            assert "SECRET-999" not in events_text
    finally:
        container.close()


@pytest.mark.integration
def test_multi_tenant_isolation_and_live_revocation():
    factory = _TurnScriptFactory(
        [
            AIMessage(content="", tool_calls=[{"id": "d1", "name": "discover_tools", "args": {"query": "差旅规范"}}]),
            AIMessage(content="", tool_calls=[{"id": "s1", "name": "search_knowledge", "args": {"query": "TENANT-TAG", "exact": True}}]),
            AIMessage(content="结果 [K1]"),
        ]
    )
    container = build_container(PlatformSettings(knowledge_model_id=None), model_factory=factory)
    try:
        with TestClient(create_app(container)) as client:
            from contextlib import nullcontext

            # Tenant A uploads ALPHA data.
            ws_a = login(client)
            headers_a = dict(client.headers)
            principal_a = client.get("/api/v1/me").json()["principal_id"]
            file_a = client.post(
                "/api/v1/files/uploads",
                data={"workspace_id": ws_a},
                files={"file": ("a.txt", b"TENANT-TAG ALPHA_ONLY_480")},
            ).json()["file_id"]

            # Tenant B uploads BETA data.
            ws_b = login(client)
            headers_b = dict(client.headers)
            principal_b = client.get("/api/v1/me").json()["principal_id"]
            client.post(
                "/api/v1/files/uploads",
                data={"workspace_id": ws_b},
                files={"file": ("b.txt", b"TENANT-TAG BETA_ONLY_990")},
            )

            # Run both tenants on identical prompt.
            run_ids = {}
            for tag, hdrs, ws, pid in [("A", headers_a, ws_a, principal_a), ("B", headers_b, ws_b, principal_b)]:
                conv = client.post("/api/v1/conversations", headers=hdrs, json={"workspace_id": ws, "model_id": "scripted", "permission_mode": "allow"}).json()
                run_id = client.post(f"/api/v1/branches/{conv['default_branch_id']}/runs", headers=hdrs, json={"prompt": "查 TENANT-TAG"}).json()["run_id"]
                ctx = container.identity_service.worker_context(pid, hdrs["x-tenant-id"])
                run_rec = container.agent_run_service.get_run(ctx, run_id)
                container.agent_run_service.execute_turn(ctx, container.agent_run_service._ref(run_rec), lambda _r: nullcontext())
                run_ids[tag] = run_id

            sources_a = client.get(f"/api/v1/knowledge/runs/{run_ids['A']}/sources", headers=headers_a).json()
            sources_b = client.get(f"/api/v1/knowledge/runs/{run_ids['B']}/sources", headers=headers_b).json()
            assert len(sources_a) == 1 and "ALPHA_ONLY_480" in sources_a[0]["text"]
            assert len(sources_b) == 1 and "BETA_ONLY_990" in sources_b[0]["text"]
            # Cross-tenant source fetch fails closed (404).
            assert client.get(f"/api/v1/knowledge/runs/{run_ids['A']}/sources", headers=headers_b).status_code == 404

            # Delete Tenant A's file -> Tenant A's sources immediately become empty!
            assert client.delete(f"/api/v1/files/{file_a}", headers=headers_a).status_code == 204
            assert client.get(f"/api/v1/knowledge/runs/{run_ids['A']}/sources", headers=headers_a).json() == []
    finally:
        container.close()


@pytest.mark.integration
def test_worker_restart_restores_dynamic_rag_preserves_budget_and_no_side_effect_replay():
    settings = PlatformSettings(agent_queue="dyn-recover-" + uuid.uuid4().hex, knowledge_model_id=None)
    container = build_container(settings, model_factory=_RecoveryWorkerFactory())
    try:
        with TestClient(create_app(container)) as api:
            ws = login(api)
            headers = dict(api.headers)
            assert api.post(
                "/api/v1/files/uploads",
                data={"workspace_id": ws},
                files={"file": ("policy.txt", "HZ-480 杭州出差住宿费上限为 480 元。".encode())},
            ).status_code == 201

            conv = api.post(
                "/api/v1/conversations",
                headers=headers,
                json={"workspace_id": ws, "model_id": "recovery"},
            ).json()
            branch_id = conv["default_branch_id"]
            run_id = api.post(
                f"/api/v1/branches/{branch_id}/runs",
                headers=headers,
                json={"prompt": "查杭州住宿费并记录日志"},
            ).json()["run_id"]

            # Worker 1: runs discover_tools -> search_knowledge (#1, budget 6->5) -> execute -> pauses at request_human_input!
            with isolated_worker(_RecoveryWorkerFactory(), settings):
                waiting = _wait_for_status(api, headers, run_id, {"WAITING_INPUT", "FAILED", "COMPLETED"})
                assert waiting["status"] == "WAITING_INPUT", waiting
                assert waiting["pending_interaction"]["prompt"]["title"] == "确认城市"

            # Worker 1 is now completely terminated. Check DB budget is 5 (1 call consumed).
            me = api.get("/api/v1/me", headers=headers).json()
            ctx = container.identity_service.worker_context(me["principal_id"], headers["x-tenant-id"])
            assert container.knowledge_service.index.remaining_searches(ctx, run_id) == 5

            # Submit human input and boot a brand-new Worker 2!
            reply = api.post(
                f"/api/v1/runs/{run_id}/human-input",
                headers=headers,
                json={"values": {"confirm": "yes"}},
            )
            assert reply.status_code == 202, reply.text

            with isolated_worker(_RecoveryWorkerFactory(), settings):
                done = _wait_for_status(api, headers, run_id, {"COMPLETED", "FAILED"})
                assert done["status"] == "COMPLETED", done
                assert "480" in done["output_text"]

            # Budget MUST be 4 (2 calls total; never reset on Worker 2)!
            assert container.knowledge_service.index.remaining_searches(ctx, run_id) == 4
            # Side-effect command executed EXACTLY ONCE!
            log_path = container.agent_run_service._workspace_sandbox_root(ctx.tenant_id, branch_id) / "side_effect.log"
            assert log_path.read_text(encoding="utf-8").splitlines() == ["ONCE"]
            # Sources endpoint resolves [K1]!
            sources = api.get(f"/api/v1/knowledge/runs/{run_id}/sources", headers=headers).json()
            assert len(sources) == 1 and "480" in sources[0]["text"]
    finally:
        container.close()
