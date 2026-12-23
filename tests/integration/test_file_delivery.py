"""HTTP delivery, authorization and mutation of library and generated files."""

from types import SimpleNamespace
from urllib.parse import unquote

import pytest

from tests.integration.test_knowledge import login
from tests.integration.test_member_directory import create_project
from tests.integration.test_workspace_lists import workspace

pytestmark = pytest.mark.integration


def test_artifact_headers_encode_unicode_and_reserved_characters(monkeypatch):
    with workspace() as (client, _db, _ctx, _ws):
        service = client.app.state.container.artifact_service
        name = '汇总 #3"页%\r\n附录.txt'
        meta = SimpleNamespace(filename=name, content_type="text/plain")
        monkeypatch.setattr(service, "preview_artifact", lambda *_: (b"preview", meta.content_type, name))
        monkeypatch.setattr(service, "download_artifact", lambda *_: (meta, b"download"))
        for action, mode in [("preview", "inline"), ("download", "attachment")]:
            result = client.get("/api/v1/artifacts/art_1/" + action).raise_for_status()
            assert result.content == action.encode()
            disposition = result.headers["content-disposition"]
            assert disposition.isascii() and not any(c in disposition for c in '\r\n"')
            prefix, encoded = disposition.split("''", 1)
            assert prefix == f"{mode}; filename*=UTF-8"
            assert unquote(encoded) == name


def test_project_attachments_revoke_once_per_real_change(monkeypatch):
    with workspace() as (client, _db, _ctx, ws):
        urls = []
        for project in ["原项目", "另一个项目"]:
            result = client.post("/api/v1/projects", json={"workspace_id": ws, "name": project}).raise_for_status()
            urls.append(f"/api/v1/projects/{result.json()['project_id']}/files")
        result = client.post("/api/v1/files/uploads", data={"workspace_id": ws},
                             files={"file": ("测试.txt", b"hello", "text/plain")}).raise_for_status()
        fid = result.json()["file_id"]
        get = client.get(f"/api/v1/files/{fid}/content").raise_for_status()
        assert get.content == b"hello"
        assert unquote(get.headers["content-disposition"]).endswith("测试.txt")
        assert "object_key" not in result.json()
        events = []
        monkeypatch.setattr(client.app.state.container.memory_service, "propagate_revocation",
                            lambda ctx, **kwargs: events.append(kwargs))
        one, two = [f"{url}/{fid}" for url in urls]
        assert client.put(one).status_code == client.put(one).status_code == 204
        assert client.delete(two).status_code == 204
        assert events == []
        assert client.put(two).status_code == 204
        assert client.put(one).status_code == 204
        assert events == [{"resource_type": "file", "resource_id": fid}] * 2
        events.clear()
        assert [f["file_id"] for f in client.get(urls[0]).json()] == [fid]
        assert client.get(urls[1]).json() == []
        assert client.delete(one).status_code == client.delete(one).status_code == 204
        assert events == [{"resource_type": "file", "resource_id": fid}]
        assert client.put(two).status_code == 204
        assert client.get(urls[0]).json() == []
        assert [f["file_id"] for f in client.get(urls[1]).json()] == [fid]


def test_editor_cannot_move_a_team_file_out_of_another_project_or_read_private_workspace_files():
    with workspace() as (client, _db, owner, ws):
        headers = dict(client.headers)
        team = client.post("/api/v1/workspaces", json={"name": "Team"}).raise_for_status().json()["workspace_id"]
        a, b = [create_project(client, team) for _ in range(2)]
        shared = client.post("/api/v1/files/uploads", data={"workspace_id": team},
                             files={"file": ("shared.txt", b"text")}).raise_for_status().json()["file_id"]
        private = client.post("/api/v1/files/uploads", data={"workspace_id": ws},
                              files={"file": ("private.txt", b"text")}).raise_for_status().json()["file_id"]
        first, second = [f"/api/v1/projects/{project}/files" for project in (a, b)]
        assert client.put(f"{first}/{shared}").status_code == 204
        assert client.put(f"{second}/{private}").status_code == 204
        login(client)
        pid = client.get("/api/v1/me").raise_for_status().json()["principal_id"]
        client.post("/api/v1/tenants/members", headers=headers, json={"principal_id": pid}).raise_for_status()
        client.post(f"/api/v1/projects/{b}/members", headers=headers,
                    json={"principal_id": pid, "role": "editor"}).raise_for_status()
        client.headers["X-Tenant-Id"] = owner.tenant_id
        assert client.get(second).raise_for_status().json() == []
        assert client.delete(f"{second}/{private}").status_code in (204, 404)
        assert client.put(f"{second}/{shared}").status_code in (403, 404)
        assert [f["file_id"] for f in client.get(first, headers=headers).json()] == [shared]
        assert [f["file_id"] for f in client.get(second, headers=headers).json()] == [private]


def test_preview_limits_work_to_first_four_hundred_passages_and_rejects_invalid_spreadsheets(monkeypatch):
    with workspace() as (client, _, _, ws):
        def upload(filename):
            response = client.post("/api/v1/files/uploads", data={"workspace_id": ws},
                                   files={"file": (filename, b"hello")}).raise_for_status()
            return f"/api/v1/files/{response.json()['file_id']}"

        def parse(filename, stream):
            for index in range(400):
                yield str(index), "text"
            raise AssertionError("preview read the entire document")

        monkeypatch.setattr(client.app.state.container.knowledge_service, "parse", parse)
        contents = client.get(upload("long.txt") + "/chunks").raise_for_status().json()["chunks"]
        assert len(contents) == 400
        assert contents[-1] == {"ordinal": 399, "location": "399", "text": "text"}
        assert client.get(upload("broken.xlsx") + "/spreadsheet").status_code == 422


def test_library_listing_excludes_task_artifacts_while_preserving_direct_content_access():
    with workspace() as (client, _db, ctx, ws):
        file_service = client.app.state.container.file_service
        uploaded = client.post(
            "/api/v1/files/uploads",
            data={"workspace_id": ws},
            files={"file": ("notes.txt", b"manual upload")},
        ).raise_for_status().json()
        artifact = file_service.upload_file(
            ctx,
            workspace_id=ws,
            filename="评测结论输出.txt",
            data=b"generated artifact",
            content_type="text/plain",
            source="artifact",
        )

        listed = client.get("/api/v1/files", params={"workspace_id": ws}).raise_for_status().json()
        listed_ids = {row["file_id"] for row in listed}
        assert uploaded["file_id"] in listed_ids
        assert artifact.file_id not in listed_ids

        # Direct preview/download of the artifact file remains intact.
        direct = client.get(f"/api/v1/files/{artifact.file_id}/content").raise_for_status()
        assert direct.content == b"generated artifact"
