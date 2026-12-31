"""Unit tests for embeddable Workflow Business APIs, Safe-XML/JSON wire contracts,
node-level data masking, disabled http_request nodes, and workflow-scoped API keys."""

from __future__ import annotations

import hashlib
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest

from packages.platform_core.application.workflow_service import WorkflowService
from packages.platform_core.domain.identity import AuthenticationError, AuthorizationError, ResourceConflictError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.platform_core.domain.workflow_masking import (
    mask_node_logs,
    mask_text,
    mask_value,
    validate_custom_regex,
)
from packages.platform_core.domain.workflow_wire import (
    WireFormatError,
    parse_json_bytes,
    parse_safe_xml_bytes,
    serialize_workflow_response,
    validate_and_coerce_inputs,
    version_ref_slug,
)
from packages.platform_core.domain.workflows import (
    NodeMaskingPolicy,
    NodeRunRecord,
    WorkflowApiKeyRecord,
    WorkflowDSL,
    WorkflowInputSpec,
    WorkflowProgress,
    WorkflowRecord,
    WorkflowRunRecord,
    WorkflowRunStatus,
    WorkflowVersionRecord,
    apply_workflow_patch,
    validate_workflow_dsl,
)

# ---------------------------------------------------------------------------
# 1. Wire Format & Safe-XML Tests
# ---------------------------------------------------------------------------


def test_safe_xml_rejects_xxe_and_root_mismatch() -> None:
    xxe_payload = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><request><a >&xxe;</a></request>'
    with pytest.raises(WireFormatError, match="DOCTYPE|ENTITY|XXE"):
        parse_safe_xml_bytes(xxe_payload, expected_root="request")

    wrong_root = b"<other><amount>100</amount></other>"
    with pytest.raises(WireFormatError, match="根节点不匹配"):
        parse_safe_xml_bytes(wrong_root, expected_root="request")


def test_xml_and_json_roundtrip_and_coercion() -> None:
    xml_body = b"""<?xml version="1.0" encoding="UTF-8"?>
    <approvalRequest>
        <order_id>ORD-2026-01</order_id>
        <amount>128000</amount>
        <urgent>true</urgent>
        <tags><item>budget</item><item>q4</item></tags>
    </approvalRequest>
    """
    parsed = parse_safe_xml_bytes(xml_body, expected_root="approvalRequest")
    specs = {
        "order_id": WorkflowInputSpec(type="string", required=True),
        "amount": WorkflowInputSpec(type="number", required=True),
        "urgent": WorkflowInputSpec(type="boolean", required=True),
        "tags": WorkflowInputSpec(type="array", required=False),
    }
    coerced = validate_and_coerce_inputs(parsed, specs)
    assert coerced["order_id"] == "ORD-2026-01"
    assert coerced["amount"] == 128000
    assert coerced["urgent"] is True
    assert coerced["tags"] == ["budget", "q4"]

    envelope = {
        "run_id": "wfr_123",
        "workflow_id": "wf_1",
        "version": "v2",
        "dsl_hash": "a1b2c3d4e5f6",
        "status": "COMPLETED",
        "data": {"approved": True, "score": 95},
    }
    xml_bytes, ctype = serialize_workflow_response(envelope, response_format="xml", xml_root="approvalResponse")
    assert ctype.startswith("application/xml")
    text_xml = xml_bytes.decode("utf-8")
    assert '<approvalResponse ' in text_xml
    assert "<approved>true</approved>" in text_xml
    assert "<score>95</score>" in text_xml

    json_bytes, jctype = serialize_workflow_response(envelope, response_format="json")
    assert jctype.startswith("application/json")
    assert parse_json_bytes(json_bytes)["data"]["approved"] is True


def test_missing_required_input_reports_field_errors() -> None:
    specs = {"applicant_id": WorkflowInputSpec(type="string", required=True)}
    with pytest.raises(WireFormatError) as exc_info:
        validate_and_coerce_inputs({}, specs)
    assert exc_info.value.field_errors
    assert exc_info.value.field_errors[0]["field"] == "applicant_id"


# ---------------------------------------------------------------------------
# 2. Node-Level Data Masking Tests
# ---------------------------------------------------------------------------


def test_masking_presets_fields_and_redos_guard() -> None:
    policy = NodeMaskingPolicy(
        enabled=True,
        apply_to=["input_to_llm", "node_output", "logs_and_trace", "api_response"],
        strategy="mask_partial",
        presets=["phone_cn", "id_card_cn", "bank_card", "email", "ipv4", "secret_key"],
        target_fields=["salary", "applicant_name"],
        custom_patterns=[{"name": "工号", "pattern": r"EMP-\d{6}", "replacement": "EMP-******"}],
    )

    sample = (
        "联系人 13812345678，身份证 310101199001011234，邮箱 alice@corp.com，"
        "内网 10.20.30.40，工号 EMP-889900，密钥 sk_live_abcd1234efgh5678"
    )
    masked, hits = mask_text(sample, policy, scope="input_to_llm")
    assert hits >= 6
    assert "138****5678" in masked
    assert "13812345678" not in masked
    assert "3101**********1234" in masked
    assert "a***@corp.com" in masked
    assert "10.*.*.40" in masked
    assert "EMP-******" in masked
    assert "sk_live_abcd1234efgh5678" not in masked

    nested, vhits = mask_value(
        {"applicant_name": "张三丰", "salary": 45000, "phone": "13987654321"},
        policy,
        scope="node_output",
    )
    assert vhits >= 3
    assert nested["applicant_name"] == "张*丰"
    assert nested["salary"] == "***"
    assert nested["phone"] == "139****4321"

    logs, lhits = mask_node_logs([{"ts": "t", "level": "info", "message": "手机 13812345678"}], policy)
    assert lhits == 1
    assert "138****5678" in logs[0]["message"]

    with pytest.raises(ValueError, match="ReDoS"):
        validate_custom_regex(r"(a+)+$")


# ---------------------------------------------------------------------------
# 3. Disabled http_request Enforcement & DSL Hash Sensitivity
# ---------------------------------------------------------------------------


def test_http_request_disabled_in_validation_and_patch() -> None:
    base_dsl = WorkflowDSL.model_validate(
        {
            "name": "测试审批流",
            "nodes": [
                {"id": "in_1", "type": "input", "title": "输入"},
                {"id": "out_1", "type": "output", "title": "输出"},
            ],
            "edges": [{"source": "in_1", "target": "out_1"}],
        }
    )
    with pytest.raises(ValueError, match="已禁用"):
        apply_workflow_patch(
            base_dsl,
            [{"op": "add_node", "node": {"id": "http_1", "type": "http_request", "http_url": "https://example.com"}}],
        )

    legacy_dsl = {
        "name": "历史接口流",
        "nodes": [
            {"id": "in_1", "type": "input"},
            {"id": "http_1", "type": "http_request", "http_url": "https://api.github.com/repos/a/b", "http_auth_mode": "none"},
            {"id": "out_1", "type": "output"},
        ],
        "edges": [{"source": "in_1", "target": "http_1"}, {"source": "http_1", "target": "out_1"}],
    }
    parsed, report = validate_workflow_dsl(legacy_dsl)
    assert parsed is not None
    assert not report.valid
    assert any(i.code == "disabled_node_type" and i.severity == "error" for i in report.issues)


