"""Block 6 hardening tests: quota isolation/locking, health 503 degradation, OpenBao retry, model resolution & probe."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest

from apps.api.routers.accounts import health
from packages.contracts.runtime import RuntimeModel
from packages.platform_core.adapters.models.catalog_factory import DeepAgentModelFactory
from packages.platform_core.adapters.openbao.vault import OpenBaoVaultAdapter
from packages.platform_core.adapters.postgres.quotas import QuotaPolicy, QuotaUsageSnapshot
from packages.platform_core.application.model_resolution import resolve_model
from packages.platform_core.application.quota_service import QuotaExceededError, QuotaService
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole


def _ctx(principal: str = "usr_admin", role: TenantRole = TenantRole.ORG_ADMIN) -> TenantContext:
    return TenantContext(tenant_id="ten_1", principal_id=principal, role=role)


def test_quota_set_policy_tenant_default_uses_exact_policy_not_admin_override() -> None:
    """Updating tenant default (principal_id=None) reads exact tenant row, not admin's personal override."""
    repo = MagicMock()
    repo.get_exact_policy.return_value = QuotaPolicy(tenant_id="ten_1", principal_id=None, max_active_runs=8)
    repo.get_effective_policy.return_value = QuotaPolicy(tenant_id="ten_1", principal_id="usr_admin", max_active_runs=99)
    repo.upsert_policy.side_effect = lambda ctx, pol: pol

    svc = QuotaService(repo=repo)
    saved = svc.set_policy(_ctx(), principal_id=None, max_workflow_concurrency=12)

    repo.get_exact_policy.assert_called_once_with(_ctx(), principal_id=None)
    assert saved.principal_id is None
    assert saved.max_active_runs == 8
    assert saved.max_workflow_concurrency == 12


def test_quota_get_policy_for_other_principal_requires_org_admin() -> None:
    """A regular member cannot inspect another user's quota override."""
    svc = QuotaService(repo=MagicMock())
    with pytest.raises(AuthorizationError):
        svc.get_policy(_ctx("usr_bob", TenantRole.MEMBER), principal_id="usr_alice")


def test_quota_enforce_uses_atomic_locked_read_and_raises_on_limit() -> None:
    """QuotaService.enforce uses read_locked_policy_and_usage when available and enforces limits."""
    repo = MagicMock()
    repo.read_locked_policy_and_usage.return_value = (
        QuotaPolicy(tenant_id="ten_1", max_active_runs=2, max_storage_bytes=1000),
        QuotaUsageSnapshot(
            active_runs=2, workflow_concurrency=0, group_concurrency=0, storage_bytes=900, knowledge_spaces=1
        ),
    )
    svc = QuotaService(repo=repo)
    with pytest.raises(QuotaExceededError, match="Active runs quota exceeded"):
        svc.enforce(_ctx(), "active_runs")
    with pytest.raises(QuotaExceededError, match="Storage quota exceeded"):
        svc.enforce(_ctx(), "storage_bytes", additional_bytes=200)
    svc.enforce(_ctx(), "storage_bytes", additional_bytes=100)


def test_health_endpoint_degrades_gracefully_with_503_on_dependency_exception() -> None:
    """/health catches exceptions per dependency and returns HTTP 503 degraded instead of HTTP 500."""
    container = SimpleNamespace(
        db=SimpleNamespace(ping=MagicMock(side_effect=RuntimeError("pg down"))),
        redis=SimpleNamespace(ping=MagicMock(return_value=True)),
        vault=SimpleNamespace(health=MagicMock(return_value=True)),
    )
    resp = health(container)  # type: ignore[arg-type]
    assert resp.status_code == 503
    assert b'"status":"degraded"' in resp.body
    assert b'"postgres":false' in resp.body

    ok_container = SimpleNamespace(
        db=SimpleNamespace(ping=MagicMock(return_value=True)),
        redis=SimpleNamespace(ping=MagicMock(return_value=True)),
        vault=SimpleNamespace(health=MagicMock(return_value=True)),
    )
    ok_resp = health(ok_container)  # type: ignore[arg-type]
    assert ok_resp.status_code == 200
    assert b'"status":"ok"' in ok_resp.body


def test_openbao_vault_retries_transient_503_and_handles_health_error() -> None:
    """OpenBaoVaultAdapter retries transient 503 before succeeding and catches errors in health()."""
    adapter = OpenBaoVaultAdapter(addr="http://127.0.0.1:28200", token="tok")
    attempts = {"n": 0}

    def fake_request(method: str, url: str, **kwargs):
        attempts["n"] += 1
        resp = MagicMock()
        if attempts["n"] == 1:
            resp.status_code = 503
            return resp
        resp.status_code = 200
        resp.json.return_value = {"data": {"data": {"api_key": "ok"}}}
        return resp

    adapter._client.request = fake_request  # type: ignore[method-assign]
    assert adapter.get_secret("path/1") == {"api_key": "ok"}
    assert attempts["n"] == 2

    adapter._client.get = MagicMock(side_effect=httpx.ConnectError("down"))  # type: ignore[method-assign]
    assert adapter.health() is False
    adapter.close()


def test_model_resolution_default_picks_first_allowed_model_and_probe_uses_16_tokens() -> None:
    """resolve_model('default', allowed=...) picks the first allowed option rather than failing on options[0]."""
    factory = MagicMock()
    factory.list_models.return_value = [
        SimpleNamespace(model_id="blocked-model", display_name="Blocked"),
        SimpleNamespace(model_id="allowed-model", display_name="Allowed"),
    ]
    factory.build_model.return_value = RuntimeModel(
        model_id="allowed-model", client=MagicMock()
    )
    res = resolve_model(
        factory, "default", ctx=_ctx(), project_id=None, session_id="s1", allowed={"allowed-model"}
    )
    assert res.model_id == "allowed-model"
    assert factory.build_model.call_args.args[0] == "allowed-model"

    # Probe uses max_tokens=16 (compatible with OpenAI Responses API minimum max_output_tokens=16).
    mock_client = MagicMock()
    DeepAgentModelFactory.probe(RuntimeModel(model_id="m1", client=mock_client))
    mock_client.bind.assert_called_once_with(max_tokens=16)
