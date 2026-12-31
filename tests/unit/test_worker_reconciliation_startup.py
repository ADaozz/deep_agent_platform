import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from apps.agent_worker import main as worker
from packages.platform_core.application.worker_reconciler import ReconciliationReport


async def test_worker_reconciles_on_start_without_waiting_for_periodic_tick(tmp_path, monkeypatch):
    loop = asyncio.get_running_loop()
    reconciled = asyncio.Event()
    container = MagicMock()
    users = container.db.unscoped_transaction.return_value.__enter__.return_value
    users.execute.return_value.scalars.return_value.all.side_effect = [["a", "b"], ["a", "b"]]
    memberships = container.db.principal_transaction.return_value.__enter__.return_value
    memberships.execute.return_value.scalars.return_value.all.side_effect = [["1", "2", "3"], ["3"], ["1"]]
    settings = SimpleNamespace(
        runtime_data_dir=tmp_path, temporal_target="local", agent_queue="agent",
        agent_worker_concurrency=2, run_embedded_workflow_worker=False,
    )
    monkeypatch.setattr(worker, "build_container", lambda *args, **kwargs: container)
    monkeypatch.setattr(worker, "cleanup_stale_snapshots", MagicMock())
    monkeypatch.setattr(worker, "Client", SimpleNamespace(connect=AsyncMock()))

    async def run():
        await asyncio.wait_for(reconciled.wait(), timeout=1)

    def reconcile(actual, *, list_tenant_principals):
        assert actual is container
        list_tenant_principals.limit = 2
        assert list_tenant_principals() == {"1": ["a"], "2": ["a"]}
        assert list_tenant_principals() == {"3": ["a"], "1": ["b"]}
        assert memberships.execute.call_args_list[1].args[1]["after"] == "2"
        loop.call_soon_threadsafe(reconciled.set)
        return ReconciliationReport()

    monkeypatch.setattr(worker, "Worker", lambda *args, **kwargs: SimpleNamespace(run=run))
    monkeypatch.setattr(worker, "reconcile_all_active_tenants", reconcile)
    await worker.serve(settings)
    container.close.assert_called_once()


async def test_activity_failures_keep_provider_payloads_out_of_logs_and_temporal(tmp_path, monkeypatch):
    import pytest
    from structlog.testing import capture_logs
    from temporalio.exceptions import ApplicationError

    from apps.workflow_worker.main import build_workflow_activities
    from packages.platform_core.application.group_service import GroupService

    marker = "credential=private-provider-payload"
    container = MagicMock()
    container.identity_service.worker_context.side_effect = RuntimeError(marker)
    settings = SimpleNamespace(
        runtime_data_dir=tmp_path, temporal_target="local", agent_queue="agent",
        agent_worker_concurrency=2, run_embedded_workflow_worker=False,
    )
    activities = []
    monkeypatch.setattr(worker, "build_container", lambda *args, **kwargs: container)
    monkeypatch.setattr(worker, "cleanup_stale_snapshots", MagicMock())
    monkeypatch.setattr(worker, "Client", SimpleNamespace(connect=AsyncMock()))
    monkeypatch.setattr(worker, "reconcile_all_active_tenants", lambda *a, **kw: ReconciliationReport())

    def host(*args, **kwargs):
        activities.extend(kwargs["activities"])
        return SimpleNamespace(run=AsyncMock())

    monkeypatch.setattr(worker, "Worker", host)
    await worker.serve(settings)
    ref = {"principal": "owner", "tenant": "tenant", "run": "run", "task_id": "task"}
    with capture_logs() as events:
        service = MagicMock()
        service.require_group_member.side_effect = RuntimeError(marker)
        GroupService.fail_queued_task(service, None, "group", "task", marker)
        assert events and marker not in str(events)
        for activity in [*activities, *build_workflow_activities(container)]:
            with pytest.raises(ApplicationError) as error:
                await activity(ref)
            assert marker not in str(error.value)
            assert error.value.__cause__ is None and error.value.__context__ is None
        assert not any(entry.get("exc_info") for entry in events)
        assert marker not in str(events)
