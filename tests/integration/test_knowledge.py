"""Knowledge tests use real Office bytes, the authenticated API, S3 and pgvector."""

import io
import uuid

import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook

from apps.api.main import create_app


def samples():
    doc = Document()
    doc.add_heading("差旅报销办法", level=1)
    doc.add_paragraph("杭州出差的住宿费上限为每人每晚 480 元。")
    word = io.BytesIO()
    doc.save(word)
    book = Workbook()
    book.active.title = "采购计划"
    book.active.append(["产品", "数量", "交货月份"])
    book.active.append(["松林传感器", 317, "十月"])
    excel = io.BytesIO()
    book.save(excel)
    return [
        ("travel.docx", word.getvalue(), "杭州住宿费上限是多少？", "480", "段落 2"),
        ("delivery.xlsx", excel.getvalue(), "松林传感器的数量是多少？", "317", "采购计划!A2:C2"),
        (
            "launch.md",
            "# 星河计划\n\n星河项目的验收日期定为 2027 年 4 月 16 日。".encode(),
            "星河项目验收日期是哪一天？",
            "4 月 16 日",
            "星河计划",
        ),
    ]


def login(client):
    tag = uuid.uuid4().hex[:10]
    client.headers.clear()
    token = client.post("/api/v1/auth/dev-token", json={"email": f"kb.{tag}@example.com"}).json()
    client.headers["Authorization"] = "Bearer " + token["access_token"]
    tenant = client.post("/api/v1/tenants", json={"name": tag, "slug": "kb-" + tag}).json()
    client.headers["X-Tenant-Id"] = tenant["tenant_id"]
    return tenant["personal_workspace_id"]


@pytest.fixture(scope="module")
def corpus():
    with TestClient(create_app()) as client:
        ws = login(client)
        ids = {}
        for name, data, *_ in samples():
            upload = client.post("/api/v1/files/uploads", data={"workspace_id": ws}, files={"file": (name, data)})
            assert upload.status_code == 201, upload.text
            ids[name] = upload.json()["file_id"]
        yield client, ws, ids


@pytest.mark.integration
@pytest.mark.parametrize("case", range(3))
def test_grounded_answers(corpus, case):
    client, _, ids = corpus
    name, _, question, expected, location = samples()[case]
    answer = client.post("/api/v1/knowledge/ask", json={"question": question})
    assert answer.status_code == 200, answer.text
    payload = answer.json()
    assert expected in payload["answer"]
    hit = payload["citations"][0]
    assert hit["file_id"] == ids[name]
    assert expected in hit["text"] and location in hit["location"]
    assert hit["version_id"] and hit["source_id"]


@pytest.mark.integration
def test_scope_and_revocation():
    with TestClient(create_app()) as client:
        ws = login(client)
        base = "/api/v1/knowledge"
        space = client.post(base + "/spaces", json={"name": "项目笔记"}).json()["space_id"]
        url = f"{base}/spaces/{space}"
        question = "山海项目预算是多少？"

        def ask(scope):
            return client.post(base + "/ask", json={"question": question, "space_id": scope})

        data = "山海项目预算为 1234 万元。".encode()
        uploaded = client.post(url + "/uploads", data={"workspace_id": ws}, files={"file": ("预算.txt", data)})
        fid = uploaded.json()["file_id"]
        assert ask("base").json() == {"answer": "未找到相关依据。", "citations": [], "skipped": []}
        assert "1234" in ask(space).json()["answer"]
        assert not ask("base").json()["citations"]
        assert client.delete(f"/api/v1/files/{fid}").status_code == 204
        assert not ask(space).json()["citations"]
        assert client.get(url + "/files").json() == []
        fid = client.post(
            "/api/v1/files/uploads", data={"workspace_id": ws}, files={"file": ("预算.txt", data)}
        ).json()["file_id"]
        assert not ask(space).json()["citations"]
        for _ in range(2):
            assert client.put(url + "/files/" + fid).status_code == 204
        assert ask(space).json()["citations"] == ask("base").json()["citations"]
        assert client.post(base + "/ask", json={"question": "火星天气如何？"}).json()["citations"] == []
        assert client.get(f"/api/v1/files/{fid}/content").content == data
        assert client.delete(url + "/files/" + fid).status_code == 204
        assert not ask(space).json()["citations"]
        assert "1234" in ask("base").json()["answer"]
        assert client.put(url + "/files/" + fid).status_code == 204
        owner = dict(client.headers)
        login(client)
        assert ask(space).status_code == 404
        assert not ask("base").json()["citations"]
        assert client.get(url + "/files").status_code == 404
        assert client.get(f"/api/v1/files/{fid}/content").status_code == 404
        member = client.get("/api/v1/me").json()["principal_id"]
        assert (
            client.post(
                "/api/v1/tenants/members", headers=owner, json={"principal_id": member, "role": "member"}
            ).status_code
            == 201
        )
        client.headers["X-Tenant-Id"] = owner["x-tenant-id"]
        assert client.get(base + "/spaces").json() == []
        assert ask(space).status_code == 404
        assert not ask("base").json()["citations"]
        assert client.get("/api/v1/files").json() == []
        assert client.get(f"/api/v1/files/{fid}/content").status_code == 404


@pytest.mark.integration
def test_same_attribute_different_subject_has_no_evidence(corpus):
    client, _, _ = corpus
    for question in ("北京住宿费上限是多少？", "白鹭项目验收日期是哪一天？"):
        result = client.post("/api/v1/knowledge/ask", json={"question": question}).json()
        assert result["citations"] == []
        assert result["answer"] == "未找到相关依据。"


@pytest.mark.integration
def test_conflicting_sources_and_damaged_document():
    with TestClient(create_app()) as client:
        ws = login(client)
        for name, data in [
            ("旧标准.txt", "深圳出差住宿费上限为 400 元。".encode()),
            ("新标准.txt", "深圳出差住宿费上限为 500 元。".encode()),
            ("破损.docx", b"not a zip"),
        ]:
            response = client.post("/api/v1/files/uploads", data={"workspace_id": ws}, files={"file": (name, data)})
            assert response.status_code == 201
        result = client.post("/api/v1/knowledge/ask", json={"question": "深圳住宿费上限是多少？"}).json()
        assert result["skipped"] == ["破损.docx"]
        assert {hit["filename"] for hit in result["citations"]} == {"旧标准.txt", "新标准.txt"}
        assert "400" in result["answer"] and "500" in result["answer"]
