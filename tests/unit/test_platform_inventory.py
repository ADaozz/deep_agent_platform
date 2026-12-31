from scripts.platform_inventory import OUTPUT, render


def test_inventory_identifies_real_service_members_and_exposes_call_constraints():
    report = render()
    assert "workflow_service.get_run_detail" in report
    assert "workflow_service.workflow_run_id" not in report
    assert "workflow_service.isoformat" not in report
    assert "agent_run_service.conversation_id" not in report
    assert "group_service.blocks.resolve" in report
    assert "workflow_service.invoke_published_version" in report
    assert "workflow_id expected_updated_at operations" in report
    assert "compare_and_swap" in report and "parent_run_version_inputs" in report


def test_platform_operations_match_sources():
    report = render()
    assert OUTPUT.read_text(encoding="utf-8") == report, "Run python -m scripts.platform_inventory"
    rows = {
        line.split("`")[1]: line.split("|")[5].strip()
        for line in report.splitlines()
        if line.startswith("| `") and "/api/" in line
    }
    assert "update_current_project" == rows["PATCH /api/v1/projects/{project_id}"]
    assert "diagnose_workflow_run" in rows["GET /api/v1/workflow-runs/{workflow_run_id}"]
    assert rows["DELETE /api/v1/workflows/{workflow_id}"] == "—"
    assert "永久删除工作流需本人确认" in report
    for path in ("auth/login", "credentials", "groups/{group_id}/messages", "runs/{run_id}/human-input"):
        assert "—" == rows[f"POST /api/v1/{path}"]
