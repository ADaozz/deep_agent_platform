"""Unit & integration-style tests for AttentionService, projection serialization & real Postgres AttentionInbox."""

from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from apps.api.settings import PlatformSettings
from packages.platform_core.adapters.postgres.attention import PostgresAttentionInbox
from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.application.attention_service import (
    AttentionService,
    serialize_activity_overview,
    serialize_blocking_item,
)
from packages.platform_core.domain.attention import (
    ActivityOverview,
    BlockingAttentionItem,
    GroupActivitySummary,
)
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole


class _SpyBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, str | None, str]] = []

    def publish_event(self, tenant_id: str, run_id: str, event_json: str) -> None:
        pass

    def subscribe_run(self, tenant_id: str, run_id: str, *, poll_timeout: float = 1.0):
        raise NotImplementedError

    def publish_attention_event(self, tenant_id: str, event_json: str, *, principal_id: str | None = None) -> None:
        self.events.append((tenant_id, principal_id, event_json))

    def subscribe_attention(self, tenant_id: str, principal_id: str, *, poll_timeout: float = 15.0):
        raise NotImplementedError


class _StubRepo:
    def __init__(self, items: list[BlockingAttentionItem]) -> None:
        self._items = items
        self.record_flags: list[bool] = []

    def pending(self, ctx: TenantContext):
        return []

    def dismiss_failure(self, ctx: TenantContext, run_id: str) -> bool:
        return False

    def sync_and_list_open(self, ctx: TenantContext, *, record_events: bool = True):
        self.record_flags.append(record_events)
        events = [{"event_type": "attention.created", "item": item} for item in self._items] if record_events else []
        return list(self._items), events

    def count_open(self, ctx: TenantContext) -> int:
        return len(self._items)

    def dismiss_item(self, ctx: TenantContext, item_id_or_key: str) -> bool:
        return item_id_or_key.startswith("run:")

    def transfer_assignee(self, ctx: TenantContext, item_id: str, new_assignee_id: str) -> BlockingAttentionItem:
        it = self._items[0]
        return BlockingAttentionItem(**{**it.__dict__, "assignee_id": new_assignee_id, "version": it.version + 1})

    def activity_overview(self, ctx: TenantContext, *, window_hours: int = 24) -> ActivityOverview:
        return ActivityOverview(
            window_hours=window_hours,
            active_group_count=1,
            session_run_count=3,
            workflow_run_count=2,
            new_deliverable_count=1,
            groups=(
                GroupActivitySummary(
                    group_id="grp_1",
                    group_name="研发协同群",
                    org_id=ctx.tenant_id,
                    org_name="研发组织",
                    session_run_count=3,
                    workflow_run_count=2,
                ),
            ),
            generated_at=datetime.now(UTC),
        )


def _blocking_input() -> BlockingAttentionItem:
    now = datetime.now(UTC)
    return BlockingAttentionItem(
        id="att_1",
        tenant_id="ten_1",
        dedup_key="run:r1:wait:i1",
        type="secure_input",
        reason_code="secure_input_required",
        title="配置凭证",
        description="请输入密钥以继续",
        severity="high",
        status="open",
        version=1,
        created_at=now,
        updated_at=now,
        assignee_id="usr_alice",
        eligible_principal_ids=("usr_alice",),
        session_id="conv_1",
        branch_id="br_1",
        run_id="r1",
    )


def test_list_items_does_not_publish_sse_feedback_while_mutations_do():
    item = _blocking_input()
    repo = _StubRepo([item])
    bus = _SpyBus()
    svc = AttentionService(repo=repo, event_bus=bus)
    ctx = TenantContext(tenant_id="ten_1", principal_id="usr_alice", role=TenantRole.MEMBER)

    listed = svc.list_items(ctx)
    assert len(listed) == 1
    assert repo.record_flags == [False]
    assert bus.events == []

    svc.notify_blocking_change(ctx)
    assert len(bus.events) == 1
    assert "attention.created" in bus.events[0][2]

    svc.notify_activity_changed(ctx)
    assert len(bus.events) == 2
    assert bus.events[1][1] is None
    assert "activity.invalidated" in bus.events[1][2]


