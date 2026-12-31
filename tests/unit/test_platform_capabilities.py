from types import SimpleNamespace
from unittest.mock import Mock

from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import Project, ProjectMember, ProjectRole, TenantContext, TenantRole

CTX = TenantContext("t", "user", TenantRole.MEMBER)


def test_catalog_filters_project_permissions_and_reports_manual_actions():
    from packages.platform_core.application.platform_capabilities import discover_capabilities

    rows = discover_capabilities()
    ids = {row["id"] for row in rows}
    assert len(rows) == len(ids)
    assert {"create_workflow_draft", "list_project_files", "create_project_knowledge_space"} <= ids
    assert all({"module", "name", "description", "read_only", "inputs", "outputs", "permissions", "scope", "side_effects",
                "authorization", "idempotency", "control", "query", "cancel", "renderer", "destination"} <= row.keys()
               for row in rows)
    index = {row["id"]: row for row in rows}
    assert index["list_session_branches"]["read_only"]
    assert not index["update_current_project"]["read_only"]
    assert index["create_managed_session"]["cancel"] == "control_managed_session"
    assert {"expected_output?", "required_connector_id?"} <= set(index["create_managed_session"]["inputs"])
    for action in ("control_managed_session", "instruct_managed_session"):
        assert {"expected_version", "expected_run_id", "idempotency_key?"} <= set(index[action]["inputs"])
    assert all(row["manual_reason"] for row in rows if row["mode"] == "manual")
    assert any(row["mode"] == "manual" and row["id"] == "publish_workflow"
               for row in discover_capabilities("发布工作流"))
    viewer = ProjectMember("p", "t", "user", ProjectRole.VIEWER)
    filtered = discover_capabilities(ctx=CTX, project_id="p", project_member=viewer,
                                     blocked_tool_patterns=("list_project_files",))
    ids = {row["id"] for row in filtered}
    assert "list_project_members" in ids
    assert ids.isdisjoint({"list_project_files", "patch_workflow", "create_project_knowledge_space"})
    assert not discover_capabilities(ctx=CTX, project_id="p", project_member=None)
    personal = discover_capabilities(ctx=CTX, group_scope="personal")
    assert not any(row["id"] in {"run_workflow", "patch_workflow", "list_project_files"} for row in personal)


