"""Actual workflow → connector decisions, with all outbound delivery replaced by spies."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from packages.platform_core.application.connector_service import ConnectorService
from packages.platform_core.application.workflow_service import WorkflowService
from packages.platform_core.domain.connectors import ConnectorScope
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.scope import ResourceAction
from packages.platform_core.domain.tenancy import ProjectRole
from tests.unit.test_smtp_connector import _ctx, _smtp_auth_ctx


@pytest.mark.parametrize(("name", "allowed"), [
    ("owner-manual-remote", True), ("owner-manual-local", True), ("owner-chat", True),
    ("group-private", False), ("schedule-private", False), ("schedule-old-metadata", False),
    ("inherited-private-denial", False), ("tenant-private", False), ("tenant-shared", True),
    ("project-private", False), ("project-editor", True), ("project-viewer", False),
    ("cross-project-no-link", False), ("cross-project-read", False), ("cross-project-use", True),
    ("cross-project-viewer", False), ("project-no-membership-adapter", False),
    ("project-no-scope-id", False), ("no-installation", False), ("no-definition", False),
    ("revoked", False), ("disabled", False), ("no-account", False),
    ("no-grant-match", False), ("empty-inherited-allowlist", False), ("grant-remote", True),
    ("grant-local", True), ("grant-restricted", False), ("wrong-owner", False),
    ("missing-workflow", False), ("unknown-source", False), ("empty-metadata", False),
    ("scope-revoked-after-start", False), ("other-principal", False), ("archived", False),
    ("group-shared", True), ("schedule-shared", True), ("schedule-old-flag", False),
    ("api", True), ("subagent", True), ("wrong-tenant", False), ("missing-grants", False),
    ("invalid-scope", False), ("account-switched", False), ("project-reassigned", False),
    ("foreign-definition", False), ("connection-reassigned", False), ("grant-deny-overrides", False),
])
def test_workflow_connector_authorization_matrix(name, allowed):
    ctx, auth = _ctx(), _smtp_auth_ctx()
    project = name.startswith(("project-", "cross-project-"))
    owner = "other" if name == "wrong-owner" else ctx.principal_id
    visibility = "project" if project else "tenant" if name.startswith("tenant-") else "personal"
    wf = SimpleNamespace(
        workflow_id="wf", project_id="destination" if project else None,
        visibility=visibility, owner_principal_id=owner, archived=name == "archived",
    )
    scope = ConnectorScope.PERSONAL
    if name in {"tenant-shared", "group-shared", "schedule-shared"}:
        scope = ConnectorScope.ORGANIZATION
    if project and name != "project-private":
        scope = ConnectorScope.PROJECT
    project_id = ("source" if name.startswith("cross-project-") else "destination") if scope == ConnectorScope.PROJECT else None
    inst = replace(
        auth.installation, scope="unrecognized" if name == "invalid-scope" else scope, enabled=name != "disabled",
        tenant_id="other" if name == "wrong-tenant" else ctx.tenant_id,
        tool_policies={"send_email": "deny"} if name == "grant-deny-overrides" else {},
        project_id=None if name == "project-no-scope-id" else project_id,
        revoked_at=auth.installation.created_at if name == "revoked" else None,
    )
    connector_repo, workflow_repo = MagicMock(), MagicMock()
    connector_repo.get_installation.return_value = None if name == "no-installation" else inst
    connector_repo.get_definition.return_value = None if name == "no-definition" else replace(
        auth.definition, scope=scope, tenant_id="other" if name == "foreign-definition" else ctx.tenant_id,
    )
    connector_repo.get_user_connection.return_value = None if name == "no-account" else replace(
        auth.connection, principal_id="other" if name == "account-switched" else ctx.principal_id,
        installation_id="other" if name == "connection-reassigned" else inst.installation_id,
    )
    workflow_repo.get_workflow.return_value = None if name == "missing-workflow" else wf
    connector_repo.list_grants.return_value = None if name == "missing-grants" else []
    if name in {"no-grant-match", "grant-local", "grant-remote", "grant-restricted", "grant-deny-overrides"}:
        grant = {
            "grant-local": "mcp__mail_163__send_email",
            "grant-remote": "send_email",
            "grant-deny-overrides": "send_email",
        }.get(name, "something_else")
        connector_repo.list_grants.return_value = [SimpleNamespace(
            enabled=True, revoked_at=None, principal_id="other" if name == "no-grant-match" else ctx.principal_id,
            project_id=None, allowed_tools=(grant,), tool_policies={"send_email": "allow"}, max_calls_per_run=5,
        )]
    members, links, smtp = MagicMock(), MagicMock(), MagicMock()
    if name in {"project-viewer", "cross-project-viewer"}:
        members.require_project_access.side_effect = AuthorizationError("Editor required")
    action = ResourceAction.READ if name == "cross-project-read" else ResourceAction.USE
    links.list_links.return_value = [] if name == "cross-project-no-link" else [SimpleNamespace(granted_actions={action})]
    connectors = ConnectorService(
        repo=connector_repo, vault_service=MagicMock(), vault_port=MagicMock(), smtp=smtp,
        tenancy=None if name == "project-no-membership-adapter" else members, resource_links=links,
    )
    connectors._resolve_secret_material = MagicMock(return_value=({"username": "demo", "password": "test"}, ()))
    service = WorkflowService(
        repo=workflow_repo, tenancy=members, audits=MagicMock(), agent_run_service=None,
        file_service=None, connector_service=connectors,
    )
    schedule = name.startswith("schedule-")
    source = {
        "group-private": "group", "group-shared": "group", "owner-chat": "chat",
        "api": "api", "subagent": "subagent", "unknown-source": "missing",
    }.get(name, "workflow")
    metadata = {
        "execution_source": "schedule" if schedule and name != "schedule-old-flag" else source,
        "workflow_project_id": "other" if name == "project-reassigned" else wf.project_id,
        "execution_principal_id": "other" if name == "other-principal" else ctx.principal_id,
        "allowed_connector_ids": [] if name == "empty-inherited-allowlist" else [inst.installation_id],
        "forbid_personal_resources": name == "inherited-private-denial",
        "workflow_visibility": "tenant" if name == "scope-revoked-after-start" else visibility,
    }
    run = SimpleNamespace(
        workflow_id="wf", trigger_type="schedule" if schedule else "manual",
        dsl_snapshot={} if name == "schedule-old-metadata" else {
            "metadata": {"execution_auth": {} if name == "empty-metadata" else metadata},
        },
    )
    called_name = "mcp__mail_163__send_email" if name in {"owner-manual-local", "grant-remote"} else "send_email"

    logs = []

    def invoke():
        return service._authorize_and_invoke_connector_tool(
            ctx, run=run, connector_id=inst.installation_id, tool_name=called_name,
            arguments={"subject": "demo"}, node_logs=logs,
        )

    if allowed:
        invoke()
        smtp.send_smtp_email.assert_called_once()
        connector_repo.get_installation.assert_called_once()
        connector_repo.get_definition.assert_called_once()
        if project:
            members.require_project_access.assert_called_with(ctx, "destination", minimum_role=ProjectRole.EDITOR)
    else:
        with pytest.raises(AuthorizationError):
            invoke()
        assert not logs
        smtp.send_smtp_email.assert_not_called()
        connectors._resolve_secret_material.assert_not_called()
