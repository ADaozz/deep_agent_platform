"""Public list contracts, including query growth under an RLS application connection."""

from contextlib import contextmanager
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text

from apps.api.main import create_app
from tests.integration.test_knowledge import login

pytestmark = pytest.mark.integration


@contextmanager
def workspace():
    with TestClient(create_app()) as client:
        workspace_id = login(client)
        container = client.app.state.container
        ctx = container.identity_service.worker_context(
            client.get("/api/v1/me").json()["principal_id"], client.headers["X-Tenant-Id"]
        )
        yield client, container.db, ctx, workspace_id


def create_group(client, db, ctx, size):
    group = client.post("/api/v1/groups", json={"name": f"Group {uuid4().hex[:8]}"}).raise_for_status().json()
    gid = group["group_id"]
    if size:
        # Message order comes from the parent chain, independent of the wall clock.
        with db.tenant_transaction(ctx) as conn:
            params = dict(group, size=size)
            conn.execute(text("""
                INSERT INTO conversation.message_nodes
                    (node_id, tenant_id, conversation_id, branch_id, parent_node_id, role, content)
                SELECT :group_id || '-' || n, :tenant_id, :conversation_id, :default_branch_id,
                    CASE WHEN n>1 THEN :group_id || '-' || (n-1) END, 'user',
                    '  第 ' || n || E' 条\n\t 消息 ' || repeat('文', 132)
                FROM generate_series(1, :size) AS n
            """), params)
            conn.execute(text("""
                INSERT INTO collab.message_meta (node_id, tenant_id, group_id, sender_kind, sender_id, sender_name, schema_version)
                SELECT node_id, tenant_id, :group_id, 'user', :created_by, '测试成员', 1
                FROM conversation.message_nodes WHERE branch_id = :default_branch_id
            """), params)
            conn.execute(text("""
                UPDATE conversation.branches SET head_node_id = :group_id || '-' || :size
                WHERE branch_id = :default_branch_id
            """), params)
    return gid


def create_workflow(client, db, ctx, workspace_id, history):
    dsl = {
        "name": f"Workflow {uuid4().hex[:8]}",
        "nodes": [{"id": "a", "type": "input"}, {"id": "b", "type": "output"}],
        "edges": [{"source": "a", "target": "b"}],
    }
    wf = client.post("/api/v1/workflows", json={"workspace_id": workspace_id, "dsl": dsl}).raise_for_status().json()
    with db.tenant_transaction(ctx) as conn:
        conn.execute(text("""
            INSERT INTO workflow.runs
                (workflow_run_id,tenant_id,workflow_id,workspace_id,principal_id,trigger_type,status,dsl_snapshot,created_at)
            SELECT w.workflow_id || '-' || n, w.tenant_id, w.workflow_id, w.workspace_id, w.owner_principal_id,
                   'manual', CASE WHEN n=1 THEN 'WAITING_INPUT' ELSE 'COMPLETED' END, w.draft_dsl,
                   NOW() + n * interval '1 second'
            FROM workflow.workflows w CROSS JOIN generate_series(1, :history) n WHERE w.workflow_id=:wid
        """), {"wid": wf["workflow_id"], "history": history})
    return wf["workflow_id"]


def measured_get(client, db, path):
    queries = 0

    def count(*_):
        nonlocal queries
        queries += 1

    event.listen(db.engine, "before_cursor_execute", count)
    try:
        result = client.get("/api/v1/" + path).raise_for_status()
    finally:
        event.remove(db.engine, "before_cursor_execute", count)
    return result, queries


@pytest.mark.parametrize("resource", ["groups", "workflows"])
def test_workspace_list_queries_do_not_grow_per_item(resource):
    with workspace() as (client, db, ctx, ws):
        def add():
            if resource == "groups":
                return create_group(client, db, ctx, 5)
            return create_workflow(client, db, ctx, ws, 2)

        first = add()
        _, single = measured_get(client, db, resource)
        for _ in range(4):
            add()
        result, multiple = measured_get(client, db, resource)
        rows = result.json()
        assert len(rows) == 5
        row = next(r for r in rows if r[resource[:-1] + "_id"] == first)
        if resource == "groups":
            assert row["member_count"] == 1 and row["agent_count"] == 0
            assert row["last_message_preview"] == "第 5 条 消息 " + "文" * 111 + "…"
            assert row["last_message_sender"] == "测试成员"
        else:
            assert row["latest_run_id"] == first + "-2"
            assert row["latest_run_status"] == "COMPLETED"
            assert row["active_run_count"] == row["waiting_human_count"] == 1
        assert multiple <= single + 1


def test_pending_run_is_counted_even_when_older_than_latest_twelve():
    with workspace() as (client, db, ctx, ws):
        wid = create_workflow(client, db, ctx, ws, 15)
        row, = client.get("/api/v1/workflows").raise_for_status().json()
        assert row["latest_run_id"] == wid + "-15"
        assert row["active_run_count"] == row["waiting_human_count"] == 1


