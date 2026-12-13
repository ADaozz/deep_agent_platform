"""Integration tests for V3.0 Section IV: Skill Center (agentskills.io, ZIP/Git import, immutable versions, Bubblewrap sandbox, progressive disclosure)."""

from __future__ import annotations

import io
import shutil
import subprocess
import uuid
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from apps.api.composition import build_container
from apps.api.main import create_app
from apps.api.settings import PlatformSettings
from packages.platform_core.application.skill_service import parse_agentskills_markdown
from tests.integration.test_knowledge import login


def _make_skill_md(name: str, description: str, body: str) -> str:
    return (
        "---\n"
        f"name: {name}\n"
        f"description: {description}\n"
        "license: MIT\n"
        "compatibility: python3\n"
        "allowed-tools: read_file bash\n"
        "metadata:\n"
        "  author: platform-qa\n"
        "---\n\n"
        f"{body}\n"
    )


def test_agentskills_spec_validation() -> None:
    parsed = parse_agentskills_markdown(
        _make_skill_md("invoice-audit", "Audit PDF and CSV invoices", "# Steps\n1. Inspect totals.")
    )
    assert parsed["name"] == "invoice-audit"
    assert parsed["description"] == "Audit PDF and CSV invoices"
    assert parsed["allowed_tools"] == ("read_file", "bash")
    assert parsed["metadata"]["author"] == "platform-qa"

    for bad in [
        "---\nname: Bad Name\ndescription: x\n---\nbody",
        "---\nname: -bad\ndescription: x\n---\nbody",
        "---\nname: only-name\n---\nbody",
        "---\nname: no-body\ndescription: x\n---\n   ",
        "no frontmatter at all",
    ]:
        try:
            parse_agentskills_markdown(bad)
            raise AssertionError(f"Expected ValueError for invalid SKILL.md: {bad!r}")
        except ValueError:
            pass


