"""Sprint F2 backend integration tests:
1. F0/F1 closure: CLEANUP_PENDING excluded, unused expired connectors excluded, DB-persisted dismissals, OAuth PKCE.
2. Personal/Org spaces (`GET /api/v1/me` enriched), org shared knowledge spaces, project context & member revocation propagation.
3. Prepare/Commit branch convergence (Synthesis, Adopt, Apply), file conflict detection & resolution, and stale-head concurrency guard.
"""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import text

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.platform_core.domain.conversations import MessageNode
from packages.platform_core.domain.tenancy import TenantContext, TenantRole


def _login(client: TestClient, *, email: str, display_name: str) -> dict[str, str]:
    tok = client.post("/api/v1/auth/dev-token", json={"email": email, "display_name": display_name})
    assert tok.status_code == 200, tok.text
    token = tok.json()["access_token"]
    client.headers["Authorization"] = f"Bearer {token}"
    me = client.get("/api/v1/me")
    assert me.status_code == 200, me.text
    data = me.json()
    if data["memberships"]:
        tid = data["memberships"][0]["tenant_id"]
        ws_id = data["memberships"][0]["workspace_id"]
    else:
        created = client.post(
            "/api/v1/tenants",
            json={"name": f"{display_name} Personal", "slug": f"p-{uuid.uuid4().hex[:10]}"},
        )
        assert created.status_code == 201, created.text
        tid = created.json()["tenant_id"]
        ws_id = created.json()["personal_workspace_id"]
    client.headers["X-Tenant-Id"] = tid
    return {"principal_id": data["principal_id"], "tenant_id": tid, "workspace_id": ws_id, "token": token}


