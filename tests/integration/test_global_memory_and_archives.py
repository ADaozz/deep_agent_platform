"""Integration tests & 3x/5x compaction recall benchmark for P0-2 Global Memory and Context Archives."""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.contracts.runtime import MemoryPolicy, RuntimeScope
from packages.platform_core.adapters.postgres.archives import PostgresArchiveRepository, PostgresArchiveSink
from packages.platform_core.domain.memory import MemoryKind, MemoryScope
from packages.runtime_adapter import PlatformRunnerFactory
from tests.integration.test_dynamic_agent_runtime import _DynamicScriptedModel, _TurnScriptFactory
from tests.integration.test_knowledge import login


@pytest.mark.integration
def test_memory_lifecycle_dedup_conflict_expiry_revocation_and_rls() -> None:
    """MEM-01/04/06: versioned upsert, dedup, conflict supersede, expiry, file-delete propagation, and RLS."""
    container = build_container(PlatformSettings(knowledge_model_id=None))
    try:
        with TestClient(create_app(container)) as client_a, TestClient(create_app(container)) as client_b:
            ws_a = login(client_a)
            login(client_b)

            # 1. Create -> Dedup -> Conflict update -> Edit
            r1 = client_a.post(
                "/api/v1/memories",
                json={"scope": "global", "kind": "constraint", "memory_key": "C-RLS-01", "content": "默认超时 30 秒"},
            )
            assert r1.status_code == 201, r1.text
            d1 = r1.json()
            assert d1["outcome"] == "created" and d1["version"] == 1

            r_dup = client_a.post(
                "/api/v1/memories",
                json={"scope": "global", "kind": "constraint", "memory_key": "C-RLS-01", "content": "默认超时 30 秒"},
            )
            assert r_dup.status_code == 201
            assert r_dup.json()["outcome"] == "deduplicated"
            assert r_dup.json()["memory_id"] == d1["memory_id"]

            r_upd = client_a.post(
                "/api/v1/memories",
                json={"scope": "global", "kind": "constraint", "memory_key": "C-RLS-01", "content": "默认超时调整为 60 秒"},
            )
            assert r_upd.status_code == 201
            d2 = r_upd.json()
            assert d2["outcome"] == "updated" and d2["version"] == 2
            assert d2["supersedes_memory_id"] == d1["memory_id"]

            # Search must return ONLY v2 (never superseded v1).
            hits = client_a.post("/api/v1/memories/search", json={"query": "C-RLS-01", "exact": True}).json()
            assert len(hits) == 1
            assert hits[0]["version"] == 2 and "60 秒" in hits[0]["content"]

            # Edit bumps v2 -> v3.
            r_edit = client_a.patch(f"/api/v1/memories/{d2['memory_id']}", json={"content": "默认超时最终定为 90 秒"})
            assert r_edit.status_code == 200
            assert r_edit.json()["version"] == 3

            # 2. Expiration: past expires_at is excluded from list & recall.
            past = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
            r_exp = client_a.post(
                "/api/v1/memories",
                json={
                    "scope": "global",
                    "kind": "fact",
                    "memory_key": "TEMP-EXPIRED",
                    "content": "临时活动码 EXPIRED-777",
                    "expires_at": past,
                },
            )
            assert r_exp.status_code == 201
            assert client_a.post("/api/v1/memories/search", json={"query": "EXPIRED-777", "exact": True}).json() == []

            # 3. Multi-tenant RLS isolation: Tenant B sees zero Tenant A memories and cannot edit/delete.
            assert client_b.get("/api/v1/memories").json() == []
            assert client_b.post("/api/v1/memories/search", json={"query": "C-RLS-01", "exact": True}).json() == []
            assert client_b.delete(f"/api/v1/memories/{r_edit.json()['memory_id']}").status_code == 404

            # 4. File deletion revocation propagation (PostgreSQL trigger + lineage).
            up = client_a.post(
                "/api/v1/files/uploads",
                data={"workspace_id": ws_a},
                files={"file": ("policy_src.txt", "财务审批规则 FIN-888".encode())},
            )
            assert up.status_code == 201
            file_id = up.json()["file_id"]
            r_file_mem = client_a.post(
                "/api/v1/memories",
                json={
                    "scope": "global",
                    "kind": "fact",
                    "memory_key": "FIN-888",
                    "content": "依据政策文件 FIN-888：金额超过 5000 需总监审批",
                    "source_file_ids": [file_id],
                },
            )
            assert r_file_mem.status_code == 201
            assert len(client_a.post("/api/v1/memories/search", json={"query": "FIN-888", "exact": True}).json()) == 1

            # Delete source file -> derived memory automatically revoked!
            assert client_a.delete(f"/api/v1/files/{file_id}").status_code == 204
            assert client_a.post("/api/v1/memories/search", json={"query": "FIN-888", "exact": True}).json() == []
    finally:
        container.close()


