"""Integration verification for group role/team presets, common collaboration principle,
lightweight member reactions, real-time event sync, and quoted replies."""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid

from fastapi.testclient import TestClient

from apps.api.main import create_app
from packages.platform_core.domain.groups import COMMON_GROUP_COLLAB_PRINCIPLE


def test_group_presets_reactions_and_quote_reply_end_to_end() -> None:
    app = create_app()
    with TestClient(app) as client:
        email = f"grp-rx-{uuid.uuid4().hex[:8]}@example.com"
        tok_res = client.post("/api/v1/auth/dev-token", json={"email": email, "display_name": "测试成员"})
        assert tok_res.status_code == 200, tok_res.text
        token = tok_res.json()["access_token"]
        auth_headers = {"Authorization": f"Bearer {token}"}
        me = client.get("/api/v1/me", headers=auth_headers).json()
        principal_id = me["principal_id"]
        tenant = client.post(
            "/api/v1/tenants",
            json={"name": "协作验证空间", "slug": f"rx-{uuid.uuid4().hex[:8]}"},
            headers=auth_headers,
        ).json()
        tenant_id = tenant["tenant_id"]
        headers = {"Authorization": f"Bearer {token}", "X-Tenant-Id": tenant_id}

        # 1. Presets endpoint returns 6 roles & 4 teams
        presets_res = client.get("/api/v1/groups/presets", headers=headers)
        assert presets_res.status_code == 200, presets_res.text
        presets = presets_res.json()
        assert [r["name"] for r in presets["roles"]] == ["研究员", "分析师", "规划师", "工程师", "设计师", "审查员"]
        assert [t["name"] for t in presets["teams"]] == ["研究团队", "研发团队", "创意团队", "决策团队"]

        # 2. Create group and apply 研发团队 preset
        grp_res = client.post("/api/v1/groups", json={"name": "协作测试群"}, headers=headers)
        assert grp_res.status_code == 201, grp_res.text
        group_id = grp_res.json()["group_id"]

        apply_res = client.post(f"/api/v1/groups/{group_id}/presets/engineering", headers=headers)
        assert apply_res.status_code == 201, apply_res.text
        agents = apply_res.json()
        assert {a["name"] for a in agents} == {"规划师", "工程师", "审查员"}
        defaults = [a for a in agents if a["is_default"]]
        assert len(defaults) == 1 and defaults[0]["name"] == "工程师"
        reviewer_id = next(a["agent_id"] for a in agents if a["name"] == "审查员")

        # Switching default responder enforces single-default invariant
        switch_res = client.patch(
            f"/api/v1/groups/{group_id}/agents/{reviewer_id}",
            json={"is_default": True},
            headers=headers,
        )
        assert switch_res.status_code == 200, switch_res.text
        detail_after = client.get(f"/api/v1/groups/{group_id}", headers=headers).json()
        defaults_after = [a for a in detail_after["agents"] if a["is_default"]]
        assert len(defaults_after) == 1 and defaults_after[0]["agent_id"] == reviewer_id

        # Applying another team preset preserves existing default responder & deduplicates existing roles
        apply_research = client.post(f"/api/v1/groups/{group_id}/presets/research", headers=headers)
        assert apply_research.status_code == 201, apply_research.text
        merged_agents = apply_research.json()
        assert [a["name"] for a in merged_agents].count("审查员") == 1
        assert {a["name"] for a in merged_agents} == {"规划师", "工程师", "审查员", "研究员", "分析师"}
        defaults_preserved = [a for a in merged_agents if a["is_default"]]
        assert len(defaults_preserved) == 1 and defaults_preserved[0]["agent_id"] == reviewer_id

        # 3. Post message and quoted reply (trigger_agents=False so no external LLM needed)
        m1 = client.post(
            f"/api/v1/groups/{group_id}/messages",
            json={"content": "先对齐一下接口方案", "trigger_agents": False},
            headers=headers,
        )
        assert m1.status_code == 201, m1.text
        node1 = m1.json()["message"]["node_id"]

        m2 = client.post(
            f"/api/v1/groups/{group_id}/messages",
            json={"content": "同意这个方向", "reply_to_node_id": node1, "trigger_agents": False},
            headers=headers,
        )
        assert m2.status_code == 201, m2.text
        assert m2.json()["message"]["reply_to_node_id"] == node1
        assert len(m2.json()["tasks"]) == 0

        # Check that independent members can aggregate and withdraw their own reactions.
        peer_token = client.post("/api/v1/auth/dev-token", json={
            "email": f"grp-peer-{uuid.uuid4().hex[:8]}@example.com", "display_name": "同事",
        }).json()["access_token"]
        peer_headers = {"Authorization": f"Bearer {peer_token}"}
        peer = client.get("/api/v1/me", headers=peer_headers).json()["principal_id"]
        peer_headers["X-Tenant-Id"] = tenant_id
        assert client.post("/api/v1/tenants/members", headers=headers, json={
            "principal_id": peer, "role": "member",
        }).status_code == 201
        assert client.post(f"/api/v1/groups/{group_id}/members", headers=headers, json={
            "principal_id": peer,
        }).status_code == 201
        container = app.state.container
        received_events: list[dict] = []
        sub_gen = container.event_bus.subscribe_run(tenant_id, f"group:{group_id}", poll_timeout=0.3)

        ready = threading.Event()

        async def _listen() -> None:
            deadline = time.monotonic() + 3.0
            async for raw in sub_gen:
                ready.set()
                if raw is not None:
                    received_events.append(json.loads(raw))
                    if len(received_events) >= 3:
                        break
                if time.monotonic() > deadline:
                    break

        t = threading.Thread(target=lambda: asyncio.run(_listen()), daemon=True)
        t.start()
        assert ready.wait(timeout=2.0)

        # Human adds 👍
        rx1 = client.post(
            f"/api/v1/groups/{group_id}/messages/{node1}/reactions",
            json={"emoji": "👍", "action": "add"},
            headers=headers,
        )
        assert rx1.status_code == 200, rx1.text
        assert rx1.json()["reactions"][0]["emoji"] == "👍"
        assert rx1.json()["reactions"][0]["count"] == 1
        assert rx1.json()["reactions"][0]["reacted_by_me"] is True

        peer_rx = client.post(
            f"/api/v1/groups/{group_id}/messages/{node1}/reactions",
            json={"emoji": "👍", "action": "add"},
            headers=peer_headers,
        )
        assert peer_rx.status_code == 200
        reaction = peer_rx.json()["reactions"][0]
        assert reaction["count"] == 2
        assert {(r["kind"], r["id"]) for r in reaction["reactors"]} == {("user", principal_id), ("user", peer)}

        # The first member's toggle leaves their colleague's reaction untouched.
        rx_toggle = client.post(
            f"/api/v1/groups/{group_id}/messages/{node1}/reactions",
            json={"emoji": "👍", "action": "toggle"},
            headers=headers,
        )
        assert rx_toggle.status_code == 200, rx_toggle.text
        assert rx_toggle.json()["action"] == "remove"
        assert rx_toggle.json()["reactions"][0]["count"] == 1
        assert rx_toggle.json()["reactions"][0]["reacted_by_me"] is False
        assert rx_toggle.json()["reactions"][0]["reactors"][0]["id"] == peer

        t.join(timeout=2.0)
        assert any(e.get("type") == "reaction_updated" and e.get("node_id") == node1 for e in received_events)

        # Verify reactions did NOT create extra messages or trigger any group tasks
        msgs_after = client.get(f"/api/v1/groups/{group_id}/messages", headers=headers).json()
        assert len(msgs_after) == 2
        tasks_after = client.get(f"/api/v1/groups/{group_id}/tasks", headers=headers).json()
        assert len(tasks_after) == 0

        assert "直接回应当前消息" in COMMON_GROUP_COLLAB_PRINCIPLE
        assert "不主动介绍身份" in COMMON_GROUP_COLLAB_PRINCIPLE
        assert "保持沉默" in COMMON_GROUP_COLLAB_PRINCIPLE
        assert "独立执行会话" in COMMON_GROUP_COLLAB_PRINCIPLE
        assert "受理和结果由平台自动汇报" in COMMON_GROUP_COLLAB_PRINCIPLE