def test_f2_attention_hardening_and_oauth_pkce() -> None:
    container = build_container(PlatformSettings(knowledge_model_id=None))
    app = create_app(container)
    try:
        with TestClient(app) as client:
            user = _login(client, email=f"f2_att_{uuid.uuid4().hex[:8]}@example.com", display_name="Att Tester")
            conv_resp = client.post(
                "/api/v1/conversations",
                json={"workspace_id": user["workspace_id"], "title": "注意力回归"},
            )
            assert conv_resp.status_code == 201, conv_resp.text
            branch_id = conv_resp.json()["default_branch_id"]

            ctx = TenantContext(
                tenant_id=user["tenant_id"],
                principal_id=user["principal_id"],
                role=TenantRole.ORG_ADMIN,
            )
            # Insert a CLEANUP_PENDING run and a FAILED run directly on separate branches.
            fork_resp = client.post(
                f"/api/v1/branches/{branch_id}/forks",
                json={"node_id": "missing", "name": "x"},
            )
            assert fork_resp.status_code == 404  # empty branch

            run_cleanup = f"run_cln_{uuid.uuid4().hex[:12]}"
            run_failed = f"run_fld_{uuid.uuid4().hex[:12]}"
            with container.db.tenant_transaction(ctx) as conn:
                conn.execute(
                    text(
                        """
                        INSERT INTO runtime.runs (
                            run_id, tenant_id, principal_id, conversation_id, branch_id,
                            runtime_thread_id, status, model_id, permission_mode, prompt_text
                        )
                        SELECT :rid, tenant_id, :pid, conversation_id, branch_id,
                               runtime_thread_id, 'CLEANUP_PENDING', 'default', 'ask', 'test'
                        FROM conversation.branches WHERE branch_id = :bid
                        """
                    ),
                    {"rid": run_cleanup, "pid": user["principal_id"], "bid": branch_id},
                )

            # 1) CLEANUP_PENDING must NEVER appear in attention.
            att = client.get("/api/v1/attention")
            assert att.status_code == 200, att.text
            assert all(item["item_id"] != f"run:{run_cleanup}" for item in att.json())

            # 2) Add a FAILED run -> appears in attention; dismiss persists in DB; disappears immediately.
            with container.db.tenant_transaction(ctx) as conn:
                conn.execute(
                    text(
                        """
                        INSERT INTO runtime.runs (
                            run_id, tenant_id, principal_id, conversation_id, branch_id,
                            runtime_thread_id, status, model_id, permission_mode, prompt_text, created_at
                        )
                        SELECT :rid, tenant_id, :pid, conversation_id, branch_id,
                               runtime_thread_id, 'FAILED', 'default', 'ask', 'failed task', NOW() + INTERVAL '5 seconds'
                        FROM conversation.branches WHERE branch_id = :bid
                        """
                    ),
                    {"rid": run_failed, "pid": user["principal_id"], "bid": branch_id},
                )
            att2 = client.get("/api/v1/attention").json()
            failed_items = [i for i in att2 if i["item_id"] == f"run:{run_failed}"]
            assert len(failed_items) == 1
            assert failed_items[0]["tenant_id"] == user["tenant_id"]

            dis = client.post(f"/api/v1/attention/run:{run_failed}/dismiss")
            assert dis.status_code == 204
            att3 = client.get("/api/v1/attention").json()
            assert all(i["item_id"] != f"run:{run_failed}" for i in att3)

            # 3) OAuth PKCE S256 in start_oauth.
            defn = client.post(
                "/api/v1/connectors/definitions",
                json={
                    "slug": f"pkce-{uuid.uuid4().hex[:6]}",
                    "display_name": "PKCE Test",
                    "transport": "streamable_http",
                    "endpoint_url": "https://example.com/mcp",
                    "auth_type": "oauth",
                    "oauth_config": {
                        "authorize_url": "https://example.com/oauth/authorize",
                        "token_url": "https://example.com/oauth/token",
                        "client_id": "cid_pkce",
                    },
                },
            )
            assert defn.status_code == 201, defn.text
            inst = client.post(
                "/api/v1/connectors/installations",
                json={"definition_id": defn.json()["definition_id"], "scope": "personal", "auth_mode": "member_oauth"},
            )
            assert inst.status_code == 201, inst.text
            start = client.post(
                f"/api/v1/connectors/installations/{inst.json()['installation_id']}/oauth/start",
                json={"redirect_uri": "https://example.com/cb"},
            )
            assert start.status_code == 200, start.text
            payload = start.json()
            assert payload["code_challenge_method"] == "S256"
            assert "code_challenge=" in payload["authorize_url"]
            assert "code_challenge_method=S256" in payload["authorize_url"]
    finally:
        container.close()


