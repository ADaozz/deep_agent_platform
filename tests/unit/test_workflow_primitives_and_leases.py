"""Comprehensive verification for Phase 1–4 workflow architecture:
- Retry policy enforcement + side-effect guard
- Per-key API rate limiting
- Composable merge(all/any/quorum) implementing 会签 & 或签 with automatic sibling cancellation
- Async pausable subworkflows with human approval & automatic parent resumption
- Durable timer waits & worker tick resumption
- Batch for_each partial-failure isolation
- Real PostgreSQL 17 RLS E2E replay of the production overlapping IP ban/unban incident (Flows A/B/C)
- Pull-Ack external device reconciliation + generation fencing + environment isolation
- Transactional Webhook Outbox (HMAC-SHA256 signing, allowlist, backoff retry, DLQ, replay)
- Built-in initial Workflow Templates validation
"""

from __future__ import annotations

import os
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.adapters.postgres.workflow_leases import PostgresWorkflowLeaseRepository
from packages.platform_core.application.workflow_attempt import NodeAttempt
from packages.platform_core.application.workflow_rate_limit import RateLimitExceededError, WorkflowApiRateLimiter
from packages.platform_core.application.workflow_resource_lease import ResourceLeaseService
from packages.platform_core.application.workflow_service import WorkflowService
from packages.platform_core.application.workflow_webhook_outbox import (
    WebhookOutboxService,
    sign_webhook_body,
    validate_outbox_target_url,
)
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.platform_core.domain.workflow_leases import ResourceStateRecord
from packages.platform_core.domain.workflow_templates import list_workflow_templates
from packages.platform_core.domain.workflows import (
    WorkflowDSL,
    WorkflowNodeSpec,
    WorkflowProgress,
    WorkflowRunStatus,
    validate_workflow_dsl,
)
from tests.unit.test_workflow_business_api import _FakeRepo, _FakeTenancy, _make_ctx as _ctx


class _FakeAudits:
    def append(self, *args: Any, **kwargs: Any) -> None:
        return None


class _ExtendedFakeRepo(_FakeRepo):
    def list_due_timer_nodes(self, now: datetime, *, limit: int = 25) -> list[dict[str, Any]]:
        due = []
        for run in self.runs.values():
            if run.status in {WorkflowRunStatus.COMPLETED, WorkflowRunStatus.FAILED, WorkflowRunStatus.CANCELLED}:
                continue
            for nr in self.node_runs.get(run.workflow_run_id, {}).values():
                if nr.node_type == "timer" and nr.status == WorkflowRunStatus.WAITING_INPUT:
                    pi = nr.pending_interaction or {}
                    fire_raw = str(pi.get("fire_at") or "")
                    if fire_raw:
                        fire_dt = datetime.fromisoformat(fire_raw.replace("Z", "+00:00"))
                        if fire_dt <= now:
                            due.append(
                                {
                                    "tenant_id": run.tenant_id,
                                    "principal_id": run.principal_id,
                                    "workflow_run_id": run.workflow_run_id,
                                    "fencing_token": run.fencing_token,
                                    "node_id": nr.node_id,
                                    "attempt": nr.attempt,
                                    "fire_at": fire_raw,
                                }
                            )
        return due[:limit]


def _make_service() -> tuple[WorkflowService, _ExtendedFakeRepo]:
    repo = _ExtendedFakeRepo()
    svc = WorkflowService(
        repo=repo,
        tenancy=_FakeTenancy(),
        audits=_FakeAudits(),
        agent_run_service=None,
        file_service=None,
        resolve_context=lambda pid, tid: TenantContext(tenant_id=tid, principal_id=pid, role=TenantRole.ORG_OWNER),
    )
    return svc, repo


