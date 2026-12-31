"""Comprehensive real-PostgreSQL 17 enterprise acceptance tests for the workflow refactor.

Covers EVERY mandatory scenario in Section 01 & Section 08 against real PostgreSQL 17 (RLS as dap_app),
real FastAPI routes, multi-connection concurrency, Worker dispatch intent recovery, and our runnable
OA outbound-HTTP consumer (`docs/examples/oa_workflow_client.py`).
"""

from __future__ import annotations

import json
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.platform_core.adapters.postgres.workflows import _append_domain_events_in_tx
from packages.platform_core.domain.identity import AuthorizationError, Principal
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.platform_core.domain.workflow_wire import version_ref_slug
from packages.platform_core.domain.workflows import WorkflowRunStatus

pytestmark = pytest.mark.integration


def _make_oa_po_dsl(
    *,
    mgr_pid: str,
    fin_pid: str,
    gm_pid: str,
    name: str = "企业采购逐级审批 V2",
) -> dict[str, Any]:
    """¥65,000 PO workflow: Manager -> >50k ? (Finance -> GM) : ELSE -> Single OA Writeback -> Output."""
    return {
        "schema_version": "1.0",
        "name": name,
        "inputs": {
            "order_no": {"type": "string", "required": True},
            "amount": {"type": "number", "required": True},
            "applicant_phone": {"type": "string", "required": False, "default": "13800138000"},
        },
        "input_contract": {"format": "json", "xml_root": "request", "carry_files": False},
        "nodes": [
            {"id": "in_1", "type": "input", "title": "接收 OA 采购单"},
            {
                "id": "mgr_review",
                "type": "human_review",
                "title": "主管审批",
                "review_prompt": "请主管审批采购单 {{inputs.order_no}}（金额 ¥{{inputs.amount}}）",
                "reviewer_principal_ids": [mgr_pid],
                "on_reject": "cancel",
            },
            {
                "id": "amt_route",
                "type": "condition",
                "title": "金额路由（>5万走财务与总经理）",
                "cases": [{"id": "over_50k", "label": "金额 > 50,000", "expression": "inputs.amount > 50000"}],
            },
            {
                "id": "fin_review",
                "type": "human_review",
                "title": "财务审批",
                "review_prompt": "请财务复核大额采购单 {{inputs.order_no}}",
                "reviewer_principal_ids": [fin_pid],
            },
            {
                "id": "gm_review",
                "type": "human_review",
                "title": "总经理终审",
                "review_prompt": "请总经理终审 {{inputs.order_no}}",
                "reviewer_principal_ids": [gm_pid],
            },
            {
                "id": "oa_writeback",
                "type": "tool",
                "title": "回写 OA 审批结果",
                "connector_id": "slot:oa_writeback",
                "tool_name": "write_po_status",
                "has_side_effect": True,
                "tool_args": {
                    "order_no": "{{inputs.order_no}}",
                    "amount": "{{inputs.amount}}",
                    "decision": "{{approval.final_decision}}",
                },
            },
            {
                "id": "out_approved",
                "type": "output",
                "title": "审批通过输出",
                "output_contract": {"format": "json", "xml_root": "response", "carry_files": False},
                "output_fields": {
                    "order_no": {"type": "string", "required": True, "value_template": "{{inputs.order_no}}"},
                    "final_decision": {"type": "string", "required": True, "value_template": "{{approval.final_decision}}"},
                    "approval_level": {"type": "string", "required": True, "value_template": "{{approval.approval_level}}"},
                    "phone_masked": {"type": "string", "required": False, "value_template": "{{inputs.applicant_phone}}"},
                },
                "masking_policy": {
                    "enabled": True,
                    "apply_to": ["api_response"],
                    "strategy": "mask_partial",
                    "presets": ["phone_cn"],
                },
            },
            {
                "id": "out_rejected",
                "type": "output",
                "title": "审批驳回输出",
                "output_contract": {"format": "json", "xml_root": "response", "carry_files": False},
                "output_fields": {
                    "order_no": {"type": "string", "required": True, "value_template": "{{inputs.order_no}}"},
                    "final_decision": {"type": "string", "required": True, "value_template": "{{approval.final_decision}}"},
                    "rejected_reason": {"type": "string", "required": False, "value_template": "{{approval.rejected_reason}}"},
                },
            },
        ],
        "edges": [
            {"source": "in_1", "target": "mgr_review"},
            {"source": "mgr_review", "target": "amt_route", "condition_label": "approved"},
            {"source": "mgr_review", "target": "out_rejected", "condition_label": "rejected"},
            {"source": "amt_route", "target": "fin_review", "condition_label": "over_50k"},
            {"source": "amt_route", "target": "oa_writeback", "condition_label": "else"},
            {"source": "fin_review", "target": "gm_review", "condition_label": "approved"},
            {"source": "fin_review", "target": "out_rejected", "condition_label": "rejected"},
            {"source": "gm_review", "target": "oa_writeback", "condition_label": "approved"},
            {"source": "gm_review", "target": "out_rejected", "condition_label": "rejected"},
            {"source": "oa_writeback", "target": "out_approved"},
        ],
    }


