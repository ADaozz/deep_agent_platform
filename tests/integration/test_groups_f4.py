"""Integration & privacy-isolation tests for Sprint F4 Dots-style Group Collaboration."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.contracts.runtime import RuntimeScope
from packages.platform_core.application.agent_groups import GroupCapabilityProvider
from packages.platform_core.domain.groups import extract_mentions, resolve_group_routing


def _login(client: TestClient, *, email: str, display_name: str) -> dict[str, str]:
    tok = client.post("/api/v1/auth/dev-token", json={"email": email, "display_name": display_name}).json()["access_token"]
    client.headers["Authorization"] = f"Bearer {tok}"
    me = client.get("/api/v1/me").json()
    if me["memberships"]:
        tid = me["memberships"][0]["tenant_id"]
        client.headers["X-Tenant-Id"] = tid
        ws = client.get("/api/v1/workspaces").json()[0]["workspace_id"]
    else:
        t = client.post("/api/v1/tenants", json={"name": f"{display_name} Personal", "slug": f"p-{uuid.uuid4().hex[:8]}"}).json()
        tid = t["tenant_id"]
        ws = t["personal_workspace_id"]
        client.headers["X-Tenant-Id"] = tid
    return {"principal_id": me["principal_id"], "tenant_id": tid, "workspace_id": ws}


@pytest.mark.integration
def test_f4_group_collaboration_routing_delegation_privacy_and_revocation() -> None:
    """End-to-end F4 verification: 2 users + 2 persistent Agents, @mention routing, anti-loop, privacy wall & revocation."""

    # Deterministic stub runner executor to verify routing/privacy/delegation cleanly without LLM flake.
    container = build_container(PlatformSettings(knowledge_model_id=None))
    recorded_calls: list[dict[str, Any]] = []

    def _fake_group_turn(ctx, **kwargs: Any) -> tuple[str, str, list[str], str, str | None]:
        recorded_calls.append(
            {
                "principal_id": ctx.principal_id,
                "agent_id": kwargs["agent"].agent_id,
                "spaces": list(kwargs.get("authorized_knowledge_space_ids") or []),
                "connectors": list(kwargs.get("authorized_connector_ids") or []),
                "prompt": kwargs["prompt"],
            }
        )
        return f"[{kwargs['agent'].agent_id}] 已收到并完成处理（授权知识库={len(kwargs.get('authorized_knowledge_space_ids') or [])}）", f"grun_{uuid.uuid4().hex[:10]}", [], "COMPLETED", None

    container.group_service._turn = _fake_group_turn  # type: ignore[method-assign]
    app = create_app(container)

    try:
        with TestClient(app) as alice, TestClient(app) as bob, TestClient(app) as carol:
            a = _login(alice, email=f"grp_alice_{uuid.uuid4().hex[:8]}@example.com", display_name="Alice")
            b = _login(bob, email=f"grp_bob_{uuid.uuid4().hex[:8]}@example.com", display_name="Bob")
            _login(carol, email=f"grp_carol_{uuid.uuid4().hex[:8]}@example.com", display_name="Carol")

            # Create an Organization Tenant owned by Alice and add Bob as member.
            org = alice.post("/api/v1/tenants", json={"name": "研发协作组织", "slug": f"org-{uuid.uuid4().hex[:8]}"})
            assert org.status_code == 201, org.text
            org_tid = org.json()["tenant_id"]
            alice.headers["X-Tenant-Id"] = org_tid
            add_bob = alice.post("/api/v1/tenants/members", json={"principal_id": b["principal_id"], "role": "member"})
            assert add_bob.status_code == 201, add_bob.text
            bob.headers["X-Tenant-Id"] = org_tid

            # Alice creates:
            # 1) A personal knowledge space (MUST BE BLOCKED from entering any group!)
            # 2) An organization-shared knowledge space (ALLOWED in group!)
            # 3) A personal memory (MUST NEVER be visible to group agents!)
            personal_space = alice.post("/api/v1/knowledge/spaces", json={"name": "Alice私有笔记本", "visibility": "personal"})
            assert personal_space.status_code == 201, personal_space.text
            p_sid = personal_space.json()["space_id"]

            org_space = alice.post("/api/v1/knowledge/spaces", json={"name": "组织研发规范", "visibility": "tenant"})
            assert org_space.status_code == 201, org_space.text
            org_sid = org_space.json()["space_id"]

            mem = alice.post(
                "/api/v1/memories",
                json={"scope": "global", "kind": "preference", "memory_key": "ALICE_PRIVATE_KEY", "content": "SECRET-ALICE-999"},
            )
            assert mem.status_code == 201, mem.text

            # Privacy Attack 1: Reject attaching "base" or personal space to a group!
            bad_base = alice.post("/api/v1/groups", json={"name": "越权测试群", "knowledge_space_ids": ["base"]})
            assert bad_base.status_code == 403
            bad_personal = alice.post("/api/v1/groups", json={"name": "越权测试群2", "knowledge_space_ids": [p_sid]})
            assert bad_personal.status_code == 403

            # Create legitimate Org Group with Alice + Bob + org-shared knowledge space!
            grp_resp = alice.post(
                "/api/v1/groups",
                json={
                    "name": "后端发布协同群",
                    "description": "发布前架构与测试协作",
                    "member_principal_ids": [b["principal_id"]],
                    "knowledge_space_ids": [org_sid],
                    "max_collab_rounds": 3,
                    "max_concurrency": 2,
                    "max_delegation_depth": 2,
                },
            )
            assert grp_resp.status_code == 201, grp_resp.text
            gid = grp_resp.json()["group_id"]

            # Add 2 persistent Agents with distinct roles (Arch is default, QA is non-default).
            arch = alice.post(
                f"/api/v1/groups/{gid}/agents",
                json={"name": "架构师", "role_description": "评审系统架构与风险", "is_default": True},
            )
            assert arch.status_code == 201, arch.text
            arch_id = arch.json()["agent_id"]

            qa = alice.post(
                f"/api/v1/groups/{gid}/agents",
                json={"name": "测试官", "role_description": "编写验收清单并核验回归", "is_default": False},
            )
            assert qa.status_code == 201, qa.text
            qa_id = qa.json()["agent_id"]

            # 1) Direct @mention -> wakes ONLY @测试官, NOT @架构师!
            recorded_calls.clear()
            m1 = alice.post(f"/api/v1/groups/{gid}/messages", json={"content": "@测试官 请列出本次发布的冒烟测试清单"})
            assert m1.status_code == 201, m1.text
            assert m1.json()["routing_mode"] == "direct_mention"
            assert m1.json()["triggered_agent_ids"] == [qa_id]
            assert len(recorded_calls) == 1
            assert recorded_calls[0]["agent_id"] == qa_id
            assert recorded_calls[0]["spaces"] == [org_sid]
            assert "base" not in recorded_calls[0]["spaces"]
            assert p_sid not in recorded_calls[0]["spaces"]
            assert "SECRET-ALICE-999" not in recorded_calls[0]["prompt"]

            # 2) Human-to-human @Bob -> wakes ZERO agents!
            recorded_calls.clear()
            m2 = alice.post(f"/api/v1/groups/{gid}/messages", json={"content": "@Bob 你先确认下发版窗口时间"})
            assert m2.status_code == 201, m2.text
            assert m2.json()["routing_mode"] == "none"
            assert m2.json()["triggered_agent_ids"] == []
            assert len(recorded_calls) == 0

            # 3) Unmentioned message from Bob -> wakes ONLY default agent (@架构师), never all agents!
            recorded_calls.clear()
            m3 = bob.post(f"/api/v1/groups/{gid}/messages", json={"content": "大家看下这次灰度发布有哪些架构风险？"})
            assert m3.status_code == 201, m3.text
            assert m3.json()["routing_mode"] == "default_router"
            assert m3.json()["triggered_agent_ids"] == [arch_id]
            assert len(recorded_calls) == 1
            assert recorded_calls[0]["agent_id"] == arch_id

            # 4) Bounded delegation & Anti-loop protection (max_delegation_depth=2)
            root_task_id = m3.json()["tasks"][0]["task_id"]
            d1 = bob.post(
                f"/api/v1/groups/{gid}/delegate",
                json={"target_agent_id": qa_id, "instruction": "补充灰度回滚验证点", "parent_task_id": root_task_id},
            )
            assert d1.status_code == 201, d1.text
            d1_task = d1.json()["task_id"]
            assert d1.json()["delegation_depth"] == 1

            d2 = bob.post(
                f"/api/v1/groups/{gid}/delegate",
                json={"target_agent_id": arch_id, "instruction": "二次复核", "parent_task_id": d1_task},
            )
            assert d2.status_code == 201, d2.text
            d2_task = d2.json()["task_id"]
            assert d2.json()["delegation_depth"] == 2

            # Depth 3 MUST BE BLOCKED (409 Conflict) to guarantee zero infinite agent-to-agent loops!
            d3 = bob.post(
                f"/api/v1/groups/{gid}/delegate",
                json={"target_agent_id": qa_id, "instruction": "无限循环测试", "parent_task_id": d2_task},
            )
            assert d3.status_code == 409

            # 5) Cross-tenant isolation: Carol cannot see the group at all!
            assert carol.get(f"/api/v1/groups/{gid}").status_code == 404
            assert carol.get(f"/api/v1/groups/{gid}/messages").status_code == 404

            # 6) Member removal immediately revokes access!
            rem = alice.delete(f"/api/v1/groups/{gid}/members/{b['principal_id']}")
            assert rem.status_code == 204
            assert bob.get(f"/api/v1/groups/{gid}").status_code == 403
            assert bob.get(f"/api/v1/groups/{gid}/messages").status_code == 403
            assert bob.post(f"/api/v1/groups/{gid}/messages", json={"content": "已被移出后尝试发言"}).status_code == 403

            # 7) Lazy capability check: GroupCapabilityProvider has ZERO default pre_discovery_hint!
            provider = GroupCapabilityProvider(
                group_service=container.group_service,
                group_id=gid,
                current_agent_id=arch_id,
                parent_task_id=None,
                resolve_context=container.identity_service.worker_context,
            )
            scope = RuntimeScope(
                tenant_id=org_tid,
                principal_id=a["principal_id"],
                workspace_id=grp_resp.json()["workspace_id"],
                conversation_id=grp_resp.json()["conversation_id"],
                branch_id=grp_resp.json()["default_branch_id"],
                runtime_thread_id="th_grp",
                run_id="run_grp",
                workspace_root=container.settings.runtime_data_dir,  # type: ignore[arg-type]
            )
            assert provider.pre_discovery_hint(scope) is None
            assert callable(provider.instructions)
            assert extract_mentions("@架构师 @测试官 你好") == ["架构师", "测试官"]
            assert resolve_group_routing("普通消息", []).mode == "none"
    finally:
        container.close()
