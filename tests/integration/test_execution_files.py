"""Versioned executor files remain private to a currently authorized initiator."""

from dataclasses import replace

import pytest

from packages.contracts.runtime import PlatformRunStatus
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.tenancy import ProjectRole
from tests.integration import test_group_execution

team = test_group_execution.team
pytestmark = pytest.mark.integration


def _assert_hidden(container, ctx, art, version):
    assert not container.artifact_service.list_artifacts(ctx, conversation_id=art.conversation_id)
    with pytest.raises((AuthorizationError, ResourceNotFoundError)):
        container.artifact_service.preview_artifact(ctx, art.artifact_id)
    with pytest.raises((AuthorizationError, ResourceNotFoundError)):
        container.file_service.download_file(ctx, version.file_id)


def test_member_deliverables_follow_session_access_without_granting_team_upload(team, tmp_path):
    c, owner, member = team.container, team.ctx, team.peer
    groups, tenancy, files = c.group_service, c.tenancy_service, c.file_service
    artifacts = c.artifact_service
    workspace_id = team.group.workspace_id
    with pytest.raises(AuthorizationError):
        files.upload_file(member, workspace_id=workspace_id, filename="普通上传.md", data=b"ordinary")

    project = tenancy.create_project(owner, workspace_id=workspace_id, name="交付")
    membership = {"project_id": project.project_id, "target_principal_id": member.principal_id}
    tenancy.add_project_member(owner, role=ProjectRole.EDITOR, **membership)
    project_group = groups.create_group(
        owner, name="项目报告", project_id=project.project_id, member_principal_ids=[member.principal_id],
    )
    bot = groups.add_agent(owner, project_group.group_id, name="统筹", role_description="派发", is_default=True)
    role = groups.add_agent(owner, project_group.group_id, name="执行", role_description="生成文件")
    for assignment in (
        replace(team, ctx=member, peer=owner),
        replace(team, ctx=member, peer=owner, group=project_group, bot=bot.agent_id, executor=role.agent_id),
    ):
        group = assignment.group
        assert test_group_execution._next_turn(assignment, "生成报告")
        work = assignment.dispatch("report", "生成报告", expected_output="file")
        run = c.runs.update_run_state(member, work["run_id"], status=PlatformRunStatus.RUNNING)
        conv, branches = c.agent_run_service.get_conversation(member, run.conversation_id)
        root = tmp_path / run.run_id
        scope, _, guard = c.agent_run_service.executor_tools(member, run, conv, branches[0], root, ())
        guard("write_file")
        data = f"本周报告 {group.name}".encode()
        files.workspace.write(root, [("files/报告.md", data)])
        (art, version), = artifacts.capture_workspace_deliverables(
            member, scope=scope, require_active=guard,
            baseline_hashes={}, current_hashes=files.workspace.snapshot(root),
        )
        assert artifacts.list_artifacts(member, conversation_id=conv.conversation_id) == [art]
        assert artifacts.preview_artifact(member, art.artifact_id)[0] == data
        assert files.download_file(member, version.file_id)[1] == data
        assert not files.list_files(member, workspace_id=workspace_id)
        assert team.client.get(f"/api/v1/files/{version.file_id}/preview").status_code == 404
        assert team.client.get(f"/api/v1/artifacts/{art.artifact_id}/preview").status_code == 404

        groups.executions.remember(member, run.run_id, {
            "type": "file", "id": version.file_id, "verified": True, "status": "ready", "action": "created",
        })
        test_group_execution._seal(assignment)
        test_group_execution._finish(assignment, work, PlatformRunStatus.COMPLETED)
        block, = groups.list_messages(member, group.group_id)[-1]["blocks"]
        assert block["type"] == "file" and block["resource"]["id"] == version.file_id
        assert not groups.list_messages(owner, group.group_id)[-1]["blocks"]
        _assert_hidden(c, owner, art, version)
        if group.project_id:
            assert tenancy.remove_project_member(owner, **membership)
        else:
            assert groups.remove_member(owner, group.group_id, member.principal_id)
        _assert_hidden(c, member, art, version)
        with pytest.raises((AuthorizationError, ResourceNotFoundError)):
            artifacts.capture_workspace_deliverables(
                member, scope=scope, require_active=guard,
                baseline_hashes={}, current_hashes=files.workspace.snapshot(root),
            )