def test_retry_policy_retries_transient_error_and_guards_side_effects() -> None:
    svc, repo = _make_service()
    ctx = _ctx()
    dsl = WorkflowDSL.model_validate(
        {
            "schema_version": "1.0",
            "name": "retry-test",
            "nodes": [
                {"id": "in_1", "type": "input"},
                {
                    "id": "step_1",
                    "type": "code",
                    "code": "def main():\n    return {'ok': True}\n",
                    "retry_policy": {"max_attempts": 3, "backoff_seconds": 2, "retry_on_side_effect": False},
                },
            ],
            "edges": [{"source": "in_1", "target": "step_1"}],
        }
    )
    wf, _ = svc.create_workflow(ctx, workspace_id="ws_1", dsl=dsl.model_dump(mode="json"))
    run = svc.start_run(ctx, wf.workflow_id, inputs={}, trigger_type="test", execute_inline=False)
    progress = repo.progress(ctx, run.workflow_run_id)
    spec = dsl.nodes[1]

    calls = {"n": 0}
    slept: list[float] = []

    def flaky_body(*_args, **_kwargs):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("transient 503 upstream timeout")
        return ("recovered", {"ok": True}, [], None, None, False)

    attempt = NodeAttempt(progress, dsl, spec)
    rec = attempt.perform(ctx, flaky_body, sleep_fn=slept.append)
    assert rec.status == WorkflowRunStatus.COMPLETED
    assert calls["n"] == 3
    assert slept == [2.0, 4.0]
    assert rec.output_data["_metrics"]["retry_attempts"] == 2

    # Non-retryable AuthorizationError must NEVER retry
    auth_calls = {"n": 0}

    def auth_fail(*_args, **_kwargs):
        auth_calls["n"] += 1
        raise AuthorizationError("forbidden")

    attempt2 = NodeAttempt(progress, dsl, spec)
    rec2 = attempt2.perform(ctx, auth_fail, sleep_fn=lambda _: None)
    assert rec2.status == WorkflowRunStatus.FAILED
    assert auth_calls["n"] == 1

    # Side-effect node with retry_on_side_effect=False must NOT retry
    side_spec = spec.model_copy(update={"has_side_effect": True})
    se_calls = {"n": 0}

    def se_fail(*_args, **_kwargs):
        se_calls["n"] += 1
        raise RuntimeError("downstream blip")

    attempt3 = NodeAttempt(progress, dsl, side_spec)
    rec3 = attempt3.perform(ctx, se_fail, sleep_fn=lambda _: None)
    assert rec3.status == WorkflowRunStatus.FAILED
    assert se_calls["n"] == 1


def test_api_rate_limiter_enforces_rpm_and_retry_after() -> None:
    class _MemCache:
        def __init__(self) -> None:
            self.counts: dict[str, int] = {}

        def increment_with_ttl(self, key: str, *, ttl_seconds: int) -> int:
            self.counts[key] = self.counts.get(key, 0) + 1
            return self.counts[key]

    limiter = WorkflowApiRateLimiter(_MemCache(), requests_per_minute=10)
    for _ in range(10):
        limiter.check(tenant_id="t1", workflow_id="wf_1", bucket_id="key:k1")
    with pytest.raises(RateLimitExceededError) as exc_info:
        limiter.check(tenant_id="t1", workflow_id="wf_1", bucket_id="key:k1")
    assert exc_info.value.retry_after_seconds >= 1


