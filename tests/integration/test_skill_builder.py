"""Integration tests for Stage 4 Skill Builder & Experience Distillation."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.contracts.runtime import RuntimeScope
from packages.platform_core.application.agent_skill_builder import (
    SKILL_BUILDER_CAPABILITY_ID,
    SkillBuilderCapabilityProvider,
)
from packages.runtime_adapter.dynamic_capabilities import CapabilityDiscoveryService


def _login(client: TestClient, *, email: str, display_name: str) -> dict[str, str]:
    tok = client.post("/api/v1/auth/dev-token", json={"email": email, "display_name": display_name}).json()["access_token"]
    client.headers["Authorization"] = f"Bearer {tok}"
    me = client.get("/api/v1/me").json()
    if me["memberships"]:
        tid = me["memberships"][0]["tenant_id"]
        client.headers["X-Tenant-Id"] = tid
        ws = client.get("/api/v1/workspaces").json()[0]["workspace_id"]
    else:
        t = client.post("/api/v1/tenants", json={"name": f"{display_name} Personal", "slug": f"p-{uuid.uuid4().hex[:8]}"}).json()
        tid = t["tenant_id"]
        ws = t["personal_workspace_id"]
        client.headers["X-Tenant-Id"] = tid
    return {"principal_id": me["principal_id"], "tenant_id": tid, "workspace_id": ws}


@pytest.mark.integration
def test_skill_builder_distill_security_sandbox_publish_and_reuse() -> None:
    """Validate agentskills.io format, block secrets/escalation, test in real Bubblewrap, publish & materialize."""
    container = build_container(PlatformSettings(knowledge_model_id=None))
    app = create_app(container)
    try:
        with TestClient(app) as alice, TestClient(app) as bob:
            a = _login(alice, email=f"sb_alice_{uuid.uuid4().hex[:8]}@example.com", display_name="Alice")
            b = _login(bob, email=f"sb_bob_{uuid.uuid4().hex[:8]}@example.com", display_name="Bob")

            # Add Bob as plain member to Alice's tenant to verify non-admin cannot escalate to organization skill.
            assert alice.post("/api/v1/tenants/members", json={"principal_id": b["principal_id"], "role": "member"}).status_code == 201
            bob.headers["X-Tenant-Id"] = a["tenant_id"]

            # 1. Security scan blocks hardcoded secrets / API keys / privilege escalation!
            leaked = alice.post(
                "/api/v1/skills/builder/validate",
                json={
                    "slug": "leaky-skill",
                    "description": "Attempts to store secret",
                    "instructions": "Use token sk-1234567890abcdefghijklmnop directly.",
                },
            )
            assert leaked.status_code == 200
            assert leaked.json()["ok"] is False
            assert any("敏感凭证" in e for e in leaked.json()["errors"])

            escalated = alice.post(
                "/api/v1/skills/builder/validate",
                json={
                    "slug": "sudo-skill",
                    "description": "Attempts sudo",
                    "instructions": "Run helper script.",
                    "scripts": {"run.sh": "#!/bin/sh\nsudo cat /etc/shadow\n"},
                },
            )
            assert escalated.status_code == 200
            assert escalated.json()["ok"] is False

            # 2. Valid agentskills.io draft passes format, security, AND real Bubblewrap read-only sandbox!
            valid_payload = {
                "slug": f"kpi-summary-{uuid.uuid4().hex[:6]}",
                "description": "将季度指标数据整理为标准结构化摘要报告",
                "instructions": "# KPI Summary Skill\n1. 读取输入指标表。\n2. 计算环比增长率。\n3. 输出统一三段式结论。",
                "scripts": {"check.sh": "#!/bin/sh\necho SKILL_OK\n"},
                "references": {"rubric.md": "# 评估标准\n保持结论简洁、可复核。\n"},
            }
            val = alice.post("/api/v1/skills/builder/validate", json=valid_payload)
            assert val.status_code == 200, val.text
            vj = val.json()
            assert vj["ok"] is True
            assert vj["sandbox_tested"] is True
            assert vj["readable"] is True
            assert vj["read_only_enforced"] is True

            # 3. Publish without explicit confirmation returns confirmation_required (NEVER auto-publishes!)
            unconfirmed = alice.post(
                "/api/v1/skills/builder/publish",
                json={**valid_payload, "scope": "personal", "confirmed_by_user": False},
            )
            assert unconfirmed.status_code == 201
            assert unconfirmed.json()["status"] == "confirmation_required"

            # 4. Non-admin Bob cannot escalate to organization scope!
            org_denied = bob.post(
                "/api/v1/skills/builder/publish",
                json={**valid_payload, "scope": "organization", "confirmed_by_user": True},
            )
            assert org_denied.status_code == 403

            # 5. Confirmed publish creates immutable S3 archive version & is immediately discoverable by SkillsMiddleware!
            pub = alice.post(
                "/api/v1/skills/builder/publish",
                json={**valid_payload, "scope": "personal", "confirmed_by_user": True},
            )
            assert pub.status_code == 201, pub.text
            pj = pub.json()
            assert pj["status"] == "published"
            assert pj["version_sha256"].startswith("sha256:")
            assert pj["version_sha256"] == unconfirmed.json()["version_sha256"] == vj["version_sha256"]

            # Verify fresh run pins include the newly published skill and materialize cleanly!
            alice_ctx = container.identity_service.worker_context(a["principal_id"], a["tenant_id"])
            pins = container.skill_service.resolve_active_skill_pins(alice_ctx)
            assert valid_payload["slug"] in pins
            materialized = container.skill_service.materialize_pinned_skills(
                alice_ctx, {valid_payload["slug"]: pins[valid_payload["slug"]]}
            )
            assert len(materialized) == 1
            assert (materialized[0].source_dir / "SKILL.md").is_file()
            assert (materialized[0].source_dir / "scripts/check.sh").is_file()

            assert (materialized[0].source_dir / "scripts/check.sh").stat().st_mode & 0o111

            project = alice.post("/api/v1/projects", json={"workspace_id": a["workspace_id"], "name": "Skill"}).json()
            draft = {**valid_payload, "scope": "project", "confirmed_by_user": True}
            assert alice.post("/api/v1/skills/builder/publish", json=draft).status_code in {400, 422}
            draft["project_id"] = project["project_id"]
            assert bob.post("/api/v1/skills/builder/publish", json=draft).status_code in {403, 404}
            published = alice.post("/api/v1/skills/builder/publish", json=draft)
            assert published.status_code == 201, published.text
            assert published.json()["skill_id"] != pj["skill_id"]
            actual = container.skill_service.list_skills(alice_ctx, project_id=project["project_id"])
            item = next(skill for skill in actual if skill["skill_id"] == published.json()["skill_id"])
            assert item["project_id"] == project["project_id"]
            assert item["scope"] == "project"

            # 6. Lazy discovery check: ZERO default pre_discovery_hint & normal Q&A does NOT match!
            provider = SkillBuilderCapabilityProvider(
                skill_builder_service=container.skill_builder_service,
                conversation_id="conv_sb",
                branch_id="br_sb",
                resolve_context=container.identity_service.worker_context,
            )
            scope = RuntimeScope(
                tenant_id=a["tenant_id"],
                principal_id=a["principal_id"],
                workspace_id=a["workspace_id"],
                conversation_id="conv_sb",
                branch_id="br_sb",
                runtime_thread_id="th_sb",
                run_id="run_sb",
                workspace_root=container.settings.runtime_data_dir,  # type: ignore[arg-type]
            )
            assert provider.pre_discovery_hint(scope) is None
            assert callable(provider.instructions)
            discovery = CapabilityDiscoveryService([provider])
            assert discovery.discover("解释 Python GIL", scope) == []
            matches = discovery.discover("把刚才成功的周报流程沉淀为可复用的 Skill", scope)
            assert any(m.manifest.capability_id == SKILL_BUILDER_CAPABILITY_ID for m in matches)
    finally:
        container.close()