def test_f2_spaces_org_shared_knowledge_project_inheritance_and_revocation() -> None:
    container = build_container(PlatformSettings(knowledge_model_id=None))
    app = create_app(container)
    try:
        with TestClient(app) as alice, TestClient(app) as bob:
            _login(alice, email=f"f2_alice_{uuid.uuid4().hex[:8]}@example.com", display_name="Alice")
            b = _login(bob, email=f"f2_bob_{uuid.uuid4().hex[:8]}@example.com", display_name="Bob")

            # Alice creates an Org space and invites Bob as member.
            org_resp = alice.post(
                "/api/v1/tenants",
                json={"name": "Acme Eng Org", "slug": f"org-{uuid.uuid4().hex[:8]}"},
            )
            assert org_resp.status_code == 201, org_resp.text
            org_id = org_resp.json()["tenant_id"]
            alice.headers["X-Tenant-Id"] = org_id

            add_mem = alice.post(
                "/api/v1/tenants/members",
                json={"principal_id": b["principal_id"], "role": "member"},
            )
            assert add_mem.status_code == 201, add_mem.text

            # Bob's /api/v1/me lists BOTH his personal space and Acme Eng Org with workspace_id & tenant_name.
            bob_me = bob.get("/api/v1/me").json()
            org_entry = next((m for m in bob_me["memberships"] if m["tenant_id"] == org_id), None)
            assert org_entry is not None
            assert org_entry["tenant_name"] == "Acme Eng Org"
            assert org_entry["workspace_id"]

            # Alice creates a team workspace + project + org-shared knowledge space.
            tws = alice.post("/api/v1/workspaces", json={"name": "Engineering Team"}).json()
            proj = alice.post(
                "/api/v1/projects",
                json={"workspace_id": tws["workspace_id"], "name": "Q4 架构升级"},
            )
            assert proj.status_code == 201, proj.text
            project_id = proj.json()["project_id"]

            # Add Bob to the project as editor.
            pm = alice.post(
                f"/api/v1/projects/{project_id}/members",
                json={"principal_id": b["principal_id"], "role": "editor"},
            )
            assert pm.status_code == 201, pm.text

            # Alice creates an organization-shared knowledge space and uploads a doc.
            sp = alice.post(
                "/api/v1/knowledge/spaces",
                json={"name": "组织研发规范", "visibility": "tenant"},
            )
            assert sp.status_code == 201, sp.text
            space_id = sp.json()["space_id"]
            assert sp.json()["visibility"] == "tenant"

            # Bind org-shared knowledge space to the project.
            bind = alice.put(f"/api/v1/knowledge/projects/{project_id}/spaces/{space_id}")
            assert bind.status_code == 204, bind.text

            # Upload a file into the org-shared space & attach a file to the project.
            up = alice.post(
                f"/api/v1/knowledge/spaces/{space_id}/uploads",
                data={"workspace_id": tws["workspace_id"]},
                files={"file": ("arch_spec.md", b"# Spec\nService timeout MUST be 15 seconds.\n", "text/markdown")},
            )
            assert up.status_code == 201, up.text
            file_id = up.json()["file_id"]
            att_proj = alice.put(f"/api/v1/projects/{project_id}/files/{file_id}")
            assert att_proj.status_code == 204, att_proj.text

            # Bob switches to Acme Eng Org -> sees the org-shared space, project files, and can retrieve org-shared chunks.
            bob.headers["X-Tenant-Id"] = org_id
            bob_spaces = bob.get("/api/v1/knowledge/spaces").json()
            assert any(s["space_id"] == space_id and s["visibility"] == "tenant" for s in bob_spaces)
            bob_docs = bob.get(f"/api/v1/knowledge/spaces/{space_id}/files").json()
            assert any(d["file_id"] == file_id and d["state"] == "ready" for d in bob_docs), bob_docs
            bob_ctx = container.identity_service.worker_context(b["principal_id"], org_id)
            bob_hits = container.knowledge_service.index.passages(bob_ctx, space_id, exact="15 seconds")
            assert len(bob_hits) == 1 and bob_hits[0]["file_id"] == file_id
            bob_proj_files = bob.get(f"/api/v1/projects/{project_id}/files").json()
            assert any(f["file_id"] == file_id for f in bob_proj_files)

            bob_mem = bob.post(
                "/api/v1/memories",
                json={
                    "scope": "project",
                    "project_id": project_id,
                    "kind": "decision",
                    "memory_key": "timeout_policy",
                    "content": "服务超时统一设置为 15 秒",
                },
            )
            assert bob_mem.status_code == 201, bob_mem.text
            bob_mem_id = bob_mem.json()["memory_id"]

            # Bob creates a conversation inside the project with default model_id (regression test for self._models).
            bob_conv = bob.post(
                "/api/v1/conversations",
                json={"workspace_id": tws["workspace_id"], "project_id": project_id, "title": "项目回归验证"},
            )
            assert bob_conv.status_code == 201, bob_conv.text
            assert bob_conv.json()["project_id"] == project_id

            # Alice revokes Bob from the project -> Bob loses project access AND his derived project memory is revoked!
            rem_pm = alice.delete(f"/api/v1/projects/{project_id}/members/{b['principal_id']}")
            assert rem_pm.status_code == 204, rem_pm.text
            assert bob.get(f"/api/v1/projects/{project_id}/files").status_code == 403
            bob_mems_after = bob.get("/api/v1/memories", params={"status": "active"}).json()
            assert all(m["memory_id"] != bob_mem_id for m in bob_mems_after)

            # Alice removes Bob from the organization -> Bob can no longer access Acme Eng Org at all!
            rem_org = alice.delete(f"/api/v1/tenants/members/{b['principal_id']}")
            assert rem_org.status_code == 204, rem_org.text
            assert bob.get("/api/v1/knowledge/spaces").status_code == 403
            # Bob's personal space remains completely intact.
            bob.headers["X-Tenant-Id"] = b["tenant_id"]
            assert bob.get("/api/v1/workspaces").status_code == 200
    finally:
        container.close()


