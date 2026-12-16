"""Data and authorization invariants across the knowledge storage and indexing boundaries."""

import json

import pytest
from sqlalchemy import event, text

from packages.platform_core.application.knowledge_service import terms, vector
from tests.integration.test_knowledge import login
from tests.integration.test_workspace_lists import workspace

pytestmark = pytest.mark.integration
SPACES = "/api/v1/knowledge/spaces"


def test_batch_rows_match_original_text_ordinal_and_vector():
    with workspace() as (client, db, ctx, ws):
        inserts = []

        def count(conn, cursor, statement, params, context, many):
            if "INSERT INTO knowledge.chunks" in statement:
                inserts.append(len(params) if many else 1)

        space = client.post(SPACES, json={"name": "观测"}).raise_for_status().json()["space_id"]
        lines = ['引号" \'、逗号, 反斜杠\\、\t 🌊 {NULL}', "aB１２３ _测试"] * 257 + ["最后一行 END"]
        event.listen(db.engine, "before_cursor_execute", count)
        try:
            fid = client.post(
                f"{SPACES}/{space}/uploads",
                data={"workspace_id": ws},
                files={"file": ("data.txt", "\n".join(lines).encode())},
            ).raise_for_status().json()["file_id"]
        finally:
            event.remove(db.engine, "before_cursor_execute", count)

        with db.tenant_transaction(ctx) as conn:
            rows = conn.execute(text("""
                SELECT ordinal, location, body, embedding::text FROM knowledge.chunks
                WHERE file_id=:file ORDER BY ordinal
            """), {"file": fid}).all()
        assert len(rows) == len(lines)
        for i, (n, loc, body, embedding) in enumerate(rows):
            assert (n, loc, body, json.loads(embedding)) == (i, f"行 {i+1}", lines[i], vector(terms(lines[i])))
        assert 0 < sum(inserts) <= 3


def test_reader_cannot_leave_an_orphan_upload_or_remove_another_members_document():
    with workspace() as (client, _db, ctx, ws):
        space = client.post(SPACES, json={"name": "共享", "visibility": "tenant"}).raise_for_status().json()["space_id"]
        path = f"{SPACES}/{space}"
        doc = client.post(path + "/uploads", data={"workspace_id": ws}, files={"file": ("one.txt", b"one")})
        fid = doc.raise_for_status().json()["file_id"]
        owner = dict(client.headers)
        login(client)
        pid = client.get("/api/v1/me").raise_for_status().json()["principal_id"]
        membership = client.post("/api/v1/tenants/members", headers=owner, json={"principal_id": pid, "role": "member"})
        personal = membership.raise_for_status().json()["personal_workspace_id"]
        client.headers["X-Tenant-Id"] = ctx.tenant_id
        assert client.get(path + "/files").raise_for_status().json()[0]["file_id"] == fid
        denied = client.post(path + "/uploads", data={"workspace_id": personal}, files={"file": ("two.txt", b"two")})
        assert denied.status_code == 403
        assert client.get("/api/v1/files").raise_for_status().json() == []
        assert client.delete(path + "/files/" + fid).status_code == 403
        assert client.get(path + "/files").raise_for_status().json()[0]["file_id"] == fid


def test_parse_failure_rolls_back_previous_batches_and_allows_retry(monkeypatch):
    with workspace() as (client, _db, ctx, ws):
        service = client.app.state.container.knowledge_service
        space = client.post(SPACES, json={"name": "观测"}).raise_for_status().json()["space_id"]
        path = f"{SPACES}/{space}"

        def broken(*_):
            for i in range(1025):
                yield str(i), "provisional"
            raise ValueError("invalid page")

        with monkeypatch.context() as patch:
            patch.setattr(service, "parse", broken)
            fid = client.post(
                path + "/uploads", data={"workspace_id": ws}, files={"file": ("data.txt", b"good")}
            ).raise_for_status().json()["file_id"]
        doc, = client.get(path + "/files").raise_for_status().json()
        assert not doc["indexed"] and doc["state"] == "unreadable" and doc["chunks"] == 0
        assert not service.index.passages(ctx, space, exact="provisional")
        assert client.post(f"{path}/files/{fid}/index").status_code == 202
        assert service.index.passages(ctx, space, exact="good")[0]["source_id"].endswith("/0")


def test_lexical_candidates_are_exact_and_stable_across_ties_and_spaces():
    with workspace() as (client, _db, ctx, ws):
        service = client.app.state.container.knowledge_service

        def upload(name, lines):
            space = client.post(SPACES, json={"name": name}).raise_for_status().json()["space_id"]
            result = client.post(
                f"{SPACES}/{space}/uploads", data={"workspace_id": ws},
                files={"file": ("sample.txt", "\n".join(lines).encode())},
            ).raise_for_status().json()
            return space, result["file_id"]

        upload("other", ["target"] * 100)
        space, file_id = upload("visible", ["target"] * 90 + ["target extra", "other"])
        actual = service.index.nearest(ctx, space, vector(terms("target")))
        expected = sorted(str(i) for i in range(90))[:60]
        assert [row["source_id"].split("/")[-1] for row in actual] == expected
        assert all(row["file_id"] == file_id and row["text"] == "target" for row in actual)
        assert service.index.nearest(ctx, space, vector(terms("target"))) == actual