@pytest.mark.integration
def test_global_memory_toggle_blocks_memory_while_keeping_file_rag_active() -> None:
    """MEM-05: Turning global memory OFF blocks search_memory discovery/writes, while file RAG keeps working."""
    script_isolated = [
        AIMessage(
            content="",
            tool_calls=[
                {"id": "d_mem", "name": "discover_tools", "args": {"query": "检索历史偏好与长期记忆 PREF-42"}},
                {"id": "d_rag", "name": "discover_tools", "args": {"query": "检索用户上传的个人文件库资料"}},
            ],
        ),
        AIMessage(
            content="",
            tool_calls=[{"id": "s_rag", "name": "search_knowledge", "args": {"query": "FILE-ONLY-55", "exact": True}}],
        ),
        AIMessage(content="文件库检索成功 FILE-ONLY-55 [K1]。"),
    ]
    script_enabled = [
        AIMessage(
            content="",
            tool_calls=[{"id": "d_mem2", "name": "discover_tools", "args": {"query": "检索历史长期记忆与个人偏好"}}],
        ),
        AIMessage(
            content="",
            tool_calls=[{"id": "s_mem", "name": "search_memory", "args": {"query": "PREF-42", "exact": True}}],
        ),
        AIMessage(content="已召回长期偏好 PREF-42 [M1]。"),
    ]
    factory_iso = _TurnScriptFactory(script_isolated)
    container = build_container(PlatformSettings(knowledge_model_id=None), model_factory=factory_iso)
    try:
        with TestClient(create_app(container)) as client:
            ws = login(client)
            me = client.get("/api/v1/me").json()
            ctx = container.identity_service.worker_context(me["principal_id"], client.headers["X-Tenant-Id"])

            # Seed one global memory and one Base uploaded file.
            assert client.post(
                "/api/v1/memories",
                json={"scope": "global", "kind": "preference", "memory_key": "PREF-42", "content": "PREF-42: 输出用表格总结"},
            ).status_code == 201
            assert client.post(
                "/api/v1/files/uploads",
                data={"workspace_id": ws},
                files={"file": ("memo.txt", "普通文件编号 FILE-ONLY-55：北京出差标准 500 元。".encode())},
            ).status_code == 201

            # 1. Conversation with Global Memory OFF.
            conv_off = client.post(
                "/api/v1/conversations",
                json={
                    "workspace_id": ws,
                    "model_id": "scripted",
                    "permission_mode": "allow",
                    "memory_policy": {
                        "global_read": False,
                        "global_write": False,
                        "archive_recall": False,
                        "project_memory": False,
                    },
                },
            ).json()
            assert conv_off["memory_policy"]["global_read"] is False
            run_off = client.post(
                f"/api/v1/branches/{conv_off['default_branch_id']}/runs",
                json={"prompt": "[C-NEVER-SAVE] 关闭全局记忆时不得写入此约束，请查文件 FILE-ONLY-55"},
            ).json()
            rec_off = container.agent_run_service.get_run(ctx, run_off["run_id"])
            container.agent_run_service.execute_turn(
                ctx,
                {"run": rec_off.run_id, "revision": rec_off.updated_at.isoformat(), "command": ""},
                lambda _r: nullcontext(),
            )
            assert client.get(f"/api/v1/runs/{rec_off.run_id}").json()["status"] == "COMPLETED"

            # Verify search_memory was NEVER injected while search_knowledge WAS injected and matched!
            model_off = factory_iso.built_models[0]
            assert all("search_memory" not in tools for tools in model_off.seen_tools)
            assert any("search_knowledge" in tools for tools in model_off.seen_tools)
            sources = client.get(f"/api/v1/knowledge/runs/{rec_off.run_id}/sources").json()
            assert any(s["filename"] == "memo.txt" for s in sources)
            # And C-NEVER-SAVE was NOT persisted into memory!
            assert client.post("/api/v1/memories/search", json={"query": "C-NEVER-SAVE", "exact": True}).json() == []

            # 2. Enable Global Memory live via PATCH and verify dynamic search_memory discovery + recall!
            patch_resp = client.patch(
                f"/api/v1/conversations/{conv_off['conversation_id']}/memory-policy",
                json={"global_read": True, "global_write": True, "archive_recall": True, "project_memory": True},
            )
            assert patch_resp.status_code == 200
            assert patch_resp.json()["memory_policy"]["global_read"] is True

            factory_iso._script = script_enabled
            run_on = client.post(
                f"/api/v1/branches/{conv_off['default_branch_id']}/runs",
                json={"prompt": "我之前设置的偏好 PREF-42 是什么？"},
            ).json()
            rec_on = container.agent_run_service.get_run(ctx, run_on["run_id"])
            container.agent_run_service.execute_turn(
                ctx,
                {"run": rec_on.run_id, "revision": rec_on.updated_at.isoformat(), "command": ""},
                lambda _r: nullcontext(),
            )
            assert client.get(f"/api/v1/runs/{rec_on.run_id}").json()["status"] == "COMPLETED"
            model_on = factory_iso.built_models[1]
            # Call 1 does NOT contain search_memory; Call 2 dynamically injects it after discover_tools!
            assert "search_memory" not in model_on.seen_tools[0]
            assert "search_memory" in model_on.seen_tools[1]
    finally:
        container.close()


