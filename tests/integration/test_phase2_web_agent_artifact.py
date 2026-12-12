"""Phase 2 — Gate 2 Real Backend Integration Suite.

Verifies:
- Real Excel (.xlsx), Word (.docx), PDF (.pdf), PNG (.png) uploads & Base Library reuse
- Real deep-agent-core AgentRunner execution in Bubblewrap with read-only pinned Office Skills
- Real HITL approval -> idempotent resume -> usable .docx deliverable -> LibreOffice PDF preview
- Attention Management (zero raw tool args/stdout/thinking in SSE) & Last-Event-ID reconnect
- Background execution survival without an open SSE connection
"""

from __future__ import annotations

import io
import json
import time
import uuid
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from docx import Document
from fastapi.testclient import TestClient
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import BaseTool
from PIL import Image
from pptx import Presentation
from pypdf import PdfReader, PdfWriter

from apps.api.composition import PlatformContainer, build_container
from apps.api.main import create_app
from packages.contracts.runtime import RuntimeModel
from packages.platform_core.domain.conversations import ModelOption
from packages.platform_core.domain.tenancy import TenantContext


def _make_sample_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Budget"
    ws.append(["Department", "Q1"])
    ws.append(["AI Platform", 125000])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _make_sample_docx() -> bytes:
    doc = Document()
    doc.add_heading("Project Brief", level=1)
    doc.add_paragraph("Deliver Q1 executive summary for Deep Agent Platform.")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_sample_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _make_sample_png() -> bytes:
    img = Image.new("RGB", (64, 64), color=(32, 128, 224))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class OfficeDeliverableChatModel(BaseChatModel):
    """Scripted chat model that inspects all 4 real uploaded files and creates three Office artifacts."""

    @property
    def _llm_type(self) -> str:
        return "office-deliverable-model"

    def bind_tools(
        self, tools: Sequence[dict[str, Any] | type | BaseTool], **kwargs: Any
    ) -> OfficeDeliverableChatModel:
        del tools, kwargs
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        del stop, run_manager, kwargs
        has_tool_result = any(m.type == "tool" for m in messages)
        if not has_tool_result:
            script = (
                "python3 -c \""
                "import openpyxl, docx, os; "
                "from pypdf import PdfReader; "
                "from PIL import Image; "
                "wb = openpyxl.load_workbook('files/budget.xlsx'); "
                "val = wb['Budget']['B2'].value; "
                "brief = docx.Document('files/brief.docx').paragraphs[1].text; "
                "pages = len(PdfReader('files/spec.pdf').pages); "
                "size = Image.open('files/chart.png').size; "
                "skill_ok = os.path.isfile('/platform-skills/docx-ooxml-author/SKILL.md'); "
                "out = docx.Document(); "
                "out.add_heading('Q1 Platform Report', level=1); "
                "out.add_paragraph(f'Budget={val}; Pages={pages}; Image={size}; SkillRO={skill_ok}; Brief={brief}'); "
                "out.save('files/summary_report.docx'); "
                "from pptx import Presentation; "
                "deck = Presentation(); slide = deck.slides.add_slide(deck.slide_layouts[0]); "
                "slide.shapes.title.text = f'Budget={val}'; deck.save('files/summary.pptx'); "
                "book = openpyxl.Workbook(); book.active['A1'] = val; book.save('files/summary.xlsx'); "
                "print('INTERNAL_RAW_STDOUT_DO_NOT_LEAK', val)\""
            )
            return ChatResult(
                generations=[
                    ChatGeneration(
                        message=AIMessage(
                            content="",
                            tool_calls=[{"id": "call_office_1", "name": "execute", "args": {"command": script}}],
                        )
                    )
                ]
            )
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(
                        content="已完成全部上传文件的分析，并生成可交付报告 `summary_report.docx`。"
                    )
                )
            ]
        )


class TestModelFactory:
    def list_models(self, ctx: TenantContext, project_id: str | None = None) -> list[ModelOption]:
        return [
            ModelOption(
                model_id="default",
                label="Deep Agent Office (Contract)",
                provider="local-contract",
                description="Deterministic real-sandbox verification model",
            )
        ]

    def build_model(
        self,
        model_id: str,
        *,
        ctx: TenantContext,
        project_id: str | None = None,
        session_id: str | None = None,
        reasoning_effort: str | None = None,
    ) -> RuntimeModel:
        del model_id, session_id, reasoning_effort
        return RuntimeModel(OfficeDeliverableChatModel())


@pytest.fixture(scope="module")
def phase2_env() -> Iterator[tuple[PlatformContainer, TestClient]]:
    from tests.integration.worker_process import isolated_worker

    with isolated_worker(TestModelFactory()) as settings:
        container = build_container(settings, model_factory=TestModelFactory())
        app = create_app(container=container)
        client = TestClient(app)
        yield container, client
        client.close()
        container.close()


