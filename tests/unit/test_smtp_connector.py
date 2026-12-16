"""Unit tests for native SMTP connector transport (SSRF policy, SMTP adapter, service & agent provider)."""

from __future__ import annotations

import socket
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

from packages.platform_core.adapters.email.smtp_client import send_smtp_email, verify_smtp_connection
from packages.platform_core.application.agent_connectors import ConnectorCapabilityProvider
from packages.platform_core.application.connector_service import AuthorizedConnectorContext, ConnectorService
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
from packages.platform_core.domain.network_policy import validate_outbound_smtp_url
from packages.platform_core.domain.tenancy import TenantContext, TenantRole


def _ctx(principal: str = "usr_alice") -> TenantContext:
    return TenantContext(tenant_id="ten_1", principal_id=principal, role=TenantRole.MEMBER)


def _public_addrinfo(*_args, **_kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("220.181.12.18", 465))]


class _FakeSMTP:
    def __init__(self, host: str, port: int, *, timeout: float = 15.0, context=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.context = context
        self.logged_in: tuple[str, str] | None = None
        self.starttls_called = False
        self.sent: list[tuple[object, str, list[str]]] = []
        self.refused: dict[str, tuple[int, bytes]] = {}
        self.fail_login_with: Exception | None = None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def ehlo(self):
        return (250, b"OK")

    def has_extn(self, name: str) -> bool:
        return name.lower() == "starttls"

    def starttls(self, context=None):
        self.starttls_called = True
        return (220, b"Ready")

    def login(self, user: str, password: str):
        if self.fail_login_with is not None:
            raise self.fail_login_with
        self.logged_in = (user, password)
        return (235, b"Auth OK")

    def noop(self):
        return (250, b"OK")

    def send_message(self, msg, from_addr: str, to_addrs: list[str]):
        self.sent.append((msg, from_addr, list(to_addrs)))
        return dict(self.refused)


def _smtp_auth_ctx() -> AuthorizedConnectorContext:
    now = datetime.now(UTC)
    defn = ConnectorDefinition(
        definition_id="cdef_smtp_1",
        tenant_id="ten_1",
        owner_principal_id="usr_alice",
        scope=ConnectorScope.PERSONAL,
        slug="mail_163",
        display_name="163 个人邮箱",
        description="SMTP 邮件通知",
        transport=ConnectorTransport.SMTP,
        endpoint_url="smtps://smtp.163.com:465",
        stdio_command=None,
        stdio_args=(),
        stdio_env_allowlist=(),
        auth_type=ConnectorAuthType.API_KEY,
        api_key_header="X-API-Key",
        oauth_config={},
        enabled=True,
        deleted_at=None,
        created_at=now,
        updated_at=now,
        project_id=None,
    )
    inst = ConnectorInstallation(
        installation_id="cinst_smtp_1",
        tenant_id="ten_1",
        definition_id=defn.definition_id,
        owner_principal_id="usr_alice",
        scope=ConnectorScope.PERSONAL,
        project_id=None,
        auth_mode=ConnectorAuthMode.PERSONAL_SECRET,
        service_credential_id=None,
        enabled=True,
        revoked_at=None,
        cached_tools=(
            {
                "name": "mcp__mail_163__send_email",
                "remote_name": "send_email",
                "description": "发送邮件",
            },
        ),
        last_tested_at=now,
        last_test_status="ok",
        last_test_error=None,
        created_at=now,
        updated_at=now,
        tool_policies={},
    )
    conn = ConnectorConnection(
        connection_id="cconn_smtp_1",
        tenant_id="ten_1",
        installation_id=inst.installation_id,
        principal_id="usr_alice",
        credential_id="cred_smtp_1",
        status=ConnectionStatus.ACTIVE,
        account_label="alice@163.com",
        scopes=(),
        token_expires_at=None,
        revoked_at=None,
        last_used_at=None,
        created_at=now,
        updated_at=now,
    )
    return AuthorizedConnectorContext(
        definition=defn,
        installation=inst,
        connection=conn,
        allowed_remote_tools=None,
        tool_policies={},
        max_calls_per_run=50,
        credential_id="cred_smtp_1",
    )


def test_validate_outbound_smtp_url_normalizes_and_blocks_ssrf() -> None:
    with patch("socket.getaddrinfo", _public_addrinfo):
        assert validate_outbound_smtp_url("smtps://smtp.163.com") == "smtps://smtp.163.com:465"
        assert validate_outbound_smtp_url("smtp://smtp.163.com") == "smtp://smtp.163.com:587"
        assert validate_outbound_smtp_url("smtps://smtp.163.com:465/") == "smtps://smtp.163.com:465"

    with pytest.raises(ValueError, match="smtp:// or smtps://"):
        validate_outbound_smtp_url("https://smtp.163.com:465")
    with pytest.raises(ValueError, match="embedded credentials"):
        validate_outbound_smtp_url("smtps://user:secret@smtp.163.com:465")
    with pytest.raises(ValueError, match="scheme, host, and optional port"):
        validate_outbound_smtp_url("smtps://smtp.163.com:465/send?token=1")
    with pytest.raises(AuthorizationError):
        validate_outbound_smtp_url("smtps://169.254.169.254:465")
    with pytest.raises(AuthorizationError):
        validate_outbound_smtp_url("smtps://100.100.100.200:465")
    with pytest.raises(AuthorizationError):
        validate_outbound_smtp_url("smtps://metadata.google.internal:465")


def test_smtp_client_verify_send_and_redact_password() -> None:
    instances: list[_FakeSMTP] = []

    def _make_ssl(host, port, *, timeout=15.0, context=None):
        s = _FakeSMTP(host, port, timeout=timeout, context=context)
        instances.append(s)
        return s

    def _make_starttls(host, port, *, timeout=15.0):
        s = _FakeSMTP(host, port, timeout=timeout)
        instances.append(s)
        return s

    with (
        patch("socket.getaddrinfo", _public_addrinfo),
        patch("smtplib.SMTP_SSL", side_effect=_make_ssl),
        patch("smtplib.SMTP", side_effect=_make_starttls),
    ):
        probe = verify_smtp_connection(
            "smtps://smtp.163.com:465",
            username="alice@163.com",
            password="secret-auth-code-xyz",
        )
        assert probe == {
            "ok": True,
            "host": "smtp.163.com",
            "port": 465,
            "scheme": "smtps",
            "account": "alice@163.com",
        }
        assert instances[-1].logged_in == ("alice@163.com", "secret-auth-code-xyz")

        receipt = send_smtp_email(
            "smtp://smtp.163.com:587",
            username="alice@163.com",
            password="secret-auth-code-xyz",
            to=["bob@163.com"],
            cc=["carol@163.com"],
            subject="【人工确认】预算审批",
            body="请审核预算申请。",
        )
        assert receipt["ok"] is True
        assert receipt["to"] == ["bob@163.com"]
        assert receipt["cc"] == ["carol@163.com"]
        assert instances[-1].starttls_called is True
        msg, from_addr, to_addrs = instances[-1].sent[0]
        assert from_addr == "alice@163.com"
        assert to_addrs == ["bob@163.com", "carol@163.com"]
        assert msg["Subject"] == "【人工确认】预算审批"

        # Auth error must NEVER leak plaintext SMTP auth code
        def _fail_ssl(host, port, *, timeout=15.0, context=None):
            s = _FakeSMTP(host, port, timeout=timeout, context=context)
            s.fail_login_with = RuntimeError("535 bad password secret-auth-code-xyz")
            return s

        with patch("smtplib.SMTP_SSL", side_effect=_fail_ssl):
            with pytest.raises(RuntimeError) as exc_info:
                verify_smtp_connection(
                    "smtps://smtp.163.com:465",
                    username="alice@163.com",
                    password="secret-auth-code-xyz",
                )
            assert "secret-auth-code-xyz" not in str(exc_info.value)
            assert "***" in str(exc_info.value)


def test_connector_service_smtp_test_invoke_and_agent_tool() -> None:
    auth_ctx = _smtp_auth_ctx()
    repo = MagicMock()
    repo.get_installation.return_value = auth_ctx.installation
    repo.get_definition.return_value = auth_ctx.definition
    audits = MagicMock()
    svc = ConnectorService(repo=repo, vault_service=MagicMock(), vault_port=MagicMock(), audits=audits)
    svc.authorize_runtime = MagicMock(return_value=auth_ctx)  # type: ignore[method-assign]
    svc._resolve_secret_material = MagicMock(  # type: ignore[method-assign]
        return_value=({"username": "alice@163.com", "password": "fake-secret-code"}, ("cred_smtp_1",))
    )

    with patch(
        "packages.platform_core.application.connector_service.verify_smtp_connection",
        return_value={"ok": True, "account": "alice@163.com"},
    ) as mock_verify:
        res = svc.test_installation(_ctx(), "cinst_smtp_1")
        assert res["ok"] is True
        assert res["tool_count"] == 1
        assert res["tools"][0]["name"] == "mcp__mail_163__send_email"
        mock_verify.assert_called_once_with(
            "smtps://smtp.163.com:465", username="alice@163.com", password="fake-secret-code"
        )
        repo.record_test_result.assert_called_once()

    with patch(
        "packages.platform_core.application.connector_service.send_smtp_email",
        return_value={"ok": True, "message_id": "<m1@163.com>", "to": ["alice@163.com"]},
    ) as mock_send:
        inv = svc.invoke_installation_tool(
            _ctx(),
            installation_id="cinst_smtp_1",
            tool_name="mcp__mail_163__send_email",
            arguments={
                "title": "【人工确认】测试单",
                "message": "请确认审批。",
                "recipients": ["alice@163.com"],
                "workflow_run_id": "wfr_test_1",
                "node_id": "n_review",
                "attachments": [{"file_id": "fil_1", "filename": "预算表.xlsx"}],
            },
        )
        assert inv["ok"] is True
        kwargs = mock_send.call_args.kwargs
        assert kwargs["subject"] == "【人工确认】测试单"
        assert "工作流运行 ID：wfr_test_1" in kwargs["body"]
        assert "审批节点：n_review" in kwargs["body"]
        assert "预算表.xlsx" in kwargs["body"]
        assert kwargs["to"] == ["alice@163.com"]

    # Agent provider exposes callable send_email tool for SMTP transport without MCP session
    from packages.contracts.capabilities import CapabilityActivationState, CapabilityStateRecord
    from packages.contracts.runtime import RuntimeScope

    provider = ConnectorCapabilityProvider(
        service=svc,
        initial_auth=auth_ctx,
        resolve_context=lambda p, t: TenantContext(tenant_id=t, principal_id=p, role=TenantRole.MEMBER),
        runs=MagicMock(),
    )
    assert provider.tool_names == ("mcp__mail_163__send_email",)
    scope = RuntimeScope(
        tenant_id="ten_1",
        principal_id="usr_alice",
        workspace_id="ws_1",
        conversation_id="conv_1",
        branch_id="br_1",
        run_id="run_1",
        runtime_thread_id="rt_1",
        workspace_root="/tmp/ws",
    )
    record = CapabilityStateRecord(
        run_id="run_1",
        branch_id="br_1",
        capability_id=provider.capability_id,
        capability_version=provider.capability_version,
        activation_state=CapabilityActivationState.ACTIVATED,
    )
    with patch.object(svc, "open_mcp_session", side_effect=AssertionError("Must not open MCP for SMTP")):
        tools = provider.build_tools(scope, record)
        assert len(tools) == 1
        assert tools[0].name == "mcp__mail_163__send_email"
