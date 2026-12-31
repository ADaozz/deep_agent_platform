"""Unit tests for Bot Coordinator tool scoping, privacy-safe status lookup, and project managed session ownership."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from packages.contracts.runtime import PlatformRunStatus, RuntimeScope
from packages.platform_core.application.agent_workflows import WorkflowCapabilityProvider
from packages.platform_core.application.group_service import GroupService
from packages.platform_core.application.group_turn import GroupTurnExecutor
from packages.platform_core.domain.attention import BlockingAttentionItem
from packages.platform_core.domain.conversations import Branch, Conversation
from packages.platform_core.domain.groups import GROUP_SAFE_MEMORY_POLICY, GroupAgentRecord, GroupRecord
from packages.platform_core.domain.tenancy import TenantContext, TenantRole


def _ctx(pid: str = "usr_alice") -> TenantContext:
    return TenantContext(tenant_id="ten_1", principal_id=pid, role=TenantRole.ORG_ADMIN)


def _group(*, project_id: str | None = "prj_alpha") -> GroupRecord:
    now = datetime.now(UTC)
    return GroupRecord(
        group_id="grp_1",
        tenant_id="ten_1",
        workspace_id="ws_proj",
        conversation_id="conv_grp",
        default_branch_id="br_grp",
        name="研发项目群",
        description="",
        default_agent_id="ag_bot",
        knowledge_space_ids=["ksp_1"],
        connector_ids=["conn_1"],
        max_collab_rounds=4,
        max_concurrency=2,
        max_delegation_depth=2,
        token_budget=120000,
        archived=False,
        created_by="usr_alice",
        created_at=now,
        updated_at=now,
        scope="project" if project_id else "organization",
        project_id=project_id,
    )


def _agent() -> GroupAgentRecord:
    now = datetime.now(UTC)
    return GroupAgentRecord(
        agent_id="ag_bot",
        tenant_id="ten_1",
        group_id="grp_1",
        name="调度助手",
        avatar="bot",
        role_description="统筹与任务派发",
        model_id="default",
        skill_ids=[],
        connector_ids=[],
        knowledge_space_ids=[],
        max_tokens=60000,
        is_default=True,
        enabled=True,
        created_at=now,
        updated_at=now,
    )


def test_group_turn_scopes_bot_to_coordinator_tools_and_blocks_heavy_execution(tmp_path: Path, monkeypatch) -> None:
    captured: dict[str, object] = {}
    grp = _group(project_id="prj_alpha")
    ag = _agent()
    branch = Branch(
        branch_id="gbr_ag_bot",
        conversation_id=grp.conversation_id,
        tenant_id="ten_1",
        name="agent:ag_bot",
        runtime_thread_id="gth_grp_1_ag_bot",
        parent_branch_id=grp.default_branch_id,
    )

    conv_repo = MagicMock()
    conv_repo.get_branch.return_value = branch
    run_repo = MagicMock()
    run_repo.create_run.side_effect = lambda _c, r: r

    files = MagicMock()
    files.workspace.snapshot.return_value = {}

    runtime = MagicMock()
    runtime.workspace.return_value = tmp_path

    class FakeRunner:
        status = PlatformRunStatus.COMPLETED
        lease = None

        def invoke(self, _prompt: str):
            return SimpleNamespace(output="已派发异步任务")

        def close(self) -> None:
            pass

    def _create_runner(_ctx, scope, _model, *, providers, event_sink, instructions="", extra_tools=None):
        captured["scope"] = scope
        captured["providers"] = list(providers)
        captured["extra_tools"] = list(extra_tools or ())
        return FakeRunner()

    runtime.create_runner.side_effect = _create_runner

    models = MagicMock()
    models.create_model.return_value = SimpleNamespace(client="LLM", model_id="default", settings=None)

    tenancy = MagicMock()
    tenancy.get_project_member.return_value = SimpleNamespace(role="editor")
    policies = MagicMock()
    policies.get_org_policy.return_value = None
    policies.get_project_policy.return_value = None
    skills = MagicMock()
    skills.group_pins.return_value = ()

    now = datetime.now(UTC)
    attention = MagicMock()
    attention.list_items.return_value = [
        BlockingAttentionItem(
            id="att_personal",
            dedup_key="k1",
            type="human_approval",
            reason_code="wf",
            title="个人私有审批",
            description="不应出现在群聊",
            severity="high",
            status="open",
            version=1,
            tenant_id="ten_1",
            org_id="ten_1",
            org_name="Org",
            is_personal=True,
            visibility_scope="personal",
            project_id="prj_alpha",
            created_at=now,
            updated_at=now,
        ),
        BlockingAttentionItem(
            id="att_other_proj",
            dedup_key="k2",
            type="execution_failed",
            reason_code="run",
            title="其他项目报错",
            description="跨项目隔离",
            severity="high",
            status="open",
            version=1,
            tenant_id="ten_1",
            org_id="ten_1",
            org_name="Org",
            is_personal=False,
            visibility_scope="project",
            project_id="prj_beta",
            created_at=now,
            updated_at=now,
        ),
        BlockingAttentionItem(
            id="att_same_proj",
            dedup_key="k3",
            type="human_approval",
            reason_code="wf",
            title="预算审批待确认",
            description="当前项目工作流等待审批",
            severity="high",
            status="open",
            version=1,
            tenant_id="ten_1",
            org_id="ten_1",
            org_name="Org",
            is_personal=False,
            visibility_scope="project",
            project_id="prj_alpha",
            workflow_id="wf_1",
            workflow_name="预算流",
            workflow_run_id="wfr_1",
            node_id="n_rev",
            created_at=now,
            updated_at=now,
        ),
    ]

    connectors = MagicMock()
    connectors.list_installations.return_value = [{
        "installation": SimpleNamespace(
            installation_id="conn_1", scope="project", project_id="prj_alpha",
            auth_mode="member_oauth", enabled=True, revoked_at=None,
        ),
        "definition": SimpleNamespace(display_name="GitLab 内网"),
        "my_connection": SimpleNamespace(status="expired", last_error="token expired"),
    }]
    knowledge = MagicMock()
    knowledge.list_spaces.return_value = [
        {"space_id": "ksp_1", "name": "研发规范库", "visibility": "project", "project_id": "prj_alpha"}
    ]

    group_service = MagicMock()
    group_service.resolve_group_agent_resources.return_value = (["ksp_1"], ["conn_1"])
    group_service.get_group_detail.return_value = {"group": grp, "agents": [ag], "members": []}

    executor = GroupTurnExecutor(
        conversations=conv_repo,
        runs=run_repo,
        audits=MagicMock(),
        bus=MagicMock(),
        tenancy=tenancy,
        policies=policies,
        skills=skills,
        knowledge=knowledge,
        connectors=connectors,
        files=files,
        models=models,
        runtime=runtime,
        workflows=MagicMock(),
        resolve_context=lambda pid, tid: _ctx(pid),
        attention=attention,
    )
    monkeypatch.setattr(
        GroupTurnExecutor,
        "_authority",
        lambda self, *args, **kwargs: SimpleNamespace(
            tenant_id="ten_1",
            principal_id="usr_alice",
            scope_type="project",
            project_id="prj_alpha",
            blocked_tool_patterns=frozenset({"custom_blocked"}),
            allowed_knowledge_space_ids=None,
            allowed_connector_ids=None,
            allowed_model_ids=None,
        ),
    )

    out, _rid, _arts, status, _err = executor(
        _ctx(),
        group=grp,
        agent=ag,
        group_service=group_service,
        agent_instructions="test",
        prompt="帮我查一下异常并派发任务",
        authorized_knowledge_space_ids=["ksp_1"],
        authorized_connector_ids=["conn_1"],
        parent_task_id="gt_1",
        initiator_principal_id="usr_alice",
        on_run_created=lambda _r: None,
        active=lambda: True,
    )

    assert status == "COMPLETED"
    assert out == "已派发异步任务"

    scope = captured["scope"]
    assert isinstance(scope, RuntimeScope)
    assert captured["providers"] == []
    assert scope.execution_source == "group"
    assert scope.execution_role == "group_coordinator"
    assert scope.skill_pins == ()
    skills.group_pins.assert_not_called()
    files.workspace.snapshot.assert_not_called()
    assert "custom_blocked" in scope.blocked_tool_patterns

    tool_map = {t.name: t for t in captured["extra_tools"]}
    assert set(tool_map) == {
        "create_managed_session",
        "list_managed_sessions",
        "inspect_managed_session",
        "instruct_managed_session",
        "control_managed_session",
        "list_group_agents",
        "discover_workflows",
        "list_workflow_runs",
        "get_workflow_run",
        "query_attention_inbox",
        "query_group_resources",
        "discover_platform_capabilities",
    }

    inbox = tool_map["query_attention_inbox"].invoke({"item_type": "all"})
    assert inbox["total"] == 1
    assert inbox["items"][0]["id"] == "att_same_proj"
    assert "description" not in inbox["items"][0]

    resources = tool_map["query_group_resources"].invoke({})
    assert resources["project_id"] == "prj_alpha"
    assert resources["connectors"][0]["status"] == "needs_reauth"
    assert resources["knowledge_spaces"][0]["space_id"] == "ksp_1"
    assert "last_error" not in resources["connectors"][0]

    group_service.discover_platform_capabilities.return_value = [{"type": "file", "id": "file_1"}]
    assert tool_map["discover_platform_capabilities"].invoke({"query": "预算"}) == [{"type": "file", "id": "file_1"}]

    group_service.resolve_group_agent_resources.return_value = ([], [])
    revoked = tool_map["query_group_resources"].invoke({})
    assert revoked["knowledge_spaces"] == [] and revoked["connectors"] == []

    group_service.get_group_detail.return_value = {"group": grp, "agents": [replace(ag, enabled=False)]}
    assert "error" in tool_map["query_attention_inbox"].invoke({})
    assert "error" in tool_map["list_group_agents"].invoke({})
    assert "error" in tool_map["create_managed_session"].invoke({"title": "task", "initial_instruction": "go"})
    group_service.dispatch_execution.assert_not_called()

    group_service.get_group_detail.side_effect = PermissionError("secret")
    for name in ("query_attention_inbox", "query_group_resources", "discover_platform_capabilities"):
        denied = tool_map[name].invoke({})
        assert "error" in denied and "secret" not in str(denied)
    rejections = [args.args[1] for args in executor.audits.append.call_args_list
                  if args.args[1].action == "coordinator.operation_rejected"]
    assert {e.metadata["operation"] for e in rejections} >= {"query_attention_inbox", "create_managed_session"}
    assert all(e.outcome.value == "deny" and e.resource_id == scope.run_id for e in rejections)
    assert "secret" not in str(rejections)


def test_workflow_provider_coordinator_only_mode(tmp_path: Path) -> None:
    provider = WorkflowCapabilityProvider(
        workflow_service=MagicMock(),
        workspace_id="ws_1",
        project_id="prj_1",
        conversation_id="conv_1",
        branch_id="br_1",
        resolve_context=lambda pid, tid: _ctx(pid),
        coordinator_only=True,
    )
    scope = RuntimeScope(
        tenant_id="ten_1",
        principal_id="usr_alice",
        workspace_id="ws_1",
        conversation_id="conv_1",
        branch_id="br_1",
        runtime_thread_id="th_1",
        run_id="run_1",
        workspace_root=tmp_path,
        execution_source="group",
        execution_role="group_coordinator",
        project_id="prj_1",
    )
    manifest = provider.describe(scope)
    assert manifest is not None
    summary_names = {name for name, _ in manifest.tool_summaries}
    assert summary_names == {"discover_workflows", "list_workflow_runs", "get_workflow_run"}
    built_names = {t.name for t in provider.build_tools(scope, MagicMock())}
    assert built_names == summary_names


def test_project_group_managed_session_inherits_project_id_in_dto_and_event() -> None:
    grp = _group(project_id="prj_alpha")
    ag = _agent()
    now = datetime.now(UTC)

    repo = MagicMock()
    repo.get_group.return_value = grp
    repo.get_member.return_value = SimpleNamespace(role="owner")
    repo.get_agent.return_value = ag

    created_conv = Conversation(
        conversation_id="conv_m99",
        tenant_id="ten_1",
        workspace_id="ws_proj",
        project_id="prj_alpha",
        owner_principal_id="usr_alice",
        title="排查预算工作流异常",
        default_branch_id="br_m99",
        memory_policy=GROUP_SAFE_MEMORY_POLICY,
        manager_kind="group_agent",
        manager_group_id="grp_1",
        manager_agent_id="ag_bot",
        control_owner="agent",
        session_status="running",
        created_at=now,
        updated_at=now,
    )
    created_branch = Branch(
        branch_id="br_m99",
        conversation_id="conv_m99",
        tenant_id="ten_1",
        name="main",
        runtime_thread_id="mth_conv_m99",
        is_default=True,
    )

    agent_runs = MagicMock()
    from packages.platform_core.domain.tenancy import ProjectMember, ProjectRole

    agent_runs._policy_service = None
    agent_runs.list_models.return_value = [SimpleNamespace(model_id="default")]
    tenancy = MagicMock()
    tenancy.get_project_member.return_value = ProjectMember(
        grp.project_id, _ctx().tenant_id, _ctx().principal_id, ProjectRole.EDITOR,
    )
    agent_runs.create_managed_conversation.return_value = (created_conv, created_branch)
    agent_runs.start_run.return_value = SimpleNamespace(run_id="run_m99")
    agent_runs._conversations.get_conversation.return_value = replace(created_conv, session_status="running")
    agent_runs._runs.list_runs_for_branch.return_value = []

    bus = MagicMock()
    execution_store = MagicMock()
    execution_store.session_heads.return_value = {"conv_m99": {"latest_run_id": "run_m99", "session_status": "running"}}
    svc = GroupService(
        repo=repo,
        execution_store=execution_store,
        tenancy=tenancy,
        agent_runs=agent_runs,
        turn=MagicMock(),
        audits=MagicMock(),
        event_bus=bus,
    )

    dto = svc.create_managed_session(
        _ctx(),
        "grp_1",
        agent_id="ag_bot",
        title="排查预算工作流异常",
        initial_instruction="检查失败节点并输出修复建议",
        trigger_source="group_agent",
    )

    _, kwargs = agent_runs.create_managed_conversation.call_args
    assert kwargs["project_id"] == "prj_alpha"
    assert kwargs["workspace_id"] == "ws_proj"
    assert kwargs["execution_policy"]["initiator_principal_id"] == _ctx().principal_id
    assert dto["project_id"] == "prj_alpha"
    assert dto["conversation_id"] == "conv_m99"
    assert bus.publish_event.called
    published_payload = bus.publish_event.call_args[0][2]
    assert '"project_id": "prj_alpha"' in published_payload
