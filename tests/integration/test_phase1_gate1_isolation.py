"""Phase 1 — Gate 1 End-to-End Multi-Tenant Isolation Integration Suite.

Exercises ALL FIVE persistent WSL systemd services (PostgreSQL 17 + pgvector + RLS,
Redis 7, MinIO S3, OpenBao v2.7.3, Temporal Server) + FastAPI /api/v1 + deep_agent_cli.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import jwt
import pytest
from agent.runtime.approval_policy import Decision
from fastapi.testclient import TestClient
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import BaseTool
from langgraph.checkpoint.postgres import PostgresSaver
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from temporalio.client import Client as TemporalClient
from temporalio.worker import Worker

from apps.api.composition import PlatformContainer, build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.contracts.runtime import RuntimeScope
from packages.platform_core.adapters.postgres.approval_journal import PostgresApprovalJournal
from packages.platform_core.adapters.postgres.archives import PostgresArchiveSink
from packages.platform_core.adapters.postgres.checkpointer import TenantScopedCheckpointer
from packages.platform_core.adapters.postgres.leases import PostgresExecutionLeaseProvider
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.runtime_adapter import PlatformRunnerFactory
from tests.integration._temporal_workflow import AgentNodeVerificationWorkflow
from tests.integration.test_phase0_spikes import run_agent_node_activity


class HistoryMarkerModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "history-marker-model"

    def bind_tools(self, tools: Sequence[dict[str, Any] | type | BaseTool], **kwargs: Any) -> HistoryMarkerModel:
        del tools, kwargs
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        del stop, run_manager, kwargs
        humans = [str(m.content) for m in messages if m.type == "human"]
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=f"turns={len(humans)}|{'|'.join(humans)}"))])


def _mint_oidc_jwt(settings: PlatformSettings, *, sub: str, email: str, name: str) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": sub,
        "email": email,
        "name": name,
        "iss": settings.oidc_issuer,
        "aud": settings.oidc_audience,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=1)).timestamp()),
    }
    assert settings.oidc_hmac_secret is not None
    return jwt.encode(payload, settings.oidc_hmac_secret, algorithm="HS256")


@pytest.fixture(scope="module")
def gate1_env() -> Iterator[tuple[PlatformSettings, PlatformContainer, TestClient]]:
    settings = PlatformSettings()
    container = build_container(settings)
    app = create_app(container=container)
    client = TestClient(app)
    yield settings, container, client
    client.close()
    container.close()


@pytest.mark.integration
def test_gate1_full_multitenant_isolation(
    gate1_env: tuple[PlatformSettings, PlatformContainer, TestClient],
    tmp_path: Path,
) -> None:
    settings, container, client = gate1_env
    run_tag = uuid.uuid4().hex[:8]

    # ------------------------------------------------------------------
    # 0. Healthcheck & Role privilege verification (NOBYPASSRLS)
    # ------------------------------------------------------------------
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "postgres": True, "redis": True, "openbao": True}

    with container.db.unscoped_transaction() as conn:
        rol = conn.execute(
            text("SELECT current_user, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        ).one()
        assert rol[0] == "dap_app"
        assert rol[1] is False
        assert rol[2] is False

    # ------------------------------------------------------------------
    # 1. Authenticate 3 principals via OIDC JWT & provision 2 tenants
    #    - Tenant Alpha: Alice (org_admin), Bob (member)
    #    - Tenant Beta : Carol (org_admin)
    # ------------------------------------------------------------------
    alice_tok = _mint_oidc_jwt(settings, sub=f"oidc-alice-{run_tag}", email=f"alice+{run_tag}@alpha.io", name="Alice")
    bob_tok = _mint_oidc_jwt(settings, sub=f"oidc-bob-{run_tag}", email=f"bob+{run_tag}@alpha.io", name="Bob")
    carol_tok = _mint_oidc_jwt(settings, sub=f"oidc-carol-{run_tag}", email=f"carol+{run_tag}@beta.io", name="Carol")

    assert client.get("/api/v1/me").status_code == 401
    assert client.get("/api/v1/me", headers={"Authorization": "Bearer invalid.jwt.token"}).status_code == 401

    alice_me = client.get("/api/v1/me", headers={"Authorization": f"Bearer {alice_tok}"}).json()
    bob_me = client.get("/api/v1/me", headers={"Authorization": f"Bearer {bob_tok}"}).json()
    carol_me = client.get("/api/v1/me", headers={"Authorization": f"Bearer {carol_tok}"}).json()

    # Alice creates Tenant Alpha
    alpha_resp = client.post(
        "/api/v1/tenants",
        headers={"Authorization": f"Bearer {alice_tok}"},
        json={"name": f"Alpha Org {run_tag}", "slug": f"alpha-{run_tag}"},
    )
    assert alpha_resp.status_code == 201
    alpha_id = alpha_resp.json()["tenant_id"]
    alice_personal_ws = alpha_resp.json()["personal_workspace_id"]

    # Carol creates Tenant Beta
    beta_resp = client.post(
        "/api/v1/tenants",
        headers={"Authorization": f"Bearer {carol_tok}"},
        json={"name": f"Beta Org {run_tag}", "slug": f"beta-{run_tag}"},
    )
    assert beta_resp.status_code == 201
    beta_id = beta_resp.json()["tenant_id"]

    alice_hdrs = {"Authorization": f"Bearer {alice_tok}", "X-Tenant-Id": alpha_id}
    bob_hdrs = {"Authorization": f"Bearer {bob_tok}", "X-Tenant-Id": alpha_id}
    carol_hdrs = {"Authorization": f"Bearer {carol_tok}", "X-Tenant-Id": beta_id}

    # Alice invites Bob as regular member to Tenant Alpha
    add_bob = client.post(
        "/api/v1/tenants/members",
        headers=alice_hdrs,
        json={"principal_id": bob_me["principal_id"], "role": "member"},
    )
    assert add_bob.status_code == 201
    bob_personal_ws = add_bob.json()["personal_workspace_id"]

    # Alice creates a Team Workspace and Project in Alpha
    alpha_team_ws = client.post(
        "/api/v1/workspaces",
        headers=alice_hdrs,
        json={"name": "Alpha Engineering"},
    )
    assert alpha_team_ws.status_code == 201
    alpha_team_ws_id = alpha_team_ws.json()["workspace_id"]

    alpha_prj = client.post(
        "/api/v1/projects",
        headers=alice_hdrs,
        json={"workspace_id": alpha_team_ws_id, "name": "Alpha Secret Project"},
    )
    assert alpha_prj.status_code == 201
    alpha_prj_id = alpha_prj.json()["project_id"]

    # ------------------------------------------------------------------
    # 2. Boundary 1: PostgreSQL 17 RLS + Personal Workspace Privacy + Append-Only Audit
    # ------------------------------------------------------------------
    # Unscoped query as dap_app must return ZERO rows from RLS-protected tables.
    with container.db.unscoped_transaction() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM identity.tenants")).scalar() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM identity.workspaces")).scalar() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM identity.projects")).scalar() == 0
        assert conn.execute(text("SELECT COUNT(*) FROM audit.audit_events")).scalar() == 0

    # Personal Workspace isolation:
    # Alice sees her personal WS + Alpha team WS, NEVER Bob's personal WS (even as org_admin!).
    alice_ws_ids = {w["workspace_id"] for w in client.get("/api/v1/workspaces", headers=alice_hdrs).json()}
    assert alice_personal_ws in alice_ws_ids
    assert alpha_team_ws_id in alice_ws_ids
    assert bob_personal_ws not in alice_ws_ids

    # Bob sees his personal WS + Alpha team WS, NEVER Alice's personal WS!
    bob_ws_ids = {w["workspace_id"] for w in client.get("/api/v1/workspaces", headers=bob_hdrs).json()}
    assert bob_personal_ws in bob_ws_ids
    assert alpha_team_ws_id in bob_ws_ids
    assert alice_personal_ws not in bob_ws_ids

    # Audit table is append-only for dap_app (DELETE must fail at PostgreSQL privilege layer).
    alpha_ctx = TenantContext(tenant_id=alpha_id, principal_id=alice_me["principal_id"], role=TenantRole.ORG_ADMIN)
    bob_ctx = TenantContext(tenant_id=alpha_id, principal_id=bob_me["principal_id"], role=TenantRole.MEMBER)
    beta_ctx = TenantContext(tenant_id=beta_id, principal_id=carol_me["principal_id"], role=TenantRole.ORG_ADMIN)
    with pytest.raises(ProgrammingError), container.db.tenant_transaction(alpha_ctx) as conn:
        conn.execute(text("DELETE FROM audit.audit_events"))

    # ------------------------------------------------------------------
    # 3. Boundary 2: Never trust client X-Tenant-Id & RBAC checks
    # ------------------------------------------------------------------
    # Carol (Beta) tries spoofing X-Tenant-Id: Alpha -> 403 Forbidden!
    spoof_hdrs = {"Authorization": f"Bearer {carol_tok}", "X-Tenant-Id": alpha_id}
    assert client.get("/api/v1/workspaces", headers=spoof_hdrs).status_code == 403
    assert client.get("/api/v1/projects", headers=spoof_hdrs).status_code == 403
    assert client.get("/api/v1/audit/events", headers=spoof_hdrs).status_code == 403

    # Carol (with her own Beta header) tries to fetch Alpha's project by ID -> 404 (RLS hides it).
    assert client.get(f"/api/v1/projects/{alpha_prj_id}", headers=carol_hdrs).status_code == 404

    # Bob (regular member) cannot create team workspaces or read org audit logs -> 403.
    assert client.post("/api/v1/workspaces", headers=bob_hdrs, json={"name": "Unauthorized"}).status_code == 403
    assert client.get("/api/v1/audit/events", headers=bob_hdrs).status_code == 403

    # ------------------------------------------------------------------
    # 4. Boundary 3: MinIO / S3 Object Storage Isolation & Path Traversal
    # ------------------------------------------------------------------
    up_team = client.put(
        f"/api/v1/workspaces/{alpha_team_ws_id}/files/reports/q1.txt",
        headers=alice_hdrs,
        content=b"ALPHA_TEAM_REPORT",
    )
    assert up_team.status_code == 201
    assert up_team.json()["object_key"].startswith(f"tenants/{alpha_id}/workspaces/{alpha_team_ws_id}/")

    up_personal = client.put(
        f"/api/v1/workspaces/{alice_personal_ws}/files/diary.txt",
        headers=alice_hdrs,
        content=b"ALICE_PRIVATE_DIARY",
    )
    assert up_personal.status_code == 201

    # Bob can read Alpha team file, CANNOT read Alice's personal file!
    assert client.get(
        f"/api/v1/workspaces/{alpha_team_ws_id}/files/reports/q1.txt", headers=bob_hdrs
    ).content == b"ALPHA_TEAM_REPORT"
    assert client.get(
        f"/api/v1/workspaces/{alice_personal_ws}/files/diary.txt", headers=bob_hdrs
    ).status_code == 404

    # Carol (Beta) CANNOT read Alpha team file!
    assert client.get(
        f"/api/v1/workspaces/{alpha_team_ws_id}/files/reports/q1.txt", headers=carol_hdrs
    ).status_code == 404

    # Path traversal blocked via service layer.
    with pytest.raises(AuthorizationError, match="Path traversal"):
        container.storage_service.download_file(
            alpha_ctx, workspace_id=alpha_team_ws_id, relative_path="../escape/secret.txt"
        )

    # ------------------------------------------------------------------
    # 5. Boundary 4: LangGraph PostgresSaver Checkpoint Isolation
    # ------------------------------------------------------------------
    shared_guess_tid = f"shared_tid_{run_tag}"
    with PostgresSaver.from_conn_string(settings.pg_checkpoint_url) as raw_saver:
        raw_saver.setup()
        alpha_saver = TenantScopedCheckpointer(
            inner=raw_saver, registry=container.thread_registry, ctx=alpha_ctx
        )
        beta_saver = TenantScopedCheckpointer(
            inner=raw_saver, registry=container.thread_registry, ctx=beta_ctx
        )
        factory = PlatformRunnerFactory(runtime_data_dir=tmp_path / "runtime")

        scope_alpha = RuntimeScope(
            tenant_id=alpha_id,
            principal_id=alice_me["principal_id"],
            workspace_id=alpha_team_ws_id,
            conversation_id="conv_alpha",
            branch_id="branch_1",
            runtime_thread_id=shared_guess_tid,
            run_id=f"run_a1_{run_tag}",
            workspace_root=tmp_path / "ws_alpha",
        )
        r_a1 = factory.create_runner(scope=scope_alpha, model=HistoryMarkerModel(), checkpointer=alpha_saver)
        try:
            res_a1 = r_a1.invoke("ALPHA_CONFIDENTIAL_FACT")
            assert res_a1.status == "completed"
            assert "turns=1|ALPHA_CONFIDENTIAL_FACT" in (res_a1.output or "")
        finally:
            r_a1.close()

        # Carol (Beta) tries to use the EXACT SAME runtime_thread_id -> sees ZERO Alpha state!
        scope_beta = RuntimeScope(
            tenant_id=beta_id,
            principal_id=carol_me["principal_id"],
            workspace_id="ws_beta",
            conversation_id="conv_beta",
            branch_id="branch_1",
            runtime_thread_id=shared_guess_tid,
            run_id=f"run_b1_{run_tag}",
            workspace_root=tmp_path / "ws_beta",
        )
        r_b1 = factory.create_runner(scope=scope_beta, model=HistoryMarkerModel(), checkpointer=beta_saver)
        try:
            assert not r_b1.session_store.has_checkpoint(shared_guess_tid)
            res_b1 = r_b1.invoke("BETA_INDEPENDENT_TURN")
            assert "turns=1|BETA_INDEPENDENT_TURN" in (res_b1.output or "")
            assert "ALPHA_CONFIDENTIAL_FACT" not in (res_b1.output or "")
        finally:
            r_b1.close()

        # Alice resumes Turn 2 and recovers Turn 1 cleanly from PostgreSQL!
        r_a2 = factory.create_runner(scope=scope_alpha, model=HistoryMarkerModel(), checkpointer=alpha_saver)
        try:
            assert r_a2.session_store.has_checkpoint(shared_guess_tid)
            res_a2 = r_a2.invoke("ALPHA_SECOND_TURN")
            assert "turns=2|ALPHA_CONFIDENTIAL_FACT|ALPHA_SECOND_TURN" in (res_a2.output or "")
        finally:
            r_a2.close()

        # The index is private even in a team workspace. Rebuild the Runner and
        # the sink between compactions and verify persisted parent references.
        conv, branch = container.agent_run_service.create_conversation(alpha_ctx, workspace_id=alpha_team_ws_id)
        assert client.get("/api/v1/models").status_code == 401
        assert client.get(f"/api/v1/conversations/{conv.conversation_id}", headers=bob_hdrs).status_code == 404
        assert client.get(f"/api/v1/branches/{branch.branch_id}/messages", headers=bob_hdrs).status_code == 404
        for idx in range(2):
            scope = RuntimeScope(
                tenant_id=alpha_id, principal_id=alpha_ctx.principal_id, workspace_id=alpha_team_ws_id,
                conversation_id=conv.conversation_id, branch_id=branch.branch_id,
                runtime_thread_id=branch.runtime_thread_id, run_id=f"arch_{run_tag}_{idx}",
                workspace_root=tmp_path / "archives",
            )
            runner = factory.create_runner(
                scope=scope, model=HistoryMarkerModel(), checkpointer=alpha_saver,
                archive_sink=PostgresArchiveSink(container.db, alpha_ctx),
            )
            try:
                assert runner.invoke(f"constraint {idx}").status == "completed"
                assert runner.compact_context(force=True).status == "compacted"
                runner.sync_archives()
            finally:
                runner.close()
        query = text("SELECT archive_id, parent_id, checkpoint_ref FROM runtime.context_archives "
                     "WHERE branch_id=:branch ORDER BY created_at")
        with container.db.tenant_transaction(alpha_ctx) as conn:
            rows = conn.execute(query, {"branch": branch.branch_id}).all()
            assert len(rows) == 2
            assert rows[0].parent_id is None
            assert rows[1].parent_id == rows[0].archive_id
            assert rows[0].checkpoint_ref != rows[1].checkpoint_ref
        for other in (bob_ctx, beta_ctx):
            with container.db.tenant_transaction(other) as conn:
                assert not conn.execute(query, {"branch": branch.branch_id}).all()

    # Re-registering the same logical thread is idempotent even though both the composite PK
    # and scoped_thread_key unique constraint already match (the ON CONFLICT target must cover both).
    scoped_key = f"{alpha_id}:{shared_guess_tid}"
    container.thread_registry.register_thread(
        alpha_ctx,
        runtime_thread_id=shared_guess_tid,
        scoped_thread_key=scoped_key,
    )
    container.thread_registry.register_thread(
        alpha_ctx,
        runtime_thread_id=shared_guess_tid,
        scoped_thread_key=scoped_key,
    )
    assert container.thread_registry.resolve_scoped_thread_key(alpha_ctx, shared_guess_tid) == scoped_key

    # ------------------------------------------------------------------
    # 6. Boundary 5: Redis 7 Cache Isolation
    # ------------------------------------------------------------------
    cache_key = f"session:summary:{run_tag}"
    container.cache_service.set(alpha_ctx, cache_key, "ALPHA_CACHED_SECRET", ttl_seconds=60)
    assert container.cache_service.get(alpha_ctx, cache_key) == "ALPHA_CACHED_SECRET"
    assert container.cache_service.get(beta_ctx, cache_key) is None

    # ------------------------------------------------------------------
    # 7. Boundary 6: Distributed Leases (Fencing Token) + Durable ApprovalJournal
    # ------------------------------------------------------------------
    lease_thread = f"lease_thread_{run_tag}"
    alpha_leases = PostgresExecutionLeaseProvider(container.db, alpha_ctx, ttl_seconds=1)
    beta_leases = PostgresExecutionLeaseProvider(container.db, beta_ctx, ttl_seconds=10)

    lease1 = alpha_leases.try_acquire(lease_thread, owner_id="worker-1")
    assert lease1 is not None and lease1.fencing_token == 1
    # Duplicate acquisition in Alpha is rejected while active.
    assert alpha_leases.try_acquire(lease_thread, owner_id="worker-2") is None
    # Beta has completely isolated lease namespace (no existence oracle!).
    beta_lease = beta_leases.try_acquire(lease_thread, owner_id="beta-worker")
    assert beta_lease is not None and beta_lease.fencing_token == 1
    beta_lease.release()

    # After TTL expires, worker-2 takes over with monotonic fencing_token=2; stale worker-1 fails heartbeat.
    time.sleep(1.2)
    lease2 = alpha_leases.try_acquire(lease_thread, owner_id="worker-2")
    assert lease2 is not None and lease2.fencing_token == 2
    assert lease1.heartbeat() is False
    lease1.release()  # Stale release must NOT delete worker-2's lease.
    assert lease2.heartbeat() is True
    lease2.release()
    lease3 = alpha_leases.try_acquire(lease_thread, owner_id="worker-2")
    assert lease3 is not None and lease3.fencing_token > lease2.fencing_token
    alpha_leases.release(lease2)
    assert lease3.heartbeat()
    lease3.release()

    # Durable PostgreSQL ApprovalJournal isolation & replay prevention.
    journal_alpha = PostgresApprovalJournal(container.db, alpha_ctx)
    journal_beta = PostgresApprovalJournal(container.db, beta_ctx)
    ck = f"th_{run_tag}:deadbeef"
    journal_alpha.record(ck, Decision("allow", "safe"), "fp_1")
    assert journal_alpha.lookup(ck) == Decision("allow", "safe")
    assert journal_beta.lookup(ck) is None
    assert journal_alpha.claim(ck, "pending", "fp_1") is None
    assert journal_alpha.claim(ck, "pending", "fp_1") is not None  # Replay blocked!

    # ------------------------------------------------------------------
    # 8. Boundary 7: OpenBao Credential Vault Isolation + Default-Deny REVEAL + Audit
    # ------------------------------------------------------------------
    org_cred_resp = client.post(
        "/api/v1/credentials",
        headers=alice_hdrs,
        json={
            "name": "Alpha GitHub Token",
            "credential_type": "api_key",
            "scope": "organization",
            "secret_payload": {"token": "ghp_ALPHA_SUPER_SECRET_123"},
        },
    )
    assert org_cred_resp.status_code == 201
    org_cred_id = org_cred_resp.json()["credential_id"]
    assert "ghp_ALPHA_SUPER_SECRET_123" not in org_cred_resp.text

    personal_cred_resp = client.post(
        "/api/v1/credentials",
        headers=alice_hdrs,
        json={
            "name": "Alice Personal Key",
            "credential_type": "api_key",
            "scope": "personal",
            "secret_payload": {"key": "sk_ALICE_PERSONAL_999"},
        },
    )
    assert personal_cred_resp.status_code == 201
    personal_cred_id = personal_cred_resp.json()["credential_id"]

    # Granting REVEAL is forbidden by platform policy.
    assert (
        client.post(
            f"/api/v1/credentials/{org_cred_id}/grants",
            headers=alice_hdrs,
            json={"grantee_principal_id": bob_me["principal_id"], "permissions": ["USE", "REVEAL"]},
        ).status_code
        == 403
    )

    # Grant Bob USE permission on Alpha org credential.
    assert (
        client.post(
            f"/api/v1/credentials/{org_cred_id}/grants",
            headers=alice_hdrs,
            json={"grantee_principal_id": bob_me["principal_id"], "permissions": ["DISCOVER", "USE"]},
        ).status_code
        == 201
    )

    # Bob CAN use org credential internally via SecretBroker...
    resolved = container.vault_service.resolve_for_runtime_use(bob_ctx, org_cred_id)
    assert resolved == {"token": "ghp_ALPHA_SUPER_SECRET_123"}

    # ...but Bob CANNOT REVEAL it via HTTP API (403), and CANNOT access Alice's personal credential!
    assert client.get(f"/api/v1/credentials/{org_cred_id}/reveal", headers=bob_hdrs).status_code == 403
    assert client.get(f"/api/v1/credentials/{org_cred_id}/reveal", headers=alice_hdrs).status_code == 403
    with pytest.raises(ResourceNotFoundError):
        container.vault_service.resolve_for_runtime_use(bob_ctx, personal_cred_id)

    # Carol (Beta) sees ZERO Alpha credentials and CANNOT resolve Alpha credentials!
    assert client.get("/api/v1/credentials", headers=carol_hdrs).json() == []
    with pytest.raises(ResourceNotFoundError):
        container.vault_service.resolve_for_runtime_use(beta_ctx, org_cred_id)

    # Revocation deletes OpenBao secret and immediately blocks Bob's USE.
    assert client.post(f"/api/v1/credentials/{org_cred_id}/revoke", headers=alice_hdrs).status_code == 200
    with pytest.raises(AuthorizationError, match="revoked"):
        container.vault_service.resolve_for_runtime_use(bob_ctx, org_cred_id)

    # Audit log contains Alpha events (including denied reveal) and ZERO Beta events!
    alpha_audits = client.get("/api/v1/audit/events", headers=alice_hdrs).json()
    beta_audits = client.get("/api/v1/audit/events", headers=carol_hdrs).json()
    assert any(a["action"] == "credential.reveal" and a["outcome"] == "deny" for a in alpha_audits)
    assert all(a["tenant_id"] == alpha_id for a in alpha_audits)
    assert all(a["tenant_id"] == beta_id for a in beta_audits)


@pytest.mark.integration
@pytest.mark.asyncio
async def test_gate1_persistent_temporal_service_roundtrip(tmp_path: Path) -> None:
    """Verify persistent WSL systemd Temporal server (`127.0.0.1:27233`) runs a real Agent workflow."""
    settings = PlatformSettings()
    client = await TemporalClient.connect(settings.temporal_target)
    task_queue = f"gate1-verify-{uuid.uuid4().hex[:8]}"
    payload = {
        "runtime_dir": str(tmp_path / "runtime"),
        "workspace_dir": str(tmp_path / "ws"),
        "tenant_id": "tenant_gate1_temporal",
        "principal_id": "user_gate1_temporal",
        "thread_id": f"thread_{uuid.uuid4().hex[:8]}",
        "run_id": f"run_{uuid.uuid4().hex[:8]}",
        "prompt": "persistent_systemd_temporal_ok",
    }
    with ThreadPoolExecutor(max_workers=2) as executor:
        async with Worker(
            client,
            task_queue=task_queue,
            workflows=[AgentNodeVerificationWorkflow],
            activities=[run_agent_node_activity],
            activity_executor=executor,
        ):
            res = await client.execute_workflow(
                AgentNodeVerificationWorkflow.run,
                payload,
                id=f"wf-gate1-{uuid.uuid4().hex[:8]}",
                task_queue=task_queue,
            )
    assert res["status"] == "completed"
    assert "persistent_systemd_temporal_ok" in res["output"]

def test_production_app_has_no_dev_issuer(gate1_env):
    from dataclasses import replace

    _settings, container, _ = gate1_env
    production = PlatformSettings(
        environment="production", oidc_jwks_url="https://id.example/keys", oidc_algorithms="RS256",
    )
    app = create_app(container=replace(container, settings=production))
    assert "/api/v1/auth/dev-token" not in app.openapi()["paths"]
    with TestClient(app) as client:
        assert client.post("/api/v1/auth/dev-token", json={}).status_code == 404
