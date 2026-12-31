import pytest

from packages.platform_core.domain.workflow_templates import get_workflow_template
from packages.platform_core.domain.workflow_wire import version_ref_slug
from packages.platform_core.domain.workflows import WorkflowRunStatus
from tests.unit.test_workflow_business_api import _make_ctx
from tests.unit.test_workflow_primitives_and_leases import _make_service


@pytest.mark.parametrize("reject_at", [None, 1, 2, 3])
def test_sequential_approval_stops_at_first_rejection(reject_at: int | None) -> None:
    template = get_workflow_template("tpl_sequential_approval")
    assert template is not None
    assert "amount" not in template["dsl"]["inputs"]
    service, _ = _make_service()
    ctx = _make_ctx()
    workflow, report = service.create_workflow(ctx, workspace_id="ws_1", dsl=template["dsl"])
    assert report.valid, report.issues
    version = service.publish_workflow(ctx, workflow.workflow_id)
    _, run, nodes = service.invoke_published_version(
        ctx, workflow.workflow_id, version_ref_slug(version.version_num, version.dsl_hash),
        raw_inputs={"title": "项目立项", "reason": "新增服务"},
    )

    for level in range(1, (reject_at or 3) + 1):
        assert run.status == WorkflowRunStatus.WAITING_APPROVAL
        envelope, _, _ = service.build_api_run_envelope(version, run, nodes)
        task, = envelope["next_tasks"]
        assert task["node_id"] == f"rev_{level}"
        assert task["assignee_policy"]["type"] == "submitter_manager"
        assert task["assignee_policy"]["level"] == level
        service.respond_human_review(
            ctx, run.workflow_run_id, task["node_id"], approved=level != reject_at,
            comment="资料不足" if level == reject_at else "同意", execute_inline=True,
            channel="external_api", external_actor_ref=f"manager-{level}",
        )
        run, nodes = service.get_run_detail(ctx, run.workflow_run_id)

    assert run.status == WorkflowRunStatus.COMPLETED
    assert run.outputs["output_node_id"] == ("out_rej" if reject_at else "out_ok")
    assert run.outputs["response"]["approved"] is (reject_at is None)
    if reject_at:
        assert run.outputs["response"]["rejected_reason"] == "资料不足"
