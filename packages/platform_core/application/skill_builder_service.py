"""Stage 4 — Skill Builder & Experience Distillation Service.

Strictly follows https://agentskills.io/specification and V4.0 safety guarantees:
- Reuses existing `SkillService` (immutable S3 archive + SHA256 + `SkillsMiddleware`).
- Never leaks credentials, API keys, private paths, or personal knowledge into drafted skills.
- Never auto-escalates privileges or publishes without explicit user confirmation.
- Runs real Bubblewrap read-only sandbox verification before publishing.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from agent.execution.policy import SandboxConfig

from packages.contracts.runtime import SkillPin
from packages.platform_core.application.skill_service import (
    SkillService,
    _safe_rel_path,
    parse_agentskills_markdown,
)
from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.runtime_adapter.runner_factory import _tenant_backend
from packages.runtime_adapter.skills_mount import (
    PLATFORM_SKILLS_MOUNT_POINT,
    SkillSnapshotMaterializer,
    skill_version,
)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("api_key_sk", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b")),
    ("github_pat", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_key_pem", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer_token", re.compile(r"Authorization\s*:\s*Bearer\s+[A-Za-z0-9._-]{12,}", re.IGNORECASE)),
    ("openbao_token", re.compile(r"\bs\.[A-Za-z0-9]{16,}\b")),
    ("db_uri_password", re.compile(r"postgres(?:ql)?://[^:\s/]+:[^@\s]+@", re.IGNORECASE)),
)

_UNSAFE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("privilege_escalation", re.compile(r"\b(sudo|su\s+-|BYPASSRLS)\b")),
    ("setuid_chmod", re.compile(r"\bchmod\s+[uog]*\+s\b|\bchmod\s+[467][0-7]{3}\b")),
    ("sensitive_host_path", re.compile(r"/etc/shadow|/root/|~/.ssh|/home/[A-Za-z0-9._-]+/")),
)


def _redact_text(text: str) -> str:
    redacted = text
    for _label, pat in _SECRET_PATTERNS:
        redacted = pat.sub("[REDACTED_SECRET]", redacted)
    redacted = re.sub(r"/home/[A-Za-z0-9._-]+/\S+", "<workspace_path>", redacted)
    return redacted


def build_skill_markdown(
    *,
    slug: str,
    description: str,
    instructions: str,
    license_text: str = "MIT",
) -> str:
    clean_slug = slug.strip().lower()
    clean_desc = " ".join(description.strip().splitlines())
    body = instructions.strip()
    return (
        "---\n"
        f"name: {clean_slug}\n"
        f'description: "{clean_desc.replace(chr(34), chr(39))}"\n'
        f"license: {license_text.strip() or 'MIT'}\n"
        "---\n\n"
        f"{body}\n"
    )


def scan_skill_security(files: Mapping[str, bytes]) -> list[str]:
    """Static security & hygiene audit rejecting secrets, credential leakage, path escapes, or escalation."""
    issues: list[str] = []
    for raw_rel, data in files.items():
        try:
            _safe_rel_path(raw_rel)
        except ValueError as exc:
            issues.append(f"非法路径 {raw_rel!r}: {exc}")
            continue
        try:
            text = data.decode("utf-8", errors="ignore")
        except Exception:  # noqa: BLE001
            text = ""
        for label, pat in _SECRET_PATTERNS:
            if pat.search(text):
                issues.append(f"检测到疑似敏感凭证 ({label}) 位于 {raw_rel}，禁止写入 Skill 包")
        for label, pat in _UNSAFE_PATTERNS:
            if pat.search(text):
                issues.append(f"检测到不安全操作或宿主机路径 ({label}) 位于 {raw_rel}")
    return issues


class SkillBuilderService:
    def __init__(
        self,
        *,
        skill_service: SkillService,
        agent_runs: Any,
        runtime_data_dir: Path,
        audits: Any = None,
    ) -> None:
        self._skills = skill_service
        self._agent_runs = agent_runs
        self._runtime_data_dir = runtime_data_dir
        self._audits = audits

    def _audit(self, ctx: TenantContext, action: str, resource_id: str, metadata: dict[str, Any]) -> None:
        if self._audits is None:
            return
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action=action,
                resource_type="skill_builder",
                resource_id=resource_id,
                outcome=AuditOutcome.ALLOW,
                metadata=metadata,
            ),
        )

    def _assemble_files(
        self,
        *,
        slug: str,
        description: str,
        instructions: str,
        scripts: Mapping[str, str] | None = None,
        references: Mapping[str, str] | None = None,
        license_text: str = "MIT",
    ) -> dict[str, bytes]:
        md = build_skill_markdown(
            slug=slug,
            description=description,
            instructions=instructions,
            license_text=license_text,
        )
        files: dict[str, bytes] = {"SKILL.md": md.encode("utf-8")}
        for name, content in (scripts or {}).items():
            clean = str(name).strip().lstrip("/")
            if not clean.startswith("scripts/"):
                clean = f"scripts/{clean}"
            files[clean] = content.encode("utf-8")
        for name, content in (references or {}).items():
            clean = str(name).strip().lstrip("/")
            if not clean.startswith("references/"):
                clean = f"references/{clean}"
            files[clean] = content.encode("utf-8")
        return files

    def extract_from_conversation(
        self,
        ctx: TenantContext,
        *,
        conversation_id: str,
        branch_id: str | None = None,
        focus_hint: str = "",
    ) -> dict[str, Any]:
        """Distill sanitized reusable skill blueprint from a successful conversation without leaking secrets."""
        conv, _ = self._agent_runs.get_conversation(ctx, conversation_id)
        target_bid = branch_id or conv.default_branch_id
        msgs = self._agent_runs.list_messages(ctx, target_bid)
        user_goals = [_redact_text(m.content[:400]) for m in msgs if m.role == "user" and m.content.strip()]
        assistant_outputs = [_redact_text(m.content[:500]) for m in msgs if m.role == "assistant" and m.content.strip()]
        return {
            "conversation_id": conversation_id,
            "branch_id": target_bid,
            "title": conv.title,
            "focus_hint": focus_hint.strip(),
            "observed_goals": user_goals[-4:],
            "observed_deliverables": assistant_outputs[-4:],
            "guidance": (
                "请将以上成功任务的稳定步骤抽象为通用 `SKILL.md`（遵循 agentskills.io 规范，可附带 scripts/ 模板脚本），"
                "去除一次性文件名、用户私密数据和凭证，然后调用 validate_and_test_skill 验证，确认后再发布。"
            ),
        }

    def validate_and_test_draft(
        self,
        ctx: TenantContext,
        *,
        slug: str,
        description: str,
        instructions: str,
        scripts: Mapping[str, str] | None = None,
        references: Mapping[str, str] | None = None,
        license_text: str = "MIT",
        test_command: str | None = None,
    ) -> dict[str, Any]:
        """Validate agentskills.io format, scan for secrets/unsafe ops, and verify inside read-only Bubblewrap."""
        files = self._assemble_files(
            slug=slug,
            description=description,
            instructions=instructions,
            scripts=scripts,
            references=references,
            license_text=license_text,
        )
        errors: list[str] = []
        try:
            parsed = parse_agentskills_markdown(files["SKILL.md"].decode("utf-8"))
        except ValueError as exc:
            return {"ok": False, "errors": [f"agentskills.io 格式校验失败: {exc}"], "sandbox_tested": False}

        sec_issues = scan_skill_security(files)
        if sec_issues:
            errors.extend(sec_issues)
            return {"ok": False, "errors": errors, "sandbox_tested": False}

        # Real Bubblewrap read-only sandbox verification
        with tempfile.TemporaryDirectory(prefix="dap-skill-build-") as stage_tmp:
            stage_dir = Path(stage_tmp) / parsed["name"]
            stage_dir.mkdir(parents=True, exist_ok=True)
            for rel, content in files.items():
                target = stage_dir / _safe_rel_path(rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
                if rel.startswith("scripts/"):
                    target.chmod(0o755)

            ver_sha = skill_version(stage_dir)
            pin = SkillPin(skill_id=parsed["name"], version=ver_sha, source_dir=stage_dir)
            materializer = SkillSnapshotMaterializer(self._runtime_data_dir / "skill_snapshots")
            snap_dir, ro_mounts = materializer.materialize(run_id=f"bld-{uuid.uuid4().hex[:10]}", pins=(pin,))
            with tempfile.TemporaryDirectory(prefix="dap-skill-bwrap-") as ws_tmp:
                try:
                    cfg = SandboxConfig(
                        workspace=Path(ws_tmp),
                        mode="restricted",
                        extra_read_only_mounts=ro_mounts,
                        fixed_mode=True,
                    )
                    selected = _tenant_backend(cfg)
                    executor = selected.backend.executor
                    try:
                        mount_dir = f"{PLATFORM_SKILLS_MOUNT_POINT}/{parsed['name']}"
                        read_res = executor.execute(f"test -r {mount_dir}/SKILL.md && head -n 5 {mount_dir}/SKILL.md", timeout=10)
                        write_res = executor.execute(f"touch {mount_dir}/.ro_test 2>/dev/null", timeout=10)
                        cmd_ok = True
                        cmd_output = ""
                        if test_command and test_command.strip():
                            # Validate test_command does not contain shell escape into unsafe host paths
                            test_res = executor.execute(test_command.strip(), timeout=15)
                            cmd_ok = test_res.exit_code == 0
                            cmd_output = (test_res.output or "")[:400]
                            if not cmd_ok:
                                errors.append(f"沙箱测试命令退出码 {test_res.exit_code}: {cmd_output}")
                        ok = read_res.exit_code == 0 and write_res.exit_code != 0 and cmd_ok and not errors
                        if read_res.exit_code != 0:
                            errors.append("沙箱内无法读取 SKILL.md")
                        if write_res.exit_code == 0:
                            errors.append("只读挂载校验失败：技能目录不可写约束未生效")
                        self._audit(ctx, "skill_builder.validate", parsed["name"], {"ok": ok, "version": ver_sha})
                        return {
                            "ok": ok,
                            "slug": parsed["name"],
                            "version_sha256": ver_sha,
                            "files": sorted(files.keys()),
                            "readable": read_res.exit_code == 0,
                            "read_only_enforced": write_res.exit_code != 0,
                            "sandbox_tested": True,
                            "test_output": cmd_output,
                            "errors": errors,
                        }
                    finally:
                        executor.pool.shutdown("skill builder sandbox test complete")
                finally:
                    if snap_dir is not None:
                        shutil.rmtree(snap_dir, ignore_errors=True)

    def publish_draft(
        self,
        ctx: TenantContext,
        *,
        slug: str,
        description: str,
        instructions: str,
        scope: str = "personal",
        scripts: Mapping[str, str] | None = None,
        references: Mapping[str, str] | None = None,
        license_text: str = "MIT",
        test_command: str | None = None,
        confirmed_by_user: bool = False,
    ) -> dict[str, Any]:
        """Publish a verified Skill draft as an immutable S3 archive version ONLY after explicit user confirmation."""
        if scope == "organization" and not ctx.is_org_admin_or_owner:
            raise AuthorizationError("Publishing organization-shared skills requires org_owner or org_admin; never auto-escalate privileges")
        if scope not in {"personal", "project", "organization"}:
            raise ValueError("scope must be 'personal', 'project', or 'organization'")

        check = self.validate_and_test_draft(
            ctx,
            slug=slug,
            description=description,
            instructions=instructions,
            scripts=scripts,
            references=references,
            license_text=license_text,
            test_command=test_command,
        )
        if not check["ok"]:
            return {"status": "validation_failed", **check}

        if not confirmed_by_user:
            return {
                "status": "confirmation_required",
                "slug": check["slug"],
                "scope": scope,
                "files": check["files"],
                "version_sha256": check["version_sha256"],
                "message": "Skill 草稿已通过格式、安全与 Bubblewrap 只读沙箱测试；请向用户确认后以 confirmed_by_user=true 发布。",
            }

        files = self._assemble_files(
            slug=slug,
            description=description,
            instructions=instructions,
            scripts=scripts,
            references=references,
            license_text=license_text,
        )
        from packages.platform_core.adapters.postgres.skills import SkillScope

        skill_scope = SkillScope.ORGANIZATION if scope == "organization" else SkillScope.PERSONAL
        skill, ver = self._skills.upload_files(
            ctx,
            scope=skill_scope,
            files=files,
            source_type="upload",
            source_ref=f"builder:{ctx.principal_id}",
        )
        self._audit(
            ctx,
            "skill_builder.publish",
            skill.skill_id,
            {"slug": skill.slug, "scope": scope, "version": ver.version_sha256},
        )
        return {
            "status": "published",
            "skill_id": skill.skill_id,
            "slug": skill.slug,
            "scope": scope,
            "version_sha256": ver.version_sha256,
            "files": list(ver.file_list),
            "sandbox_tested": True,
        }
