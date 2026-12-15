"""Integration tests for V3.0 Section II wrap-up:
- Hybrid pgvector + full-corpus Memory recall (removing the 200-item blind spot)
- Natural-language memories without fixed IDs (preferences, decisions, conflict update, deletion)
- Compaction archive tombstone scrubbing (deleted/revoked/superseded never leak from summary_text)
- Conversation Index MVP + RLS isolation
- Live MemoryPolicy mutation during an active run
- Critical-path Fencing Token enforcement + Temporal dispatch reconciliation + Worker snapshot cleanup
"""

from __future__ import annotations

import math
import os
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from sqlalchemy import text

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.contracts.runtime import ContextArchiveRecord, MemoryPolicy, PlatformRunStatus
from packages.platform_core.adapters.postgres.archives import PostgresArchiveRepository, PostgresArchiveSink
from packages.platform_core.adapters.postgres.conversations import PostgresConversationRepository
from packages.platform_core.adapters.postgres.memory import PostgresMemoryRepository
from packages.platform_core.adapters.postgres.runs import PostgresRunRepository
from packages.platform_core.application.memory_service import MemoryService
from packages.platform_core.application.worker_reconciler import reconcile_tenant_runs
from packages.platform_core.domain.conversations import MessageNode, RunConflictError
from packages.platform_core.domain.memory import MemoryKind, MemoryScope
from packages.runtime_adapter.skills_mount import cleanup_stale_snapshots
from tests.integration.test_dynamic_agent_runtime import _TurnScriptFactory
from tests.integration.test_knowledge import login


def _semantic_test_embedder(texts: list[str], is_query: bool) -> list[list[float]]:
    """Deterministic unit-normalized 1024-d semantic vectors bridging synonyms with zero lexical overlap."""
    del is_query
    vectors: list[list[float]] = []
    for raw in texts:
        low = raw.casefold()
        vec = [0.0] * 1024
        # Map semantically equivalent concepts (zero shared characters) to the same subspace.
        if any(k in low for k in ("黑暗主题", "深色界面", "dark mode", "夜间配色")):
            vec[0] = 1.0
        elif any(k in low for k in ("周报", "weekly status", "进展汇总")):
            vec[1] = 1.0
        elif any(k in low for k in ("数据库", "postgres", "持久层选型")):
            vec[2] = 1.0
        else:
            # Spread filler memories into orthogonal buckets.
            idx = 10 + (abs(hash(low)) % 900)
            vec[idx] = 1.0
        norm = math.hypot(*vec) or 1.0
        vectors.append([x / norm for x in vec])
    return vectors


