"""Unit tests for deterministic workflow file parsing, HTML/PPTX outputs, loop-back observability, and connectors."""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from docx import Document as DocxDocument
from openpyxl import Workbook
from pptx import Presentation

from apps.api.routers.workflows import _ser_node_run
from packages.platform_core.application.connector_service import ConnectorService
from packages.platform_core.application.workflow_file_parser import (
    MAX_PARSE_FILE_BYTES,
    parse_workflow_file_bytes,
    parse_workflow_files,
)
from packages.platform_core.application.workflow_service import WorkflowService
from packages.platform_core.domain.tenancy import TenantContext, TenantRole, Workspace, WorkspaceKind
from packages.platform_core.domain.workflows import WorkflowRunStatus, validate_workflow_dsl
from tests.unit.test_workflow_langgraph_engine import (
    _ctx,
    _FakeAuditRepo,
    _FakeLlmRunner,
    _InMemoryWorkflowRepo,
)


def _make_xlsx_template() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "企业填报表"
    ws.merge_cells("A1:D1")
    ws["A1"] = "2026年Q1企业研发统计表"
    ws.append(["指标名称", "单位", "是否必填", "校验规则"])
    ws.append(["统一社会信用代码", "文本", "是", "18位字母数字"])
    ws.append(["研发费用合计", "万元", "是", "等于人工费+直接投入"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_docx() -> bytes:
    doc = DocxDocument()
    doc.add_heading("财务内控规范", level=1)
    doc.add_paragraph("单笔超 50 万元需财务总监审批。")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.rows[0].cells[0].text = "角色"
    tbl.rows[0].cells[1].text = "阈值"
    tbl.rows[1].cells[0].text = "总监"
    tbl.rows[1].cells[1].text = "50万元"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_pptx() -> bytes:
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Q1 经营复盘"
    slide.placeholders[1].text = "营收同比增长 18%"
    slide.notes_slide.notes_text_frame.text = "备注：重点关注研发占比"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def _make_minimal_pdf(text: str = "Audit Notice 2026") -> bytes:
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(content)} >> stream\n".encode("latin-1") + content + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    return bytes(out)


class _FakeFileService:
    def __init__(self) -> None:
        self.files: dict[str, tuple[SimpleNamespace, bytes]] = {}
        self.counter = 0

    def add(self, filename: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        self.counter += 1
        fid = f"fil_{self.counter:06d}"
        rec = SimpleNamespace(file_id=fid, filename=filename, content_type=content_type, size_bytes=len(data))
        self.files[fid] = (rec, data)
        return fid

    def download_file(self, ctx: TenantContext, file_id: str) -> tuple[SimpleNamespace, bytes]:
        if file_id not in self.files:
            raise FileNotFoundError(file_id)
        return self.files[file_id]

    def upload_file(
        self,
        ctx: TenantContext,
        *,
        filename: str,
        content_type: str = "application/octet-stream",
        data: bytes | None = None,
        content: bytes | None = None,
        **kwargs: Any,
    ) -> SimpleNamespace:
        raw = data if data is not None else (content or b"")
        fid = self.add(filename, raw, content_type)
        return self.files[fid][0]


def _make_full_service(
    llm_handler: Any,
    *,
    files: _FakeFileService | None = None,
    connector_service: Any = None,
) -> tuple[WorkflowService, _FakeLlmRunner, _FakeFileService]:
    repo = _InMemoryWorkflowRepo()
    fake_llm = _FakeLlmRunner(llm_handler)
    file_svc = files or _FakeFileService()
    tenancy = type(
        "_Tenancy",
        (),
        {
            "get_workspace": lambda self, ctx, wid: Workspace(
                workspace_id=wid,
                tenant_id=ctx.tenant_id,
                name="Test Workspace",
                kind=WorkspaceKind.PERSONAL,
                owner_principal_id=ctx.principal_id,
                created_at=datetime.now(UTC),
            )
        },
    )()
    svc = WorkflowService(
        repo=repo,
        tenancy=tenancy,
        audits=_FakeAuditRepo(),
        agent_run_service=None,
        workflow_model=fake_llm,
        file_service=file_svc,
        connector_service=connector_service,
    )
    return svc, fake_llm, file_svc


def test_parse_workflow_files_supports_office_pdf_csv_json_and_guards_malicious_inputs() -> None:
    xlsx_text, xlsx_res = parse_workflow_file_bytes(
        filename="模板.xlsx", data=_make_xlsx_template(), parse_mode="template"
    )
    assert xlsx_res["format"] == "xlsx"
    assert xlsx_res["sheet_count"] == 1
    assert xlsx_res["sheets"][0]["merged_ranges"] == ["A1:D1"]
    assert "grid_preview" in xlsx_res["sheets"][0]
    assert "统一社会信用代码" in xlsx_text

    docx_text, docx_res = parse_workflow_file_bytes(filename="规范.docx", data=_make_docx(), parse_mode="auto")
    assert docx_res["format"] == "docx"
    assert "财务内控规范" in docx_text
    assert len(docx_res["tables"]) == 1

    pptx_text, pptx_res = parse_workflow_file_bytes(filename="复盘.pptx", data=_make_pptx(), parse_mode="auto")
    assert pptx_res["format"] == "pptx"
    assert pptx_res["slide_count"] == 1
    assert "重点关注研发占比" in pptx_text

    pdf_text, pdf_res = parse_workflow_file_bytes(
        filename="notice.pdf", data=_make_minimal_pdf("Audit Notice 2026"), parse_mode="auto"
    )
    assert pdf_res["format"] == "pdf"
    assert pdf_res["page_count"] == 1
    assert "Audit Notice 2026" in pdf_text

    _, csv_res = parse_workflow_file_bytes(filename="data.csv", data=b"a,b\n1,2\n3,4\n", parse_mode="table")
    assert csv_res["row_count"] == 2
    assert csv_res["headers"] == ["a", "b"]

    _, json_res = parse_workflow_file_bytes(filename="cfg.json", data=b'{"env":"prod","threshold":50}', parse_mode="auto")
    assert json_res["format"] == "json"
    assert json_res["parsed_json"]["threshold"] == 50

    multi_text, multi = parse_workflow_files([("a.md", b"# Hello"), ("b.csv", b"k,v\nx,1\n")], parse_mode="auto")
    assert multi["file_count"] == 2
    assert "Hello" in multi_text and "x" in multi_text

    with pytest.raises(ValueError, match="Unsupported file format"):
        parse_workflow_file_bytes(filename="malware.exe", data=b"MZ\x90\x00")

    with pytest.raises(ValueError, match="exceeds"):
        parse_workflow_file_bytes(filename="huge.txt", data=b"a" * (MAX_PARSE_FILE_BYTES + 1))

    # ZIP bomb guard (> 100MB uncompressed in a tiny zip)
    bomb_buf = io.BytesIO()
    with zipfile.ZipFile(bomb_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", b"A" * (110 * 1024 * 1024))
    with pytest.raises(ValueError, match="uncompressed|limit|安全"):
        parse_workflow_file_bytes(filename="bomb.docx", data=bomb_buf.getvalue())


def test_file_parse_node_state_self_ref_and_html_pptx_artifacts() -> None:
    files = _FakeFileService()
    fid = files.add("研发模板.xlsx", _make_xlsx_template())

    def _llm(kw: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
        return (
            '{"form_title": "研发填报表单", "field_count": 2}',
            {"form_title": "研发填报表单", "field_count": 2, "_model": "opencode-go/deepseek-v4.1-flash"},
            "wfl_1",
        )

    svc, _, _ = _make_full_service(_llm, files=files)
    dsl = {
        "schema_version": "1.0",
        "name": "template-to-html-and-pptx",
        "inputs": {"tpl": {"type": "file", "required": True}},
        "state_schema": {"spec": {"type": "json", "default": {}, "reducer": "replace"}},
        "nodes": [
            {"id": "inp", "type": "input", "title": "导入模板"},
            {"id": "parse", "type": "file_parse", "title": "解析模板", "file_source": "{{inputs.tpl}}", "parse_mode": "template"},
            {
                "id": "extract",
                "type": "llm",
                "title": "提取规范",
                "instruction": "解析 {{nodes.parse.text}}",
                "response_format": "json_schema",
                "output_schema": {"form_title": {"type": "string", "required": True}},
                "state_updates": {"spec": "{{nodes.extract.data}}"},
            },
            {
                "id": "html_out",
                "type": "output",
                "title": "可视化表单",
                "artifact_type": "html",
                "instruction": "<!DOCTYPE html><html><body><h1>{{state.spec.form_title}}</h1></body></html>",
            },
            {
                "id": "pptx_out",
                "type": "output",
                "title": "汇报幻灯片",
                "artifact_type": "pptx",
                "instruction": "# 汇报总结\n- 模板解析完成\n- 表单已生成",
            },
        ],
        "edges": [
            {"source": "inp", "target": "parse"},
            {"source": "parse", "target": "extract"},
            {"source": "extract", "target": "html_out"},
            {"source": "extract", "target": "pptx_out"},
        ],
    }

    parsed, report = validate_workflow_dsl(dsl)
    assert parsed is not None and report.valid is True, report.to_dict()

    wf, _ = svc.create_workflow(_ctx(), workspace_id="ws_1", dsl=dsl)
    run = svc.start_run(_ctx(), wf.workflow_id, inputs={"tpl": fid}, trigger_type="test", execute_inline=True)
    assert run.status == WorkflowRunStatus.COMPLETED
    # Internal underscore keys stripped before state_updates
    assert "_metrics" not in run.outputs["state"]["spec"]
    assert run.outputs["state"]["spec"]["form_title"] == "研发填报表单"

    _, nodes = svc.get_run_detail(_ctx(), run.workflow_run_id)
    by_id = {nr.node_id: _ser_node_run(nr) for nr in nodes}
    assert by_id["parse"]["metrics"]["file_count"] == 1
    assert by_id["parse"]["metrics"]["sheet_count"] == 1

    html_aid = by_id["html_out"]["artifact_ids"][0]
    html_rec, html_bytes = files.download_file(_ctx(), html_aid)
    assert html_rec.filename.endswith(".html")
    assert "<h1>研发填报表单</h1>" in html_bytes.decode("utf-8")

    pptx_aid = by_id["pptx_out"]["artifact_ids"][0]
    pptx_rec, pptx_bytes = files.download_file(_ctx(), pptx_aid)
    assert pptx_rec.filename.endswith(".pptx")
    prs = Presentation(io.BytesIO(pptx_bytes))
    assert len(prs.slides) >= 1


def test_loop_back_multi_round_logs_skipped_metrics_and_stagnation_warning() -> None:
    def _llm(kw: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
        if kw["node_id"] == "gen":
            return ("BAD", {"_model": "test-m", "_usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15}}, "w1")
        return ("FIXED", {"_model": "test-m", "_usage": {"input_tokens": 20, "output_tokens": 10, "total_tokens": 30}}, "w2")

    svc, _, _ = _make_full_service(_llm)
    dsl = {
        "schema_version": "1.0",
        "name": "loop-observability",
        "state_schema": {"draft": {"type": "string", "default": "", "reducer": "replace"}},
        "nodes": [
            {"id": "inp", "type": "input", "title": "输入"},
            {"id": "gen", "type": "llm", "title": "初稿", "instruction": "go", "state_updates": {"draft": "{{output}}"}},
            {
                "id": "check",
                "type": "code",
                "title": "校验",
                "code": (
                    "def main(i, n, s):\n"
                    "    ok = s.get('draft') == 'FIXED'\n"
                    "    print('round_ok=' + str(ok))\n"
                    "    return {'valid': ok, 'sig': '' if ok else 'ERR_1', 'output': str(ok)}\n"
                ),
            },
            {
                "id": "gate",
                "type": "condition",
                "title": "网关",
                "cases": [
                    {"id": "ok", "label": "通过", "expression": "nodes.check.valid == True"},
                    {"id": "fix", "label": "修复", "expression": "nodes.check.valid == False"},
                ],
            },
            {"id": "repair", "type": "llm", "title": "修复", "instruction": "fix", "state_updates": {"draft": "{{output}}"}},
            {"id": "out", "type": "output", "title": "输出", "instruction": "{{state.draft}}"},
        ],
        "edges": [
            {"source": "inp", "target": "gen"},
            {"source": "gen", "target": "check"},
            {"source": "check", "target": "gate"},
            {"source": "gate", "target": "out", "condition_label": "ok"},
            {"source": "gate", "target": "repair", "condition_label": "fix"},
            {"source": "repair", "target": "check", "edge_kind": "loop_back", "max_iterations": 3, "stagnation_key": "nodes.check.sig"},
        ],
    }

    wf, _ = svc.create_workflow(_ctx(), workspace_id="ws_1", dsl=dsl)
    run = svc.start_run(_ctx(), wf.workflow_id, inputs={}, trigger_type="test", execute_inline=True)
    _, nodes = svc.get_run_detail(_ctx(), run.workflow_run_id)
    by_id = {nr.node_id: _ser_node_run(nr) for nr in nodes}

    # Check combines Round 1 (False) and Round 2 (True) logs chronologically
    check_msgs = [l["message"] for l in by_id["check"]["logs"]]
    assert any("round_ok=False" in m for m in check_msgs)
    assert any("round_ok=True" in m for m in check_msgs)

    # Repair executed in Round 1 and was skipped in Round 2 -> preserves real model/tokens + skip note
    assert by_id["repair"]["status"] == "SKIPPED"
    assert by_id["repair"]["attempt"] == 1
    assert by_id["repair"]["metrics"]["model"] == "test-m"
    assert by_id["repair"]["metrics"]["usage"]["total_tokens"] == 30
    assert any("第 2 轮上游条件未命中，本轮已跳过" in l["message"] for l in by_id["repair"]["logs"])

    # Stagnation circuit-breaker emits factual warning log on repair
    svc_stuck, _, _ = _make_full_service(lambda kw: ("STILL_BAD", {}, "w_stuck"))
    wf2, _ = svc_stuck.create_workflow(_ctx(), workspace_id="ws_1", dsl=dsl)
    run2 = svc_stuck.start_run(_ctx(), wf2.workflow_id, inputs={}, trigger_type="test", execute_inline=True)
    _, nodes2 = svc_stuck.get_run_detail(_ctx(), run2.workflow_run_id)
    by_id2 = {nr.node_id: _ser_node_run(nr) for nr in nodes2}
    assert any("回环保护触发" in l["message"] and "stagnation" in l["message"] for l in by_id2["repair"]["logs"])
    # Never-executed output branch has None metrics & factual single skip log
    assert by_id2["out"]["metrics"] is None
    assert [l["message"] for l in by_id2["out"]["logs"]] == ["上游条件未命中，当前分支已跳过"]


def test_personal_and_org_connector_scope_dry_run_live_and_idempotency() -> None:
    invocations: list[tuple[str, str, dict[str, Any]]] = []
    org_conn = SimpleNamespace(
        definition=SimpleNamespace(display_name="组织 Jira", slug="org-jira"),
        installation=SimpleNamespace(
            installation_id="ins_org",
            scope="organization",
            cached_tools=[
                {"name": "create_issue", "remote_name": "create_issue", "mutating": True, "description": "创建工单"},
            ],
        ),
        tool_policies={"create_issue": "allow"},
        allowed_remote_tools=None,
    )
    personal_conn = SimpleNamespace(
        definition=SimpleNamespace(display_name="个人飞书", slug="personal-feishu"),
        installation=SimpleNamespace(
            installation_id="ins_personal",
            scope="personal",
            cached_tools=[
                {"name": "send_note", "remote_name": "send_note", "mutating": True, "description": "发送个人备忘"},
            ],
        ),
        tool_policies={"send_note": "allow"},
        allowed_remote_tools=None,
    )

    class _FakeConnectorSvc:
        filter_tools_for_auth = staticmethod(ConnectorService.filter_tools_for_auth)

        def list_runtime_installations(self, ctx: TenantContext) -> list[Any]:
            return [org_conn, personal_conn] if ctx.principal_id == "usr_1" else [org_conn]

        def invoke_installation_tool(
            self,
            ctx: TenantContext,
            installation_id: str,
            tool_name: str,
            arguments: dict[str, Any],
            *,
            project_id: str | None = None,
            forbid_personal: bool = False,
            blocked_tool_patterns: frozenset[str] = frozenset(),
        ) -> dict[str, Any]:
            invocations.append((installation_id, tool_name, dict(arguments)))
            return {"ok": True, "tool": tool_name}

    svc, _, _ = _make_full_service(lambda kw: ("ok", {}, "w1"), connector_service=_FakeConnectorSvc())
    owner_tools = svc.list_workflow_tools(_ctx())
    assert {(t["connector_id"], t["scope"]) for t in owner_tools} == {
        ("ins_org", "organization"),
        ("ins_personal", "personal"),
    }

    other_ctx = TenantContext(tenant_id="ten_1", principal_id="usr_other", role=TenantRole.MEMBER)
    other_tools = svc.list_workflow_tools(other_ctx)
    assert [t["connector_id"] for t in other_tools] == ["ins_org"]

    dsl = {
        "schema_version": "1.0",
        "name": "org-and-personal-connector-flow",
        "nodes": [
            {"id": "inp", "type": "input", "title": "开始"},
            {
                "id": "org_act",
                "type": "tool",
                "title": "组织建单",
                "connector_id": "ins_org",
                "tool_name": "create_issue",
                "has_side_effect": True,
                "tool_args": {"title": "P0 异常"},
            },
            {
                "id": "me_act",
                "type": "tool",
                "title": "个人通知",
                "connector_id": "ins_personal",
                "tool_name": "send_note",
                "has_side_effect": True,
                "tool_args": {"msg": "已建单"},
            },
        ],
        "edges": [
            {"source": "inp", "target": "org_act"},
            {"source": "org_act", "target": "me_act"},
        ],
    }

    # Other user cannot validate workflow using owner's personal connector
    assert not svc.validate_dsl(other_ctx, dsl)[1].valid

    wf, report = svc.create_workflow(_ctx(), workspace_id="ws_1", dsl=dsl)
    assert report.valid is True

    # Test mode dry-run blocks mutating tools with zero real invocations
    test_run = svc.start_run(_ctx(), wf.workflow_id, inputs={}, trigger_type="test", execute_inline=True)
    assert test_run.status == WorkflowRunStatus.COMPLETED
    assert invocations == []

    # Manual mode invokes both org and personal connectors once
    live_run = svc.start_run(_ctx(), wf.workflow_id, inputs={}, trigger_type="manual", execute_inline=True)
    assert live_run.status == WorkflowRunStatus.COMPLETED
    assert len(invocations) == 2

    # Side-effect idempotency prevents duplicate call on retry
    svc.execute_single_node(_ctx(), live_run.workflow_run_id, "org_act")
    assert len(invocations) == 2


def test_fail_run_marks_non_terminal_run_failed_with_factual_error() -> None:
    svc, _, _ = _make_full_service(lambda kw: ("ok", {}, "w1"))
    dsl = {
        "schema_version": "1.0",
        "name": "fail-closed-worker-test",
        "nodes": [
            {"id": "inp", "type": "input", "title": "开始"},
            {"id": "out", "type": "output", "title": "输出", "instruction": "done"},
        ],
        "edges": [{"source": "inp", "target": "out"}],
    }
    wf, _ = svc.create_workflow(_ctx(), workspace_id="ws_1", dsl=dsl)
    # Simulate dispatched run stuck in PENDING because worker activity crashed
    svc._dispatch_workflow = lambda ref: None  # type: ignore[assignment]
    run = svc.start_run(_ctx(), wf.workflow_id, inputs={}, trigger_type="manual", execute_inline=False)
    assert run.status == WorkflowRunStatus.PENDING

    failed = svc.fail_run(_ctx(), run.workflow_run_id, "Activity plan_workflow_wave failed: schema mismatch")
    assert failed.status == WorkflowRunStatus.FAILED
    assert "schema mismatch" in (failed.error_message or "")


def test_disconnected_node_rejected_by_validator_and_never_executed() -> None:
    svc, fake_llm, _ = _make_full_service(lambda kw: ("should-not-run", {}, "w1"))
    disconnected_dsl = {
        "schema_version": "1.0",
        "name": "disconnected-guard",
        "inputs": {"topic": {"type": "string", "required": True}},
        "nodes": [
            {"id": "inp", "type": "input", "title": "输入"},
            {"id": "orphan_llm", "type": "llm", "title": "未连线节点", "instruction": "直接读取 {{inputs.topic}}"},
        ],
        "edges": [],
    }
    _, report = validate_workflow_dsl(disconnected_dsl)
    assert report.valid is False
    assert any(i.code == "disconnected_node" and i.node_id == "orphan_llm" for i in report.issues)

    # Even if a run snapshot somehow contained an orphan node, plan_next_wave strictly skips it.
    connected_dsl = {**disconnected_dsl, "edges": [{"source": "inp", "target": "orphan_llm"}]}
    wf, ok_report = svc.create_workflow(_ctx(), workspace_id="ws_1", dsl=connected_dsl)
    assert ok_report.valid is True
    # Start a run with snapshot stripped of edges to verify runtime guard
    svc._dispatch_workflow = lambda ref: None  # type: ignore[assignment]
    run = svc.start_run(_ctx(), wf.workflow_id, inputs={"topic": "hello"}, trigger_type="manual", execute_inline=False)
    svc._repo.runs[run.workflow_run_id] = run.__class__(
        **{**run.__dict__, "dsl_snapshot": {**run.dsl_snapshot, "edges": []}}
    )
    svc.execute_workflow_run(_ctx(), run.workflow_run_id)
    _, nodes = svc.get_run_detail(_ctx(), run.workflow_run_id)
    by_id = {nr.node_id: nr for nr in nodes}
    assert by_id["inp"].status == WorkflowRunStatus.COMPLETED
    assert by_id["orphan_llm"].status == WorkflowRunStatus.SKIPPED
    assert fake_llm.calls == []