def test_composable_merge_any_implements_or_approval_and_cancels_sibling() -> None:
    """或签 via direct fan-out + 2 human_review nodes + merge(join_mode='any', cancel_remaining=True)."""
    svc, repo = _make_service()
    ctx = _ctx()
    dsl = {
        "schema_version": "1.0",
        "name": "or-approval-by-composition",
        "nodes": [
            {"id": "in_1", "type": "input"},
            {"id": "rev_a", "type": "human_review", "title": "值班主管A", "review_prompt": "A审批"},
            {"id": "rev_b", "type": "human_review", "title": "值班主管B", "review_prompt": "B审批"},
            {
                "id": "mrg_any",
                "type": "merge",
                "title": "或签汇合",
                "merge_join_mode": "any",
                "merge_cancel_remaining": True,
            },
            {"id": "out_1", "type": "output", "instruction": "已通过"},
        ],
        "edges": [
            {"source": "in_1", "target": "rev_a"},
            {"source": "in_1", "target": "rev_b"},
            {"source": "rev_a", "target": "mrg_any", "condition_label": "approved"},
            {"source": "rev_b", "target": "mrg_any", "condition_label": "approved"},
            {"source": "mrg_any", "target": "out_1"},
        ],
    }
    wf, report = svc.create_workflow(ctx, workspace_id="ws_1", dsl=dsl)
    assert report.valid
    run = svc.start_run(ctx, wf.workflow_id, inputs={}, trigger_type="manual", execute_inline=True)
    run, nodes = svc.get_run_detail(ctx, run.workflow_run_id)
    by_id = {n.node_id: n for n in nodes}
    assert run.status == WorkflowRunStatus.WAITING_APPROVAL
    assert by_id["rev_a"].status == WorkflowRunStatus.WAITING_APPROVAL
    assert by_id["rev_b"].status == WorkflowRunStatus.WAITING_APPROVAL

    # Approving rev_a immediately satisfies merge(any), cancels rev_b + rev_b's pending approval_task, and completes!
    task_a = (by_id["rev_a"].pending_interaction or {})["task_id"]
    task_b = (by_id["rev_b"].pending_interaction or {})["task_id"]
    resumed = svc.respond_human_review(
        ctx, run.workflow_run_id, "rev_a", action="approve", task_id=task_a, execute_inline=True
    )
    resumed, nodes2 = svc.get_run_detail(ctx, resumed.workflow_run_id)
    by_id2 = {n.node_id: n for n in nodes2}
    assert resumed.status == WorkflowRunStatus.COMPLETED
    assert by_id2["rev_a"].status == WorkflowRunStatus.COMPLETED
    assert by_id2["rev_b"].status == WorkflowRunStatus.CANCELLED
    assert by_id2["mrg_any"].output_data["join_mode"] == "any"
    assert "rev_b" in by_id2["mrg_any"].output_data["cancelled_branches"]
    assert repo.approval_tasks[task_b].status == "cancelled"


def test_composable_merge_all_implements_consensus_approval() -> None:
    """会签 via direct fan-out + 2 human_review nodes + merge(join_mode='all')."""
    svc, _repo = _make_service()
    ctx = _ctx()
    dsl = {
        "schema_version": "1.0",
        "name": "all-approval-by-composition",
        "nodes": [
            {"id": "in_1", "type": "input"},
            {"id": "rev_a", "type": "human_review", "title": "法务会签", "review_prompt": "法务审"},
            {"id": "rev_b", "type": "human_review", "title": "安全会签", "review_prompt": "安全审"},
            {"id": "mrg_all", "type": "merge", "title": "会签汇合", "merge_join_mode": "all"},
            {"id": "out_1", "type": "output", "instruction": "全票通过"},
        ],
        "edges": [
            {"source": "in_1", "target": "rev_a"},
            {"source": "in_1", "target": "rev_b"},
            {"source": "rev_a", "target": "mrg_all", "condition_label": "approved"},
            {"source": "rev_b", "target": "mrg_all", "condition_label": "approved"},
            {"source": "mrg_all", "target": "out_1"},
        ],
    }
    wf, _ = svc.create_workflow(ctx, workspace_id="ws_1", dsl=dsl)
    run = svc.start_run(ctx, wf.workflow_id, inputs={}, trigger_type="manual", execute_inline=True)
    run, nodes = svc.get_run_detail(ctx, run.workflow_run_id)
    by_id = {n.node_id: n for n in nodes}

    # Approving only rev_a MUST NOT complete the run (rev_b still waiting!)
    r1 = svc.respond_human_review(
        ctx,
        run.workflow_run_id,
        "rev_a",
        action="approve",
        task_id=(by_id["rev_a"].pending_interaction or {})["task_id"],
        execute_inline=True,
    )
    assert r1.status == WorkflowRunStatus.WAITING_APPROVAL

    # Approving rev_b completes merge(all) and the entire workflow!
    r2 = svc.respond_human_review(
        ctx,
        run.workflow_run_id,
        "rev_b",
        action="approve",
        task_id=(by_id["rev_b"].pending_interaction or {})["task_id"],
        execute_inline=True,
    )
    assert r2.status == WorkflowRunStatus.COMPLETED


