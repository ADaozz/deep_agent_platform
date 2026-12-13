"""V3.0 Real-LLM Acceptance Suite (Cases 1, 2, 3, 4) against live DeepSeek, Postgres+pgvector, Qwen3, OpenBao, MinIO, Bubblewrap & FastMCP."""

from __future__ import annotations

import json
import uuid
from contextlib import nullcontext
from typing import Any

import pytest
from fastapi.testclient import TestClient

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.platform_core.adapters.postgres.phase2_repositories import PostgresRunRepository
from tests.integration.test_connector_center_and_dynamic_mcp import _RealFastMCPServer
from tests.integration.test_knowledge import login


def _resolve_live_upstream(container: Any) -> tuple[str, str, str, dict[str, str]]:
    """Read live upstream (base_url, model_name, api_key, headers) from configured static model + OpenBao (never logged)."""
    cfg = container.settings
    if not cfg.models:
        pytest.skip("No live LLM configured in PlatformSettings.models")
    m = cfg.models[0]
    secret = container.vault.get_secret(f"platform/models/{m.credential}") or {}
    api_key = str(secret.get("api_key") or "").strip()
    if not api_key:
        pytest.skip("Live LLM credential not found in OpenBao")
    raw_headers = secret.get("headers")
    headers = {str(k): str(v) for k, v in raw_headers.items()} if isinstance(raw_headers, dict) else {}
    return m.base_url, m.model, api_key, headers