@pytest.mark.parametrize(
    ("scope", "broadcast", "audience"),
    [
        ("assignee", False, {"usr_alice", "usr_bob", "usr_carmen"}),
        ("group", False, {None}),
        ("workflow_reviewers", False, {None}),
        ("assignee", True, {None}),
    ],
)
def test_batch_reconciles_once_per_recipient_without_sending_item_data(scope, broadcast, audience):
    ctx = TenantContext(tenant_id="ten_1", principal_id="usr_alice", role=TenantRole.MEMBER)
    item = _blocking_input()
    changes = [
        replace(item, id="private_a", assignee_id="usr_bob", eligible_principal_ids=("usr_bob", "usr_carmen")),
        replace(item, id="private_b", assignee_id="usr_bob", eligible_principal_ids=()),
        replace(item, id="own", assignee_id=None, eligible_principal_ids=(), visibility_scope=scope),
    ]
    bus = _SpyBus()
    svc = AttentionService(repo=_StubRepo(changes), event_bus=bus)
    svc.notify_blocking_change(ctx, broadcast_tenant=broadcast)
    assert len(bus.events) == len(audience)
    assert {recipient for _, recipient, _ in bus.events} == audience
    for tenant, _, message in bus.events:
        assert tenant == ctx.tenant_id
        data = json.loads(message)
        assert data["event_type"] == "attention.reconcile"
        assert set(data) == {"event_type", "tenant_id", "timestamp"}


def test_sse_reconciles_batch_in_order_and_stops_after_revocation():
    import asyncio
    from types import SimpleNamespace

    from apps.api.routers.attention import stream_attention_events

    ctx = TenantContext(tenant_id="ten_1", principal_id="usr_alice", role=TenantRole.MEMBER)
    stable = _blocking_input()
    gone = replace(stable, id="old")
    changed = replace(stable, version=2)
    new = replace(stable, id="new")
    snapshots = iter([[stable, gone], [changed, new], [changed, replace(new, version=2)], [new]])

    def lookup(user, tenant):
        assert (user, tenant) == (ctx.principal_id, ctx.tenant_id)
        if revoked:
            raise AuthorizationError("membership ended")
        return ctx

    revoked = False

    async def notices(*args, **kwargs):
        nonlocal revoked
        yield "[]"  # A malformed hint cannot terminate the stream or supply any row.
        yield '{"event_type":"attention.transferred"}'
        yield None
        yield None
        revoked = True
        yield '{"event_type":"attention.reconcile"}'

    container = SimpleNamespace(
        identity_service=SimpleNamespace(worker_context=lookup),
        attention_service=SimpleNamespace(list_items=lambda current: next(snapshots)),
        event_bus=SimpleNamespace(subscribe_attention=notices),
    )

    async def collect():
        response = stream_attention_events(ctx, container)
        return [chunk async for chunk in response.body_iterator]

    initial, batch, transfer, ping, pong, refreshed = asyncio.run(collect())
    assert ping == pong == ": keepalive\n\n"
    assert initial.startswith("event: attention.snapshot\n")
    assert transfer.startswith("event: attention.transferred\n")
    assert refreshed.startswith("event: attention.snapshot\n")
    lines = [json.loads(line[6:]) for line in batch.splitlines() if line.startswith("data: ")]
    assert [e["event_type"] for e in lines] == ["attention.resolved", "attention.updated", "attention.created"]
    assert lines[0]["item_id"] == "old"
    assert [e["item"]["id"] for e in lines[1:]] == [stable.id, new.id]


def test_serialization_preserves_legacy_keys_and_structured_metadata():
    now = datetime.now(UTC)
    wf_item = BlockingAttentionItem(
        id="att_wf",
        tenant_id="ten_1",
        dedup_key="wfr:wfr_1:node:rev:1",
        type="human_approval",
        reason_code="workflow_human_approval",
        title="季度审批流",
        description="节点「总监审核」等待人工确认",
        severity="high",
        status="open",
        version=2,
        created_at=now - timedelta(minutes=5),
        updated_at=now,
        org_id="ten_1",
        org_name="研发组织",
        workflow_id="wf_1",
        workflow_name="季度审批流",
        workflow_run_id="wfr_1",
        node_id="rev",
        node_title="总监审核",
        metadata={"legacy_item_id": "wfr:wfr_1", "legacy_subject": "季度审批流"},
    )
    dto = serialize_blocking_item(wf_item, viewer_principal_id="usr_alice")
    assert dto["item_id"] == "wfr:wfr_1"
    assert dto["kind"] == "approval"
    assert dto["type"] == "human_approval"
    assert dto["node_id"] == "rev"
    assert dto["dismissible"] is False

    ov = serialize_activity_overview(
        ActivityOverview(
            window_hours=24,
            active_group_count=1,
            session_run_count=2,
            workflow_run_count=1,
            new_deliverable_count=0,
            groups=(
                GroupActivitySummary(
                    group_id="grp_1",
                    group_name="发布群",
                    org_id="ten_1",
                    org_name="研发组织",
                ),
            ),
            generated_at=now,
        )
    )
    assert ov["active_group_count"] == 1
    assert ov["groups"][0]["group_name"] == "发布群"


