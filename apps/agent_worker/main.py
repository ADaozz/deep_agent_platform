"""Dedicated Temporal activity host for scoped Agent turns (with optional isolated Workflow Worker)."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Thread
from typing import Any

import structlog
from temporalio import activity
from temporalio.client import Client
from temporalio.exceptions import ApplicationError
from temporalio.worker import Worker

from apps.api.composition import build_container
from apps.api.settings import PlatformSettings
from apps.workflow_worker.main import run_workflow_worker_on_client
from packages.platform_core.adapters.temporal_dispatch import AgentTurn, GroupTurn
from packages.platform_core.application.worker_reconciler import reconcile_all_active_tenants
from packages.runtime_adapter.skills_mount import cleanup_stale_snapshots

logger = structlog.get_logger(__name__)


async def serve(settings: PlatformSettings, model_factory: Any = None) -> None:
    container = build_container(settings, model_factory=model_factory, allow_stdio_mcp=True)
    service = container.agent_run_service

    @activity.defn(name="quarantine_agent_turn")
    async def quarantine(ref: dict[str, str]) -> None:
        ctx = await asyncio.to_thread(container.identity_service.worker_context, ref["principal"], ref["tenant"])
        await asyncio.to_thread(container.runs.quarantine, ctx, ref["run"], ref["revision"])

    @activity.defn(name="execute_agent_turn")
    async def execute(ref: dict[str, str]) -> None:
        stop = Event()

        def context():
            return container.identity_service.worker_context(ref["principal"], ref["tenant"])

        @contextmanager
        def monitor(runner):
            lost = Event()

            def poll():
                ticks = 0
                try:
                    while not stop.wait(0.5):
                        ticks += 1
                        if ticks % 20 == 0:
                            context()
                            if not runner.lease.heartbeat():
                                raise RuntimeError("Lease expired")
                        service.deliver_controls(ctx, runner)
                except Exception:  # noqa: BLE001 - fail closed without exporting provider errors
                    lost.set()
                    runner.request_cancel()

            thread = Thread(target=poll)
            thread.start()
            try:
                yield
                if lost.is_set() or stop.is_set():
                    raise RuntimeError("Worker ownership lost")
            finally:
                stop.set()
                thread.join()

        try:
            ctx = await asyncio.to_thread(context)
            task = asyncio.create_task(asyncio.to_thread(service.execute_turn, ctx, ref, monitor))
            while not task.done():
                activity.heartbeat()
                await asyncio.wait([task], timeout=4)
            await task
        except Exception as exc:
            logger.exception("worker.execute_agent_turn_failed", run_id=ref.get("run"), error=type(exc).__name__)
            raise ApplicationError("Agent turn unavailable", non_retryable=True) from None
        finally:
            stop.set()

    @activity.defn(name="execute_group_task")
    async def execute_group_task(ref: dict[str, str]) -> None:
        try:
            ctx = await asyncio.to_thread(container.identity_service.worker_context, ref["principal"], ref["tenant"])
            fencing = int(ref["fencing_token"]) if ref.get("fencing_token") else None
            task = asyncio.create_task(
                asyncio.to_thread(
                    container.group_service.execute_queued_task,
                    ctx,
                    ref["group_id"],
                    ref["task_id"],
                    fencing_token=fencing,
                )
            )
            while not task.done():
                activity.heartbeat()
                await asyncio.wait([task], timeout=5)
            await task
        except Exception as exc:
            logger.exception("worker.execute_group_task_failed", task_id=ref.get("task_id"), error=type(exc).__name__)
            raise ApplicationError("Group task unavailable", non_retryable=True) from None

    @activity.defn(name="fail_group_task")
    async def fail_group_task(ref: dict[str, str]) -> None:
        ctx = await asyncio.to_thread(container.identity_service.worker_context, ref["principal"], ref["tenant"])
        await asyncio.to_thread(
            container.group_service.fail_queued_task,
            ctx,
            ref["group_id"],
            ref["task_id"],
            str(ref.get("error_message") or "执行失败"),
        )

    runtime_dir = Path(settings.runtime_data_dir).resolve()
    cleanup_stale_snapshots(runtime_dir, max_age_seconds=3600.0)

    def _list_active_tenant_principals() -> dict[str, list[str]]:
        from sqlalchemy import text

        pids: list[str] = []
        offset = 0
        page_size = 500
        while True:
            with container.db.unscoped_transaction() as conn:
                batch = list(
                    conn.execute(
                        text(
                            "SELECT principal_id FROM identity.users WHERE is_active = true "
                            "ORDER BY principal_id LIMIT :lim OFFSET :off"
                        ),
                        {"lim": page_size, "off": offset},
                    )
                    .scalars()
                    .all()
                )
            if not batch:
                break
            pids.extend(str(p) for p in batch)
            if len(batch) < page_size:
                break
            offset += page_size

        mapping: dict[str, list[str]] = {}
        for pid in pids:
            try:
                with container.db.principal_transaction(pid) as conn:
                    tids = list(
                        conn.execute(
                            text("SELECT tenant_id FROM identity.memberships WHERE principal_id = :pid"),
                            {"pid": pid},
                        )
                        .scalars()
                        .all()
                    )
            except Exception as exc:  # noqa: BLE001
                logger.debug("worker.membership_lookup_skipped", principal=pid, error=type(exc).__name__)
                continue
            for tid in tids:
                bucket = mapping.setdefault(str(tid), [])
                if pid not in bucket:
                    bucket.append(pid)
        return mapping

    async def _periodic_agent_cleanup(stop_event: asyncio.Event) -> None:
        ticks = 0
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=15.0)
            except TimeoutError:
                ticks += 1
                if ticks % 4 == 0:
                    try:
                        report = await asyncio.to_thread(
                            reconcile_all_active_tenants,
                            container,
                            list_tenant_principals=_list_active_tenant_principals,
                        )
                        if report.redispatched or report.quarantined or report.group_tasks_reconciled:
                            logger.info(
                                "worker.reconciled",
                                redispatched=report.redispatched,
                                quarantined=report.quarantined,
                                group_tasks_reconciled=report.group_tasks_reconciled,
                            )
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("worker.reconcile_failed", error=str(exc))
                if ticks % 40 == 0:
                    await asyncio.to_thread(cleanup_stale_snapshots, runtime_dir, max_age_seconds=3600.0)

    stop_cleanup = asyncio.Event()
    cleanup_task = asyncio.create_task(_periodic_agent_cleanup(stop_cleanup))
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
                logger.warning("worker.temporal_connect_retry", attempt=attempt, backoff=backoff, error=str(exc))
                await asyncio.sleep(backoff)
                backoff = min(10.0, backoff * 2.0)
        assert client is not None
        agent_worker = Worker(
            client,
            task_queue=settings.agent_queue,
            workflows=[AgentTurn, GroupTurn],
            activities=[
                execute,
                quarantine,
                execute_group_task,
                fail_group_task,
            ],
            max_concurrent_activities=max(2, int(settings.agent_worker_concurrency or 12)),
        )
        runners = [agent_worker.run()]
        if settings.run_embedded_workflow_worker:
            runners.append(
                run_workflow_worker_on_client(client, container, settings, stop_event=stop_cleanup)
            )
        await asyncio.gather(*runners)
    finally:
        stop_cleanup.set()
        cleanup_task.cancel()
        await asyncio.gather(cleanup_task, return_exceptions=True)
        cleanup_stale_snapshots(runtime_dir, max_age_seconds=300.0)
        container.close()


if __name__ == "__main__":
    asyncio.run(serve(PlatformSettings()))