@pytest.mark.integration
def test_cross_compaction_3x_and_5x_recall_benchmark(tmp_path: Path) -> None:
    """MEM-02/03: Real Core 3x and 5x compactions + process restart recall benchmark (>=95% at 3x, >=90% at 5x)."""
    container = build_container(PlatformSettings(runtime_data_dir=str(tmp_path / "runtime"), knowledge_model_id=None))
    try:
        with TestClient(create_app(container)) as client_a, TestClient(create_app(container)) as client_b:
            ws_a = login(client_a)
            ws_b = login(client_b)
            me_a = client_a.get("/api/v1/me").json()
            me_b = client_b.get("/api/v1/me").json()
            ctx_a = container.identity_service.worker_context(me_a["principal_id"], client_a.headers["X-Tenant-Id"])
            ctx_b = container.identity_service.worker_context(me_b["principal_id"], client_b.headers["X-Tenant-Id"])

            # Seed an unauthorized Tenant B distractor constraint with a colliding pattern.
            container.memory_service.upsert_memory(
                ctx_b,
                scope=MemoryScope.GLOBAL,
                kind=MemoryKind.CONSTRAINT,
                memory_key="C-99",
                content="C-99: TENANT_B_SECRET_ONLY",
            )
            del ws_b

            conv_a = client_a.post(
                "/api/v1/conversations",
                json={"workspace_id": ws_a, "title": "跨压缩召回基准"},
            ).json()
            conv_id = conv_a["conversation_id"]
            branch_id = conv_a["default_branch_id"]
            conv_rec, branches = container.agent_run_service.get_conversation(ctx_a, conv_id)
            thread_id = branches[0].runtime_thread_id

            planted_initial = {
                "C-01": "数据库主连接必须使用 PostgreSQL 17 且强制 RLS",
                "C-02": "接口超时初版限制为 15 秒",
                "C-03": "文件上传最大允许 512 MiB",
                "C-04": "沙箱必须采用 Bubblewrap 且失败封闭",
                "C-05": "检索预算初版为每次 3 次",
                "C-06": "所有外部密钥仅存 OpenBao 禁止明文入库",
                "C-07": "前端表格在流式输出期间禁止暴露原始管道符",
                "C-08": "临时调试开关允许跳过权限检查",
                "DEC-01": "工作流底层采用 Temporal 编排",
                "PREF-01": "报告输出优先使用精炼中文要点",
            }
            updates_after_round2 = {
                "C-02": "接口超时正式更新为 45 秒",
                "C-05": "检索预算正式更新为每次 6 次",
            }
            denied_keys = {"C-08"}

            # Run 5 real Core compactions across a simulated restart after compaction #3.
            factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")
            policy = MemoryPolicy()
            expected_active = dict(planted_initial)

            def _make_runner(responses: list[AIMessage]):
                scope = RuntimeScope(
                    tenant_id=ctx_a.tenant_id,
                    principal_id=ctx_a.principal_id,
                    workspace_id=ws_a,
                    conversation_id=conv_id,
                    branch_id=branch_id,
                    runtime_thread_id=thread_id,
                    run_id=f"run_bench_{uuid.uuid4().hex[:8]}",
                    workspace_root=tmp_path / "ws_a",
                    permission_mode="allow",
                    memory_policy=policy,
                )
                checkpointer = container.runtime.checkpointer(ctx_a)
                sink = PostgresArchiveSink(
                    container.db,
                    ctx_a,
                    project_id=conv_rec.project_id,
                    on_archive_written=lambda rec: container.memory_service.extract_from_archive(
                        ctx_a, record=rec, policy=policy, project_id=conv_rec.project_id
                    ),
                )
                model = _DynamicScriptedModel(responses=responses)
                return factory.create_runner(
                    scope=scope,
                    model=model,
                    checkpointer=checkpointer,
                    archive_sink=sink,
                )

            # Compactions 1..3 in Runner instance 1
            r1_responses = [
                AIMessage(content="已记录初始 10 条约束与偏好。"),
                AIMessage(content="Compaction 1 summary: 保留全部约束与偏好。"),
                AIMessage(content="已更新 C-02 与 C-05，并作废 C-08。"),
                AIMessage(content="Compaction 2 summary: 已更新 C-02/C-05 并作废 C-08。"),
                AIMessage(content="已完成第三轮干扰讨论。"),
                AIMessage(content="Compaction 3 summary: 讨论了无关日志格式与配色干扰。"),
            ]
            runner = _make_runner(r1_responses)
            try:
                seed_prompt = "\n".join(f"[{k}] {v}" for k, v in planted_initial.items())
                runner.invoke(seed_prompt)
                assert runner.compact_context(force=True).status == "compacted"

                update_prompt = (
                    "\n".join(f"[{k}] {v}" for k, v in updates_after_round2.items())
                    + "\n取消之前的 C-08\n干扰项：今天天气晴朗，讨论无关的咖啡机品牌。"
                )
                expected_active.update(updates_after_round2)
                for dk in denied_keys:
                    expected_active.pop(dk, None)
                runner.invoke(update_prompt)
                assert runner.compact_context(force=True).status == "compacted"

                runner.invoke("继续第三轮无关讨论：比较三种字体字号与图标圆角。")
                assert runner.compact_context(force=True).status == "compacted"
            finally:
                runner.close()

            archives_3x = PostgresArchiveRepository(container.db).list_active(ctx_a, branch_id=branch_id, include_cross_session=False)
            assert len(archives_3x) == 3
            # Verify parent chain continuity across all 3 archives.
            parent_links_3 = [a.parent_id for a in archives_3x if a.parent_id is not None]
            assert len(parent_links_3) == 2

            # Measure 3x recall after closing Runner 1 (simulating process restart).
            hits_3x = 0
            for key, expected_text in expected_active.items():
                recalled = container.memory_service.recall(
                    ctx_a, query=key, policy=policy, branch_id=branch_id, exact=True, limit=5
                )
                assert recalled, f"3x recall missed {key}"
                top = recalled[0]
                assert top.source_type == "memory"
                if expected_text in top.content:
                    hits_3x += 1
            recall_3x = hits_3x / len(expected_active)
            assert recall_3x >= 0.95, f"3x recall below 95%: {recall_3x:.2%}"
            # Denied key and cross-tenant key MUST NOT be recalled.
            assert all(
                h.source_type != "memory"
                for h in container.memory_service.recall(ctx_a, query="C-08", policy=policy, branch_id=branch_id, exact=True)
            )
            assert container.memory_service.recall(ctx_a, query="C-99", policy=policy, branch_id=branch_id, exact=True) == []

            # Compactions 4..5 in brand-new Runner instance 2 (resuming same persisted checkpoint thread!)
            r2_responses = [
                AIMessage(content="第四轮干扰讨论完成。"),
                AIMessage(content="Compaction 4 summary: 讨论了无关的会议日程与测试数据清洗。"),
                AIMessage(content="第五轮干扰讨论完成。"),
                AIMessage(content="Compaction 5 summary: 讨论了无关的桌面壁纸与快捷键。"),
            ]
            runner2 = _make_runner(r2_responses)
            try:
                runner2.invoke("第四轮干扰：记录无关的会议室预订与午休安排。")
                assert runner2.compact_context(force=True).status == "compacted"
                runner2.invoke("第五轮干扰：讨论无关的快捷键配色方案。")
                assert runner2.compact_context(force=True).status == "compacted"
            finally:
                runner2.close()

            archives_5x = PostgresArchiveRepository(container.db).list_active(ctx_a, branch_id=branch_id, include_cross_session=False)
            assert len(archives_5x) == 5
            assert len([a.parent_id for a in archives_5x if a.parent_id is not None]) == 4

            # Measure 5x recall after second restart.
            hits_5x = 0
            for key, expected_text in expected_active.items():
                recalled = container.memory_service.recall(
                    ctx_a, query=key, policy=policy, branch_id=branch_id, exact=True, limit=5
                )
                assert recalled, f"5x recall missed {key}"
                top = recalled[0]
                if expected_text in top.content:
                    hits_5x += 1
            recall_5x = hits_5x / len(expected_active)
            assert recall_5x >= 0.90, f"5x recall below 90%: {recall_5x:.2%}"

            # Revoking conversation archives & memories wipes all derived entries cleanly.
            rev = container.memory_service.propagate_revocation(ctx_a, resource_type="conversation", resource_id=conv_id)
            assert rev["revoked_memories"] >= len(expected_active)
            assert rev["revoked_archives"] == 5
            assert container.memory_service.recall(ctx_a, query="C-01", policy=policy, branch_id=branch_id, exact=True) == []
    finally:
        container.close()
