"""Stage 4 — Skill Builder & Experience Distillation Service.

Strictly follows https://agentskills.io/specification and V4.0 safety guarantees:
- Reuses existing `SkillService` (immutable S3 archive + SHA256 + `SkillsMiddleware`).
- Never leaks credentials, API keys, private paths, or personal knowledge into drafted skills.
- Never auto-escalates privileges or publishes without explicit user confirmation.
- Runs real Bubblewrap read-only sandbox verification before publishing.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from packages.platform_core.application.audit import audit
from packages.platform_core.application.skill_service import SkillService, parse_agentskills_markdown
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.skills import SkillPackage, SkillScope
from packages.platform_core.domain.tenancy import TenantContext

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
    fields = {
        "name": slug.strip().lower(),
        "description": " ".join(description.strip().splitlines()),
        "license": license_text.strip() or "MIT",
    }
    header = "\n".join(f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in fields.items())
    return f"---\n{header}\n---\n\n{instructions.strip()}\n"


def scan_skill_security(files: Mapping[str, bytes]) -> list[str]:
    """Static security & hygiene audit rejecting secrets, credential leakage, path escapes, or escalation."""
    issues: list[str] = []
    for raw_rel, data in files.items():
        text = data.decode("utf-8", errors="ignore")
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
        audits: Any = None,
    ) -> None:
        self._skills = skill_service
        self._agent_runs = agent_runs
        self._audits = audits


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
        for directory, entries in (("scripts", scripts), ("references", references)):
            for name, content in (entries or {}).items():
                relative = name.strip().replace("\\", "/").removeprefix(f"{directory}/")
                path = f"{directory}/{relative}"
                if path in files:
                    raise ValueError("Duplicate file in Skill draft")
                files[path] = content.encode("utf-8")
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
        _, report = self._check(
            ctx, slug, description, instructions, scripts, references, license_text, test_command,
        )
        return report

    def _check(
        self, ctx: TenantContext, slug: str, description: str, instructions: str,
        scripts: Mapping[str, str] | None, references: Mapping[str, str] | None,
        license_text: str, test_command: str | None,
    ) -> tuple[SkillPackage | None, dict[str, Any]]:
        try:
            files = self._assemble_files(
                slug=slug, description=description, instructions=instructions, scripts=scripts,
                references=references, license_text=license_text,
            )
            name = parse_agentskills_markdown(files["SKILL.md"].decode())["name"]
            errors = scan_skill_security(files)
            if errors:
                return None, {"ok": False, "errors": errors, "sandbox_tested": False}
            package, result = self._skills.verify_draft(name, files, test_command)
        except ValueError as exc:
            return None, {"ok": False, "errors": [f"agentskills.io 格式校验失败: {exc}"], "sandbox_tested": False}
        except Exception as exc:  # noqa: BLE001 - sandbox failure must return structured failure, not crash run
            return None, {"ok": False, "errors": [f"沙箱验证异常，请稍后重试: {str(exc)[:180]}"], "sandbox_tested": False}

        if not result.readable:
            errors.append("沙箱内无法读取 SKILL.md")
        if not result.read_only_enforced:
            errors.append("只读挂载校验失败：技能目录不可写约束未生效")
        if result.exit_code not in (None, 0):
            errors.append(f"沙箱测试命令退出码 {result.exit_code}: {result.output}")
        audit(
            self._audits, ctx, "skill_builder.validate", "skill_builder", name,
            metadata={"ok": result.ok, "version": package.version},
        )
        return package, {
            "ok": result.ok, "slug": name, "version_sha256": package.version, "files": list(package.files),
            "readable": result.readable, "read_only_enforced": result.read_only_enforced, "sandbox_tested": True,
            "test_output": result.output, "errors": errors,
        }

    def publish_draft(
        self,
        ctx: TenantContext,
        *,
        slug: str,
        description: str,
        instructions: str,
        scope: str = "personal",
        project_id: str | None = None,
        scripts: Mapping[str, str] | None = None,
        references: Mapping[str, str] | None = None,
        license_text: str = "MIT",
        test_command: str | None = None,
        confirmed_by_user: bool = False,
    ) -> dict[str, Any]:
        """Publish a verified Skill draft as an immutable S3 archive version ONLY after explicit user confirmation."""
        if scope == "organization" and not ctx.is_org_admin_or_owner:
            raise AuthorizationError("Publishing organization-shared skills requires org_owner or org_admin; never auto-escalate privileges")
        skill_scope = SkillScope(scope)
        if skill_scope is SkillScope.PROJECT and not (project_id or "").strip():
            raise ValueError("Project-scoped skill requires project_id")
        package, check = self._check(
            ctx, slug, description, instructions, scripts, references, license_text, test_command,
        )
        if package is None or not check["ok"]:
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

        skill, ver = self._skills.publish(
            ctx, package, scope=skill_scope, source_type="upload", source_ref=f"builder:{ctx.principal_id}",
            project_id=project_id,
        )
        audit(
            self._audits, ctx, "skill_builder.publish", "skill_builder", skill.skill_id,
            metadata={"slug": skill.slug, "scope": scope, "version": ver.version_sha256},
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
