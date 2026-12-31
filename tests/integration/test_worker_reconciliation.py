"""PostgreSQL recovery with a live Temporal worker cycle and focused dispatch fault injection."""

import asyncio
import time
from dataclasses import replace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from temporalio.common import WorkflowIDReusePolicy

from packages.contracts.runtime import PlatformRunStatus
from packages.platform_core.adapters import temporal_dispatch
from packages.platform_core.adapters.postgres.leases import PostgresExecutionLeaseProvider
from packages.platform_core.application.worker_reconciler import reconcile_all_active_tenants, reconcile_tenant_runs
from packages.platform_core.domain.conversations import RunCommand, RunCommandType, RunRecord
from tests.integration import test_group_execution
from tests.integration.worker_process import isolated_worker

team = test_group_execution.team
pytestmark = pytest.mark.integration


def test_temporal_delivers_assignment_then_fresh_worker_repairs_missing_callback(team):
    """Use a unique queue, live Worker processes and an expired test credential. No LLM required."""
    c, ctx, gid = team.container, team.ctx, team.group.group_id
    settings = c.settings.model_copy(update={"agent_queue": "group-recovery-" + uuid4().hex})
    installation, connection = test_group_execution._expired_connection(team)
    try:
        c.agent_run_service._dispatch = temporal_dispatch.TemporalDispatch(settings.temporal_target, settings.agent_queue)
        assignment = team.dispatch("waiting", required_connector_id=installation)
        test_group_execution._seal(team)
        rid, cid = assignment["run_id"], assignment["conversation_id"]
        assert c.runs.get_run(ctx, rid).status == PlatformRunStatus.QUEUED

        with isolated_worker(None, settings):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and c.group_service.sessions.position(ctx, cid)["session_status"] != "waiting":
                time.sleep(0.1)
            run = c.runs.get_run(ctx, rid)
            assert run.status == PlatformRunStatus.WAITING_INPUT
            assert run.pending_interaction["installation_id"] == installation
            assert c.group_service.list_messages(ctx, gid)[-1]["blocks"][0]["status"] == "waiting_authorization"

        # Reproduce a process exit between the durable cancel and its completion callback.
        assert c.runs.update_run_state(
            ctx, rid, status=PlatformRunStatus.CANCELLED, expected=run, control_version=1, completed=True,
        )
        assert len(c.group_service.list_messages(ctx, gid)) == 2
        with isolated_worker(None, settings):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and c.groups.get_task(ctx, team.root).payload.get("report_pending"):
                time.sleep(0.1)
            messages = c.group_service.list_messages(ctx, gid)
            assert len(messages) == 3 and "已取消" in messages[-1]["content"]
            assert messages[1]["blocks"][0]["status"] == "cancelled"
            assert c.group_service.sessions.position(ctx, cid)["session_status"] == "cancelled"
            assert [r.run_id for r in c.runs.list_runs_for_branch(ctx, assignment["branch_id"])] == [rid]
            assert not c.group_service.executions.reconcile(ctx)
            assert len(c.group_service.list_messages(ctx, gid)) == 3
    finally:
        c.vault_service.revoke_credential(ctx, connection.credential_id)