class _CountingConnectorDouble:
    """Isolated environment-aware connector double tracking exact PROD vs TEST write counts."""

    def __init__(self, *, prod_id: str, test_id: str) -> None:
        self.prod_id = prod_id
        self.test_id = test_id
        self.calls: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._repo = SimpleNamespace(
            get_installation=lambda ctx, cid: SimpleNamespace(
                installation_id=cid,
                definition_id=f"def_{cid}",
                scope=SimpleNamespace(value="organization"),
                enabled=True,
                revoked_at=None,
                cached_tools=[],
            ),
            get_definition=lambda ctx, did: SimpleNamespace(
                definition_id=did,
                display_name=did,
                transport=SimpleNamespace(value="mcp_http"),
                auth_type=SimpleNamespace(value="none"),
                enabled=True,
            ),
        )

    @property
    def prod_write_count(self) -> int:
        with self._lock:
            return sum(1 for c in self.calls if c["installation_id"] == self.prod_id)

    @property
    def test_write_count(self) -> int:
        with self._lock:
            return sum(1 for c in self.calls if c["installation_id"] == self.test_id)

    def authorize_runtime(self, ctx: TenantContext, installation_id: str, *, project_id: str | None = None) -> Any:
        return SimpleNamespace(
            installation=SimpleNamespace(installation_id=installation_id, cached_tools=[]),
            definition=SimpleNamespace(display_name=installation_id, slug=installation_id),
            tool_policies={},
            allowed_remote_tools=None,
        )

    def invoke_installation_tool(
        self,
        ctx: TenantContext,
        *,
        installation_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        project_id: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            self.calls.append(
                {
                    "installation_id": installation_id,
                    "tool_name": tool_name,
                    "arguments": dict(arguments),
                    "tenant_id": ctx.tenant_id,
                }
            )
        return {"written": True, "target": installation_id, "side_effect_id": arguments.get("side_effect_id")}


def _bootstrap_org(container: Any, suffix: str) -> dict[str, Any]:
    def _mk(role_tag: str, display: str) -> Principal:
        return container.identity_service._principals.upsert_principal(
            Principal(
                principal_id=f"usr_{role_tag}_{suffix}",
                oidc_subject=f"sub_{role_tag}_{suffix}",
                email=f"{role_tag}-{suffix}@acme.local",
                display_name=display,
            )
        )

    owner = _mk("own", "管理员")
    mgr = _mk("mgr", "部门主管")
    fin = _mk("fin", "财务总监")
    gm = _mk("gm", "总经理")

    tenant, _ctx_created, owner_ws = container.tenancy_service.create_tenant(
        owner, name=f"Enterprise Org {suffix}", slug=f"ent-org-{suffix}"
    )
    ctx_owner = container.identity_service.resolve_tenant_context(owner, tenant.tenant_id)
    for p, role in ((mgr, TenantRole.MEMBER), (fin, TenantRole.MEMBER), (gm, TenantRole.MEMBER)):
        container.tenancy_service.add_member(ctx_owner, target_principal_id=p.principal_id, role=role)
    return {
        "tenant": tenant,
        "ws": owner_ws,
        "owner": owner,
        "mgr": mgr,
        "fin": fin,
        "gm": gm,
        "ctx_owner": ctx_owner,
        "ctx_mgr": container.identity_service.resolve_tenant_context(mgr, tenant.tenant_id),
        "ctx_fin": container.identity_service.resolve_tenant_context(fin, tenant.tenant_id),
        "ctx_gm": container.identity_service.resolve_tenant_context(gm, tenant.tenant_id),
    }


def test_enterprise_po_65000_full_lifecycle_isolation_keys_and_oa_consumer(tmp_path: Path) -> None:
    """Section 01 + 08 Rows 1, 2, 3, 8, 9 end-to-end against real PG 17 + FastAPI + OA consumer."""
    container = build_container(PlatformSettings())
    suffix = uuid.uuid4().hex[:8]
    prod_conn_id = f"ins_oa_prod_{suffix}"
    test_conn_id = f"ins_oa_test_{suffix}"
    conn_double = _CountingConnectorDouble(prod_id=prod_conn_id, test_id=test_conn_id)
    container.workflow_service._connectors = conn_double
    # Use deterministic in-process async reconciler mode (no inline execution on HTTP invoke thread)
    container.workflow_service._dispatch_workflow = None
    app = create_app(container)

    try:
        org1 = _bootstrap_org(container, f"a{suffix}")
        org2 = _bootstrap_org(container, f"b{suffix}")
        svc = container.workflow_service
        ctx_owner: TenantContext = org1["ctx_owner"]
        ctx_mgr: TenantContext = org1["ctx_mgr"]
        ctx_fin: TenantContext = org1["ctx_fin"]
        ctx_gm: TenantContext = org1["ctx_gm"]

        # Create tenant-shared PO workflow, configure environment connector mappings, publish V1 and V2
        dsl_v1 = _make_oa_po_dsl(
            mgr_pid=org1["mgr"].principal_id,
            fin_pid=org1["fin"].principal_id,
            gm_pid=org1["gm"].principal_id,
            name="企业采购审批 V1",
        )
        wf, report = svc.create_workflow(ctx_owner, workspace_id=org1["ws"].workspace_id, visibility="tenant", dsl=dsl_v1)
        assert report.valid
        svc.update_environment_configs(
            ctx_owner,
            wf.workflow_id,
            {
                "prod": {"connector_bindings": {"slot:oa_writeback": prod_conn_id}},
                "test": {"connector_bindings": {"slot:oa_writeback": test_conn_id}},
                "debug": {"connector_bindings": {}},
            },
        )
        ver1 = svc.publish_workflow(ctx_owner, wf.workflow_id, name="V1 Legacy")
        dsl_v2 = _make_oa_po_dsl(
            mgr_pid=org1["mgr"].principal_id,
            fin_pid=org1["fin"].principal_id,
            gm_pid=org1["gm"].principal_id,
            name="企业采购审批 V2",
        )
        svc.update_draft(ctx_owner, wf.workflow_id, dsl_v2)
        ver2 = svc.publish_workflow(ctx_owner, wf.workflow_id, name="V2 Production")
        vref1 = version_ref_slug(ver1.version_num, ver1.dsl_hash)
        vref2 = version_ref_slug(ver2.version_num, ver2.dsl_hash)

        # Create Applications (OA Primary + Partner ERP) & Deployments (PROD V2, TEST V2, PROD V1)
        app_oa = svc.create_application(ctx_owner, wf.workflow_id, name="OA 采购系统")
        app_erp = svc.create_application(ctx_owner, wf.workflow_id, name="ERP 协同系统")

        dep_prod_v2 = svc.create_deployment(
            ctx_owner, wf.workflow_id, version_id=ver2.version_id, environment="prod",
            application_ids=[app_oa.application_id, app_erp.application_id],
        )
        dep_test_v2 = svc.create_deployment(
            ctx_owner, wf.workflow_id, version_id=ver2.version_id, environment="test",
            application_ids=[app_oa.application_id],
        )
        dep_prod_v1 = svc.create_deployment(
            ctx_owner, wf.workflow_id, version_id=ver1.version_id, environment="prod",
            application_ids=[app_oa.application_id],
        )

        # Create Keys
        key_oa_prod_rec, key_oa_prod = svc.create_api_key(
            ctx_owner, wf.workflow_id, name="OA PROD V2 Key",
            deployment_id=dep_prod_v2.deployment_id, application_id=app_oa.application_id,
            scopes=["invoke", "read_run", "read_events"],
        )
        _, key_oa_test = svc.create_api_key(
            ctx_owner, wf.workflow_id, name="OA TEST V2 Key",
            deployment_id=dep_test_v2.deployment_id, application_id=app_oa.application_id,
            scopes=["invoke", "read_run", "read_events"],
        )
        _, key_erp_prod = svc.create_api_key(
            ctx_owner, wf.workflow_id, name="ERP PROD V2 Key",
            deployment_id=dep_prod_v2.deployment_id, application_id=app_erp.application_id,
            scopes=["invoke", "read_run", "read_events"],
        )
        _, key_oa_v1 = svc.create_api_key(
            ctx_owner, wf.workflow_id, name="OA PROD V1 Key",
            deployment_id=dep_prod_v1.deployment_id, application_id=app_oa.application_id,
            scopes=["invoke", "read_run", "read_events"],
        )
        # Delegated approval key explicitly allowlisting manager ONLY
        _, key_delegated_mgr = svc.create_api_key(
            ctx_owner, wf.workflow_id, name="OA Delegated Approver Key",
            deployment_id=dep_prod_v2.deployment_id, application_id=app_oa.application_id,
            scopes=["read_run", "respond_review"],
            allowed_delegated_approvers=[org1["mgr"].principal_id],
        )

        # Modify V3 draft concurrently while V2 is live -> must NEVER affect V2!
        dsl_v3 = dict(dsl_v2)
        dsl_v3["name"] = "企业采购审批 V3 草稿修改中"
        svc.update_draft(ctx_owner, wf.workflow_id, dsl_v3)

        client = TestClient(app)
        base_v2 = f"/api/v1/workflows/{wf.workflow_id}/versions/{vref2}"
        base_v1 = f"/api/v1/workflows/{wf.workflow_id}/versions/{vref1}"

        # 1) Async submit ¥65,000 PO + timeout retry deduplication + 409 on payload mutation
        po_payload = {"order_no": "PO-65000", "amount": 65000, "applicant_phone": "13912345678"}
        r1 = client.post(
            f"{base_v2}/invoke?mode=async",
            json=po_payload,
            headers={
                "X-Workflow-Api-Key": key_oa_prod,
                "Idempotency-Key": "oa-po-65000-idem-1",
                "X-Business-Key": "OA-PO-2026-0065",
            },
        )
        assert r1.status_code == 202, r1.text
        assert "Location" in r1.headers and "Retry-After" in r1.headers
        run_65k_id = r1.json()["run_id"]
        assert r1.json()["business_key"] == "OA-PO-2026-0065"
        assert r1.json()["environment"] == "prod"
        assert r1.json()["status"] == "PENDING"  # Async MUST NOT run inline in HTTP thread!

        # Retry with identical Idempotency-Key -> returns EXACT SAME run_id
        r1_retry = client.post(
            f"{base_v2}/invoke?mode=async",
            json=po_payload,
            headers={
                "X-Workflow-Api-Key": key_oa_prod,
                "Idempotency-Key": "oa-po-65000-idem-1",
                "X-Business-Key": "OA-PO-2026-0065",
            },
        )
        assert r1_retry.status_code == 202
        assert r1_retry.json()["run_id"] == run_65k_id

        # Same Idempotency-Key with DIFFERENT payload -> 409 Conflict
        r1_conflict = client.post(
            f"{base_v2}/invoke?mode=async",
            json={**po_payload, "amount": 99999},
            headers={
                "X-Workflow-Api-Key": key_oa_prod,
                "Idempotency-Key": "oa-po-65000-idem-1",
                "X-Business-Key": "OA-PO-2026-0065",
            },
        )
        assert r1_conflict.status_code == 409

        # Same business_key submitted in TEST V2, ERP PROD V2, and OA PROD V1 -> full isolation!
        r_test = client.post(
            f"{base_v2}/invoke?mode=async",
            json={"order_no": "PO-65000", "amount": 12000},
            headers={"X-Workflow-Api-Key": key_oa_test, "X-Business-Key": "OA-PO-2026-0065"},
        )
        assert r_test.status_code == 202
        run_test_id = r_test.json()["run_id"]
        assert run_test_id != run_65k_id

        r_erp = client.post(
            f"{base_v2}/invoke?mode=async",
            json={"order_no": "PO-65000", "amount": 15000},
            headers={"X-Workflow-Api-Key": key_erp_prod, "X-Business-Key": "OA-PO-2026-0065"},
        )
        assert r_erp.status_code == 202
        run_erp_id = r_erp.json()["run_id"]

        r_v1 = client.post(
            f"{base_v1}/invoke?mode=async",
            json={"order_no": "PO-65000", "amount": 10000},
            headers={"X-Workflow-Api-Key": key_oa_v1, "X-Business-Key": "OA-PO-2026-0065"},
        )
        assert r_v1.status_code == 202
        run_v1_id = r_v1.json()["run_id"]

        # Worker picks up all queued async dispatch intents cleanly (simulating worker waking up with no browsers open!)
        assert svc.reconcile_dispatch_intents(execute_inline_if_no_dispatcher=True) >= 4

        # Verify 7-tuple isolation across apps, environments, versions, and DEBUG null-version runs
        debug_run = svc.start_run(
            ctx_owner, wf.workflow_id, inputs={"order_no": "PO-DBG", "amount": 65000},
            environment="debug", debug_review_mode="auto_reject", execute_inline=True,
        )
        assert debug_run.status == WorkflowRunStatus.COMPLETED
        assert conn_double.prod_write_count == 0  # DEBUG had ZERO prod writes!

        # ERP key CANNOT view OA's PROD run; OA TEST key CANNOT view OA PROD run; V1 key CANNOT view V2 run; DEBUG null version_id CANNOT be read via V2 API
        assert client.get(f"{base_v2}/runs/{run_65k_id}", headers={"X-Workflow-Api-Key": key_erp_prod}).status_code == 403
        assert client.get(f"{base_v2}/runs/{run_65k_id}", headers={"X-Workflow-Api-Key": key_oa_test}).status_code == 403
        assert client.get(f"{base_v1}/runs/{run_65k_id}", headers={"X-Workflow-Api-Key": key_oa_v1}).status_code == 403
        assert client.get(f"{base_v2}/runs/{debug_run.workflow_run_id}", headers={"X-Workflow-Api-Key": key_oa_prod}).status_code == 403
        # Wrong version URL with V2 key -> 403
        assert client.get(f"{base_v1}/runs/{run_v1_id}", headers={"X-Workflow-Api-Key": key_oa_prod}).status_code == 403

        # Verify safe snapshot sanitization on GET /workflow-runs/{id}
        _run, _nodes, safe_snap, snap_ok = svc.get_safe_run_detail(ctx_owner, run_65k_id)
        assert snap_ok is True and safe_snap is not None
        assert "execution_auth" not in (safe_snap.get("metadata") or {})

        # 2) Verify ordinary key CANNOT approve even though creator (owner) has access; delegated key requires header & allowlist
        tasks_resp = client.get(f"{base_v2}/tasks?run_id={run_65k_id}", headers={"X-Workflow-Api-Key": key_oa_prod})
        assert tasks_resp.status_code == 200
        mgr_task_id = tasks_resp.json()["items"][0]["task_id"]

        # Ordinary key lacks respond_review -> 403
        assert client.post(
            f"{base_v2}/tasks/{mgr_task_id}/complete",
            json={"action": "approve"},
            headers={"X-Workflow-Api-Key": key_oa_prod},
        ).status_code == 403
        # Delegated key WITHOUT X-Delegated-Approver-Id -> 403
        assert client.post(
            f"{base_v2}/tasks/{mgr_task_id}/complete",
            json={"action": "approve"},
            headers={"X-Workflow-Api-Key": key_delegated_mgr},
        ).status_code == 403
        # Delegated key spoofing un-allowlisted approver -> 403
        assert client.post(
            f"{base_v2}/tasks/{mgr_task_id}/complete",
            json={"action": "approve"},
            headers={"X-Workflow-Api-Key": key_delegated_mgr, "X-Delegated-Approver-Id": org1["gm"].principal_id},
        ).status_code == 403
        # Empty decision {} -> 422
        assert client.post(
            f"{base_v2}/tasks/{mgr_task_id}/complete",
            json={},
            headers={"X-Workflow-Api-Key": key_delegated_mgr, "X-Delegated-Approver-Id": org1["mgr"].principal_id},
        ).status_code == 422

        # 3) Manager approves via delegated key -> advances to Finance; THEN Finance AND GM BOTH approve BEFORE OA's next poll!
        r_mgr = client.post(
            f"{base_v2}/tasks/{mgr_task_id}/complete?mode=async",
            json={"action": "approve", "comment": "业务必要，同意采购"},
            headers={
                "X-Workflow-Api-Key": key_delegated_mgr,
                "X-Delegated-Approver-Id": org1["mgr"].principal_id,
                "Idempotency-Key": "mgr-approve-65k",
            },
        )
        assert r_mgr.status_code == 202
        # Worker resumes from dispatch intent -> creates finance task
        assert svc.reconcile_dispatch_intents(execute_inline_if_no_dispatcher=True) >= 1

        # Platform Finance & GM both approve back-to-back BEFORE OA polls events!
        fin_task = svc.list_approval_tasks(ctx_fin, workflow_run_id=run_65k_id, status="pending")[0]
        svc.complete_approval_task(ctx_fin, fin_task.task_id, action="approve", comment="预算充足", execute_inline=True)
        gm_task = svc.list_approval_tasks(ctx_gm, workflow_run_id=run_65k_id, status="pending")[0]
        svc.complete_approval_task(ctx_gm, gm_task.task_id, action="approve", comment="同意执行", execute_inline=True)

        # Verify PROD writeback happened EXACTLY ONCE and phone number is masked in API response!
        assert conn_double.prod_write_count == 1
        assert conn_double.test_write_count == 0
        summary_resp = client.get(f"{base_v2}/runs/{run_65k_id}?view=summary", headers={"X-Workflow-Api-Key": key_oa_prod})
        assert summary_resp.status_code == 200
        env_done = summary_resp.json()
        assert env_done["status"] == "COMPLETED"
        assert env_done["next_poll_after"] is None
        assert env_done["data"]["order_no"] == "PO-65000"
        assert env_done["data"]["phone_masked"] == "139****5678"

        # 4) Verify OA outbound HTTP event consumer catches ALL 3 approvals & completion in strict order
        # AND test Key Rotation continuity!
        rotated_rec, key_oa_prod_v2 = svc.rotate_api_key(ctx_owner, wf.workflow_id, key_oa_prod_rec.api_key_id)
        ev_page1 = client.get(f"{base_v2}/events?limit=3", headers={"X-Workflow-Api-Key": key_oa_prod}).json()
        assert len(ev_page1["items"]) == 3
        assert ev_page1["has_more"] is True
        cursor_mid = ev_page1["next_cursor"]

        # Revoke old key -> fails immediately with 401; continue polling SAME cursor with ROTATED key seamlessly!
        svc.revoke_api_key(ctx_owner, wf.workflow_id, key_oa_prod_rec.api_key_id)
        assert client.get(f"{base_v2}/events?cursor={cursor_mid}", headers={"X-Workflow-Api-Key": key_oa_prod}).status_code == 401

        all_events = list(ev_page1["items"])
        cur = cursor_mid
        for _ in range(10):
            resp = client.get(f"{base_v2}/events?cursor={cur}&limit=50", headers={"X-Workflow-Api-Key": key_oa_prod_v2})
            assert resp.status_code == 200
            body = resp.json()
            all_events.extend(body["items"])
            cur = body["next_cursor"]
            if not body["has_more"]:
                break

        ev_types = [e["type"] for e in all_events if e["workflow_run_id"] == run_65k_id]
        assert "run.created" in ev_types
        assert ev_types.count("approval.created") == 3
        assert ev_types.count("approval.completed") == 3
        assert "run.completed" in ev_types
        # OA event stream MUST NOT contain ERP's or TEST's runs!
        assert all(e["workflow_run_id"] not in {run_erp_id, run_test_id, run_v1_id} for e in all_events)

        # Also test our actual LocalOAStateStore from docs/examples/oa_workflow_client.py for replay idempotency
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "docs" / "examples"))
        from oa_workflow_client import LocalOAStateStore

        oa_store = LocalOAStateStore(tmp_path / "oa_state.sqlite3")
        try:
            applied_first = oa_store.apply_event_batch("oa_prod_v2", all_events, cur)
            assert applied_first == len(all_events)
            # Replaying exact same batch after disconnect applies 0 duplicates!
            applied_replay = oa_store.apply_event_batch("oa_prod_v2", all_events, cur)
            assert applied_replay == 0
        finally:
            oa_store.close()

        # Verify approvals history endpoint returns all 3 levels
        approvals_resp = client.get(f"{base_v2}/runs/{run_65k_id}/approvals", headers={"X-Workflow-Api-Key": key_oa_prod_v2})
        assert approvals_resp.status_code == 200
        assert len(approvals_resp.json()["items"]) == 3

        # 5) Small amount (<=50,000) in TEST goes ELSE -> calls TEST connector ONLY (prod_write_count still 1!)
        test_task = svc.list_approval_tasks(ctx_mgr, workflow_run_id=run_test_id, status="pending")[0]
        svc.complete_approval_task(ctx_mgr, test_task.task_id, action="approve", comment="小额测试通过", execute_inline=True)
        assert conn_double.test_write_count == 1
        assert conn_double.prod_write_count == 1  # ZERO extra PROD writes!

        # 6) Rejection at Manager follows DSL rejected branch -> COMPLETED + business_outcome='rejected', 0 writebacks
        r_rej = client.post(
            f"{base_v2}/invoke?mode=sync",
            json={"order_no": "PO-REJ", "amount": 75000},
            headers={"X-Workflow-Api-Key": key_oa_prod_v2, "X-Business-Key": "OA-PO-REJ"},
        )
        assert r_rej.status_code == 202
        rej_run_id = r_rej.json()["run_id"]
        rej_task = svc.list_approval_tasks(ctx_mgr, workflow_run_id=rej_run_id, status="pending")[0]
        done_rej = svc.complete_approval_task(
            ctx_mgr, rej_task.task_id, action="reject", comment="预算超标驳回", execute_inline=True
        )
        assert done_rej.status == WorkflowRunStatus.COMPLETED
        assert done_rej.outputs.get("business_outcome") == "rejected"
        assert conn_double.prod_write_count == 1  # No writeback on reject!

        # 7) Single-node debug referencing PROD run MUST be denied (403); missing TEST connector slot rejected (403)
        with pytest.raises(AuthorizationError):
            svc.run_single_node(ctx_owner, wf.workflow_id, "amt_route", source_run_id=run_65k_id)

        # Remove TEST binding for slot:oa_writeback -> TEST run fails closed without falling back to PROD!
        svc.update_environment_configs(
            ctx_owner,
            wf.workflow_id,
            {
                "prod": {"connector_bindings": {"slot:oa_writeback": prod_conn_id}},
                "test": {"connector_bindings": {}},
                "debug": {"connector_bindings": {}},
            },
        )
        dep_test_missing = svc.create_deployment(
            ctx_owner, wf.workflow_id, version_id=ver2.version_id, environment="test",
            application_ids=[app_oa.application_id], connector_bindings={},
        )
        _, key_test_missing = svc.create_api_key(
            ctx_owner, wf.workflow_id, name="TEST Missing Slot Key",
            deployment_id=dep_test_missing.deployment_id, application_id=app_oa.application_id,
            scopes=["invoke", "read_run"],
        )
        r_miss = client.post(
            f"{base_v2}/invoke?mode=sync",
            json={"order_no": "PO-NO-SLOT", "amount": 5000},
            headers={"X-Workflow-Api-Key": key_test_missing},
        )
        miss_run_id = r_miss.json()["run_id"]
        miss_task = svc.list_approval_tasks(ctx_mgr, workflow_run_id=miss_run_id, status="pending")[0]
        failed_miss = svc.complete_approval_task(ctx_mgr, miss_task.task_id, action="approve", execute_inline=True)
        assert failed_miss.status == WorkflowRunStatus.FAILED
        assert "缺少逻辑连接器" in (failed_miss.error_message or "")
        assert conn_double.prod_write_count == 1  # NEVER fell back to PROD!

        # 8) Pausing deployment blocks new invoke (403) while keeping GET /runs & GET /events operational
        svc.update_deployment(ctx_owner, wf.workflow_id, dep_prod_v2.deployment_id, status="paused")
        assert client.post(
            f"{base_v2}/invoke?mode=async",
            json={"order_no": "PO-PAUSED", "amount": 1000},
            headers={"X-Workflow-Api-Key": key_oa_prod_v2},
        ).status_code == 403
        assert client.get(f"{base_v2}/runs/{run_65k_id}", headers={"X-Workflow-Api-Key": key_oa_prod_v2}).status_code == 200
        assert client.get(f"{base_v2}/events?cursor={cur}", headers={"X-Workflow-Api-Key": key_oa_prod_v2}).status_code == 200

        # 9) Real PostgreSQL RLS & connection-pool hygiene verification under dap_app!
        with container.db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.api_key_lookup', 'on', true)"))
            # SELECT works via api_key_lookup
            found = conn.execute(
                text("SELECT api_key_id FROM workflow.api_keys WHERE api_key_id = :kid"),
                {"kid": rotated_rec.api_key_id},
            ).scalar_one_or_none()
            assert found == rotated_rec.api_key_id
            # UPDATE MUST affect 0 rows under tightened write RLS (cannot write across tenants via api_key_lookup!)
            upd = conn.execute(
                text("UPDATE workflow.api_keys SET name = 'hijacked' WHERE api_key_id = :kid"),
                {"kid": rotated_rec.api_key_id},
            )
            assert upd.rowcount == 0
        # Next transaction on pooled connection MUST have all privilege GUCs reset to 'off'
        with container.db.tenant_transaction(org2["ctx_owner"]) as conn:
            gucs = conn.execute(
                text(
                    "SELECT current_setting('app.api_key_lookup', true), "
                    "current_setting('app.system_scheduler', true), "
                    "current_setting('app.invite_lookup', true)"
                )
            ).one()
            assert tuple(gucs) == ("off", "off", "off")
            # Tenant 2 sees ZERO runs/keys from Tenant 1 under PostgreSQL RLS
            assert conn.execute(text("SELECT count(*) FROM workflow.runs WHERE workflow_id = :wid"), {"wid": wf.workflow_id}).scalar_one() == 0
            assert conn.execute(text("SELECT count(*) FROM workflow.api_keys WHERE workflow_id = :wid"), {"wid": wf.workflow_id}).scalar_one() == 0
    finally:
        container.close()


