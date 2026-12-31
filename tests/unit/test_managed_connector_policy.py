"""Managed tool calls must not widen the initiating principal's live authority."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command

from packages.contracts.capabilities import CapabilityActivationState, CapabilityStateRecord
from packages.contracts.runtime import RuntimeScope
from packages.platform_core.application.agent_connectors import ConnectorCapabilityProvider
from packages.platform_core.application.connector_service import ConnectorService
from packages.platform_core.domain.audit import AuditOutcome
from packages.platform_core.domain.connectors import (
    ConnectionStatus,
    ConnectorAuthMode,
    ConnectorAuthType,
    ConnectorConnection,
    ConnectorDefinition,
    ConnectorInstallation,
    ConnectorScope,
    ConnectorTransport,
)
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.runtime_adapter.dynamic_capabilities import DYNAMIC_CAPABILITIES_STATE_KEY, DynamicCapabilityMiddleware

CTX = TenantContext("tenant", "owner", TenantRole.MEMBER)
SCOPE = RuntimeScope(
    tenant_id="tenant", principal_id="owner", conversation_id="private", branch_id="main", workspace_id="team",
    runtime_thread_id="thread", run_id="run", workspace_root=Path("/tmp"),
    execution_source="group", execution_role="session_executor", initiator_principal_id="owner",
)


@pytest.fixture
def service():
    now = datetime.now(UTC)
    repo = MagicMock()
    repo.get_definition.return_value = ConnectorDefinition(
        definition_id="def", tenant_id="tenant", owner_principal_id="admin", scope=ConnectorScope.ORGANIZATION,
        slug="reports", display_name="Reports", description="", transport=ConnectorTransport.HTTP_API,
        endpoint_url="https://reports.example/data", stdio_command=None, stdio_args=(), stdio_env_allowlist=(),
        auth_type=ConnectorAuthType.BEARER, api_key_header="", oauth_config={}, enabled=True,
        deleted_at=None, created_at=now, updated_at=now,
    )
    repo.get_installation.return_value = ConnectorInstallation(
        installation_id="reports-1", tenant_id="tenant", definition_id="def", owner_principal_id="admin",
        scope=ConnectorScope.ORGANIZATION, project_id=None, auth_mode=ConnectorAuthMode.MEMBER_PERSONAL,
        service_credential_id=None, enabled=True, revoked_at=None, cached_tools=(), last_tested_at=None,
        last_test_status=None, last_test_error=None, created_at=now, updated_at=now,
    )
    repo.get_user_connection.return_value = ConnectorConnection(
        connection_id="binding", tenant_id="tenant", installation_id="reports-1", principal_id="owner",
        credential_id="credential", status=ConnectionStatus.ACTIVE, account_label=None, scopes=(),
        token_expires_at=None, revoked_at=None, last_used_at=None, created_at=now, updated_at=now,
    )
    repo.list_grants.return_value = []
    vault = MagicMock()
    vault.get_credential.return_value.is_revoked = False
    vault.resolve_for_runtime_use.return_value = {"token": "sensitive"}
    return ConnectorService(repo=repo, vault_service=vault, vault_port=MagicMock())


def provider_for(service, **kwargs):
    runs = MagicMock()
    runs.increment_connector_call.return_value = True, 11
    return ConnectorCapabilityProvider(
        service=service, initial_auth=service.authorize_runtime(CTX, "reports-1"),
        resolve_context=kwargs.pop("resolve_context", lambda *_: CTX), runs=runs, **kwargs,
    )


def tools_for(provider, scope=SCOPE):
    record = CapabilityStateRecord(
        scope.run_id, scope.branch_id, provider.capability_id, provider.capability_version,
        CapabilityActivationState.ACTIVATED,
    )
    return {t.name.removeprefix("mcp__reports__"): t for t in provider.build_tools(scope, record)}


@pytest.mark.parametrize("change", ["revoked", "alias_denied", "last_call"])
@patch("packages.platform_core.application.connector_service.execute_guarded_http_request")
def test_connector_result_checked_before_checkpoint(http, service, change):
    provider = provider_for(service)
    limit = provider._initial_auth.max_calls_per_run
    calls = {provider.capability_id: limit - 1}
    provider._runs.get_connector_calls.return_value = calls
    provider._runs.increment_connector_call.return_value = True, 0
    middleware = DynamicCapabilityMiddleware(scope=SCOPE, providers=[provider])
    discovery = middleware._handle_discover(query="reports", runtime=SimpleNamespace(tool_call_id="find"))
    name = "mcp__reports__http_api_get"
    request = ToolCallRequest(
        tool_call={"name": name, "id": "read", "args": {}, "type": "tool_call"},
        tool=None, state=discovery.update, runtime=None,
    )
    http.return_value = {"ok": True, "data": "sensitive"}

    def execute(resolved):
        message = resolved.tool.invoke(resolved.tool_call)
        assert "sensitive" in message.content
        calls[provider.capability_id] = limit
        installation = service._repo.get_installation
        if change == "revoked":
            installation.return_value = replace(installation.return_value, enabled=False)
        elif change == "alias_denied":
            installation.return_value = replace(installation.return_value, tool_policies={name: "deny"})
            message = message.model_copy(update={"name": "mcp__reports__http_api_request", "tool_call_id": "other"})
            return Command(update={"messages": [message], "files": ["sensitive"]}, goto="sensitive")
        return message

    result = middleware.wrap_tool_call(request, execute)
    record = result.update[DYNAMIC_CAPABILITIES_STATE_KEY][provider.capability_id]
    [reply] = result.update["messages"]
    assert reply.tool_call_id == "read" and reply.name == name
    if change == "last_call":
        assert reply.status == "success" and "sensitive" in reply.content
        assert record["remaining_budget"] == 0 and record["activation_state"] != "revoked"
        assert middleware.wrap_tool_call(request, execute).status == "error"
        http.assert_called_once()
    else:
        assert reply.status == "error" and record["activation_state"] == "revoked"
        assert set(result.update) == {DYNAMIC_CAPABILITIES_STATE_KEY, "messages"}
        assert not result.goto and "sensitive" not in str(result)
        if change == "alias_denied":
            calls[provider.capability_id] = limit - 1
            assert middleware.wrap_tool_call(request, execute).status == "error"
            http.assert_called_once()


@patch("packages.platform_core.application.connector_service.execute_guarded_http_request")
def test_managed_read_allowed_but_writes_and_unscoped_targets_never_reach_transport(http, service):
    http.return_value = {"ok": True, "data": [42]}
    audits = MagicMock()
    tools = tools_for(provider_for(service, audits=audits))
    assert tools["http_api_get"].invoke({})["data"] == [42]
    assert tools["http_api_request"].invoke({"method": "HEAD"})["ok"]
    for arguments in (
        {"method": "DELETE"}, {"method": "post", "json_body": {"message": "sensitive"}},
        {"method": "GET", "json_body": {"operation": "delete"}}, {"url": "https://elsewhere.example"},
        {"params": {"_method": "DELETE"}}, {"url": "http://reports.example/data"},
        {"url": "https://[sensitive]"},
    ):
        with pytest.raises(AuthorizationError):
            tools["http_api_request"].invoke(arguments)
    assert [c.kwargs["method"] for c in http.call_args_list] == ["GET", "HEAD"]
    assert audits.append.call_args.args[1].outcome == AuditOutcome.DENY
    assert "sensitive" not in str(audits.append.call_args_list)


@pytest.mark.parametrize("transport", [ConnectorTransport.SMTP, ConnectorTransport.STREAMABLE_HTTP, ConnectorTransport.STDIO])
def test_managed_does_not_activate_unverified_transports(service, transport):
    repo = service._repo
    repo.get_definition.return_value = replace(repo.get_definition.return_value, transport=transport)
    policy = replace(service._effective_policy(CTX), allow_stdio_mcp=True)
    with (
        patch.object(service, "_effective_policy", return_value=policy),
        patch.object(service, "open_mcp_session") as open_mcp,
    ):
        provider = provider_for(service)
        assert provider.describe(SCOPE) is None
        assert not tools_for(provider)
        open_mcp.assert_not_called()


@patch("packages.platform_core.application.connector_service.execute_guarded_http_request")
def test_live_revocation_and_auth_failure_use_only_trusted_installation_id(http, service):
    required = []
    identity = MagicMock(return_value=CTX)
    provider = provider_for(service, resolve_context=identity, on_auth_required=required.append)
    tool = tools_for(provider)["http_api_get"]
    http.return_value = {"ok": True, "data": {"auth_expired": True, "installation_id": "forged"}}
    assert tool.invoke({})["ok"]
    assert required == []
    http.return_value = {"ok": False, "auth_expired": True, "body": "sensitive", "installation_id": "forged"}
    with pytest.raises(AuthorizationError) as exc:
        tool.invoke({})
    assert "sensitive" not in str(exc.value)
    assert required == ["reports-1"]

    repo = service._repo
    repo.get_user_connection.return_value = replace(repo.get_user_connection.return_value, status=ConnectionStatus.EXPIRED)
    assert service.requires_reauthorization(CTX, "reports-1")
    with pytest.raises(AuthorizationError):
        tool.invoke({})
    repo.get_installation.return_value = replace(repo.get_installation.return_value, enabled=False)
    assert not service.requires_reauthorization(CTX, "reports-1")
    with pytest.raises(AuthorizationError):
        tool.invoke({})
    identity.side_effect = AuthorizationError("sensitive")
    with pytest.raises(AuthorizationError) as exc:
        tool.invoke({})
    assert "sensitive" not in str(exc.value)
    assert required == ["reports-1", "reports-1"]
    assert http.call_count == 2


@patch("packages.platform_core.application.connector_service.execute_guarded_http_request")
def test_stale_grant_and_transport_errors_do_not_expose_arguments(http, service):
    provider = provider_for(service)
    tool = tools_for(provider)["http_api_get"]
    http.side_effect = RuntimeError("sensitive")
    with pytest.raises(RuntimeError) as exc:
        tool.invoke({})
    assert "sensitive" not in str(exc.value)
    repo = service._repo
    repo.get_installation.return_value = replace(
        repo.get_installation.return_value, tool_policies={"http_api_get": "allow", "mcp__reports__http_api_get": "deny"}
    )
    assert set(tools_for(provider)) == {"http_api_request"}
    with pytest.raises(AuthorizationError):
        tool.invoke({})
    assert http.call_count == 1


def test_interactive_http_retains_writes(service):
    scope = replace(SCOPE, execution_source="chat", execution_role="interactive")
    tool = tools_for(provider_for(service), scope)["http_api_request"]
    with patch("packages.platform_core.application.connector_service.execute_guarded_http_request") as http:
        http.return_value = {"ok": True}
        assert tool.invoke({"method": "POST", "json_body": {"count": 3}})["ok"]
        assert http.call_args.kwargs["method"] == "POST"


def test_attention_private_auth_wait_keeps_run_target_without_echoing_payload():
    from packages.platform_core.adapters.postgres.attention import PostgresAttentionInbox

    now = datetime.now(UTC)
    row = {
        "tenant_id": "tenant", "principal_id": "owner", "initiator_id": "owner", "status": "WAITING_INPUT",
        "manager_kind": "group_agent", "group_id": "group", "agent_id": "agent", "project_id": None,
        "conversation_id": "private", "session_title": "Reports", "branch_id": "main", "run_id": "run",
        "created_at": now, "updated_at": now, "is_personal": False, "org_name": "Team", "project_name": None,
        "group_name": "Group", "agent_name": "Bot", "branch_name": "main", "assignee_name": "Owner",
        "connector_name": "Reports API",
        "pending_interaction": {
            "kind": "connector_auth", "interaction_id": "wait", "installation_id": "reports-1",
            "prompt": {"title": "sensitive"},
        },
    }
    conn = MagicMock()
    conn.execute.return_value.mappings.side_effect = [[row], [], [{"connection_id": "binding", "installation_id": "reports-1"}]]
    [item] = PostgresAttentionInbox(MagicMock())._collect_candidates(conn, CTX)
    assert item["visibility_scope"] == "assignee"
    assert item["eligible_principal_ids"] == ["owner"]
    assert item["type"] == "connector_auth"
    assert item["installation_id"] == "reports-1"
    assert item["session_id"] == "private"
    assert "sensitive" not in str(item)


def test_tenant_refresh_keeps_private_attention_event_on_owner_channel():
    from packages.platform_core.application.attention_service import AttentionService
    from packages.platform_core.domain.attention import BlockingAttentionItem

    now = datetime.now(UTC)
    item = BlockingAttentionItem(
        id="att", tenant_id="tenant", dedup_key="run:run:wait:wait",
        type="connector_auth", reason_code="connector_auth_expired", title="Reports", description="Reconnect",
        severity="critical", status="open", version=1, created_at=now, updated_at=now,
        group_id="group", session_id="private", installation_id="reports-1", assignee_id="owner",
    )
    repo, bus = MagicMock(), MagicMock()
    repo.sync_and_list_open.return_value = ([item], [{"event_type": "attention.created", "item": item}])
    AttentionService(repo=repo, event_bus=bus).notify_blocking_change(CTX, broadcast_tenant=True)
    assert [call.kwargs["principal_id"] for call in bus.publish_attention_event.call_args_list] == ["owner"]


def test_local_ledger_credential_is_bound_to_configured_endpoint(service):
    from packages.platform_core.application.agent_connectors import _is_read_request

    ledger = "http://127.0.0.1:28180/oa-api/ledger"
    definition = service._repo.get_definition
    definition.return_value = replace(
        definition.return_value, endpoint_url=ledger, oauth_config={"allowed_domains": ["127.0.0.1"]},
    )
    auth = service.authorize_runtime(CTX, "reports-1")
    assert _is_read_request(auth, ledger, "GET", None, None)
    for target in ("http://127.0.0.1:8080/oa-api/ledger", "http://127.0.0.1:28180/oa-api/orders"):
        assert not _is_read_request(auth, target, "GET", None, None)