def test_executor_checks_scope_and_live_authority_for_every_operation():
    from packages.platform_core.application.platform_capabilities import PlatformCapabilityProvider

    group = SimpleNamespace(tenant_id="t", group_id="g", workspace_id="w", project_id="p",
                            archived=False, name="team", scope="project", knowledge_space_ids=["visible", "personal"])
    agent = SimpleNamespace(agent_id="a", group_id="g", tenant_id="t", enabled=True, knowledge_space_ids=[])
    scope = SimpleNamespace(tenant_id="t", principal_id="user", project_id="p", workspace_id="w",
                            execution_source="group", execution_role="session_executor", agent_id="a",
                            blocked_tool_patterns=(), conversation_id="c", scope_type="project")
    service, knowledge, tenancy, files = Mock(), Mock(), Mock(), Mock()
    service.get_group_detail.return_value = {"group": group, "agents": [agent], "members": []}
    tenancy.get_project.return_value = Project("p", "t", "w", "project")
    tenancy.get_project_member.return_value = ProjectMember("p", "t", "user", ProjectRole.PROJECT_ADMIN)
    knowledge.list_spaces.return_value = [
        {"space_id": "visible", "name": "shared", "visibility": "project", "project_id": "p", "owner_principal_id": "secret"},
        {"space_id": "personal", "name": "private", "visibility": "personal", "project_id": None},
        {"space_id": "unbound", "name": "private", "visibility": "project", "project_id": "p"},
    ]
    files.list_project_files.return_value = [
        SimpleNamespace(tenant_id="t", project_id=pid, workspace_id="w", status="ready",
                        file_id=pid, filename=pid, size_bytes=3, content_type="text/plain", object_key="secret")
        for pid in ("p", "outside", None)
    ]
    knowledge.create_space.return_value = {"space_id": "new", "name": "records", "project_id": "p", "visibility": "project"}
    refs, outcomes = [], []
    provider = PlatformCapabilityProvider(
        group_service=service, group_id="g", tenancy=tenancy, files=files, knowledge=knowledge,
        resolve_context=lambda *_: CTX, allowed_knowledge_space_ids=("visible", "personal", "unbound"),
        on_resource=refs.append, on_outcome=outcomes.append,
    )
    tools = {t.name: t for t in provider.build_tools(scope, None)}
    assert set(tools) == set(provider.describe(scope).tool_names)
    assert tools["list_group_knowledge_spaces"].invoke({}) == [{"space_id": "visible", "name": "shared"}]
    assert tools["list_project_files"].invoke({}) == [
        {"file_id": "p", "filename": "p", "content_type": "text/plain", "size_bytes": 3}
    ]
    files.get_file.return_value = files.list_project_files.return_value[1]
    assert tools["get_project_file"].invoke({"file_id": "outside"})["status"] == "error"
    assert refs == []
    assert outcomes == ["blocked"]
    files.get_file.return_value = files.list_project_files.return_value[0]
    assert tools["get_project_file"].invoke({"file_id": "p"})["filename"] == "p"
    assert refs[-1]["type"] == "file" and refs[-1]["id"] == "p"
    created = tools["create_project_knowledge_space"].invoke({"name": "records"})
    assert created["space_id"] == "new"
    knowledge.create_space.assert_called_once_with(CTX, "records", project_id="p", visibility="project", idempotency_key="g")
    assert refs[-1]["type"] == "knowledge_space" and refs[-1]["id"] == "new"
    tenancy.get_project_member.return_value = ProjectMember("p", "t", "user", ProjectRole.VIEWER)
    assert tools["create_project_knowledge_space"].invoke({"name": "other"})["status"] == "error"
    assert outcomes == ["blocked", "blocked"]
    knowledge.create_space.assert_called_once()
    service.get_group_detail.side_effect = AuthorizationError("revoked")
    assert tools["list_project_files"].invoke({})["status"] == "error"
    assert provider.describe(scope) is None
    service.get_group_detail.side_effect = None
    scope.execution_role = "group_coordinator"
    assert not provider.build_tools(scope, None)


def test_same_project_space_retry_returns_authorized_resource_without_consuming_quota_twice():
    from packages.platform_core.application.knowledge_service import KnowledgeService

    index, quota = Mock(), Mock()
    index.spaces.return_value = []

    def insert(ctx, name, **row):
        created = {**row, "name": name, "owner_principal_id": ctx.principal_id}
        index.spaces.return_value.append(created)
        return created

    index.create.side_effect = insert
    service = KnowledgeService(index, None, None, [], tenancy=Mock(), quota_check=quota)
    request = {"project_id": "p", "visibility": "project", "idempotency_key": "group"}
    first = service.create_space(CTX, "reports", **request)
    assert service.create_space(CTX, "reports", **request)["space_id"] == first["space_id"]
    quota.assert_called_once_with(CTX, "knowledge_spaces")
    index.create.assert_called_once()


def _executor(*, project_id="p", tenancy=None, files=None, get_conversation=None):
    from packages.platform_core.application.platform_capabilities import PlatformCapabilityProvider
    from packages.platform_core.domain.tenancy import Workspace, WorkspaceKind

    scope_type = "project" if project_id else "organization"
    group = SimpleNamespace(tenant_id="t", group_id="g", workspace_id="w", project_id=project_id,
                            archived=False, name="team", scope=scope_type, knowledge_space_ids=[])
    agent = SimpleNamespace(agent_id="a", group_id="g", tenant_id="t", enabled=True, knowledge_space_ids=[])
    scope = SimpleNamespace(tenant_id="t", principal_id="user", project_id=project_id, workspace_id="w",
                            execution_source="group", execution_role="session_executor", agent_id="a",
                            blocked_tool_patterns=(), conversation_id="c", scope_type=scope_type)
    members = [SimpleNamespace(group_id=gid, tenant_id="t", principal_id="hidden", role="member",
                               display_name=gid, email="private@example.com") for gid in ("g", "outside")]
    groups = Mock()
    groups.get_group_detail.return_value = {"group": group, "agents": [agent], "members": members}
    if tenancy is None:
        tenancy = Mock()
        tenancy.get_workspace.return_value = Workspace("w", "t", "Workbench", WorkspaceKind.TEAM, "hidden")
        tenancy.get_project.return_value = Project("p", "t", "w", "Current", "Details")
        tenancy.get_project_member.return_value = ProjectMember("p", "t", "user", ProjectRole.PROJECT_ADMIN)
    refs, outcomes = [], []
    provider = PlatformCapabilityProvider(
        group_service=groups, group_id="g", tenancy=tenancy, files=files, get_conversation=get_conversation,
        skill_service=Mock(), knowledge=Mock(), attention=Mock(),
        resolve_context=lambda *_: CTX, on_resource=refs.append, on_outcome=outcomes.append,
    )
    tools = {t.name: t for t in provider.build_tools(scope, None)}
    return tools, tenancy, refs, outcomes