def _parse_sse_lines(raw_text: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip() or block.startswith(":"):
            continue
        data_lines = [line[5:].strip() for line in block.splitlines() if line.startswith("data:")]
        if data_lines:
            events.append(json.loads("\n".join(data_lines)))
    return events


def _wait_for_run_status(
    client: TestClient, headers: dict[str, str], run_id: str, targets: set[str], *, timeout: float = 30.0
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last: dict[str, Any] = {}
    while time.monotonic() < deadline:
        resp = client.get(f"/api/v1/runs/{run_id}", headers=headers)
        assert resp.status_code == 200
        last = resp.json()
        if last["status"] in targets:
            return last
        time.sleep(0.2)
    raise AssertionError(f"Run {run_id} did not reach {targets}; last={last}")


@pytest.mark.integration
def test_gate2_real_attachments_hitl_artifact_preview_and_sse_reconnect(
    phase2_env: tuple[PlatformContainer, TestClient],
) -> None:
    _container, client = phase2_env
    tag = uuid.uuid4().hex[:8]

    # 1. Sign in via dev OIDC token & create tenant/workspace
    tok = client.post(
        "/api/v1/auth/dev-token",
        json={"email": f"gate2+{tag}@example.com", "display_name": "Gate2 User"},
    ).json()["access_token"]
    auth_hdr = {"Authorization": f"Bearer {tok}"}

    me = client.get("/api/v1/me", headers=auth_hdr)
    assert me.status_code == 200

    ten = client.post(
        "/api/v1/tenants",
        headers=auth_hdr,
        json={"name": f"Gate2 Org {tag}", "slug": f"gate2-{tag}"},
    ).json()
    tenant_id = ten["tenant_id"]
    ws_id = ten["personal_workspace_id"]
    hdrs = {**auth_hdr, "X-Tenant-Id": tenant_id}

    # Verify /models endpoint
    models = client.get("/api/v1/models", headers=hdrs).json()
    assert len(models) >= 1 and models[0]["model_id"] == "default"

    # 2. Upload 4 real files: Excel, Word, PDF, PNG (ChatGPT-style attachments -> Base Library)
    uploads = [
        ("budget.xlsx", _make_sample_xlsx(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        ("brief.docx", _make_sample_docx(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("spec.pdf", _make_sample_pdf(), "application/pdf"),
        ("chart.png", _make_sample_png(), "image/png"),
    ]
    file_ids: list[str] = []
    for fname, content, ctype in uploads:
        up = client.post(
            "/api/v1/files/uploads",
            headers=hdrs,
            data={"workspace_id": ws_id},
            files={"file": (fname, content, ctype)},
        )
        assert up.status_code == 201
        body = up.json()
        assert body["filename"] == fname
        # Composer/upload response MUST NOT expose internal object storage keys.
        assert "object_key" not in body
        file_ids.append(body["file_id"])

    # Verify all 4 files appear in Base Library
    lib_files = client.get("/api/v1/files", headers=hdrs, params={"workspace_id": ws_id}).json()
    assert {f["filename"] for f in lib_files} >= {"budget.xlsx", "brief.docx", "spec.pdf", "chart.png"}

    # 3. Create conversation & start background run in `ask` mode with all 4 attachments
    conv = client.post(
        "/api/v1/conversations",
        headers=hdrs,
        json={"workspace_id": ws_id, "permission_mode": "ask"},
    ).json()
    conv_id = conv["conversation_id"]
    branch_id = conv["default_branch_id"]

    started = client.post(
        f"/api/v1/branches/{branch_id}/runs",
        headers=hdrs,
        json={
            "prompt": "请分析这 4 个附件并生成 Q1 汇总报告 summary_report.docx",
            "attachment_ids": file_ids,
            "reasoning_effort": "deep",
        },
    )
    assert started.status_code == 202
    assert started.json()["reasoning_effort"] == "deep"
    run_id = started.json()["run_id"]

    # Wait for HITL interrupt WITHOUT holding an SSE connection open (proves background independence!)
    waiting = _wait_for_run_status(client, hdrs, run_id, {"WAITING_APPROVAL", "FAILED", "COMPLETED"})
    assert waiting["status"] == "WAITING_APPROVAL", f"Unexpected status: {waiting}"
    pending = waiting["pending_interaction"]["pending_tool_calls"]
    assert len(pending) == 1
    assert pending[0]["description"] == "执行 Python 代码"
    assert "args" not in pending[0]
    tool_call_id = pending[0]["tool_call_id"]

    competing = client.post(
        f"/api/v1/branches/{branch_id}/runs", headers=hdrs,
        json={"prompt": "不得写入历史", "attachment_ids": ["invalid-file"]},
    )
    assert competing.status_code == 409
    assert len(client.get(f"/api/v1/branches/{branch_id}/messages", headers=hdrs).json()) == 1

    # 4. Approve tool call with idempotency key (and replay identical key to verify idempotency)
    decision_body = {
        "idempotency_key": f"approve-{tag}",
        "decisions": [{"tool_call_id": tool_call_id, "decision": "approve"}],
    }
    invalid = client.post(
        f"/api/v1/approvals/{run_id}/decisions", headers=hdrs,
        json={"idempotency_key": f"old-{tag}", "decisions": [{"tool_call_id": "stale", "decision": "approve"}]},
    )
    assert invalid.status_code == 409
    d1 = client.post(f"/api/v1/approvals/{run_id}/decisions", headers=hdrs, json=decision_body)
    d2 = client.post(f"/api/v1/approvals/{run_id}/decisions", headers=hdrs, json=decision_body)
    assert d1.status_code == 202 and d2.status_code == 202
    assert d1.json()["command_id"] == d2.json()["command_id"]

    # Wait for background completion
    completed = _wait_for_run_status(client, hdrs, run_id, {"COMPLETED", "FAILED"})
    assert completed["status"] == "COMPLETED", f"Run failed: {completed}"
    assert "summary_report.docx" in completed["output_text"]

    # 5. Verify SSE replay, Attention Management (zero raw stdout/args), and Last-Event-ID reconnect
    full_sse = client.get(f"/api/v1/runs/{run_id}/events", headers=hdrs)
    assert full_sse.status_code == 200
    all_events = _parse_sse_lines(full_sse.text)
    assert len(all_events) >= 3
    seqs = [e["sequence"] for e in all_events]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)

    # Attention Management invariant: NO raw tool stdout, raw python script, or exit_code leaked!
    raw_sse_text = full_sse.text
    assert "INTERNAL_RAW_STDOUT_DO_NOT_LEAK" not in raw_sse_text
    assert "openpyxl.load_workbook" not in raw_sse_text
    assert "exit_code" not in raw_sse_text

    # ArtifactAvailable MUST appear before the final RunCompleted!
    event_types = [e["event_type"] for e in all_events]
    assert event_types.count("ArtifactAvailable") == 3
    assert event_types[-1] == "RunCompleted"
    assert "RunCompleted" in event_types
    assert event_types.index("ArtifactAvailable") < len(event_types) - 1

    # Last-Event-ID reconnect replays strictly newer sequences only
    cut_seq = all_events[1]["sequence"]
    replayed_sse = client.get(
        f"/api/v1/runs/{run_id}/events",
        headers={**hdrs, "Last-Event-ID": str(cut_seq)},
    )
    replayed_events = _parse_sse_lines(replayed_sse.text)
    assert all(e["sequence"] > cut_seq for e in replayed_events)
    assert [e["sequence"] for e in replayed_events] == [s for s in seqs if s > cut_seq]

    # 6. Verify usable Deliverable Artifact (.docx) + real LibreOffice PDF Preview!
    arts = client.get("/api/v1/artifacts", headers=hdrs, params={"conversation_id": conv_id}).json()
    assert len(arts) == 3
    assert {item["filename"] for item in arts} == {"summary_report.docx", "summary.xlsx", "summary.pptx"}
    files = {}
    for art in arts:
        url = f"/api/v1/artifacts/{art['artifact_id']}"
        dl = client.get(url + "/download", headers=hdrs)
        assert dl.status_code == 200
        files[art["filename"]] = io.BytesIO(dl.content)
        preview = client.get(url + "/preview", headers=hdrs)
        assert preview.status_code == 200
        assert preview.headers["content-type"].startswith("application/pdf")
        assert preview.content.startswith(b"%PDF-")
        assert len(PdfReader(io.BytesIO(preview.content)).pages) >= 1
    assert openpyxl.load_workbook(files["summary.xlsx"]).active["A1"].value == 125000
    assert Presentation(files["summary.pptx"]).slides[0].shapes.title.text == "Budget=125000"
    parsed_doc = Document(files["summary_report.docx"])
    full_doc_text = "\n".join(p.text for p in parsed_doc.paragraphs)
    assert "Budget=125000" in full_doc_text
    assert "Pages=1" in full_doc_text
    assert "Image=(64, 64)" in full_doc_text
    assert "SkillRO=True" in full_doc_text

    stale = client.post(
        f"/api/v1/approvals/{run_id}/decisions", headers=hdrs,
        json={**decision_body, "idempotency_key": f"stale-{tag}"},
    )
    assert stale.status_code == 409
    assert client.get(f"/api/v1/runs/{run_id}", headers=hdrs).json()["status"] == "COMPLETED"

    # 7. Verify conversation messages persisted cleanly (user with 4 attachments + assistant answer)
    msgs = client.get(f"/api/v1/branches/{branch_id}/messages", headers=hdrs).json()
    assert len(msgs) == 2
    assert msgs[0]["role"] == "user" and len(msgs[0]["attachments"]) == 4
    assert msgs[1]["role"] == "assistant" and "summary_report.docx" in msgs[1]["content"]

    # An assistant fork restores exported files without repeating the generating command.
    forked = client.post(f"/api/v1/branches/{branch_id}/forks", headers=hdrs, json={"node_id": msgs[1]["node_id"]})
    assert forked.status_code == 201
    child = forked.json()["branch_id"]
    inherited = Path(_container.settings.runtime_data_dir) / "workspaces" / tenant_id / child / "files"
    for name, data in files.items():
        assert (inherited / name).read_bytes() == data.getvalue()
    assert client.get(f"/api/v1/branches/{child}/runs", headers=hdrs).json() == []
