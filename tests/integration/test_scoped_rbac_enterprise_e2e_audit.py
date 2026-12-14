"""Full-stack Enterprise Audit & E2E Acceptance Suite for M1-M5 Scoped RBAC.

Exercises REAL PostgreSQL 17 (FORCE RLS), REAL OpenBao KV-v2, REAL Temporal Server + Worker,
REAL FastAPI HTTP endpoints (`http://127.0.0.1:28000`), and REAL Python code sandbox using:
- 3 distinct users: Zhang San (org_owner), Li Si (org member, Project A owner, Project B editor),
  Wang Wu (org member, Project B owner, Project A viewer)
- 2 distinct projects: Project A & Project B
- Zero mock-only auth/permission proofs.
"""

from __future__ import annotations

import json
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from apps.api.composition import build_container
from apps.api.settings import PlatformSettings
from packages.contracts.runtime import MemoryPolicy, RuntimeScope
from packages.platform_core.application.agent_workflows import WorkflowCapabilityProvider

GROUP_SAFE_MEMORY_POLICY = MemoryPolicy(
    global_read=False,
    global_write=False,
    archive_recall=False,
    project_memory=False,
    base_library_search=False,
)
from packages.platform_core.domain.tenancy import ProjectRole, TenantRole

LIVE_API_URL = "http://127.0.0.1:28000"


