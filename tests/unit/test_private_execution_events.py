"""Private group execution has one safe projection for replay, SSE and the inbox."""

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from agent.runtime.contracts import RunEvent, RunResult

from packages.contracts.runtime import PresentationEventType as Kind
from packages.contracts.runtime import RuntimeScope
from packages.platform_core.adapters.postgres.attention import PostgresAttentionInbox
from packages.platform_core.application import run_events
from packages.platform_core.application.attention_service import AttentionService
from packages.platform_core.domain.attention import BlockingAttentionItem
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.runtime_adapter.event_projector import PresentationProjector

CTX = TenantContext("tenant", "owner", TenantRole.MEMBER)
ANSWER = "## 总结\n\n- **通过** [文档](https://example.org/a?x=42)\n\n```py\nprint('done')\n```\n"


def _scope(tmp_path, role):
    return RuntimeScope(
        "tenant", "owner", "workspace", "conversation", "branch", "thread", "run", tmp_path,
        execution_source="chat" if role == "interactive" else "group", execution_role=role,
    )


@pytest.mark.parametrize("role", ["session_executor", "group_coordinator"])
def test_group_projection_has_no_intermediate_text_tool_details_or_metrics(tmp_path, role):
    projector = PresentationProjector(_scope(tmp_path, role))
    for kind in ("thinking", "reasoning", "assistant", "text"):
        projector.on_delta(kind, "private-delta")
    projector.on_event(RunEvent("tool_started", name="write_file", tool_call_id="private-id",
                                arguments={"file_path": "private-name", "content": "private-body"}))
    projector.on_event(RunEvent("tool_completed", name="write_file", result={"stdout": "private-log"}))
    projector.on_event(RunEvent("usage", result={"input_tokens": 42}))
    projector.on_run_result(RunResult(status="completed", output=ANSWER + "Bearer private-credential"))
    assert "private-" not in str(projector.events)
    assert {e.event_type for e in projector.events} <= {Kind.ACTIVITY_SUMMARY_UPDATED, Kind.RUN_COMPLETED}
    output = projector.events[-1].payload["output"]
    assert "usage" not in projector.events[-1].payload
    if role == "session_executor":
        assert output.startswith(ANSWER) and projector.events[0].payload["active"]
    else:
        assert output == ""


def test_interactive_deltas_remain_available(tmp_path):
    projector = PresentationProjector(_scope(tmp_path, "interactive"))
    assert projector.on_delta("reasoning", "thought").event_type is Kind.THINKING_DELTA
    assert projector.on_delta("assistant", "reply").payload["text"] == "reply"


def test_complete_message_redacts_credentials_without_reformatting_markdown():
    answer = ANSWER + "Basic usage\n"
    sensitive = ('<think>private-chain</think> OPENAI_API_KEY=private-key '
                 '{"password": "private-pass"} Authorization: Bearer private-token')
    shown = run_events.private_execution_text(answer + sensitive)
    assert shown.startswith(answer) and "private-" not in shown


def test_private_sink_guards_custom_events_and_preserves_human_input(tmp_path):
    runs, bus = MagicMock(), MagicMock()
    sink = run_events.CoalescingRunEventSink(
        ctx=CTX, run_id="run", conversation_id="conversation", branch_id="branch", runs=runs, event_bus=bus,
    )
    sink.set_execution_role("session_executor")
    sink.emit_custom(Kind.THINKING_DELTA, {"text": "private-reasoning"})
    sink.emit_custom(Kind.ACTIVITY_SUMMARY_UPDATED, {"summary": "private-cmd", "commands": ["private-args"]})
    projector = PresentationProjector(_scope(tmp_path, "session_executor"), sink)
    projector.on_run_result(RunResult(status="waiting_human"))
    sink.flush_terminal({"kind": "human_input", "prompt": {
        "interactionId": "choice", "title": "选择", "question": "继续吗？", "arguments": "private-args",
        "fields": [
            {"id": "answer", "type": "single_select", "options": [{"label": "继续", "value": "yes"}]},
            {"id": "key", "type": "secret", "secret_name": "MY_KEY", "secret_scope": "sandbox",
             "required": True, "value": "private-secret"},
        ],
    }})
    assert "private-" not in str(runs.mock_calls + bus.mock_calls)
    prompt = runs.append_event.call_args.args[1].payload["prompt"]
    assert prompt["interactionId"] == "choice" and prompt["fields"][0]["options"][0]["value"] == "yes"
    assert prompt["fields"][1]["secret_name"] == "MY_KEY" and prompt["fields"][1]["required"]
    auth = {"kind": "connector_auth", "installation_id": "install", "interaction_id": "auth"}
    sink.emit_custom(Kind.HUMAN_INPUT_REQUIRED, {"pending_interaction": {**auth, "token": "private-token"}})
    assert runs.append_event.call_args.args[1].payload["pending_interaction"] == auth