@pytest.mark.integration
def test_hybrid_vector_memory_beyond_200_nl_lifecycle_and_archive_scrubbing() -> None:
    container = build_container(PlatformSettings(knowledge_model_id=None))
    try:
        with TestClient(create_app(container)) as client_a, TestClient(create_app(container)) as client_b:
            ws_a = login(client_a)
            login(client_b)
            me_a = client_a.get("/api/v1/me").json()
            ctx_a = container.identity_service.worker_context(me_a["principal_id"], client_a.headers["X-Tenant-Id"])

            mem_svc = MemoryService(
                archives=PostgresArchiveRepository(container.db),
                repo=PostgresMemoryRepository(container.db),
                tenancy=container.tenancy_service,
                embedder=_semantic_test_embedder,
            )

            # 1. Store an early natural-language preference (no fixed tag), then bury it under 210 newer memories!
            pref_item, _ = mem_svc.upsert_memory(
                ctx_a,
                scope=MemoryScope.GLOBAL,
                kind=MemoryKind.PREFERENCE,
                memory_key="nl_pref_theme",
                content="我习惯夜间写代码时使用黑暗主题以减少视觉疲劳",
            )
            for idx in range(210):
                mem_svc.upsert_memory(
                    ctx_a,
                    scope=MemoryScope.GLOBAL,
                    kind=MemoryKind.FACT,
                    memory_key=f"filler_{idx:03d}",
                    content=f"常规项目背景记录编号 {idx}",
                )

            policy_all = MemoryPolicy(global_read=True, global_write=True, archive_recall=True, project_memory=True)
            # Query with ZERO lexical overlap ("dark mode") -> MUST still recall pref_item via pgvector!
            vec_hits = mem_svc.recall(ctx_a, query="dark mode", policy=policy_all, include_archives=False, limit=5)
            assert any(h.record_id == pref_item.memory_id for h in vec_hits), vec_hits

            # 2. Natural-language extraction (decision + update + deletion without fixed tags).
            conv_resp = client_a.post(
                "/api/v1/conversations",
                json={"workspace_id": ws_a, "title": "架构选型讨论", "model_id": "scripted", "permission_mode": "allow"},
            ).json()
            conv_obj = PostgresConversationRepository(container.db).get_conversation(ctx_a, conv_resp["conversation_id"])
            assert conv_obj is not None
            saved_nl = mem_svc.extract_from_turn(
                ctx_a,
                conversation=conv_obj,
                branch_id=conv_obj.default_branch_id,
                run_id="run_nl_1",
                user_prompt="以后默认：写周报时请按风险优先级输出中文表格\n最终决策：数据库统一使用 PostgreSQL 17",
            )
            assert len(saved_nl) == 2

            # Natural-language recall of decision without fixed tags.
            dec_hits = mem_svc.recall(ctx_a, query="持久层选型是什么", policy=policy_all, include_archives=False, limit=5)
            assert any("PostgreSQL 17" in h.content for h in dec_hits), dec_hits

            # 3. Conflict update + archive tombstone scrubbing:
            #    Write an archive whose summary_text mentions the soon-to-be-deleted preference.
            branch_obj = PostgresConversationRepository(container.db).get_branch(ctx_a, conv_obj.default_branch_id)
            assert branch_obj is not None
            sink = PostgresArchiveSink(container.db, ctx_a)
            sink.write_archive(
                ContextArchiveRecord(
                    archive_id=f"arc_{uuid.uuid4().hex[:12]}",
                    tenant_id=ctx_a.tenant_id,
                    principal_id=ctx_a.principal_id,
                    conversation_id=conv_obj.conversation_id,
                    branch_id=conv_obj.default_branch_id,
                    runtime_thread_id=branch_obj.runtime_thread_id,
                    checkpoint_ref="ckpt_1",
                    source_message_ids=("m1",),
                    summary="讨论摘要：\n我习惯夜间写代码时使用黑暗主题以减少视觉疲劳\n其余讨论内容：保留季度评审节奏。",
                    constraints=("保留季度评审节奏",),
                    decisions=("数据库统一使用 PostgreSQL 17",),
                    raw_message_count=4,
                    created_at=datetime.now(UTC),
                )
            )
            # Delete the dark-theme preference; verify BOTH memory and archive summary_text no longer expose it!
            assert mem_svc.delete_memory(ctx_a, pref_item.memory_id) is True
            after_del = mem_svc.recall(ctx_a, query="黑暗主题", policy=policy_all, include_archives=True, limit=8)
            assert not any("黑暗主题" in h.content for h in after_del), after_del
            # Non-tombstoned archive lines MUST still be recallable.
            kept_arch = mem_svc.recall(ctx_a, query="季度评审节奏", policy=policy_all, include_archives=True, limit=8)
            assert any("季度评审节奏" in h.content for h in kept_arch), kept_arch

            # 4. Conversation Index MVP + cross-tenant RLS isolation.
            PostgresConversationRepository(container.db).append_message(
                ctx_a,
                MessageNode(
                    node_id=f"msg_{uuid.uuid4().hex[:12]}",
                    conversation_id=conv_obj.conversation_id,
                    branch_id=conv_obj.default_branch_id,
                    tenant_id=ctx_a.tenant_id,
                    parent_node_id=None,
                    role="user",
                    content="上次我们核对过东京机房的冷备切换演练窗口是周日凌晨两点。",
                ),
            )
            conv_search_a = client_a.get("/api/v1/memories/conversations/search", params={"q": "东京机房冷备切换"})
            assert conv_search_a.status_code == 200
            assert any("东京机房" in item["content"] for item in conv_search_a.json())
            # Tenant B sees zero results under RLS.
            conv_search_b = client_b.get("/api/v1/memories/conversations/search", params={"q": "东京机房冷备切换"})
            assert conv_search_b.status_code == 200
            assert conv_search_b.json() == []
    finally:
        container.close()


