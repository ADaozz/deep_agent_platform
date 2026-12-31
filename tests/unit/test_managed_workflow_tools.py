from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from packages.contracts.runtime import RuntimeScope
from packages.platform_core.application.agent_workflows import WorkflowCapabilityProvider
from packages.platform_core.application.workflow_service import WorkflowService
from packages.platform_core.domain.identity import AuthorizationError, ResourceConflictError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.platform_core.domain.workflows import WorkflowRunStatus

CTX = TenantContext("t", "u", TenantRole.MEMBER)


def _tools(tmp_path, service, **options):
    scope = RuntimeScope("t", "u", "ws", "conv", "branch", "thread", "run", tmp_path,
                         execution_role="group_coordinator" if options.get("coordinator_only") else "session_executor",
                         execution_source="group", project_id="p", scope_type="project", agent_id="bot")
    provider = WorkflowCapabilityProvider(
        workflow_service=service, workspace_id="ws", project_id="p", conversation_id="conv",
        branch_id="branch", resolve_context=options.pop("resolve_context", lambda *_: CTX), **options,
    )
    tools = {tool.name: tool for tool in provider.build_tools(scope, None)}
    assert set(tools) == set(provider.describe(scope).tool_names)
    return tools


def test_group_origin_without_executor_role_never_acquires_workflow_tools(tmp_path):
    # Simulate a foreign provider's malformed scope, even though RuntimeScope rejects it at construction.
    scope = SimpleNamespace(tenant_id="t", principal_id="u", workspace_id="ws", conversation_id="conv",
                            branch_id="branch", execution_source="group", execution_role="interactive",
                            project_id="p", scope_type="project", is_coordinator=False)
    provider = WorkflowCapabilityProvider(
        workflow_service=Mock(), workspace_id="ws", project_id="p", conversation_id="conv",
        branch_id="branch", resolve_context=lambda *_: CTX,
    )
    assert not provider.build_tools(scope, None)
    assert provider.describe(scope) is None


def test_coordinator_has_only_status_no_run_content(tmp_path):
    service = Mock()
    service.get_workflow.return_value = SimpleNamespace(
        tenant_id="t", workspace_id="ws", visibility="project", project_id="p", archived=False,
        workflow_id="wf", name="plan",
    )
    run = SimpleNamespace(
        tenant_id="t", workspace_id="ws", workflow_id="wf", workflow_run_id="r",
        status=WorkflowRunStatus.WAITING_INPUT, trigger_type="manual", outputs={"private": "secret"},
        error_message="secret", version_id="v",
    )
    service.get_run.return_value = run
    service.get_run_detail.return_value = (run, [])
    tools = _tools(tmp_path, service, coordinator_only=True)
    assert set(tools) == {"discover_workflows", "list_workflow_runs", "get_workflow_run"}
    result = tools["get_workflow_run"].invoke({"workflow_run_id": "r"})
    assert json.loads(result)["status"] == "WAITING_INPUT"
    assert "secret" not in result
    run.workspace_id = "other"
    assert json.loads(tools["get_workflow_run"].invoke({"workflow_run_id": "r"}))["status"] == "error"


def test_executor_cannot_publish_review_or_run_unpublished_draft(tmp_path):
    service = Mock()
    service.get_workflow.return_value = SimpleNamespace(
        tenant_id="t", workspace_id="ws", visibility="project", project_id="p",
        archived=False, workflow_id="wf", published_version_id=None,
    )
    outcomes = []
    tools = _tools(tmp_path, service, on_outcome=outcomes.append)
    assert set(tools).isdisjoint({"respond_workflow_human_review", "publish_workflow", "manage_workflow_schedule"})
    assert json.loads(tools["run_workflow"].invoke({"workflow_id": "wf"}))["status"] == "error"
    assert outcomes == ["requires_user"]
    service.start_run.assert_not_called()
    service.get_workflow.return_value.project_id = "other"
    assert json.loads(tools["test_workflow"].invoke({"workflow_id": "wf"}))["status"] == "error"
    assert outcomes[-1] == "blocked"
    service.start_run.assert_not_called()


