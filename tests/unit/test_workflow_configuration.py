"""Authoring must use the same visible resources and tool grants as execution."""
from types import SimpleNamespace

from packages.platform_core.application.connector_service import ConnectorService
from packages.platform_core.application.knowledge_service import KnowledgeService
from packages.platform_core.application.workflow_service import WorkflowService


def _service():
    connection = SimpleNamespace(
        definition=SimpleNamespace(display_name="日报", slug="report"),
        installation=SimpleNamespace(installation_id="ins", cached_tools=[
            {"name": "read", "remote_name": "list_reports", "mutating": False},
            {"name": "write", "remote_name": "write_report", "mutating": True},
            {"name": "ask", "remote_name": "ask", "mutating": False},
            {"name": "deny", "remote_name": "deny", "mutating": False},
        ]),
        tool_policies={"ask": "ask", "deny": "deny", "write_report": "allow"},
        allowed_remote_tools=None, credential_id="never-return-this",
    )
    connector = SimpleNamespace(
        list_runtime_installations=lambda ctx: [connection] if ctx == "owner" else [],
        filter_tools_for_auth=ConnectorService.filter_tools_for_auth,
    )
    knowledge = KnowledgeService(
        index=SimpleNamespace(spaces=lambda ctx: [{"space_id": "mine"}] if ctx == "owner" else []),
        files=None, parse=None, formats=None,
    )
    return WorkflowService(
        repo=None, tenancy=None, audits=None, agent_run_service=None, file_service=None,
        knowledge_service=knowledge, connector_service=connector,
    )


def test_workflow_authoring_uses_visible_spaces_and_runtime_grants():
    service = _service()
    tools = service.list_workflow_tools("owner")
    assert [tool["name"] for tool in tools] == ["read", "write"]
    assert "never-return-this" not in str(tools)
    assert service.list_workflow_tools("other") == []
    dsl = {"name": "test", "nodes": [
        {"id": "kb", "type": "knowledge", "knowledge_space_ids": ["mine"], "query": "q"},
        {"id": "fetch", "type": "tool", "connector_id": "ins", "tool_name": "list_reports"},
    ]}
    assert service.validate_dsl("owner", dsl)[1].valid
    assert not service.validate_dsl("other", dsl)[1].valid
    for tool_name in ("deny", "ask", "unknown", "write"):
        dsl["nodes"][1]["tool_name"] = tool_name
        assert not service.validate_dsl("owner", dsl)[1].valid
    dsl["nodes"][1]["has_side_effect"] = True
    assert service.validate_dsl("owner", dsl)[1].valid
