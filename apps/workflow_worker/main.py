"""Dedicated Temporal Workflow Worker isolated from long-running Agent turns.

Runs strictly on `settings.workflow_queue` (default: `dap-workflow`) with high concurrency
so deterministic business workflows, timers, resource lease reconciliation, and outbox delivery
are never starved by slow Agent/LLM conversations on `settings.agent_queue`.
"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog
from temporalio import activity
from temporalio.client import Client
from temporalio.worker import Worker

from apps.api.composition import PlatformContainer, build_container
from apps.api.settings import PlatformSettings
from packages.platform_core.adapters.temporal_activity import worker_activity
from packages.platform_core.adapters.temporal_dispatch import WorkflowExecution

logger = structlog.get_logger(__name__)


def build_workflow_activities(container: PlatformContainer) -> list[Any]:
    @worker_activity("plan_workflow_wave")
    async def plan_workflow_wave(ref: dict[str, str]) -> dict[str, Any]:
        ctx = await asyncio.to_thread(container.identity_service.worker_context, ref["principal"], ref["tenant"])
        return await asyncio.to_thread(
            container.workflow_service.plan_next_wave,
            ctx,
            ref["workflow_run_id"],
            fencing_token=int(ref.get("fencing_token", "1")),
            advance_controls=True,
        )

    @worker_activity("execute_workflow_node")
    async def execute_workflow_node(ref: dict[str, str]) -> dict[str, Any]:
        ctx = await asyncio.to_thread(container.identity_service.worker_context, ref["principal"], ref["tenant"])
        task = asyncio.create_task(
            asyncio.to_thread(
                container.workflow_service.execute_single_node,
                ctx,
                ref["workflow_run_id"],
                ref["node_id"],
                fencing_token=int(ref.get("fencing_token", "1")),
            )
        )
        while not task.done():
            activity.heartbeat()
            await asyncio.wait([task], timeout=5)
        return await task

    @worker_activity("fail_workflow_run")
    async def fail_workflow_run(ref: dict[str, str]) -> None:
        ctx = await asyncio.to_thread(container.identity_service.worker_context, ref["principal"], ref["tenant"])
        await asyncio.to_thread(
            container.workflow_service.fail_run,
            ctx,
            ref["workflow_run_id"],
            str(ref.get("error_message") or "Workflow execution failed"),
            fencing_token=int(ref.get("fencing_token", "1")),
        )

    return [plan_workflow_wave, execute_workflow_node, fail_workflow_run]


async def run_workflow_maintenance_loop(
    container: PlatformContainer,
    settings: PlatformSettings,
    stop_event: asyncio.Event,
) -> None:
    """Periodic maintenance for workflow schedules, dispatch intents, timers, stuck nodes, leases, outbox & retention."""
    ticks = 0
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=5.0)
        except TimeoutError:
            ticks += 1
            # Every 5s: due timers, resource lease expirations/reconcile, webhook outbox
            if hasattr(container.workflow_service, "tick_due_timers"):
                try:
                    woken = await asyncio.to_thread(container.workflow_service.tick_due_timers)
                    if woken:
                        logger.info("workflow_worker.timers_woken", count=woken)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("workflow_worker.timer_tick_failed", error_type=type(exc).__name__)

            lease_svc = getattr(container, "resource_lease_service", None)
            if lease_svc is not None:
                try:
                    exp_count = await asyncio.to_thread(lease_svc.sweep_expired_claims)
                    rec_count = await asyncio.to_thread(lease_svc.reconcile_pending_states)
                    if exp_count or rec_count:
                        logger.info(
                            "workflow_worker.resource_leases_ticked",
                            expired=exp_count,
                            reconciled=rec_count,
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("workflow_worker.resource_lease_tick_failed", error_type=type(exc).__name__)

            outbox_svc = getattr(container, "webhook_outbox_service", None)
            if outbox_svc is not None:
                try:
                    delivered = await asyncio.to_thread(outbox_svc.sweep_due_deliveries)
                    if delivered:
                        logger.info("workflow_worker.webhook_outbox_swept", count=delivered)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("workflow_worker.webhook_outbox_failed", error_type=type(exc).__name__)

            # Every 15s: schedules & dispatch intents
            if ticks % 3 == 0:
                try:
                    await asyncio.to_thread(container.workflow_service.tick_due_schedules)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("workflow_worker.schedule_tick_failed", error_type=type(exc).__name__)
                try:
                    wf_disp = await asyncio.to_thread(container.workflow_service.reconcile_dispatch_intents)
                    if wf_disp:
                        logger.info("workflow_worker.dispatch_intents_reconciled", dispatched=wf_disp)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("workflow_worker.dispatch_reconcile_failed", error_type=type(exc).__name__)

            # Every 60s: stuck RUNNING node watchdog
            if ticks % 12 == 0:
                try:
                    stuck = await asyncio.to_thread(
                        container.workflow_service.reconcile_stuck_running_nodes,
                        stale_after_seconds=settings.workflow_stuck_node_timeout_seconds,
                    )
                    if stuck:
                        logger.warning("workflow_worker.stuck_nodes_recovered", count=stuck)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("workflow_worker.stuck_node_reconcile_failed", error_type=type(exc).__name__)

            # Every ~1 hour: domain event retention floor sweep
            if ticks % 720 == 0:
                try:
                    pruned = await asyncio.to_thread(container.workflow_service.sweep_event_retention)
                    if pruned:
                        logger.info("workflow_worker.event_retention_swept", streams=pruned)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("workflow_worker.event_retention_failed", error_type=type(exc).__name__)


async def run_workflow_worker_on_client(
    client: Client,
    container: PlatformContainer,
    settings: PlatformSettings,
    *,
    stop_event: asyncio.Event | None = None,
) -> None:
    local_stop = stop_event or asyncio.Event()
    maint_task = asyncio.create_task(run_workflow_maintenance_loop(container, settings, local_stop))
    try:
        worker = Worker(
            client,
            task_queue=settings.workflow_queue,
            workflows=[WorkflowExecution],
            activities=build_workflow_activities(container),
            max_concurrent_activities=max(8, int(settings.workflow_worker_concurrency or 64)),
        )
        logger.info(
            "workflow_worker.started",
            task_queue=settings.workflow_queue,
            max_concurrent_activities=settings.workflow_worker_concurrency,
        )
        await worker.run()
    finally:
        local_stop.set()
        maint_task.cancel()
        await asyncio.gather(maint_task, return_exceptions=True)


async def serve(settings: PlatformSettings, model_factory: Any = None) -> None:
    container = build_container(settings, model_factory=model_factory, allow_stdio_mcp=True)
    try:
        client: Client | None = None
        backoff = 1.0
        for attempt in range(1, 11):
            try:
                client = await Client.connect(settings.temporal_target)
                break
            except Exception as exc:
                if attempt == 10:
                    raise
                logger.warning("workflow_worker.temporal_connect_retry", attempt=attempt, backoff=backoff, error_type=type(exc).__name__)
                await asyncio.sleep(backoff)
                backoff = min(10.0, backoff * 2.0)
        assert client is not None
        await run_workflow_worker_on_client(client, container, settings)
    finally:
        container.close()


if __name__ == "__main__":
    asyncio.run(serve(PlatformSettings()))
