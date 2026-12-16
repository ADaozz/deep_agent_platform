"""The attention endpoint must only show actionable, currently accessible items."""

from uuid import uuid4

import pytest
from sqlalchemy import text

from packages.platform_core.adapters.postgres.attention import PostgresAttentionInbox
from tests.integration.test_event_replay import seed_run
from tests.integration.test_workspace_lists import workspace

pytestmark = pytest.mark.integration


def conversation_run(client, db, ctx, ws):
    conv = client.post("/api/v1/conversations", json={"workspace_id": ws}).raise_for_status().json()
    return conv["conversation_id"], seed_run(db, ctx, conv["conversation_id"], 5)


def test_dismiss_validates_actual_run_and_does_not_hide_future_failures():
    with workspace() as (client, db, ctx, ws):
        cid, rid = conversation_run(client, db, ctx, ws)
        path = f"/api/v1/attention/run:{rid}/dismiss"
        db.execute(ctx, "UPDATE runtime.runs SET status = 'WAITING_INPUT' WHERE run_id = :rid", rid=rid)
        assert client.post(path).status_code == 404
        assert client.post("/api/v1/attention/run:absent/dismiss").status_code == 404
        assert client.get("/api/v1/attention").json()[0]["kind"] == "human_input"
        db.execute(ctx, "UPDATE runtime.runs SET status = 'FAILED', error_message = 'hidden' WHERE run_id = :rid", rid=rid)
        item, = client.get("/api/v1/attention").json()
        assert item["conversation_id"] == cid and "hidden" not in str(item)
        for _ in range(2):
            assert client.post(path).status_code == 204
            assert client.get("/api/v1/attention").json() == []


def test_deleted_conversation_has_no_attention_entry_even_if_a_failed_run_remains():
    with workspace() as (client, db, ctx, ws):
        cid, rid = conversation_run(client, db, ctx, ws)
        db.execute(ctx, "UPDATE runtime.runs SET status = 'FAILED' WHERE run_id = :rid", rid=rid)
        assert client.get("/api/v1/attention").json()[0]["run_id"] == rid
        db.execute(ctx, "UPDATE conversation.conversations SET status='deleted' WHERE conversation_id=:cid", cid=cid)
        assert client.get("/api/v1/attention").json() == []


def test_expired_connection_uses_the_persisted_connector_capability_key():
    with workspace() as (client, db, ctx, ws):
        _, rid = conversation_run(client, db, ctx, ws)
        params = {"tid": ctx.tenant_id, "pid": ctx.principal_id, "rid": rid, "key": uuid4().hex}
        with db.tenant_transaction(ctx) as conn:
            conn.execute(text("""
                INSERT INTO capability.connector_definitions
                    (definition_id, tenant_id, owner_principal_id, scope, slug, display_name, transport)
                VALUES (:key, :tid, :pid, 'personal', 'orders_api', '订单', 'streamable_http')
            """), params)
            conn.execute(text("""
                INSERT INTO capability.connector_installations
                    (installation_id, tenant_id, definition_id, owner_principal_id, scope)
                VALUES (:key, :tid, :key, :pid, 'personal')
            """), params)
            conn.execute(text("""
                INSERT INTO capability.connector_connections
                    (connection_id, tenant_id, installation_id, principal_id, status)
                VALUES (:key, :tid, :key, :pid, 'expired')
            """), params)
            conn.execute(text("""
                UPDATE runtime.runs SET status = 'FAILED',
                    connector_calls = jsonb_build_object('connector.' || :key, 1)
                WHERE run_id = :rid
            """), params)
        items = client.get("/api/v1/attention").raise_for_status().json()
        assert [item["installation_id"] for item in items if item["kind"] == "connector_auth"] == [params["key"]]
        db.execute(ctx, """
            UPDATE runtime.runs SET connector_calls = '{}', error_message = 'ordersXapi failed'
            WHERE run_id = :rid
        """, rid=rid)
        assert all(item["kind"] != "connector_auth" for item in client.get("/api/v1/attention").json())