class DraftStore:
    def create_workflow(self, ctx, wf):
        if getattr(self, "current", None) and self.current.workflow_id == wf.workflow_id:
            raise ResourceConflictError("duplicate draft")
        self.current = wf
        return wf

    def get_workflow(self, ctx, workflow_id):
        return self.current

    def update_workflow_draft(self, ctx, workflow_id, *, expected_updated_at, **changes):
        if expected_updated_at != self.current.updated_at:
            raise ResourceConflictError("草稿已更新")
        self.current = replace(self.current, **changes, updated_at=expected_updated_at + timedelta(seconds=1))
        return self.current


def test_executor_creates_and_edits_same_project_draft_with_stale_write_rejection(tmp_path):
    repo, tenancy = DraftStore(), Mock()
    tenancy.require_project_access.return_value.workspace_id = "ws"
    service = WorkflowService(repo=repo, tenancy=tenancy, audits=Mock(), agent_run_service=None, file_service=None)
    resources = []
    outcomes = []
    guard = Mock(return_value=CTX)
    tools = _tools(tmp_path, service, on_resource=resources.append, resolve_context=guard, on_outcome=outcomes.append)

    def call(name, **kwargs):
        return json.loads(tools[name].invoke(kwargs))

    new = call("create_workflow_from_template", template_id="tpl_multi_level_approval")
    assert new["visibility"] == "project" and new["project_id"] == "p"
    wid = new["workflow_id"]
    assert call("create_workflow_from_template", template_id="tpl_multi_level_approval")["workflow_id"] == wid
    assert repo.current.source_conversation_id is None
    assert len([n for n in new["nodes"] if n["type"] == "human_review"]) == 3
    patch = {"workflow_id": wid, "expected_updated_at": new["updated_at"], "operations": [
        {"op": "remove_node", "node_id": "rev_gm"},
        {"op": "add_edge", "source": "rev_fin", "target": "out_ok", "condition_label": "approved"},
    ]}
    edited = call("patch_workflow", **patch)
    assert edited["workflow_id"] == wid
    assert len([n for n in edited["nodes"] if n["type"] == "human_review"]) == 2
    assert call("validate_workflow", workflow_id=wid)["valid"]
    assert resources[-1]["type"] == "workflow" and resources[-1]["id"] == wid and resources[-1]["verified"]
    assert call("patch_workflow", **patch)["status"] == "error"
    assert outcomes == ["conflict"]
    broken = call("patch_workflow", workflow_id=wid, expected_updated_at=edited["updated_at"],
                  operations=[{"op": "remove_node", "node_id": "rev_mgr"}])
    assert not broken["validation"]["valid"] and outcomes[-1] == "failed"
    assert call("create_workflow_draft", dsl=repo.current.draft_dsl, visibility="tenant")["status"] == "error"
    guard.side_effect = AuthorizationError("revoked")
    assert call("inspect_workflow", workflow_id=wid)["status"] == "error"
    assert repo.current.workflow_id == wid


