"""Integration tests for Sprint F3 AI-native Workflows: immutable versions, parallel DAG, human review, recovery, schedules & lazy discovery."""

from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from docx import Document
from fastapi.testclient import TestClient

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.contracts.runtime import RuntimeScope
from packages.platform_core.application.agent_workflows import WORKFLOW_CAPABILITY_ID, WorkflowCapabilityProvider
from packages.runtime_adapter.dynamic_capabilities import CapabilityDiscoveryService


def _login(client: TestClient, *, email: str, display_name: str) -> dict[str, str]:
    tok = client.post("/api/v1/auth/dev-token", json={"email": email, "display_name": display_name}).json()["access_token"]
    client.headers["Authorization"] = f"Bearer {tok}"
    me = client.get("/api/v1/me").json()
    t = client.post("/api/v1/tenants", json={"name": f"{display_name} Org", "slug": f"wf-{uuid.uuid4().hex[:8]}"}).json()
    client.headers["X-Tenant-Id"] = t["tenant_id"]
    return {
        "principal_id": me["principal_id"],
        "tenant_id": t["tenant_id"],
        "workspace_id": t["personal_workspace_id"],
    }


@pytest.mark.integration
def test_f3_workflow_lifecycle_parallel_human_review_docx_recovery_and_schedule_revocation() -> None:
    container = build_container(PlatformSettings(knowledge_model_id=None))
    app = create_app(container)
    try:
        with TestClient(app) as alice, TestClient(app) as bob:
            a = _login(alice, email=f"wf_alice_{uuid.uuid4().hex[:8]}@example.com", display_name="Alice")
            b = _login(bob, email=f"wf_bob_{uuid.uuid4().hex[:8]}@example.com", display_name="Bob")

            # Upload a real knowledge doc into Alice's Base for deterministic Knowledge node retrieval.
            up = alice.post(
                "/api/v1/files/uploads",
                data={"workspace_id": a["workspace_id"]},
                files={"file": ("project_log.md", b"# Weekly Log\nCompleted Q4 milestone WF-M9 with zero downtime.\n", "text/markdown")},
            )
            assert up.status_code == 201, up.text

            # 1. Create workflow draft with parallel knowledge + condition + merge + human_review + docx output.
            dsl = {
                "schema_version": "1.0",
                "name": "每周项目周报",
                "description": "检索项目进展、人工确认并生成 Word 周报",
                "inputs": {"keyword": {"type": "string", "required": True, "default": "WF-M9"}},
                "nodes": [
                    {"id": "inp", "type": "input", "title": "接收参数"},
                    {"id": "par", "type": "parallel", "title": "并行收集"},
                    {"id": "kb_a", "type": "knowledge", "title": "检索项目记录", "query": "{{inputs.keyword}}"},
                    {"id": "kb_b", "type": "knowledge", "title": "复核里程碑", "query": "milestone"},
                    {"id": "mrg", "type": "merge", "title": "汇总资料"},
                    {"id": "cond", "type": "condition", "title": "命中校验", "expression": "nodes.kb_a.count > 0"},
                    {"id": "skip_branch", "type": "output", "title": "空结果分支", "artifact_type": "text"},
                    {"id": "rev", "type": "human_review", "title": "人工确认周报", "review_prompt": "请确认周报内容"},
                    {"id": "doc_out", "type": "output", "title": "生成 Word 周报", "artifact_type": "docx", "artifact_filename": "weekly_report"},
                ],
                "edges": [
                    {"source": "inp", "target": "par"},
                    {"source": "par", "target": "kb_a"},
                    {"source": "par", "target": "kb_b"},
                    {"source": "kb_a", "target": "mrg"},
                    {"source": "kb_b", "target": "mrg"},
                    {"source": "mrg", "target": "cond"},
                    {"source": "cond", "target": "rev", "condition_label": "true"},
                    {"source": "cond", "target": "skip_branch", "condition_label": "false"},
                    {"source": "rev", "target": "doc_out"},
                ],
            }
            created = alice.post("/api/v1/workflows", json={"workspace_id": a["workspace_id"], "dsl": dsl})
            assert created.status_code == 201, created.text
            wf_id = created.json()["workflow_id"]
            assert created.json()["validation"]["valid"] is True

            # 2. Test run (safe test mode auto-passes human review and blocks real side effects).
            test_run = alice.post(
                f"/api/v1/workflows/{wf_id}/runs",
                json={"trigger_type": "test", "inputs": {"keyword": "WF-M9"}, "execute_inline": True},
            )
            assert test_run.status_code == 201, test_run.text
            assert test_run.json()["status"] == "COMPLETED"
            test_nodes = {n["node_id"]: n for n in test_run.json()["nodes"]}
            assert test_nodes["skip_branch"]["status"] == "SKIPPED"
            assert test_nodes["doc_out"]["status"] == "COMPLETED"

            # 3. Publish immutable version 1, then patch draft -> published v1 stays unchanged!
            pub = alice.post(f"/api/v1/workflows/{wf_id}/publish")
            assert pub.status_code == 201, pub.text
            v1_id = pub.json()["version_id"]
            assert pub.json()["version_num"] == 1

            patched = alice.patch(
                f"/api/v1/workflows/{wf_id}/draft",
                json={"operations": [{"op": "set_metadata", "name": "每周项目周报-草稿v2"}]},
            )
            assert patched.status_code == 200, patched.text
            assert patched.json()["name"] == "每周项目周报-草稿v2"

            # 4. Manual run on v1 -> pauses cleanly at human_review (WAITING_APPROVAL) & appears in /attention!
            manual = alice.post(
                f"/api/v1/workflows/{wf_id}/runs",
                json={"trigger_type": "manual", "version_id": v1_id, "inputs": {"keyword": "WF-M9"}, "execute_inline": True},
            )
            assert manual.status_code == 201, manual.text
            wfr_id = manual.json()["workflow_run_id"]
            assert manual.json()["status"] == "WAITING_APPROVAL"

            # Check /api/v1/attention surfaces the waiting workflow review.
            att = alice.get("/api/v1/attention").json()
            assert any(item["item_id"] == f"wfr:{wfr_id}" for item in att), att

            # Approve human review -> resumes and produces real openable DOCX artifact!
            approved = alice.post(
                f"/api/v1/workflow-runs/{wfr_id}/nodes/rev/respond",
                json={"approved": True, "comment": "确认发布", "execute_inline": True},
            )
            assert approved.status_code == 200, approved.text
            assert approved.json()["status"] == "COMPLETED"
            final_nodes = {n["node_id"]: n for n in approved.json()["nodes"]}
            # Completed upstream nodes (kb_a, kb_b) were NOT replayed!
            assert final_nodes["kb_a"]["attempt"] == 1
            assert final_nodes["kb_b"]["attempt"] == 1
            assert final_nodes["doc_out"]["artifact_ids"]
            file_id = final_nodes["doc_out"]["artifact_ids"][0]
            raw_docx = alice.get(f"/api/v1/files/{file_id}/content")
            assert raw_docx.status_code == 200
            doc = Document(io.BytesIO(raw_docx.content))
            full_text = "\n".join(p.text for p in doc.paragraphs)
            assert "WF-M9" in full_text

            # 5. Cross-tenant isolation: Bob cannot see Alice's workflow or run!
            assert bob.get(f"/api/v1/workflows/{wf_id}").status_code == 404
            assert bob.get(f"/api/v1/workflow-runs/{wfr_id}").status_code == 404

            # 6. Schedule creation, live trigger, pause/resume, and revocation when member removed from org!
            sched_resp = alice.post(
                f"/api/v1/workflows/{wf_id}/schedules",
                json={
                    "name": "即刻测试定时",
                    "schedule_type": "once",
                    "run_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
                    "inputs": {"keyword": "WF-M9"},
                },
            )
            assert sched_resp.status_code == 201, sched_resp.text
            assert sched_resp.json()["schedule_id"].startswith("wfs_")
            fired = container.workflow_service.tick_due_schedules(execute_inline=True)
            assert len(fired) >= 1

            # Invite Bob to Alice's tenant, have Bob create a schedule, then revoke Bob -> schedule auto-revokes!
            add_b = alice.post("/api/v1/tenants/members", json={"principal_id": b["principal_id"], "role": "org_admin"})
            assert add_b.status_code == 201
            bob.headers["X-Tenant-Id"] = a["tenant_id"]
            b_ws = bob.get("/api/v1/workspaces").json()[0]["workspace_id"]
            b_wf = bob.post("/api/v1/workflows", json={"workspace_id": b_ws, "dsl": dsl}).json()["workflow_id"]
            b_pub = bob.post(f"/api/v1/workflows/{b_wf}/publish")
            assert b_pub.status_code == 201
            b_sc = bob.post(
                f"/api/v1/workflows/{b_wf}/schedules",
                json={"name": "Bob定时", "schedule_type": "once", "run_at": (datetime.now(UTC) - timedelta(seconds=5)).isoformat()},
            ).json()["schedule_id"]
            # Remove Bob from tenant
            rem_b = alice.delete(f"/api/v1/tenants/members/{b['principal_id']}")
            assert rem_b.status_code == 204
            container.workflow_service.tick_due_schedules(execute_inline=True)
            alice_ctx = container.identity_service.worker_context(a["principal_id"], a["tenant_id"])
            sc_row = container.workflow_service._repo.get_schedule(alice_ctx, b_sc)
            assert sc_row is not None and sc_row.status in {"paused", "revoked"}
            assert sc_row.last_run_id is None
            assert container.db.scalar(
                alice_ctx, "SELECT count(*) FROM workflow.runs WHERE schedule_id=:sid", sid=b_sc,
            ) == 0

            # 7. Lazy Dynamic Discovery check: ZERO pre_discovery_hint; normal Q&A does NOT match workflow!
            provider = WorkflowCapabilityProvider(
                workflow_service=container.workflow_service,
                workspace_id=a["workspace_id"],
                project_id=None,
                conversation_id="conv_test",
                branch_id="br_test",
                resolve_context=container.identity_service.worker_context,
            )
            scope = RuntimeScope(
                tenant_id=a["tenant_id"],
                principal_id=a["principal_id"],
                workspace_id=a["workspace_id"],
                conversation_id="conv_test",
                branch_id="br_test",
                runtime_thread_id="th_test",
                run_id="run_test",
                workspace_root=container.settings.runtime_data_dir,  # type: ignore[arg-type]
            )
            assert provider.pre_discovery_hint(scope) is None
            discovery = CapabilityDiscoveryService([provider])
            assert discovery.discover("解释 Python GIL", scope) == []
            wf_matches = discovery.discover("创建一个每周五生成周报的自动化工作流", scope)
            assert any(m.manifest.capability_id == WORKFLOW_CAPABILITY_ID for m in wf_matches)
    finally:
        container.close()