def test_canonical_hash_reflects_io_contract_and_masking() -> None:
    dsl_json = WorkflowDSL.model_validate(
        {
            "name": "合同审批",
            "inputs": {"order_id": {"type": "string", "required": True}},
            "input_contract": {"format": "json", "xml_root": "request", "carry_files": False},
            "nodes": [
                {"id": "in_1", "type": "input"},
                {"id": "out_1", "type": "output", "output_fields": {"ok": {"type": "boolean", "value_template": "true"}}},
            ],
            "edges": [{"source": "in_1", "target": "out_1"}],
        }
    )
    dsl_xml = dsl_json.model_copy(
        update={"input_contract": dsl_json.input_contract.model_copy(update={"format": "xml"})}
    )
    assert dsl_json.canonical_hash() != dsl_xml.canonical_hash()


# ---------------------------------------------------------------------------
# 4. In-Memory Service E2E: Versioned+Hashed Invoke, API Keys, Approval & Masking
# ---------------------------------------------------------------------------


class _FakeRepo:
    def __init__(self) -> None:
        self.workflows: dict[str, WorkflowRecord] = {}
        self.versions: dict[str, WorkflowVersionRecord] = {}
        self.runs: dict[str, WorkflowRunRecord] = {}
        self.node_runs: dict[str, dict[str, NodeRunRecord]] = {}
        self.api_keys: dict[str, WorkflowApiKeyRecord] = {}
        self.approval_tasks: dict[str, Any] = {}

    def create_workflow(self, ctx: TenantContext, wf: WorkflowRecord) -> WorkflowRecord:
        self.workflows[wf.workflow_id] = wf
        return wf

    def get_workflow(self, ctx: TenantContext, workflow_id: str) -> WorkflowRecord | None:
        wf = self.workflows.get(workflow_id)
        return wf if wf and wf.tenant_id == ctx.tenant_id else None

    def list_workflows(self, ctx: TenantContext, **_: Any) -> list[WorkflowRecord]:
        return [w for w in self.workflows.values() if w.tenant_id == ctx.tenant_id]

    def list_activity(self, ctx: TenantContext, workflow_ids: Any) -> dict[str, Any]:
        return {}

    def update_workflow_draft(self, ctx: TenantContext, workflow_id: str, *, name: str, description: str, draft_dsl: dict[str, Any]) -> WorkflowRecord:
        wf = replace(self.workflows[workflow_id], name=name, description=description, draft_dsl=draft_dsl)
        self.workflows[workflow_id] = wf
        return wf

    def set_workflow_archived(self, ctx: TenantContext, workflow_id: str, *, archived: bool) -> WorkflowRecord:
        wf = replace(self.workflows[workflow_id], archived=archived)
        self.workflows[workflow_id] = wf
        return wf

    def publish_version(self, ctx: TenantContext, workflow_id: str, version: WorkflowVersionRecord) -> WorkflowVersionRecord:
        wf = self.workflows[workflow_id]
        next_num = wf.latest_version_num + 1
        saved = replace(version, version_num=next_num)
        self.versions[saved.version_id] = saved
        self.workflows[workflow_id] = replace(wf, latest_version_num=next_num, published_version_id=saved.version_id)
        return saved

    def update_version_name(self, ctx: TenantContext, version_id: str, *, name: str) -> WorkflowVersionRecord:
        v = replace(self.versions[version_id], name=name)
        self.versions[version_id] = v
        return v

    def get_version(self, ctx: TenantContext, version_id: str) -> WorkflowVersionRecord | None:
        return self.versions.get(version_id)

    def get_version_by_num(self, ctx: TenantContext, workflow_id: str, version_num: int) -> WorkflowVersionRecord | None:
        return next(
            (v for v in self.versions.values() if v.workflow_id == workflow_id and v.version_num == version_num),
            None,
        )

    def list_versions(self, ctx: TenantContext, workflow_id: str) -> list[WorkflowVersionRecord]:
        return [v for v in self.versions.values() if v.workflow_id == workflow_id]

    def create_api_key(self, ctx: TenantContext, key: WorkflowApiKeyRecord) -> WorkflowApiKeyRecord:
        self.api_keys[key.api_key_id] = key
        return key

    def list_api_keys(self, ctx: TenantContext, workflow_id: str) -> list[WorkflowApiKeyRecord]:
        return [k for k in self.api_keys.values() if k.workflow_id == workflow_id]

    def revoke_api_key(self, ctx: TenantContext, workflow_id: str, api_key_id: str) -> WorkflowApiKeyRecord:
        k = replace(self.api_keys[api_key_id], revoked_at=datetime.now(UTC))
        self.api_keys[api_key_id] = k
        return k

    def lookup_api_key_by_hash(self, key_hash: str) -> WorkflowApiKeyRecord | None:
        return next((k for k in self.api_keys.values() if k.key_hash == key_hash), None)

    def touch_api_key_used(self, api_key_id: str, used_at: datetime) -> None:
        if api_key_id in self.api_keys:
            self.api_keys[api_key_id] = replace(self.api_keys[api_key_id], last_used_at=used_at)

    def create_run(self, ctx: TenantContext, run: WorkflowRunRecord, *, occurrence: Any = None) -> WorkflowRunRecord:
        self.runs[run.workflow_run_id] = run
        now = datetime.now(UTC)
        self.node_runs[run.workflow_run_id] = {
            n["id"]: NodeRunRecord(
                node_run_id=f"wfn_{n['id']}",
                tenant_id=ctx.tenant_id,
                workflow_run_id=run.workflow_run_id,
                node_id=n["id"],
                node_type=n["type"],
                attempt=0,
                status=WorkflowRunStatus.PENDING,
                inputs={},
                output_text="",
                output_data={},
                artifact_ids=[],
                agent_run_id=None,
                runtime_thread_id=None,
                pending_interaction=None,
                error_message=None,
                side_effect_committed=False,
                started_at=None,
                completed_at=None,
                created_at=now,
                updated_at=now,
            )
            for n in run.dsl_snapshot["nodes"]
        }
        return run

    def get_run(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowRunRecord | None:
        return self.runs.get(workflow_run_id)

    def list_runs(self, ctx: TenantContext, workflow_id: str, *, limit: int = 30) -> list[WorkflowRunRecord]:
        return [r for r in self.runs.values() if r.workflow_id == workflow_id][:limit]

    def execution_scope(self, ctx: TenantContext, workflow_run_id: str) -> tuple[WorkflowRecord, bool]:
        run = self.runs[workflow_run_id]
        return self.workflows[run.workflow_id], False

    def progress(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowProgress:
        return WorkflowProgress(self.runs[workflow_run_id], dict(self.node_runs[workflow_run_id]))

    @contextmanager
    def edit_run(self, ctx: TenantContext, workflow_run_id: str, *, node_id: str | None = None):
        state = WorkflowProgress(self.runs[workflow_run_id], dict(self.node_runs[workflow_run_id]))
        yield state
        self.runs[workflow_run_id] = state.run
        self.node_runs[workflow_run_id] = dict(state.nodes)
        for t in state.pending_approval_tasks:
            self.approval_tasks[t.task_id] = t
        for upd in state.approval_task_updates:
            tid = upd.get("task_id")
            if tid and tid in self.approval_tasks:
                cur = self.approval_tasks[tid]
                self.approval_tasks[tid] = replace(
                    cur,
                    status=upd.get("status", cur.status),
                    decision=upd.get("decision", cur.decision),
                    decided_by_actor_type=upd.get("decided_by_actor_type", cur.decided_by_actor_type),
                    decided_by_principal_id=upd.get("decided_by_principal_id", cur.decided_by_principal_id),
                    decided_by_label=upd.get("decided_by_label", cur.decided_by_label),
                    decided_by_api_key_id=upd.get("decided_by_api_key_id", cur.decided_by_api_key_id),
                    comment=upd.get("comment", cur.comment),
                    values=upd.get("values", cur.values),
                    attachment_file_ids=upd.get("attachment_file_ids", cur.attachment_file_ids),
                    idempotency_key=upd.get("idempotency_key", cur.idempotency_key),
                    decided_at=upd.get("decided_at", cur.decided_at),
                )

    def get_approval_task(self, ctx: TenantContext, task_id: str) -> Any | None:
        t = self.approval_tasks.get(task_id)
        return t if (t is not None and t.tenant_id == ctx.tenant_id) else None

    def list_approval_tasks(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str | None = None,
        workflow_run_id: str | None = None,
        status: str | None = None,
        limit: int = 100,
        **_: Any,
    ) -> list[Any]:
        items = [t for t in self.approval_tasks.values() if t.tenant_id == ctx.tenant_id]
        if workflow_id:
            items = [t for t in items if t.workflow_id == workflow_id]
        if workflow_run_id:
            items = [t for t in items if t.workflow_run_id == workflow_run_id]
        if status:
            items = [t for t in items if t.status == status]
        return items[:limit]


class _FakeTenancy:
    def get_workspace(self, ctx: TenantContext, workspace_id: str, write: bool = False) -> Any:
        class _WS:
            workspace_id = "ws_1"
            tenant_id = ctx.tenant_id
            owner_principal_id = ctx.principal_id
            kind = type("_K", (), {"value": "personal"})()

        return _WS()

    def list_workspaces(self, ctx: TenantContext) -> list[Any]:
        return [self.get_workspace(ctx, "ws_1")]


def _make_ctx() -> TenantContext:
    return TenantContext(
        tenant_id="ten_1",
        principal_id="usr_1",
        role=TenantRole.ORG_OWNER,
    )


def test_versioned_api_invoke_hash_check_masking_and_approval_lifecycle() -> None:
    ctx = _make_ctx()
    repo = _FakeRepo()
    captured_prompts: list[str] = []

    def fake_model(c: Any, spec: Any, **kwargs: Any) -> Any:
        captured_prompts.append(kwargs["user_prompt"])
        return type("_Res", (), {"text": "风控初审通过", "data": {"risk_level": "LOW"}, "model": "mock-llm", "usage": {}, "run_id": "run_llm_1"})()

    class _FakeAudits:
        def append(self, *args: Any, **kwargs: Any) -> None:
            return None

    svc = WorkflowService(
        repo=repo,
        tenancy=_FakeTenancy(),
        audits=_FakeAudits(),
        agent_run_service=None,
        file_service=None,
        workflow_model=fake_model,
        resolve_context=lambda pid, tid: ctx,
    )

    dsl = {
        "name": "报销逐级审批",
        "inputs": {
            "order_id": {"type": "string", "required": True},
            "amount": {"type": "number", "required": True},
            "applicant_phone": {"type": "string", "required": True},
        },
        "input_contract": {"format": "json", "xml_root": "request", "carry_files": False},
        "nodes": [
            {"id": "in_1", "type": "input", "title": "提交报销"},
            {
                "id": "llm_1",
                "type": "llm",
                "title": "智能合规初审",
                "instruction": "审核订单 {{inputs.order_id}} 金额 {{inputs.amount}} 申请人电话 {{inputs.applicant_phone}}",
                "masking_policy": {
                    "enabled": True,
                    "apply_to": ["input_to_llm", "logs_and_trace"],
                    "strategy": "mask_partial",
                    "presets": ["phone_cn"],
                },
            },
            {
                "id": "rev_1",
                "type": "human_review",
                "title": "财务总监审批",
                "review_prompt": "请审批订单 {{inputs.order_id}}",
            },
            {
                "id": "out_1",
                "type": "output",
                "title": "审批结果输出",
                "output_contract": {"format": "xml", "xml_root": "approvalResult", "carry_files": False},
                "output_fields": {
                    "order_id": {"type": "string", "required": True, "value_template": "{{inputs.order_id}}"},
                    "approved": {"type": "boolean", "required": True, "value_template": "{{nodes.rev_1.approved}}"},
                    "phone_masked": {"type": "string", "required": True, "value_template": "{{inputs.applicant_phone}}"},
                    "summary": {"type": "string", "required": True, "value_template": "{{nodes.llm_1.output}}"},
                },
                "masking_policy": {
                    "enabled": True,
                    "apply_to": ["api_response"],
                    "strategy": "mask_partial",
                    "presets": ["phone_cn"],
                },
            },
        ],
        "edges": [
            {"source": "in_1", "target": "llm_1"},
            {"source": "llm_1", "target": "rev_1"},
            {"source": "rev_1", "target": "out_1"},
        ],
    }

    wf, report = svc.create_workflow(ctx, workspace_id="ws_1", dsl=dsl)
    assert report.valid
    ver = svc.publish_workflow(ctx, wf.workflow_id, name="逐级审批 V1")
    vref = version_ref_slug(ver.version_num, ver.dsl_hash)

    # 1) Create API Key pinned to this version and verify auth + wrong hash rejection
    key_rec, raw_key = svc.create_api_key(ctx, wf.workflow_id, name="ERP Backend", pinned_version_id=ver.version_id)
    assert raw_key.startswith("dap_wf_")
    assert key_rec.key_hash == hashlib.sha256(raw_key.encode()).hexdigest()

    auth_ctx, authed_key = svc.authenticate_api_key(raw_key, workflow_id=wf.workflow_id, required_scope="invoke")
    assert auth_ctx.tenant_id == ctx.tenant_id

    with pytest.raises(ResourceConflictError, match="哈希校验不匹配"):
        svc.invoke_published_version(
            auth_ctx, wf.workflow_id, f"v{ver.version_num}-000000000000", raw_inputs={"order_id": "O1", "amount": 500, "applicant_phone": "13812345678"}, api_key=authed_key
        )

    # 2) Invoke with exact version+hash -> executes masked LLM then pauses at human_review
    ver_out, run, nodes = svc.invoke_published_version(
        auth_ctx,
        wf.workflow_id,
        vref,
        raw_inputs={"order_id": "ORD-99", "amount": 500, "applicant_phone": "13812345678"},
        mode="sync",
        api_key=authed_key,
    )
    assert ver_out.version_id == ver.version_id
    assert run.status == WorkflowRunStatus.WAITING_APPROVAL
    # Verify LLM prompt NEVER saw raw phone number!
    assert len(captured_prompts) == 1
    assert "138****5678" in captured_prompts[0]
    assert "13812345678" not in captured_prompts[0]

    envelope_wait, fmt_wait, root_wait = svc.build_api_run_envelope(ver, run, nodes)
    assert envelope_wait["status"] == "WAITING_APPROVAL"
    assert envelope_wait["pending_interaction"]["node_id"] == "rev_1"
    assert fmt_wait == "xml"
    assert root_wait == "approvalResult"

    # 3) Approve via external API channel -> finishes workflow and masks API response phone!
    #    Attempting to approve an external API run from the internal channel MUST be blocked!
    with pytest.raises(AuthorizationError, match="外部 API"):
        svc.respond_human_review(
            auth_ctx,
            run.workflow_run_id,
            "rev_1",
            approved=True,
            comment="禁止跨渠道代审",
            execute_inline=True,
            channel="internal",
        )
    finished = svc.respond_human_review(
        auth_ctx,
        run.workflow_run_id,
        "rev_1",
        approved=True,
        comment="同意报销",
        execute_inline=True,
        channel="external_api",
    )
    assert finished.status == WorkflowRunStatus.COMPLETED
    finished, finished_nodes = svc.get_run_detail(auth_ctx, finished.workflow_run_id)
    envelope_done, fmt_done, root_done = svc.build_api_run_envelope(ver, finished, finished_nodes)
    assert envelope_done["status"] == "COMPLETED"
    assert envelope_done["data"]["order_id"] == "ORD-99"
    assert envelope_done["data"]["approved"] is True
    assert envelope_done["data"]["phone_masked"] == "138****5678"
    assert fmt_done == "xml"
    assert root_done == "approvalResult"

    # 4) Revoke key -> immediately fails authentication
    svc.revoke_api_key(ctx, wf.workflow_id, key_rec.api_key_id)
    with pytest.raises(AuthenticationError, match="吊销"):
        svc.authenticate_api_key(raw_key, workflow_id=wf.workflow_id)


def test_zero_code_dual_exit_approval_and_auto_audit_trail() -> None:
    """Verify native approved/rejected edges + engine-managed {{approval.*}} without Python glue nodes."""
    ctx_owner = TenantContext(tenant_id="ten_1", principal_id="usr_ceo", role=TenantRole.ORG_OWNER)
    ctx_dept = TenantContext(tenant_id="ten_1", principal_id="usr_dept", role=TenantRole.ORG_ADMIN)
    ctx_fin = TenantContext(tenant_id="ten_1", principal_id="usr_fin", role=TenantRole.MEMBER)

    repo = _FakeRepo()

    class _FakeAudits:
        def append(self, *args: Any, **kwargs: Any) -> None:
            return None

    class _MultiMemberTenancy(_FakeTenancy):
        def list_members(self, ctx: TenantContext) -> list[Any]:
            return [
                type("_M", (), {"principal_id": "usr_dept", "display_name": "林敏", "email": "alice@example.com"})(),
                type("_M", (), {"principal_id": "usr_fin", "display_name": "王静", "email": "viewer@example.com"})(),
                type("_M", (), {"principal_id": "usr_ceo", "display_name": "张总", "email": "admin@example.com"})(),
            ]

    svc = WorkflowService(
        repo=repo,
        tenancy=_MultiMemberTenancy(),
        audits=_FakeAudits(),
        agent_run_service=None,
        file_service=None,
        workflow_model=None,
        resolve_context=lambda pid, tid: ctx_owner,
    )

    # Pure 6-node zero-code multi-stage approval workflow (NO condition gates for approve/reject, NO Python code)
    dsl = {
        "name": "极简无代码三级审批",
        "inputs": {
            "order_id": {"type": "string", "required": True},
            "amount": {"type": "number", "required": True},
            "contact_phone": {"type": "string", "required": False},
        },
        "nodes": [
            {"id": "in_1", "type": "input", "title": "提交报销单"},
            {
                "id": "dept_review",
                "type": "human_review",
                "title": "一级审批 · 部门主管",
                "review_prompt": "请审批单据 {{inputs.order_id}}（¥{{inputs.amount}}）",
                "reviewer_principal_ids": ["usr_dept"],
                # Even with default on_reject="cancel", wiring a `rejected` edge routes cleanly instead of cancelling!
                "on_reject": "cancel",
            },
            {
                "id": "finance_review",
                "type": "human_review",
                "title": "二级审批 · 财务复核",
                "review_prompt": "请复核单据 {{inputs.order_id}}",
                "reviewer_principal_ids": ["usr_fin"],
            },
            {
                "id": "amount_route",
                "type": "condition",
                "title": "金额路由（≥5万需终审）",
                "cases": [{"id": "need_ceo", "label": "金额 ≥ 5万", "expression": "inputs.amount >= 50000"}],
            },
            {
                "id": "ceo_review",
                "type": "human_review",
                "title": "三级终审 · 总经理",
                "review_prompt": "请终审大额单据 {{inputs.order_id}}",
                "reviewer_principal_ids": ["usr_ceo"],
            },
            {
                "id": "out_final",
                "type": "output",
                "title": "输出审批结论",
                "output_contract": {"format": "json", "xml_root": "response", "carry_files": False},
                "output_fields": {
                    "order_id": {"type": "string", "value_template": "{{inputs.order_id}}", "required": True},
                    "final_decision": {"type": "string", "value_template": "{{approval.final_decision}}", "required": True},
                    "approved": {"type": "boolean", "value_template": "{{approval.approved}}", "required": True},
                    "approval_level": {"type": "string", "value_template": "{{approval.approval_level}}", "required": True},
                    "rejected_reason": {"type": "string", "value_template": "{{approval.rejected_reason}}", "required": False},
                    "audit_trail": {"type": "array", "value_template": "{{approval.audit_trail}}", "required": True},
                    "summary": {"type": "string", "value_template": "{{approval.summary}}", "required": True},
                    "contact_phone": {"type": "string", "value_template": "{{inputs.contact_phone}}", "required": False},
                },
                "masking_policy": {
                    "enabled": True,
                    "apply_to": ["api_response"],
                    "strategy": "mask_partial",
                    "presets": ["phone_cn"],
                },
            },
        ],
        "edges": [
            {"source": "in_1", "target": "dept_review"},
            {"source": "dept_review", "target": "finance_review", "condition_label": "approved"},
            {"source": "dept_review", "target": "out_final", "condition_label": "rejected"},
            {"source": "finance_review", "target": "amount_route", "condition_label": "approved"},
            {"source": "finance_review", "target": "out_final", "condition_label": "rejected"},
            {"source": "amount_route", "target": "ceo_review", "condition_label": "need_ceo"},
            {"source": "amount_route", "target": "out_final", "condition_label": "else"},
            {"source": "ceo_review", "target": "out_final", "condition_label": "approved"},
            {"source": "ceo_review", "target": "out_final", "condition_label": "rejected"},
        ],
    }

    wf, report = svc.create_workflow(ctx_owner, workspace_id="ws_1", dsl=dsl)
    assert report.valid
    ver = svc.publish_workflow(ctx_owner, wf.workflow_id, name="V2 无代码版")
    vref = version_ref_slug(ver.version_num, ver.dsl_hash)

    # Scenario 1: Stage-1 rejection via native `rejected` edge -> routes straight to out_final without cancelling!
    _, run_rej, _ = svc.invoke_published_version(
        ctx_owner, wf.workflow_id, vref, raw_inputs={"order_id": "ORD-REJ", "amount": 20000, "contact_phone": "13911112222"}
    )
    assert run_rej.status == WorkflowRunStatus.WAITING_APPROVAL
    done_rej = svc.respond_human_review(
        ctx_dept,
        run_rej.workflow_run_id,
        "dept_review",
        approved=False,
        comment="预算不足",
        execute_inline=True,
        channel="external_api",
    )
    assert done_rej.status == WorkflowRunStatus.COMPLETED
    done_rej, nodes_rej = svc.get_run_detail(ctx_owner, done_rej.workflow_run_id)
    env_rej, _, _ = svc.build_api_run_envelope(ver, done_rej, nodes_rej)
    assert env_rej["data"]["final_decision"] == "REJECTED"
    assert env_rej["data"]["approved"] is False
    assert env_rej["data"]["approval_level"] == "REJECTED_AT_DEPT_REVIEW"
    assert env_rej["data"]["rejected_reason"] == "预算不足"
    assert env_rej["data"]["contact_phone"] == "139****2222"
    assert len(env_rej["data"]["audit_trail"]) == 1
    assert env_rej["data"]["audit_trail"][0]["approver"] == "林敏 (alice@example.com)"

    # Scenario 2: < 50000 -> 2-level auto-skip approval
    _, run_2, _ = svc.invoke_published_version(
        ctx_owner, wf.workflow_id, vref, raw_inputs={"order_id": "ORD-2L", "amount": 12800}
    )
    svc.respond_human_review(
        ctx_dept, run_2.workflow_run_id, "dept_review", approved=True, comment="同意", execute_inline=True, channel="external_api"
    )
    done_2 = svc.respond_human_review(
        ctx_fin, run_2.workflow_run_id, "finance_review", approved=True, comment="合规", execute_inline=True, channel="external_api"
    )
    assert done_2.status == WorkflowRunStatus.COMPLETED
    done_2, nodes_2 = svc.get_run_detail(ctx_owner, done_2.workflow_run_id)
    env_2, _, _ = svc.build_api_run_envelope(ver, done_2, nodes_2)
    assert env_2["data"]["final_decision"] == "APPROVED"
    assert env_2["data"]["approved"] is True
    assert env_2["data"]["approval_level"] == "TWO_LEVEL"
    assert len(env_2["data"]["audit_trail"]) == 2
    assert [a["approver"] for a in env_2["data"]["audit_trail"]] == [
        "林敏 (alice@example.com)",
        "王静 (viewer@example.com)",
    ]

    # Scenario 3: >= 50000 -> 3-level full approval
    _, run_3, _ = svc.invoke_published_version(
        ctx_owner, wf.workflow_id, vref, raw_inputs={"order_id": "ORD-3L", "amount": 86000}
    )
    svc.respond_human_review(
        ctx_dept, run_3.workflow_run_id, "dept_review", approved=True, comment="业务需要", execute_inline=True, channel="external_api"
    )
    svc.respond_human_review(
        ctx_fin, run_3.workflow_run_id, "finance_review", approved=True, comment="预算内", execute_inline=True, channel="external_api"
    )
    done_3 = svc.respond_human_review(
        ctx_owner, run_3.workflow_run_id, "ceo_review", approved=True, comment="批准", execute_inline=True, channel="external_api"
    )
    assert done_3.status == WorkflowRunStatus.COMPLETED
    done_3, nodes_3 = svc.get_run_detail(ctx_owner, done_3.workflow_run_id)
    env_3, _, _ = svc.build_api_run_envelope(ver, done_3, nodes_3)
    assert env_3["data"]["final_decision"] == "APPROVED"
    assert env_3["data"]["approval_level"] == "THREE_LEVEL"
    assert len(env_3["data"]["audit_trail"]) == 3


def test_run_single_node_standalone_execution() -> None:
    ctx = _make_ctx()
    repo = _FakeRepo()

    class _FakeAudits:
        def append(self, *args: Any, **kwargs: Any) -> None:
            return None

    svc = WorkflowService(
        repo=repo,
        tenancy=_FakeTenancy(),
        audits=_FakeAudits(),
        agent_run_service=None,
        file_service=None,
        resolve_context=lambda pid, tid: ctx,
    )

    dsl = {
        "name": "单节点测试流",
        "inputs": {
            "order_id": {"type": "string", "required": True, "default": "ORD-100"},
            "amount": {"type": "number", "required": True, "default": 68000},
        },
        "nodes": [
            {"id": "in_1", "type": "input", "title": "入参"},
            {
                "id": "code_1",
                "type": "code",
                "title": "额度计算",
                "code": "def main(inputs, nodes, state):\n    amt = float(inputs.get('amount') or 0)\n    return {'tier': 'HIGH' if amt >= 50000 else 'STD', 'amount': amt}",
            },
            {
                "id": "cond_1",
                "type": "condition",
                "title": "金额分流",
                "cases": [{"id": "high", "label": "大额", "expression": "inputs.amount >= 50000"}],
            },
            {
                "id": "rev_1",
                "type": "human_review",
                "title": "主管审批",
                "review_prompt": "审批单号 {{inputs.order_id}}",
            },
            {
                "id": "out_1",
                "type": "output",
                "title": "结果输出",
                "output_fields": {
                    "order_id": {"type": "string", "value_template": "{{inputs.order_id}}"},
                },
            },
        ],
        "edges": [
            {"source": "in_1", "target": "code_1"},
            {"source": "code_1", "target": "cond_1"},
            {"source": "cond_1", "target": "rev_1", "condition_label": "high"},
            {"source": "rev_1", "target": "out_1", "condition_label": "approved"},
        ],
    }

    wf, report = svc.create_workflow(ctx, workspace_id="ws_1", dsl=dsl)
    assert report.valid
    assert len(repo.runs) == 0

    # 1. Input node
    res_in = svc.run_single_node(ctx, wf.workflow_id, "in_1")
    assert res_in.status == WorkflowRunStatus.COMPLETED
    assert res_in.output_data["order_id"] == "ORD-100"
    assert res_in.output_data["amount"] == 68000

    # 2. Code node with override input
    res_code = svc.run_single_node(ctx, wf.workflow_id, "code_1", inputs={"amount": 12000})
    assert res_code.status == WorkflowRunStatus.COMPLETED
    assert res_code.output_data["tier"] == "STD"

    # 3. Condition node
    res_cond = svc.run_single_node(ctx, wf.workflow_id, "cond_1")
    assert res_cond.status == WorkflowRunStatus.COMPLETED
    assert res_cond.output_data["branch"] == "high"

    # 4. Human review completes cleanly in standalone test preview mode
    res_rev = svc.run_single_node(ctx, wf.workflow_id, "rev_1")
    assert res_rev.status == WorkflowRunStatus.COMPLETED
    assert res_rev.output_data["approved"] is True
    assert res_rev.output_data["test_mode"] is True

    # 5. Output node
    res_out = svc.run_single_node(ctx, wf.workflow_id, "out_1")
    assert res_out.status == WorkflowRunStatus.COMPLETED
    assert res_out.output_data["structured_output"]["order_id"] == "ORD-100"

    # 6. Ephemeral execution must NOT pollute persisted workflow runs table
    assert len(repo.runs) == 0


def test_event_cursor_hmac_scope_and_snapshot_sanitization() -> None:
    from packages.platform_core.domain.workflow_events import (
        InvalidEventCursorError,
        compute_request_fingerprint,
        decode_event_cursor,
        encode_event_cursor,
        sanitize_dsl_snapshot,
    )

    secret = "unit-test-secret-01"
    tok = encode_event_cursor(
        secret=secret,
        tenant_id="ten_1",
        workflow_id="wf_1",
        deployment_id="wfd_1",
        application_id="wfa_1",
        environment="prod",
        seq=42,
        filter_hash="abc123",
    )
    decoded_seq = decode_event_cursor(
        tok,
        secret=secret,
        tenant_id="ten_1",
        workflow_id="wf_1",
        deployment_id="wfd_1",
        application_id="wfa_1",
        environment="prod",
        filter_hash="abc123",
    )
    assert decoded_seq == 42

    # Tampered signature rejected
    with pytest.raises(InvalidEventCursorError):
        decode_event_cursor(
            tok[:-2] + "AA",
            secret=secret,
            tenant_id="ten_1",
            workflow_id="wf_1",
            deployment_id="wfd_1",
            application_id="wfa_1",
            environment="prod",
            filter_hash="abc123",
        )

    # Cross-application cursor rejected
    with pytest.raises(InvalidEventCursorError):
        decode_event_cursor(
            tok,
            secret=secret,
            tenant_id="ten_1",
            workflow_id="wf_1",
            deployment_id="wfd_1",
            application_id="wfa_OTHER",
            environment="prod",
            filter_hash="abc123",
        )

    # Request fingerprint is order-insensitive for dict keys, sensitive to business_key & file digests
    fp1 = compute_request_fingerprint(inputs={"b": 2, "a": 1}, business_key="OA-1", file_digests=["h1"])
    fp2 = compute_request_fingerprint(inputs={"a": 1, "b": 2}, business_key="OA-1", file_digests=["h1"])
    fp3 = compute_request_fingerprint(inputs={"a": 1, "b": 3}, business_key="OA-1", file_digests=["h1"])
    assert fp1 == fp2
    assert fp1 != fp3

    # Snapshot sanitization strips internal execution_auth & secret fields while keeping topology intact
    raw_snap = {
        "name": "OA Approval",
        "metadata": {
            "execution_auth": {"api_key_id": "wfk_secret", "connector_bindings": {"slot:oa": "ins_prod"}},
            "pinned_skill_versions": {"audit": "v1"},
        },
        "nodes": [
            {"id": "in_1", "type": "input", "title": "Start", "http_headers": {"Authorization": "Bearer secret"}},
            {"id": "out_1", "type": "output", "title": "End"},
        ],
        "edges": [{"source": "in_1", "target": "out_1"}],
    }
    clean = sanitize_dsl_snapshot(raw_snap)
    assert clean is not None
    assert "execution_auth" not in (clean.get("metadata") or {})
    assert clean["metadata"]["pinned_skill_versions"] == {"audit": "v1"}
    assert "http_headers" not in clean["nodes"][0]
    assert len(clean["edges"]) == 1


def test_explicit_review_decision_and_unpinned_key_rejection() -> None:
    ctx = _make_ctx()
    repo = _FakeRepo()

    class _FakeAudits:
        def append(self, *args: Any, **kwargs: Any) -> None:
            return None

    svc = WorkflowService(
        repo=repo,
        tenancy=_FakeTenancy(),
        audits=_FakeAudits(),
        agent_run_service=None,
        file_service=None,
        resolve_context=lambda pid, tid: ctx,
    )
    dsl = {
        "name": "显式审批校验流",
        "nodes": [
            {"id": "in_1", "type": "input"},
            {"id": "rev_1", "type": "human_review", "title": "主管审批"},
            {"id": "out_1", "type": "output"},
        ],
        "edges": [
            {"source": "in_1", "target": "rev_1"},
            {"source": "rev_1", "target": "out_1", "condition_label": "approved"},
        ],
    }
    wf, _ = svc.create_workflow(ctx, workspace_id="ws_1", dsl=dsl)
    ver = svc.publish_workflow(ctx, wf.workflow_id)

    # Unpinned API key creation MUST be rejected
    with pytest.raises(ValueError, match="固定版本|部署"):
        svc.create_api_key(ctx, wf.workflow_id, name="Unpinned Wildcard Key")

    # Unknown scope MUST be rejected instead of silently dropped
    with pytest.raises(ValueError, match="无效的接口权限作用域"):
        svc.create_api_key(ctx, wf.workflow_id, name="Bad Scope Key", pinned_version_id=ver.version_id, scopes=["invoke", "super_admin"])

    # Default scopes MUST exclude respond_review
    key_rec, _ = svc.create_api_key(ctx, wf.workflow_id, name="Default Least Priv Key", pinned_version_id=ver.version_id)
    assert key_rec.scopes == ["invoke", "read_run"]

    # Empty approval decision (both approved=None and action=None) MUST be rejected
    run = svc.start_run(ctx, wf.workflow_id, version_id=ver.version_id, execute_inline=True)
    assert run.status == WorkflowRunStatus.WAITING_APPROVAL
    with pytest.raises(ValueError, match="显式"):
        svc.respond_human_review(ctx, run.workflow_run_id, "rev_1", execute_inline=True)

    # Contradictory decision MUST be rejected
    with pytest.raises(ValueError, match="冲突"):
        svc.respond_human_review(ctx, run.workflow_run_id, "rev_1", approved=True, action="reject", execute_inline=True)


def test_same_version_internal_vs_external_isolation_and_zero_pii_policy_commands() -> None:
    """Same published version v1 runs strictly isolated across internal vs external_api channels,
    with zero-PII external assignee_policy, OR-sign race protection, and Return-Intent commands[].
    """
    from packages.platform_core.domain.conversations import RunConflictError

    ctx = _make_ctx()
    repo = _FakeRepo()
    attention_pings: list[str] = []

    class _FakeAudits:
        def append(self, *args: Any, **kwargs: Any) -> None:
            return None

    class _SpyAttention:
        def notify_blocking_change(self, c: TenantContext, *, broadcast_tenant: bool = False) -> None:
            attention_pings.append(c.tenant_id)

        def notify_activity_changed(self, c: TenantContext) -> None:
            return None

    svc = WorkflowService(
        repo=repo,
        tenancy=_FakeTenancy(),
        audits=_FakeAudits(),
        agent_run_service=None,
        file_service=None,
        resolve_context=lambda pid, tid: ctx,
    )
    svc.set_attention_notifier(_SpyAttention())

    dsl = {
        "name": "OA 采购审批（零通讯录+声明式指令）",
        "external_roles": [
            {"code": "FINANCE_AUDITOR", "name": "财务审核组", "description": "财务部所有复核会计"},
            {"code": "GM", "name": "总经理"},
        ],
        "inputs": {
            "order_id": {"type": "string", "required": True},
            "amount": {"type": "number", "required": True},
        },
        "nodes": [
            {"id": "in_1", "type": "input", "title": "提交采购单"},
            {
                "id": "fin_rev",
                "type": "human_review",
                "title": "财务复核",
                "review_prompt": "请复核采购单 {{inputs.order_id}}（¥{{inputs.amount}}）",
                "assignee_policy": {"type": "role", "code": "FINANCE_AUDITOR", "label": "财务审核组"},
                "approval_mode": "any_one",
                "status_text": "待财务审核组审批（¥{{inputs.amount}}）",
                "emit_commands": [
                    {
                        "code": "FREEZE_BUDGET",
                        "params": {"order_id": "{{inputs.order_id}}", "amount": "{{inputs.amount}}"},
                    }
                ],
                "notify_platform": True,
            },
            {
                "id": "out_ok",
                "type": "output",
                "title": "审批通过",
                "status_text": "采购单已批准",
                "output_fields": {
                    "order_id": {"type": "string", "required": True, "value_template": "{{inputs.order_id}}"},
                    "final_decision": {"type": "string", "required": True, "value_template": "{{approval.final_decision}}"},
                },
                "emit_commands": [
                    {
                        "code": "COMMIT_PURCHASE",
                        "params": {"order_id": "{{inputs.order_id}}", "approved": True},
                    }
                ],
            },
        ],
        "edges": [
            {"source": "in_1", "target": "fin_rev"},
            {"source": "fin_rev", "target": "out_ok", "condition_label": "approved"},
        ],
    }

    wf, report = svc.create_workflow(ctx, workspace_id="ws_1", dsl=dsl)
    assert report.valid
    ver = svc.publish_workflow(ctx, wf.workflow_id, name="V1 OA 协议版")
    vref = version_ref_slug(ver.version_num, ver.dsl_hash)

    # Create external API key with respond_review scope (NO local allowed_delegated_approvers needed for external directory!)
    key_rec, raw_key = svc.create_api_key(
        ctx,
        wf.workflow_id,
        name="OA Prod Key",
        pinned_version_id=ver.version_id,
        scopes=["invoke", "read_run", "respond_review"],
    )
    api_ctx, authed_key = svc.authenticate_api_key(raw_key, workflow_id=wf.workflow_id, required_scope="invoke")

    # 1) Start an EXTERNAL API run of v1
    attention_pings.clear()
    _, ext_run, ext_nodes = svc.invoke_published_version(
        api_ctx,
        wf.workflow_id,
        vref,
        raw_inputs={"order_id": "PO-65000", "amount": 65000},
        mode="sync",
        api_key=authed_key,
        business_key="PO-65000",
    )
    assert ext_run.status == WorkflowRunStatus.WAITING_APPROVAL
    assert ext_run.trigger_type == "api"
    # External API run MUST NOT ping platform attention center or send notify_platform!
    assert attention_pings == []
    fin_node_ext = next(n for n in ext_nodes if n.node_id == "fin_rev")
    assert fin_node_ext.pending_interaction["notify_platform"] is False

    # Verify external envelope returns status_text, next_tasks (with policy & approval_mode), and commands[]
    env_wait, _, _ = svc.build_api_run_envelope(ver, ext_run, ext_nodes)
    assert env_wait["execution_channel"] == "external_api"
    assert env_wait["status_text"] == "待财务审核组审批（¥65000）"
    assert len(env_wait["next_tasks"]) == 1
    t1 = env_wait["next_tasks"][0]
    assert t1["approval_mode"] == "any_one"
    assert t1["assignee_policy"]["type"] == "role"
    assert t1["assignee_policy"]["code"] == "FINANCE_AUDITOR"
    assert len(env_wait["commands"]) == 1
    assert env_wait["commands"][0]["code"] == "FREEZE_BUDGET"
    assert env_wait["commands"][0]["params"]["order_id"] == "PO-65000"
    assert env_wait["commands"][0]["command_id"].startswith("cmd_")

    # 2) Start an IN-PLATFORM manual run of the EXACT SAME published version v1!
    int_run = svc.start_run(
        ctx,
        wf.workflow_id,
        inputs={"order_id": "INT-001", "amount": 1000},
        version_id=ver.version_id,
        trigger_type="manual",
        execute_inline=True,
    )
    assert int_run.status == WorkflowRunStatus.WAITING_APPROVAL
    assert int_run.version_id == ext_run.version_id
    # In-platform run DOES ping platform attention center and marks external commands as channel_skipped
    assert len(attention_pings) >= 1
    _, int_nodes = svc.get_run_detail(ctx, int_run.workflow_run_id)
    fin_node_int = next(n for n in int_nodes if n.node_id == "fin_rev")
    assert fin_node_int.output_data["_commands"][0]["channel_skipped"] is True

    # 3) Channel isolation checks:
    # - list_runs strictly separates internal vs external_api even on identical version_id
    internal_runs = svc.list_runs(ctx, wf.workflow_id, channel="internal")
    external_runs = svc.list_runs(ctx, wf.workflow_id, channel="external_api")
    assert [r.workflow_run_id for r in internal_runs] == [int_run.workflow_run_id]
    assert [r.workflow_run_id for r in external_runs] == [ext_run.workflow_run_id]

    # - External API CANNOT access or approve the in-platform run of the same version
    with pytest.raises(AuthorizationError, match="平台内运行"):
        svc.assert_api_run_access(api_ctx, workflow_id=wf.workflow_id, ver=ver, run=int_run, api_key=authed_key)
    with pytest.raises(AuthorizationError, match="平台内运行"):
        svc.assert_api_run_access(ctx, workflow_id=wf.workflow_id, ver=ver, run=int_run, api_key=None)
    with pytest.raises(AuthorizationError, match="外部审批接口禁止操作平台内运行实例"):
        svc.respond_human_review(
            api_ctx,
            int_run.workflow_run_id,
            "fin_rev",
            approved=True,
            api_key=authed_key,
            external_actor_ref="emp_102",
            channel="external_api",
            execute_inline=True,
        )

    # - Platform internal channel CANNOT approve the external API run
    with pytest.raises(AuthorizationError, match="外部 API"):
        svc.respond_human_review(
            ctx,
            ext_run.workflow_run_id,
            "fin_rev",
            approved=True,
            channel="internal",
            execute_inline=True,
        )

    # 4) External API key WITHOUT X-External-Actor-Id or X-Delegated-Approver-Id MUST be rejected
    with pytest.raises(AuthorizationError, match="X-External-Actor-Id"):
        svc.respond_human_review(
            api_ctx,
            ext_run.workflow_run_id,
            "fin_rev",
            approved=True,
            api_key=authed_key,
            channel="external_api",
            execute_inline=True,
        )

    # 5) Zero-PII OR-sign: OA user emp_102 (NOT in platform users table!) completes task -> advances immediately
    task_id = t1["task_id"]
    attention_pings.clear()
    done_ext = svc.complete_approval_task(
        api_ctx,
        task_id,
        action="approve",
        comment="财务审核通过",
        api_key=authed_key,
        external_actor_ref="emp_102",
        external_actor_label="王会计",
        ver=ver,
        workflow_id=wf.workflow_id,
        execute_inline=True,
        channel="external_api",
    )
    assert done_ext.status == WorkflowRunStatus.COMPLETED
    assert attention_pings == []
    done_ext, done_ext_nodes = svc.get_run_detail(api_ctx, done_ext.workflow_run_id)
    env_done, _, _ = svc.build_api_run_envelope(ver, done_ext, done_ext_nodes, closed_task_ids=[task_id])
    assert env_done["status"] == "COMPLETED"
    assert env_done["status_text"] == "采购单已批准"
    assert env_done["closed_task_ids"] == [task_id]
    assert env_done["next_tasks"] == []
    assert [c["code"] for c in env_done["commands"]] == ["FREEZE_BUDGET", "COMMIT_PURCHASE"]
    approvals = svc.list_run_approvals(api_ctx, done_ext.workflow_run_id, workflow_id=wf.workflow_id, ver=ver, api_key=authed_key)
    assert approvals[0]["decided_by_actor_type"] == "external_actor"
    assert approvals[0]["decided_by_label"] == "王会计 (emp_102)"

    # 6) OR-sign race safety: second finance user emp_103 clicking the same task_id gets conflict (409)!
    with pytest.raises(RunConflictError):
        svc.complete_approval_task(
            api_ctx,
            task_id,
            action="approve",
            api_key=authed_key,
            external_actor_ref="emp_103",
            external_actor_label="李会计",
            ver=ver,
            workflow_id=wf.workflow_id,
            execute_inline=True,
            channel="external_api",
        )

    # 7) Meanwhile, the in-platform manual run is still untouched and can be completed normally in-platform!
    done_int = svc.respond_human_review(
        ctx,
        int_run.workflow_run_id,
        "fin_rev",
        approved=True,
        comment="平台内正常审批",
        channel="internal",
        execute_inline=True,
    )
    assert done_int.status == WorkflowRunStatus.COMPLETED


def test_readonly_and_archived_workflows_block_modifications() -> None:
    owner_ctx = _make_ctx()
    repo = _FakeRepo()

    class _NoopAudits:
        def append(self, *args: Any, **kwargs: Any) -> None:
            return None

    svc = WorkflowService(
        repo=repo,
        tenancy=_FakeTenancy(),
        audits=_NoopAudits(),
        agent_run_service=None,
        file_service=None,
    )
    member_ctx = TenantContext(
        tenant_id=owner_ctx.tenant_id,
        principal_id="u_readonly_member",
        role=TenantRole.MEMBER,
    )
    dsl = {
        "schema_version": "1.0",
        "name": "组织只读保护测试流",
        "nodes": [
            {"id": "in_1", "type": "input", "title": "开始"},
            {"id": "out_1", "type": "output", "title": "结束"},
        ],
        "edges": [{"source": "in_1", "target": "out_1"}],
    }
    wf, _ = svc.create_workflow(owner_ctx, workspace_id="ws_1", visibility="tenant", dsl=dsl)

    # Owner can edit; non-owner regular org member is read-only
    assert svc.can_edit_workflow(owner_ctx, wf) is True
    assert svc.can_edit_workflow(member_ctx, wf) is False
    with pytest.raises(AuthorizationError):
        svc.patch_workflow(member_ctx, wf.workflow_id, [{"op": "update_node", "node_id": "out_1", "patch": {"title": "改名"}}])
    with pytest.raises(AuthorizationError):
        svc.update_draft(member_ctx, wf.workflow_id, dsl)
    with pytest.raises(AuthorizationError):
        svc.publish_workflow(member_ctx, wf.workflow_id)

    # Archived workflow blocks even owner modifications (draft update, AI patch, publish)
    svc.archive_workflow(owner_ctx, wf.workflow_id, archived=True)
    with pytest.raises(AuthorizationError):
        svc.update_draft(owner_ctx, wf.workflow_id, dsl)
    with pytest.raises(AuthorizationError):
        svc.patch_workflow(owner_ctx, wf.workflow_id, [{"op": "update_node", "node_id": "out_1", "patch": {"title": "改名"}}])
    with pytest.raises(AuthorizationError):
        svc.publish_workflow(owner_ctx, wf.workflow_id)