def _live_login(client: httpx.Client, *, email: str, display_name: str) -> dict[str, Any]:
    resp = client.post(
        f"{LIVE_API_URL}/api/v1/auth/dev-token",
        json={"email": email, "display_name": display_name},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    client.headers["Authorization"] = f"Bearer {data['access_token']}"
    me = client.get(f"{LIVE_API_URL}/api/v1/me")
    assert me.status_code == 200, me.text
    me_data = me.json()
    return {**data, **me_data}


@pytest.mark.integration
def test_enterprise_full_stack_scoped_rbac_audit_e2e() -> None:
    """Real multi-user, multi-project, real Postgres + OpenBao + Temporal + Live API E2E acceptance."""
    # Verify live API & infrastructure are healthy before starting
    health = httpx.get(f"{LIVE_API_URL}/api/v1/health", timeout=5.0)
    assert health.status_code == 200, health.text
    hjson = health.json()
    assert hjson["postgres"] is True and hjson["openbao"] is True, hjson

    suffix = uuid.uuid4().hex[:8]
    container = build_container(PlatformSettings(knowledge_model_id=None))

    with (
        httpx.Client(timeout=30.0) as zhang_http,
        httpx.Client(timeout=30.0) as lisi_http,
        httpx.Client(timeout=30.0) as wang_http,
    ):
        zhang_email = f"audit_zhang_{suffix}@example.com"
        lisi_email = f"audit_lisi_{suffix}@example.com"
        wang_email = f"audit_wang_{suffix}@example.com"

        zhang = _live_login(zhang_http, email=zhang_email, display_name="张三(OrgOwner)")
        assert zhang["principal_id"]
        lisi = _live_login(lisi_http, email=lisi_email, display_name="李四(ProjAOwner)")
        wang = _live_login(wang_http, email=wang_email, display_name="王五(ProjBOwner)")

        # 1. Create shared enterprise organization owned by Zhang San; invite Li Si by EMAIL & Wang Wu by principal_id
        org_resp = zhang_http.post(
            f"{LIVE_API_URL}/api/v1/tenants",
            json={"name": f"ACME Enterprise {suffix}", "slug": f"acme-audit-{suffix}"},
        )
        assert org_resp.status_code == 201, org_resp.text
        org_id = org_resp.json()["tenant_id"]
        for c in (zhang_http, lisi_http, wang_http):
            c.headers["X-Tenant-Id"] = org_id

        # Invite Li Si by EMAIL (verifies Priority 6 email invite ergonomics!)
        inv_lisi = zhang_http.post(
            f"{LIVE_API_URL}/api/v1/tenants/members",
            json={"email": lisi_email, "role": "member"},
        )
        assert inv_lisi.status_code == 201, inv_lisi.text
        assert inv_lisi.json()["principal_id"] == lisi["principal_id"]

        inv_wang = zhang_http.post(
            f"{LIVE_API_URL}/api/v1/tenants/members",
            json={"principal_id": wang["principal_id"], "role": "member"},
        )
        assert inv_wang.status_code == 201, inv_wang.text

        # Regression check: GET /api/v1/tenants/members MUST strictly filter to active tenant_id (zero cross-tenant duplicate rows!)
        org_members_list = zhang_http.get(f"{LIVE_API_URL}/api/v1/tenants/members")
        assert org_members_list.status_code == 200, org_members_list.text
        member_rows = org_members_list.json()
        assert len(member_rows) == 3, f"Expected exactly 3 members in org, got {member_rows}"
        assert all(m["tenant_id"] == org_id for m in member_rows), member_rows
        assert len({m["principal_id"] for m in member_rows}) == 3

        # Create shared team workspace
        team_ws_resp = zhang_http.post(
            f"{LIVE_API_URL}/api/v1/workspaces",
            json={"name": "ACME Team Workspace"},
        )
        assert team_ws_resp.status_code == 201, team_ws_resp.text
        team_ws_id = team_ws_resp.json()["workspace_id"]

        lisi_workspaces = lisi_http.get(f"{LIVE_API_URL}/api/v1/workspaces").json()
        lisi_personal_ws_id = next(w["workspace_id"] for w in lisi_workspaces if w["kind"] == "personal")

        # 2. Create Project A (Li Si = project_owner, Wang Wu = viewer) & Project B (Wang Wu = project_owner, Li Si = editor)
        proj_a = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/projects",
            json={"workspace_id": team_ws_id, "name": "研发项目A", "description": "Core R&D"},
        )
        assert proj_a.status_code == 201, proj_a.text
        proj_a_id = proj_a.json()["project_id"]

        add_wang_a = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/projects/{proj_a_id}/members",
            json={"principal_id": wang["principal_id"], "role": "viewer"},
        )
        assert add_wang_a.status_code == 201, add_wang_a.text

        proj_b = wang_http.post(
            f"{LIVE_API_URL}/api/v1/projects",
            json={"workspace_id": team_ws_id, "name": "数据分析项目B", "description": "Analytics"},
        )
        assert proj_b.status_code == 201, proj_b.text
        proj_b_id = proj_b.json()["project_id"]

        add_lisi_b = wang_http.post(
            f"{LIVE_API_URL}/api/v1/projects/{proj_b_id}/members",
            json={"principal_id": lisi["principal_id"], "role": "editor"},
        )
        assert add_lisi_b.status_code == 201, add_lisi_b.text

        # Verify org governance directory returns accurate owner_count (Priority 6 fix!)
        gov_dir = zhang_http.get(f"{LIVE_API_URL}/api/v1/tenants/projects/directory")
        assert gov_dir.status_code == 200, gov_dir.text
        gov_map = {p["project_id"]: p for p in gov_dir.json()}
        assert gov_map[proj_a_id]["owner_count"] == 1
        assert gov_map[proj_b_id]["owner_count"] == 1
        # Org Owner Zhang San is NOT a member of Project A -> cannot access Project A business content!
        assert zhang_http.get(f"{LIVE_API_URL}/api/v1/projects/{proj_a_id}").status_code == 403

        # =====================================================================
        # PRIORITY 1: ResourceLink Create / Widen-Attack / Narrow / Source-Revoke
        # =====================================================================
        simple_code_dsl = {
            "schema_version": "1.0",
            "name": "项目A数据处理流",
            "description": "Deterministic project workflow",
            "inputs": {"x": {"type": "number", "required": False, "default": 21}},
            "nodes": [
                {"id": "inp", "type": "input", "title": "输入"},
                {
                    "id": "calc",
                    "type": "code",
                    "title": "安全计算",
                    "code": "def main(inputs, nodes, state):\n    v = int(inputs.get('x', 21))\n    return {'doubled': v * 2, 'ok': True}\n",
                },
                {
                    "id": "gate",
                    "type": "condition",
                    "title": "结果判断",
                    "expression": "nodes.calc.ok == True",
                },
                {
                    "id": "out_ok",
                    "type": "output",
                    "title": "输出成果",
                    "artifact_type": "text",
                    "instruction": "result={{nodes.calc.doubled}}",
                },
            ],
            "edges": [
                {"source": "inp", "target": "calc"},
                {"source": "calc", "target": "gate"},
                {"source": "gate", "target": "out_ok", "condition_label": "true"},
            ],
        }
        wf_a_resp = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows",
            json={"workspace_id": team_ws_id, "project_id": proj_a_id, "visibility": "project", "dsl": simple_code_dsl},
        )
        assert wf_a_resp.status_code == 201, wf_a_resp.text
        wf_a_id = wf_a_resp.json()["workflow_id"]
        assert lisi_http.post(f"{LIVE_API_URL}/api/v1/workflows/{wf_a_id}/publish").status_code == 201

        wf_org_resp = zhang_http.post(
            f"{LIVE_API_URL}/api/v1/workflows",
            json={
                "workspace_id": team_ws_id,
                "visibility": "tenant",
                "dsl": {**simple_code_dsl, "name": "组织公共模板流"},
            },
        )
        assert wf_org_resp.status_code == 201, wf_org_resp.text
        wf_org_id = wf_org_resp.json()["workflow_id"]

        # Attack 1.1: Wang Wu (Project B owner, Project A viewer -> NO SHARE on Project A!) tries to link wf_a to Project B
        bad_link_create = wang_http.post(
            f"{LIVE_API_URL}/api/v1/resource-links",
            json={
                "resource_type": "workflow",
                "resource_id": wf_a_id,
                "target_project_id": proj_b_id,
                "granted_actions": ["read", "use"],
            },
        )
        assert bad_link_create.status_code == 403, bad_link_create.text

        # Wang Wu opt-in links org workflow to Project B with ["read"] -> allowed (<= {discover,read,use})
        org_link_resp = wang_http.post(
            f"{LIVE_API_URL}/api/v1/resource-links",
            json={
                "resource_type": "workflow",
                "resource_id": wf_org_id,
                "target_project_id": proj_b_id,
                "granted_actions": ["read"],
            },
        )
        assert org_link_resp.status_code == 201, org_link_resp.text
        org_link_id = org_link_resp.json()["link_id"]
        assert org_link_resp.json()["source_scope_type"] == "organization"

        # Attack 1.2: Wang Wu (non-org-admin) tries PATCH to widen org link to include "edit" -> 403 DENIED!
        widen_org_edit = wang_http.patch(
            f"{LIVE_API_URL}/api/v1/resource-links/{org_link_id}",
            json={"granted_actions": ["read", "edit"]},
        )
        assert widen_org_edit.status_code == 403, widen_org_edit.text

        # Legit cross-project share: temporarily make Li Si project_admin on Project B so Li Si links wf_a -> Project B with ["read"]
        assert wang_http.patch(
            f"{LIVE_API_URL}/api/v1/projects/{proj_b_id}/members/{lisi['principal_id']}",
            json={"role": "project_admin"},
        ).status_code == 200
        proj_a_link_resp = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/resource-links",
            json={
                "resource_type": "workflow",
                "resource_id": wf_a_id,
                "target_project_id": proj_b_id,
                "granted_actions": ["read"],
            },
        )
        assert proj_a_link_resp.status_code == 201, proj_a_link_resp.text
        proj_a_link_id = proj_a_link_resp.json()["link_id"]
        assert proj_a_link_resp.json()["source_project_id"] == proj_a_id
        assert proj_a_link_resp.json()["source_scope_type"] == "project"

        # Demote Li Si back to editor on Project B
        assert wang_http.patch(
            f"{LIVE_API_URL}/api/v1/projects/{proj_b_id}/members/{lisi['principal_id']}",
            json={"role": "editor"},
        ).status_code == 200

        # Attack 1.3 (CRITICAL regression test): Wang Wu (Project B Owner, NO SHARE on Project A!) tries PATCH to widen link from ["read"] -> ["read", "use"] or ["edit"]
        widen_proj_use = wang_http.patch(
            f"{LIVE_API_URL}/api/v1/resource-links/{proj_a_link_id}",
            json={"granted_actions": ["read", "use"]},
        )
        assert widen_proj_use.status_code == 403, f"Target project admin MUST NOT widen source project link! Got: {widen_proj_use.status_code} {widen_proj_use.text}"

        widen_proj_edit = wang_http.patch(
            f"{LIVE_API_URL}/api/v1/resource-links/{proj_a_link_id}",
            json={"granted_actions": ["read", "edit"]},
        )
        assert widen_proj_edit.status_code == 403, widen_proj_edit.text

        widen_reveal = wang_http.patch(
            f"{LIVE_API_URL}/api/v1/resource-links/{proj_a_link_id}",
            json={"granted_actions": ["reveal"]},
        )
        assert widen_reveal.status_code == 403, widen_reveal.text

        # Wang Wu CAN narrow ["read"] -> [] without source SHARE!
        narrow_resp = wang_http.patch(
            f"{LIVE_API_URL}/api/v1/resource-links/{proj_a_link_id}",
            json={"granted_actions": []},
        )
        assert narrow_resp.status_code == 200, narrow_resp.text
        assert narrow_resp.json()["granted_actions"] == []
        # With empty granted_actions, Project B listing MUST NOT expose wf_a!
        proj_b_wfs = wang_http.get(f"{LIVE_API_URL}/api/v1/workflows", params={"project_id": proj_b_id}).json()
        assert all(w["workflow_id"] != wf_a_id for w in proj_b_wfs)

        # Source-side revocation: Li Si (Project A Owner, NOT Project B Admin!) CAN revoke the link natively via 0027 RLS!
        src_revoke = lisi_http.delete(f"{LIVE_API_URL}/api/v1/resource-links/{proj_a_link_id}")
        assert src_revoke.status_code == 204, src_revoke.text

        # =====================================================================
        # PRIORITY 2 & 3: Group -> Workflow Context Propagation, Real Temporal
        # Worker Execution, & Strict Personal 'base' KB / File / Connector Isolation
        # =====================================================================
        # Upload a strictly private file to Li Si's personal workspace (indexed into Li Si's personal 'base' KB)
        secret_doc = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/files/uploads",
            data={"workspace_id": lisi_personal_ws_id},
            files={"file": ("salary_secret.md", b"# Private\nExecutive bonus code SECRET_SALARY_999999\n", "text/markdown")},
        )
        assert secret_doc.status_code == 201, secret_doc.text
        personal_file_id = secret_doc.json()["file_id"]

        # Create Li Si's personal workflow that reads 'base' KB
        personal_kb_dsl = {
            "schema_version": "1.0",
            "name": "李四个人薪资检索流",
            "nodes": [
                {"id": "inp", "type": "input", "title": "输入"},
                {"id": "kb", "type": "knowledge", "title": "查个人库", "query": "SECRET_SALARY_999999"},
                {"id": "out", "type": "output", "title": "输出", "artifact_type": "text"},
            ],
            "edges": [
                {"source": "inp", "target": "kb"},
                {"source": "kb", "target": "out"},
            ],
        }
        wf_personal_resp = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows",
            json={"workspace_id": lisi_personal_ws_id, "visibility": "personal", "dsl": personal_kb_dsl},
        )
        assert wf_personal_resp.status_code == 201, wf_personal_resp.text
        wf_personal_id = wf_personal_resp.json()["workflow_id"]

        # Create Li Si's personal Chrome browser session credential + connector via real OpenBao!
        m5_lisi = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/credentials/browser-session/import",
            json={
                "name": "李四个人内网会话",
                "allowed_domains": ["127.0.0.1"],
                "source_format": "cookie_header",
                "payload": "session_id=lisi_top_secret_cookie_8888",
                "user_confirmed": True,
                "create_connector": True,
                "base_url": "http://127.0.0.1:28000/api/v1/health",
            },
        )
        assert m5_lisi.status_code == 201, m5_lisi.text
        lisi_chrome_cred_id = m5_lisi.json()["credential_id"]
        lisi_chrome_conn_id = m5_lisi.json()["installation_id"]
        assert lisi_chrome_conn_id, m5_lisi.json()
        assert "lisi_top_secret_cookie_8888" not in m5_lisi.text

        # Attack 3.1: Project A workflow trying empty knowledge_space_ids (would default to 'base'!) or explicit ['base']
        proj_kb_empty_resp = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows",
            json={
                "workspace_id": team_ws_id,
                "project_id": proj_a_id,
                "visibility": "project",
                "dsl": {**personal_kb_dsl, "name": "企图越权查base"},
            },
        )
        assert proj_kb_empty_resp.status_code == 201, proj_kb_empty_resp.text
        assert proj_kb_empty_resp.json()["validation"]["valid"] is False
        assert any(
            i["code"] == "missing_knowledge_space" for i in proj_kb_empty_resp.json()["validation"]["issues"]
        )
        # Running it MUST be rejected!
        bad_run_empty_kb = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows/{proj_kb_empty_resp.json()['workflow_id']}/runs",
            json={"trigger_type": "test", "execute_inline": True},
        )
        assert bad_run_empty_kb.status_code in {400, 403, 422}, bad_run_empty_kb.text

        # Attack 3.2: Project A workflow with explicit ["base"]
        proj_kb_explicit_base = {
            **personal_kb_dsl,
            "name": "企图显式查base",
            "nodes": [
                {"id": "inp", "type": "input", "title": "输入"},
                {"id": "kb", "type": "knowledge", "title": "查base", "knowledge_space_ids": ["base"], "query": "SECRET_SALARY_999999"},
                {"id": "out", "type": "output", "title": "输出", "artifact_type": "text"},
            ],
        }
        proj_base_resp = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows",
            json={"workspace_id": team_ws_id, "project_id": proj_a_id, "visibility": "project", "dsl": proj_kb_explicit_base},
        )
        assert proj_base_resp.status_code == 201
        assert proj_base_resp.json()["validation"]["valid"] is False

        # Attack 3.3: Project A workflow file_parse node trying to read Li Si's personal workspace file!
        proj_file_parse_dsl = {
            "schema_version": "1.0",
            "name": "企图解析个人文件",
            "inputs": {"fid": {"type": "string", "required": True}},
            "nodes": [
                {"id": "inp", "type": "input", "title": "输入"},
                {"id": "fp", "type": "file_parse", "title": "解析", "file_source": "{{inputs.fid}}"},
                {"id": "out", "type": "output", "title": "输出", "artifact_type": "text"},
            ],
            "edges": [{"source": "inp", "target": "fp"}, {"source": "fp", "target": "out"}],
        }
        proj_fp_resp = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows",
            json={"workspace_id": team_ws_id, "project_id": proj_a_id, "visibility": "project", "dsl": proj_file_parse_dsl},
        )
        assert proj_fp_resp.status_code == 201
        fp_run = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows/{proj_fp_resp.json()['workflow_id']}/runs",
            json={"trigger_type": "test", "inputs": {"fid": personal_file_id}, "execute_inline": True},
        )
        assert fp_run.status_code == 201
        assert fp_run.json()["status"] == "FAILED", fp_run.json()
        assert "SECRET_SALARY_999999" not in fp_run.text

        # Attack 3.4: Project A workflow trying to bind Li Si's personal Chrome connector!
        proj_chrome_tools = lisi_http.get(f"{LIVE_API_URL}/api/v1/workflows/{wf_a_id}/tools").json()
        assert all(t["connector_id"] != lisi_chrome_conn_id for t in proj_chrome_tools)

        # Attack 3.5: Python sandbox escape attempt in Project A workflow
        sandbox_escape_dsl = {
            "schema_version": "1.0",
            "name": "沙箱逃逸测试",
            "nodes": [
                {"id": "inp", "type": "input", "title": "输入"},
                {
                    "id": "evil",
                    "type": "code",
                    "title": "越权代码",
                    "code": "import os\ndef main(inputs, nodes, state):\n    return {'env': dict(os.environ)}\n",
                },
                {"id": "out", "type": "output", "title": "输出", "artifact_type": "text"},
            ],
            "edges": [{"source": "inp", "target": "evil"}, {"source": "evil", "target": "out"}],
        }
        esc_wf = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows",
            json={"workspace_id": team_ws_id, "project_id": proj_a_id, "visibility": "project", "dsl": sandbox_escape_dsl},
        )
        assert esc_wf.status_code == 201
        assert esc_wf.json()["validation"]["valid"] is False
        esc_run = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows/{esc_wf.json()['workflow_id']}/runs",
            json={"trigger_type": "test", "execute_inline": True},
        )
        assert esc_run.status_code == 422 or (esc_run.status_code == 201 and esc_run.json()["status"] == "FAILED")

        # Verify REAL WorkflowCapabilityProvider inside Group Chat -> REAL Temporal Worker execution!
        lisi_ctx = container.identity_service.worker_context(lisi["principal_id"], org_id)
        grp_provider = WorkflowCapabilityProvider(
            workflow_service=container.workflow_service,
            workspace_id=team_ws_id,
            project_id=proj_a_id,
            conversation_id="conv_audit_grp",
            branch_id="br_audit_grp",
            resolve_context=container.identity_service.worker_context,
            restrict_to_workspace=True,
            attach_source_conversation=False,
            allowed_knowledge_space_ids=(),
            allowed_connector_ids=(),
        )
        grp_scope = RuntimeScope(
            tenant_id=org_id,
            principal_id=lisi["principal_id"],
            workspace_id=team_ws_id,
            conversation_id="conv_audit_grp",
            branch_id="br_audit_grp",
            runtime_thread_id="gth_audit_1",
            run_id="grun_audit_parent_001",
            workspace_root=Path("/tmp/audit_grp"),
            memory_policy=GROUP_SAFE_MEMORY_POLICY,
            scope_type="project",
            project_id=proj_a_id,
            execution_source="group",
            initiator_principal_id=lisi["principal_id"],
            agent_id="gagt_audit_1",
            blocked_tool_patterns=("prod_*",),
        )
        grp_tools = {t.name: t for t in grp_provider.build_tools(grp_scope, None)}  # type: ignore[arg-type]

        # Group Agent CANNOT discover or invoke Li Si's personal workflow!
        disc_res = json.loads(grp_tools["discover_workflows"].invoke({"query": ""}))
        discovered_ids = {w["workflow_id"] for w in disc_res["workflows"]}
        assert wf_personal_id not in discovered_ids
        assert wf_a_id in discovered_ids

        bad_inspect_personal = json.loads(grp_tools["inspect_workflow"].invoke({"workflow_id": wf_personal_id}))
        assert bad_inspect_personal["status"] == "error"
        bad_run_personal = json.loads(grp_tools["test_workflow"].invoke({"workflow_id": wf_personal_id}))
        assert bad_run_personal["status"] == "error"

        # Group Agent CANNOT create a personal workflow, and creating a project workflow keeps visibility="project"!
        bad_create_personal = json.loads(
            grp_tools["create_workflow_draft"].invoke({"dsl": simple_code_dsl, "visibility": "personal"})
        )
        assert bad_create_personal["status"] == "error"
        good_create_proj = json.loads(
            grp_tools["create_workflow_draft"].invoke(
                {"dsl": {**simple_code_dsl, "name": "群聊创建的项目流"}, "visibility": "project"}
            )
        )
        assert good_create_proj["visibility"] == "project"
        assert good_create_proj["project_id"] == proj_a_id

        # Trigger REAL Temporal Worker run via Group Agent's `run_workflow` (execute_inline=False)!
        temporal_start = json.loads(
            grp_tools["run_workflow"].invoke({"workflow_id": wf_a_id, "inputs": {"x": 33}})
        )
        assert "workflow_run_id" in temporal_start, temporal_start
        temporal_wfr_id = temporal_start["workflow_run_id"]

        # Wait for REAL Temporal Worker (`apps.agent_worker.main`) to execute waves and persist COMPLETED run!
        final_run_data: dict[str, Any] = {}
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            poll = lisi_http.get(f"{LIVE_API_URL}/api/v1/workflow-runs/{temporal_wfr_id}")
            assert poll.status_code == 200, poll.text
            final_run_data = poll.json()
            if final_run_data["status"] in {"COMPLETED", "FAILED", "CANCELLED"}:
                break
            time.sleep(0.35)
        assert final_run_data.get("status") == "COMPLETED", f"Temporal workflow run did not complete: {final_run_data}"
        node_map = {n["node_id"]: n for n in final_run_data["nodes"]}
        assert node_map["out_ok"]["output_text"] == "result=66"
        assert node_map["calc"]["logs"], "Real node execution logs must be persisted!"

        # Verify persisted execution_auth envelope inside Postgres dsl_snapshot!
        persisted_run = container.workflow_service.get_run(lisi_ctx, temporal_wfr_id)
        persisted_auth = persisted_run.dsl_snapshot["metadata"]["execution_auth"]
        assert persisted_auth["execution_source"] == "group"
        assert persisted_auth["parent_run_id"] == "grun_audit_parent_001"
        assert persisted_auth["parent_agent_id"] == "gagt_audit_1"
        assert persisted_auth["forbid_personal_resources"] is True
        assert "prod_*" in persisted_auth["blocked_tool_patterns"]

        # =====================================================================
        # PRIORITY 4: Policy Tightening (Model Whitelist, Loop Limit) & Viewer Block
        # =====================================================================
        # Wang Wu is only VIEWER in Project A -> CANNOT execute wf_a!
        wang_exec_a = wang_http.post(
            f"{LIVE_API_URL}/api/v1/workflows/{wf_a_id}/runs",
            json={"trigger_type": "manual", "inputs": {"x": 5}, "execute_inline": True},
        )
        assert wang_exec_a.status_code == 403, wang_exec_a.text

        # Zhang San tightens Org Security Policy: model whitelist + max_workflow_loop_iterations=2 + blocked tools
        pol_resp = zhang_http.put(
            f"{LIVE_API_URL}/api/v1/policies/org",
            json={
                "allowed_model_ids": ["deepseek-chat"],
                "blocked_tool_patterns": ["prod_*"],
                "max_workflow_loop_iterations": 2,
            },
        )
        assert pol_resp.status_code == 200, pol_resp.text

        # Project A LLM node requesting unauthorized model -> rejected by validate_dsl!
        bad_model_dsl = {
            "schema_version": "1.0",
            "name": "越权模型测试",
            "nodes": [
                {"id": "inp", "type": "input", "title": "输入"},
                {"id": "llm", "type": "llm", "title": "模型", "model_id": "gpt-99-forbidden", "instruction": "hi"},
                {"id": "out", "type": "output", "title": "输出", "artifact_type": "text"},
            ],
            "edges": [{"source": "inp", "target": "llm"}, {"source": "llm", "target": "out"}],
        }
        bad_model_wf = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows",
            json={"workspace_id": team_ws_id, "project_id": proj_a_id, "visibility": "project", "dsl": bad_model_dsl},
        )
        assert bad_model_wf.status_code == 201
        assert bad_model_wf.json()["validation"]["valid"] is False
        assert any(i["code"] == "model_not_allowed" for i in bad_model_wf.json()["validation"]["issues"])

        # Project A loop_back exceeding max_workflow_loop_iterations=2 -> rejected by validate_dsl!
        loop_exceed_dsl = {
            "schema_version": "1.0",
            "name": "超限循环测试",
            "nodes": [
                {"id": "inp", "type": "input", "title": "输入"},
                {"id": "step", "type": "code", "title": "步", "code": "def main(i,n,s):\n    return {'ok': False}\n"},
                {"id": "cond", "type": "condition", "title": "检", "expression": "nodes.step.ok == True"},
                {"id": "out", "type": "output", "title": "出", "artifact_type": "text"},
            ],
            "edges": [
                {"source": "inp", "target": "step"},
                {"source": "step", "target": "cond"},
                {"source": "cond", "target": "out", "condition_label": "true"},
                {"source": "cond", "target": "step", "condition_label": "false", "edge_kind": "loop_back", "max_iterations": 5},
            ],
        }
        loop_wf = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows",
            json={"workspace_id": team_ws_id, "project_id": proj_a_id, "visibility": "project", "dsl": loop_exceed_dsl},
        )
        assert loop_wf.status_code == 201
        assert loop_wf.json()["validation"]["valid"] is False
        assert any(i["code"] == "loop_limit_exceeded" for i in loop_wf.json()["validation"]["issues"])

        # =====================================================================
        # PRIORITY 5: Role Downgrade, Mid-Run Revocation, Schedule Invalidation & Org Removal
        # =====================================================================
        # Li Si (editor in Project B) creates a Project B workflow + active schedule
        wf_b_resp = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows",
            json={
                "workspace_id": team_ws_id,
                "project_id": proj_b_id,
                "visibility": "project",
                "dsl": {**simple_code_dsl, "name": "项目B定时分析流"},
            },
        )
        assert wf_b_resp.status_code == 201, wf_b_resp.text
        wf_b_id = wf_b_resp.json()["workflow_id"]
        assert lisi_http.post(f"{LIVE_API_URL}/api/v1/workflows/{wf_b_id}/publish").status_code == 201

        sched_b_resp = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows/{wf_b_id}/schedules",
            json={
                "name": "李四项目B定时任务",
                "schedule_type": "once",
                "run_at": (datetime.now(UTC) - timedelta(seconds=10)).isoformat(),
                "inputs": {"x": 10},
            },
        )
        assert sched_b_resp.status_code == 201, sched_b_resp.text
        sched_b_id = sched_b_resp.json()["schedule_id"]

        # Create a human_review paused run by Li Si on Project B to test MID-RUN role downgrade revocation!
        review_dsl = {
            "schema_version": "1.0",
            "name": "项目B中途降权测试流",
            "nodes": [
                {"id": "inp", "type": "input", "title": "输入"},
                {"id": "rev", "type": "human_review", "title": "审批", "review_prompt": "请审批"},
                {"id": "out", "type": "output", "title": "输出", "artifact_type": "text", "instruction": "done"},
            ],
            "edges": [{"source": "inp", "target": "rev"}, {"source": "rev", "target": "out"}],
        }
        wf_b_rev_id = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows",
            json={"workspace_id": team_ws_id, "project_id": proj_b_id, "visibility": "project", "dsl": review_dsl},
        ).json()["workflow_id"]
        assert lisi_http.post(f"{LIVE_API_URL}/api/v1/workflows/{wf_b_rev_id}/publish").status_code == 201
        midrun_resp = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows/{wf_b_rev_id}/runs",
            json={"trigger_type": "manual", "execute_inline": True},
        )
        assert midrun_resp.status_code == 201
        assert midrun_resp.json()["status"] == "WAITING_APPROVAL"
        midrun_id = midrun_resp.json()["workflow_run_id"]

        # Wang Wu downgrades Li Si from editor -> viewer on Project B!
        demote = wang_http.patch(
            f"{LIVE_API_URL}/api/v1/projects/{proj_b_id}/members/{lisi['principal_id']}",
            json={"role": "viewer"},
        )
        assert demote.status_code == 200, demote.text

        # 5.1: Schedule on Project B is IMMEDIATELY paused with paused_reason='project_role_downgraded'
        wang_ctx = container.identity_service.worker_context(wang["principal_id"], org_id)
        with container.db.tenant_transaction(wang_ctx) as conn:
            sc_row = conn.execute(
                text("SELECT status, paused_reason FROM workflow.schedules WHERE schedule_id = :sid"),
                {"sid": sched_b_id},
            ).mappings().one()
            assert sc_row["status"] == "paused"
            assert sc_row["paused_reason"] == "project_role_downgraded"

        # 5.2: Li Si can no longer start new runs on Project B -> 403!
        assert lisi_http.post(
            f"{LIVE_API_URL}/api/v1/workflows/{wf_b_id}/runs",
            json={"trigger_type": "manual", "execute_inline": True},
        ).status_code == 403

        # 5.3: Mid-run wave continuation for Li Si on Project B FAILS CLOSED immediately!
        wave_after_demote = container.workflow_service.plan_next_wave(lisi_ctx, midrun_id)
        assert wave_after_demote["action"] == "stop"
        assert wave_after_demote["status"] == "FAILED"

        # 5.4: Test tick_due_schedules permanent system revocation when an active schedule's principal lacks permission
        with container.db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
            conn.execute(
                text(
                    "UPDATE workflow.schedules SET status = 'active', next_run_at = now() - interval '5 seconds' "
                    "WHERE schedule_id = :sid"
                ),
                {"sid": sched_b_id},
            )
        fired_revoked = container.workflow_service.tick_due_schedules(execute_inline=True)
        assert sched_b_id not in fired_revoked
        with container.db.tenant_transaction(wang_ctx) as conn:
            sc_after_tick = conn.execute(
                text("SELECT status, paused_reason, last_run_id FROM workflow.schedules WHERE schedule_id = :sid"),
                {"sid": sched_b_id},
            ).mappings().one()
            assert sc_after_tick["status"] == "revoked"
            assert sc_after_tick["paused_reason"] == "principal_revoked"
            assert sc_after_tick["last_run_id"] is None

        # =====================================================================
        # PRIORITY 7: M5 Browser Session Isolation & Loopback CDP Enforcement
        # =====================================================================
        # Remote (non-loopback) CDP URL MUST be rejected!
        bad_cdp = wang_http.post(
            f"{LIVE_API_URL}/api/v1/credentials/browser-session/sync-cdp",
            json={
                "name": "非法远程CDP",
                "allowed_domains": ["example.com"],
                "cdp_url": "http://10.0.0.99:9222",
                "user_confirmed": True,
            },
        )
        assert bad_cdp.status_code == 403, bad_cdp.text

        # Personal Chrome credential & connector CANNOT be linked to any project!
        bad_link_cred = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/resource-links",
            json={
                "resource_type": "credential",
                "resource_id": lisi_chrome_cred_id,
                "target_project_id": proj_a_id,
                "granted_actions": ["use"],
            },
        )
        assert bad_link_cred.status_code == 403, bad_link_cred.text

        bad_link_conn = lisi_http.post(
            f"{LIVE_API_URL}/api/v1/resource-links",
            json={
                "resource_type": "connector",
                "resource_id": lisi_chrome_conn_id,
                "target_project_id": proj_a_id,
                "granted_actions": ["use"],
            },
        )
        assert bad_link_conn.status_code == 403, bad_link_conn.text

        # Org Owner Zhang San CANNOT view Li Si's personal Chrome credential metadata!
        zhang_peek_chrome = zhang_http.get(
            f"{LIVE_API_URL}/api/v1/credentials/{lisi_chrome_cred_id}/browser-session/meta"
        )
        assert zhang_peek_chrome.status_code in {403, 404}, zhang_peek_chrome.text

        # =====================================================================
        # PRIORITY 5 (Part 2): Org Member Removal & Sole-Owner Project Handover
        # =====================================================================
        rem_lisi = zhang_http.delete(f"{LIVE_API_URL}/api/v1/tenants/members/{lisi['principal_id']}")
        assert rem_lisi.status_code == 204, rem_lisi.text

        # Li Si is immediately locked out of the org!
        assert lisi_http.get(f"{LIVE_API_URL}/api/v1/projects").status_code == 403

        # Project A (Li Si was sole owner) is preserved with pending_owner_reassignment=True & owner_count=0!
        gov_after = {
            p["project_id"]: p
            for p in zhang_http.get(f"{LIVE_API_URL}/api/v1/tenants/projects/directory").json()
        }
        assert gov_after[proj_a_id]["pending_owner_reassignment"] is True
        assert gov_after[proj_a_id]["owner_count"] == 0

        # Zhang San governance-reassigns Project A ownership to Wang Wu -> clears pending_owner_reassignment!
        reassign = zhang_http.post(
            f"{LIVE_API_URL}/api/v1/projects/{proj_a_id}/governance/reassign-owner",
            json={"new_owner_principal_id": wang["principal_id"]},
        )
        assert reassign.status_code == 200, reassign.text
        gov_final = {
            p["project_id"]: p
            for p in zhang_http.get(f"{LIVE_API_URL}/api/v1/tenants/projects/directory").json()
        }
        assert gov_final[proj_a_id]["pending_owner_reassignment"] is False
        assert gov_final[proj_a_id]["owner_count"] == 1

        # Clean up test organization so live UI workspace remains spotless
        cleanup = zhang_http.delete(f"{LIVE_API_URL}/api/v1/tenants/current")
        assert cleanup.status_code == 204, cleanup.text