def test_executor_tools_accept_only_the_catalogued_parameters():
    from packages.platform_core.application.platform_capability_catalog import PLATFORM_TOOLS

    tools, *_ = _executor(files=Mock(), get_conversation=Mock())
    org_tools, *_ = _executor(project_id=None)
    combined = tools | org_tools
    assert combined.keys() == {item.id for item in PLATFORM_TOOLS}
    for item in PLATFORM_TOOLS:
        tool = combined[item.id]
        schema = tool.args_schema.model_json_schema()
        assert schema["additionalProperties"] is False
        assert set(schema["properties"]) == {key.rstrip("?") for key in item.inputs.split()}
        assert set(schema.get("required", ())) == {key for key in item.inputs.split() if not key.endswith("?")}


def test_members_workspace_and_branches_never_return_private_identifiers_or_other_scopes():
    from dataclasses import replace

    from packages.platform_core.domain.conversations import Branch, Conversation

    conversation = Conversation("c", "t", "w", "user", "title", "b", project_id="p",
                                manager_kind="group_agent", manager_group_id="g", manager_agent_id="a",
                                control_owner="agent")
    branch = Branch("b", "c", "t", "main", "secret", is_default=True)
    read = Mock(return_value=(conversation, [branch, replace(branch, conversation_id="other")]))
    tools, _, refs, _ = _executor(get_conversation=read)
    assert tools["get_current_workspace"].invoke({}) == {"workspace_id": "w", "kind": "team", "name": "Workbench"}
    assert tools["list_group_members"].invoke({}) == [{"display_name": "g", "role": "member"}]
    assert tools["list_session_branches"].invoke({}) == [
        {"branch_id": "b", "name": "main", "is_default": True, "archived": False}
    ]
    read.assert_called_once_with(CTX, "c")
    read.return_value = (replace(conversation, manager_group_id="other"), [branch])
    assert tools["list_session_branches"].invoke({})["status"] == "error"
    assert refs == []


def test_file_read_checks_scope_size_type_and_verified_version():
    from contextlib import nullcontext
    from dataclasses import replace
    from io import BytesIO

    from packages.platform_core.domain.conversations import StoredFile

    files = Mock()
    tools, _, refs, _ = _executor(files=files)
    read = tools["read_project_file"]
    item = StoredFile("f", "t", "w", "hidden", "data.txt", "text/plain", 3, "hash", "private", project_id="p")
    for invalid in (replace(item, project_id=None), replace(item, workspace_id="other"),
                    replace(item, size_bytes=10**8), replace(item, content_type="image/png")):
        files.get_file.return_value = invalid
        assert read.invoke({"file_id": "f"})["status"] == "error"
    files.open_version.assert_not_called()
    files.get_file.return_value = item
    for changed, data in [(replace(item, project_id=None), b"abc"), (item, b"\x00ab"), (item, b"\xffab")]:
        files.open_version.return_value = nullcontext((changed, BytesIO(data)))
        assert read.invoke({"file_id": "f"})["status"] == "error"
    assert not refs
    files.open_version.return_value = nullcontext((item, BytesIO(b"abc")))
    assert read.invoke({"file_id": "f"}) == {
        "file_id": "f", "filename": "data.txt", "content_type": "text/plain", "size_bytes": 3, "text": "abc"
    }
    assert refs == [{"type": "file", "id": "f", "verified": True, "action": "located"}]