def test_empty_sync_does_not_resolve_a_notification_just_recorded_by_another_request(monkeypatch):
    with workspace() as (client, db, ctx, ws):
        _, rid = conversation_run(client, db, ctx, ws)
        first = PostgresAttentionInbox(db)
        second = PostgresAttentionInbox(db)
        collect = first._collect_candidates

        def interrupted(conn, viewer):
            candidates = collect(conn, viewer)
            assert not candidates
            db.execute(ctx, "UPDATE runtime.runs SET status = 'WAITING_INPUT' WHERE run_id = :rid", rid=rid)
            opened, events = second.sync_and_list_open(ctx)
            assert [item.run_id for item in opened] == [rid]
            assert [event["event_type"] for event in events] == ["attention.created"]
            return candidates

        monkeypatch.setattr(first, "_collect_candidates", interrupted)
        _, events = first.sync_and_list_open(ctx)
        assert events == []
        items, events = second.sync_and_list_open(ctx)
        assert [item.run_id for item in items] == [rid]
        assert events == []
        db.execute(ctx, "UPDATE runtime.runs SET status = 'COMPLETED' WHERE run_id = :rid", rid=rid)
        items, events = second.sync_and_list_open(ctx)
        assert not items
        assert [event["event_type"] for event in events] == ["attention.resolved"]


def test_only_nonempty_attention_details_prepare_immediately_and_restore_the_driver(monkeypatch):
    from contextlib import ExitStack
    from dataclasses import replace

    from sqlalchemy import event

    from apps.api.settings import PlatformSettings
    from packages.platform_core.adapters.postgres.attention import _CANDIDATE_RUNS
    from packages.platform_core.adapters.postgres.db import PostgresDatabase

    with workspace() as (client, app_db, ctx, ws), ExitStack() as stack:
        if app_db.engine.dialect.driver != "psycopg":
            pytest.skip("Immediate preparation only applies to psycopg")
        _, rid = conversation_run(client, app_db, ctx, ws)
        # Use a fresh physical connection to observe the first and second executions.
        db = PostgresDatabase(PlatformSettings().pg_app_url)
        stack.callback(db.dispose)
        repo = PostgresAttentionInbox(db)

        with db.tenant_transaction(ctx, reuse_plan=True) as conn:
            driver = conn.connection.driver_connection
            assert driver.prepare_threshold == 1
            assert not repo._collect_candidates(conn, ctx)
            conn.execute(text("UPDATE runtime.runs SET status='FAILED' WHERE run_id=:rid"), {"rid": rid})

            calls = text("SELECT generic_plans FROM pg_prepared_statements WHERE strpos(statement, :prefix) > 0")
            prefix = {"prefix": _CANDIDATE_RUNS.strip()[:100]}
            assert conn.scalar(calls, prefix) is None
            item, = repo._collect_candidates(conn, ctx)
            assert item["run_id"] == rid and driver.prepare_threshold == 1
            assert conn.scalar(calls, prefix) == 1

        other = replace(ctx, tenant_id=f"other_{uuid4().hex}")
        with db.tenant_transaction(other, reuse_plan=True) as conn:
            assert conn.connection.driver_connection is driver
            assert not conn.execute(text(_CANDIDATE_RUNS), {
                "tid": ctx.tenant_id, "pid": ctx.principal_id,
            }).all()
            assert conn.scalar(calls, prefix) == 2

        with db.tenant_transaction(ctx, reuse_plan=True) as conn:
            def interrupt(conn, cursor, statement, parameters, context, many):
                if _CANDIDATE_RUNS.strip()[:100] in statement:
                    assert driver.prepare_threshold == 0
                    raise RuntimeError("stopped")

            event.listen(conn, "before_cursor_execute", interrupt)
            try:
                with pytest.raises(RuntimeError, match="stopped"):
                    repo._collect_candidates(conn, ctx)
                assert driver.prepare_threshold == 1
            finally:
                event.remove(conn, "before_cursor_execute", interrupt)
            with monkeypatch.context() as patch:
                patch.setattr(driver, "prepare_threshold", None)
                assert repo._collect_candidates(conn, ctx)
                assert driver.prepare_threshold is None