def test_f2_branch_convergence_synthesis_apply_conflict_and_stale_guard() -> None:
    container = build_container(PlatformSettings(knowledge_model_id=None))
    app = create_app(container)
    try:
        with TestClient(app) as client:
            user = _login(client, email=f"f2_cvg_{uuid.uuid4().hex[:8]}@example.com", display_name="Branch Tester")
            ctx = TenantContext(
                tenant_id=user["tenant_id"],
                principal_id=user["principal_id"],
                role=TenantRole.ORG_ADMIN,
            )

            # Upload 3 distinct file versions to simulate branch file edits.
            f_base = container.file_service.upload_file(
                ctx, workspace_id=user["workspace_id"], filename="spec.md", data=b"base spec\n"
            )
            f_b = container.file_service.upload_file(
                ctx, workspace_id=user["workspace_id"], filename="spec.md", data=b"branch B spec\n"
            )
            f_c = container.file_service.upload_file(
                ctx, workspace_id=user["workspace_id"], filename="spec.md", data=b"branch C spec\n"
            )
            f_notes = container.file_service.upload_file(
                ctx, workspace_id=user["workspace_id"], filename="notes.md", data=b"branch A notes\n"
            )

            conv_resp = client.post(
                "/api/v1/conversations",
                json={"workspace_id": user["workspace_id"], "title": "多方案探索"},
            )
            assert conv_resp.status_code == 201, conv_resp.text
            conv_id = conv_resp.json()["conversation_id"]
            main_bid = conv_resp.json()["default_branch_id"]

            # Seed root message on main with spec.md = f_base.
            root_node = container.agent_run_service._conversations.append_message(
                ctx,
                MessageNode(
                    node_id=f"msg_{uuid.uuid4().hex[:16]}",
                    tenant_id=user["tenant_id"],
                    conversation_id=conv_id,
                    branch_id=main_bid,
                    role="assistant",
                    content="主干初始方案",
                    file_snapshot={"files/spec.md": f_base.file_id},
                ),
            )

            # Fork 3 branches A, B, C from root_node.
            br_a = client.post(
                f"/api/v1/branches/{main_bid}/forks", json={"node_id": root_node.node_id, "name": "方案A"}
            ).json()["branch_id"]
            br_b = client.post(
                f"/api/v1/branches/{main_bid}/forks", json={"node_id": root_node.node_id, "name": "方案B"}
            ).json()["branch_id"]
            br_c = client.post(
                f"/api/v1/branches/{main_bid}/forks", json={"node_id": root_node.node_id, "name": "方案C"}
            ).json()["branch_id"]

            # Append distinct conclusions & file snapshots on A, B, C.
            container.agent_run_service._conversations.append_message(
                ctx,
                MessageNode(
                    node_id=f"msg_{uuid.uuid4().hex[:16]}",
                    tenant_id=user["tenant_id"],
                    conversation_id=conv_id,
                    branch_id=br_a,
                    parent_node_id=root_node.node_id,
                    role="assistant",
                    content="方案A结论：新增 notes.md，性能提升 20%。",
                    file_snapshot={"files/spec.md": f_base.file_id, "files/notes.md": f_notes.file_id},
                ),
            )
            container.agent_run_service._conversations.append_message(
                ctx,
                MessageNode(
                    node_id=f"msg_{uuid.uuid4().hex[:16]}",
                    tenant_id=user["tenant_id"],
                    conversation_id=conv_id,
                    branch_id=br_b,
                    parent_node_id=root_node.node_id,
                    role="assistant",
                    content="方案B结论：重写 spec.md 为 B 版本。",
                    file_snapshot={"files/spec.md": f_b.file_id},
                ),
            )
            container.agent_run_service._conversations.append_message(
                ctx,
                MessageNode(
                    node_id=f"msg_{uuid.uuid4().hex[:16]}",
                    tenant_id=user["tenant_id"],
                    conversation_id=conv_id,
                    branch_id=br_c,
                    parent_node_id=root_node.node_id,
                    role="assistant",
                    content="方案C结论：重写 spec.md 为 C 版本。",
                    file_snapshot={"files/spec.md": f_c.file_id},
                ),
            )

            # 1) Read-only Synthesis across A, B, C -> requires_confirmation=False, commits cleanly.
            prep_syn = client.post(
                f"/api/v1/branches/{main_bid}/converge/prepare",
                json={"mode": "synthesis", "source_branch_ids": [br_a, br_b, br_c], "summary": "综合A/B/C三分支结论"},
            )
            assert prep_syn.status_code == 201, prep_syn.text
            assert prep_syn.json()["requires_confirmation"] is False
            assert prep_syn.json()["conflicts"] == []
            com_syn = client.post(
                f"/api/v1/branches/{main_bid}/converge/{prep_syn.json()['convergence_id']}/commit",
                json={"summary": "综合A/B/C三分支结论：采用A的性能思路并参考B/C规格。"},
            )
            assert com_syn.status_code == 200, com_syn.text
            assert com_syn.json()["status"] == "committed"

            # 2) File Apply across A, B, C -> detects conflict on spec.md, clean merge on notes.md!
            prep_app = client.post(
                f"/api/v1/branches/{main_bid}/converge/prepare",
                json={"mode": "apply", "source_branch_ids": [br_a, br_b, br_c]},
            )
            assert prep_app.status_code == 201, prep_app.text
            app_data = prep_app.json()
            assert app_data["requires_confirmation"] is True
            assert any(c["path"] == "files/spec.md" and c["reason"] == "conflict" for c in app_data["conflicts"])
            assert app_data["file_plan"].get("files/notes.md") == f_notes.file_id

            # Attempting commit without resolving files/spec.md MUST fail (409).
            bad_commit = client.post(
                f"/api/v1/branches/{main_bid}/converge/{app_data['convergence_id']}/commit",
                json={"summary": "尝试未解决冲突直接提交"},
            )
            assert bad_commit.status_code == 409

            # Commit with explicit conflict resolution choosing branch C's files/spec.md -> succeeds!
            ok_commit = client.post(
                f"/api/v1/branches/{main_bid}/converge/{app_data['convergence_id']}/commit",
                json={
                    "summary": "采用方案C的 spec.md 与方案A的 notes.md",
                    "conflict_resolutions": {"files/spec.md": br_c},
                },
            )
            assert ok_commit.status_code == 200, ok_commit.text
            assert ok_commit.json()["file_plan"]["files/spec.md"] == f_c.file_id
            assert ok_commit.json()["file_plan"]["files/notes.md"] == f_notes.file_id

            # 3) Stale-head concurrency check: prepare, advance target head, commit MUST fail with 409.
            prep_stale = client.post(
                f"/api/v1/branches/{main_bid}/converge/prepare",
                json={"mode": "synthesis", "source_branch_ids": [br_a]},
            )
            assert prep_stale.status_code == 201
            container.agent_run_service._conversations.append_message(
                ctx,
                MessageNode(
                    node_id=f"msg_{uuid.uuid4().hex[:16]}",
                    tenant_id=user["tenant_id"],
                    conversation_id=conv_id,
                    branch_id=main_bid,
                    parent_node_id=prep_stale.json()["target_head_node_id"],
                    role="user",
                    content="并发新消息",
                ),
            )
            stale_commit = client.post(
                f"/api/v1/branches/{main_bid}/converge/{prep_stale.json()['convergence_id']}/commit",
                json={"summary": "应被并发检查拦截"},
            )
            assert stale_commit.status_code == 409
    finally:
        container.close()