def test_project_update_requires_admin_and_atomic_version_check():
    from packages.platform_core.application.tenancy_service import TenancyService

    projects = Mock()
    projects.get_project.return_value = Project("p", "t", "w", "Before", "Details")
    projects.get_project_member.return_value = ProjectMember("p", "t", "user", ProjectRole.PROJECT_ADMIN)
    service = TenancyService(tenants=Mock(), workspaces=Mock(), projects=projects, audits=Mock())
    tools, _, refs, outcomes = _executor(tenancy=service)
    assert "create_project" not in tools
    update = tools["update_current_project"]
    assert set(update.args) == {"name", "description", "expected_updated_at"}
    current = tools["get_current_project"].invoke({})
    assert current["description"] == "Details"
    request = {"name": "After", "expected_updated_at": current["updated_at"]}
    projects.update_project.return_value = None
    assert update.invoke(request)["status"] == "error"
    assert outcomes == ["conflict"]
    assert projects.update_project.call_args.kwargs["expected_updated_at"] == projects.get_project.return_value.updated_at
    projects.update_project.return_value = Project("p", "t", "w", "After", "Details")
    assert update.invoke(request)["name"] == "After"
    assert refs[-1] == {"type": "project", "id": "p", "verified": True, "action": "updated"}
    projects.get_project_member.return_value = ProjectMember("p", "t", "user", ProjectRole.EDITOR)
    assert update.invoke(request)["status"] == "error"
    assert projects.update_project.call_count == 2


def test_organization_project_creation_is_scoped_idempotent_and_rechecks_policy():
    from packages.platform_core.application.platform_capabilities import discover_capabilities
    from packages.platform_core.application.tenancy_service import TenancyService
    from packages.platform_core.domain.identity import ResourceConflictError
    from packages.platform_core.domain.scope import SecurityPolicy
    from packages.platform_core.domain.tenancy import Workspace, WorkspaceKind

    projects, workspaces, policy, audits = Mock(), Mock(), Mock(), Mock()
    workspaces.get_workspace.return_value = Workspace("w", "t", "team", WorkspaceKind.TEAM, "user")
    policy.get_org_policy.return_value = SecurityPolicy("t")
    service = TenancyService(tenants=Mock(), workspaces=workspaces, projects=projects, audits=audits, policy_service=policy)
    requests = {}

    def create_once(ctx, project, creator, *, group_id, key_digest, creation_fingerprint):
        assert creator.principal_id == ctx.principal_id and creator.role is ProjectRole.PROJECT_OWNER
        key = (ctx.tenant_id, ctx.principal_id, group_id, project.workspace_id, key_digest)
        if key in requests:
            original, fingerprint = requests[key]
            if fingerprint != creation_fingerprint:
                raise ResourceConflictError("changed")
            return original, False
        requests[key] = project, creation_fingerprint
        return project, True

    projects.create_project_once.side_effect = create_once
    tools, _, refs, outcomes = _executor(project_id=None, tenancy=service)
    assert not {"get_current_project", "update_current_project", "list_project_members"} & tools.keys()
    create = tools["create_project"]
    request = {"idempotency_key": "intent", "name": "Empty", "description": "private"}
    first = create.invoke(request)
    assert set(first) == {"project_id", "name"}
    assert create.invoke(request) == first
    assert create.invoke({**request, "description": "changed"})["status"] == "error"
    audits.append.assert_called_once()
    assert len(requests) == 1
    assert refs == [{"type": "project", "id": first["project_id"], "verified": True, "action": "created"}] * 2
    policy.get_org_policy.return_value = SecurityPolicy("t", allow_member_project_creation=False)
    assert create.invoke(request)["status"] == "error"
    assert outcomes == ["conflict", "blocked"]
    assert projects.create_project_once.call_count == 3
    assert not discover_capabilities("create_project", ctx=CTX, group_scope="organization", can_create_project=False)