def test_managed_trial_pauses_for_review_and_tracks_live_status(tmp_path):
    service = Mock()
    service.get_workflow.return_value = SimpleNamespace(
        tenant_id="t", workspace_id="ws", visibility="project", project_id="p", archived=False, updated_at=datetime.now(UTC),
        workflow_id="wf", published_version_id="v1",
    )
    auth = {"execution_source": "group", "parent_agent_id": "bot", "parent_conversation_id": "other"}
    run = SimpleNamespace(
        tenant_id="t", principal_id="u", workspace_id="ws", workflow_id="wf", workflow_run_id="r",
        version_id=None, status=WorkflowRunStatus.WAITING_INPUT, trigger_type="test",
        dsl_snapshot={"metadata": {"execution_auth": auth}},
    )
    service.start_run.return_value = service.get_run.return_value = run
    refs = []
    tools = _tools(tmp_path, service, on_resource=refs.append)
    result = json.loads(tools["test_workflow"].invoke({"workflow_id": "wf"}))
    assert result["status"] == "WAITING_INPUT"
    assert service.start_run.call_args.kwargs["debug_review_mode"] == "pause"
    assert refs[-1]["status"] == "waiting_input" and not refs[-1]["verified"]
    assert json.loads(tools["cancel_workflow_run"].invoke({"workflow_run_id": "r"}))["status"] == "error"
    service.cancel_run.assert_not_called()
    auth["parent_conversation_id"] = "conv"
    run.status = WorkflowRunStatus.FAILED
    service.resume_run.return_value = run
    assert json.loads(tools["resume_workflow_run"].invoke({"workflow_run_id": "r"}))["status"] == "FAILED"
    assert refs[-1]["id"] == "r" and refs[-1]["status"] == "failed"
    run.version_id = "v1"
    run.status = WorkflowRunStatus.COMPLETED
    tools["run_workflow"].invoke({"workflow_id": "wf"})
    assert service.start_run.call_args.kwargs["version_id"] == "v1"
    key = service.start_run.call_args.kwargs["idempotency_key"]
    tools["run_workflow"].invoke({"workflow_id": "wf"})
    assert service.start_run.call_args.kwargs["idempotency_key"] == key
    tools["run_workflow"].invoke({"workflow_id": "wf", "inputs": {"topic": "other"}})
    assert service.start_run.call_args.kwargs["idempotency_key"] != key
    assert refs[-1]["version_id"] == "v1" and refs[-1]["verified"]


def test_managed_external_effect_requires_user_even_for_draft_trial(tmp_path):
    repo, tenancy = DraftStore(), Mock()
    repo.create_run = Mock()
    tenancy.require_project_access.return_value.workspace_id = "ws"
    service = WorkflowService(repo=repo, tenancy=tenancy, audits=Mock(), agent_run_service=None, file_service=None)
    tools = _tools(tmp_path, service)
    new = json.loads(tools["create_workflow_from_template"].invoke({"template_id": "tpl_resource_lease_ip_ban"}))
    assert new["validation"]["valid"]
    response = json.loads(tools["test_workflow"].invoke({"workflow_id": new["workflow_id"]}))
    repo.create_run.assert_not_called()
    assert response["status"] == "error" and "用户" in response["error"]


def _managed_flow(tmp_path, middle, *, inputs=None):
    from packages.platform_core.domain.scope import EffectiveCapabilityEnvelope, ScopeType
    from tests.unit.test_workflow_langgraph_engine import _InMemoryWorkflowRepo

    repo, tenancy, knowledge = _InMemoryWorkflowRepo(), Mock(), Mock()
    tenancy.require_project_access.return_value.workspace_id = "ws"
    knowledge.list_spaces.return_value = [{"space_id": "docs", "visibility": "project", "project_id": "p"}]
    knowledge.bound_project_space_ids.return_value = []
    grant = Mock(return_value=EffectiveCapabilityEnvelope(
        "t", ScopeType.PROJECT, project_id="p", allowed_knowledge_space_ids=frozenset({"docs"}),
        allowed_connector_ids=frozenset(),
    ))
    service = WorkflowService(
        repo=repo, tenancy=tenancy, audits=Mock(), agent_run_service=None, file_service=None,
        knowledge_service=knowledge, dispatch_workflow=Mock(), authorize_group_workflow=grant,
    )
    wf, report = service.create_workflow(CTX, workspace_id="ws", visibility="project", project_id="p", dsl={
        "name": "复核", "inputs": inputs or {},
        "nodes": [{"id": "source", "type": "input"}, {"id": "check", **middle}, {"id": "end", "type": "output"}],
        "edges": [{"source": "source", "target": "check"}, {"source": "check", "target": "end"}],
    })
    assert report.valid, report.issues
    tools = _tools(tmp_path, service, allowed_knowledge_space_ids=("docs",), allowed_connector_ids=())
    return service, tools, wf, grant


