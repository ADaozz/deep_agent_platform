"""Unit tests for Role-Managed Sessions: lazy capability provider, CoreRuntime persistence, control handoff & reconciler."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from packages.contracts.runtime import MemoryPolicy, RuntimeScope
from packages.platform_core.application.agent_managed_sessions import ManagedSessionCapabilityProvider
from packages.platform_core.application.agent_run_service import AgentRunService
from packages.platform_core.application.worker_reconciler import reconcile_tenant_runs
from packages.platform_core.domain.conversations import Branch, Conversation, RunConflictError
from packages.platform_core.domain.groups import (
    GROUP_SAFE_MEMORY_POLICY,
    GroupAgentRecord,
    GroupRecord,
    GroupTaskRecord,
)
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.scope import ExecutionSource
from packages.platform_core.domain.tenancy import TenantContext, TenantRole, Workspace, WorkspaceKind
from packages.runtime_adapter.agent_runtime import CoreRuntime


def _ctx(pid: str = "usr_1") -> TenantContext:
    return TenantContext(tenant_id="ten_1", principal_id=pid, role=TenantRole.MEMBER)


def test_core_runtime_enables_group_checkpoint_and_lease_without_personal_archive(tmp_path: Path, monkeypatch) -> None:
    captured: dict[str, object] = {}

    class FakeFactory:
        def __init__(self, *, runtime_data_dir, lease_provider, owner_id):
            captured["lease_provider"] = lease_provider
            captured["owner_id"] = owner_id

        def create_runner(self, **kwargs):
            captured["create_kwargs"] = kwargs
            return "RUNNER"

    monkeypatch.setattr("packages.runtime_adapter.agent_runtime.PlatformRunnerFactory", FakeFactory)
    seen_vis: list[str] = []

    def fake_checkpointer(ctx, *, visibility="private"):
        seen_vis.append(visibility)
        return f"saver:{visibility}"

    runtime = CoreRuntime(
        data_dir=tmp_path,
        toolchain_mounts=(),
        sandbox_env={},
        checkpointer=fake_checkpointer,
        leases=lambda _ctx: "PG_LEASE",
        archives=lambda _ctx, _pid, _cb: "PERSONAL_ARCHIVE",
    )
    scope = RuntimeScope(
        tenant_id="ten_1",
        principal_id="usr_1",
        workspace_id="ws_1",
        conversation_id="conv_m1",
        branch_id="br_m1",
        runtime_thread_id="mth_conv_m1",
        run_id="run_1",
        workspace_root=tmp_path,
        memory_policy=GROUP_SAFE_MEMORY_POLICY,
        execution_source=ExecutionSource.GROUP.value, execution_role="session_executor",
    )
    model = SimpleNamespace(client="LLM", settings=None)
    res = runtime.create_runner(_ctx(), scope, model, providers=(), event_sink=None)

    assert res == "RUNNER"
    assert seen_vis == ["private"]
    assert captured["lease_provider"] == "PG_LEASE"
    kwargs = captured["create_kwargs"]
    assert isinstance(kwargs, dict)
    assert kwargs["checkpointer"] == "saver:private"
    assert kwargs["archive_sink"] is None


def test_managed_session_capability_provider_lazy_and_fail_closed(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    group = GroupRecord(
        group_id="grp_1",
        tenant_id="ten_1",
        workspace_id="ws_1",
        conversation_id="conv_g",
        default_branch_id="br_g",
        name="研发群",
        description="",
        default_agent_id="ag_1",
        knowledge_space_ids=[],
        connector_ids=[],
        max_collab_rounds=4,
        max_concurrency=2,
        max_delegation_depth=2,
        token_budget=120000,
        archived=False,
        created_by="usr_1",
        created_at=now,
        updated_at=now,
    )
    agent = GroupAgentRecord(
        agent_id="ag_1",
        tenant_id="ten_1",
        group_id="grp_1",
        name="研究员",
        avatar="bot",
        role_description="调研",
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
    state = {"archived": False, "enabled": True}
    group_svc = MagicMock()
    group_svc.get_group_detail.side_effect = lambda _c, _g: {
        "group": replace(group, archived=state["archived"]),
        "agents": [replace(agent, enabled=state["enabled"])],
    }

    provider = ManagedSessionCapabilityProvider(
        group_service=group_svc,
        group_id="grp_1",
        agent_id="ag_1",
        resolve_context=lambda pid, tid: TenantContext(tenant_id=tid, principal_id=pid, role=TenantRole.MEMBER),
    )
    scope = RuntimeScope(
        tenant_id="ten_1",
        principal_id="usr_1",
        workspace_id="ws_1",
        conversation_id="conv_g",
        branch_id="gbr_ag_1",
        runtime_thread_id="gth_grp_1_ag_1",
        run_id="grun_1",
        workspace_root=tmp_path,
    )
    assert provider.describe(scope) is None
    assert not provider.build_tools(replace(scope, execution_source="group", execution_role="session_executor"), None)
    scope = replace(scope, execution_source="group", execution_role="group_coordinator", agent_id="ag_1")
    assert provider.pre_discovery_hint(scope) is None
    assert provider.describe(scope) is not None
    ok, _, _ = provider.authorize(scope)
    assert ok is True

    # Disabling agent immediately fails closed
    state["enabled"] = False
    assert provider.describe(scope) is None
    ok, _, _ = provider.authorize(scope)
    assert ok is False

    # Archiving group also fails closed
    state["enabled"] = True
    state["archived"] = True
    assert provider.describe(scope) is None


def test_takeover_redelegate_and_control_exclusivity() -> None:
    conv = Conversation(
        conversation_id="conv_m1",
        tenant_id="ten_1",
        workspace_id="ws_1",
        owner_principal_id="usr_1",
        title="竞品调研",
        default_branch_id="br_m1",
        memory_policy=GROUP_SAFE_MEMORY_POLICY,
        manager_kind="group_agent",
        manager_group_id="grp_1",
        manager_agent_id="ag_1",
        control_owner="agent",
        control_principal_id=None,
        control_version=1,
        execution_policy={"max_runs": 2, "initiator_principal_id": "usr_1", "allowed_skill_ids": []},
    )
    branch = Branch(
        branch_id="br_m1",
        conversation_id="conv_m1",
        tenant_id="ten_1",
        name="main",
        runtime_thread_id="mth_conv_m1",
        is_default=True,
    )
    store = {"conv": conv}

    conv_repo = MagicMock()
    conv_repo.get_conversation.side_effect = lambda _c, cid: store["conv"] if cid == "conv_m1" else None
    conv_repo.get_branch.side_effect = lambda _c, bid: branch if bid == "br_m1" else None
    conv_repo.list_branches.side_effect = lambda _c, _cid: [branch]

    def _update_ctrl(_c, cid, *, control_owner, control_principal_id, expected_version=None):
        cur = store["conv"]
        if expected_version is not None and cur.control_version != expected_version:
            raise RunConflictError("stale version")
        nxt = replace(
            cur,
            control_owner=control_owner,
            control_principal_id=control_principal_id,
            control_version=cur.control_version + 1,
        )
        store["conv"] = nxt
        return nxt

    conv_repo.update_managed_control.side_effect = _update_ctrl

    group = SimpleNamespace(group_id="grp_1", archived=False, project_id=None, workspace_id="ws_1", knowledge_space_ids=[])
    agent = SimpleNamespace(agent_id="ag_1", enabled=True, knowledge_space_ids=[], skill_ids=[])
    group_svc = MagicMock()
    group_svc.require_group_member.return_value = (group, SimpleNamespace(role="member"))
    group_svc._repo.get_agent.return_value = agent

    run_repo = MagicMock()
    run_repo.count_runs_for_conversation.return_value = 2  # at budget cap!

    ws_repo = MagicMock()
    ws_repo.get_workspace.return_value = Workspace(
        workspace_id="ws_1", tenant_id="ten_1", name="Team", kind=WorkspaceKind.TEAM, owner_principal_id="usr_1",
    )

    svc = AgentRunService(
        runtime=MagicMock(),
        dispatch=MagicMock(),
        vault=MagicMock(),
        tenancy=MagicMock(),
        conversations=conv_repo,
        runs=run_repo,
        workspaces=ws_repo,
        audits=MagicMock(),
        file_service=MagicMock(),
        artifact_service=MagicMock(),
        event_bus=MagicMock(),
        model_factory=MagicMock(),
        builtin_skills=(),
    )
    svc.set_group_service(group_svc)

    with pytest.raises(AuthorizationError):
        svc.takeover_conversation(_ctx("usr_2"), "conv_m1", expected_version=1)
    ctx = _ctx()
    # 1. Human cannot directly start_run while control_owner == 'agent' and session is idle/running
    with pytest.raises(RunConflictError, match="接手会话"):
        svc.start_run(ctx, branch_id="br_m1", expected_version=store["conv"].control_version, prompt="直接发消息", as_agent=False)

    # 1b. Running managed session also blocks human start_run
    store["conv"] = replace(store["conv"], session_status="running")
    with pytest.raises(RunConflictError, match="接手会话"):
        svc.start_run(ctx, branch_id="br_m1", expected_version=store["conv"].control_version, prompt="直接发消息", as_agent=False)
    store["conv"] = replace(store["conv"], session_status="idle")

    # 2. Agent respects max_runs budget
    with pytest.raises(RunConflictError, match="最大运行轮数上限"):
        svc.start_run(ctx, branch_id="br_m1", expected_version=store["conv"].control_version, prompt="继续执行", as_agent=True)

    # 3. Updating memory policy on managed session fails closed
    with pytest.raises(AuthorizationError):
        svc.update_conversation_memory_policy(ctx, "conv_m1", MemoryPolicy(global_read=True))

    # 4. Takeover transitions agent -> user and bumps control_version
    taken = svc.takeover_conversation(ctx, "conv_m1", expected_version=1)
    assert taken.control_owner == "user"
    assert taken.control_principal_id == "usr_1"
    assert taken.control_version == 2

    # 5. Stale expected_version fails closed with RunConflictError
    with pytest.raises(RunConflictError):
        svc.redelegate_conversation(ctx, "conv_m1", expected_version=1)

    # 6. While user holds control, agent cannot start_run
    run_repo.count_runs_for_conversation.return_value = 0
    with pytest.raises(RunConflictError, match="已由用户接管"):
        svc.start_run(ctx, branch_id="br_m1", expected_version=store["conv"].control_version, prompt="角色插嘴", as_agent=True)

    # 7. Redelegate returns control to agent cleanly
    back = svc.redelegate_conversation(ctx, "conv_m1", expected_version=2)
    assert back.control_owner == "agent"
    assert back.control_principal_id is None
    assert back.control_version == 3

    # 8. Completed managed session with an active run still blocks direct human start_run
    from packages.contracts.runtime import PlatformRunStatus

    store["conv"] = replace(store["conv"], session_status="completed")
    run_repo.list_runs_for_branch.return_value = [SimpleNamespace(status=PlatformRunStatus.RUNNING)]
    with pytest.raises(RunConflictError, match="持续执行中"):
        svc.start_run(ctx, branch_id="br_m1", expected_version=store["conv"].control_version, prompt="插队消息", as_agent=False)

    # 9. Completed managed session with no active run automatically restores user control on send
    run_repo.list_runs_for_branch.return_value = [SimpleNamespace(status=PlatformRunStatus.COMPLETED)]
    run_repo.create_run.side_effect = lambda _c, r, *, control_version: r
    conv_repo.list_messages.return_value = []
    svc._models.list_models.return_value = [SimpleNamespace(model_id="default")]
    svc._files.materialize_attachments_to_workspace.return_value = ([], {})
    created = svc.start_run(ctx, branch_id="br_m1", expected_version=store["conv"].control_version, prompt="完成后继续追问", as_agent=False)
    assert created.prompt_text == "完成后继续追问"
    assert store["conv"].control_owner == "user"
    assert store["conv"].control_principal_id == "usr_1"
    assert store["conv"].control_version == 4


def test_reconciler_redispatches_orphaned_queued_group_tasks() -> None:
    now = datetime.now(UTC)
    queued_task = GroupTaskRecord(
        task_id="gtk_orphan",
        tenant_id="ten_1",
        group_id="grp_1",
        trigger_message_id="msg_1",
        initiator_principal_id="usr_1",
        owner_agent_id="ag_1",
        parent_task_id=None,
        status="QUEUED",
        round_count=1,
        delegation_depth=0,
        max_rounds=4,
        max_depth=2,
        run_id=None,
        error_message=None,
        created_at=now,
        updated_at=now,
        fencing_token=1,
    )
    run_repo = MagicMock()
    run_repo.list_reconciliation_candidates.return_value = ([], [])
    group_repo = MagicMock()
    group_repo.list_orphaned_queued_tasks.return_value = [queued_task]
    group_repo.reconcile_orphaned_tasks.return_value = 0
    dispatched: list[dict[str, str]] = []

    report = reconcile_tenant_runs(
        run_repo,
        _ctx(),
        dispatch=lambda _ref: None,
        group_repo=group_repo,
        dispatch_group=dispatched.append,
    )
    assert report.group_tasks_reconciled == 1
    assert dispatched == [
        {
            "tenant": "ten_1",
            "principal": "usr_1",
            "group_id": "grp_1",
            "task_id": "gtk_orphan",
            "fencing_token": "1",
        }
    ]


def test_coordinator_cannot_read_session_text_or_replay_a_stale_control(tmp_path: Path) -> None:
    group = SimpleNamespace(group_id="grp", archived=False, workspace_id="ws", project_id=None, conversation_id="gconv")
    agent = SimpleNamespace(agent_id="bot", enabled=True)
    service = MagicMock()
    service.get_group_detail.return_value = {"group": group, "agents": [agent]}
    session = {"conversation_id": "conv", "control_version": 3, "control_owner": "agent",
               "last_summary": "private", "recent_messages": [{"content": "private"}],
               "execution_policy": {"allowed_connector_ids": ["private"]}}
    service.inspect_managed_session.return_value = session
    service.list_managed_sessions.return_value = [session]
    scope = RuntimeScope(
        tenant_id="ten_1", principal_id="usr_1", workspace_id="ws", conversation_id="gconv",
        branch_id="gb", runtime_thread_id="gth", run_id="grun", workspace_root=tmp_path,
        execution_source="group", execution_role="group_coordinator", agent_id="bot",
    )
    provider = ManagedSessionCapabilityProvider(
        group_service=service, group_id="grp", agent_id="bot", resolve_context=lambda pid, tid: _ctx(pid),
    )
    tools = {tool.name: tool for tool in provider.build_tools(scope, MagicMock())}
    result = tools["inspect_managed_session"].invoke({"conversation_id": "conv"})
    assert result == {"conversation_id": "conv", "control_version": 3, "control_owner": "agent"}
    assert tools["list_managed_sessions"].invoke({}) == [result]
    for name in ("control_managed_session", "instruct_managed_session"):
        required = tools[name].args_schema.model_json_schema()["required"]
        assert {"expected_version", "expected_run_id"} <= set(required)
    assert "parent_task_id" not in tools["create_managed_session"].args
    assert "error" in tools["create_managed_session"].invoke({"title": "x", "initial_instruction": "y"})
    service.create_managed_session.assert_not_called()


def test_group_source_cannot_fall_back_to_interactive(tmp_path):
    with pytest.raises(ValueError, match="explicit"):
        RuntimeScope("tenant", "u", "w", "c", "b", "thread", "r", tmp_path, execution_source="group")