def test_executor_pages_authorized_knowledge_without_opening_private_files():
    from packages.platform_core.application.knowledge_service import KnowledgeService
    from packages.platform_core.application.platform_capabilities import PlatformCapabilityProvider

    group = SimpleNamespace(tenant_id="t", group_id="g", workspace_id="w", project_id="p",
                            archived=False, scope="project", knowledge_space_ids=["personal", "foreign", "new", "base"])
    agent = SimpleNamespace(agent_id="a", group_id="g", tenant_id="t", enabled=True, knowledge_space_ids=["bound"])
    scope = SimpleNamespace(tenant_id="t", principal_id="user", project_id="p", workspace_id="w",
                            execution_source="group", execution_role="session_executor", agent_id="a",
                            blocked_tool_patterns=(), conversation_id="c", scope_type="project")
    groups, tenancy, index, files = Mock(), Mock(), Mock(), Mock()
    groups.get_group_detail.return_value = {"group": group, "agents": [agent], "members": []}
    tenancy.get_project.return_value = Project("p", "t", "w", "project")
    tenancy.get_project_member.return_value = ProjectMember("p", "t", "user", ProjectRole.EDITOR)
    index.spaces.return_value = [
        {"space_id": sid, "name": sid, "visibility": visibility, "project_id": project}
        for sid, visibility, project in (("bound", "project", "p"), ("personal", "personal", None),
                                         ("foreign", "project", "other"), ("new", "tenant", None),
                                         ("unbound", "tenant", None), ("base", "tenant", None))
    ]
    doc = {"file_id": "f", "filename": "requirements.md", "version_id": "v", "chunks": 5,
           "state": "ready", "indexed": True}
    index.documents.return_value = [
        {**doc, "owner_principal_id": "hidden", "object_key": "hidden"},
        {**doc, "file_id": "pending", "state": "pending", "indexed": False, "chunks": 0},
        {**doc, "file_id": "log", "filename": "service.log"},
    ]
    refs = []
    provider = PlatformCapabilityProvider(
        group_service=groups, group_id="g", tenancy=tenancy, knowledge=KnowledgeService(index, files, None, []),
        resolve_context=lambda *_: CTX, allowed_knowledge_space_ids=("bound", "foreign", "personal", "unbound", "base"),
        on_resource=refs.append,
    )
    tools = {t.name: t for t in provider.build_tools(scope, None)}
    listing, read = tools["list_knowledge_documents"], tools["read_knowledge_document"]
    request = {"space_id": "bound", "file_id": "f", "version_id": "v"}
    for sid in ("personal", "foreign", "new", "unbound", "base"):
        assert listing.invoke({"space_id": sid})["status"] == "error"
        assert read.invoke({**request, "space_id": sid})["status"] == "error"
    index.documents.assert_not_called()
    for invalid in ({"file_id": "private"}, {"file_id": "pending"}, {"file_id": "log"}, {"version_id": "stale"}):
        assert read.invoke({**request, **invalid})["status"] == "error"
    assert read.invoke({"space_id": "bound", "file_id": "f", "offset": 4})["status"] == "error"
    index.passages.assert_not_called()
    assert not refs

    first = listing.invoke({"space_id": "bound", "limit": 1})
    assert first == {"space_id": "bound", "documents": [doc], "next_offset": 1}
    tail = listing.invoke({"space_id": "bound", "offset": first["next_offset"]})
    assert tail["next_offset"] is None and tail["documents"][0]["state"] == "pending"
    rows = [{"source_id": f"f/v/{i}", "text": f"section {i}", "file_id": "f", "version_id": "v",
             "location": "hidden"} for i in range(5)]
    index.passages.return_value = rows
    page = read.invoke(request)
    assert page == {**request, "filename": doc["filename"], "next_offset": 4,
                    "passages": [{"ordinal": i, "text": f"section {i}"} for i in range(4)]}
    index.passages.assert_called_once_with(CTX, "bound", anchor="f/v/2")
    index.passages.return_value = rows[4:]
    last = read.invoke({**request, "offset": page["next_offset"]})
    assert last["next_offset"] is None and last["passages"] == [{"ordinal": 4, "text": "section 4"}]
    index.passages.assert_called_with(CTX, "bound", anchor="f/v/6")
    assert refs == [{"type": "knowledge_space", "id": "bound", "verified": True, "action": "located"}] * 4

    for invalid_page in ([], [{**rows[0], "text": "api_key=example-secret-value"}],
                         [{**rows[0], "text": "x" * 801}], [{**rows[0], "version_id": "changed"}]):
        index.passages.return_value = invalid_page
        assert read.invoke(request)["status"] == "error"
    index.reset_mock()
    agent.knowledge_space_ids.clear()
    assert read.invoke(request)["status"] == "error"
    assert listing.invoke({"space_id": "bound"})["status"] == "error"
    index.documents.assert_not_called()
    assert len(refs) == 4
    assert not files.mock_calls
