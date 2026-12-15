"""Real authorization, versioned sources and run budget; no external inference required."""

import pytest
from fastapi.testclient import TestClient

from apps.api.main import create_app
from tests.integration.test_knowledge import login


@pytest.mark.integration
def test_run_pins_scope_and_limits_evidence():
    app = create_app()
    with TestClient(app) as client:
        ws = login(client)
        c = app.state.container
        ctx = c.identity_service.worker_context(
            client.get("/api/v1/me").json()["principal_id"], client.headers["X-Tenant-Id"]
        )
        space = client.post("/api/v1/knowledge/spaces", json={"name": "事务"}).json()["space_id"]
        url = f"/api/v1/knowledge/spaces/{space}"
        fid = client.post(
            url + "/uploads",
            data={"workspace_id": ws},
            files={"file": ("doc.txt", "甲方资料\n编号 CT-88\n单价 810 元".encode())},
        ).json()["file_id"]
        client.post(
            "/api/v1/files/uploads", data={"workspace_id": ws}, files={"file": ("private.txt", b"CT-88 private")}
        )
        import uuid

        from packages.contracts.runtime import PlatformRunStatus
        from packages.platform_core.application.agent_knowledge import knowledge_tool
        from packages.platform_core.domain.conversations import RunRecord

        conv = client.post("/api/v1/conversations", json={"workspace_id": ws}).json()
        service = c.agent_run_service
        branch = service._conversations.get_branch(ctx, conv["default_branch_id"])
        run = service._runs.create_run(
            ctx,
            RunRecord(
                run_id=uuid.uuid4().hex,
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                conversation_id=branch.conversation_id,
                branch_id=branch.branch_id,
                runtime_thread_id=branch.runtime_thread_id,
                status=PlatformRunStatus.RUNNING,
                knowledge_space_id=space,
            ),
        )
        assert service.get_run(ctx, run.run_id).knowledge_space_id == space
        tool = knowledge_tool(c.knowledge_service, ctx, run, c.identity_service.worker_context)
        result = tool.invoke({"query": "CT-88", "exact": True})
        assert len(result["evidence"]) == 1
        assert result["evidence"][0]["key"] == "K1"
        assert "810" in str(tool.invoke({"around": "K1"}))
        assert len(c.knowledge_service.index.sources(ctx, run.run_id)) == 3
        for allowed in ((), ("base",), ("other",)):
            assert c.knowledge_service.index.sources(ctx, run.run_id, allowed_spaces=allowed) == []
        for _ in range(4):
            tool.invoke({"query": "CT-88", "exact": True})
        rebuilt = knowledge_tool(c.knowledge_service, ctx, run, c.identity_service.worker_context)
        assert rebuilt.invoke({"query": "CT-88", "exact": True})["remaining"] == 0
        assert client.delete(url + "/files/" + fid).status_code == 204
        assert c.knowledge_service.index.sources(ctx, run.run_id) == []


@pytest.mark.integration
def test_long_markdown_keeps_final_section_and_ingestion_status():
    with TestClient(create_app()) as client:
        ws = login(client)
        space = client.post("/api/v1/knowledge/spaces", json={"name": "长档案"}).json()["space_id"]
        url = f"/api/v1/knowledge/spaces/{space}"
        payload = (("示例段落" * 185 + "\n") * 5000 + "## 附录\nEND-421 文末证据").encode()
        assert len(payload) > 10 * 1024**2
        uploaded = client.post(url + "/uploads", data={"workspace_id": ws}, files={"file": ("long.md", payload)})
        assert uploaded.status_code == 201
        doc = client.get(url + "/files").json()[0]
        assert doc["state"] == "ready" and doc["chunks"] == 5002
        c = client.app.state.container
        ctx = c.identity_service.worker_context(
            client.get("/api/v1/me").json()["principal_id"], client.headers["X-Tenant-Id"]
        )
        hits = c.knowledge_service.index.passages(ctx, space, exact="END-421")
        assert hits[0]["location"] == "附录 · 行 5002"
        assert (
            c.knowledge_service.index.unembedded_candidates(ctx, space, ["end-421"])[0]["source_id"]
            == hits[0]["source_id"]
        )