def test_worker_only_recovers_own_pending_turns_and_rechecks_lease(team, monkeypatch):
    c, ctx, peer = team.container, team.ctx, team.peer
    branch = c.group_service._turn._branch(ctx, team.group, team.bot, team.root)
    run = c.runs.create_run(ctx, RunRecord(
        run_id="grun_" + team.root, tenant_id=ctx.tenant_id, principal_id=ctx.principal_id,
        conversation_id=team.group.conversation_id, branch_id=branch.branch_id, runtime_thread_id=branch.runtime_thread_id,
        status=PlatformRunStatus.QUEUED,
    ))
    assert c.runs.get_run(peer, run.run_id)  # The group conversation is visible to both members.
    assert c.runs.list_reconciliation_candidates(peer, stale_after_seconds=0) == ([], [])
    assert not c.runs.quarantine(ctx, run.run_id, run.updated_at.isoformat())
    deliveries = []
    client = AsyncMock()
    monkeypatch.setattr(temporal_dispatch._CLIENTS, "get_client", AsyncMock(return_value=client))
    dispatcher = temporal_dispatch.TemporalDispatch("local", "agent")
    asyncio.run(dispatcher.start(c.agent_run_service._ref(run)))
    initial_id = client.start_workflow.call_args.kwargs["id"]

    def dispatch(ref):
        deliveries.append(ref)
        asyncio.run(dispatcher.start(ref))

    worker = replace(c, dispatch=dispatch, dispatch_group=None, workflow_service=None)
    report = reconcile_all_active_tenants(
        worker, stale_after_seconds=0,
        list_tenant_principals=lambda: {ctx.tenant_id: [peer.principal_id, ctx.principal_id, ctx.principal_id]},
    )
    assert report.redispatched == 1
    assert deliveries == [c.agent_run_service._ref(run)]
    replay = client.start_workflow.call_args.kwargs
    assert replay["id"] == initial_id
    assert replay["id_reuse_policy"] == WorkflowIDReusePolicy.ALLOW_DUPLICATE_FAILED_ONLY

    c.runs.update_run_state(ctx, run.run_id, status=PlatformRunStatus.PAUSED, started=True)
    command, _ = c.runs.record_command(ctx, RunCommand(
        command_id="cmd_" + run.run_id, run_id=run.run_id, principal_id=ctx.principal_id, tenant_id=ctx.tenant_id,
        command_type=RunCommandType.CONTINUE, idempotency_key="resume",
    ))
    resume = c.runs.update_run_state(ctx, run.run_id, status=PlatformRunStatus.RECOVERING)
    reconcile_tenant_runs(c.runs, ctx, dispatch=deliveries.append, stale_after_seconds=0)
    assert deliveries == [c.agent_run_service._ref(run), c.agent_run_service._ref(resume, command.command_id)]

    c.runs.update_run_state(ctx, run.run_id, status=PlatformRunStatus.RUNNING, started=True)
    assert c.runs.list_reconciliation_candidates(peer, stale_after_seconds=0) == ([], [])
    _, (candidate,) = c.runs.list_reconciliation_candidates(ctx, stale_after_seconds=0)
    lease = PostgresExecutionLeaseProvider(c.db, ctx).try_acquire(run.runtime_thread_id, owner_id="live")
    assert lease
    assert not c.runs.quarantine(ctx, run.run_id, candidate["turn_revision"].isoformat())
    lease.release()
    assert not c.runs.quarantine(ctx, run.run_id, run.updated_at.isoformat())
    report = reconcile_tenant_runs(c.runs, ctx, dispatch=deliveries.append, stale_after_seconds=0)
    assert report.quarantined == 1 and len(deliveries) == 2
    assert c.runs.get_run(ctx, run.run_id).status == PlatformRunStatus.CLEANUP_PENDING
    assert c.runs.list_reconciliation_candidates(ctx, stale_after_seconds=0) == ([], [])


def test_worker_recovers_single_group_report_even_if_run_scan_fails(team, monkeypatch):
    c, ctx = team.container, team.ctx
    assignment = team.dispatch("recover")
    test_group_execution._seal(team)
    c.runs.update_run_state(ctx, assignment["run_id"], status=PlatformRunStatus.FAILED, completed=True)
    monkeypatch.setattr(c.runs, "list_reconciliation_candidates", Mock(side_effect=OSError("unavailable")))
    worker = replace(c, dispatch=team.deliveries.append, dispatch_group=None, workflow_service=None)
    for _ in range(2):
        reconcile_all_active_tenants(worker, list_tenant_principals=lambda: {ctx.tenant_id: [ctx.principal_id]})
    messages = c.group_service.list_messages(ctx, team.group.group_id)
    assert len(messages) == 3 and "失败" in messages[-1]["content"]
    assert len(team.deliveries) == 1
    conv, _ = c.agent_run_service.get_conversation(ctx, assignment["conversation_id"])
    assert conv.session_status == "failed"
    assert c.group_service.sessions.position(ctx, conv.conversation_id)["session_status"] == "failed"
