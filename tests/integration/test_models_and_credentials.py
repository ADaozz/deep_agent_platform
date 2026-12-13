"""Integration tests for V3.0 Section III: Online Model Configs & Credential Management (with real OpenBao + OpenAI-compatible probe)."""

from __future__ import annotations

import json
import threading
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest
from fastapi.testclient import TestClient

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from tests.integration.test_knowledge import login


class _LocalOpenAIServer:
    """Real loopback OpenAI-compatible HTTP server verifying auth header, rotation, and Core build_chat_model."""

    def __init__(self, expected_tokens: set[str]) -> None:
        self.expected_tokens = expected_tokens
        self.seen_tokens: list[str] = []
        self.seen_models: list[str] = []
        server_ref = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                auth = self.headers.get("Authorization", "")
                token = auth.removeprefix("Bearer ").strip()
                server_ref.seen_tokens.append(token)
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                server_ref.seen_models.append(str(body.get("model") or ""))

                if token not in server_ref.expected_tokens:
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"error": {"message": "invalid api key"}}).encode("utf-8"))
                    return

                is_stream = bool(body.get("stream"))
                if is_stream:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    chunk = {
                        "id": "chatcmpl-test",
                        "object": "chat.completion.chunk",
                        "created": 1700000000,
                        "model": body.get("model", "custom-model"),
                        "choices": [{"index": 0, "delta": {"role": "assistant", "content": "ONLINE-MODEL-OK"}, "finish_reason": None}],
                    }
                    done_chunk = {
                        "id": "chatcmpl-test",
                        "object": "chat.completion.chunk",
                        "created": 1700000000,
                        "model": body.get("model", "custom-model"),
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    }
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode("utf-8"))
                    self.wfile.write(f"data: {json.dumps(done_chunk)}\n\n".encode("utf-8"))
                    self.wfile.write(b"data: [DONE]\n\n")
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    resp = {
                        "id": "chatcmpl-test",
                        "object": "chat.completion",
                        "created": 1700000000,
                        "model": body.get("model", "custom-model"),
                        "choices": [
                            {"index": 0, "message": {"role": "assistant", "content": "OK"}, "finish_reason": "stop"}
                        ],
                        "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6},
                    }
                    self.wfile.write(json.dumps(resp).encode("utf-8"))

        self._httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self._httpd.server_port}/v1"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def __enter__(self) -> _LocalOpenAIServer:
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