def test_skill_center_upload_zip_git_immutable_versions_sandbox_and_runtime(tmp_path: Path) -> None:
    container = build_container(PlatformSettings(knowledge_model_id=None))
    dispatched: list[dict[str, str]] = []
    container.agent_run_service._dispatch = lambda ref: dispatched.append(ref)
    app = create_app(container=container)

    try:
        with TestClient(app) as client_owner, TestClient(app) as client_member:
            ws_org = login(client_owner)
            org_id = client_owner.headers["X-Tenant-Id"]
            owner_me = client_owner.get("/api/v1/me").json()

            # Register member user and invite into owner's org as MEMBER
            login(client_member)
            member_me = client_member.get("/api/v1/me").json()
            r_inv = client_owner.post(
                "/api/v1/tenants/members",
                json={"principal_id": member_me["principal_id"], "role": "member"},
            )
            assert r_inv.status_code == 201, r_inv.text
            client_member.headers["X-Tenant-Id"] = org_id

            # 1. Personal skill upload v1 + v2 -> immutable version history & reloadability
            slug_personal = f"memo-fmt-{uuid.uuid4().hex[:6]}"
            r_v1 = client_owner.post(
                "/api/v1/skills",
                json={
                    "scope": "personal",
                    "files": {
                        "SKILL.md": _make_skill_md(
                            slug_personal,
                            "Format release memos with strict v1 marker",
                            "SECRET_BODY_V1_MARKER: Always start memos with [V1-HEADER].",
                        ),
                        "scripts/check.py": "print('v1-ok')\n",
                    },
                },
            )
            assert r_v1.status_code == 201, r_v1.text
            skill_id = r_v1.json()["skill"]["skill_id"]
            v1_sha = r_v1.json()["version"]["version_sha256"]

            # Upload v2 with different content
            r_v2 = client_owner.post(
                "/api/v1/skills",
                json={
                    "scope": "personal",
                    "files": {
                        "SKILL.md": _make_skill_md(
                            slug_personal,
                            "Format release memos with strict v2 marker",
                            "SECRET_BODY_V2_MARKER: Always start memos with [V2-HEADER].",
                        ),
                        "scripts/check.py": "print('v2-ok')\n",
                    },
                },
            )
            assert r_v2.status_code == 201, r_v2.text
            v2_sha = r_v2.json()["version"]["version_sha256"]
            assert v1_sha != v2_sha

            vers = client_owner.get(f"/api/v1/skills/{skill_id}/versions")
            assert vers.status_code == 200
            ver_shas = {v["version_sha256"] for v in vers.json()}
            assert {v1_sha, v2_sha}.issubset(ver_shas)

            # Wipe local cache to prove historical v1 reloads cleanly from immutable S3 archive
            owner_ctx = container.identity_service.worker_context(owner_me["principal_id"], org_id)
            cache_dir = container.skill_service._cache_root / org_id / skill_id
            shutil.rmtree(cache_dir, ignore_errors=True)
            pins_v1 = container.skill_service.materialize_pinned_skills(owner_ctx, {slug_personal: v1_sha})
            assert len(pins_v1) == 1
            assert "SECRET_BODY_V1_MARKER" in (pins_v1[0].source_dir / "SKILL.md").read_text(encoding="utf-8")

            # Verify Bubblewrap sandbox test mounts strictly read-only
            t_res = client_owner.post(f"/api/v1/skills/{skill_id}/test", json={"version_sha256": v1_sha})
            assert t_res.status_code == 200, t_res.text
            assert t_res.json()["ok"] is True
            assert t_res.json()["readable"] is True
            assert t_res.json()["read_only_enforced"] is True

            # Verify personal skill is NOT visible to Org Member (isolation)
            member_skills = client_member.get("/api/v1/skills").json()
            assert slug_personal not in {s["slug"] for s in member_skills}

            # Verify Member CANNOT publish org-scoped skill (RBAC)
            r_forbidden = client_member.post(
                "/api/v1/skills",
                json={
                    "scope": "organization",
                    "files": {"SKILL.md": _make_skill_md("org-forbidden", "Should fail", "body")},
                },
            )
            assert r_forbidden.status_code == 403

            # 2. ZIP import (org scope by Owner) -> visible to Member!
            slug_zip = f"zip-skill-{uuid.uuid4().hex[:6]}"
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.writestr(
                    f"{slug_zip}/SKILL.md",
                    _make_skill_md(slug_zip, "Imported from ZIP package", "# Usage\nRun helper script."),
                )
                zf.writestr(f"{slug_zip}/references/guide.txt", "Reference detail from ZIP")
            r_zip = client_owner.post(
                "/api/v1/skills/import/zip",
                data={"scope": "organization"},
                files={"file": (f"{slug_zip}.zip", buf.getvalue(), "application/zip")},
            )
            assert r_zip.status_code == 201, r_zip.text
            zip_skill_id = r_zip.json()["skill"]["skill_id"]
            assert any(s["slug"] == slug_zip for s in client_member.get("/api/v1/skills").json())

            # Reject zip-slip traversal
            bad_buf = io.BytesIO()
            with zipfile.ZipFile(bad_buf, "w") as zf:
                zf.writestr("../escape.txt", "evil")
            r_bad_zip = client_owner.post(
                "/api/v1/skills/import/zip",
                data={"scope": "personal"},
                files={"file": ("evil.zip", bad_buf.getvalue(), "application/zip")},
            )
            assert r_bad_zip.status_code in (400, 422)

            # 3. Git pinned-ref import from a real local file:// git repo
            slug_git = f"git-skill-{uuid.uuid4().hex[:6]}"
            git_repo = tmp_path / "skill_git_repo"
            (git_repo / "skills" / slug_git).mkdir(parents=True)
            (git_repo / "skills" / slug_git / "SKILL.md").write_text(
                _make_skill_md(slug_git, "Imported from pinned Git commit", "# Git Skill\nPinned content v1."),
                encoding="utf-8",
            )
            subprocess.run(["git", "init", str(git_repo)], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(git_repo), "config", "user.email", "qa@example.com"], check=True)
            subprocess.run(["git", "-C", str(git_repo), "config", "user.name", "QA"], check=True)
            subprocess.run(["git", "-C", str(git_repo), "add", "."], check=True)
            subprocess.run(["git", "-C", str(git_repo), "commit", "-m", "v1"], check=True, capture_output=True)
            sha1 = subprocess.run(
                ["git", "-C", str(git_repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
            ).stdout.strip()

            r_git = client_owner.post(
                "/api/v1/skills/import/git",
                json={
                    "scope": "personal",
                    "repo_url": f"file://{git_repo}",
                    "ref": sha1,
                    "subpath": f"skills/{slug_git}",
                },
            )
            assert r_git.status_code == 201, r_git.text
            assert r_git.json()["version"]["source_type"] == "git"
            assert sha1 in (r_git.json()["version"]["source_ref"] or "")

            # 4. Project binding pins an explicit historical version (v1) even when active_version is v2
            proj = client_owner.post(
                "/api/v1/projects",
                json={"workspace_id": ws_org, "name": "SkillProj"},
            ).json()
            proj_id = proj["project_id"]

            r_bind = client_owner.put(
                f"/api/v1/projects/{proj_id}/skills/{skill_id}",
                json={"pinned_version": v1_sha},
            )
            assert r_bind.status_code == 200, r_bind.text
            bound_list = client_owner.get(f"/api/v1/projects/{proj_id}/skills").json()
            assert any(b["skill_id"] == skill_id and b["pinned_version"] == v1_sha for b in bound_list)

            # Verify progressive disclosure through the REAL PlatformRunnerFactory + loopback OpenAI server:
            # 1) First LLM request includes skill metadata & /platform-skills/{slug}/SKILL.md
            # 2) First LLM request does NOT pre-inject the full SKILL.md body (SECRET_BODY_V1_MARKER)
            import json
            import threading
            from http.server import BaseHTTPRequestHandler, HTTPServer

            captured_requests: list[dict] = []

            class _InspectHandler(BaseHTTPRequestHandler):
                def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                    return

                def do_POST(self) -> None:  # noqa: N802
                    length = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                    captured_requests.append(body)
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    chunk = {
                        "id": "chatcmpl-skill",
                        "object": "chat.completion.chunk",
                        "created": 1700000000,
                        "model": body.get("model", "gpt-skill-test"),
                        "choices": [{"index": 0, "delta": {"role": "assistant", "content": "SKILL-VERIFIED"}, "finish_reason": None}],
                    }
                    done = {
                        "id": "chatcmpl-skill",
                        "object": "chat.completion.chunk",
                        "created": 1700000000,
                        "model": body.get("model", "gpt-skill-test"),
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    }
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode("utf-8"))
                    self.wfile.write(f"data: {json.dumps(done)}\n\n".encode("utf-8"))
                    self.wfile.write(b"data: [DONE]\n\n")

            httpd = HTTPServer(("127.0.0.1", 0), _InspectHandler)
            th = threading.Thread(target=httpd.serve_forever, daemon=True)
            th.start()
            try:
                model_id = "test/skill-run-model"
                r_mc = client_owner.post(
                    "/api/v1/model-configs",
                    json={
                        "scope": "personal",
                        "model_id": model_id,
                        "display_name": "Skill Test Model",
                        "model_name": "gpt-skill-test",
                        "base_url": f"http://127.0.0.1:{httpd.server_port}/v1",
                        "is_default": True,
                    },
                )
                assert r_mc.status_code == 201, r_mc.text

                # Start a run in that project -> verify run pins v1_sha for slug_personal (not v2_sha!)
                conv = client_owner.post(
                    "/api/v1/conversations",
                    json={"workspace_id": ws_org, "project_id": proj_id, "title": "Skill Pin Run", "model_id": model_id},
                ).json()
                run_resp = client_owner.post(
                    f"/api/v1/branches/{conv['default_branch_id']}/runs",
                    json={"prompt": "检查技能版本", "model_id": model_id},
                )
                assert run_resp.status_code == 202, run_resp.text
                run_id = run_resp.json()["run_id"]
                run_rec = container.agent_run_service.get_run(owner_ctx, run_id)
                assert run_rec.skill_versions[slug_personal] == v1_sha
                assert slug_zip in run_rec.skill_versions

                # Execute turn synchronously in-process using the real AgentRunService + Bubblewrap + Core SkillsMiddleware
                from contextlib import nullcontext

                container.agent_run_service.execute_turn(owner_ctx, dispatched[-1], lambda _r: nullcontext())
                assert captured_requests, "Expected real model HTTP request"
                first_prompt_blob = json.dumps(captured_requests[0]["messages"], ensure_ascii=False)
                assert slug_personal in first_prompt_blob
                assert "Format release memos with strict v1 marker" in first_prompt_blob
                assert f"/platform-skills/{slug_personal}/SKILL.md" in first_prompt_blob
                # Progressive disclosure: body instructions MUST NOT be pre-dumped into system prompt!
                assert "SECRET_BODY_V1_MARKER" not in first_prompt_blob
            finally:
                httpd.shutdown()
                httpd.server_close()

            # Disable zip skill -> excluded from future runs; delete personal skill -> soft deleted
            r_dis = client_owner.patch(f"/api/v1/skills/{zip_skill_id}", json={"enabled": False})
            assert r_dis.status_code == 200 and r_dis.json()["enabled"] is False
            pins_after_disable = container.skill_service.resolve_active_skill_pins(owner_ctx)
            assert slug_zip not in pins_after_disable

            assert client_owner.delete(f"/api/v1/skills/{skill_id}").status_code == 204
            assert skill_id not in {s["skill_id"] for s in client_owner.get("/api/v1/skills").json()}
    finally:
        container.close()