def test_group_review_cannot_restore_revoked_executor(tmp_path):
    service, tools, wf, grant = _managed_flow(tmp_path, {"type": "human_review", "review_prompt": "确认？"})
    started = json.loads(tools["test_workflow"].invoke({"workflow_id": wf.workflow_id}))
    assert started["status"] == "WAITING_APPROVAL", started
    rid = started["workflow_run_id"]
    grant.side_effect = AuthorizationError("Executor role revoked")
    resumed = service.respond_human_review(CTX, rid, "check", approved=True, execute_inline=True)
    assert resumed.status == WorkflowRunStatus.FAILED
    assert service._repo.node_runs[rid, "end"].attempt == 0
    _, run, auth = grant.call_args.args
    assert run.workflow_run_id == rid
    assert (auth["parent_run_id"], auth["parent_agent_id"], auth["parent_conversation_id"],
            auth["parent_branch_id"]) == ("run", "bot", "conv", "branch")


def test_group_ready_node_rechecks_knowledge_grant(tmp_path):
    service, tools, wf, grant = _managed_flow(tmp_path, {
        "type": "knowledge", "query": "范围", "knowledge_space_ids": ["docs"],
    })
    service.publish_workflow(CTX, wf.workflow_id)
    started = json.loads(tools["run_workflow"].invoke({"workflow_id": wf.workflow_id}))
    rid = started["workflow_run_id"]
    assert service.plan_next_wave(CTX, rid, advance_controls=True)["ready_nodes"] == ["check"]
    grant.return_value = replace(grant.return_value, allowed_knowledge_space_ids=frozenset())
    result = service.execute_single_node(CTX, rid, "check")
    service._knowledge.index_documents.assert_not_called()
    assert result["status"] == "FAILED"
    assert service.execute_workflow_run(CTX, rid).status == WorkflowRunStatus.FAILED


def test_executor_diagnoses_failed_run_against_its_snapshot_without_exposing_payloads(tmp_path):
    secret = "timeout https://example.test/token"
    service, tools, wf, grant = _managed_flow(tmp_path, {
        "type": "knowledge", "query": "范围", "knowledge_space_ids": ["docs"],
    }, inputs={"topic": {"type": "string", "required": True, "default": secret}})
    version = service.publish_workflow(CTX, wf.workflow_id)
    started = json.loads(tools["run_workflow"].invoke({"workflow_id": wf.workflow_id}))
    rid = started["workflow_run_id"]
    service.plan_next_wave(CTX, rid, advance_controls=True)
    grant.return_value = replace(grant.return_value, allowed_knowledge_space_ids=frozenset())
    service.execute_single_node(CTX, rid, "check")
    run = service.execute_workflow_run(CTX, rid)
    assert run.status == WorkflowRunStatus.FAILED
    latest = service.publish_workflow(CTX, wf.workflow_id)
    repo = service._repo
    repo.runs[rid] = replace(run, outputs={"result": secret}, error_message=secret)
    node = repo.node_runs[rid, "check"]
    repo.node_runs[rid, "check"] = replace(node, output_text=secret, error_message=secret, output_data={"log": secret})
    refs, outcomes = [], []
    tool = _tools(tmp_path, service, on_resource=refs.append, on_outcome=outcomes.append)["diagnose_workflow_run"]
    raw = tool.invoke({"workflow_run_id": rid})
    result = json.loads(raw)
    assert result["version_id"] == version.version_id and result["published_version_id"] == latest.version_id
    assert result["input_contract"] == {"format": "json", "fields": {"topic": {"type": "string", "required": True}}}
    failed, = result["failed_nodes"]
    assert (failed["node_id"], failed["node_type"], failed["status"]) == ("check", "knowledge", "FAILED")
    assert failed["category"] == "knowledge_retrieval" and "知识库" in failed["suggestion"]
    assert "timeout" not in raw and "https://" not in raw and "docs" not in raw
    assert refs == [{"type": "workflow_run", "id": rid, "workflow_id": wf.workflow_id,
                     "version_id": version.version_id, "status": "failed", "verified": False,
                     "action": "located", "node_id": "check"}]
    assert not outcomes
    run.dsl_snapshot["nodes"][0]["id"] = secret
    denied = tool.invoke({"workflow_run_id": rid})
    assert json.loads(denied)["status"] == "error" and secret not in denied and len(refs) == 1


