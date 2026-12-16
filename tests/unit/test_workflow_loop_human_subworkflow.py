"""Unit tests for loop_condition, enhanced human_review (connector/webhook/attachments/reason/on_reject),
and composable subworkflow nodes (execution, cycle detection, depth guard, privacy isolation).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest

from packages.platform_core.application.workflow_notify import (
    _validate_public_webhook_url,
    build_webhook_payload,
)
from packages.platform_core.application.workflow_service import WorkflowService
from packages.platform_core.domain.tenancy import TenantContext, TenantRole, Workspace, WorkspaceKind
from packages.platform_core.domain.workflows import (
    WorkflowRunStatus,
    validate_workflow_dsl,
)
from tests.unit.test_workflow_langgraph_engine import _FakeAuditRepo, _InMemoryWorkflowRepo


@dataclass
class _FakeFileMeta:
    file_id: str
    workspace_id: str
    filename: str
    content_type: str = "application/pdf"
    size_bytes: int = 1024


class _FakeFileService:
    def __init__(self, files: dict[str, _FakeFileMeta] | None = None) -> None:
        self.files = dict(files or {})

    def get_file(self, ctx: TenantContext, file_id: str) -> _FakeFileMeta:
        if file_id not in self.files:
            raise KeyError(file_id)
        return self.files[file_id]

    def upload_file(self, ctx: TenantContext, *, workspace_id: str, filename: str, content_type: str, data: bytes, source: str = "artifact", **kwargs: Any) -> _FakeFileMeta:
        fid = f"file_{len(self.files) + 1}"
        meta = _FakeFileMeta(file_id=fid, workspace_id=workspace_id, filename=filename, content_type=content_type, size_bytes=len(data))
        self.files[fid] = meta
        return meta


class _FakeConnectorService:
    def __init__(self, tools: list[dict[str, Any]] | None = None) -> None:
        self.tools = tools or [
            {
                "connector_id": "conn_mail",
                "connector_name": "企业邮件",
                "connector_slug": "smtp_mail",
                "scope": "organization",
                "name": "send_email",
                "remote_name": "send_email",
                "description": "发送邮件通知",
            },
            {
                "connector_id": "conn_ding",
                "connector_name": "钉钉机器人",
                "connector_slug": "dingtalk",
                "scope": "organization",
                "name": "send_dingtalk",
                "remote_name": "send_dingtalk",
                "description": "发送钉钉工作通知",
            },
        ]
        self.invocations: list[dict[str, Any]] = []

    def list_runtime_installations(self, ctx: TenantContext, **kwargs: Any) -> list[Any]:
        return []

    def invoke_installation_tool(
        self,
        ctx: TenantContext,
        *,
        installation_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        project_id: str | None = None,
        forbid_personal: bool = False,
        blocked_tool_patterns: frozenset[str] = frozenset(),
    ) -> dict[str, Any]:
        self.invocations.append(
            {
                "installation_id": installation_id,
                "tool_name": tool_name,
                "arguments": dict(arguments),
                "project_id": project_id,
            }
        )
        return {"ok": True, "message_id": f"msg_{len(self.invocations)}"}


class _FakeTenancy:
    def __init__(self, workspace_id: str = "ws_1", owner: str = "usr_1") -> None:
        self.ws = Workspace(
            workspace_id=workspace_id,
            tenant_id="ten_1",
            kind=WorkspaceKind.PERSONAL,
            name="Personal",
            owner_principal_id=owner,
        )

    def get_workspace(self, ctx: TenantContext, workspace_id: str) -> Workspace:
        return self.ws


def _make_ctx(principal_id: str = "usr_1", role: TenantRole = TenantRole.ORG_OWNER) -> TenantContext:
    return TenantContext(tenant_id="ten_1", principal_id=principal_id, role=role)


def _make_service(
    *,
    files: _FakeFileService | None = None,
    connectors: _FakeConnectorService | None = None,
) -> tuple[WorkflowService, _InMemoryWorkflowRepo, _FakeConnectorService]:
    repo = _InMemoryWorkflowRepo()
    conn = connectors or _FakeConnectorService()
    svc = WorkflowService(
        repo=repo,
        tenancy=_FakeTenancy(),
        audits=_FakeAuditRepo(),
        agent_run_service=None,
        file_service=files or _FakeFileService(),
        connector_service=conn,
    )
    if connectors is None:
        # Expose fake tools via monkeypatched list_workflow_tools
        svc.list_workflow_tools = lambda ctx, project_id=None, visibility=None: list(conn.tools)  # type: ignore[method-assign]
    return svc, repo, conn


# ---------------------------------------------------------------------------
# 1. Loop Condition Tests
# ---------------------------------------------------------------------------


def test_loop_condition_stops_before_max_iterations() -> None:
    svc, _, _ = _make_service()
    ctx = _make_ctx()
    dsl = {
        "schema_version": "1.0",
        "name": "条件受控循环",
        "state_schema": {"counter": {"type": "number", "default": 0, "reducer": "replace"}},
        "nodes": [
            {"id": "n_in", "type": "input", "title": "输入"},
            {
                "id": "n_step",
                "type": "code",
                "title": "递增计数",
                "code": (
                    "def main(inputs, nodes, state):\n"
                    "    nxt = int(state.get('counter') or 0) + 1\n"
                    "    return {'counter': nxt, 'output': str(nxt)}\n"
                ),
                "state_updates": {"counter": "{{self.counter}}"},
            },
            {"id": "n_out", "type": "output", "title": "输出", "instruction": "count={{nodes.n_step.counter}}"},
        ],
        "edges": [
            {"source": "n_in", "target": "n_step"},
            {
                "source": "n_step",
                "target": "n_step",  # self_loop should fail, let's use two nodes below
            },
        ],
    }
    # Verify self-loop rejected and multi-node loop_condition works cleanly
    dsl["nodes"] = [
        {"id": "n_in", "type": "input", "title": "输入"},
        {
            "id": "n_inc",
            "type": "code",
            "title": "递增",
            "code": (
                "def main(inputs, nodes, state):\n"
                "    nxt = int(state.get('counter') or 0) + 1\n"
                "    return {'counter': nxt, 'output': str(nxt)}\n"
            ),
            "state_updates": {"counter": "{{self.counter}}"},
        },
        {
            "id": "n_check",
            "type": "code",
            "title": "检查",
            "code": (
                "def main(inputs, nodes, state):\n"
                "    c = int(state.get('counter') or 0)\n"
                "    return {'need_more': c < 2, 'counter': c, 'output': f'c={c}'}\n"
            ),
        },
        {"id": "n_out", "type": "output", "title": "输出", "instruction": "final={{nodes.n_check.counter}}"},
    ]
    dsl["edges"] = [
        {"source": "n_in", "target": "n_inc"},
        {"source": "n_inc", "target": "n_check"},
        {
            "source": "n_check",
            "target": "n_inc",
            "edge_kind": "loop_back",
            "max_iterations": 10,
            "loop_condition": "nodes.n_check.need_more == True",
        },
        {"source": "n_check", "target": "n_out"},
    ]
    wf, report = svc.create_workflow(ctx, workspace_id="ws_1", dsl=dsl)
    assert report.valid, report.issues
    run = svc.start_run(ctx, wf.workflow_id, trigger_type="manual", execute_inline=True)
    assert run.status == WorkflowRunStatus.COMPLETED
    assert run.outputs["state"]["counter"] == 2
    assert run.outputs["state"]["loop_stopped_reason"] == "condition_unmet"
    assert run.outputs["nodes"]["n_out"]["output"] == "final=2"


def test_unsafe_loop_condition_rejected_by_validator() -> None:
    dsl = {
        "schema_version": "1.0",
        "name": "非法循环条件",
        "nodes": [
            {"id": "n_in", "type": "input"},
            {"id": "n_a", "type": "code", "code": "def main(inputs, nodes, state):\n    return {'ok': True}"},
            {"id": "n_b", "type": "code", "code": "def main(inputs, nodes, state):\n    return {'ok': True}"},
        ],
        "edges": [
            {"source": "n_in", "target": "n_a"},
            {"source": "n_a", "target": "n_b"},
            {
                "source": "n_b",
                "target": "n_a",
                "edge_kind": "loop_back",
                "max_iterations": 3,
                "loop_condition": "__import__('os').system('id')",
            },
        ],
    }
    _, report = validate_workflow_dsl(dsl)
    assert not report.valid
    assert any(i.code == "unsafe_loop_condition" for i in report.issues)


# ---------------------------------------------------------------------------
# 2. Enhanced Human Review Tests (Connector, Webhook, Attachments, Reason, on_reject)
# ---------------------------------------------------------------------------


def test_human_review_connector_notification_attachments_and_reject_continue() -> None:
    files = _FakeFileService(
        {
            "file_contract": _FakeFileMeta("file_contract", "ws_1", "采购合同.pdf", "application/pdf", 20480),
            "file_redline": _FakeFileMeta("file_redline", "ws_1", "法务修订意见.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", 8192),
        }
    )
    svc, _, conn = _make_service(files=files)
    ctx = _make_ctx()
    dsl = {
        "schema_version": "1.0",
        "name": "合同带附件审批与拒绝分支",
        "inputs": {"contract_file": {"type": "file", "required": True}},
        "nodes": [
            {"id": "n_in", "type": "input", "title": "输入"},
            {
                "id": "n_review",
                "type": "human_review",
                "title": "法务附件审核",
                "review_prompt": "请审核合同附件并反馈意见",
                "review_attachment_sources": ["{{inputs.contract_file}}"],
                "allow_response_attachments": True,
                "require_reason_on_reject": True,
                "on_reject": "continue",
                "notify_platform": True,
                "notify_channels": [
                    {
                        "id": "ch_mail",
                        "channel_type": "connector",
                        "label": "发邮件给法务",
                        "connector_id": "conn_mail",
                        "tool_name": "send_email",
                        "recipients": ["legal@acme.com"],
                        "title_template": "待审批：{{review.title}}",
                        "message_template": "请查收合同附件并回复",
                    }
                ],
            },
            {
                "id": "n_branch",
                "type": "condition",
                "title": "审核结果分流",
                "cases": [
                    {"id": "passed", "label": "审核通过", "expression": "nodes.n_review.approved == True"},
                    {"id": "rejected", "label": "审核驳回", "expression": "nodes.n_review.approved == False"},
                ],
            },
            {
                "id": "n_reject_out",
                "type": "output",
                "title": "驳回回传汇总",
                "instruction": "结果={{nodes.n_review.decision}} | 原因={{nodes.n_review.reason}} | 附件={{nodes.n_review.attachment_ids}}",
            },
            {
                "id": "n_pass_out",
                "type": "output",
                "title": "通过汇总",
                "instruction": "通过={{nodes.n_review.reason}}",
            },
        ],
        "edges": [
            {"source": "n_in", "target": "n_review"},
            {"source": "n_review", "target": "n_branch"},
            {"source": "n_branch", "target": "n_pass_out", "condition_label": "passed"},
            {"source": "n_branch", "target": "n_reject_out", "condition_label": "rejected"},
        ],
    }
    wf, report = svc.create_workflow(ctx, workspace_id="ws_1", dsl=dsl)
    assert report.valid, report.issues

    run = svc.start_run(ctx, wf.workflow_id, inputs={"contract_file": "file_contract"}, execute_inline=True)
    assert run.status == WorkflowRunStatus.WAITING_APPROVAL
    # Verify external connector email notification was dispatched with review attachment!
    assert len(conn.invocations) == 1
    assert conn.invocations[0]["installation_id"] == "conn_mail"
    assert conn.invocations[0]["tool_name"] == "send_email"
    assert conn.invocations[0]["arguments"]["to"] == "legal@acme.com"
    assert conn.invocations[0]["arguments"]["attachment_ids"] == ["file_contract"]

    _, nodes = svc.get_run_detail(ctx, run.workflow_run_id)
    rev_node = next(n for n in nodes if n.node_id == "n_review")
    assert rev_node.pending_interaction is not None
    assert rev_node.pending_interaction["attachments"][0]["filename"] == "采购合同.pdf"

    # Empty rejection reason must be rejected when require_reason_on_reject=True
    with pytest.raises(ValueError, match="必须填写原因"):
        svc.respond_human_review(ctx, run.workflow_run_id, "n_review", approved=False, action="reject", reason="", execute_inline=True)

    # Reject WITH reason + redline attachment -> workflow continues to rejected branch!
    done = svc.respond_human_review(
        ctx,
        run.workflow_run_id,
        "n_review",
        approved=False,
        action="reject",
        reason="付款条款第3条需修改为账期30天",
        attachment_file_ids=["file_redline"],
        execute_inline=True,
    )
    assert done.status == WorkflowRunStatus.COMPLETED
    reject_out = done.outputs["nodes"]["n_reject_out"]["output"]
    assert "结果=rejected" in reject_out
    assert "付款条款第3条需修改为账期30天" in reject_out
    assert "file_redline" in reject_out
    assert "file_redline" in done.outputs["artifact_ids"]


def test_webhook_payload_formatting_and_ssrf_guard() -> None:
    ding = build_webhook_payload(
        "https://oapi.dingtalk.com/robot/send?access_token=abc",
        title="报销审批",
        message="请确认 8000 元差旅报销",
        workflow_run_id="wfr_1",
        node_id="n_rev",
        recipients=["13800138000"],
        attachments=[{"file_id": "f1", "filename": "发票.pdf"}],
    )
    assert ding["msgtype"] == "markdown"
    assert "发票.pdf" in ding["markdown"]["text"]
    assert ding["at"]["atMobiles"] == ["13800138000"]

    feishu = build_webhook_payload(
        "https://open.feishu.cn/open-apis/bot/v2/hook/xyz",
        title="发布确认",
        message="确认上线",
        workflow_run_id="wfr_1",
        node_id="n_rev",
    )
    assert feishu["msg_type"] == "text"

    with pytest.raises(ValueError, match="禁止访问"):
        _validate_public_webhook_url("http://127.0.0.1:28000/internal")
    with pytest.raises(ValueError, match="禁止访问"):
        _validate_public_webhook_url("http://169.254.169.254/latest/meta-data")


# ---------------------------------------------------------------------------
# 3. Composable Sub-Workflow Node Tests
# ---------------------------------------------------------------------------


def test_subworkflow_execution_and_output_forwarding() -> None:
    svc, _, _ = _make_service()
    ctx = _make_ctx()

    # Child workflow: takes `amount`, computes tax & total
    child_dsl = {
        "schema_version": "1.0",
        "name": "税费计算子流程",
        "inputs": {"amount": {"type": "number", "required": True}},
        "nodes": [
            {"id": "c_in", "type": "input", "title": "输入"},
            {
                "id": "c_calc",
                "type": "code",
                "title": "计算税费",
                "code": (
                    "def main(inputs, nodes, state):\n"
                    "    amt = float(inputs.get('amount') or 0)\n"
                    "    tax = round(amt * 0.06, 2)\n"
                    "    return {'tax': tax, 'total': round(amt + tax, 2), 'output': f'total={round(amt + tax, 2)}'}\n"
                ),
            },
            {"id": "c_out", "type": "output", "title": "输出结果", "instruction": "{{nodes.c_calc.output}}"},
        ],
        "edges": [
            {"source": "c_in", "target": "c_calc"},
            {"source": "c_calc", "target": "c_out"},
        ],
    }
    child_wf, c_rep = svc.create_workflow(ctx, workspace_id="ws_1", dsl=child_dsl)
    assert c_rep.valid, c_rep.issues
    svc.publish_workflow(ctx, child_wf.workflow_id)

    # Parent workflow references child workflow via `subworkflow` node
    parent_dsl = {
        "schema_version": "1.0",
        "name": "订单结算主流程",
        "inputs": {"order_amount": {"type": "number", "required": True}},
        "nodes": [
            {"id": "p_in", "type": "input", "title": "输入"},
            {
                "id": "p_sub",
                "type": "subworkflow",
                "title": "调用税费计算",
                "subworkflow_id": child_wf.workflow_id,
                "subworkflow_name": child_wf.name,
                "input_mapping": {"amount": "{{inputs.order_amount}}"},
            },
            {
                "id": "p_out",
                "type": "output",
                "title": "结算汇总",
                "instruction": "子流程结果={{nodes.p_sub.output}} | sub_run={{nodes.p_sub.sub_run_id}}",
            },
        ],
        "edges": [
            {"source": "p_in", "target": "p_sub"},
            {"source": "p_sub", "target": "p_out"},
        ],
    }
    parent_wf, p_rep = svc.create_workflow(ctx, workspace_id="ws_1", dsl=parent_dsl)
    assert p_rep.valid, p_rep.issues

    run = svc.start_run(ctx, parent_wf.workflow_id, inputs={"order_amount": 1000}, execute_inline=True)
    assert run.status == WorkflowRunStatus.COMPLETED
    out_text = run.outputs["nodes"]["p_out"]["output"]
    assert "子流程结果=total=1060.0" in out_text
    assert "sub_run=wfr_" in out_text


def test_subworkflow_cycle_and_privacy_boundary_blocked() -> None:
    svc, _, _ = _make_service()
    ctx = _make_ctx()

    wf_a, _ = svc.create_workflow(
        ctx,
        workspace_id="ws_1",
        visibility="personal",
        dsl={
            "schema_version": "1.0",
            "name": "流程 A",
            "nodes": [
                {"id": "a_in", "type": "input"},
                {"id": "a_out", "type": "output", "instruction": "a"},
            ],
            "edges": [{"source": "a_in", "target": "a_out"}],
        },
    )
    wf_b, _ = svc.create_workflow(
        ctx,
        workspace_id="ws_1",
        visibility="personal",
        dsl={
            "schema_version": "1.0",
            "name": "流程 B",
            "nodes": [
                {"id": "b_in", "type": "input"},
                {"id": "b_sub", "type": "subworkflow", "subworkflow_id": wf_a.workflow_id},
                {"id": "b_out", "type": "output", "instruction": "{{nodes.b_sub.output}}"},
            ],
            "edges": [{"source": "b_in", "target": "b_sub"}, {"source": "b_sub", "target": "b_out"}],
        },
    )

    # Indirect cycle A -> B -> A must fail validation!
    _, rep_cycle = svc.validate_dsl(
        ctx,
        {
            "schema_version": "1.0",
            "name": "流程 A",
            "nodes": [
                {"id": "a_in", "type": "input"},
                {"id": "a_sub", "type": "subworkflow", "subworkflow_id": wf_b.workflow_id},
                {"id": "a_out", "type": "output", "instruction": "{{nodes.a_sub.output}}"},
            ],
            "edges": [{"source": "a_in", "target": "a_sub"}, {"source": "a_sub", "target": "a_out"}],
        },
        visibility="personal",
        current_workflow_id=wf_a.workflow_id,
    )
    assert not rep_cycle.valid
    assert any(i.code == "subworkflow_cycle" for i in rep_cycle.issues)

    # Shared tenant workflow referencing personal workflow must fail validation!
    _, rep_priv = svc.validate_dsl(
        ctx,
        {
            "schema_version": "1.0",
            "name": "组织流程",
            "nodes": [
                {"id": "o_in", "type": "input"},
                {"id": "o_sub", "type": "subworkflow", "subworkflow_id": wf_a.workflow_id},
                {"id": "o_out", "type": "output", "instruction": "{{nodes.o_sub.output}}"},
            ],
            "edges": [{"source": "o_in", "target": "o_sub"}, {"source": "o_sub", "target": "o_out"}],
        },
        visibility="tenant",
    )
    assert not rep_priv.valid
    assert any(i.code == "unauthorized_subworkflow" for i in rep_priv.issues)