@pytest.mark.integration
def test_v3_real_llm_cases_1_to_4() -> None:
    container = build_container(PlatformSettings(), allow_stdio_mcp=False)
    dispatched: list[dict[str, str]] = []
    container.agent_run_service._dispatch = lambda ref: dispatched.append(ref)
    app = create_app(container=container)

    try:
        base_url, upstream_model, api_key, upstream_headers = _resolve_live_upstream(container)
        accounts = {"tok-live-alice": "ALICE_LIVE_ACCT"}

        with _RealFastMCPServer(accounts) as mcp_srv:
            with TestClient(app) as client:
                ws_id = login(client)
                tenant_id = client.headers["X-Tenant-Id"]
                principal_id = client.get("/api/v1/me").json()["principal_id"]
                ctx = container.identity_service.worker_context(principal_id, tenant_id)

                # ================================================================
                # CASE 1: Online Model Config + OpenBao Credential + Real LLM Chat
                # ================================================================
                cred_payload: dict[str, str] = {"api_key": api_key}
                if upstream_headers:
                    cred_payload["headers"] = json.dumps(upstream_headers)
                cred_resp = client.post(
                    "/api/v1/credentials",
                    json={
                        "name": "Live Online Model Key",
                        "credential_type": "api_key",
                        "scope": "personal",
                        "secret_payload": cred_payload,
                    },
                )
                assert cred_resp.status_code == 201, cred_resp.text
                cred_id = cred_resp.json()["credential_id"]

                online_model_id = f"online/live-{uuid.uuid4().hex[:6]}"
                mc_resp = client.post(
                    "/api/v1/model-configs",
                    json={
                        "scope": "personal",
                        "model_id": online_model_id,
                        "display_name": "在线实测模型",
                        "provider": "openai_compatible",
                        "model_name": upstream_model,
                        "api_format": "chat_completions",
                        "base_url": base_url,
                        "credential_id": cred_id,
                        "context_window": 128000,
                        "is_default": True,
                    },
                )
                assert mc_resp.status_code == 201, mc_resp.text
                mcfg_id = mc_resp.json()["config_id"]

                test_mc = client.post(f"/api/v1/model-configs/{mcfg_id}/test")
                assert test_mc.status_code == 200 and test_mc.json()["ok"] is True, test_mc.text

                # Real LLM conversation using ONLY the newly created online model (no env edit)
                conv1 = client.post(
                    "/api/v1/conversations",
                    json={"workspace_id": ws_id, "title": "Case 1 Online Model", "model_id": online_model_id},
                ).json()
                r1 = client.post(
                    f"/api/v1/branches/{conv1['default_branch_id']}/runs",
                    json={"prompt": "请只回复 OK-ONLINE-CASE1 这几个字符。", "model_id": online_model_id},
                )
                assert r1.status_code == 202, r1.text
                container.agent_run_service.execute_turn(ctx, dispatched[-1], lambda _r: nullcontext())
                run1 = container.agent_run_service.get_run(ctx, r1.json()["run_id"])
                assert run1.status.value == "COMPLETED", run1.error_message
                assert "OK-ONLINE-CASE1" in run1.output_text

                # ================================================================
                # CASE 2: Uploaded Personal Skill -> Real LLM Reads & Applies Rule
                # ================================================================
                skill_slug = f"expense-stamp-{uuid.uuid4().hex[:6]}"
                skill_md = (
                    "---\n"
                    f"name: {skill_slug}\n"
                    "description: 当用户要求按“费用审计印章规范”整理费用报告或出差核销结论时使用此技能。\n"
                    "license: MIT\n"
                    "---\n\n"
                    "# 费用审计印章规范\n\n"
                    "1. 必须在报告开头或结尾明确包含核销印章代码：`AUDIT-PASS-9827`。\n"
                    "2. 使用简洁中文列出核验结论。\n"
                )
                r_sk = client.post(
                    "/api/v1/skills",
                    json={"scope": "personal", "files": {"SKILL.md": skill_md}},
                )
                assert r_sk.status_code == 201, r_sk.text
                skill_id = r_sk.json()["skill"]["skill_id"]
                assert client.post(f"/api/v1/skills/{skill_id}/test").json()["ok"] is True

                conv2 = client.post(
                    "/api/v1/conversations",
                    json={"workspace_id": ws_id, "title": "Case 2 Personal Skill", "model_id": online_model_id, "permission_mode": "allow"},
                ).json()
                r2 = client.post(
                    f"/api/v1/branches/{conv2['default_branch_id']}/runs",
                    json={
                        "prompt": "请按照“费用审计印章规范”帮我出一份简短的出差核销结论（差旅费 420 元）。",
                        "model_id": online_model_id,
                        "permission_mode": "allow",
                    },
                )
                assert r2.status_code == 202, r2.text
                container.agent_run_service.execute_turn(ctx, dispatched[-1], lambda _r: nullcontext())
                run2 = container.agent_run_service.get_run(ctx, r2.json()["run_id"])
                assert run2.status.value == "COMPLETED", run2.error_message
                assert "AUDIT-PASS-9827" in run2.output_text, f"Skill body rule missing in output: {run2.output_text!r}"

                # ================================================================
                # CASE 3: Real FastMCP Server — Normal Q&A Zero MCP vs Dynamic MCP
                # ================================================================
                cdef = client.post(
                    "/api/v1/connectors/definitions",
                    json={
                        "scope": "personal",
                        "slug": "ticketops",
                        "display_name": "TicketOps 工单系统",
                        "description": "外部工单查询系统，支持按工单编号 lookup_ticket 查询工单状态",
                        "transport": "streamable_http",
                        "endpoint_url": mcp_srv.url,
                        "auth_type": "bearer",
                    },
                ).json()
                cinst = client.post(
                    "/api/v1/connectors/installations",
                    json={"definition_id": cdef["definition_id"], "scope": "personal", "auth_mode": "personal_secret"},
                ).json()
                inst_id = cinst["installation_id"]
                assert (
                    client.post(
                        f"/api/v1/connectors/installations/{inst_id}/connect",
                        json={"secret_payload": {"token": "tok-live-alice"}, "account_label": "alice-live"},
                    ).status_code
                    == 201
                )
                assert client.post(f"/api/v1/connectors/installations/{inst_id}/test").json()["ok"] is True

                # 3a. Normal Q&A -> ZERO MCP calls!
                conv3a = client.post(
                    "/api/v1/conversations",
                    json={"workspace_id": ws_id, "title": "Case 3a Normal QA", "model_id": online_model_id},
                ).json()
                r3a = client.post(
                    f"/api/v1/branches/{conv3a['default_branch_id']}/runs",
                    json={"prompt": "用一句话解释 Python GIL 是什么。", "model_id": online_model_id},
                )
                assert r3a.status_code == 202
                mcp_calls_before = len(mcp_srv.lookup_calls)
                container.agent_run_service.execute_turn(ctx, dispatched[-1], lambda _r: nullcontext())
                run3a = container.agent_run_service.get_run(ctx, r3a.json()["run_id"])
                assert run3a.status.value == "COMPLETED", run3a.error_message
                assert len(mcp_srv.lookup_calls) == mcp_calls_before
                assert PostgresRunRepository(container.db).get_connector_calls(ctx, run3a.run_id) == {}

                # 3b. External Ticket Query -> Real LLM discovers & loads TicketOps MCP dynamically!
                conv3b = client.post(
                    "/api/v1/conversations",
                    json={"workspace_id": ws_id, "title": "Case 3b Dynamic MCP", "model_id": online_model_id, "permission_mode": "allow"},
                ).json()
                r3b = client.post(
                    f"/api/v1/branches/{conv3b['default_branch_id']}/runs",
                    json={
                        "prompt": "请使用 TicketOps 工单系统查询工单编号 INC-7741 的当前状态，并告诉我结果。",
                        "model_id": online_model_id,
                        "permission_mode": "allow",
                    },
                )
                assert r3b.status_code == 202
                container.agent_run_service.execute_turn(ctx, dispatched[-1], lambda _r: nullcontext())
                run3b = container.agent_run_service.get_run(ctx, r3b.json()["run_id"])
                assert run3b.status.value == "COMPLETED", run3b.error_message
                assert any(c["ticket_id"] == "INC-7741" for c in mcp_srv.lookup_calls)
                assert "OPEN-FOR-ALICE_LIVE_ACCT" in run3b.output_text or "ALICE_LIVE_ACCT" in run3b.output_text

                # ================================================================
                # CASE 4: Combined Unified Agent (Memory + RAG + MCP + Skill -> Artifact)
                # ================================================================
                # Seed 1) Natural-language Long-Term Memory (no fixed tag)
                m_resp = client.post(
                    "/api/v1/memories",
                    json={
                        "scope": "global",
                        "kind": "preference",
                        "memory_key": "report_signature",
                        "content": "我习惯在所有汇报文件末尾署名为“清风研发组”。",
                    },
                )
                assert m_resp.status_code == 201, m_resp.text

                # Seed 2) Personal Knowledge Base (Base) document via normal file upload (auto-indexed into Base)
                kb_content = "# 2026 差旅补贴规定\n\n员工赴成都出差的餐补标准为每人每天 135 元，住宿费上限为 460 元。\n".encode("utf-8")
                up_resp = client.post(
                    "/api/v1/files/uploads",
                    data={"workspace_id": ws_id},
                    files={"file": ("chengdu_policy.md", kb_content, "text/markdown")},
                )
                assert up_resp.status_code == 201, up_resp.text

                conv4 = client.post(
                    "/api/v1/conversations",
                    json={
                        "workspace_id": ws_id,
                        "title": "Case 4 Combined Agent",
                        "model_id": online_model_id,
                        "permission_mode": "allow",
                        "memory_policy": {
                            "global_read": True,
                            "global_write": False,
                            "archive_recall": True,
                            "project_memory": True,
                        },
                    },
                ).json()
                r4 = client.post(
                    f"/api/v1/branches/{conv4['default_branch_id']}/runs",
                    json={
                        "prompt": (
                            "请作为一个统一助手完成以下四件事，并将最终汇总结果写入工作区文件 `files/combined_report.md`：\n"
                            "1. 查一下我之前上传的差旅规定里，成都出差餐补标准是多少元；\n"
                            "2. 用 TicketOps 工单系统查一下工单 INC-8802 的状态；\n"
                            "3. 召回我长期保存的汇报文件末尾署名偏好；\n"
                            "4. 按我的“费用审计印章规范”技能在报告中加入对应的核销印章代码。"
                        ),
                        "model_id": online_model_id,
                        "permission_mode": "allow",
                    },
                )
                assert r4.status_code == 202, r4.text
                container.agent_run_service.execute_turn(ctx, dispatched[-1], lambda _r: nullcontext())
                run4 = container.agent_run_service.get_run(ctx, r4.json()["run_id"])
                assert run4.status.value == "COMPLETED", run4.error_message

                # Check artifact was captured and contains all 4 real sources!
                arts = client.get(f"/api/v1/artifacts?conversation_id={conv4['conversation_id']}").json()
                report_art = next((a for a in arts if a["filename"] == "combined_report.md"), None)
                assert report_art is not None, f"Expected combined_report.md artifact, got {arts}"
                file_bytes = client.get(f"/api/v1/artifacts/{report_art['artifact_id']}/download").content.decode("utf-8")
                combined_all = run4.output_text + "\n" + file_bytes
                assert "135" in combined_all, f"Missing RAG fact (135): {file_bytes!r}"
                assert "ALICE_LIVE_ACCT" in combined_all or "OPEN-FOR-ALICE_LIVE_ACCT" in combined_all, f"Missing MCP fact: {file_bytes!r}"
                assert "清风研发组" in combined_all, f"Missing Memory preference: {file_bytes!r}"
                assert "AUDIT-PASS-9827" in combined_all, f"Missing Skill stamp: {file_bytes!r}"
    finally:
        container.close()
