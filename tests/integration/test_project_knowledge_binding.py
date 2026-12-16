"""Integration tests for P0-1 project knowledge space binding (0017 + RLS + Dynamic Agent scope)."""

from __future__ import annotations

from contextlib import nullcontext
from io import BytesIO

import openpyxl
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from tests.integration.test_dynamic_agent_runtime import _TurnScriptFactory
from tests.integration.test_knowledge import login


@pytest.mark.integration
def test_project_knowledge_binding_crud_rls_and_dynamic_scope(monkeypatch) -> None:
    """Project-bound spaces join default Dynamic Agent scope without leaking unbound spaces or other tenants."""
    script = [
        AIMessage(
            content="",
            tool_calls=[{"id": "tc_disc", "name": "discover_tools", "args": {"query": "检索项目规范与个人文件"}}],
        ),
        AIMessage(
            content="",
            tool_calls=[{"id": "tc_search", "name": "search_knowledge", "args": {"query": "ALPHA-PROJ-42", "exact": True}}],
        ),
        AIMessage(
            content="",
            tool_calls=[{"id": "tc_unbound", "name": "search_knowledge", "args": {"query": "SECRET-UNBOUND-99", "exact": True}}],
        ),
        AIMessage(content="已核对项目绑定规范 ALPHA-PROJ-42 [K1]。"),
    ]
    factory = _TurnScriptFactory(script)
    container = build_container(PlatformSettings(knowledge_model_id=None), model_factory=factory)
    try:
        with TestClient(create_app(container)) as client_a, TestClient(create_app(container)) as client_b:
            ws_a = login(client_a)
            login(client_b)

            # Create project in Tenant A.
            proj_resp = client_a.post(
                "/api/v1/projects",
                json={"workspace_id": ws_a, "name": "核心平台项目", "description": "P0-1 test"},
            )
            assert proj_resp.status_code == 201, proj_resp.text
            project_id = proj_resp.json()["project_id"]

            # Create two independent spaces: one bound to project, one unbound.
            bound_space = client_a.post("/api/v1/knowledge/spaces", json={"name": "项目规范库"}).json()["space_id"]
            unbound_space = client_a.post("/api/v1/knowledge/spaces", json={"name": "独立私人库"}).json()["space_id"]

            assert client_a.post(
                f"/api/v1/knowledge/spaces/{bound_space}/uploads",
                data={"workspace_id": ws_a},
                files={"file": ("proj_spec.txt", "核心规范编号 ALPHA-PROJ-42：所有接口必须启用 RLS。".encode())},
            ).status_code == 201
            assert client_a.post(
                f"/api/v1/knowledge/spaces/{unbound_space}/uploads",
                data={"workspace_id": ws_a},
                files={"file": ("private_only.txt", "绝密独立库编号 SECRET-UNBOUND-99：禁止默认扫描。".encode())},
            ).status_code == 201

            # Bind ONLY bound_space to project_id.
            assert client_a.put(f"/api/v1/knowledge/projects/{project_id}/spaces/{bound_space}").status_code == 204
            listed = client_a.get(f"/api/v1/knowledge/projects/{project_id}/spaces")
            assert listed.status_code == 200
            assert [item["space_id"] for item in listed.json()] == [bound_space]

            # Cross-tenant user B cannot read or bind Tenant A's project.
            assert client_b.get(f"/api/v1/knowledge/projects/{project_id}/spaces").status_code in {403, 404}
            assert client_b.put(f"/api/v1/knowledge/projects/{project_id}/spaces/{bound_space}").status_code in {403, 404}

            # Create a project-scoped conversation WITHOUT explicit knowledge_space_id.
            conv = client_a.post(
                "/api/v1/conversations",
                json={"workspace_id": ws_a, "project_id": project_id, "title": "项目规范咨询", "model_id": "scripted", "permission_mode": "allow"},
            ).json()
            branch_id = conv["default_branch_id"]

            # Capture the production dispatch contract and deliver exactly that
            # reference once; a simultaneous Temporal worker would race this test.
            dispatched = []
            monkeypatch.setattr(container.agent_run_service, "_dispatch", dispatched.append)
            run_resp = client_a.post(
                f"/api/v1/branches/{branch_id}/runs",
                json={"prompt": "查一下项目规范 ALPHA-PROJ-42", "attachment_ids": []},
            )
            assert run_resp.status_code == 202, run_resp.text
            run_id = run_resp.json()["run_id"]

            me = client_a.get("/api/v1/me").json()
            ctx = container.identity_service.worker_context(me["principal_id"], client_a.headers["X-Tenant-Id"])
            run_rec = container.agent_run_service.get_run(ctx, run_id)
            assert run_rec.knowledge_space_id is None

            ref, = dispatched
            assert ref == {
                "tenant": ctx.tenant_id, "principal": ctx.principal_id, "run": run_id,
                "revision": run_rec.updated_at.isoformat(), "command": "",
            }
            container.agent_run_service.execute_turn(ctx, ref, lambda _runner: nullcontext())
            final = client_a.get(f"/api/v1/runs/{run_id}").json()
            assert final["status"] == "COMPLETED", final

            # Inspect recorded sources: bound_space doc matched, unbound_space doc NOT matched!
            sources = client_a.get(f"/api/v1/knowledge/runs/{run_id}/sources").json()
            filenames = {src["filename"] for src in sources}
            assert "proj_spec.txt" in filenames
            assert "private_only.txt" not in filenames

            # Verify right-side citation preview chunks endpoint honors RLS and returns passages.
            cited_file_id = next(src["file_id"] for src in sources if src["filename"] == "proj_spec.txt")
            chunks_resp = client_a.get(f"/api/v1/files/{cited_file_id}/chunks")
            assert chunks_resp.status_code == 200
            chunks_payload = chunks_resp.json()
            assert chunks_payload["filename"] == "proj_spec.txt"
            assert any("ALPHA-PROJ-42" in c["text"] for c in chunks_payload["chunks"])
            assert client_b.get(f"/api/v1/files/{cited_file_id}/chunks").status_code in {403, 404}

            # Verify GET /runs/{run_id}/trace returns clean chronological trace without MessageDeltas.
            trace_resp = client_a.get(f"/api/v1/runs/{run_id}/trace")
            assert trace_resp.status_code == 200
            trace_items = trace_resp.json()["items"]
            searches = [item for item in trace_items if item["kind"] == "search" and item["search_kind"] == "file"]
            assert any("依据" in item["summary"] and not item["active"] for item in searches)
            assert {ref["file_id"] for item in searches for ref in item["source_refs"]} == {cited_file_id}

            # Verify spreadsheet preview endpoint returns sheet rows and enforces RLS.
            wb = openpyxl.Workbook()
            ws = wb.active
            assert ws is not None
            ws.title = "住宿标准"
            ws.append(["城市", "上限"])
            ws.append(["杭州", 480])
            buf = BytesIO()
            wb.save(buf)
            xlsx_upload = client_a.post(
                "/api/v1/files/uploads",
                data={"workspace_id": ws_a},
                files={
                    "file": (
                        "travel_budget.xlsx",
                        buf.getvalue(),
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    )
                },
            )
            assert xlsx_upload.status_code == 201, xlsx_upload.text
            xlsx_file_id = xlsx_upload.json()["file_id"]
            sheet_resp = client_a.get(f"/api/v1/files/{xlsx_file_id}/spreadsheet")
            assert sheet_resp.status_code == 200, sheet_resp.text
            sheet_payload = sheet_resp.json()
            assert sheet_payload["sheets"][0]["name"] == "住宿标准"
            assert sheet_payload["sheets"][0]["rows"][1] == ["杭州", "480"]
            assert client_b.get(f"/api/v1/files/{xlsx_file_id}/spreadsheet").status_code in {403, 404}
            assert client_b.get(f"/api/v1/files/{xlsx_file_id}/preview").status_code in {403, 404}

            # Unbind bound_space and verify it is immediately removed from project spaces.
            assert client_a.delete(f"/api/v1/knowledge/projects/{project_id}/spaces/{bound_space}").status_code == 204
            assert client_a.get(f"/api/v1/knowledge/projects/{project_id}/spaces").json() == []
    finally:
        container.close()