def test_managed_alert_is_only_an_invalidation_for_the_current_assignee():
    repo, bus = MagicMock(), MagicMock()
    now = datetime.now(UTC)
    item = BlockingAttentionItem(
        id="alert", tenant_id="tenant", dedup_key="run:run:failed", type="execution_failed",
        reason_code="failed", title="private-title", description="private-details", severity="high",
        status="open", version=1, created_at=now, updated_at=now, session_id="session", group_id="group",
        assignee_id="owner", eligible_principal_ids=("owner", "peer"),
    )
    repo.sync_and_list_open.return_value = ([item], [{"event_type": "attention.created", "item": item}])
    service = AttentionService(repo=repo, event_bus=bus)
    service.notify_blocking_change(CTX)
    service.notify_blocking_change(TenantContext("tenant", "peer", TenantRole.MEMBER))
    bus.publish_attention_event.assert_called_once()
    assert bus.publish_attention_event.call_args.kwargs["principal_id"] == "owner"
    assert "private-" not in str(bus.mock_calls)


def test_revoked_managed_alert_cannot_be_dismissed_or_replayed():
    from tests.unit.test_attention_center import _pg_sandbox

    with _pg_sandbox() as (db, owner, peer, wid, cid, bid, rid):
        repo = PostgresAttentionInbox(db)
        params = {"tid": owner.tenant_id, "pid": owner.principal_id, "wid": wid, "cid": cid, "bid": bid, "rid": rid,
                      "gid": f"group_{cid}", "transcript": f"shared_{cid}", "peer": peer.principal_id}
        db.execute(owner, """
            INSERT INTO conversation.conversations
                (conversation_id, tenant_id, workspace_id, owner_principal_id, title, default_branch_id)
            VALUES (:transcript, :tid, :wid, :pid, 'Shared', :bid)
        """, **params)
        db.execute(owner, """
            INSERT INTO collab.groups (group_id, tenant_id, workspace_id, conversation_id, default_branch_id, name, created_by)
            VALUES (:gid, :tid, :wid, :transcript, :bid, 'Group', :pid)
        """, **params)
        db.execute(owner, """
            INSERT INTO collab.group_members (group_id, tenant_id, principal_id)
            VALUES (:gid, :tid, :pid), (:gid, :tid, :peer)
        """, **params)
        db.execute(owner, """
            INSERT INTO conversation.conversations
                (conversation_id, tenant_id, workspace_id, owner_principal_id, title, default_branch_id,
                 manager_kind, manager_group_id, execution_policy)
            VALUES (:cid, :tid, :wid, :pid, 'Private', :bid, 'group_agent', :gid,
                    jsonb_build_object('initiator_principal_id', CAST(:pid AS text)))
        """, **params)
        db.execute(owner, """
            INSERT INTO conversation.branches (branch_id, tenant_id, conversation_id, name, is_default, runtime_thread_id)
            VALUES (:bid, :tid, :cid, 'Main', true, :bid)
        """, **params)
        db.execute(owner, """
            INSERT INTO runtime.runs (run_id, tenant_id, principal_id, conversation_id, branch_id,
                                      runtime_thread_id, status, prompt_text)
            VALUES (:rid, :tid, :pid, :cid, :bid, :bid, 'FAILED', 'private')
        """, **params)
        [item], _ = repo.sync_and_list_open(owner)
        assert item.assignee_id == owner.principal_id and item.visibility_scope == "assignee"
        assert repo.sync_and_list_open(peer) == ([], [])
        assert repo.activity_overview(owner).session_run_count == 1
        assert repo.activity_overview(peer).session_run_count == 0
        db.execute(owner, "DELETE FROM collab.group_members WHERE group_id = :gid AND principal_id = :pid", **params)
        assert not repo.dismiss_item(owner, item.id)
        assert not repo.dismiss_item(owner, f"run:{rid}")
        assert repo.sync_and_list_open(owner) == ([], [])
        assert repo.activity_overview(owner).session_run_count == 0