@contextmanager
def _pg_sandbox():
    settings = PlatformSettings()
    admin = create_engine(settings.pg_checkpoint_url, isolation_level="AUTOCOMMIT")
    db = PostgresDatabase(settings.pg_app_url)
    tid = f"ten_att_{uuid4().hex[:12]}"
    wid = f"ws_att_{uuid4().hex[:12]}"
    alice = f"usr_a_{uuid4().hex[:10]}"
    bob = f"usr_b_{uuid4().hex[:10]}"
    cid = f"conv_{uuid4().hex[:12]}"
    bid = f"br_{uuid4().hex[:12]}"
    rid = f"run_{uuid4().hex[:12]}"
    with admin.connect() as conn:
        conn.execute(
            text(
                "INSERT INTO identity.users (principal_id, oidc_subject, email, display_name) "
                "VALUES (:a, :a, :ae, 'Alice'), (:b, :b, :be, 'Bob')"
            ),
            {"a": alice, "ae": f"{alice}@example.com", "b": bob, "be": f"{bob}@example.com"},
        )
        conn.execute(text("INSERT INTO identity.tenants (tenant_id, slug, name) VALUES (:tid, :tid, '测试组织')"), {"tid": tid})
        conn.execute(
            text("INSERT INTO identity.memberships (tenant_id, principal_id, role) VALUES (:tid, :a, 'org_owner'), (:tid, :b, 'member')"),
            {"tid": tid, "a": alice, "b": bob},
        )
        conn.execute(
            text("INSERT INTO identity.workspaces (workspace_id, tenant_id, name, kind, owner_principal_id) VALUES (:wid, :tid, 'Team', 'team', :a)"),
            {"wid": wid, "tid": tid, "a": alice},
        )
    try:
        ctx_a = TenantContext(tenant_id=tid, principal_id=alice, role=TenantRole.ORG_OWNER)
        ctx_b = TenantContext(tenant_id=tid, principal_id=bob, role=TenantRole.MEMBER)
        yield db, ctx_a, ctx_b, wid, cid, bid, rid
    finally:
        with admin.connect() as conn:
            conn.execute(text("DELETE FROM identity.tenants WHERE tenant_id = :tid"), {"tid": tid})
            conn.execute(text("DELETE FROM identity.users WHERE principal_id IN (:a, :b)"), {"a": alice, "b": bob})
        db.dispose()
        admin.dispose()