def test_concurrency_20_idempotent_requests_competing_approvals_and_loop_reentry() -> None:
    """Section 08 Rows 4, 5, 6: 20-way idempotent invoke, async non-blocking, parallel/loop/competing approvals & fencing."""
    container = build_container(PlatformSettings())
    suffix = uuid.uuid4().hex[:8]
    prod_conn_id = f"ins_conc_prod_{suffix}"
    conn_double = _CountingConnectorDouble(prod_id=prod_conn_id, test_id=f"ins_conc_test_{suffix}")
    container.workflow_service._connectors = conn_double
    container.workflow_service._dispatch_workflow = None
    app = create_app(container)

    try:
        org = _bootstrap_org(container, f"c{suffix}")
        svc = container.workflow_service
        ctx_owner = org["ctx_owner"]
        ctx_mgr = org["ctx_mgr"]
        ctx_fin = org["ctx_fin"]

        # Loop + Slow-side-effect workflow to test loop re-entry task disambiguation & side-effect dedup
        loop_dsl = {
            "schema_version": "1.0",
            "name": "循环重入与并行测试流",
            "inputs": {"order_no": {"type": "string", "required": True}},
            "nodes": [
                {"id": "in_1", "type": "input", "title": "开始"},
                {
                    "id": "prep_1",
                    "type": "code",
                    "title": "准备材料",
                    "code": "def main(inputs, nodes, state):\n    return {'ready': True, 'order_no': inputs.get('order_no')}",
                },
                {
                    "id": "rev_loop",
                    "type": "human_review",
                    "title": "可退回审批",
                    "review_prompt": "请审批 {{inputs.order_no}}",
                    "reviewer_principal_ids": [org["mgr"].principal_id, org["fin"].principal_id],
                    "on_reject": "continue",
                },
                {
                    "id": "wb_1",
                    "type": "tool",
                    "title": "幂等外写",
                    "connector_id": "slot:wb",
                    "tool_name": "write_once",
                    "has_side_effect": True,
                    "tool_args": {"order_no": "{{inputs.order_no}}"},
                },
                {"id": "out_1", "type": "output", "title": "完成"},
            ],
            "edges": [
                {"source": "in_1", "target": "prep_1"},
                {"source": "prep_1", "target": "rev_loop"},
                {"source": "rev_loop", "target": "wb_1", "condition_label": "approved"},
                {"source": "rev_loop", "target": "prep_1", "condition_label": "rejected", "edge_kind": "loop_back", "max_iterations": 3},
                {"source": "wb_1", "target": "out_1"},
            ],
        }
        wf, report = svc.create_workflow(ctx_owner, workspace_id=org["ws"].workspace_id, visibility="tenant", dsl=loop_dsl)
        assert report.valid
        svc.update_environment_configs(ctx_owner, wf.workflow_id, {"prod": {"connector_bindings": {"slot:wb": prod_conn_id}}})
        ver = svc.publish_workflow(ctx_owner, wf.workflow_id, name="V1")
        vref = version_ref_slug(ver.version_num, ver.dsl_hash)
        app_rec = svc.create_application(ctx_owner, wf.workflow_id, name="Concurrent OA")
        dep = svc.create_deployment(ctx_owner, wf.workflow_id, version_id=ver.version_id, environment="prod", application_ids=[app_rec.application_id])
        _, raw_key = svc.create_api_key(
            ctx_owner, wf.workflow_id, name="Concurrent Key",
            deployment_id=dep.deployment_id, application_id=app_rec.application_id,
            scopes=["invoke", "read_run", "read_events", "respond_review"],
            allowed_delegated_approvers=[org["mgr"].principal_id, org["fin"].principal_id],
        )

        # 1) 20 concurrent identical Idempotency-Key requests -> EXACTLY ONE run & ONE dispatch intent!
        barrier = threading.Barrier(20, timeout=15)

        def _fire(i: int) -> tuple[int, str]:
            c = TestClient(app)
            barrier.wait()
            resp = c.post(
                f"/api/v1/workflows/{wf.workflow_id}/versions/{vref}/invoke?mode=async",
                json={"order_no": "PO-RACE-20"},
                headers={
                    "X-Workflow-Api-Key": raw_key,
                    "Idempotency-Key": "idem-race-20-key",
                    "X-Business-Key": "OA-RACE-20",
                },
            )
            return resp.status_code, resp.json()["run_id"]

        with ThreadPoolExecutor(max_workers=20) as pool:
            results = list(pool.map(_fire, range(20)))
        assert all(code == 202 for code, _ in results)
        unique_runs = {rid for _, rid in results}
        assert len(unique_runs) == 1
        race_run_id = next(iter(unique_runs))

        with container.db.tenant_transaction(ctx_owner) as conn:
            intent_cnt = conn.execute(
                text("SELECT count(*) FROM workflow.dispatch_intents WHERE workflow_run_id = :rid"),
                {"rid": race_run_id},
            ).scalar_one()
            assert intent_cnt == 1

        # 2) Dispatch failure on async mode returns 202 immediately without running slow node inline, then recovers!
        def _failing_dispatch(_ref: dict[str, str]) -> None:
            raise RuntimeError("Temporal temporarily unreachable")

        svc._dispatch_workflow = _failing_dispatch
        t0 = time.monotonic()
        c_async = TestClient(app)
        r_fail_disp = c_async.post(
            f"/api/v1/workflows/{wf.workflow_id}/versions/{vref}/invoke?mode=async",
            json={"order_no": "PO-DISP-FAIL"},
            headers={"X-Workflow-Api-Key": raw_key, "Idempotency-Key": "idem-disp-fail"},
        )
        elapsed = time.monotonic() - t0
        assert r_fail_disp.status_code == 202
        assert elapsed < 2.0
        # Restore reconciler -> recovers the pending dispatch intent
        svc._dispatch_workflow = None
        assert svc.reconcile_dispatch_intents(execute_inline_if_no_dispatcher=True) >= 1

        # 3) Loop re-entry & competing approvals on race_run_id
        # Round 1: two competing approvers race on task_r1 -> ONLY ONE succeeds, the other gets 409!
        r1_tasks = svc.list_approval_tasks(ctx_mgr, workflow_run_id=race_run_id, status="pending")
        assert len(r1_tasks) == 1
        task_r1 = r1_tasks[0]
        assert task_r1.activation_seq == 1

        race_b = threading.Barrier(2, timeout=10)

        def _compete(who: str) -> int:
            c = TestClient(app)
            race_b.wait()
            pid = org["mgr"].principal_id if who == "mgr" else org["fin"].principal_id
            resp = c.post(
                f"/api/v1/workflows/{wf.workflow_id}/versions/{vref}/tasks/{task_r1.task_id}/complete?mode=async",
                json={"action": "reject", "comment": f"退回重审 by {who}"},
                headers={
                    "X-Workflow-Api-Key": raw_key,
                    "X-Delegated-Approver-Id": pid,
                    "Idempotency-Key": f"compete-{who}",
                },
            )
            return resp.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = sorted(pool.map(_compete, ["mgr", "fin"]))
        assert statuses == [202, 409]

        # Worker resumes loop -> creates Round 2 task_r2!
        assert svc.reconcile_dispatch_intents(execute_inline_if_no_dispatcher=True) >= 1
        r2_tasks = svc.list_approval_tasks(ctx_mgr, workflow_run_id=race_run_id, status="pending")
        assert len(r2_tasks) == 1
        task_r2 = r2_tasks[0]
        assert task_r2.task_id != task_r1.task_id
        assert task_r2.activation_seq == 2

        # Old round-1 task_id CANNOT approve round 2 (409)!
        assert c_async.post(
            f"/api/v1/workflows/{wf.workflow_id}/versions/{vref}/tasks/{task_r1.task_id}/complete?mode=sync",
            json={"action": "approve"},
            headers={"X-Workflow-Api-Key": raw_key, "X-Delegated-Approver-Id": org["mgr"].principal_id},
        ).status_code == 409

        # Legacy nodes/{node_id}/respond WITHOUT task_id on loop round 2 MUST be rejected (409)!
        assert c_async.post(
            f"/api/v1/workflows/{wf.workflow_id}/versions/{vref}/runs/{race_run_id}/nodes/rev_loop/respond?mode=sync",
            json={"action": "approve"},
            headers={"X-Workflow-Api-Key": raw_key, "X-Delegated-Approver-Id": org["mgr"].principal_id},
        ).status_code == 409

        # Approve Round 2 with task_r2 + verify idempotent replay + conflicting replay 409 + single writeback!
        win_resp = c_async.post(
            f"/api/v1/workflows/{wf.workflow_id}/versions/{vref}/tasks/{task_r2.task_id}/complete?mode=sync",
            json={"action": "approve", "comment": "第二轮审批通过"},
            headers={
                "X-Workflow-Api-Key": raw_key,
                "X-Delegated-Approver-Id": org["mgr"].principal_id,
                "Idempotency-Key": "approve-r2-key",
            },
        )
        assert win_resp.status_code == 200
        assert win_resp.json()["status"] == "COMPLETED"
        assert conn_double.prod_write_count == 1

        # Same Idempotency-Key replay -> idempotent 200; opposite decision with same Idempotency-Key -> 409
        replay_ok = c_async.post(
            f"/api/v1/workflows/{wf.workflow_id}/versions/{vref}/tasks/{task_r2.task_id}/complete?mode=sync",
            json={"action": "approve", "comment": "第二轮审批通过"},
            headers={
                "X-Workflow-Api-Key": raw_key,
                "X-Delegated-Approver-Id": org["mgr"].principal_id,
                "Idempotency-Key": "approve-r2-key",
            },
        )
        assert replay_ok.status_code == 200
        replay_bad = c_async.post(
            f"/api/v1/workflows/{wf.workflow_id}/versions/{vref}/tasks/{task_r2.task_id}/complete?mode=sync",
            json={"action": "reject", "comment": "改主意"},
            headers={
                "X-Workflow-Api-Key": raw_key,
                "X-Delegated-Approver-Id": org["mgr"].principal_id,
                "Idempotency-Key": "approve-r2-key",
            },
        )
        assert replay_bad.status_code == 409

        # Stale worker with expired fencing_token is ignored & side_effect_ledger guarantees write count remains 1!
        stale_res = svc.execute_single_node(ctx_owner, race_run_id, "wb_1", fencing_token=1)
        assert stale_res["reused"] is True
        assert conn_double.prod_write_count == 1

        # 4) Parallel approvals convergence check
        par_dsl = {
            "schema_version": "1.0",
            "name": "并行会签测试流",
            "nodes": [
                {"id": "in_1", "type": "input"},
                {"id": "rev_a", "type": "human_review", "title": "法务会签", "reviewer_principal_ids": [org["mgr"].principal_id]},
                {"id": "rev_b", "type": "human_review", "title": "财务会签", "reviewer_principal_ids": [org["fin"].principal_id]},
                {"id": "out_1", "type": "output", "title": "会签汇合"},
            ],
            "edges": [
                {"source": "in_1", "target": "rev_a"},
                {"source": "in_1", "target": "rev_b"},
                {"source": "rev_a", "target": "out_1", "condition_label": "approved"},
                {"source": "rev_b", "target": "out_1", "condition_label": "approved"},
            ],
        }
        wf_par, rep_par = svc.create_workflow(ctx_owner, workspace_id=org["ws"].workspace_id, visibility="tenant", dsl=par_dsl)
        assert rep_par.valid
        ver_par = svc.publish_workflow(ctx_owner, wf_par.workflow_id)
        par_run = svc.start_run(ctx_owner, wf_par.workflow_id, version_id=ver_par.version_id, execute_inline=True)
        assert par_run.status == WorkflowRunStatus.WAITING_APPROVAL
        par_tasks = svc.list_approval_tasks(ctx_owner, workflow_run_id=par_run.workflow_run_id, status="pending")
        assert {t.node_id for t in par_tasks} == {"rev_a", "rev_b"}
        t_a = next(t for t in par_tasks if t.node_id == "rev_a")
        t_b = next(t for t in par_tasks if t.node_id == "rev_b")
        mid = svc.complete_approval_task(ctx_mgr, t_a.task_id, action="approve", execute_inline=True)
        assert mid.status == WorkflowRunStatus.WAITING_APPROVAL  # Still waiting for rev_b!
        fin_par = svc.complete_approval_task(ctx_fin, t_b.task_id, action="approve", execute_inline=True)
        assert fin_par.status == WorkflowRunStatus.COMPLETED
    finally:
        container.close()