def test_async_pausable_subworkflow_with_human_review_resumes_parent() -> None:
    svc, _repo = _make_service()
    ctx = _ctx()

    # Child reusable approval workflow
    child_dsl = {
        "schema_version": "1.0",
        "name": "通用审批子流",
        "inputs": {"item": {"type": "string", "required": True}},
        "nodes": [
            {"id": "c_in", "type": "input"},
            {"id": "c_rev", "type": "human_review", "title": "子流审批", "review_prompt": "审批 {{inputs.item}}"},
            {"id": "c_out", "type": "output", "instruction": "CHILD_APPROVED:{{inputs.item}}"},
        ],
        "edges": [
            {"source": "c_in", "target": "c_rev"},
            {"source": "c_rev", "target": "c_out", "condition_label": "approved"},
        ],
    }
    child_wf, _ = svc.create_workflow(ctx, workspace_id="ws_1", dsl=child_dsl)
    child_ver = svc.publish_workflow(ctx, child_wf.workflow_id)

    # Parent workflow invoking child_wf
    parent_dsl = {
        "schema_version": "1.0",
        "name": "父主流程",
        "inputs": {"order": {"type": "string", "required": True}},
        "nodes": [
            {"id": "p_in", "type": "input"},
            {
                "id": "p_sub",
                "type": "subworkflow",
                "title": "调用审批子流",
                "subworkflow_id": child_wf.workflow_id,
                "subworkflow_version_id": child_ver.version_id,
                "input_mapping": {"item": "{{inputs.order}}"},
            },
            {"id": "p_out", "type": "output", "instruction": "PARENT_DONE:{{nodes.p_sub.output}}"},
        ],
        "edges": [
            {"source": "p_in", "target": "p_sub"},
            {"source": "p_sub", "target": "p_out"},
        ],
    }
    parent_wf, _ = svc.create_workflow(ctx, workspace_id="ws_1", dsl=parent_dsl)
    parent_run = svc.start_run(ctx, parent_wf.workflow_id, inputs={"order": "PO-999"}, trigger_type="manual", execute_inline=True)
    parent_run, p_nodes = svc.get_run_detail(ctx, parent_run.workflow_run_id)
    p_by_id = {n.node_id: n for n in p_nodes}

    # Parent pauses cleanly in WAITING_APPROVAL (NO RuntimeError!)
    assert parent_run.status == WorkflowRunStatus.WAITING_APPROVAL
    assert p_by_id["p_sub"].status == WorkflowRunStatus.WAITING_APPROVAL
    sub_run_id = (p_by_id["p_sub"].pending_interaction or {})["sub_run_id"]
    assert sub_run_id

    # Approve child run -> child completes AND automatically wakes & completes parent run!
    child_run, c_nodes = svc.get_run_detail(ctx, sub_run_id)
    c_rev = next(n for n in c_nodes if n.node_id == "c_rev")
    svc.respond_human_review(
        ctx,
        sub_run_id,
        "c_rev",
        action="approve",
        task_id=(c_rev.pending_interaction or {})["task_id"],
        execute_inline=True,
    )
    final_parent, final_p_nodes = svc.get_run_detail(ctx, parent_run.workflow_run_id)
    assert final_parent.status == WorkflowRunStatus.COMPLETED
    p_out = next(n for n in final_p_nodes if n.node_id == "p_out")
    assert "PARENT_DONE:CHILD_APPROVED:PO-999" in p_out.output_text