def test_diagnostics_reject_foreign_runs_and_nodes_and_do_not_track_waiting_runs(tmp_path):
    service, tools, wf, _ = _managed_flow(tmp_path, {"type": "human_review", "review_prompt": "确认？"})
    started = json.loads(tools["test_workflow"].invoke({"workflow_id": wf.workflow_id}))
    rid = started["workflow_run_id"]
    refs = []
    tool = _tools(tmp_path, service, on_resource=refs.append)["diagnose_workflow_run"]
    result = json.loads(tool.invoke({"workflow_run_id": rid}))
    assert result["status"] == "WAITING_APPROVAL" and result["failed_nodes"] == []
    repo = service._repo
    run, node = repo.runs[rid], repo.node_runs[rid, "check"]
    denied = json.loads(tool.invoke({"workflow_run_id": "missing"}))
    assert denied["status"] == "error"
    for obj, key, original, changes in [
        (repo.runs, rid, run, {"tenant_id": "other"}),
        (repo.runs, rid, run, {"principal_id": "other"}),
        (repo.runs, rid, run, {"caller_principal_type": "application"}),
        (repo.runs, rid, run, {"workspace_id": "other"}),
        (repo.workflows, wf.workflow_id, wf, {"project_id": "other"}),
        (repo.workflows, wf.workflow_id, wf, {"visibility": "personal"}),
        (repo.node_runs, (rid, "check"), node, {"workflow_run_id": "other"}),
        (repo.node_runs, (rid, "check"), node, {"node_type": "tool"}),
        (repo.node_runs, (rid, "check"), node, {"node_id": "other", "status": WorkflowRunStatus.FAILED}),
    ]:
        obj[key] = replace(original, **changes)
        assert json.loads(tool.invoke({"workflow_run_id": rid})) == denied
        obj[key] = original
    run.dsl_snapshot["metadata"]["execution_auth"]["initiator_principal_id"] = "other"
    assert json.loads(tool.invoke({"workflow_run_id": rid})) == denied
    assert not refs


def test_group_trial_rejects_draft_changed_after_tool_lookup(tmp_path):
    service, tools, wf, _ = _managed_flow(tmp_path, {"type": "human_review", "review_prompt": "确认？"})
    changed = replace(wf, updated_at=wf.updated_at + timedelta(seconds=1))
    service._repo.get_workflow = Mock(side_effect=[wf, changed])
    result = json.loads(tools["test_workflow"].invoke({"workflow_id": wf.workflow_id}))
    assert not service._repo.runs
    assert result["status"] == "error"


def test_group_execution_cannot_fall_back_when_authorization_is_missing(tmp_path):
    service, tools, wf, _ = _managed_flow(tmp_path, {"type": "human_review", "review_prompt": "确认？"})
    service.publish_workflow(CTX, wf.workflow_id)
    started = json.loads(tools["run_workflow"].invoke({"workflow_id": wf.workflow_id}))
    rid = started["workflow_run_id"]
    service._repo.runs[rid].dsl_snapshot["metadata"].pop("execution_auth")
    assert service.plan_next_wave(CTX, rid)["status"] == "FAILED"
    assert service._repo.node_runs[rid, "source"].attempt == 0