def test_event_stream_late_commit_gap_free_rollback_and_410_reconcile() -> None:
    """Section 08 Row 7: Tx A acquires seq first & commits late, Tx B serializes behind lock, rollback invisible, 410 -> /reconcile."""
    container = build_container(PlatformSettings())
    suffix = uuid.uuid4().hex[:8]
    container.workflow_service._dispatch_workflow = None
    app = create_app(container)

    try:
        org = _bootstrap_org(container, f"e{suffix}")
        svc = container.workflow_service
        ctx = org["ctx_owner"]

        dsl = {
            "schema_version": "1.0",
            "name": "事件流一致性测试",
            "nodes": [
                {"id": "in_1", "type": "input"},
                {"id": "rev_1", "type": "human_review", "title": "审批节点"},
                {"id": "out_1", "type": "output"},
            ],
            "edges": [
                {"source": "in_1", "target": "rev_1"},
                {"source": "rev_1", "target": "out_1", "condition_label": "approved"},
            ],
        }
        wf, _ = svc.create_workflow(ctx, workspace_id=org["ws"].workspace_id, visibility="tenant", dsl=dsl)
        ver = svc.publish_workflow(ctx, wf.workflow_id)
        vref = version_ref_slug(ver.version_num, ver.dsl_hash)
        app_rec = svc.create_application(ctx, wf.workflow_id, name="Event Consumer OA")
        dep = svc.create_deployment(ctx, wf.workflow_id, version_id=ver.version_id, environment="prod", application_ids=[app_rec.application_id])
        _, raw_key = svc.create_api_key(
            ctx, wf.workflow_id, name="Event Key",
            deployment_id=dep.deployment_id, application_id=app_rec.application_id,
            scopes=["invoke", "read_run", "read_events"],
        )

        # Create a run to anchor the stream
        run = svc.start_run(
            ctx, wf.workflow_id, version_id=ver.version_id, trigger_type="api",
            environment="prod", deployment_id=dep.deployment_id, application_id=app_rec.application_id,
            business_key="OA-EV-1", execute_inline=True,
        )

        # 1) Late-commit concurrency test on REAL PostgreSQL with two connections:
        # Tx A inserts event (acquires event_streams lock) and sleeps 0.35s before commit.
        # Tx B starts 0.05s later and attempts to append on same stream -> MUST wait for Tx A, getting strictly larger seq!
        tx_a_acquired = threading.Event()
        seqs: dict[str, int] = {}

        def _tx_a() -> None:
            with container.db.tenant_transaction(ctx) as conn:
                evs = _append_domain_events_in_tx(
                    conn, run, [{"event_type": "test.late_commit_a", "dedup_key": f"late_a_{suffix}", "payload": {"marker": "A"}}]
                )
                seqs["A"] = evs[0].stream_seq
                tx_a_acquired.set()
                time.sleep(0.35)

        def _tx_b() -> None:
            tx_a_acquired.wait(timeout=5)
            with container.db.tenant_transaction(ctx) as conn:
                evs = _append_domain_events_in_tx(
                    conn, run, [{"event_type": "test.fast_commit_b", "dedup_key": f"fast_b_{suffix}", "payload": {"marker": "B"}}]
                )
                seqs["B"] = evs[0].stream_seq

        t_a = threading.Thread(target=_tx_a)
        t_b = threading.Thread(target=_tx_b)
        t_a.start()
        t_b.start()
        t_a.join(10)
        t_b.join(10)
        assert seqs["B"] == seqs["A"] + 1

        # 2) Rolled-back transaction MUST produce ZERO visible events!
        try:
            with container.db.tenant_transaction(ctx) as conn:
                _append_domain_events_in_tx(
                    conn, run, [{"event_type": "test.rolled_back", "dedup_key": f"rb_{suffix}", "payload": {"marker": "RB"}}]
                )
                raise RuntimeError("intentional rollback")
        except RuntimeError:
            pass

        client = TestClient(app)
        base = f"/api/v1/workflows/{wf.workflow_id}/versions/{vref}"

        # Poll all events -> verify A and B present in exact order, NO rolled_back event!
        r_ev1 = client.get(f"{base}/events?limit=100", headers={"X-Workflow-Api-Key": raw_key})
        assert r_ev1.status_code == 200
        body1 = r_ev1.json()
        types = [i["type"] for i in body1["items"]]
        assert "test.late_commit_a" in types
        assert "test.fast_commit_b" in types
        assert types.index("test.late_commit_a") < types.index("test.fast_commit_b")
        assert "test.rolled_back" not in types

        # Empty page keeps cursor position unchanged
        cur_end = body1["next_cursor"]
        r_empty = client.get(f"{base}/events?cursor={cur_end}&limit=100", headers={"X-Workflow-Api-Key": raw_key})
        assert r_empty.status_code == 200
        assert r_empty.json()["items"] == []
        assert r_empty.json()["next_cursor"] == cur_end

        # Tampered cursor -> 400
        assert client.get(f"{base}/events?cursor=invalid.tampered", headers={"X-Workflow-Api-Key": raw_key}).status_code == 400

        # 3) Advance retention floor -> old cursor returns 410 Gone -> /reconcile + new event caught cleanly!
        first_page = client.get(f"{base}/events?limit=1", headers={"X-Workflow-Api-Key": raw_key}).json()
        stale_cursor = first_page["next_cursor"]
        floor_target = body1["stream_last_seq"] + 1
        container.workflow_service._repo.advance_event_retention_floor(
            ctx,
            workflow_id=wf.workflow_id,
            deployment_id=dep.deployment_id,
            application_id=app_rec.application_id,
            environment="prod",
            min_available_seq=floor_target,
        )
        r_410 = client.get(f"{base}/events?cursor={stale_cursor}", headers={"X-Workflow-Api-Key": raw_key})
        assert r_410.status_code == 410
        assert r_410.json()["code"] == "cursor_expired"
        assert "recovery" in r_410.json()

        # Reconcile gets consistent high-water snapshot + resume_cursor
        r_rec = client.get(f"{base}/reconcile?limit=100&offset=0", headers={"X-Workflow-Api-Key": raw_key})
        assert r_rec.status_code == 200
        rec_body = r_rec.json()
        resume_cursor = rec_body["resume_cursor"]
        assert any(item["workflow_run_id"] == run.workflow_run_id for item in rec_body["items"])

        # New event occurs AFTER reconcile snapshot (approve the waiting run) -> picked up via resume_cursor!
        svc.respond_human_review(ctx, run.workflow_run_id, "rev_1", action="approve", comment="重建后新审批", execute_inline=True)
        r_after = client.get(f"{base}/events?cursor={resume_cursor}&limit=100", headers={"X-Workflow-Api-Key": raw_key})
        assert r_after.status_code == 200
        after_types = [i["type"] for i in r_after.json()["items"]]
        assert "approval.completed" in after_types
        assert "run.completed" in after_types
    finally:
        container.close()