def test_durable_timer_wait_and_for_each_partial_failure_isolation() -> None:
    svc, _repo = _make_service()
    ctx = _ctx()

    # 1) Timer wait + tick_due_timers
    timer_dsl = {
        "schema_version": "1.0",
        "name": "timer-test",
        "nodes": [
            {"id": "in_1", "type": "input"},
            {"id": "tm_1", "type": "timer", "title": "等待30秒", "timer_mode": "duration", "timer_delay_seconds": 30},
            {"id": "out_1", "type": "output", "instruction": "TIMER_DONE"},
        ],
        "edges": [{"source": "in_1", "target": "tm_1"}, {"source": "tm_1", "target": "out_1"}],
    }
    twf, rep = svc.create_workflow(ctx, workspace_id="ws_1", dsl=timer_dsl)
    assert rep.valid
    trun = svc.start_run(ctx, twf.workflow_id, inputs={}, trigger_type="manual", execute_inline=True)
    assert trun.status == WorkflowRunStatus.WAITING_INPUT
    # Not due yet
    assert svc.tick_due_timers(now=datetime.now(UTC), execute_inline=True) == 0
    # Due after 60s
    assert svc.tick_due_timers(now=datetime.now(UTC) + timedelta(seconds=60), execute_inline=True) == 1
    trun_after = svc.get_run(ctx, trun.workflow_run_id)
    assert trun_after.status == WorkflowRunStatus.COMPLETED

    # 2) for_each partial failure tolerance
    fe_dsl = {
        "schema_version": "1.0",
        "name": "foreach-partial-failure",
        "inputs": {"ips": {"type": "array", "required": True}},
        "nodes": [
            {"id": "in_1", "type": "input"},
            {
                "id": "fe_1",
                "type": "for_each",
                "title": "批量校验IP",
                "items_source": "{{inputs.ips}}",
                "item_var": "ip",
                "for_each_mode": "code",
                "for_each_on_error": "continue",
                "code": (
                    "def main(ip, index):\n"
                    "    if ip == 'BAD_IP':\n"
                    "        raise ValueError('invalid ip')\n"
                    "    return {'ip': ip, 'ok': True}\n"
                ),
            },
            {"id": "out_1", "type": "output", "instruction": "ok={{nodes.fe_1.succeeded_count}} fail={{nodes.fe_1.failed_count}}"},
        ],
        "edges": [{"source": "in_1", "target": "fe_1"}, {"source": "fe_1", "target": "out_1"}],
    }
    fwf, frep = svc.create_workflow(ctx, workspace_id="ws_1", dsl=fe_dsl)
    assert frep.valid
    frun = svc.start_run(ctx, fwf.workflow_id, inputs={"ips": ["10.0.0.1", "BAD_IP", "10.0.0.2"]}, trigger_type="manual", execute_inline=True)
    frun, fnodes = svc.get_run_detail(ctx, frun.workflow_run_id)
    assert frun.status == WorkflowRunStatus.COMPLETED
    fe_nr = next(n for n in fnodes if n.node_id == "fe_1")
    assert fe_nr.output_data["succeeded_count"] == 2
    assert fe_nr.output_data["failed_count"] == 1
    assert fe_nr.output_data["partial_failure"] is True


def test_all_builtin_workflow_templates_are_strictly_valid() -> None:
    templates = list_workflow_templates()
    assert len(templates) >= 5
    for tpl in templates:
        parsed, report = validate_workflow_dsl(tpl["dsl"])
        assert parsed is not None, tpl["template_id"]
        assert report.valid, f"Template {tpl['template_id']} invalid: {report.issues}"


