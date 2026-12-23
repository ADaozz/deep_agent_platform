"""Real-world enterprise business scenario E2E test suite.

Covers 8 realistic multi-user & multi-tenant workflows against real PostgreSQL (RLS),
MinIO object storage, and FastAPI Control Plane:
1. Employee onboarding, role promotion/demotion, and offboarding revocation propagation.
2. Library file scoping, `participated` / `owner_principal_id` semantics, and `conversation_id` document tracing.
3. Group chat access control, invite link join, reactions, quoted replies, and non-member isolation.
4. Budget tiered approval workflow (condition branching, auto-pass vs human approval, form values,
   DOCX artifact generation, rejection, and duplicate approval re-entry protection).
5. Personal vs Organization vs Project workflow visibility & RBAC enforcement (viewer vs editor vs non-member).
6. Private conversation isolation (even org_owner cannot read member's private chat) & branch graph checks.
7. Authentication security boundaries (weak password, invalid email, case-insensitive duplicate email,
   forged/expired JWT, deactivated principal).
8. Full cross-tenant resource matrix penetration test across conversations, files, groups, workflows,
   projects, credentials, and attention center.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from apps.api.composition import PlatformContainer, build_container
from apps.api.main import create_app


@pytest.fixture(scope="module")
def env() -> tuple[PlatformContainer, TestClient]:
    container = build_container()
    app = create_app(container)
    with TestClient(app) as client:
        yield container, client


def _h(token: str, tenant_id: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if tenant_id:
        headers["X-Tenant-Id"] = tenant_id
    return headers


def _register_user(client: TestClient, prefix: str, display_name: str, password: str = "SecurePass123!") -> dict[str, Any]:
    email = f"{prefix}-{uuid.uuid4().hex[:8]}@corp.local"
    r = client.post("/api/v1/auth/register", json={"email": email, "password": password, "display_name": display_name})
    assert r.status_code == 201, r.text
    token = r.json()["access_token"]
    me = client.get("/api/v1/me", headers=_h(token))
    assert me.status_code == 200, me.text
    me_data = me.json()
    personal = me_data["memberships"][0]
    return {
        "email": email,
        "password": password,
        "token": token,
        "principal_id": me_data["principal_id"],
        "display_name": display_name,
        "personal_tenant_id": personal["tenant_id"],
        "personal_workspace_id": personal["workspace_id"],
    }


def _create_org(client: TestClient, owner: dict[str, Any], name: str) -> dict[str, str]:
    slug = f"org-{uuid.uuid4().hex[:8]}"
    r = client.post("/api/v1/tenants", headers=_h(owner["token"]), json={"name": name, "slug": slug})
    assert r.status_code == 201, r.text
    return {"tenant_id": r.json()["tenant_id"], "workspace_id": r.json()["personal_workspace_id"], "slug": slug}


def _add_org_member(client: TestClient, admin: dict[str, Any], org_id: str, user: dict[str, Any], role: str = "member") -> str:
    r = client.post(
        "/api/v1/tenants/members",
        headers=_h(admin["token"], org_id),
        json={"email": user["email"], "role": role},
    )
    assert r.status_code == 201, r.text
    return r.json()["personal_workspace_id"]


# ---------------------------------------------------------------------------
# Scenario 1: Onboarding -> Role Change -> Offboarding Revocation Propagation
# ---------------------------------------------------------------------------
def test_scenario_1_onboarding_role_change_and_offboarding_revocation(env: tuple[PlatformContainer, TestClient]) -> None:
    _, client = env
    owner = _register_user(client, "s1-owner", "陈总")
    emp = _register_user(client, "s1-emp", "林新人")
    org = _create_org(client, owner, "星河科技研发部")
    org_id = org["tenant_id"]

    # 1. Before onboarding: employee cannot enter org space
    assert client.get("/api/v1/groups", headers=_h(emp["token"], org_id)).status_code == 403

    # 2. Onboard employee as member
    emp_org_ws = _add_org_member(client, owner, org_id, emp, role="member")
    assert emp_org_ws

    # Employee creates a personal file in personal space (must survive offboarding!)
    pfile = client.post(
        "/api/v1/files/uploads",
        headers=_h(emp["token"], emp["personal_tenant_id"]),
        data={"workspace_id": emp["personal_workspace_id"]},
        files={"file": ("personal_notes.txt", b"my private career notes", "text/plain")},
    )
    assert pfile.status_code == 201, pfile.text
    pfile_id = pfile.json()["file_id"]

    # Owner creates an org group and adds employee
    grp = client.post(
        "/api/v1/groups",
        headers=_h(owner["token"], org_id),
        json={"name": "研发全员群", "scope": "organization"},
    )
    assert grp.status_code == 201, grp.text
    gid = grp.json()["group_id"]
    assert client.post(
        f"/api/v1/groups/{gid}/members",
        headers=_h(owner["token"], org_id),
        json={"principal_id": emp["principal_id"], "role": "member"},
    ).status_code == 201

    # Employee can post in org group
    post_ok = client.post(
        f"/api/v1/groups/{gid}/messages",
        headers=_h(emp["token"], org_id),
        json={"content": "入职报到！", "trigger_agents": False},
    )
    assert post_ok.status_code == 201

    # 3. Promote to org_admin, then demote back to member
    prom = client.patch(
        f"/api/v1/tenants/members/{emp['principal_id']}",
        headers=_h(owner["token"], org_id),
        json={"role": "org_admin"},
    )
    assert prom.status_code == 200 and prom.json()["role"] == "org_admin"
    dem = client.patch(
        f"/api/v1/tenants/members/{emp['principal_id']}",
        headers=_h(owner["token"], org_id),
        json={"role": "member"},
    )
    assert dem.status_code == 200 and dem.json()["role"] == "member"

    # 4. Offboard employee -> immediate revocation across org endpoints
    rem = client.delete(f"/api/v1/tenants/members/{emp['principal_id']}", headers=_h(owner["token"], org_id))
    assert rem.status_code == 204, rem.text

    for path in (f"/api/v1/groups/{gid}/messages", "/api/v1/groups", "/api/v1/workflows", "/api/v1/files"):
        assert client.get(path, headers=_h(emp["token"], org_id)).status_code == 403, f"Offboarded user accessed {path}"
    assert client.post(
        f"/api/v1/groups/{gid}/messages",
        headers=_h(emp["token"], org_id),
        json={"content": "离职后尝试发言", "trigger_agents": False},
    ).status_code == 403

    # Personal space remains completely intact
    me_after = client.get("/api/v1/me", headers=_h(emp["token"])).json()
    assert all(m["tenant_id"] != org_id for m in me_after["memberships"])
    dl = client.get(f"/api/v1/files/{pfile_id}/content", headers=_h(emp["token"], emp["personal_tenant_id"]))
    assert dl.status_code == 200 and dl.content == b"my private career notes"


# ---------------------------------------------------------------------------
# Scenario 2: Library Scoping (`participated`, `owner_principal_id`, `conversation_id`)
# ---------------------------------------------------------------------------
def test_scenario_2_library_filters_conversation_docs_and_isolation(env: tuple[PlatformContainer, TestClient]) -> None:
    _, client = env
    alice = _register_user(client, "s2-alice", "Alice")
    bob = _register_user(client, "s2-bob", "Bob")
    outsider = _register_user(client, "s2-outsider", "Outsider")
    org = _create_org(client, alice, "文档协同空间")
    org_id = org["tenant_id"]
    _add_org_member(client, alice, org_id, bob, role="member")

    # Create a team workspace so both Alice and Bob can see shared files in the workspace
    team_ws_res = client.post("/api/v1/workspaces", headers=_h(alice["token"], org_id), json={"name": "共享资料区"})
    assert team_ws_res.status_code == 201, team_ws_res.text
    team_ws_id = team_ws_res.json()["workspace_id"]

    # Alice uploads two files into team workspace: one unused, one attached in a group chat
    f_unused = client.post(
        "/api/v1/files/uploads",
        headers=_h(alice["token"], org_id),
        data={"workspace_id": team_ws_id},
        files={"file": ("unused_draft.md", b"# Draft only", "text/markdown")},
    )
    assert f_unused.status_code == 201, f_unused.text
    f_unused_id = f_unused.json()["file_id"]

    f_shared = client.post(
        "/api/v1/files/uploads",
        headers=_h(alice["token"], org_id),
        data={"workspace_id": team_ws_id},
        files={"file": ("q4_design.md", b"# Q4 Architecture Spec", "text/markdown")},
    )
    assert f_shared.status_code == 201, f_shared.text
    f_shared_id = f_shared.json()["file_id"]

    # Create a group with Alice & Bob, and Alice sends a message attaching f_shared
    grp = client.post(
        "/api/v1/groups",
        headers=_h(alice["token"], org_id),
        json={"name": "架构评审群", "scope": "organization"},
    )
    assert grp.status_code == 201, grp.text
    gid = grp.json()["group_id"]
    group_conv_id = grp.json()["conversation_id"]
    assert client.post(
        f"/api/v1/groups/{gid}/members",
        headers=_h(alice["token"], org_id),
        json={"principal_id": bob["principal_id"], "role": "member"},
    ).status_code == 201

    msg = client.post(
        f"/api/v1/groups/{gid}/messages",
        headers=_h(alice["token"], org_id),
        json={"content": "请审阅这份架构设计文档", "attachment_ids": [f_shared_id], "trigger_agents": False},
    )
    assert msg.status_code == 201, msg.text

    # 1. Verify Alice's view of team workspace files
    alice_files = {
        f["file_id"]: f
        for f in client.get("/api/v1/files", headers=_h(alice["token"], org_id), params={"workspace_id": team_ws_id}).json()
    }
    assert alice_files[f_unused_id]["owner_principal_id"] == alice["principal_id"]
    assert alice_files[f_unused_id]["participated"] is False
    assert alice_files[f_shared_id]["owner_principal_id"] == alice["principal_id"]
    assert alice_files[f_shared_id]["participated"] is True

    # 2. Verify Bob's view: Bob didn't upload f_shared, but DID participate in the group chat!
    bob_files = {
        f["file_id"]: f
        for f in client.get("/api/v1/files", headers=_h(bob["token"], org_id), params={"workspace_id": team_ws_id}).json()
    }
    assert bob_files[f_shared_id]["owner_principal_id"] == alice["principal_id"]  # Not uploaded by Bob
    assert bob_files[f_shared_id]["participated"] is True  # Participated by Bob!
    assert bob_files[f_unused_id]["participated"] is False

    # 3. Verify `conversation_id` filter ("看这个会话的文档") returns ONLY f_shared
    conv_docs = client.get(
        "/api/v1/files",
        headers=_h(bob["token"], org_id),
        params={"workspace_id": team_ws_id, "conversation_id": group_conv_id},
    ).json()
    assert [f["file_id"] for f in conv_docs] == [f_shared_id]

    # 4. Outsider cannot preview, chunk, download, or delete f_shared
    for suffix in ("content", "preview", "chunks"):
        assert client.get(
            f"/api/v1/files/{f_shared_id}/{suffix}",
            headers=_h(outsider["token"], outsider["personal_tenant_id"]),
        ).status_code in (403, 404)
    assert client.delete(
        f"/api/v1/files/{f_shared_id}",
        headers=_h(outsider["token"], outsider["personal_tenant_id"]),
    ).status_code in (403, 404)


# ---------------------------------------------------------------------------
# Scenario 3: Private Group Isolation, Invite Link Join, Reactions & Replies
# ---------------------------------------------------------------------------
def test_scenario_3_group_invite_reactions_and_non_member_isolation(env: tuple[PlatformContainer, TestClient]) -> None:
    _, client = env
    lead = _register_user(client, "s3-lead", "周组长")
    dev = _register_user(client, "s3-dev", "吴开发")
    org = _create_org(client, lead, "安全协作组织")
    org_id = org["tenant_id"]
    _add_org_member(client, lead, org_id, dev, role="member")

    # Lead creates a restricted group without adding dev
    grp = client.post(
        "/api/v1/groups",
        headers=_h(lead["token"], org_id),
        json={"name": "核心架构保密群", "scope": "organization"},
    )
    assert grp.status_code == 201, grp.text
    gid = grp.json()["group_id"]

    m0 = client.post(
        f"/api/v1/groups/{gid}/messages",
        headers=_h(lead["token"], org_id),
        json={"content": "核心方案 v1：仅群成员可见", "trigger_agents": False},
    )
    assert m0.status_code == 201
    m0_id = m0.json()["message"]["node_id"]

    # Non-member dev in SAME org must NOT see or post to this group
    assert client.get(f"/api/v1/groups/{gid}/messages", headers=_h(dev["token"], org_id)).status_code in (403, 404)
    assert client.post(
        f"/api/v1/groups/{gid}/messages",
        headers=_h(dev["token"], org_id),
        json={"content": "未入群偷发", "trigger_agents": False},
    ).status_code in (403, 404)

    # Lead generates an invite link; dev previews and accepts it
    inv = client.post(
        f"/api/v1/groups/{gid}/invites",
        headers=_h(lead["token"], org_id),
        json={"expires_in_hours": 24, "max_uses": 5},
    )
    assert inv.status_code == 201, inv.text
    inv_token = inv.json()["token"]

    preview = client.get(f"/api/v1/groups/invites/{inv_token}", headers=_h(dev["token"]))
    assert preview.status_code == 200, preview.text
    assert preview.json()["group_id"] == gid
    assert preview.json()["can_join"] is True

    acc = client.post(f"/api/v1/groups/invites/{inv_token}/accept", headers=_h(dev["token"]))
    assert acc.status_code == 200, acc.text
    assert acc.json()["joined"] is True

    # Now dev can read history, react with emoji, and post a quoted reply
    msgs = client.get(f"/api/v1/groups/{gid}/messages", headers=_h(dev["token"], org_id)).json()
    assert any(m["node_id"] == m0_id for m in msgs)

    react_add = client.post(
        f"/api/v1/groups/{gid}/messages/{m0_id}/reactions",
        headers=_h(dev["token"], org_id),
        json={"emoji": "👍"},
    )
    assert react_add.status_code == 200, react_add.text
    add_reactions = react_add.json().get("reactions", [])
    assert any(r["emoji"] == "👍" and r["count"] == 1 for r in add_reactions)

    reply = client.post(
        f"/api/v1/groups/{gid}/messages",
        headers=_h(dev["token"], org_id),
        json={"content": "> 核心方案 v1\n\n@周组长 已确认并开始排期", "reply_to_node_id": m0_id, "trigger_agents": False},
    )
    assert reply.status_code == 201 and reply.json()["message"]["reply_to_node_id"] == m0_id

    react_del = client.request(
        "DELETE",
        f"/api/v1/groups/{gid}/messages/{m0_id}/reactions",
        headers=_h(dev["token"], org_id),
        params={"emoji": "👍"},
    )
    assert react_del.status_code == 200
    del_reactions = react_del.json().get("reactions", [])
    assert not any(r["emoji"] == "👍" for r in del_reactions)


# ---------------------------------------------------------------------------
# Scenario 4: Tiered Budget Approval Workflow (Branching, DOCX, Rejection, Re-entry Guard)
# ---------------------------------------------------------------------------
def test_scenario_4_budget_tiered_approval_workflow_and_docx_output(env: tuple[PlatformContainer, TestClient]) -> None:
    _, client = env
    finance_owner = _register_user(client, "s4-owner", "财务总监")
    approver = _register_user(client, "s4-approver", "风控审批人")
    requester = _register_user(client, "s4-req", "采购专员")
    org = _create_org(client, finance_owner, "财务审批中心")
    org_id = org["tenant_id"]
    _add_org_member(client, finance_owner, org_id, approver, role="org_admin")
    _add_org_member(client, finance_owner, org_id, requester, role="member")

    dsl = {
        "schema_version": "1.0",
        "name": "预算分级审批流",
        "description": "5万元以下自动放行，5万元及以上走人工审批并生成Word审批单",
        "inputs": {
            "item": {"type": "string", "required": True, "default": "服务器采购"},
            "amount": {"type": "number", "required": True, "default": 10000},
        },
        "nodes": [
            {"id": "inp", "type": "input", "title": "提交预算申请"},
            {"id": "cond", "type": "condition", "title": "金额分级判断", "expression": "inputs.amount >= 50000"},
            {"id": "auto_out", "type": "output", "title": "小额自动放行单", "artifact_type": "text"},
            {"id": "high_rev", "type": "human_review", "title": "大额财务审批", "review_prompt": "金额达到或超过 50,000 元，请核准预算科目"},
            {"id": "high_out", "type": "output", "title": "生成正式审批单", "artifact_type": "docx", "artifact_filename": "budget_approval"},
        ],
        "edges": [
            {"source": "inp", "target": "cond"},
            {"source": "cond", "target": "high_rev", "condition_label": "true"},
            {"source": "cond", "target": "auto_out", "condition_label": "false"},
            {"source": "high_rev", "target": "high_out"},
        ],
    }

    # Create a shared team workspace for the finance org so generated approval DOCX is accessible by all org members
    team_ws = client.post("/api/v1/workspaces", headers=_h(finance_owner["token"], org_id), json={"name": "财务共享工作区"})
    assert team_ws.status_code == 201, team_ws.text
    team_ws_id = team_ws.json()["workspace_id"]

    wf = client.post(
        "/api/v1/workflows",
        headers=_h(finance_owner["token"], org_id),
        json={"workspace_id": team_ws_id, "visibility": "tenant", "dsl": dsl},
    )
    assert wf.status_code == 201, wf.text
    wf_id = wf.json()["workflow_id"]
    pub = client.post(f"/api/v1/workflows/{wf_id}/publish", headers=_h(finance_owner["token"], org_id), json={"name": "v1.0"})
    assert pub.status_code == 201
    v1_id = pub.json()["version_id"]

    # 4A. Low amount (12,000): auto-passes without human approval
    low_run = client.post(
        f"/api/v1/workflows/{wf_id}/runs",
        headers=_h(requester["token"], org_id),
        json={"version_id": v1_id, "trigger_type": "manual", "inputs": {"item": "办公耗材", "amount": 12000}, "execute_inline": True},
    )
    assert low_run.status_code == 201, low_run.text
    assert low_run.json()["status"] == "COMPLETED"
    low_nodes = {n["node_id"]: n["status"] for n in low_run.json()["nodes"]}
    assert low_nodes["auto_out"] == "COMPLETED"
    assert low_nodes["high_rev"] == "SKIPPED"
    assert low_nodes["high_out"] == "SKIPPED"

    # 4B. High amount (88,000): pauses -> approver approves with budget_code -> generates valid DOCX artifact
    high_run = client.post(
        f"/api/v1/workflows/{wf_id}/runs",
        headers=_h(requester["token"], org_id),
        json={"version_id": v1_id, "trigger_type": "manual", "inputs": {"item": "GPU 集群扩容", "amount": 88000}, "execute_inline": True},
    )
    assert high_run.status_code == 201, high_run.text
    assert high_run.json()["status"] == "WAITING_APPROVAL"
    high_run_id = high_run.json()["workflow_run_id"]

    approved = client.post(
        f"/api/v1/workflow-runs/{high_run_id}/nodes/high_rev/respond",
        headers=_h(approver["token"], org_id),
        json={
            "approved": True,
            "values": {"budget_code": "FIN-2026-Q4"},
            "comment": "已核对年度预算，准予采购",
            "execute_inline": True,
        },
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "COMPLETED"
    high_nodes = {n["node_id"]: n for n in approved.json()["nodes"]}
    assert high_nodes["auto_out"]["status"] == "SKIPPED"
    assert high_nodes["high_rev"]["status"] == "COMPLETED"
    assert high_nodes["high_out"]["status"] == "COMPLETED"

    docx_file_id = high_nodes["high_out"]["output_data"]["file_id"]
    for user in (requester, approver, finance_owner):
        docx_resp = client.get(f"/api/v1/files/{docx_file_id}/content", headers=_h(user["token"], org_id))
        assert docx_resp.status_code == 200, f"{user['display_name']} failed to download approval docx"
        assert docx_resp.content[:4] == b"PK\x03\x04", "Generated DOCX artifact is not a valid ZIP/OOXML file"

    # Duplicate approval on an already-completed node must be rejected (idempotency / state-machine guard)
    dup_resp = client.post(
        f"/api/v1/workflow-runs/{high_run_id}/nodes/high_rev/respond",
        headers=_h(approver["token"], org_id),
        json={"approved": True, "comment": "重复提交"},
    )
    assert dup_resp.status_code in (400, 409, 422), f"Duplicate approval should fail, got {dup_resp.status_code}"

    # 4C. High amount rejected -> CANCELLED, and cannot be revived by second approval
    rej_run = client.post(
        f"/api/v1/workflows/{wf_id}/runs",
        headers=_h(requester["token"], org_id),
        json={"version_id": v1_id, "trigger_type": "manual", "inputs": {"item": "未立项采购", "amount": 95000}, "execute_inline": True},
    )
    assert rej_run.status_code == 201
    rej_run_id = rej_run.json()["workflow_run_id"]

    rejected = client.post(
        f"/api/v1/workflow-runs/{rej_run_id}/nodes/high_rev/respond",
        headers=_h(finance_owner["token"], org_id),
        json={"approved": False, "reason": "未走立项流程，驳回", "execute_inline": True},
    )
    assert rejected.status_code == 200 and rejected.json()["status"] == "CANCELLED"

    revive = client.post(
        f"/api/v1/workflow-runs/{rej_run_id}/nodes/high_rev/respond",
        headers=_h(approver["token"], org_id),
        json={"approved": True, "comment": "尝试复活已驳回流程"},
    )
    assert revive.status_code in (400, 409, 422)


# ---------------------------------------------------------------------------
# Scenario 5: Personal vs Tenant vs Project Workflow Visibility & RBAC
# ---------------------------------------------------------------------------
def test_scenario_5_workflow_visibility_and_project_rbac(env: tuple[PlatformContainer, TestClient]) -> None:
    _, client = env
    owner = _register_user(client, "s5-owner", "项目负责人")
    viewer = _register_user(client, "s5-viewer", "只读成员")
    other = _register_user(client, "s5-other", "同组织非项目成员")
    org = _create_org(client, owner, "权限矩阵组织")
    org_id = org["tenant_id"]
    _add_org_member(client, owner, org_id, viewer, role="member")
    _add_org_member(client, owner, org_id, other, role="member")

    simple_dsl = lambda name: {
        "schema_version": "1.0",
        "name": name,
        "inputs": {},
        "nodes": [
            {"id": "inp", "type": "input", "title": "开始"},
            {"id": "out", "type": "output", "title": "结束", "artifact_type": "text"},
        ],
        "edges": [{"source": "inp", "target": "out"}],
    }

    # 1. Personal workflow owned by `owner`: invisible & unrunnable by `other`
    wf_personal = client.post(
        "/api/v1/workflows",
        headers=_h(owner["token"], org_id),
        json={"workspace_id": org["workspace_id"], "visibility": "personal", "dsl": simple_dsl("个人私有流")},
    )
    assert wf_personal.status_code == 201, wf_personal.text
    wf_p_id = wf_personal.json()["workflow_id"]

    other_wfs = client.get("/api/v1/workflows", headers=_h(other["token"], org_id)).json()
    assert all(w["workflow_id"] != wf_p_id for w in other_wfs)
    assert client.get(f"/api/v1/workflows/{wf_p_id}", headers=_h(other["token"], org_id)).status_code in (403, 404)

    # 2. Tenant workflow: visible to `other`, but `other` (member) cannot edit/archive/publish owner's tenant workflow
    wf_tenant = client.post(
        "/api/v1/workflows",
        headers=_h(owner["token"], org_id),
        json={"workspace_id": org["workspace_id"], "visibility": "tenant", "dsl": simple_dsl("组织标准流")},
    )
    assert wf_tenant.status_code == 201
    wf_t_id = wf_tenant.json()["workflow_id"]
    assert client.post(f"/api/v1/workflows/{wf_t_id}/publish", headers=_h(owner["token"], org_id)).status_code == 201

    assert client.patch(
        f"/api/v1/workflows/{wf_t_id}/draft",
        headers=_h(other["token"], org_id),
        json={"operations": [{"op": "set_metadata", "name": "恶意篡改名"}]},
    ).status_code == 403
    assert client.post(
        f"/api/v1/workflows/{wf_t_id}/archive",
        headers=_h(other["token"], org_id),
        json={"archived": True},
    ).status_code == 403

    # 3. Project workflow: only project members can see; `viewer` cannot edit; non-project `other` cannot see
    proj = client.post(
        "/api/v1/projects",
        headers=_h(owner["token"], org_id),
        json={"workspace_id": org["workspace_id"], "name": "绝密项目 Alpha", "description": "仅项目成员可见"},
    )
    assert proj.status_code == 201, proj.text
    pid = proj.json()["project_id"]

    add_v = client.post(
        f"/api/v1/projects/{pid}/members",
        headers=_h(owner["token"], org_id),
        json={"principal_id": viewer["principal_id"], "role": "viewer"},
    )
    assert add_v.status_code == 201, add_v.text

    wf_proj = client.post(
        "/api/v1/workflows",
        headers=_h(owner["token"], org_id),
        json={
            "workspace_id": org["workspace_id"],
            "visibility": "project",
            "project_id": pid,
            "dsl": simple_dsl("Alpha 项目专用流"),
        },
    )
    assert wf_proj.status_code == 201, wf_proj.text
    wf_proj_id = wf_proj.json()["workflow_id"]

    # Viewer can read project workflow, cannot mutate draft
    assert client.get(f"/api/v1/workflows/{wf_proj_id}", headers=_h(viewer["token"], org_id)).status_code == 200
    assert client.patch(
        f"/api/v1/workflows/{wf_proj_id}/draft",
        headers=_h(viewer["token"], org_id),
        json={"operations": [{"op": "set_metadata", "name": "只读成员尝试修改"}]},
    ).status_code == 403

    # Non-project org member cannot even see the project workflow
    assert client.get(f"/api/v1/workflows/{wf_proj_id}", headers=_h(other["token"], org_id)).status_code in (403, 404)


# ---------------------------------------------------------------------------
# Scenario 6: Private Chat Confidentiality (Even Org Owner Cannot Read Member Chat)
# ---------------------------------------------------------------------------
def test_scenario_6_private_conversation_isolation_within_same_org(env: tuple[PlatformContainer, TestClient]) -> None:
    _, client = env
    owner = _register_user(client, "s6-owner", "组织所有者")
    member = _register_user(client, "s6-member", "普通员工")
    org = _create_org(client, owner, "隐私红线组织")
    org_id = org["tenant_id"]
    member_ws = _add_org_member(client, owner, org_id, member, role="member")

    conv = client.post(
        "/api/v1/conversations",
        headers=_h(member["token"], org_id),
        json={"workspace_id": member_ws, "title": "我的私密草稿对话"},
    )
    assert conv.status_code == 201, conv.text
    cid = conv.json()["conversation_id"]
    bid = conv.json()["default_branch_id"]

    # Even org_owner MUST NOT see or access member's private conversation or branch messages
    owner_convs = client.get("/api/v1/conversations", headers=_h(owner["token"], org_id)).json()
    assert all(c["conversation_id"] != cid for c in owner_convs)
    assert client.get(f"/api/v1/conversations/{cid}", headers=_h(owner["token"], org_id)).status_code in (403, 404)
    assert client.get(f"/api/v1/branches/{bid}/messages", headers=_h(owner["token"], org_id)).status_code in (403, 404)
    assert client.delete(f"/api/v1/conversations/{cid}", headers=_h(owner["token"], org_id)).status_code in (403, 404)


# ---------------------------------------------------------------------------
# Scenario 7: Authentication Security Boundaries
# ---------------------------------------------------------------------------
def test_scenario_7_auth_security_boundaries(env: tuple[PlatformContainer, TestClient]) -> None:
    container, client = env
    # Weak password (<8 chars)
    assert client.post(
        "/api/v1/auth/register",
        json={"email": f"weak-{uuid.uuid4().hex[:6]}@corp.local", "password": "123", "display_name": "Weak"},
    ).status_code == 422

    # Invalid email format
    assert client.post(
        "/api/v1/auth/register",
        json={"email": "not-an-email", "password": "StrongPassword123!", "display_name": "BadEmail"},
    ).status_code == 422

    # Case-insensitive & whitespace duplicate email registration -> 409
    u = _register_user(client, "s7-user", "正常用户")
    assert client.post(
        "/api/v1/auth/register",
        json={"email": f"  {u['email'].upper()}  ", "password": "AnotherPassword123!", "display_name": "Dup"},
    ).status_code == 409

    # Missing bearer token -> 401
    assert client.get("/api/v1/me").status_code == 401

    # Forged JWT (wrong secret) -> 401
    cfg = container.settings
    now = datetime.now(UTC)
    forged = jwt.encode(
        {
            "sub": f"local:{u['email']}",
            "email": u["email"],
            "name": u["display_name"],
            "iss": cfg.oidc_issuer,
            "aud": cfg.oidc_audience,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(hours=1)).timestamp()),
        },
        "wrong-signing-secret-attacker-padding-32b",
        algorithm="HS256",
    )
    assert client.get("/api/v1/me", headers=_h(forged)).status_code == 401

    # Expired JWT -> 401
    expired = jwt.encode(
        {
            "sub": f"local:{u['email']}",
            "email": u["email"],
            "name": u["display_name"],
            "iss": cfg.oidc_issuer,
            "aud": cfg.oidc_audience,
            "iat": int((now - timedelta(hours=2)).timestamp()),
            "exp": int((now - timedelta(minutes=5)).timestamp()),
        },
        cfg.resolved_oidc_hmac_secret(),
        algorithm="HS256",
    )
    assert client.get("/api/v1/me", headers=_h(expired)).status_code == 401

    # Deactivated account -> both existing JWT and password login fail with 401
    with container.db.unscoped_transaction() as conn:
        conn.execute(
            text("UPDATE identity.users SET is_active = FALSE WHERE principal_id = :pid"),
            {"pid": u["principal_id"]},
        )
    assert client.get("/api/v1/me", headers=_h(u["token"])).status_code == 401
    assert client.post("/api/v1/auth/login", json={"email": u["email"], "password": u["password"]}).status_code == 401


# ---------------------------------------------------------------------------
# Scenario 8: Full Cross-Tenant Resource Matrix Penetration Test
# ---------------------------------------------------------------------------
def test_scenario_8_cross_tenant_full_matrix_penetration(env: tuple[PlatformContainer, TestClient]) -> None:
    _, client = env
    tenant_a_user = _register_user(client, "s8-ta", "租户A管理员")
    tenant_b_user = _register_user(client, "s8-tb", "租户B攻击者")
    ta_id = tenant_a_user["personal_tenant_id"]
    ta_ws = tenant_a_user["personal_workspace_id"]
    tb_id = tenant_b_user["personal_tenant_id"]

    # Provision one of every major resource in Tenant A
    conv = client.post("/api/v1/conversations", headers=_h(tenant_a_user["token"], ta_id), json={"workspace_id": ta_ws, "title": "TA Conv"}).json()
    file_item = client.post(
        "/api/v1/files/uploads",
        headers=_h(tenant_a_user["token"], ta_id),
        data={"workspace_id": ta_ws},
        files={"file": ("ta_secret.txt", b"tenant A secret", "text/plain")},
    ).json()
    proj = client.post("/api/v1/projects", headers=_h(tenant_a_user["token"], ta_id), json={"workspace_id": ta_ws, "name": "TA Project"}).json()
    grp = client.post("/api/v1/groups", headers=_h(tenant_a_user["token"], ta_id), json={"name": "TA Group"}).json()
    wf = client.post(
        "/api/v1/workflows",
        headers=_h(tenant_a_user["token"], ta_id),
        json={
            "workspace_id": ta_ws,
            "dsl": {
                "schema_version": "1.0",
                "name": "TA WF",
                "inputs": {},
                "nodes": [
                    {"id": "i", "type": "input", "title": "i"},
                    {"id": "o", "type": "output", "title": "o", "artifact_type": "text"},
                ],
                "edges": [{"source": "i", "target": "o"}],
            },
        },
    ).json()

    # 1. Header spoofing (Tenant B token + X-Tenant-Id = Tenant A) -> 403 everywhere
    for path in (
        "/api/v1/conversations",
        "/api/v1/files",
        "/api/v1/projects",
        "/api/v1/groups",
        "/api/v1/workflows",
        "/api/v1/credentials",
        "/api/v1/attention",
        "/api/v1/tenants/members",
    ):
        resp = client.get(path, headers=_h(tenant_b_user["token"], ta_id))
        assert resp.status_code == 403, f"Header spoof succeeded on {path}: {resp.status_code}"

    # 2. Direct ID probing (Tenant B token + X-Tenant-Id = Tenant B + Tenant A IDs) -> 403/404 everywhere
    for path in (
        f"/api/v1/conversations/{conv['conversation_id']}",
        f"/api/v1/branches/{conv['default_branch_id']}/messages",
        f"/api/v1/files/{file_item['file_id']}/content",
        f"/api/v1/files/{file_item['file_id']}/chunks",
        f"/api/v1/projects/{proj['project_id']}",
        f"/api/v1/groups/{grp['group_id']}",
        f"/api/v1/groups/{grp['group_id']}/messages",
        f"/api/v1/workflows/{wf['workflow_id']}",
    ):
        resp = client.get(path, headers=_h(tenant_b_user["token"], tb_id))
        assert resp.status_code in (403, 404), f"Direct ID probe leaked on {path}: {resp.status_code}"
