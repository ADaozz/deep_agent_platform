"""Replay beyond one page, interrupt boundaries and scoped group summaries."""
import json
from uuid import uuid4

import pytest
from sqlalchemy import text

from tests.integration.test_workspace_lists import create_group, measured_get, workspace

pytestmark = pytest.mark.integration


def seed_run(db, ctx, conversation_id, size):
    rid = "run_" + uuid4().hex
    with db.tenant_transaction(ctx) as conn:
        conn.execute(text("""
            INSERT INTO runtime.runs (run_id, tenant_id, principal_id, conversation_id, branch_id, runtime_thread_id, status)
            SELECT :rid, tenant_id, :pid, conversation_id, branch_id, runtime_thread_id, 'COMPLETED'
            FROM conversation.branches WHERE conversation_id=:cid AND is_default
        """), {"rid": rid, "pid": ctx.principal_id, "cid": conversation_id})
        conn.execute(text("""
            INSERT INTO runtime.run_events (event_id, sequence, run_id, tenant_id, conversation_id, branch_id, event_type, payload)
            SELECT run_id || '-' || n, n, run_id, tenant_id, conversation_id, branch_id,
                   CASE WHEN n=:size THEN 'RunCompleted' WHEN n=:size-1 THEN 'ActivitySummaryUpdated'
                        WHEN n=5 THEN 'HumanInputRequired' ELSE 'MessageDelta' END,
                   CASE WHEN n=:size THEN jsonb_build_object('status','COMPLETED','usage',jsonb_build_object('total_tokens',42))
                        WHEN n=:size-1 THEN jsonb_build_object('summary','已处理文档','phase','reading','active',false)
                        ELSE jsonb_build_object('text','chunk ' || n) END
            FROM runtime.runs CROSS JOIN generate_series(1,:size) n WHERE run_id=:rid
        """), {"rid": rid, "size": size})
    return rid


def test_finished_run_replays_all_pages_from_later_cursor_and_trace_includes_tail():
    with workspace() as (client, db, ctx, ws):
        conv = client.post("/api/v1/conversations", json={"workspace_id": ws}).raise_for_status().json()
        rid = seed_run(db, ctx, conv["conversation_id"], 1011)
        url = f"/api/v1/runs/{rid}"
        result = client.get(url + "/events?after_sequence=1", headers={"Last-Event-ID": "3"}).raise_for_status()
        events = [json.loads(line[6:]) for line in result.text.splitlines() if line.startswith("data: ")]
        assert [evt["sequence"] for evt in events] == list(range(4, 1012))
        assert events[-1]["event_type"] == "RunCompleted"
        assert all(evt["tenant_id"] == ctx.tenant_id and evt["run_id"] == rid for evt in events)
        empty = client.get(url + "/events?after_sequence=1011", headers={"Last-Event-ID": "1"}).raise_for_status()
        assert "data:" not in empty.text
        trace = client.get(url + "/trace").raise_for_status().json()
        assert [item["summary"] for item in trace["items"]] == ["已处理文档"]
        assert trace["usage"] == {"total_tokens": 42}


def test_activity_list_batches_events_and_excludes_unrelated_conversation():
    with workspace() as (client, db, ctx, ws):
        gid = create_group(client, db, ctx, 0)
        group, = client.get("/api/v1/groups").raise_for_status().json()
        other = client.post("/api/v1/conversations", json={"workspace_id": ws}).raise_for_status().json()
        url = f"groups/{gid}/tasks"

        def add(cid):
            rid = seed_run(db, ctx, cid, 505)
            with db.tenant_transaction(ctx) as conn:
                conn.execute(text("""
                    INSERT INTO collab.group_tasks (task_id,tenant_id,group_id,initiator_principal_id,status,run_id)
                    VALUES (:rid,:tid,:gid,:pid,'COMPLETED',:rid)
                """), {"rid": rid, "tid": ctx.tenant_id, "gid": gid, "pid": ctx.principal_id})
            return rid

        first = add(group["conversation_id"])
        _, single = measured_get(client, db, url)
        for _ in range(4):
            add(group["conversation_id"])
        foreign = add(other["conversation_id"])
        result, multiple = measured_get(client, db, url)
        rows = {item["run_id"]: item for item in result.json()}
        assert rows[first]["has_trace"] and rows[first]["latest_summary"] == "已处理文档"
        assert not rows[foreign]["has_trace"] and rows[foreign]["latest_summary"] is None
        assert multiple <= single + 1
        detail = client.get(f"/api/v1/{url}/{first}/trace").raise_for_status().json()
        assert [item["summary"] for item in detail["steps"]] == ["已处理文档"]