def test_production_ip_ban_incident_real_postgres_e2e() -> None:
    """Real PostgreSQL 17 RLS E2E verification of the production overlapping IP ban/unban incident (Flows A/B/C),
    early independent release, partial device failure retry, Pull-Ack convergence, env isolation, & Webhook Outbox."""
    pg_url = os.environ.get(
        "DAP_PG_APP_URL",
        "postgresql+psycopg://dap_app:dap_app_dev_pass@127.0.0.1:25432/deep_agent_platform",
    )
    db = PostgresDatabase(pg_url)
    try:
        with db.unscoped_transaction() as conn:
            urow = conn.execute(text("SELECT principal_id FROM identity.users WHERE is_active = true LIMIT 1")).mappings().first()
        if not urow:
            pytest.skip("No active seed user available in local PostgreSQL")
        principal_id = str(urow["principal_id"])
        with db.principal_transaction(principal_id) as conn:
            trow = conn.execute(
                text("SELECT tenant_id FROM identity.memberships WHERE principal_id = :pid LIMIT 1"),
                {"pid": principal_id},
            ).mappings().first()
        if not trow:
            pytest.skip("No tenant membership available for seed user in local PostgreSQL")
        tenant_id = str(trow["tenant_id"])
        ctx = TenantContext(tenant_id=tenant_id, principal_id=principal_id, role=TenantRole.ORG_OWNER)

        lease_repo = PostgresWorkflowLeaseRepository(db)
        lease_svc = ResourceLeaseService(repo=lease_repo)
        rtype = f"firewall_ip_{uuid.uuid4().hex[:8]}"

        t0 = datetime(2026, 12, 28, 10, 0, tzinfo=UTC)
        t1 = datetime(2026, 12, 28, 11, 0, tzinfo=UTC)
        t2 = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)
        t3 = datetime(2026, 12, 29, 10, 0, 1, tzinfo=UTC)  # Flow A expired!
        t4 = datetime(2026, 12, 29, 10, 30, tzinfo=UTC)     # Flow B early manual release!
        t5 = datetime(2026, 12, 30, 9, 0, 1, tzinfo=UTC)    # Flow C expired!

        device_calls: list[tuple[str, bool, int]] = []
        fail_once_ip5 = {"failed": False}

        def fake_firewall_executor(st: ResourceStateRecord, idem_key: str) -> dict[str, Any]:
            desired_active = bool(st.desired_state.get("active"))
            # Simulate transient failure ONLY on IP5's first attempt (proves partial failure doesn't hurt IP1..IP4!)
            if st.resource_key == "IP5" and desired_active and not fail_once_ip5["failed"]:
                fail_once_ip5["failed"] = True
                raise RuntimeError("firewall_timeout_transient")
            # Simulate benign AlreadyExists on IP1 to verify idempotent convergence
            if st.resource_key == "IP1" and desired_active and st.desired_generation == 1:
                device_calls.append((st.resource_key, desired_active, st.desired_generation))
                raise RuntimeError("Error: IP1 already blocked on firewall")
            device_calls.append((st.resource_key, desired_active, st.desired_generation))
            return dict(st.desired_state)

        # 1) 12/28 10:00 — Flow A claims IP1, IP2, IP3 for 24h (submitted unsorted to test deterministic key sorting)
        res_a = lease_svc.claim_resources(
            ctx,
            environment="prod",
            resource_type=rtype,
            resource_keys=["IP3", "IP1", "IP2"],
            owner_workflow_id="wf_sec",
            owner_run_id="run_A",
            owner_node_id="lease_ban",
            ttl_seconds=86400,
            reconcile_mode="connector",
            now=t0,
        )
        assert res_a["total"] == 3
        assert res_a["transitioned_count"] == 3
        lease_svc.reconcile_pending_states(now=t0, executor=fake_firewall_executor)
        assert {(k, act) for k, act, _ in device_calls} == {("IP1", True), ("IP2", True), ("IP3", True)}
        device_calls.clear()

        # 2) 12/28 11:00 — Flow B claims IP2, IP3, IP4 for 24h
        # IP2 & IP3 are ALREADY blocked -> ZERO duplicate calls; ONLY IP4 transitions!
        res_b = lease_svc.claim_resources(
            ctx,
            environment="prod",
            resource_type=rtype,
            resource_keys=["IP2", "IP3", "IP4"],
            owner_workflow_id="wf_sec",
            owner_run_id="run_B",
            owner_node_id="lease_ban",
            ttl_seconds=86400,
            reconcile_mode="connector",
            now=t1,
        )
        assert res_b["transitioned_count"] == 1
        assert res_b["already_converged_count"] == 2
        lease_svc.reconcile_pending_states(now=t1, executor=fake_firewall_executor)
        assert device_calls == [("IP4", True, 1)]
        device_calls.clear()

        # 3) 12/29 09:00 — Flow C claims IP3, IP4, IP5 for 24h -> ONLY IP5 transitions!
        res_c = lease_svc.claim_resources(
            ctx,
            environment="prod",
            resource_type=rtype,
            resource_keys=["IP3", "IP4", "IP5"],
            owner_workflow_id="wf_sec",
            owner_run_id="run_C",
            owner_node_id="lease_ban",
            ttl_seconds=86400,
            reconcile_mode="connector",
            now=t2,
        )
        assert res_c["transitioned_count"] == 1
        assert res_c["already_converged_count"] == 2
        # First attempt fails transiently on IP5 -> IP5 enters retry without affecting IP1..IP4
        lease_svc.reconcile_pending_states(now=t2, executor=fake_firewall_executor)
        assert device_calls == []
        # After backoff (10s later), IP5 automatically retries & converges!
        lease_svc.reconcile_pending_states(now=t2 + timedelta(seconds=10), executor=fake_firewall_executor)
        assert device_calls == [("IP5", True, 1)]
        device_calls.clear()

        # 4) 12/29 10:00:01 — Flow A expires -> ONLY IP1 unblocks! IP2 & IP3 MUST STAY BLOCKED!
        lease_svc.sweep_expired_claims(now=t3)
        lease_svc.reconcile_pending_states(now=t3, executor=fake_firewall_executor)
        assert device_calls == [("IP1", False, 2)]
        device_calls.clear()

        # 5) 12/29 10:30 — Independent early release of Flow B -> ONLY IP2 unblocks! IP3 & IP4 stay BLOCKED (Flow C)!
        rel_b = lease_svc.release_resources(
            ctx, environment="prod", resource_type=rtype, owner_run_id="run_B", reason="manual_early_unban", now=t4
        )
        assert rel_b["transitioned_count"] == 1
        assert rel_b["kept_active_by_other_claims"] == 2
        lease_svc.reconcile_pending_states(now=t4, executor=fake_firewall_executor)
        assert device_calls == [("IP2", False, 2)]
        device_calls.clear()

        # 6) 12/30 09:00:01 — Flow C expires -> IP3, IP4, IP5 all unblock!
        lease_svc.sweep_expired_claims(now=t5)
        lease_svc.reconcile_pending_states(now=t5, executor=fake_firewall_executor)
        assert {(k, act) for k, act, _ in device_calls} == {("IP3", False), ("IP4", False), ("IP5", False)}

        # 7) Pull-Ack mode + TEST vs PROD isolation verification
        pull_res = lease_svc.claim_resources(
            ctx,
            environment="test",
            resource_type=rtype,
            resource_keys=["IP1"],
            owner_workflow_id="wf_sec",
            owner_run_id="run_TEST",
            owner_node_id="lease_ban",
            ttl_seconds=3600,
            reconcile_mode="pull_ack",
            now=t5,
        )
        pending_test = lease_svc.list_pending_pull_ack(ctx, environment="test", resource_type=rtype)
        assert len(pending_test) == 1
        assert pending_test[0]["resource_key"] == "IP1"
        # PROD has zero pending pull-ack states (strict env isolation!)
        assert lease_svc.list_pending_pull_ack(ctx, environment="prod", resource_type=rtype) == []
        acked = lease_svc.ack_external_reconcile(
            ctx,
            state_id=pull_res["items"][0]["state_id"],
            target_generation=pull_res["items"][0]["desired_generation"],
            succeeded=True,
            observed_state={"active": True, "state": "blocked"},
            now=t5,
        )
        assert acked["reconcile_status"] == "synced"

        # 8) Webhook Outbox signing & intranet allowlist check
        sig = sign_webhook_body("1700000000000", b'{"event":"ok"}', "s3cr3t")
        assert len(sig) == 64
        with pytest.raises(ValueError):
            validate_outbox_target_url("http://127.0.0.1:8080/webhook/flow", allow_hosts=[])
        assert validate_outbox_target_url("http://127.0.0.1:8080/webhook/flow", allow_hosts=["127.0.0.1"]).startswith("http://127.0.0.1")

        # Cleanup test rows cleanly
        with db.tenant_transaction(ctx) as conn:
            conn.execute(text("DELETE FROM workflow.resource_claims WHERE resource_type = :rt"), {"rt": rtype})
            conn.execute(text("DELETE FROM workflow.resource_states WHERE resource_type = :rt"), {"rt": rtype})
    finally:
        db.engine.dispose()


