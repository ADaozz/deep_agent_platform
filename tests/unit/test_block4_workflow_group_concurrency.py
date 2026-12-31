"""Block 4 hardening tests: workflow dispatch fencing, human_review auth/fields, skill_refs pinning, group idempotency."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from packages.platform_core.application.group_service import GroupService
from packages.platform_core.application.workflow_service import WorkflowService
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.platform_core.domain.workflow_review import decide
from packages.platform_core.domain.workflows import (
    NodeRunRecord,
    WorkflowDSL,
    WorkflowProgress,
    WorkflowRecord,
    WorkflowRunRecord,
    WorkflowRunStatus,
)


def _ctx(principal: str = "usr_alice", role: TenantRole = TenantRole.MEMBER) -> TenantContext:
    return TenantContext(tenant_id="ten_1", principal_id=principal, role=role)


def _review_dsl() -> WorkflowDSL:
    return WorkflowDSL.model_validate(
        {
            "name": "Review Flow",
            "nodes": [
                {"id": "n_in", "type": "input", "title": "Input"},
                {
                    "id": "n_rev",
                    "type": "human_review",
                    "title": "Approve",
                    "review_prompt": "Check",
                    "review_fields": [{"key": "reason", "label": "审核意见", "required": True}],
                },
                {"id": "n_out", "type": "output", "title": "Output"},
            ],
            "edges": [
                {"source": "n_in", "target": "n_rev"},
                {"source": "n_rev", "target": "n_out"},
            ],
        }
    )


def test_human_review_requires_execute_auth_when_reviewer_lists_empty() -> None:
    """When reviewer_principal_ids and reviewer_roles are empty, caller MUST have workflow execute authority."""
    dsl = _review_dsl()
    spec = next(n for n in dsl.nodes if n.id == "n_rev")
    now = datetime.now(UTC)
    wf = WorkflowRecord(
        workflow_id="wf_1",
        tenant_id="ten_1",
        workspace_id="ws_1",
        project_id="prj_1",
        owner_principal_id="usr_owner",
        visibility="project",
        name="Review Flow",
        description="",
        draft_dsl=dsl.model_dump(mode="json"),
        published_version_id=None,
        latest_version_num=0,
        source_conversation_id=None,
        source_branch_id=None,
        archived=False,
        created_at=now,
        updated_at=now,
    )
    tenancy = MagicMock()
    tenancy.require_project_access.side_effect = AuthorizationError("VIEWER cannot execute workflow")
    svc = WorkflowService(
        repo=MagicMock(),
        tenancy=tenancy,
        audits=MagicMock(),
        agent_run_service=MagicMock(),
        file_service=MagicMock(),
    )

    with pytest.raises(AuthorizationError):
        svc._authorize_human_review_decision_maker(_ctx("usr_viewer"), wf, spec, invoked_by_agent=False)


def test_human_review_validates_required_fields_and_records_reviewer() -> None:
    """decide() rejects missing required review_fields and stamps reviewed_by on output_data."""
    dsl = _review_dsl()
    spec = next(n for n in dsl.nodes if n.id == "n_rev")
    now = datetime.now(UTC)
    run = WorkflowRunRecord(
        workflow_run_id="wfr_1",
        tenant_id="ten_1",
        workflow_id="wf_1",
        version_id=None,
        workspace_id="ws_1",
        principal_id="usr_owner",
        trigger_type="manual",
        schedule_id=None,
        status=WorkflowRunStatus.WAITING_APPROVAL,
        inputs={},
        outputs={},
        dsl_snapshot=dsl.model_dump(mode="json"),
        error_message=None,
        fencing_token=1,
        temporal_workflow_id=None,
        started_at=now,
        completed_at=None,
        created_at=now,
        updated_at=now,
    )
    node_rev = NodeRunRecord(
        node_run_id="wnr_rev",
        tenant_id="ten_1",
        workflow_run_id="wfr_1",
        node_id="n_rev",
        node_type="human_review",
        attempt=1,
        status=WorkflowRunStatus.WAITING_APPROVAL,
        inputs={},
        output_text="",
        output_data={},
        artifact_ids=[],
        agent_run_id=None,
        runtime_thread_id=None,
        pending_interaction={"kind": "human_review"},
        error_message=None,
        side_effect_committed=False,
        started_at=now,
        completed_at=None,
        created_at=now,
        updated_at=now,
    )
    progress = WorkflowProgress(run=run, nodes={"n_rev": node_rev})

    with pytest.raises(ValueError, match="审核意见"):
        decide(progress, dsl, spec, "approve", {}, "", reviewer_principal_id="usr_reviewer")

    decide(progress, dsl, spec, "approve", {"reason": "LGTM"}, "ok", reviewer_principal_id="usr_reviewer")
    assert progress.nodes["n_rev"].status == WorkflowRunStatus.COMPLETED
    assert progress.nodes["n_rev"].output_data["reviewed_by"] == "usr_reviewer"
    assert progress.run.fencing_token == 2


def test_dispatch_fallback_bumps_fencing_token_before_inline_run() -> None:
    """When Temporal dispatch times out, _dispatch_run bumps fencing_token to fence out any late worker."""
    now = datetime.now(UTC)
    run = WorkflowRunRecord(
        workflow_run_id="wfr_1",
        tenant_id="ten_1",
        workflow_id="wf_1",
        version_id=None,
        workspace_id="ws_1",
        principal_id="usr_alice",
        trigger_type="manual",
        schedule_id=None,
        status=WorkflowRunStatus.PENDING,
        inputs={},
        outputs={},
        dsl_snapshot={},
        error_message=None,
        fencing_token=1,
        temporal_workflow_id=None,
        started_at=None,
        completed_at=None,
        created_at=now,
        updated_at=now,
    )
    progress = WorkflowProgress(run=run, nodes={})
    repo = MagicMock()

    @contextmanager
    def fake_edit(ctx, rid):
        yield progress

    repo.edit_run.side_effect = fake_edit

    def fail_dispatch(ref):
        raise TimeoutError("temporal rpc timed out")

    seen_tokens: list[int | None] = []
    svc = WorkflowService(
        repo=repo,
        tenancy=MagicMock(),
        audits=MagicMock(),
        agent_run_service=MagicMock(),
        file_service=MagicMock(),
        dispatch_workflow=fail_dispatch,
    )
    svc.execute_workflow_run = lambda ctx, rid, fencing_token=None: (seen_tokens.append(fencing_token), progress.run)[1]  # type: ignore[method-assign]

    svc._dispatch_run(_ctx(), run, inline=False)
    assert seen_tokens == [2]
    assert progress.run.fencing_token == 2


def test_publish_workflow_pins_skill_refs() -> None:
    """publish_workflow pins skill versions from node.skill_refs (not nonexistent skill_ids)."""
    now = datetime.now(UTC)
    dsl = {
        "name": "Skill Flow",
        "nodes": [
            {"id": "n_in", "type": "input", "title": "Input"},
            {
                "id": "n_llm",
                "type": "llm",
                "title": "Analyze",
                "instruction": "Do work",
                "skill_refs": [{"skill_id": "sk_1", "slug": "sql-audit"}],
            },
            {"id": "n_out", "type": "output", "title": "Output"},
        ],
        "edges": [{"source": "n_in", "target": "n_llm"}, {"source": "n_llm", "target": "n_out"}],
    }
    wf = WorkflowRecord(
        workflow_id="wf_1",
        tenant_id="ten_1",
        workspace_id="ws_1",
        project_id=None,
        owner_principal_id="usr_alice",
        visibility="personal",
        name="Skill Flow",
        description="",
        draft_dsl=dsl,
        published_version_id=None,
        latest_version_num=0,
        source_conversation_id=None,
        source_branch_id=None,
        archived=False,
        created_at=now,
        updated_at=now,
    )
    repo = MagicMock()
    repo.get_workflow.return_value = wf
    captured_versions: list = []
    repo.publish_version.side_effect = lambda ctx, wid, ver: (captured_versions.append(ver), ver)[1]

    skills = MagicMock()
    skills.resolve_active_skill_pins.return_value = {"sql-audit": "sha256:" + ("a" * 64)}
    skills.list_skills.return_value = [
        {"skill_id": "sk_1", "slug": "sql-audit", "scope": "personal", "enabled": True, "active_version": "sha256:" + ("a" * 64)}
    ]

    svc = WorkflowService(
        repo=repo,
        tenancy=MagicMock(),
        audits=MagicMock(),
        agent_run_service=MagicMock(),
        file_service=MagicMock(),
        skill_service=skills,
    )
    ver = svc.publish_workflow(_ctx(), "wf_1")
    assert ver.dsl["metadata"]["pinned_skill_versions"] == {"sql-audit": "sha256:" + ("a" * 64)}


def test_group_post_message_idempotency_key_avoids_duplicate_post() -> None:
    """Re-sending post_message with the same idempotency_key replays without appending or re-triggering agents."""
    now = datetime.now(UTC)
    group = SimpleNamespace(
        group_id="grp_1",
        tenant_id="ten_1",
        project_id=None,
        default_branch_id="br_1",
        default_agent_id=None,
        archived=False,
        max_collab_rounds=3,
        max_concurrency=2,
    )
    member = SimpleNamespace(principal_id="usr_alice", role="owner", display_name="Alice", email="a@x.com")
    repo = MagicMock()
    repo.get_group.return_value = group
    repo.get_member.return_value = member
    existing_meta = SimpleNamespace(
        sender_kind="user",
        sender_id="usr_alice",
        sender_name="Alice",
        reply_to_node_id=None,
        mentions=[],
        created_at=now,
    )
    repo.get_user_post.return_value = (
        SimpleNamespace(node_id="msg_1", role="user", content="hello", branch_id="br_1", attachments=(), created_at=now),
        existing_meta, None,
    )

    svc = GroupService(
        repo=repo,
        tenancy=MagicMock(),
        agent_runs=MagicMock(),
        turn=MagicMock(),
        audits=MagicMock(),
        files=MagicMock(),
    )
    res = svc.post_message(_ctx(), "grp_1", content="hello", idempotency_key="retry-key-1")
    assert res["routing_mode"] == "idempotent_replay"
    repo.append_message.assert_not_called()
