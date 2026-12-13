"""Integration tests for Sprint F1: Unified L3 Attention API, Dismissal, Isolation & Zero-Name Auto-Titled Branch Fork."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.contracts.runtime import PlatformRunStatus
from packages.platform_core.adapters.postgres.phase2_repositories import PostgresRunRepository
from tests.integration.test_knowledge import login


@pytest.mark.integration
def test_attention_queue_aggregation_dismiss_isolation_and_auto_named_fork() -> None:
    container = build_container(PlatformSettings(knowledge_model_id=None))
    container.agent_run_service._dispatch = lambda _ref: None
    app = create_app(container=container)

    try:
        with TestClient(app) as client_a, TestClient(app) as client_b:
            ws_a = login(client_a)
            tenant_a = client_a.headers["X-Tenant-Id"]
            user_a = client_a.get("/api/v1/me").json()["principal_id"]
            ctx_a = container.identity_service.worker_context(user_a, tenant_a)

            login(client_b)

            # 1. Clean workspace -> zero attention items
            assert client_a.get("/api/v1/attention").json() == []

            # Add an online model config so runs can be created cleanly
            model_id = f"test/f1-{uuid.uuid4().hex[:6]}"
            assert (
                client_a.post(
                    "/api/v1/model-configs",
                    json={
                        "scope": "personal",
                        "model_id": model_id,
                        "display_name": "F1 Test Model",
                        "model_name": "f1-model",
                        "base_url": "http://127.0.0.1:1/v1",
                        "is_default": True,
                    },
                ).status_code
                == 201
            )

            conv = client_a.post(
                "/api/v1/conversations",
                json={"workspace_id": ws_a, "title": "F1 审批测试对话", "model_id": model_id},
            ).json()
            branch_id = conv["default_branch_id"]
            run_resp = client_a.post(
                f"/api/v1/branches/{branch_id}/runs",
                json={"prompt": "请帮我创建一张生产工单", "model_id": model_id},
            )
            assert run_resp.status_code == 202, run_resp.text
            run_id = run_resp.json()["run_id"]

            # QUEUED run MUST NOT appear in L3 attention!
            assert client_a.get("/api/v1/attention").json() == []

            # Move run to WAITING_APPROVAL -> MUST appear in User A's attention, NEVER in User B's!
            run_repo = PostgresRunRepository(container.db)
            run_repo.update_run_state(
                ctx_a,
                run_id,
                status=PlatformRunStatus.WAITING_APPROVAL,
                pending_interaction={
                    "kind": "approval",
                    "pending_tool_calls": [
                        {
                            "tool_call_id": "tc_1",
                            "name": "mcp__ticketops__create_ticket",
                            "description": "调用外部连接器 ticketops",
                            "risk_level": "high",
                        }
                    ],
                },
            )
            att_a = client_a.get("/api/v1/attention").json()
            assert len(att_a) == 1
            assert att_a[0]["kind"] == "approval"
            assert "ticketops" in att_a[0]["summary"]
            assert att_a[0]["conversation_id"] == conv["conversation_id"]
            assert att_a[0]["branch_id"] == branch_id
            assert att_a[0]["dismissible"] is False
            assert client_b.get("/api/v1/attention").json() == []

            # Mark run COMPLETED -> disappears automatically from attention (zero noise!)
            run_repo.update_run_state(ctx_a, run_id, status=PlatformRunStatus.COMPLETED, output_text="完成", completed=True)
            assert client_a.get("/api/v1/attention").json() == []

            # 2. Zero-name instant branch fork -> created as "新分支", auto-titled on first prompt!
            msgs = client_a.get(f"/api/v1/branches/{branch_id}/messages").json()
            user_node_id = msgs[0]["node_id"]
            fork_res = client_a.post(
                f"/api/v1/branches/{branch_id}/forks",
                json={"node_id": user_node_id, "name": ""},
            )
            assert fork_res.status_code == 201, fork_res.text
            fork_branch_id = fork_res.json()["branch_id"]
            assert fork_res.json()["name"] == "新分支"

            # First prompt on the forked branch auto-titles it cleanly
            fork_run = client_a.post(
                f"/api/v1/branches/{fork_branch_id}/runs",
                json={"prompt": "换个更稳妥的灰度发布方案", "model_id": model_id},
            )
            assert fork_run.status_code == 202, fork_run.text
            fork_run_id = fork_run.json()["run_id"]
            conv_detail = client_a.get(f"/api/v1/conversations/{conv['conversation_id']}").json()
            fork_meta = next(b for b in conv_detail["branches"] if b["branch_id"] == fork_branch_id)
            assert fork_meta["name"] == "换个更稳妥的灰度发布方案"

            # 3. Failed run appears as dismissible -> dismiss removes it cleanly
            run_repo.update_run_state(
                ctx_a,
                fork_run_id,
                status=PlatformRunStatus.FAILED,
                error_message="任务未完成",
                completed=True,
            )
            att_fail = client_a.get("/api/v1/attention").json()
            assert len(att_fail) == 1
            assert att_fail[0]["kind"] == "run_failed"
            assert att_fail[0]["dismissible"] is True
            assert att_fail[0]["branch_name"] == "换个更稳妥的灰度发布方案"

            item_id = att_fail[0]["item_id"]
            assert client_a.post(f"/api/v1/attention/{item_id}/dismiss").status_code == 204
            assert client_a.get("/api/v1/attention").json() == []
    finally:
        container.close()