def test_real_temporal_worker_restart_unpinned_legacy_key_migration_and_file_isolation() -> None:
    """Section 08 Rows 2, 6, 9: real Temporal worker crash/restart recovery, legacy unpinned key bind, and file isolation."""
    from tests.integration.worker_process import isolated_worker

    queue_name = f"wf-restart-{uuid.uuid4().hex[:12]}"
    settings = PlatformSettings(agent_queue=queue_name)
    container = build_container(settings)
    suffix = uuid.uuid4().hex[:8]
    app = create_app(container)

    try:
        org = _bootstrap_org(container, f"w{suffix}")
        svc = container.workflow_service
        ctx_owner = org["ctx_owner"]

        dsl = {
            "schema_version": "1.0",
            "name": "Worker 重启与附件隔离审批流",
            "inputs": {
                "order_no": {"type": "string", "required": True},
                "quote_file": {"type": "file", "required": False},
            },
            "input_contract": {
                "format": "json",
                "xml_root": "request",
                "carry_files": True,
                "file_transfer_mode": "multipart",
                "max_files": 3,
                "accepted_file_types": ["txt", "pdf"],
            },
            "nodes": [
                {"id": "in_1", "type": "input", "title": "开始"},
                {
                    "id": "mgr_rev",
                    "type": "human_review",
                    "title": "主管审批",
                    "review_prompt": "主管请审批 {{inputs.order_no}}",
                    "reviewer_principal_ids": [org["mgr"].principal_id],
                },
                {
                    "id": "fin_rev",
                    "type": "human_review",
                    "title": "财务复核",
                    "review_prompt": "财务请复核 {{inputs.order_no}}",
                    "reviewer_principal_ids": [org["fin"].principal_id],
                },
                {
                    "id": "out_1",
                    "type": "output",
                    "title": "审批完成",
                    "output_contract": {
                        "format": "json",
                        "xml_root": "response",
                        "carry_files": True,
                        "file_transfer_mode": "file_id",
                        "max_files": 3,
                    },
                    "output_file_sources": ["{{inputs.quote_file}}"],
                    "output_fields": {
                        "order_no": {"type": "string", "required": True, "value_template": "{{inputs.order_no}}"},
                        "approved": {"type": "boolean", "required": True, "value_template": "{{approval.approved}}"},
                    },
                },
            ],
            "edges": [
                {"source": "in_1", "target": "mgr_rev"},
                {"source": "mgr_rev", "target": "fin_rev", "condition_label": "approved"},
                {"source": "fin_rev", "target": "out_1", "condition_label": "approved"},
            ],
        }
        wf, report = svc.create_workflow(ctx_owner, workspace_id=org["ws"].workspace_id, visibility="tenant", dsl=dsl)
        assert report.valid
        ver = svc.publish_workflow(ctx_owner, wf.workflow_id, name="V1 Restart")
        vref = version_ref_slug(ver.version_num, ver.dsl_hash)
        app_a = svc.create_application(ctx_owner, wf.workflow_id, name="App A")
        app_b = svc.create_application(ctx_owner, wf.workflow_id, name="App B")
        dep = svc.create_deployment(
            ctx_owner, wf.workflow_id, version_id=ver.version_id, environment="prod",
            application_ids=[app_a.application_id, app_b.application_id],
        )
        _, key_a = svc.create_api_key(
            ctx_owner, wf.workflow_id, name="App A Key",
            deployment_id=dep.deployment_id, application_id=app_a.application_id,
            scopes=["invoke", "read_run", "read_events", "respond_review"],
            allowed_delegated_approvers=[org["mgr"].principal_id, org["fin"].principal_id],
        )
        _, key_b = svc.create_api_key(
            ctx_owner, wf.workflow_id, name="App B Key",
            deployment_id=dep.deployment_id, application_id=app_b.application_id,
            scopes=["invoke", "read_run", "read_events"],
        )

        # Simulate a pre-0041 unpinned legacy key directly in PG -> MUST be rejected (403) until explicitly bound!
        import hashlib as _hl
        import secrets as _sec

        legacy_raw = f"dap_wf_{_sec.token_urlsafe(24)}"
        legacy_kid = f"wfk_leg_{suffix}"
        with container.db.tenant_transaction(ctx_owner) as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO workflow.api_keys (
                        api_key_id, tenant_id, workflow_id, pinned_version_id,
                        name, key_prefix, key_hash, scopes, created_by, environment, key_kind
                    )
                    VALUES (:kid, :tid, :wid, NULL, 'Pre-0041 Unpinned Key', :pref, :khash, '["invoke","read_run"]'::jsonb, :by, NULL, 'legacy')
                    """
                ),
                {
                    "kid": legacy_kid,
                    "tid": ctx_owner.tenant_id,
                    "wid": wf.workflow_id,
                    "pref": legacy_raw[:16],
                    "khash": _hl.sha256(legacy_raw.encode()).hexdigest(),
                    "by": ctx_owner.principal_id,
                },
            )
        client = TestClient(app)
        base = f"/api/v1/workflows/{wf.workflow_id}/versions/{vref}"
        assert client.get(f"{base}/schema", headers={"X-Workflow-Api-Key": legacy_raw}).status_code == 403
        # Migrate legacy key via explicit binding tool -> immediately authorized!
        svc.bind_legacy_api_key(
            ctx_owner, wf.workflow_id, legacy_kid,
            deployment_id=dep.deployment_id, application_id=app_a.application_id,
        )
        assert client.get(f"{base}/schema", headers={"X-Workflow-Api-Key": legacy_raw}).status_code == 200

        def _wait_status(rid: str, expected: set[str], timeout: float = 25.0) -> dict[str, Any]:
            deadline = time.monotonic() + timeout
            last: dict[str, Any] = {}
            while time.monotonic() < deadline:
                resp = client.get(f"{base}/runs/{rid}", headers={"X-Workflow-Api-Key": key_a})
                if resp.status_code == 200:
                    last = resp.json()
                    if last.get("status") in expected:
                        return last
                time.sleep(0.25)
            raise AssertionError(f"Run {rid} did not reach {expected}; last={last}")

        # 1) Worker 1 runs async multipart invocation (with quote file!) to WAITING_APPROVAL (mgr_rev)
        with isolated_worker(None, settings):
            r_sub = client.post(
                f"{base}/invoke?mode=async",
                data={"payload": json.dumps({"order_no": "PO-RESTART-1"})},
                files={"quote_file": ("quote.txt", b"Enterprise quote 65000 CNY", "text/plain")},
                headers={
                    "X-Workflow-Api-Key": key_a,
                    "Idempotency-Key": "restart-idem-1",
                    "X-Business-Key": "OA-RESTART-1",
                },
            )
            assert r_sub.status_code == 202, r_sub.text
            run_id = r_sub.json()["run_id"]
            waiting_mgr = _wait_status(run_id, {"WAITING_APPROVAL"})
            mgr_task_id = waiting_mgr["pending_interaction"]["task_id"]
            assert mgr_task_id

        # 2) Worker 1 is NOW DEAD. Simulate crash-after-approval-before-dispatch (dispatcher raises!).
        orig_dispatch = svc._dispatch_workflow
        svc._dispatch_workflow = lambda _ref: (_ for _ in ()).throw(RuntimeError("Simulated API crash before Temporal dispatch"))
        try:
            r_app1 = client.post(
                f"{base}/tasks/{mgr_task_id}/complete?mode=async",
                json={"action": "approve", "comment": "主管通过，随后派发故障"},
                headers={
                    "X-Workflow-Api-Key": key_a,
                    "X-Delegated-Approver-Id": org["mgr"].principal_id,
                    "Idempotency-Key": "mgr-restart-approve",
                },
            )
            assert r_app1.status_code == 202
        finally:
            svc._dispatch_workflow = orig_dispatch

        # 3) Worker 2 starts cleanly -> periodic/reconcile sweeps pending dispatch_intent -> advances to fin_rev!
        from datetime import UTC, datetime, timedelta

        with isolated_worker(None, settings):
            # Trigger sweep as of +10s (past the 3s retry backoff set when dispatch failed)
            assert svc.reconcile_dispatch_intents(now=datetime.now(UTC) + timedelta(seconds=10)) >= 1
            waiting_fin = _wait_status(run_id, {"WAITING_APPROVAL"})
            assert waiting_fin["pending_interaction"]["node_id"] == "fin_rev"
            fin_task_id = waiting_fin["pending_interaction"]["task_id"]
            assert fin_task_id != mgr_task_id

            # Finance approves -> Worker 2 completes the run and generates download_url for attached quote file!
            r_app2 = client.post(
                f"{base}/tasks/{fin_task_id}/complete?mode=async",
                json={"action": "approve", "comment": "财务复核通过"},
                headers={
                    "X-Workflow-Api-Key": key_a,
                    "X-Delegated-Approver-Id": org["fin"].principal_id,
                },
            )
            assert r_app2.status_code == 202
            done = _wait_status(run_id, {"COMPLETED"})
            assert done["data"]["order_no"] == "PO-RESTART-1"
            assert done["data"]["approved"] is True
            assert done.get("files") and len(done["files"]) == 1
            fid = done["files"][0]["file_id"]
            assert done["files"][0]["download_url"].endswith(f"/runs/{run_id}/files/{fid}")

            # 4) File download isolation: App A succeeds (200), App B denied (403)!
            dl_a = client.get(f"{base}/runs/{run_id}/files/{fid}", headers={"X-Workflow-Api-Key": key_a})
            assert dl_a.status_code == 200
            assert dl_a.content == b"Enterprise quote 65000 CNY"
            dl_b = client.get(f"{base}/runs/{run_id}/files/{fid}", headers={"X-Workflow-Api-Key": key_b})
            assert dl_b.status_code == 403
    finally:
        container.close()

