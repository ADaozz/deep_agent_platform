"""Unit tests for M3 Runtime Authorization Convergence, Pre-Side-Effect Checks, and Nested Attenuation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool

from packages.contracts.capabilities import (
    CapabilityActivationState,
    CapabilityKind,
    CapabilityStateRecord,
    ToolCapabilityManifest,
)
from packages.contracts.runtime import RuntimeScope
from packages.platform_core.application.workflow_service import WorkflowService
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.rbac import AuthorizationResolver
from packages.platform_core.domain.scope import (
    ExecutionAuthContext,
    ExecutionSource,
    ResourceScope,
    ScopeType,
    SecurityPolicy,
    merge_policies,
)
from packages.platform_core.domain.tenancy import ProjectMember, ProjectRole, TenantContext, TenantRole
from packages.runtime_adapter.dynamic_capabilities import (
    DYNAMIC_CAPABILITIES_STATE_KEY,
    DynamicCapabilityMiddleware,
)


class _DummyProvider:
    capability_id = "connector.test_gitlab"
    capability_version = "v1"
    tool_names = ("mcp__gitlab__read_repo", "mcp__gitlab__merge_prod")

    def describe(self, scope: RuntimeScope) -> ToolCapabilityManifest:
        return ToolCapabilityManifest(
            capability_id=self.capability_id,
            capability_version=self.capability_version,
            title="GitLab",
            description="GitLab connector",
            tool_summaries=(
                ("mcp__gitlab__read_repo", "Read repository"),
                ("mcp__gitlab__merge_prod", "Merge to production"),
            ),
            discovery_keywords=("gitlab", "repo", "merge"),
            scope_summary="project",
            authorized_scope={"allowed_tools": list(self.tool_names)},
            kind=CapabilityKind.CONNECTOR,
        )

    def authorize(self, scope: RuntimeScope, record: CapabilityStateRecord | None = None):
        return True, {"allowed_tools": list(self.tool_names)}, None

    def remaining_budget(self, scope: RuntimeScope) -> int | None:
        return 10

    def pre_discovery_hint(self, scope: RuntimeScope) -> str | None:
        return None

    def instructions(self, scope: RuntimeScope, record: CapabilityStateRecord) -> str:
        return "GitLab tools ready."

    def build_tools(self, scope: RuntimeScope, record: CapabilityStateRecord):
        return [
            StructuredTool.from_function(lambda: "ok-read", name="mcp__gitlab__read_repo", description="Read repo"),
            StructuredTool.from_function(lambda: "SHOULD_NOT_RUN", name="mcp__gitlab__merge_prod", description="Merge prod"),
        ]


@dataclass
class _FakeModelRequest:
    tools: list[Any]
    state: dict[str, Any]
    messages: list[Any]
    system_message: Any = None

    def override(self, **kwargs: Any) -> _FakeModelRequest:
        return _FakeModelRequest(
            tools=kwargs.get("tools", self.tools),
            state=self.state,
            messages=self.messages,
            system_message=kwargs.get("system_message", self.system_message),
        )


def test_dynamic_capability_middleware_blocks_policy_forbidden_tools_on_inject_and_invoke() -> None:
    scope = RuntimeScope(
        tenant_id="ten_1",
        principal_id="usr_1",
        workspace_id="ws_1",
        conversation_id="conv_1",
        branch_id="br_1",
        runtime_thread_id="th_1",
        run_id="run_1",
        workspace_root=Path("/tmp/test_m3"),
        scope_type="project",
        project_id="prj_1",
        execution_source="group", execution_role="session_executor",
        blocked_tool_patterns=("*merge_prod*",),
    )
    provider = _DummyProvider()
    mw = DynamicCapabilityMiddleware(scope=scope, providers=[provider])
    rec = CapabilityStateRecord(
        capability_id=provider.capability_id,
        capability_version="v1",
        run_id="run_1",
        branch_id="br_1",
        activation_state=CapabilityActivationState.ACTIVATED,
        tool_names=provider.tool_names,
    )
    state = {DYNAMIC_CAPABILITIES_STATE_KEY: {provider.capability_id: rec.to_dict()}}

    # 1. Model injection MUST hide blocked tool while keeping allowed tool
    req = _FakeModelRequest(tools=[], state=state, messages=[AIMessage(content="checking")])
    modified, _updates = mw._prepare_model_request(req)
    injected_names = [t.name for t in modified.tools]
    assert "mcp__gitlab__read_repo" in injected_names
    assert "mcp__gitlab__merge_prod" not in injected_names

    # 2. Pre-side-effect tool call MUST block direct invocation of blocked tool
    tool_req = SimpleNamespace(
        tool_call={"name": "mcp__gitlab__merge_prod", "id": "call_1", "args": {}},
        state=state,
    )
    _p, _r, _t, err_msg = mw._resolve_dynamic_tool_call(tool_req)
    assert err_msg is not None
    assert "安全策略禁止" in str(err_msg.content)


def test_multi_hop_nested_attenuation_chat_to_group_to_workflow_to_subagent() -> None:
    ctx = TenantContext(tenant_id="ten_1", principal_id="usr_owner", role=TenantRole.ORG_OWNER)
    pm = ProjectMember(project_id="prj_1", tenant_id="ten_1", principal_id="usr_owner", role=ProjectRole.PROJECT_OWNER)
    org_pol = SecurityPolicy(
        tenant_id="ten_1",
        allowed_model_ids=("deepseek-v4.1-flash", "gpt-6.2"),
        blocked_tool_patterns=("prod_*",),
    )
    # Hop 1: Group Agent runs in Project 1 with only spc_1 + conn_1
    hop1_ctx = ExecutionAuthContext(
        tenant_id="ten_1",
        initiator_principal_id="usr_owner",
        executor_principal_id="usr_owner",
        resource_scope=ResourceScope.project("ten_1", "prj_1"),
        execution_source=ExecutionSource.GROUP,
        group_id="grp_1",
        agent_id="agt_planner",
    )
    hop1_env = AuthorizationResolver.resolve_effective_envelope(
        ctx,
        execution_ctx=hop1_ctx,
        project_membership=pm,
        org_policy=org_pol,
        allowed_knowledge_space_ids={"spc_1"},
        allowed_connector_ids={"conn_1"},
    )
    assert hop1_env.allow_personal_memory is False
    assert hop1_env.allow_credential_reveal is False

    # Hop 2: Workflow invoked from Group attempts to request broader spc_1+spc_2, conn_1+conn_2, and CHAT memory
    hop2_ctx = hop1_ctx.derive_child(
        execution_source=ExecutionSource.WORKFLOW,
        parent_run_id="grun_1",
        parent_envelope=hop1_env,
        workflow_id="wf_1",
    )
    hop2_env = AuthorizationResolver.resolve_effective_envelope(
        ctx,
        execution_ctx=hop2_ctx,
        project_membership=pm,
        org_policy=org_pol,
        allowed_knowledge_space_ids={"spc_1", "spc_2"},
        allowed_connector_ids={"conn_1", "conn_2"},
    )
    # Strictly attenuated: cannot gain spc_2, conn_2, or personal memory!
    assert hop2_env.allowed_knowledge_space_ids == frozenset({"spc_1"})
    assert hop2_env.allowed_connector_ids == frozenset({"conn_1"})
    assert hop2_env.allow_personal_memory is False

    # Hop 3: Subagent under Workflow with tighter model allowlist
    sub_pol = SecurityPolicy(
        tenant_id="ten_1",
        scope_type=ScopeType.PROJECT,
        project_id="prj_1",
        allowed_model_ids=("deepseek-v4.1-flash",),
        blocked_tool_patterns=("delete_*",),
    )
    hop3_ctx = hop2_ctx.derive_child(
        execution_source=ExecutionSource.SUBAGENT,
        parent_run_id="wfrun_1",
        parent_envelope=hop2_env,
        agent_id="sub_reviewer",
    )
    hop3_env = AuthorizationResolver.resolve_effective_envelope(
        ctx,
        execution_ctx=hop3_ctx,
        project_membership=pm,
        org_policy=org_pol,
        project_policy=sub_pol,
        allowed_knowledge_space_ids={"spc_1", "spc_3"},
    )
    assert hop3_env.allowed_knowledge_space_ids == frozenset({"spc_1"})
    assert hop3_env.allowed_model_ids == frozenset({"deepseek-v4.1-flash"})
    assert {"prod_*", "delete_*"}.issubset(hop3_env.blocked_tool_patterns)
    assert hop3_env.allow_credential_reveal is False


def test_workflow_pre_side_effect_blocks_policy_forbidden_tool_and_pins_skills() -> None:
    ctx = TenantContext(tenant_id="ten_1", principal_id="usr_1", role=TenantRole.MEMBER)

    class _FakePolicySvc:
        def get_effective_policy(self, _ctx, project_id=None):
            return merge_policies(
                SecurityPolicy(tenant_id="ten_1", blocked_tool_patterns=("prod_deploy",))
            )

    class _FakeConnectorSvc:
        def __init__(self) -> None:
            self.called = False

        def invoke_installation_tool(self, *args, **kwargs):
            self.called = True
            return {"ok": True}

    fake_conn = _FakeConnectorSvc()
    svc = WorkflowService(
        repo=None,  # type: ignore[arg-type]
        tenancy=None,
        audits=None,  # type: ignore[arg-type]
        agent_run_service=None,
        file_service=None,
        connector_service=fake_conn,
        policy_service=_FakePolicySvc(),
    )
    spec = SimpleNamespace(
        id="n_tool",
        type="tool",
        title="Deploy Prod",
        tool_name="prod_deploy",
        tool_args={},
        connector_id="cinst_1",
        has_side_effect=True,
    )
    run = SimpleNamespace(workflow_id="wf_1", workflow_run_id="wfr_1", trigger_type="manual")
    with pytest.raises(AuthorizationError, match="安全策略禁止"):
        svc._run_node_body(
            ctx,
            run=run,
            dsl=SimpleNamespace(nodes=[], edges=[]),
            spec=spec,
            context={"inputs": {}, "nodes": {}, "state": {}},
            resolved_inputs={},
            runtime_thread_id="th_1",
            node_runs=[],
            node_logs=[],
        )
    assert fake_conn.called is False


def test_human_review_decision_maker_and_agent_review_constraints() -> None:
    """Workflow human_review enforces allow_agent_review, reviewer_principal_ids, and reviewer_roles."""
    editor_ctx = TenantContext(tenant_id="ten_1", principal_id="usr_editor", role=TenantRole.MEMBER)
    approver_ctx = TenantContext(tenant_id="ten_1", principal_id="usr_approver", role=TenantRole.MEMBER)

    class _FakeTenancy:
        def get_project_member(self, _ctx, project_id: str, principal_id: str):
            if project_id != "prj_1":
                return None
            if principal_id == "usr_approver":
                return ProjectMember(
                    tenant_id="ten_1",
                    project_id="prj_1",
                    principal_id="usr_approver",
                    role=ProjectRole.PROJECT_ADMIN,
                )
            return ProjectMember(
                tenant_id="ten_1",
                project_id="prj_1",
                principal_id=principal_id,
                role=ProjectRole.EDITOR,
            )

    svc = WorkflowService(
        repo=None,  # type: ignore[arg-type]
        tenancy=_FakeTenancy(),
        audits=None,  # type: ignore[arg-type]
        agent_run_service=None,
        file_service=None,
    )
    wf = SimpleNamespace(workflow_id="wf_1", project_id="prj_1", owner_principal_id="usr_approver")

    # 1. Non-human_review node (e.g. tool) cannot be approved via respond_human_review
    tool_spec = SimpleNamespace(id="n_tool", title="工具节点", type="tool", allow_agent_review=True, reviewer_principal_ids=[], reviewer_roles=[])
    with pytest.raises(AuthorizationError, match="仅支持对人工确认节点"):
        svc._authorize_human_review_decision_maker(approver_ctx, wf=wf, spec=tool_spec, invoked_by_agent=False)

    # 2. Default human_review disallows Agent review unless explicitly enabled
    review_spec = SimpleNamespace(
        id="n_rev",
        title="发布前审核",
        type="human_review",
        allow_agent_review=False,
        reviewer_principal_ids=["usr_approver"],
        reviewer_roles=["project_admin"],
    )
    with pytest.raises(AuthorizationError, match="未开启 Agent 授权处理"):
        svc._authorize_human_review_decision_maker(approver_ctx, wf=wf, spec=review_spec, invoked_by_agent=True)

    # 3. Unauthorized human principal/role rejected; designated approver allowed
    with pytest.raises(AuthorizationError, match="不满足人工确认节点"):
        svc._authorize_human_review_decision_maker(editor_ctx, wf=wf, spec=review_spec, invoked_by_agent=False)
    svc._authorize_human_review_decision_maker(approver_ctx, wf=wf, spec=review_spec, invoked_by_agent=False)

    # 4. With allow_agent_review=True, Agent still obeys reviewer_principal_ids & reviewer_roles
    agent_review_spec = SimpleNamespace(
        id="n_rev2",
        title="授权自动审核",
        type="human_review",
        allow_agent_review=True,
        reviewer_principal_ids=[],
        reviewer_roles=["project_admin"],
    )
    with pytest.raises(AuthorizationError, match="不满足人工确认节点"):
        svc._authorize_human_review_decision_maker(editor_ctx, wf=wf, spec=agent_review_spec, invoked_by_agent=True)
    svc._authorize_human_review_decision_maker(approver_ctx, wf=wf, spec=agent_review_spec, invoked_by_agent=True)
