"""Unit tests closing the 4 pre-F1 security gates: SSRF, OAuth CSRF/TTL, MCP safety classification, and active skill snapshot lock."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from packages.platform_core.application.connector_service import ConnectorService
from packages.platform_core.application.worker_reconciler import cleanup_stale_snapshots
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.network_policy import validate_git_repo_url, validate_outbound_http_url
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.runtime_adapter.event_projector import approval_risk_level
from packages.runtime_adapter.skills_mount import acquire_snapshot_lock, release_snapshot_lock


def test_ssrf_blocks_metadata_private_and_prod_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    # Always blocked even in development
    for bad in [
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://10.0.0.5:8080/mcp",
        "http://192.168.1.10/v1",
        "http://172.16.0.2/v1",
        "http://0.0.0.0:8000/v1",
    ]:
        with pytest.raises(AuthorizationError):
            validate_outbound_http_url(bad, purpose="test")

    # Loopback & file:// Git blocked in production
    monkeypatch.setenv("DAP_ENVIRONMENT", "production")
    monkeypatch.delenv("DAP_ALLOW_LOOPBACK_URLS", raising=False)
    monkeypatch.delenv("DAP_ALLOW_LOCAL_GIT_FILE", raising=False)
    with pytest.raises(AuthorizationError):
        validate_outbound_http_url("http://127.0.0.1:8080/mcp", purpose="test")
    with pytest.raises(AuthorizationError):
        validate_outbound_http_url("http://localhost:8080/v1", purpose="test")
    with pytest.raises(AuthorizationError):
        validate_git_repo_url("file:///tmp/repo")


def test_connector_tool_policies_only_allow_or_deny_and_risk_level_helper() -> None:
    # Connector tool_policies no longer support CLI-style 'ask' approval prompts; only allow/deny are valid.
    from packages.platform_core.adapters.postgres.connectors import ConnectorScope

    ctx = TenantContext(tenant_id="ten_1", principal_id="usr_1", role=TenantRole.ORG_ADMIN)
    repo = MagicMock()
    repo.get_installation.return_value = SimpleNamespace(
        installation_id="inst_1",
        definition_id="def_1",
        scope=ConnectorScope.ORGANIZATION,
        owner_principal_id=None,
        project_id=None,
        revoked_at=None,
    )
    svc = ConnectorService(repo=repo, vault_service=MagicMock(), vault_port=MagicMock())
    with pytest.raises(ValueError, match="expected 'allow' or 'deny'"):
        svc.update_installation(ctx, installation_id="inst_1", tool_policies={"create_ticket": "ask"})

    # Server-trusted approval_risk_level helper remains available for audit/display classification
    assert approval_risk_level({"name": "mcp__ticketops__create_ticket"}) == "high"
    assert approval_risk_level({"name": "delete_file"}) == "high"
    assert approval_risk_level({"name": "execute", "args": {"command": "rm -rf files/"}}) == "high"
    assert approval_risk_level({"name": "execute", "args": {"command": "pytest -q"}}) == "standard"
    assert approval_risk_level({"name": "write_file"}) == "standard"
    assert approval_risk_level({"name": "unknown_custom_tool"}) == "high"


def test_oauth_complete_requires_matching_state_redirect_and_ttl() -> None:
    ctx = TenantContext(tenant_id="ten_1", principal_id="usr_1", role=TenantRole.ORG_ADMIN)
    repo = MagicMock()
    repo.get_installation.return_value = SimpleNamespace(
        installation_id="inst_1", definition_id="def_1", revoked_at=None
    )
    repo.get_definition.return_value = SimpleNamespace(
        definition_id="def_1",
        auth_type=SimpleNamespace(value="oauth"),
        oauth_config={
            "authorize_url": "https://auth.example.com/authorize",
            "token_url": "https://auth.example.com/token",
            "client_id": "cid",
        },
    )
    from packages.platform_core.adapters.postgres.connectors import ConnectorAuthType

    repo.get_definition.return_value.auth_type = ConnectorAuthType.OAUTH
    vault_port = MagicMock()
    svc = ConnectorService(repo=repo, vault_service=MagicMock(), vault_port=vault_port)

    # 1. Missing state rejected
    with pytest.raises(AuthorizationError, match="state"):
        svc.complete_oauth(ctx, installation_id="inst_1", code="abc", redirect_uri="https://app.example.com/cb", state="")

    # 2. Mismatched redirect_uri rejected
    vault_port.get_secret.return_value = {
        "installation_id": "inst_1",
        "redirect_uri": "https://app.example.com/cb",
        "created_at": datetime.now(UTC).isoformat(),
    }
    with pytest.raises(AuthorizationError, match="Invalid or mismatched"):
        svc.complete_oauth(
            ctx,
            installation_id="inst_1",
            code="abc",
            redirect_uri="https://evil.example.com/cb",
            state="st_1",
        )

    # 3. Expired state rejected (>10 min old)
    vault_port.get_secret.return_value = {
        "installation_id": "inst_1",
        "redirect_uri": "https://app.example.com/cb",
        "created_at": (datetime.now(UTC) - timedelta(minutes=15)).isoformat(),
    }
    with pytest.raises(AuthorizationError, match="expired"):
        svc.complete_oauth(
            ctx,
            installation_id="inst_1",
            code="abc",
            redirect_uri="https://app.example.com/cb",
            state="st_old",
        )


def test_cleanup_stale_snapshots_skips_active_locked_snapshot(tmp_path: Path) -> None:
    snap_base = tmp_path / "skill_snapshots"
    active_dir = snap_base / "run-active123"
    orphan_dir = snap_base / "run-orphan456"
    active_dir.mkdir(parents=True)
    orphan_dir.mkdir(parents=True)
    (active_dir / "SKILL.md").write_text("active", encoding="utf-8")
    (orphan_dir / "SKILL.md").write_text("orphan", encoding="utf-8")

    # Backdate both directories to 2 hours ago
    old_ts = os.path.getmtime(active_dir) - 7200
    os.utime(active_dir, (old_ts, old_ts))
    os.utime(orphan_dir, (old_ts, old_ts))

    lock_handle = acquire_snapshot_lock(active_dir)
    try:
        removed = cleanup_stale_snapshots(tmp_path, max_age_seconds=0.0)
        assert removed == 1
        assert active_dir.is_dir(), "Active locked snapshot MUST NOT be deleted!"
        assert not orphan_dir.exists(), "Orphan unlocked snapshot SHOULD be cleaned up"
    finally:
        release_snapshot_lock(active_dir, lock_handle)

    # Once released, cleanup removes it cleanly
    removed2 = cleanup_stale_snapshots(tmp_path, max_age_seconds=0.0)
    assert removed2 == 1
    assert not active_dir.exists()