def test_postgres_attention_dedup_lifecycle_rls_transfer_and_activity():
    with _pg_sandbox() as (db, ctx_a, ctx_b, wid, cid, bid, rid):
        repo = PostgresAttentionInbox(db)
        rt = f"th_{uuid4().hex[:8]}"
        with db.tenant_transaction(ctx_a) as conn:
            conn.execute(
                text(
                    "INSERT INTO conversation.conversations (conversation_id, tenant_id, workspace_id, owner_principal_id, title, default_branch_id) "
                    "VALUES (:cid, :tid, :wid, :pid, '预算审批对话', :bid)"
                ),
                {"cid": cid, "tid": ctx_a.tenant_id, "wid": wid, "pid": ctx_a.principal_id, "bid": bid},
            )
            conn.execute(
                text(
                    "INSERT INTO conversation.branches (branch_id, conversation_id, tenant_id, name, is_default, runtime_thread_id) "
                    "VALUES (:bid, :cid, :tid, '主干', true, :rt)"
                ),
                {"bid": bid, "cid": cid, "tid": ctx_a.tenant_id, "rt": rt},
            )
            conn.execute(
                text(
                    "INSERT INTO runtime.runs (run_id, tenant_id, principal_id, conversation_id, branch_id, runtime_thread_id, status, prompt_text, pending_interaction) "
                    "VALUES (:rid, :tid, :pid, :cid, :bid, :rt, 'WAITING_INPUT', '请审核', CAST(:pi AS jsonb))"
                ),
                {
                    "rid": rid,
                    "tid": ctx_a.tenant_id,
                    "pid": ctx_a.principal_id,
                    "cid": cid,
                    "bid": bid,
                    "rt": rt,
                    "pi": '{"interaction_id": "int_1", "prompt": {"title": "请输入审批口令", "fields": [{"id": "secret_k", "type": "secret"}]}}',
                },
            )

        # 1. Sync twice -> idempotent count == 1, no duplicates, classified as secure_input
        items_1, ev_1 = repo.sync_and_list_open(ctx_a, record_events=True)
        items_2, ev_2 = repo.sync_and_list_open(ctx_a, record_events=True)
        assert len(items_1) == 1
        assert len(items_2) == 1
        assert items_1[0].id == items_2[0].id
        assert items_1[0].type == "secure_input"
        assert len(ev_1) == 1 and ev_1[0]["event_type"] == "attention.created"
        assert ev_2 == []

        # 2. Cross-user RLS: Bob sees 0 items for Alice's private run
        bob_items, _ = repo.sync_and_list_open(ctx_b, record_events=False)
        assert bob_items == []

        # 3. Unresolved HITL cannot be dismissed, and private sessions cannot be transferred
        with pytest.raises(AuthorizationError):
            repo.dismiss_item(ctx_a, items_1[0].id)
        with pytest.raises(AuthorizationError):
            repo.transfer_assignee(ctx_a, items_1[0].id, ctx_b.principal_id)

        # 4. Shared tenant workflow approval CAN be transferred to Bob and resolved upon completion
        wf_id = f"wf_{uuid4().hex[:12]}"
        wfr_id = f"wfr_{uuid4().hex[:12]}"
        wnr_id = f"wnr_{uuid4().hex[:12]}"
        wf_dsl = '{"schema_version":"1.0","name":"发布审批流","nodes":[{"id":"rev","type":"human_review","title":"发布审核"}],"edges":[]}'
        with db.tenant_transaction(ctx_a) as conn:
            conn.execute(
                text(
                    "INSERT INTO workflow.workflows (workflow_id, tenant_id, workspace_id, owner_principal_id, visibility, name, draft_dsl) "
                    "VALUES (:wf, :tid, :wid, :pid, 'tenant', '发布审批流', CAST(:dsl AS jsonb))"
                ),
                {"wf": wf_id, "tid": ctx_a.tenant_id, "wid": wid, "pid": ctx_a.principal_id, "dsl": wf_dsl},
            )
            conn.execute(
                text(
                    "INSERT INTO workflow.runs (workflow_run_id, tenant_id, workflow_id, workspace_id, principal_id, trigger_type, status, dsl_snapshot) "
                    "VALUES (:wfr, :tid, :wf, :wid, :pid, 'manual', 'WAITING_APPROVAL', CAST(:dsl AS jsonb))"
                ),
                {"wfr": wfr_id, "tid": ctx_a.tenant_id, "wf": wf_id, "wid": wid, "pid": ctx_a.principal_id, "dsl": wf_dsl},
            )
            conn.execute(
                text(
                    "INSERT INTO workflow.node_runs (node_run_id, tenant_id, workflow_run_id, node_id, node_type, attempt, status) "
                    "VALUES (:wnr, :tid, :wfr, 'rev', 'human_review', 1, 'WAITING_APPROVAL')"
                ),
                {"wnr": wnr_id, "tid": ctx_a.tenant_id, "wfr": wfr_id},
            )

        wf_items, _ = repo.sync_and_list_open(ctx_a, record_events=True)
        wf_att = next(it for it in wf_items if it.workflow_run_id == wfr_id)
        transferred = repo.transfer_assignee(ctx_a, wf_att.id, ctx_b.principal_id)
        assert transferred.assignee_id == ctx_b.principal_id
        assert repo.count_open(ctx_b) == 1

        # 5. Completing both the private run and workflow run resolves all items cleanly
        with db.tenant_transaction(ctx_a) as conn:
            conn.execute(
                text("UPDATE runtime.runs SET status = 'COMPLETED', completed_at = now() WHERE run_id = :rid"),
                {"rid": rid},
            )
            conn.execute(
                text("UPDATE workflow.runs SET status = 'COMPLETED', completed_at = now() WHERE workflow_run_id = :wfr"),
                {"wfr": wfr_id},
            )
        after_items, after_ev = repo.sync_and_list_open(ctx_a, record_events=True)
        assert after_items == []
        assert len(after_ev) == 2 and all(e["event_type"] == "attention.resolved" for e in after_ev)

        # 6. Activity overview SQL aggregation executes cleanly with real standalone session
        ov = repo.activity_overview(ctx_a, window_hours=24)
        assert ov.session_run_count >= 1
        assert len(ov.recent_items) >= 1