def test_replayed_file_references_only_use_currently_authorized_evidence():
    with workspace() as (client, db, ctx, ws):
        space = client.post("/api/v1/knowledge/spaces", json={"name": "资料"}).raise_for_status().json()["space_id"]
        scope = f"/api/v1/knowledge/spaces/{space}"
        fid = client.post(
            scope + "/uploads", data={"workspace_id": ws}, files={"file": ("notes.txt", b"now visible")}
        ).raise_for_status().json()["file_id"]
        hit, = client.app.state.container.knowledge_service.index.passages(ctx, space, exact="visible")
        conv = client.post("/api/v1/conversations", json={"workspace_id": ws}).raise_for_status().json()
        rid = seed_run(db, ctx, conv["conversation_id"], 3)
        ref = {"id": "opaque", "kind": "file", "file_id": fid, "title": "notes.txt",
               "location": hit["location"], "version_id": hit["version_id"], "snippet": "stale preview"}
        event = {"summary": "已找到 1 条相关依据", "search_kind": "file", "search_id": "s",
                 "source_count": 1, "source_refs": [ref], "phase": "searching", "active": False}
        with db.tenant_transaction(ctx) as conn:
            conn.execute(text("""
                UPDATE runtime.runs SET knowledge_sources=CAST(:sources AS jsonb), knowledge_space_id=:space
                WHERE run_id=:rid
            """), {"sources": json.dumps([hit["source_id"]]), "space": space, "rid": rid})
            conn.execute(text("""
                UPDATE runtime.run_events SET payload=CAST(:payload AS jsonb)
                WHERE run_id=:rid AND sequence=2
            """), {"payload": json.dumps(event), "rid": rid})

        def refs():
            path = f"/api/v1/runs/{rid}"
            trace, = client.get(path + "/trace").raise_for_status().json()["items"]
            replay = client.get(path + "/events").raise_for_status()
            message = next(json.loads(line[6:]) for line in replay.text.splitlines() if line.startswith("data: ")
                           and json.loads(line[6:])["sequence"] == 2)
            assert trace["source_refs"] == message["payload"]["source_refs"]
            return trace["source_refs"]

        current, = refs()
        assert current["file_id"] == fid and current["snippet"] == "now visible"
        assert client.delete(scope + "/files/" + fid).status_code == 204
        assert refs() == []


def test_open_group_stream_stops_after_membership_is_revoked():
    import time

    import httpx

    from apps.api.main import create_app
    from tests.integration.live_api import live_api

    with workspace() as (client, db, ctx, _ws):
        group_id = create_group(client, db, ctx, 1)
        container = client.app.state.container
        bus = container.event_bus
        channel = f"group:{group_id}"
        with (
            live_api(create_app(container)) as origin,
            httpx.Client(base_url=origin, timeout=6) as browser,
            browser.stream("GET", f"/api/v1/groups/{group_id}/events", headers=client.headers) as response,
        ):
            response.raise_for_status()
            frames = (line[6:] for line in response.iter_lines() if line.startswith("data: "))
            assert json.loads(next(frames)) == {"ok": True}
            deadline = time.monotonic() + 2
            name = bus._channel(ctx.tenant_id, channel)
            while not bus._client.pubsub_numsub(name)[0][1]:
                assert time.monotonic() < deadline, "listener not ready"
                time.sleep(0.01)
            bus.publish_event(ctx.tenant_id, channel, json.dumps({"type": "message", "group_id": group_id}))
            assert json.loads(next(frames))["group_id"] == group_id
            with db.tenant_transaction(ctx) as conn:
                assert conn.execute(text("""
                    DELETE FROM collab.group_members WHERE group_id=:gid AND principal_id=:pid
                """), {"gid": group_id, "pid": ctx.principal_id}).rowcount == 1
            bus.publish_event(ctx.tenant_id, channel, json.dumps({"type": "after", "group_id": group_id}))
            assert next(frames, None) is None