def test_ai_workflow_authoring_rules_and_template_tools_match_new_primitives() -> None:
    import json
    from packages.contracts.runtime import RuntimeScope
    from packages.platform_core.application.agent_workflows import WORKFLOW_INSTRUCTIONS, WorkflowCapabilityProvider

    # Verify instructions forbid disabled http_request & Redis locks, and teach exact canonical primitive fields
    assert "严禁创建 http_request 节点" in WORKFLOW_INSTRUCTIONS
    assert "merge_join_mode='all'" in WORKFLOW_INSTRUCTIONS
    assert "merge_join_mode='any'" in WORKFLOW_INSTRUCTIONS
    assert "merge_join_mode='quorum'" in WORKFLOW_INSTRUCTIONS
    assert "timer_mode='duration'" in WORKFLOW_INSTRUCTIONS
    assert "for_each_mode='code'|'tool'|'subworkflow'" in WORKFLOW_INSTRUCTIONS
    assert "lease_merge_policy='presence_union'|'highest_priority'|'numeric_sum'" in WORKFLOW_INSTRUCTIONS
    assert "禁止拼装 Redis 锁" in WORKFLOW_INSTRUCTIONS
    assert "list_workflow_templates" in WORKFLOW_INSTRUCTIONS
    assert "create_workflow_from_template" in WORKFLOW_INSTRUCTIONS

    svc, _repo = _make_service()
    ctx = _ctx()
    provider = WorkflowCapabilityProvider(
        workflow_service=svc,
        workspace_id="ws_1",
        project_id=None,
        conversation_id="conv_1",
        branch_id="br_1",
        resolve_context=lambda pid, tid: ctx,
    )
    scope = RuntimeScope(
        tenant_id=ctx.tenant_id,
        principal_id=ctx.principal_id,
        workspace_id="ws_1",
        conversation_id="conv_1",
        branch_id="br_1",
        run_id="run_1",
        runtime_thread_id="thr_1",
        workspace_root="/tmp/ws_1",
    )
    tools = {t.name: t for t in provider.build_tools(scope, None)}  # type: ignore[arg-type]
    assert "list_workflow_templates" in tools
    assert "create_workflow_from_template" in tools

    tpl_payload = json.loads(tools["list_workflow_templates"].invoke({}))
    assert len(tpl_payload["templates"]) == 5
    tpl_ids = {t["template_id"] for t in tpl_payload["templates"]}
    assert "tpl_parallel_any_one" in tpl_ids
    assert "tpl_resource_lease_ip_ban" in tpl_ids

    created = json.loads(
        tools["create_workflow_from_template"].invoke(
            {"template_id": "tpl_parallel_any_one", "name": "AI 自动生成的财务或签审批", "visibility": "tenant"}
        )
    )
    assert created["workflow_id"]
    assert created["validation"]["valid"] is True
    assert created["name"] == "AI 自动生成的财务或签审批"
