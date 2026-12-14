"""Lazy Dynamic Capability Provider for Stage 4 Skill Builder & Experience Distillation.

ZERO default Tool Schema or System Prompt bloat on ordinary conversations (`pre_discovery_hint` returns `None`).
Loaded ONLY when `discover_tools` matches skill creation / experience distillation intent.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from packages.contracts.capabilities import (
    CapabilityKind,
    CapabilityStateRecord,
    ToolCapabilityManifest,
)
from packages.contracts.runtime import RuntimeScope
from packages.platform_core.domain.identity import (
    AuthenticationError,
    AuthorizationError,
    ResourceNotFoundError,
)
from packages.platform_core.domain.tenancy import TenantContext

SKILL_BUILDER_CAPABILITY_ID = "skill.builder"
SKILL_BUILDER_CAPABILITY_VERSION = "1.0.0"

_SKILL_BUILDER_KEYWORDS = (
    "skill",
    "skills",
    "skill builder",
    "agentskills",
    "技能",
    "沉淀为技能",
    "保存为技能",
    "保存为skill",
    "提炼技能",
    "制作skill",
    "创建skill",
    "复用技能",
    "经验沉淀",
)

SKILL_BUILDER_INSTRUCTIONS = (
    "当前已按需加载 Skill Builder 能力（遵循 agentskills.io 规范）：\n"
    "1. 如从当前对话沉淀技能，先调用 extract_skill_from_conversation 提取脱敏任务脉络，去除个人文件与凭证。\n"
    "2. 编写清晰的 SKILL.md 说明书及可选 scripts/references，先调用 validate_and_test_skill 完成格式、安全与 Bubblewrap 沙箱测试。\n"
    "3. 发布新技能前必须向用户说明技能名称、作用范围与文件清单，仅在用户确认后以 confirmed_by_user=true 调用 publish_built_skill。\n"
    "4. 绝不写入任何 API Key、Token、密码或个人私有路径，绝不自动升级到组织共享权限。"
)


class _ExtractSkillArgs(BaseModel):
    focus_hint: str = Field(default="", description="可选：希望重点沉淀的任务环节或输出模板")


class _ValidateSkillArgs(BaseModel):
    slug: str = Field(description="符合 agentskills.io 规范的 kebab-case 技能标识，如 monthly-report-builder")
    description: str = Field(description="简明说明该技能的适用场景与触发时机")
    instructions: str = Field(description="SKILL.md 正文 Markdown 指令与操作步骤")
    scripts: dict[str, str] = Field(default_factory=dict, description="可选脚本文件映射，如 {'run.py': '...'}")
    references: dict[str, str] = Field(default_factory=dict, description="可选参考资料文件映射")
    test_command: str | None = Field(default=None, description="可选：在 Bubblewrap 只读沙箱内执行的验证命令")


class _PublishSkillArgs(_ValidateSkillArgs):
    scope: str = Field(default="personal", description="personal 或 organization（仅组织管理员）")
    confirmed_by_user: bool = Field(default=False, description="必须经用户明确确认后才可设为 true")


class SkillBuilderCapabilityProvider:
    capability_id = SKILL_BUILDER_CAPABILITY_ID
    capability_version = SKILL_BUILDER_CAPABILITY_VERSION
    tool_names = (
        "extract_skill_from_conversation",
        "validate_and_test_skill",
        "publish_built_skill",
    )

    def __init__(
        self,
        *,
        skill_builder_service: Any,
        conversation_id: str,
        branch_id: str,
        resolve_context: Callable[[str, str], TenantContext],
    ) -> None:
        self._builder = skill_builder_service
        self._conversation_id = conversation_id
        self._branch_id = branch_id
        self._resolve_context = resolve_context

    def _live_ctx(self, scope: RuntimeScope) -> TenantContext | None:
        try:
            ctx = self._resolve_context(scope.principal_id, scope.tenant_id)
        except (AuthenticationError, AuthorizationError, ResourceNotFoundError):
            return None
        return ctx if ctx.tenant_id == scope.tenant_id and ctx.principal_id == scope.principal_id else None

    def pre_discovery_hint(self, scope: RuntimeScope) -> str | None:
        del scope
        # ZERO default prompt overhead on ordinary conversations!
        return None

    def describe(self, scope: RuntimeScope) -> ToolCapabilityManifest | None:
        if self._live_ctx(scope) is None:
            return None
        return ToolCapabilityManifest(
            capability_id=self.capability_id,
            capability_version=self.capability_version,
            kind=CapabilityKind.TOOL,
            title="Skill Builder（技能沉淀与沙箱发布）",
            description="从成功对话中提炼符合 agentskills.io 规范的可复用 Skill，完成安全扫描、Bubblewrap 只读沙箱测试并在确认后发布不可变版本。",
            tool_summaries=(
                ("extract_skill_from_conversation", "从当前对话提取脱敏的技能蓝图与步骤"),
                ("validate_and_test_skill", "校验 SKILL.md 格式、安全扫描并在 Bubblewrap 沙箱中实测"),
                ("publish_built_skill", "经用户确认后将验证通过的 Skill 发布为不可变版本"),
            ),
            discovery_keywords=_SKILL_BUILDER_KEYWORDS,
            scope_summary="当前用户授权的 Skill Builder 能力",
            authorized_scope={"conversation_id": self._conversation_id, "branch_id": self._branch_id},
            requires_approval=False,
        )

    def authorize(
        self,
        scope: RuntimeScope,
        record: CapabilityStateRecord | None = None,
    ) -> tuple[bool, dict[str, Any] | None, str | None]:
        del record
        if self._live_ctx(scope) is None:
            return False, None, "当前用户权限已失效，无法使用 Skill Builder。"
        return True, {"conversation_id": self._conversation_id, "branch_id": self._branch_id}, None

    def remaining_budget(self, scope: RuntimeScope) -> int | None:
        del scope
        return 8

    def instructions(self, scope: RuntimeScope, record: CapabilityStateRecord) -> str | None:
        del scope, record
        return SKILL_BUILDER_INSTRUCTIONS

    def build_tools(self, scope: RuntimeScope, record: CapabilityStateRecord) -> Sequence[BaseTool]:
        del record
        if self._live_ctx(scope) is None:
            return ()

        def _extract(focus_hint: str = "") -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return json.dumps({"error": "unauthorized"}, ensure_ascii=False)
            data = self._builder.extract_from_conversation(
                ctx,
                conversation_id=self._conversation_id,
                branch_id=self._branch_id,
                focus_hint=focus_hint,
            )
            return json.dumps(data, ensure_ascii=False)

        def _validate(
            slug: str,
            description: str,
            instructions: str,
            scripts: dict[str, str] | None = None,
            references: dict[str, str] | None = None,
            test_command: str | None = None,
        ) -> str:
            ctx = self._live_ctx(scope)
            if ctx is None:
                return json.dumps({"error": "unauthorized"}, ensure_ascii=False)
            res = self._builder.validate_and_test_draft(
                ctx,
                slug=slug,
                description=description,
                instructions=instructions,
                scripts=scripts,
                references=references,
                test_command=test_command,
            )
            return json.dumps(res, ensure_ascii=False)

        def _publish(
            slug: str,
            description: str,
            instructions: str,
            scope: str = "personal",
            scripts: dict[str, str] | None = None,
            references: dict[str, str] | None = None,
            test_command: str | None = None,
            confirmed_by_user: bool = False,
        ) -> str:
            ctx = self._live_ctx(self_scope)
            if ctx is None:
                return json.dumps({"error": "unauthorized"}, ensure_ascii=False)
            try:
                res = self._builder.publish_draft(
                    ctx,
                    slug=slug,
                    description=description,
                    instructions=instructions,
                    scope=scope,
                    scripts=scripts,
                    references=references,
                    test_command=test_command,
                    confirmed_by_user=confirmed_by_user,
                )
                return json.dumps(res, ensure_ascii=False)
            except (AuthorizationError, ValueError) as exc:
                return json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False)

        self_scope = scope
        return (
            StructuredTool.from_function(
                func=_extract,
                name="extract_skill_from_conversation",
                description="从当前对话提取脱敏的任务经验蓝图，用于编写可复用 Skill。",
                args_schema=_ExtractSkillArgs,
            ),
            StructuredTool.from_function(
                func=_validate,
                name="validate_and_test_skill",
                description="校验 Skill 草稿的 agentskills.io 格式、安全扫描（禁凭证/越权）并在 Bubblewrap 只读沙箱内验证。",
                args_schema=_ValidateSkillArgs,
            ),
            StructuredTool.from_function(
                func=_publish,
                name="publish_built_skill",
                description="在用户明确确认（confirmed_by_user=true）后，将通过验证的 Skill 发布为不可变版本供后续任务按需加载。",
                args_schema=_PublishSkillArgs,
            ),
        )