@pytest.mark.integration
def test_online_model_config_credential_rotation_and_real_chat_run() -> None:
    """Case 1: Create credential in OpenBao, bind online model config, test connectivity, rotate key, run Agent."""
    container = build_container(PlatformSettings(knowledge_model_id=None))
    try:
        with _LocalOpenAIServer({"sk-initial-v1"}) as srv:
            with TestClient(create_app(container)) as client_a, TestClient(create_app(container)) as client_b:
                ws_a = login(client_a)
                login(client_b)

                # 1. Create personal credential in OpenBao; verify REVEAL is strictly denied (USE/REVEAL separation).
                cred_resp = client_a.post(
                    "/api/v1/credentials",
                    json={
                        "name": "个人 OpenAI 兼容密钥",
                        "credential_type": "api_key",
                        "scope": "personal",
                        "secret_payload": {"api_key": "sk-initial-v1"},
                    },
                )
                assert cred_resp.status_code == 201, cred_resp.text
                cred_id = cred_resp.json()["credential_id"]
                assert client_a.get(f"/api/v1/credentials/{cred_id}/reveal").status_code == 403
                # Tenant B cannot even see Tenant A's credential.
                assert all(c["credential_id"] != cred_id for c in client_b.get("/api/v1/credentials").json())

                # 2. Add online OpenAI-compatible model config bound to cred_id.
                cfg_resp = client_a.post(
                    "/api/v1/model-configs",
                    json={
                        "scope": "personal",
                        "model_id": "custom/live-test-v1",
                        "display_name": "自定义测试模型",
                        "provider": "openai_compatible",
                        "model_name": "gpt-custom-live",
                        "api_format": "chat_completions",
                        "base_url": srv.base_url,
                        "credential_id": cred_id,
                        "context_window": 128000,
                        "input_modalities": ["text", "image"],
                        "reasoning_efforts": ["low", "high"],
                        "is_default": True,
                    },
                )
                assert cfg_resp.status_code == 201, cfg_resp.text
                config_id = cfg_resp.json()["config_id"]
                assert cfg_resp.json()["is_default"] is True

                # Appears immediately in /api/v1/models for Tenant A, NOT for Tenant B!
                models_a = client_a.get("/api/v1/models").json()
                assert any(m["model_id"] == "custom/live-test-v1" and m["supports_vision"] for m in models_a)
                models_b = client_b.get("/api/v1/models").json()
                assert all(m["model_id"] != "custom/live-test-v1" for m in models_b)

                # 3. Connectivity test hits real loopback endpoint with OpenBao secret!
                test_ok = client_a.post(f"/api/v1/model-configs/{config_id}/test")
                assert test_ok.status_code == 200
                assert test_ok.json()["ok"] is True, test_ok.json()
                assert "sk-initial-v1" in srv.seen_tokens

                # 4. Rotate credential to sk-rotated-v2 -> server rejects v1, accepts v2 -> real Agent turn succeeds!
                srv.expected_tokens.clear()
                srv.expected_tokens.add("sk-rotated-v2")
                rot = client_a.post(
                    f"/api/v1/credentials/{cred_id}/rotate",
                    json={"secret_payload": {"api_key": "sk-rotated-v2"}},
                )
                assert rot.status_code == 200, rot.text
                assert rot.json()["version"] == 2

                # Start a real conversation & run using the online-configured model (no env var!).
                conv = client_a.post(
                    "/api/v1/conversations",
                    json={"workspace_id": ws_a, "title": "在线模型验证", "model_id": "custom/live-test-v1", "permission_mode": "allow"},
                ).json()
                run_resp = client_a.post(
                    f"/api/v1/branches/{conv['default_branch_id']}/runs",
                    json={"prompt": "请回复测试确认", "attachment_ids": []},
                )
                assert run_resp.status_code == 202
                run_id = run_resp.json()["run_id"]
                me_a = client_a.get("/api/v1/me").json()
                ctx_a = container.identity_service.worker_context(me_a["principal_id"], client_a.headers["X-Tenant-Id"])
                run_rec = container.agent_run_service.get_run(ctx_a, run_id)
                container.agent_run_service.execute_turn(
                    ctx_a,
                    {"run": run_id, "revision": run_rec.updated_at.isoformat(), "command": ""},
                    lambda _r: nullcontext(),
                )
                final = client_a.get(f"/api/v1/runs/{run_id}").json()
                assert final["status"] == "COMPLETED", final
                assert "ONLINE-MODEL-OK" in final["output_text"]
                assert srv.seen_tokens[-1] == "sk-rotated-v2"

                # 5. Project-scoped default model overrides personal default inside that project.
                proj = client_a.post(
                    "/api/v1/projects",
                    json={"workspace_id": ws_a, "name": "模型默认项目"},
                ).json()
                proj_cfg = client_a.post(
                    "/api/v1/model-configs",
                    json={
                        "scope": "project",
                        "project_id": proj["project_id"],
                        "model_id": "project/default-m",
                        "display_name": "项目专属模型",
                        "provider": "openai_compatible",
                        "model_name": "gpt-proj-default",
                        "api_format": "chat_completions",
                        "base_url": srv.base_url,
                        "credential_id": cred_id,
                        "is_default": True,
                    },
                )
                assert proj_cfg.status_code == 201, proj_cfg.text
                built = container.model_catalog_service.build_model("default", ctx=ctx_a, project_id=proj["project_id"])
                assert built.settings is not None
                assert built.settings.llm_default == "project/default-m"

                # 6. Revoking credential immediately breaks runtime use (fail closed).
                assert client_a.post(f"/api/v1/credentials/{cred_id}/revoke").status_code == 200
                test_fail = client_a.post(f"/api/v1/model-configs/{config_id}/test")
                assert test_fail.json()["ok"] is False
    finally:
        container.close()