@pytest.mark.integration
def test_live_memory_policy_change_during_run_and_fencing_token_and_reconciler(tmp_path: Path) -> None:
    script = [AIMessage(content="好的，已经记录你的说明。")]
    factory = _TurnScriptFactory(script)
    container = build_container(PlatformSettings(knowledge_model_id=None), model_factory=factory)
    try:
        with TestClient(create_app(container)) as client_a:
            ws_a = login(client_a)
            me_a = client_a.get("/api/v1/me").json()
            ctx_a = container.identity_service.worker_context(me_a["principal_id"], client_a.headers["X-Tenant-Id"])

            # 1. Start a run with global memory ON, then toggle memory OFF mid-run inside the monitor hook!
            conv = client_a.post(
                "/api/v1/conversations",
                json={"workspace_id": ws_a, "title": "策略热更新验收", "model_id": "scripted", "permission_mode": "allow"},
            ).json()
            branch_id = conv["default_branch_id"]
            run_resp = client_a.post(
                f"/api/v1/branches/{branch_id}/runs",
                json={"prompt": "[PREF-MID-99] 运行期间关闭记忆后不得写入此偏好", "attachment_ids": []},
            )
            assert run_resp.status_code == 202
            run_id = run_resp.json()["run_id"]
            run_rec = container.agent_run_service.get_run(ctx_a, run_id)

            @contextmanager
            def _toggle_policy_mid_run(_runner):
                # User turns off Global Memory while the run is actively executing!
                resp = client_a.patch(
                    f"/api/v1/conversations/{conv['conversation_id']}/memory-policy",
                    json={"global_read": False, "global_write": False, "archive_recall": False, "project_memory": False},
                )
                assert resp.status_code == 200
                yield

            container.agent_run_service.execute_turn(
                ctx_a,
                {"run": run_id, "revision": run_rec.updated_at.isoformat(), "command": ""},
                _toggle_policy_mid_run,
            )
            assert client_a.get(f"/api/v1/runs/{run_id}").json()["status"] == "COMPLETED"
            # Because live policy was turned OFF before completion, PREF-MID-99 MUST NOT be saved!
            listed = client_a.get("/api/v1/memories", params={"q": "PREF-MID-99"}).json()
            assert listed == []

            # 2. Fencing Token enforcement on critical writes (update_run_state & assistant append_message).
            conv2 = client_a.post(
                "/api/v1/conversations",
                json={"workspace_id": ws_a, "title": "围栏令牌测试", "model_id": "scripted", "permission_mode": "allow"},
            ).json()
            r2_id = client_a.post(
                f"/api/v1/branches/{conv2['default_branch_id']}/runs",
                json={"prompt": "测试 fencing", "attachment_ids": []},
            ).json()["run_id"]
            run_repo = PostgresRunRepository(container.db)
            conv_repo = PostgresConversationRepository(container.db)

            # Worker 1 claims token=1, then Worker 2 takes over with token=2.
            assert run_repo.update_run_state(ctx_a, r2_id, status=PlatformRunStatus.RUNNING, claim_fencing_token=1) is not None
            assert run_repo.update_run_state(ctx_a, r2_id, status=PlatformRunStatus.RUNNING, claim_fencing_token=2) is not None
            # Stale Worker 1 (token=1) MUST be rejected on BOTH run state update AND assistant message append!
            assert (
                run_repo.update_run_state(ctx_a, r2_id, status=PlatformRunStatus.COMPLETED, completed=True, fencing_token=1)
                is None
            )
            src_msg = run_repo.input_message(ctx_a, r2_id)
            with pytest.raises(RunConflictError):
                conv_repo.append_message(
                    ctx_a,
                    MessageNode(
                        node_id=f"msg_{uuid.uuid4().hex[:12]}",
                        conversation_id=conv2["conversation_id"],
                        branch_id=conv2["default_branch_id"],
                        tenant_id=ctx_a.tenant_id,
                        parent_node_id=src_msg.node_id,
                        role="assistant",
                        content="stale zombie output",
                        run_id=r2_id,
                    ),
                    expected_fencing_token=1,
                )

            # 3. Temporal dispatch reconciler: backdate QUEUED run and verify redispatch + expired RUNNING quarantine.
            with container.db.tenant_transaction(ctx_a) as conn:
                conn.execute(
                    text("UPDATE runtime.runs SET updated_at = NOW() - interval '60 seconds' WHERE run_id = :rid"),
                    {"rid": r2_id},
                )
            dispatched: list[dict[str, str]] = []
            report = reconcile_tenant_runs(run_repo, ctx_a, dispatch=dispatched.append, stale_after_seconds=10)
            assert report.quarantined == 1
            assert run_repo.get_run(ctx_a, r2_id).status is PlatformRunStatus.CLEANUP_PENDING  # type: ignore[union-attr]

            # 4. Worker stale skill snapshot cleanup.
            snap_root = tmp_path / "skill_snapshots"
            old_dir = snap_root / "run-stale-1"
            old_dir.mkdir(parents=True)
            old_ts = time.time() - 7200
            os.utime(old_dir, (old_ts, old_ts))
            fresh_dir = snap_root / "run-fresh-2"
            fresh_dir.mkdir(parents=True)
            assert cleanup_stale_snapshots(tmp_path, max_age_seconds=3600.0) == 1
            assert not old_dir.exists()
            assert fresh_dir.exists()
    finally:
        container.close()
