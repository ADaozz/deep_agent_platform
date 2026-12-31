"""Phase 2 — secure structured human input integration test.

Exercises the real FastAPI endpoint, Core request_human_input interrupt,
SecretStore submission, and the PostgreSQL/audit no-plaintext invariant.
"""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Iterator, Sequence
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import BaseTool
from sqlalchemy import text

from apps.api.composition import PlatformContainer, build_container
from apps.api.main import create_app
from packages.contracts.runtime import RuntimeModel
from packages.platform_core.domain.conversations import ModelOption
from packages.platform_core.domain.tenancy import TenantContext

SECRET_VALUE = "super-secret-value-phase2"


class HumanInputChatModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "human-input-contract-model"

    def bind_tools(
        self, tools: Sequence[dict[str, Any] | type | BaseTool], **kwargs: Any
    ) -> HumanInputChatModel:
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
        if os.environ.get("DAP_TEST_SLOW_TURN"):
            time.sleep(5)
        if any(message.type == "tool" for message in messages):
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="human-input-complete"))])
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "id": "call_human_1",
                                "name": "request_human_input",
                                "args": {
                                    "reason": "需要服务凭据才能继续",
                                    "question": "请输入服务名称与访问令牌",
                                    "interaction_type": "confirmation",
                                    "title": "配置服务",
                                    "fields": [
                                        {"id": "name", "type": "text", "label": "服务名称", "required": True},
                                        {
                                            "id": "token",
                                            "type": "secret",
                                            "label": "访问令牌",
                                            "required": True,
                                            "secret_name": "SERVICE_TOKEN",
                                            "secret_scope": "sandbox",
                                        },
                                    ],
                                },
                            }
                        ],
                    )
                )
            ]
        )


class HumanInputModelFactory:
    def list_models(self, ctx: TenantContext, project_id: str | None = None) -> list[ModelOption]:
        return [ModelOption(model_id="default", label="Human Input Contract", provider="local")]

    def build_model(
        self,
        model_id: str,
        *,
        ctx: TenantContext,
        project_id: str | None = None,
        session_id: str | None = None,
        reasoning_effort: str | None = None,
    ) -> RuntimeModel:
        del model_id, session_id, reasoning_effort
        return RuntimeModel(HumanInputChatModel())


@pytest.fixture(scope="module")
def human_env() -> Iterator[tuple[PlatformContainer, TestClient]]:
    from tests.integration.worker_process import isolated_worker

    with isolated_worker(HumanInputModelFactory()) as settings:
        container = build_container(settings, model_factory=HumanInputModelFactory())
        client = TestClient(create_app(container=container))
        yield container, client
        client.close()
        container.close()


def _wait_for_status(
    client: TestClient, headers: dict[str, str], run_id: str, targets: set[str], *, timeout: float = 30,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        last = client.get(f"/api/v1/runs/{run_id}", headers=headers).json()
        if last["status"] in targets:
            return last
        time.sleep(0.25)
    raise AssertionError(f"Run {run_id} did not reach {targets}; last={last}")


@pytest.mark.integration
def test_secure_human_input_keeps_secrets_out_of_persistence(
    human_env: tuple[PlatformContainer, TestClient],
) -> None:
    container, client = human_env
    tag = uuid.uuid4().hex[:8]
    token = client.post(
        "/api/v1/auth/dev-token",
        json={"email": f"human.{tag}@example.com", "display_name": "Human Input"},
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    tenant = client.post(
        "/api/v1/tenants",
        headers=headers,
        json={"name": f"Human {tag}", "slug": f"human-{tag}"},
    ).json()
    headers["X-Tenant-Id"] = tenant["tenant_id"]

    conversation = client.post(
        "/api/v1/conversations",
        headers=headers,
        json={"workspace_id": tenant["personal_workspace_id"], "permission_mode": "allow"},
    ).json()
    run = client.post(
        f"/api/v1/branches/{conversation['default_branch_id']}/runs",
        headers=headers,
        json={"prompt": "需要凭据", "permission_mode": "allow"},
    ).json()
    run_id = run["run_id"]

    waiting = _wait_for_status(client, headers, run_id, {"WAITING_INPUT", "FAILED"})
    assert waiting["status"] == "WAITING_INPUT", waiting
    prompt = waiting["pending_interaction"]["prompt"]
    assert prompt["title"] == "配置服务"
    assert [field["type"] for field in prompt["fields"]] == ["text", "secret"]

    for route, body in (
        ("commands", {"command_type": "submit_human_input", "idempotency_key": "wrong-channel",
                      "payload": {"values": {"token": SECRET_VALUE}}}),
        ("commands", {"command_type": "cancel", "idempotency_key": "wrong-payload",
                      "payload": {"secrets": {"token": SECRET_VALUE}}}),
        ("human-input", {"values": {"token": SECRET_VALUE}}),
        ("human-input", {"secrets": {"name": SECRET_VALUE}}),
        ("human-input", {"secrets": {"unknown": SECRET_VALUE}}),
    ):
        invalid = client.post(f"/api/v1/runs/{run_id}/{route}", headers=headers, json=body)
        assert invalid.status_code == 422
        assert SECRET_VALUE not in invalid.text

    submitted = client.post(
        f"/api/v1/runs/{run_id}/human-input",
        headers=headers,
        json={"values": {"name": "alpha"}, "secrets": {"token": SECRET_VALUE}},
    )
    assert submitted.status_code == 202
    assert SECRET_VALUE not in submitted.text

    completed = _wait_for_status(client, headers, run_id, {"COMPLETED", "FAILED"})
    assert completed["status"] == "COMPLETED", completed
    assert completed["output_text"] == "human-input-complete"

    # Business tables live in the RLS-scoped application database, independently of checkpoints.
    principal_id = client.get("/api/v1/me", headers=headers).json()["principal_id"]
    with container.db.raw_scoped_transaction(tenant_id=tenant["tenant_id"], principal_id=principal_id) as conn:
        assert conn.scalar(text("SELECT COUNT(*) FROM runtime.runs WHERE run_id = :run"), {"run": run_id}) == 1
        for table, column in (
            ("runtime.run_commands", "payload::text"),
            ("runtime.runs", "coalesce(prompt_text, '') || coalesce(output_text, '')"),
            ("runtime.run_events", "payload::text"),
            ("audit.audit_events", "coalesce(metadata::text, '')"),
        ):
            count = conn.scalar(text(f"SELECT COUNT(*) FROM {table} WHERE {column} LIKE :secret"),
                                {"secret": f"%{SECRET_VALUE}%"})
            assert count == 0, f"secret leaked into {table}"

    audit = client.get("/api/v1/audit/events", headers=headers).json()
    assert any(event["action"] == "run.human_input" for event in audit)
    assert all(SECRET_VALUE not in str(event) for event in audit)