@pytest.mark.integration
def test_workflow_autonomous_tool_policy_fail_closed_and_human_review_constraints() -> None:
    """Verify real PostgreSQL + OpenBao enforcement of:
    1. Authorized connector tool executes autonomously with zero CLI approval prompt.
    2. Policy blocked_tool_patterns rejects tool directly (manual & schedule fail-closed).
    3. ProjectRole.VIEWER is blocked from runtime connector access.
    4. Workflow human_review node enforces allow_agent_review and reviewer_roles constraints.
    """
    from packages.platform_core.adapters.postgres.connectors import (
        ConnectorAuthMode,
        ConnectorAuthType,
        ConnectorScope,
        ConnectorTransport,
    )
    from packages.platform_core.domain.identity import AuthorizationError, Principal

    container = build_container(PlatformSettings(knowledge_model_id=None))
    suffix = uuid.uuid4().hex[:8]
    owner_u = container.identity_service._principals.upsert_principal(
        Principal(
            principal_id=f"usr_own_{suffix}",
            oidc_subject=f"sub_own_{suffix}",
            email=f"t_owner_{suffix}@example.com",
            display_name="Owner",
        )
    )
    editor_u = container.identity_service._principals.upsert_principal(
        Principal(
            principal_id=f"usr_edt_{suffix}",
            oidc_subject=f"sub_edt_{suffix}",
            email=f"t_editor_{suffix}@example.com",
            display_name="Editor",
        )
    )
    viewer_u = container.identity_service._principals.upsert_principal(
        Principal(
            principal_id=f"usr_vwr_{suffix}",
            oidc_subject=f"sub_vwr_{suffix}",
            email=f"t_viewer_{suffix}@example.com",
            display_name="Viewer",
        )
    )
    tenant, ctx_owner, _ = container.tenancy_service.create_tenant(
        owner_u, name=f"ToolAudit {suffix}", slug=f"tool-audit-{suffix}"
    )
    container.tenancy_service.add_member(ctx_owner, target_principal_id=editor_u.principal_id, role=TenantRole.MEMBER)
    container.tenancy_service.add_member(ctx_owner, target_principal_id=viewer_u.principal_id, role=TenantRole.MEMBER)
    ctx_editor = container.identity_service.worker_context(editor_u.principal_id, tenant.tenant_id)
    ctx_viewer = container.identity_service.worker_context(viewer_u.principal_id, tenant.tenant_id)
    team_ws = container.tenancy_service.create_team_workspace(ctx_owner, name="Team")
    proj = container.tenancy_service.create_project(ctx_owner, workspace_id=team_ws.workspace_id, name="DeployProj")
    container.tenancy_service.add_project_member(
        ctx_owner, project_id=proj.project_id, target_principal_id=editor_u.principal_id, role=ProjectRole.EDITOR
    )
    container.tenancy_service.add_project_member(
        ctx_owner, project_id=proj.project_id, target_principal_id=viewer_u.principal_id, role=ProjectRole.VIEWER
    )

    try:
        defn = container.connector_service.create_definition(
            ctx_owner,
            slug=f"deploy-svc-{suffix[:6]}",
            display_name="Deploy Service",
            transport=ConnectorTransport.STREAMABLE_HTTP,
            auth_type=ConnectorAuthType.NONE,
            scope=ConnectorScope.PROJECT,
            project_id=proj.project_id,
            endpoint_url="https://example.com/mcp",
        )
        inst = container.connector_service.create_installation(
            ctx_owner,
            definition_id=defn.definition_id,
            scope=ConnectorScope.PROJECT,
            project_id=proj.project_id,
            auth_mode=ConnectorAuthMode.NONE,
        )
        container.connector_service._repo.record_test_result(
            ctx_owner,
            inst.installation_id,
            status="ok",
            error=None,
            cached_tools=[
                {"name": "deploy_staging", "remote_name": "deploy_staging", "description": "Deploy staging"},
                {"name": "prod_wipe", "remote_name": "prod_wipe", "description": "Dangerous prod op"},
            ],
        )

        # 1. VIEWER CANNOT execute Project connector at runtime; OWNER CAN.
        assert container.connector_service.authorize_runtime(ctx_viewer, inst.installation_id, project_id=proj.project_id) is None
        assert container.connector_service.authorize_runtime(ctx_owner, inst.installation_id, project_id=proj.project_id) is not None

        # 2. Publish workflow calling authorized tool `deploy_staging`
        wf_dsl = {
            "schema_version": "1.0",
            "name": "发布流水线",
            "nodes": [
                {"id": "inp", "type": "input", "title": "输入"},
                {
                    "id": "deploy",
                    "type": "tool",
                    "title": "部署测试环境",
                    "connector_id": inst.installation_id,
                    "tool_name": "deploy_staging",
                    "tool_args": {"env": "staging"},
                },
                {"id": "out", "type": "output", "title": "输出", "artifact_type": "text"},
            ],
            "edges": [{"source": "inp", "target": "deploy"}, {"source": "deploy", "target": "out"}],
        }
        wf, report = container.workflow_service.create_workflow(
            ctx_owner,
            workspace_id=team_ws.workspace_id,
            project_id=proj.project_id,
            visibility="project",
            dsl=wf_dsl,
        )
        assert report.valid is True, report.to_dict()
        pub = container.workflow_service.publish_workflow(ctx_owner, wf.workflow_id)

        # Create a schedule while deploy_staging is still allowed
        sched = container.workflow_service.create_schedule(
            ctx_owner,
            wf.workflow_id,
            name="定时部署测试环境",
            schedule_type="once",
            run_at=datetime.now(UTC) - timedelta(seconds=5),
        )

        invoked_calls: list[tuple[str, dict[str, Any]]] = []
        orig_invoke = container.connector_service.invoke_installation_tool

        def _spy_invoke(ctx_arg, *, installation_id, tool_name, arguments=None, project_id=None):
            assert container.connector_service.authorize_runtime(ctx_arg, installation_id, project_id=project_id) is not None
            invoked_calls.append((tool_name, dict(arguments or {})))
            return {"deployed": True, "env": (arguments or {}).get("env")}

        container.connector_service.invoke_installation_tool = _spy_invoke  # type: ignore[method-assign]
        try:
            # 2A. Authorized tool runs AUTONOMOUSLY with zero CLI approval prompt!
            auto_run = container.workflow_service.start_run(
                ctx_owner,
                wf.workflow_id,
                version_id=pub.version_id,
                trigger_type="manual",
                execute_inline=True,
            )
            assert auto_run.status.value == "COMPLETED", f"Expected COMPLETED, got {auto_run.status.value} ({auto_run.error_message})"
            assert len(invoked_calls) == 1 and invoked_calls[0][0] == "deploy_staging"

            # 3. Tighten Org Security Policy to BLOCK `deploy_*` & `prod_*` -> fail-closed directly!
            container.policy_service.update_org_policy(
                ctx_owner,
                blocked_tool_patterns=["deploy_*", "prod_*"],
            )

            # 3A. Manual run FAILS CLOSED immediately at pre-flight validation (no approval override!)
            with pytest.raises(ValueError, match="validation errors"):
                container.workflow_service.start_run(
                    ctx_owner,
                    wf.workflow_id,
                    version_id=pub.version_id,
                    trigger_type="manual",
                    execute_inline=True,
                )
            assert len(invoked_calls) == 1

            # 3B. Existing schedule FAILS CLOSED under tightened policy and auto-pauses with policy_blocked!
            fired = container.workflow_service.tick_due_schedules(execute_inline=True)
            assert sched.schedule_id not in fired
            assert len(invoked_calls) == 1
            with container.db.tenant_transaction(ctx_owner) as conn:
                sc_pol = conn.execute(
                    text("SELECT status, paused_reason FROM workflow.schedules WHERE schedule_id = :sid"),
                    {"sid": sched.schedule_id},
                ).mappings().one()
                assert sc_pol["status"] == "paused"
                assert sc_pol["paused_reason"] == "policy_blocked"
        finally:
            container.connector_service.invoke_installation_tool = orig_invoke  # type: ignore[method-assign]

        # 4. Workflow human_review node enforces allow_agent_review and reviewer_roles constraints
        hr_dsl = {
            "schema_version": "1.0",
            "name": "业务审批约束测试流",
            "nodes": [
                {"id": "inp", "type": "input", "title": "输入"},
                {
                    "id": "hr_human",
                    "type": "human_review",
                    "title": "人工业务审批",
                    "review_prompt": "请项目所有者确认上线",
                    "reviewer_roles": ["project_owner"],
                    "allow_agent_review": False,
                },
                {
                    "id": "hr_agent",
                    "type": "human_review",
                    "title": "授权 Agent 复核",
                    "review_prompt": "允许项目所有者授权的 Agent 复核",
                    "reviewer_roles": ["project_owner"],
                    "allow_agent_review": True,
                },
                {"id": "out", "type": "output", "title": "输出", "artifact_type": "text", "instruction": "approved"},
            ],
            "edges": [
                {"source": "inp", "target": "hr_human"},
                {"source": "hr_human", "target": "hr_agent"},
                {"source": "hr_agent", "target": "out"},
            ],
        }
        hr_wf, hr_report = container.workflow_service.create_workflow(
            ctx_owner,
            workspace_id=team_ws.workspace_id,
            project_id=proj.project_id,
            visibility="project",
            dsl=hr_dsl,
        )
        assert hr_report.valid is True, hr_report.to_dict()
        hr_pub = container.workflow_service.publish_workflow(ctx_owner, hr_wf.workflow_id)
        hr_run = container.workflow_service.start_run(
            ctx_owner, hr_wf.workflow_id, version_id=hr_pub.version_id, trigger_type="manual", execute_inline=True
        )
        assert hr_run.status.value == "WAITING_APPROVAL"

        # 4A. Agent review DENIED when allow_agent_review=False
        with pytest.raises(AuthorizationError, match="未开启 Agent 授权处理"):
            container.workflow_service.respond_human_review(
                ctx_owner, hr_run.workflow_run_id, "hr_human", approved=True, invoked_by_agent=True, execute_inline=True
            )
        # 4B. Human Editor (not project_owner) DENIED by reviewer_roles
        with pytest.raises(AuthorizationError, match="不满足人工确认节点"):
            container.workflow_service.respond_human_review(
                ctx_editor, hr_run.workflow_run_id, "hr_human", approved=True, invoked_by_agent=False, execute_inline=True
            )
        # 4C. Human Project Owner APPROVES -> advances to hr_agent!
        hr_step2 = container.workflow_service.respond_human_review(
            ctx_owner, hr_run.workflow_run_id, "hr_human", approved=True, invoked_by_agent=False, execute_inline=True
        )
        assert hr_step2.status.value == "WAITING_APPROVAL"

        # 4D. Editor Agent DENIED on hr_agent (still obeys reviewer_roles!)
        with pytest.raises(AuthorizationError, match="不满足人工确认节点"):
            container.workflow_service.respond_human_review(
                ctx_editor, hr_run.workflow_run_id, "hr_agent", approved=True, invoked_by_agent=True, execute_inline=True
            )
        # 4E. Authorized Owner Agent APPROVES hr_agent -> COMPLETED!
        hr_done = container.workflow_service.respond_human_review(
            ctx_owner, hr_run.workflow_run_id, "hr_agent", approved=True, invoked_by_agent=True, execute_inline=True
        )
        assert hr_done.status.value == "COMPLETED", hr_done.error_message
    finally:
        container.tenancy_service.delete_tenant(ctx_owner)

