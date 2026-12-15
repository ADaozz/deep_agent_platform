"""Concurrent resource grants must never restore authority lost between read and write."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import event

from packages.platform_core.adapters.postgres.resource_links import PostgresResourceLinkRepository
from tests.integration.test_member_directory import create_project
from tests.integration.test_workspace_lists import create_workflow, workspace

pytestmark = pytest.mark.integration


def grant(client, db, ctx, ws):
    return {
        "resource_type": "workflow", "resource_id": create_workflow(client, db, ctx, ws, 0),
        "target_project_id": create_project(client, ws), "granted_actions": ["read", "use"],
    }


def test_simultaneous_creation_uses_one_active_link():
    with workspace() as (client, db, ctx, ws):
        params = grant(client, db, ctx, ws)
        both = Barrier(2)

        def pause(_conn, _cursor, statement, *_):
            if "INSERT INTO governance.resource_links" in statement:
                both.wait(timeout=10)

        event.listen(db.engine, "before_cursor_execute", pause)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: client.post("/api/v1/resource-links", json=params), range(2)))
        finally:
            event.remove(db.engine, "before_cursor_execute", pause)
        assert {r.status_code for r in results} == {201}
        assert len({r.json()["link_id"] for r in results}) == 1


def test_a_stale_narrowing_cannot_reinstate_a_removed_grant(monkeypatch):
    with workspace() as (client, db, ctx, ws):
        url = "/api/v1/resource-links"
        created = client.post(url, json=grant(client, db, ctx, ws)).raise_for_status().json()
        path = f"{url}/{created['link_id']}"
        update = PostgresResourceLinkRepository.update_link

        def interleaved(repo, ctx, link_id, **kwargs):
            monkeypatch.setattr(PostgresResourceLinkRepository, "update_link", update)
            removed = client.patch(path, json={"granted_actions": []}).raise_for_status().json()
            assert removed["granted_actions"] == []
            return update(repo, ctx, link_id, **kwargs)

        monkeypatch.setattr(PostgresResourceLinkRepository, "update_link", interleaved)
        assert client.patch(path, json={"granted_actions": ["read"]}).status_code == 409
        assert client.get(url).raise_for_status().json()[0]["granted_actions"] == []
