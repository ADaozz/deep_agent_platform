"""Exercise PostgreSQL, live identity, managed runs and group message replay without a model call."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api.composition import PlatformContainer, build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.contracts.runtime import PlatformRunStatus
from packages.platform_core.adapters.models.catalog_factory import PlatformModel
from packages.platform_core.domain.conversations import RunConflictError
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext

pytestmark = pytest.mark.integration


@dataclass
class Team:
    container: PlatformContainer
    client: TestClient
    ctx: TenantContext
    peer: TenantContext
    group: Any
    bot: str
    executor: str
    root: str
    source: str
    deliveries: list[dict]

    def dispatch(self, key, instruction="整理项目文档", **kwargs):
        return self.container.group_service.dispatch_execution(
            self.ctx, self.group.group_id, coordinator_agent_id=self.bot, executor_agent_id=self.executor,
            parent_task_id=self.root, title="整理文档", initial_instruction=instruction, idempotency_key=key, **kwargs,
        )


def _login(client):
    token = client.post("/api/v1/auth/dev-token", json={
        "email": f"coord-{uuid4().hex[:12]}@example.org", "display_name": "测试成员",
    }).json()["access_token"]
    client.headers["Authorization"] = f"Bearer {token}"
    return client.get("/api/v1/me").json()["principal_id"]


@pytest.fixture
def team():
    profile = PlatformModel(
        id="gpt-6.3-astra", model="gpt-6.3-astra", source="openai", base_url="http://127.0.0.1:1",
        credential="unused",
    )
    container = build_container(PlatformSettings(models=(profile,), run_embedded_workflow_worker=False))
    app = create_app(container)
    # Capture the external delivery boundary. These tests assert persisted queue state, not model execution.
    deliveries = []
    container.agent_run_service._dispatch = deliveries.append
    groups = container.group_service
    groups._dispatch_group = lambda ref: None
    try:
        with TestClient(app) as client, TestClient(app) as other:
            pid = _login(client)
            peer = _login(other)
            org = client.post("/api/v1/tenants", json={"name": "协作验证", "slug": f"exec-{uuid4().hex[:10]}"}).json()
            tid = org["tenant_id"]
            client.headers["X-Tenant-Id"] = tid
            assert client.post("/api/v1/tenants/members", json={"principal_id": peer, "role": "member"}).is_success
            ctx = container.identity_service.worker_context(pid, tid)
            peer_ctx = container.identity_service.worker_context(peer, tid)
            group = groups.create_group(ctx, name="项目协作", member_principal_ids=[peer], max_concurrency=2)
            bot = groups.add_agent(ctx, group.group_id, name="统筹", role_description="派发", is_default=True)
            executor = groups.add_agent(ctx, group.group_id, name="文档", role_description="整理")
            posted = groups.post_message(ctx, group.group_id, content="请整理文档")
            root = posted["tasks"][0]["task_id"]
            assert container.groups.claim_queued_task(ctx, root)
            yield Team(container, client, ctx, peer_ctx, group, bot.agent_id, executor.agent_id, root,
                       posted["message"]["node_id"], deliveries)
    finally:
        container.db.dispose()


def test_same_dispatch_converges_and_is_bound_to_its_initiator(team):
    with ThreadPoolExecutor(2) as workers:
        a, b = list(workers.map(team.dispatch, ["one", "one"]))
    assert a["task_id"] == b["task_id"]
    assert a["conversation_id"] == b["conversation_id"]
    assert a["run_id"] == b["run_id"] == team.deliveries[0]["run"]
    assert len(team.deliveries) == 1
    with pytest.raises(RunConflictError):
        team.dispatch("one", instruction="换成发布")
    svc = team.container.agent_run_service
    conv, branches = svc.get_conversation(team.ctx, a["conversation_id"])
    assert conv.workspace_id == team.group.workspace_id
    assert conv.manager_group_id == team.group.group_id and conv.manager_agent_id == team.executor
    assert conv.execution_policy["coordinator_agent_id"] == team.bot
    assert conv.execution_policy["source_message_id"] == team.source
    assert conv.execution_policy["allowed_connector_ids"] == []
    assert branches[0].branch_id == a["branch_id"]
    assert [m.content for m in svc.list_messages(team.ctx, a["branch_id"])] == ["整理项目文档"]
    assert svc.get_run(team.ctx, a["run_id"]).status == PlatformRunStatus.QUEUED
    with pytest.raises((AuthorizationError, ResourceNotFoundError)):
        svc.get_conversation(team.peer, conv.conversation_id)
    assert team.container.group_service.list_managed_sessions(team.peer, team.group.group_id) == []
    with pytest.raises((AuthorizationError, ResourceNotFoundError)):
        team.container.group_service.dispatch_execution(
            team.peer, team.group.group_id, coordinator_agent_id=team.bot, executor_agent_id=team.executor,
            parent_task_id=team.root, title="其他任务", initial_instruction="私人数据",
        )


def test_control_version_fences_handover_and_same_session_followup(team, tmp_path):
    a = team.dispatch("original")
    svc = team.container.agent_run_service
    groups = team.container.group_service
    cid, gid, rid = a["conversation_id"], team.group.group_id, a["run_id"]
    args = {"expected_agent_id": team.bot, "parent_task_id": team.root, "expected_run_id": rid, "as_agent": True}
    tenant = team.ctx
    running = team.container.runs.update_run_state(tenant, rid, status=PlatformRunStatus.RUNNING)
    assert running
    conv, branches = svc.get_conversation(tenant, cid)
    _, _, check = svc.executor_tools(tenant, running, conv, branches[0], tmp_path, ())
    check("run_workflow")
    groups.instruct_managed_session(tenant, gid, cid, instruction="只保留草稿", expected_version=1, draft_only=True, **args)
    with pytest.raises(AuthorizationError):
        check("run_workflow")
    check("patch_workflow")
    assert len(team.container.runs.controls(tenant, rid)) == 1
    assert svc.takeover_conversation(tenant, cid, expected_version=1).control_version == 2
    with pytest.raises(RunConflictError):
        groups.control_managed_session(tenant, gid, cid, action="cancel", expected_version=2, **args)
    assert svc.redelegate_conversation(tenant, cid, expected_version=2).control_version == 3
    with pytest.raises(RunConflictError):
        groups.instruct_managed_session(tenant, gid, cid, instruction="过期指令", expected_version=1, **args)
    # An undelivered command accepted before the handover must also be fenced.
    assert team.container.runs.controls(tenant, rid) == []
    team.container.runs.update_run_state(tenant, rid, status=PlatformRunStatus.COMPLETED, completed=True)
    followup = groups.instruct_managed_session(tenant, gid, cid, instruction="继续修改", expected_version=3, **args)
    assert followup["conversation_id"] == cid and followup["run_id"] != rid
    assert len(svc.list_runs_for_branch(tenant, a["branch_id"])) == 2
    assert [m.content for m in svc.list_messages(tenant, a["branch_id"])] == ["整理项目文档", "继续修改"]


def test_executor_produces_a_real_draft_and_refuses_stale_edits(team, tmp_path):
    import json

    result = team.dispatch("approval", "创建三级审批流程")
    c, ctx = team.container, team.ctx
    service = c.agent_run_service
    run = c.runs.update_run_state(ctx, result["run_id"], status=PlatformRunStatus.RUNNING)
    conv, branches = service.get_conversation(ctx, result["conversation_id"])
    assert run.skill_versions == {}
    scope, providers, require_active = service.executor_tools(ctx, run, conv, branches[0], tmp_path, ())
    assert scope.execution_role == "session_executor"
    assert not scope.memory_policy.base_library_search
    tools = {tool.name: tool for provider in providers for tool in provider.build_tools(scope, None)}
    assert {"create_workflow_from_template", "inspect_current_group"} <= tools.keys()
    assert not {"publish_workflow", "respond_workflow_human_review", "create_managed_session"} & tools.keys()
    assert "create_workflow_draft" in {
        item["id"] for item in c.group_service.discover_platform_capabilities(ctx, team.group.group_id, team.bot)
    }
    created = json.loads(tools["create_workflow_from_template"].invoke({"template_id": "tpl_sequential_approval"}))
    assert created.get("workflow_id"), created
    wid = created["workflow_id"]
    original = c.workflow_service.get_workflow(ctx, wid)
    assert sum(n["type"] == "human_review" for n in original.draft_dsl["nodes"]) == 3
    assert all(n["type"] != "condition" for n in original.draft_dsl["nodes"])
    assert json.loads(tools["validate_workflow"].invoke({"workflow_id": wid}))["valid"]
    _seal(team)
    _finish(team, result, PlatformRunStatus.COMPLETED)
    group_id = team.group.group_id
    report = c.group_service.list_messages(ctx, group_id)[-1]
    workflow_block, = report["blocks"]
    assert workflow_block["resource"]["id"] == wid and workflow_block["status"] == "draft"
    assert "草稿" in report["content"] and "校验" in report["content"]
    shared = c.group_service._messages.shared_history(ctx, team.group, limit=10)
    assert "草稿" not in shared[-1]["content"] and "blocks" not in shared[-1]
    public = c.group_service.list_messages(team.peer, group_id)[-1]
    assert public["blocks"] == [] and wid not in str(public) and original.name not in str(public)
    editor, branch = c.workflow_service.ensure_workspace_conversation(ctx, wid)
    assert editor != conv.conversation_id and editor != team.group.conversation_id
    assert c.workflow_service.get_workflow(ctx, wid).updated_at == original.updated_at
    assert c.workflow_service.ensure_workspace_conversation(ctx, wid) == (editor, branch)
    _next_turn(team, "改成二级审批")
    edit = c.group_service.instruct_managed_session(
        ctx, group_id, conv.conversation_id, instruction="改成二级审批", expected_agent_id=team.bot,
        parent_task_id=team.root, as_agent=True, expected_version=1, expected_run_id=result["run_id"],
    )
    assert edit["conversation_id"] == result["conversation_id"] and edit["run_id"] != result["run_id"]
    run = c.runs.update_run_state(ctx, edit["run_id"], status=PlatformRunStatus.RUNNING)
    scope, providers, require_active = service.executor_tools(ctx, run, conv, branches[0], tmp_path, ())
    tools = {tool.name: tool for provider in providers for tool in provider.build_tools(scope, None)}
    inspected = json.loads(tools["inspect_workflow"].invoke({"workflow_id": wid}))
    patch = {"workflow_id": wid, "expected_updated_at": inspected["updated_at"], "operations": [
        {"op": "set_metadata", "name": "二级领导审批"},
        {"op": "remove_node", "node_id": "rev_3"},
        {"op": "add_edge", "source": "rev_2", "target": "out_ok", "condition_label": "approved"},
    ]}
    edited = json.loads(tools["patch_workflow"].invoke(patch))
    assert edited.get("workflow_id") == wid, edited
    assert json.loads(tools["patch_workflow"].invoke(patch))["status"] == "error"
    assert json.loads(tools["validate_workflow"].invoke({"workflow_id": wid}))["valid"]
    latest = c.workflow_service.get_workflow(ctx, wid)
    assert sum(n["type"] == "human_review" for n in latest.draft_dsl["nodes"]) == 2
    assert latest.published_version_id is None
    assert latest.name == "二级领导审批"
    assert {e["source"] for e in latest.draft_dsl["edges"] if e["target"] == "out_rej"} == {"rev_1", "rev_2"}
    saved = c.groups.get_task(ctx, edit["task_id"])
    assert [ref["id"] for ref in saved.payload["resources"].values()] == [wid]
    assert all(ref["verified"] for ref in saved.payload["resources"].values())
    c.group_service.update_agent(ctx, team.group.group_id, team.executor, enabled=False)
    with pytest.raises(AuthorizationError):
        require_active("read_file")
    assert json.loads(tools["inspect_workflow"].invoke({"workflow_id": wid}))["status"] == "error"
    c.workflow_service.archive_workflow(ctx, wid)
    old = next(m for m in c.group_service.list_messages(ctx, group_id) if m["node_id"] == report["node_id"])
    assert old["blocks"] == [{"type": "error", "title": "资源不可用", "block_id": workflow_block["block_id"]}]
    url = f"/api/v1/groups/{group_id}/messages/{report['node_id']}/blocks/{workflow_block['block_id']}"
    assert team.client.get(url).status_code == 404


def _seal(team):
    groups, ctx = team.container.group_service, team.ctx
    agent = team.container.groups.get_agent(ctx, team.bot)
    task = team.container.groups.get_task(ctx, team.root)
    groups.executions.acknowledge(ctx, team.group, agent, task, run_id=None, reply_to=team.source)
    return groups.list_messages(ctx, team.group.group_id)[-1]


def _finish(team, work, status, *, output=""):
    c, ctx = team.container, team.ctx
    run = c.runs.update_run_state(ctx, work["run_id"], status=status, output_text=output, completed=True)
    assert run
    conv, _ = c.agent_run_service.get_conversation(ctx, work["conversation_id"])
    c.agent_run_service._sync_managed_session_state(ctx, conv, status=status, run_id=run.run_id)


def test_durable_plan_gates_dependencies_recovers_report_and_projects_only_for_owner(team, monkeypatch):
    import json

    groups, ctx, gid = team.container.group_service, team.ctx, team.group.group_id
    first, second = team.dispatch("A", expected_output="analysis"), team.dispatch("B", "检查工作流")
    third = team.dispatch("C", "汇总文档", expected_output="analysis", depends_on_task_ids=[first["task_id"]])
    assert first["run_id"] and second["run_id"] and not third["run_id"]
    assert not any(t["task_id"] == first["task_id"] for t in groups.list_tasks_enriched(team.peer, gid)[0])
    with pytest.raises(ResourceNotFoundError):
        groups.get_task_trace(team.peer, gid, second["task_id"])
    ack = _seal(team)
    assert ack["schema_version"] == 1
    block, = ack["blocks"]
    assert block["type"] == "task_group" and len(block["items"]) == 3
    item = block["items"][0]
    assert item["resource"]["id"] == first["conversation_id"]
    endpoint = f"/api/v1/groups/{gid}/messages/{ack['node_id']}/blocks/"
    assert team.client.get(endpoint + item["block_id"]).json()["task_id"] == first["task_id"]
    assert team.client.get(endpoint + "unknown").status_code == 404
    _finish(team, second, PlatformRunStatus.FAILED)
    assert len(team.deliveries) == 2
    _finish(team, first, PlatformRunStatus.COMPLETED, output="私密结论")
    assert len(team.deliveries) == 3
    third["run_id"] = team.deliveries[-1]["run"]
    assert "私密结论" in team.container.runs.get_run(ctx, third["run_id"]).prompt_text
    assert len(groups.list_messages(ctx, gid)) == 2
    original = team.container.groups.append_message
    with monkeypatch.context() as patch:
        def offline(*args, **kwargs):
            raise OSError("reporter unavailable")
        patch.setattr(team.container.groups, "append_message", offline)
        _finish(team, third, PlatformRunStatus.COMPLETED, output="私密结论")
        assert len(groups.list_messages(ctx, gid)) == 2
    assert team.container.groups.append_message == original
    # Two independent consumers, no in-memory state from the failing callback.
    from packages.platform_core.application.group_execution import GroupExecutionService
    with ThreadPoolExecutor(2) as workers:
        list(workers.map(lambda _: GroupExecutionService(groups, groups.execution_store).reconcile(ctx), range(2)))
    messages = groups.list_messages(ctx, gid)
    assert len(messages) == 3 and "失败" in messages[-1]["content"]
    assert messages[-1]["sender_id"] == team.bot and "私密结论" not in json.dumps(messages, ensure_ascii=False)
    assert [b["status"] for b in messages[1]["blocks"][0]["items"]] == ["analysis_ready", "failed", "analysis_ready"]
    assert len(team.deliveries) == 3
    peer = groups.list_messages(team.peer, gid)
    assert len(peer) == 3
    assert first["conversation_id"] not in json.dumps(peer) and first["task_id"] not in json.dumps(peer)
    assert not peer[1]["blocks"]


def test_cancelled_task_blocks_all_followup_dispatch(team):
    first = team.dispatch("A")
    dependent = team.dispatch("B", depends_on_task_ids=[first["task_id"]])
    _seal(team)
    _finish(team, first, PlatformRunStatus.CANCELLED)
    team.container.group_service.executions.reconcile(team.ctx)
    saved = team.container.groups.get_task(team.ctx, dependent["task_id"])
    assert saved.status == "CANCELLED" and not saved.run_id
    assert len(team.deliveries) == 1


def test_group_transcript_never_becomes_a_private_executor(team):
    response = team.client.post(f"/api/v1/branches/{team.group.default_branch_id}/runs", json={"prompt": "执行"})
    assert response.status_code in {403, 404}
    assert not team.deliveries


def test_manual_creation_has_a_fixed_ceiling_and_cannot_be_taken_by_a_peer(team):
    ctx, gid = team.ctx, team.group.group_id
    groups = team.container.group_service
    details = {"agent_id": team.executor, "title": "同名会话", "idempotency_key": "manual"}
    session = groups.create_managed_session(ctx, gid, **details)
    cid = session["conversation_id"]
    conv, _ = team.container.agent_run_service.get_conversation(ctx, cid)
    assert conv.execution_policy["initiator_principal_id"] == ctx.principal_id
    assert conv.execution_policy["allowed_skill_ids"] == []
    assert groups.create_managed_session(ctx, gid, **details)["conversation_id"] == cid
    with pytest.raises(RunConflictError):
        groups.create_managed_session(ctx, gid, **details, initial_instruction="变更请求")
    with pytest.raises((AuthorizationError, ResourceNotFoundError)):
        team.container.agent_run_service.takeover_conversation(team.peer, cid, expected_version=1)
    assert team.client.post(f"/api/v1/conversations/{cid}/takeover", json={}).status_code == 422


def test_handover_fences_scheduled_resume_and_late_callback(team):
    item = team.dispatch("pause")
    c, ctx, rid, cid = team.container, team.ctx, item["run_id"], item["conversation_id"]
    c.runs.update_run_state(ctx, rid, status=PlatformRunStatus.PAUSED)
    args = {"expected_agent_id": team.bot, "parent_task_id": team.root, "expected_run_id": rid, "as_agent": True, "expected_version": 1}
    c.group_service.control_managed_session(ctx, team.group.group_id, cid, action="resume", **args)
    assert c.runs.get_run(ctx, rid).status == PlatformRunStatus.RECOVERING
    svc = c.agent_run_service
    svc.takeover_conversation(ctx, cid, expected_version=1)
    assert c.runs.get_run(ctx, rid).status == PlatformRunStatus.PAUSED
    assert team.client.post(f"/api/v1/runs/{rid}/commands", json={
        "command_type": "continue", "idempotency_key": "unversioned",
    }).status_code == 409
    assert team.client.post(f"/api/v1/runs/{rid}/commands", json={
        "command_type": "cancel", "idempotency_key": "current", "expected_version": 2,
    }).status_code == 202
    next_run = svc.start_run(ctx, branch_id=item["branch_id"], prompt="新要求", expected_version=2)
    conv, _ = svc.get_conversation(ctx, cid)
    svc._sync_managed_session_state(ctx, conv, status=PlatformRunStatus.CANCELLED, run_id=rid)
    assert svc.get_conversation(ctx, cid)[0].session_status == "running"
    assert c.runs.get_run(ctx, next_run.run_id).status == PlatformRunStatus.QUEUED


def _expired_connection(team):
    from packages.platform_core.domain.connectors import (
        ConnectionStatus,
        ConnectorAuthType,
        ConnectorScope,
        ConnectorTransport,
    )

    c, ctx, gid = team.container, team.ctx, team.group.group_id
    connectors = c.connector_service
    definition = connectors.create_definition(
        ctx, scope=ConnectorScope.ORGANIZATION, slug="reports", display_name="报告服务",
        transport=ConnectorTransport.HTTP_API, auth_type=ConnectorAuthType.API_KEY,
        endpoint_url="https://example.org/reports",
    )
    installation = connectors.create_installation(
        ctx, definition_id=definition.definition_id, scope=ConnectorScope.ORGANIZATION,
    )
    iid = installation.installation_id
    connection = connectors.connect_personal(ctx, installation_id=iid, secret_payload={"api_key": uuid4().hex})
    c.group_service.update_agent(ctx, gid, team.executor, connector_ids=[iid])
    connectors.mark_connection_status(ctx, connection.connection_id, status=ConnectionStatus.EXPIRED)
    return iid, connection


def test_connector_auth_is_owner_only_and_resumes_original_run_after_reauthorization(team):
    from contextlib import nullcontext

    c, ctx, gid = team.container, team.ctx, team.group.group_id
    connectors = c.connector_service
    iid, connection = _expired_connection(team)
    with pytest.raises(AuthorizationError):
        team.dispatch("forged", required_connector_id="outside")
    work = team.dispatch("reports", "查阅报告", required_connector_id=iid)
    _seal(team)
    svc = c.agent_run_service
    svc.execute_turn(ctx, team.deliveries[0], lambda _: nullcontext())
    rid = work["run_id"]
    wait = svc.get_run(ctx, rid)
    assert wait.status == PlatformRunStatus.WAITING_INPUT
    assert wait.pending_interaction["kind"] == "connector_auth"
    assert wait.pending_interaction["installation_id"] == iid
    message = c.group_service.list_messages(ctx, gid)[-1]
    assert message["blocks"][0]["status"] == "waiting_authorization"
    item = next(i for i in c.attention_service.list_items(ctx) if i.run_id == rid and i.type == "connector_auth")
    entry = message["blocks"][1]
    assert entry["type"] == "attention" and entry["resource"]["id"] == item.id
    assert c.group_service.blocks.resolve(ctx, gid, message["node_id"], entry["block_id"]) == entry
    assert c.group_service.list_messages(team.peer, gid)[-1]["blocks"] == []
    assert not any(i.run_id == rid for i in c.attention_service.list_items(team.peer))
    cid = work["conversation_id"]
    url = f"/api/v1/groups/{gid}/sessions/{cid}/control"
    resume = {"action": "resume", "expected_version": 1, "expected_run_id": rid, "idempotency_key": "before"}
    assert team.client.post(url, json=resume).status_code in {403, 409}
    assert team.client.post(f"/api/v1/runs/{rid}/human-input", json={"values": {}, "expected_version": 1}).status_code == 409
    assert len(team.deliveries) == 1
    connectors.connect_personal(ctx, installation_id=iid, credential_id=connection.credential_id)
    resume["idempotency_key"] = "connected"
    response = team.client.post(url, json=resume)
    assert response.is_success and response.json()["run_id"] == rid
    assert svc.get_run(ctx, rid).status == PlatformRunStatus.RECOVERING
    assert len(c.group_service.list_messages(ctx, gid)[-1]["blocks"]) == 1
    with pytest.raises(ResourceNotFoundError):
        c.group_service.blocks.resolve(ctx, gid, message["node_id"], entry["block_id"])
    replay = team.client.post(url, json=resume)
    assert replay.is_success and replay.json()["command_id"] == response.json()["command_id"]
    assert team.client.post(url, json={**resume, "idempotency_key": "different"}).status_code == 409
    assert [d["run"] for d in team.deliveries] == [rid, rid]
    assert len(svc.list_messages(ctx, work["branch_id"])) == 1


def _next_turn(team, content):
    c = team.container
    sent = c.group_service.post_message(team.ctx, team.group.group_id, content=content)
    team.source = sent["message"]["node_id"]
    team.root = sent["tasks"][0]["task_id"]
    return c.groups.claim_queued_task(team.ctx, team.root)


def test_coordinator_lookup_replays_only_trusted_live_resource_ids(team):
    from dataclasses import replace

    from packages.platform_core.application.agent_groups import CoordinatorReceipt
    from packages.platform_core.domain.group_execution import check_plan

    c, ctx, group = team.container, team.ctx, team.group
    service = c.group_service
    work = team.dispatch("audit")
    _seal(team)
    _finish(team, work, PlatformRunStatus.COMPLETED, output="内部答复")
    root = _next_turn(team, "查执行进度")
    bot = c.groups.get_agent(ctx, team.bot)
    sessions = service.list_managed_sessions(ctx, group.group_id, coordinator_agent_id=team.bot)
    receipt = CoordinatorReceipt.from_result("list_managed_sessions", sessions)
    rejected = CoordinatorReceipt.from_result("inspect_managed_session", {"conversation_id": "unbound"})
    descriptors = service.blocks.locators(ctx, group, root, [receipt, rejected, receipt])
    assert len(descriptors) == 1
    assert "title" not in str(descriptors) and "内部答复" not in str(descriptors)
    saved, _, _ = service._messages.append(
        ctx, group, bot, "查询完成", task_id=root.task_id, reply_to=team.source, blocks=descriptors,
    )
    entry = service.list_messages(ctx, group.group_id)[-1]
    block, = entry["blocks"]
    assert block["type"] == "conversation" and block["status"] == "completed"
    assert block["resource"]["id"] == work["conversation_id"]
    assert block["resource"]["branch_id"] == work["branch_id"]
    assert service.list_messages(team.peer, group.group_id)[-1]["blocks"] == []
    with pytest.raises(ResourceNotFoundError):
        service.blocks.resolve(team.peer, group.group_id, saved.node_id, block["block_id"])
    with pytest.raises(RunConflictError):
        check_plan(group, replace(root, payload={}), [], c.groups.get_task(ctx, work["task_id"]))


def test_waiting_approval_cancellation_closes_only_this_run(team):
    work = team.dispatch("wait-approval")
    _seal(team)
    c, ctx = team.container, team.ctx
    c.runs.update_run_state(ctx, work["run_id"], status=PlatformRunStatus.WAITING_APPROVAL)
    c.group_service.control_managed_session(
        ctx, team.group.group_id, work["conversation_id"], action="cancel", as_agent=False, expected_version=1,
        expected_run_id=work["run_id"], idempotency_key="cancel",
    )
    assert c.runs.get_run(ctx, work["run_id"]).status == PlatformRunStatus.CANCELLED
    assert c.groups.get_task(ctx, work["task_id"]).status == "CANCELLED"


def test_success_prose_cannot_unblock_resource_dependency_or_claim_success(team):
    first = team.dispatch("no-proof", instruction="生成真实报告")
    downstream = team.dispatch("dependent", depends_on_task_ids=[first["task_id"]])
    _seal(team)
    _finish(team, first, PlatformRunStatus.COMPLETED, output="已经生成报告，file_secret 已完成。")
    c, ctx = team.container, team.ctx
    task = c.groups.get_task(ctx, first["task_id"])
    assert not task.payload["valid_output"]
    assert c.groups.get_task(ctx, downstream["task_id"]).status == "CANCELLED"
    messages = c.group_service.list_messages(ctx, team.group.group_id)
    assert len(messages) == 3 and not messages[-1]["blocks"]
    assert messages[1]["blocks"][0]["items"][0]["status"] == "unverified"
    assert "待核实" in messages[-1]["content"] and "file_secret" not in str(messages)
    assert len(team.deliveries) == 1


def test_control_intent_names_the_expected_run_as_well_as_controller(team):
    work = team.dispatch("first")
    queued = team.dispatch("blocked", depends_on_task_ids=[work["task_id"]])
    cid, gid = work["conversation_id"], team.group.group_id
    api = team.client
    data = api.get(f"/api/v1/conversations/{cid}").json()
    assert data["latest_run_id"] == work["run_id"] and data["task_id"] == work["task_id"]
    waiting = api.get(f"/api/v1/conversations/{queued['conversation_id']}").json()
    assert waiting["latest_run_id"] is None and waiting["session_status"] == "queued"
    args = {"expected_version": 1, "action": "cancel", "idempotency_key": "cancel"}
    url = f"/api/v1/groups/{gid}/sessions/{cid}/control"
    assert api.post(url, json=args).status_code == 422
    assert api.post(url, json={**args, "expected_run_id": "run_expired"}).status_code == 409
    assert team.container.runs.get_run(team.ctx, work["run_id"]).status == PlatformRunStatus.QUEUED
    waiting_url = f"/api/v1/groups/{gid}/sessions/{queued['conversation_id']}/control"
    pending = {**args, "expected_run_id": None}
    assert api.post(waiting_url, json=pending).status_code == 422
    assert api.post(waiting_url, json={**pending, "expected_task_id": "gtk_expired"}).status_code == 409
    valid = {**pending, "expected_task_id": queued["task_id"]}
    assert api.post(waiting_url, json=valid).status_code == 202
    assert api.post(waiting_url, json=valid).status_code == 202
    assert len(team.deliveries) == 1


def test_promotion_never_widens_an_existing_assignment(team, tmp_path):
    from packages.platform_core.domain.tenancy import ProjectRole

    c, initiator, owner = team.container, team.peer, team.ctx
    tenancy, groups = c.tenancy_service, c.group_service
    workspace = tenancy.create_team_workspace(owner, name="项目工作区")
    project = tenancy.create_project(owner, workspace_id=workspace.workspace_id, name="权限边界")
    member = {"project_id": project.project_id, "target_principal_id": initiator.principal_id}
    tenancy.add_project_member(owner, role=ProjectRole.EDITOR, **member)
    group = groups.create_group(owner, name="项目组", project_id=project.project_id, member_principal_ids=[initiator.principal_id])
    bot = groups.add_agent(owner, group.group_id, name="规划", role_description="协调", is_default=True)
    role = groups.add_agent(owner, group.group_id, name="执行", role_description="整理")
    root = groups.post_message(initiator, group.group_id, content="整理资料")["tasks"][0]["task_id"]
    assert c.groups.claim_queued_task(initiator, root)
    assigned = groups.dispatch_execution(
        initiator, group.group_id, coordinator_agent_id=bot.agent_id, executor_agent_id=role.agent_id,
        parent_task_id=root, title="资料盘点", initial_instruction="查看项目资料",
    )
    tenancy.update_project_member_role(owner, role=ProjectRole.PROJECT_ADMIN, **member)
    run = c.runs.update_run_state(initiator, assigned["run_id"], status=PlatformRunStatus.RUNNING)
    conv, branches = c.agent_run_service.get_conversation(initiator, assigned["conversation_id"])
    scope, providers, require_live = c.agent_run_service.executor_tools(initiator, run, conv, branches[0], tmp_path, ())
    operations = {tool.name: tool for provider in providers for tool in provider.build_tools(scope, None)}
    assert operations["get_current_project"].invoke({})["project_id"] == project.project_id
    assert not {"update_current_project", "create_project_knowledge_space", "create_project"} & operations.keys()
    with pytest.raises(AuthorizationError):
        require_live("update_current_project")
    lineage = c.agent_run_service.list_messages(initiator, assigned["branch_id"])
    fork = c.agent_run_service.fork_branch(initiator, assigned["branch_id"], lineage[0].node_id, "分支探索")
    assert fork.parent_branch_id == assigned["branch_id"]
    tenancy.update_project_member_role(owner, role=ProjectRole.VIEWER, **member)
    with pytest.raises(AuthorizationError):
        require_live("read_file")
    assert conv.conversation_id in {r.conversation_id for r in c.agent_run_service.list_conversations(initiator, include_managed=True)}
    tenancy.remove_project_member(owner, **member)
    assert conv.conversation_id not in {r.conversation_id for r in c.agent_run_service.list_conversations(initiator, include_managed=True)}


def test_lost_worker_does_not_release_dependents_or_block_another_assignment(team):
    c, ctx, gid = team.container, team.ctx, team.group.group_id
    first, active = team.dispatch("lost"), team.dispatch("still-running")
    dependent = team.dispatch("blocked", depends_on_task_ids=[first["task_id"]])
    independent = team.dispatch("next")
    _seal(team)
    assert not independent["run_id"] and len(team.deliveries) == 2
    old = c.runs.get_run(ctx, first["run_id"])
    c.runs.update_run_state(ctx, first["run_id"], status=PlatformRunStatus.RUNNING, started=True)
    assert c.runs.quarantine(ctx, old.run_id, old.updated_at.isoformat())
    c.group_service.executions.reconcile(ctx)
    assert c.runs.get_run(ctx, old.run_id).status == PlatformRunStatus.CLEANUP_PENDING
    assert c.groups.get_task(ctx, dependent["task_id"]).status == "CANCELLED"
    assert c.groups.get_task(ctx, independent["task_id"]).run_id
    assert c.groups.get_task(ctx, active["task_id"]).status == "RUNNING"
    assert len(team.deliveries) == 3
    item = c.group_service.list_messages(ctx, gid)[1]["blocks"][0]["items"][0]
    assert item["status"] == "unverified"
    assert any(i.run_id == old.run_id for i in c.attention_service.list_items(ctx))


def test_a_successful_lookup_is_not_evidence_of_a_new_resource(team, tmp_path):
    item = team.dispatch("fetch")
    c, ctx = team.container, team.ctx
    run = c.runs.update_run_state(ctx, item["run_id"], status=PlatformRunStatus.RUNNING)
    conv, branches = c.agent_run_service.get_conversation(ctx, item["conversation_id"])
    scope, providers, guard = c.agent_run_service.executor_tools(ctx, run, conv, branches[0], tmp_path, ())
    ops = {t.name: t for p in providers for t in p.build_tools(scope, None)}
    guard("inspect_current_group")
    assert ops["inspect_current_group"].invoke({})["group_id"] == team.group.group_id
    _seal(team)
    _finish(team, item, PlatformRunStatus.COMPLETED, output="已创建报告")
    task = c.groups.get_task(ctx, item["task_id"])
    assert not task.payload["valid_output"] and task.payload["result"]["status"] == "unverified"
    assert task.payload["operations_started"]


def _executor_tools(team, work, tmp_path):
    c, ctx = team.container, team.ctx
    run = c.runs.update_run_state(ctx, work["run_id"], status=PlatformRunStatus.RUNNING)
    conv, branches = c.agent_run_service.get_conversation(ctx, work["conversation_id"])
    branch = next(b for b in branches if b.branch_id == run.branch_id)
    scope, providers, guard = c.agent_run_service.executor_tools(ctx, run, conv, branch, tmp_path, ())
    tools = {tool.name: tool for provider in providers for tool in provider.build_tools(scope, None)}

    def call(name, /, **params):
        guard(name)
        return tools[name].invoke(params)

    return call


@pytest.mark.parametrize("origin", ("group", "session"))
def test_stop_after_executor_returns_still_cancels_only_its_waiting_workflow(team, tmp_path, origin):
    import json

    c, ctx, gid = team.container, team.ctx, team.group.group_id
    work = team.dispatch("approval-trial", "审批工作流试运行", expected_output="workflow_run")
    dependent = team.dispatch("after-approval", depends_on_task_ids=[work["task_id"]])
    call = _executor_tools(team, work, tmp_path)
    create = json.loads(call("create_workflow_from_template", template_id="tpl_sequential_approval"))
    trial = json.loads(call("test_workflow", workflow_id=create["workflow_id"], inputs={"title": "甲", "reason": "试运行"}))
    assert trial.get("status") == "WAITING_APPROVAL", trial
    wid = trial["workflow_run_id"]
    _seal(team)
    _finish(team, work, PlatformRunStatus.COMPLETED)
    assert c.groups.get_task(ctx, work["task_id"]).status == "RUNNING"
    assert c.group_service.sessions.position(ctx, work["conversation_id"])["session_status"] == "waiting"
    messages = c.group_service.list_messages(ctx, gid)
    assert len(messages) == 2 and messages[1]["blocks"][0]["items"][0]["status"] == "waiting_approval"
    assert messages[1]["blocks"][1]["resource"]["node_id"] == "rev_1"
    if origin == "group":
        c.group_service.stop_active_tasks(ctx, gid)
    else:
        args = {"action": "cancel", "as_agent": False, "expected_version": 1, "expected_run_id": work["run_id"],
                "idempotency_key": "cancel-external"}
        assert c.group_service.control_managed_session(ctx, gid, work["conversation_id"], **args)["status"] == "CANCELLED"
        assert c.group_service.control_managed_session(ctx, gid, work["conversation_id"], **args)["status"] == "CANCELLED"
    c.group_service.executions.reconcile(ctx)
    assert c.workflow_service.get_run(ctx, wid).status.value == "CANCELLED"
    assert c.groups.get_task(ctx, work["task_id"]).status == "CANCELLED"
    assert c.groups.get_task(ctx, dependent["task_id"]).status == "CANCELLED"
    assert len(team.deliveries) == 1
    assert len(c.group_service.list_messages(ctx, gid)) == 3
    assert messages[1]["blocks"][1]["resource"]["id"] == wid
    assert not c.group_service.list_messages(team.peer, gid)[1]["blocks"]


def test_organization_group_has_a_shared_workspace_and_project_creation_is_idempotent(team, tmp_path):
    c, ctx = team.container, team.ctx
    work = team.dispatch("new-project", "在当前组织创建空项目", expected_output="project")
    call = _executor_tools(team, work, tmp_path)
    created = call("create_project", name="周报", idempotency_key="weekly")
    assert created["project_id"] == call("create_project", name="周报", idempotency_key="weekly")["project_id"]
    assert call("create_project", name="换名", idempotency_key="weekly")["status"] == "error"
    project = c.tenancy_service.get_project(ctx, created["project_id"])
    assert project.workspace_id == team.group.workspace_id
    assert c.tenancy_service.get_workspace(team.peer, team.group.workspace_id).kind.value == "team"
    with pytest.raises((AuthorizationError, ResourceNotFoundError)):
        c.tenancy_service.get_project(team.peer, created["project_id"])
    private = next(w for w in c.tenancy_service.list_workspaces(ctx) if w.kind.value == "personal")
    with pytest.raises(AuthorizationError):
        c.group_service.create_group(ctx, name="禁止混用", scope="organization", workspace_id=private.workspace_id)


def test_conversation_inventory_uses_associations_even_when_titles_collide(team):
    c, ctx = team.container, team.ctx
    sessions, service = c.agent_run_service, c.workflow_service
    from packages.platform_core.domain.workflow_templates import get_workflow_template

    wf, _ = service.create_workflow(
        ctx, workspace_id=team.group.workspace_id, visibility="tenant",
        dsl=get_workflow_template("tpl_sequential_approval")["dsl"],
    )
    editor, _ = service.ensure_workspace_conversation(ctx, wf.workflow_id)
    ordinary, _ = sessions.create_conversation(ctx, workspace_id=team.group.workspace_id, title=f"工作流 · {wf.name}")
    sessions.update_conversation(ctx, editor, title="用户重命名")
    ids = {item.conversation_id for item in sessions.list_conversations(ctx)}
    assert ordinary.conversation_id in ids and editor not in ids and team.group.conversation_id not in ids


def test_project_documents_use_the_live_shared_index_and_project_access(team, tmp_path):
    from dataclasses import replace

    c, ctx = team.container, team.ctx
    knowledge, groups = c.knowledge_service, c.group_service
    project = c.tenancy_service.create_project(ctx, workspace_id=team.group.workspace_id, name="交付")
    spaces = [
        knowledge.create_space(ctx, "需求", visibility="project", project_id=project.project_id)["space_id"],
        knowledge.create_space(ctx, "指标", visibility="tenant")["space_id"],
    ]
    source = "验收要求：对账结果按周归档。"
    file_id = knowledge.upload(ctx, spaces[0], team.group.workspace_id, "需求.md", source.encode())["file_id"]
    knowledge.index_file(ctx, file_id)
    group = groups.create_group(ctx, name="项目需求", project_id=project.project_id, knowledge_space_ids=spaces)
    bot = groups.add_agent(ctx, group.group_id, name="统筹", role_description="协调", is_default=True)
    role = groups.add_agent(ctx, group.group_id, name="执行", role_description="分析")
    root = groups.post_message(ctx, group.group_id, content="核对需求")["tasks"][0]["task_id"]
    assert c.groups.claim_queued_task(ctx, root)
    project_team = replace(team, group=group, bot=bot.agent_id, executor=role.agent_id, root=root,
                           source=c.groups.get_task(ctx, root).trigger_message_id)
    task = project_team.dispatch("analysis", expected_output="analysis")
    call = _executor_tools(project_team, task, tmp_path)
    document, = call("list_knowledge_documents", space_id=spaces[0])["documents"]
    assert document["indexed"] and document["file_id"] == file_id
    page = call("read_knowledge_document", space_id=spaces[0], file_id=file_id, version_id=document["version_id"])
    assert source in page["passages"][0]["text"]
    assert call("list_knowledge_documents", space_id=spaces[1])["documents"] == []
    _seal(project_team)
    _finish(project_team, task, PlatformRunStatus.COMPLETED, output="每周归档")
    blocks = groups.list_messages(ctx, group.group_id)[-1]["blocks"]
    assert {b["resource"]["id"] for b in blocks} == set(spaces)
    groups.update_group(ctx, group.group_id, knowledge_space_ids=[])
    hidden = groups.list_messages(ctx, group.group_id)[-1]
    assert "每周归档" not in str(hidden)
    assert all(b["type"] == "error" and "resource" not in b for b in hidden["blocks"])

def test_upstream_text_is_not_sent_after_the_source_space_is_unbound(team):
    c, ctx = team.container, team.ctx
    knowledge, groups = c.knowledge_service, c.group_service
    original = knowledge.create_space(ctx, "原始授权", visibility="tenant")
    groups.update_group(ctx, team.group.group_id, knowledge_space_ids=[original["space_id"]])
    work = team.dispatch("first", expected_output="analysis")
    dependent = team.dispatch("summarize", depends_on_task_ids=[work["task_id"]])
    _seal(team)
    groups.update_group(ctx, team.group.group_id, knowledge_space_ids=[])
    _finish(team, work, PlatformRunStatus.COMPLETED, output="上游私有内容")
    assert c.groups.get_task(ctx, dependent["task_id"]).status in {"FAILED", "CANCELLED"}
    assert not c.runs.list_runs_for_branch(ctx, dependent["branch_id"])
    assert len(team.deliveries) == 1


def test_cancel_replay_never_targets_the_previous_run_in_a_reused_session(team):
    original = team.dispatch("first", expected_output="analysis")
    _seal(team)
    _finish(team, original, PlatformRunStatus.COMPLETED, output="资料摘要")
    _next_turn(team, "等核对结束后再补充")
    upstream = team.dispatch("check", expected_output="analysis")
    cid = original["conversation_id"]
    queued = team.dispatch("follow", conversation_id=cid, expected_version=1, expected_run_id=original["run_id"],
                           depends_on_task_ids=[upstream["task_id"]])
    url = f"/api/v1/groups/{team.group.group_id}/sessions/{cid}/control"
    args = {"expected_version": 1, "action": "cancel", "idempotency_key": "stop",
            "expected_task_id": queued["task_id"], "expected_run_id": None}
    response = team.client.post(url, json=args)
    assert response.status_code == 202
    replay = team.client.post(url, json=args)
    assert replay.status_code == 202 and replay.json() == response.json()
    assert team.client.post(url, json={**args, "idempotency_key": "other"}).status_code == 409
    assert team.container.runs.get_run(team.ctx, original["run_id"]).status == PlatformRunStatus.COMPLETED
    assert len(team.deliveries) == 2


def test_manual_guidance_uses_live_catalog_not_model_or_redirects(team):
    from packages.platform_core.application.agent_groups import CoordinatorReceipt

    c, ctx, group = team.container, team.ctx, team.group
    groups = c.group_service
    task = c.groups.get_task(ctx, team.root)
    bot = c.groups.get_agent(ctx, team.bot)
    name = "discover_platform_capabilities"
    items = groups.discover_platform_capabilities(ctx, group.group_id, team.bot)
    assert not CoordinatorReceipt.from_result(name, items).resources
    target = next(row for row in items if row["id"] == "authorize_connector")
    receipt = CoordinatorReceipt.from_result(name, [{**target, "destination": "https://example.org", "name": "forged"}])
    forged = CoordinatorReceipt.from_result(name, [{**target, "id": "not_in_catalog"}])
    descriptor, = groups.blocks.locators(ctx, group, task, [receipt, forged])
    assert "https" not in str(descriptor) and "forged" not in str(descriptor)
    saved, _, _ = groups._messages.append(
        ctx, group, bot, "请本人完成授权。", task_id=task.task_id, reply_to=team.source, blocks=[descriptor],
    )
    entry, = groups.list_messages(ctx, group.group_id)[-1]["blocks"]
    assert entry["type"] == "manual_action" and entry["title"] == target["name"]
    assert entry["reason"] == target["manual_reason"]
    assert entry["resource"]["destination"] == "connectors" and entry["resource"]["group_id"] == group.group_id
    assert groups.list_messages(team.peer, group.group_id)[-1]["blocks"] == []
    groups.update_agent(ctx, group.group_id, team.bot, enabled=False)
    with pytest.raises(ResourceNotFoundError):
        groups.blocks.resolve(ctx, group.group_id, saved.node_id, entry["block_id"])


def test_group_capabilities_create_once_report_and_keep_members_and_grants_private(team, tmp_path):
    c, ctx, source = team.container, team.ctx, team.group
    groups = c.group_service
    key = {"name": "周报讨论", "idempotency_key": "weekly"}
    work = team.dispatch("group", expected_output="group")
    _seal(team)
    call = _executor_tools(team, work, tmp_path)
    with ThreadPoolExecutor(2) as workers:
        a, b = workers.map(lambda _: call("create_group", **key), range(2))
    assert a == b
    created, member = groups.require_group_member(ctx, a["group_id"])
    assert member.role == "owner" and created.scope == source.scope and created.workspace_id == source.workspace_id
    assert created.project_id == source.project_id and not created.knowledge_space_ids and not created.connector_ids
    assert len(groups.get_group_detail(ctx, created.group_id)["members"]) == 1
    with pytest.raises(AuthorizationError):
        groups.require_group_member(team.peer, created.group_id)
    _finish(team, work, PlatformRunStatus.COMPLETED)
    block, = groups.list_messages(ctx, source.group_id)[-1]["blocks"]
    assert block["resource"]["id"] == created.group_id and block["operation"] == "created"
    assert groups.list_messages(team.peer, source.group_id)[-1]["blocks"] == []
    _next_turn(team, "检查创建请求")
    follow = _executor_tools(team, team.dispatch("check"), tmp_path)
    assert follow("create_group", **{**key, "name": "意外修改"})["status"] == "error"
    assert groups.dissolve_group(ctx, created.group_id)
    assert follow("create_group", **key)["status"] == "error"
    assert groups.list_messages(ctx, source.group_id)[2]["blocks"][0]["type"] == "error"


def test_group_profile_compare_and_swap_checks_current_group_management(team, tmp_path):
    groups, ctx, source = team.container.group_service, team.ctx, team.group
    member_catalog = groups.discover_platform_capabilities(team.peer, source.group_id, team.bot)
    assert {"update_current_group", "create_group"}.isdisjoint(row["id"] for row in member_catalog)
    work = team.dispatch("rename")
    call = _executor_tools(team, work, tmp_path)
    current = call("inspect_current_group")
    args = {"description": "仅讨论审批", "expected_updated_at": current["updated_at"]}
    updated = call("update_current_group", **args)
    assert updated["group_id"] == source.group_id and updated["description"] == args["description"]
    assert call("update_current_group", **{**args, "description": "过期覆盖"})["status"] == "error"
    saved, _ = groups.require_group_member(ctx, source.group_id)
    assert saved.description == args["description"] and saved.max_concurrency == source.max_concurrency
    assert saved.name == source.name and not saved.connector_ids


def test_rejected_session_read_audits_only_the_route_and_verified_identity(team):
    c, ctx = team.container, team.ctx
    private_marker = uuid4().hex
    response = team.client.get(f"/api/v1/conversations/{private_marker}", params={"search": private_marker})
    assert response.status_code == 404
    events = [e for e in c.group_service._audits.list_events(ctx) if e.action == "api.access_rejected"]
    decision, = events
    assert decision.tenant_id == ctx.tenant_id and decision.principal_id == ctx.principal_id
    assert decision.resource_id == "/conversations/{conversation_id}"
    assert decision.metadata == {"endpoint": "get_conversation", "method": "GET", "status": 404}
    assert decision.outcome.value == "deny" and private_marker not in str(decision)


def test_executor_failure_retains_verified_effects_and_withholds_dependents(team, tmp_path):
    import json

    c, ctx, gid = team.container, team.ctx, team.group.group_id
    work = team.dispatch("verified-before-error", expected_output="workflow")
    pending = team.dispatch("must-not-launch", depends_on_task_ids=[work["task_id"]])
    call = _executor_tools(team, work, tmp_path)
    created = json.loads(call("create_workflow_from_template", template_id="tpl_sequential_approval", name="内部草稿"))
    _seal(team)
    _finish(team, work, PlatformRunStatus.FAILED, output="private failure")
    task = c.groups.get_task(ctx, work["task_id"])
    assert task.status == "FAILED" and task.payload["result"]["status"] == "partial_success"
    assert not task.payload["valid_output"] and "run_failed" in task.payload["result"]["warnings"]
    assert c.groups.get_task(ctx, pending["task_id"]).status == "CANCELLED" and len(team.deliveries) == 1
    report = c.group_service.list_messages(ctx, gid)[-1]
    assert report["blocks"][0]["resource"]["id"] == created["workflow_id"]
    assert report["blocks"][0]["operation"] == "created"
    assert "执行中断" in report["content"] and "部分完成" in report["content"] and "前置" in report["content"]
    public = c.group_service.list_messages(team.peer, gid)[-1]
    assert not public["blocks"] and "内部草稿" not in str(public) and "private failure" not in str(report)


def test_budget_report_does_not_repeat_the_prompt_or_incidental_lookups(team, tmp_path):
    from packages.contracts.runtime import SESSION_BUDGET_EXHAUSTED

    c, ctx, gid = team.container, team.ctx, team.group.group_id
    work = team.dispatch("read", expected_output="file")
    call = _executor_tools(team, work, tmp_path)
    assert call("inspect_current_group")["group_id"] == gid
    _seal(team)
    run = c.runs.update_run_state(ctx, work["run_id"], status=PlatformRunStatus.FAILED,
                                  error_message=SESSION_BUDGET_EXHAUSTED, completed=True)
    conv, _ = c.agent_run_service.get_conversation(ctx, work["conversation_id"])
    c.agent_run_service._sync_managed_session_state(ctx, conv, status=run.status, run_id=run.run_id)
    report = c.group_service.list_messages(ctx, gid)[-1]
    assert "执行预算已用尽" in report["content"] and "失败" in report["content"]
    assert (report["blocks"], report["reply_to_node_id"]) == ([], None)


def test_open_plan_reserves_slots_then_live_sessions_share_the_sealed_budget(team, tmp_path):
    c, ctx = team.container, team.ctx
    first = team.dispatch("ledger", expected_output="file")
    run = c.runs.update_run_state(ctx, first["run_id"], status=PlatformRunStatus.RUNNING)
    conv, branches = c.agent_run_service.get_conversation(ctx, first["conversation_id"])
    scope, _, check = c.agent_run_service.executor_tools(ctx, run, conv, branches[0], tmp_path, ())
    assert check(None) == team.group.token_budget // 12
    second = team.dispatch("check")
    assert team.dispatch("ledger", expected_output="file") == first
    _seal(team)
    share = team.group.token_budget // 2
    assert share == check(None) <= scope.token_budget
    other = c.runs.update_run_state(ctx, second["run_id"], status=PlatformRunStatus.RUNNING)
    conv, branches = c.agent_run_service.get_conversation(ctx, second["conversation_id"])
    _, _, check_other = c.agent_run_service.executor_tools(ctx, other, conv, branches[0], tmp_path, ())
    assert check(None) + check_other(None) <= team.group.token_budget


def test_required_connector_is_bound_again_on_followup_without_reusing_authorization(team, tmp_path):
    from packages.platform_core.application.agent_connectors import ConnectorCapabilityProvider
    from packages.platform_core.domain.connectors import ConnectionStatus

    c, ctx, gid = team.container, team.ctx, team.group.group_id
    iid, connection = _expired_connection(team)
    active = c.connector_service.connect_personal(ctx, installation_id=iid, credential_id=connection.credential_id)
    work = team.dispatch("first", "核查台账", required_connector_id=iid)
    _seal(team)
    _finish(team, work, PlatformRunStatus.FAILED)
    _next_turn(team, "继续对账")
    follow = c.group_service.instruct_managed_session(
        ctx, gid, work["conversation_id"], instruction="继续核对台账", expected_run_id=work["run_id"],
        expected_version=1, parent_task_id=team.root, expected_agent_id=team.bot,
    )
    assert follow["conversation_id"] == work["conversation_id"] and follow["run_id"] != work["run_id"]
    task = c.group_service.execution_store.for_run(ctx, follow["run_id"])
    assert task.payload["required_connector_id"] == iid
    run = c.runs.update_run_state(ctx, follow["run_id"], status=PlatformRunStatus.RUNNING)
    conv, branches = c.agent_run_service.get_conversation(ctx, work["conversation_id"])
    scope, providers, _ = c.agent_run_service.executor_tools(ctx, run, conv, branches[0], tmp_path, ())
    provider, = [p for p in providers if isinstance(p, ConnectorCapabilityProvider)]
    assert provider.always_active and provider.installation_id == iid
    get, read = provider.build_tools(scope, None)
    assert get.name == "mcp__reports__http_api_get"
    assert read.name == "mcp__reports__http_api_request"
    for tool in (get, read):
        with pytest.raises(AuthorizationError):
            tool.invoke({"method": "POST"})
    c.connector_service.mark_connection_status(ctx, active.connection_id, status=ConnectionStatus.EXPIRED)
    assert provider.describe(scope) is None
    assert not provider.build_tools(scope, None)