def test_group_page_reads_only_visible_replies_and_reactions():
    with workspace() as (client, db, ctx, _):
        gid = create_group(client, db, ctx, 21)
        repo = client.app.state.container.group_service._repo
        last = f"{gid}-21"
        assert set(repo.list_message_meta(ctx, gid, node_ids=[last])) == {last}
        assert not repo.list_message_meta(ctx, gid, node_ids=[])
        for node_id in (last, f"{gid}-1"):
            client.app.state.container.group_service.set_reaction(ctx, gid, node_id=node_id, emoji="👍")
        assert set(repo.list_reactions(ctx, gid, node_ids=[last])) == {last}
        assert not repo.list_reactions(ctx, gid, node_ids=[])
        rows = client.get(f"/api/v1/groups/{gid}/messages?limit=2").raise_for_status().json()
        assert [row["node_id"] for row in rows] == [f"{gid}-20", last]
        assert rows[0]["reactions"] == []
        assert rows[1]["reactions"][0]["emoji"] == "👍"


def test_group_activity_includes_latest_completion_while_older_tasks_are_active():
    with workspace() as (client, db, ctx, _):
        gid = create_group(client, db, ctx, 0)
        with db.tenant_transaction(ctx) as conn:
            changed = conn.execute(text("""
                INSERT INTO collab.group_tasks (task_id,tenant_id,group_id,initiator_principal_id,status,updated_at,payload)
                SELECT :gid || '-' || n,:tid,:gid,:pid,
                       CASE WHEN n=7 THEN 'COMPLETED' WHEN n=1 THEN 'WAITING_APPROVAL' ELSE 'RUNNING' END,
                       now() + n * interval '1 second', jsonb_build_object('kind','coordinator') FROM generate_series(1,7) n
                RETURNING updated_at
            """), {"gid": gid, "tid": ctx.tenant_id, "pid": ctx.principal_id}).scalars().all()
        row, = client.get("/api/v1/groups").raise_for_status().json()
        assert row["last_message_preview"] is None
        assert row["running_agent_count"] == 6 and row["waiting_action_count"] == 1
        assert row["last_activity_at"] == max(changed).isoformat()


def test_sidebar_limit_applies_to_visible_chats_and_group_preview_respects_deletion():
    with workspace() as (client, db, ctx, ws):
        chat = client.post("/api/v1/conversations", json={"workspace_id": ws}).raise_for_status().json()
        group = create_group(client, db, ctx, 3)
        path = "/api/v1/conversations?limit=1"
        for suffix in ("", f"&workspace_id={ws}"):
            row, = client.get(path + suffix).raise_for_status().json()
            assert row["conversation_id"] == chat["conversation_id"]
            assert not row["has_messages"]
        internal, = client.get(path + "&include_internal=true").raise_for_status().json()
        assert internal["conversation_id"] != chat["conversation_id"] and internal["has_messages"]
        with db.tenant_transaction(ctx) as conn:
            conn.execute(text("UPDATE conversation.conversations SET status='deleted' WHERE conversation_id=:cid"),
                         {"cid": internal["conversation_id"]})
        row, = client.get("/api/v1/groups").raise_for_status().json()
        assert row["group_id"] == group
        assert row["last_message_preview"] is None and row["last_message_sender"] is None
        assert client.get("/api/v1/conversations?limit=-1").status_code == 422


def test_repeated_group_reads_recheck_identity_and_restore_plan_mode():
    from dataclasses import replace

    with workspace() as (client, db, ctx, _), workspace() as (other, other_db, other_ctx, _):
        own = create_group(client, db, ctx, 2)
        foreign = create_group(other, other_db, other_ctx, 1)
        repo = client.app.state.container.group_service._repo
        for _ in range(4):
            for user, expected in ((ctx, {own}), (other_ctx, {foreign}), (replace(ctx, principal_id=other_ctx.principal_id), set())):
                assert set(repo.list_activity(user, [own, foreign])) == expected
        with db.unscoped_transaction() as conn:
            assert conn.execute(text("SHOW plan_cache_mode")).scalar_one() == "auto"
            assert conn.execute(text("SELECT count(*) FROM collab.groups")).scalar_one() == 0
        with pytest.raises(ValueError):
            replace(ctx, tenant_id=" ")
        with pytest.raises(ValueError), db.raw_scoped_transaction(tenant_id=ctx.tenant_id, principal_id=" "):
            pytest.fail("whitespace principal must be rejected")


def test_late_summary_cannot_overwrite_a_renamed_conversation():
    from packages.platform_core.adapters.postgres.conversations import PostgresConversationRepository

    with workspace() as (api, db, ctx, ws):
        chat = api.post("/api/v1/conversations", json={"title": "Temporary", "workspace_id": ws}).raise_for_status().json()
        repo = PostgresConversationRepository(db)
        cid = chat["conversation_id"]
        repo.update_conversation_title(ctx, cid, "Manual")
        assert not repo.update_conversation_title(ctx, cid, "Late", expected="Temporary")
        assert repo.get_conversation(ctx, cid).title == "Manual"
        assert repo.update_conversation_title(ctx, cid, "New", expected="Manual")
        assert repo.get_conversation(ctx, cid).title == "New"


def test_low_latency_read_settings_are_local_and_restored_on_rollback():
    with workspace() as (_, db, ctx, _):
        with db.unscoped_transaction() as conn:
            original = conn.scalar(text("SHOW jit"))
        with pytest.raises(RuntimeError), db.tenant_transaction(ctx, reuse_plan=True) as conn:
            assert conn.scalar(text("SHOW jit")) == "off"
            raise RuntimeError("aborted read")
        with db.unscoped_transaction() as conn:
            assert conn.scalar(text("SHOW jit")) == original
            assert conn.scalar(text("SHOW plan_cache_mode")) == "auto"
