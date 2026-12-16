"""Unit tests for deep-agent-core session summary reuse and conversation actions."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from agent.bootstrap.runtime_settings import Settings
from agent.models.profile import ModelProfile
from agent.sessions.summary import SessionSummaryRequest

from packages.contracts.runtime import MemoryPolicy
from packages.platform_core.application.agent_run_service import AgentRunService
from packages.platform_core.domain.conversations import Branch, Conversation
from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import Project, TenantContext, TenantRole, Workspace, WorkspaceKind
from packages.runtime_adapter.session_summary import (
    extract_summary_profile,
    fallback_conversation_title,
    generate_core_conversation_title,
)


def _profile() -> ModelProfile:
    return ModelProfile(
        id="openai/test-model",
        model="test-model",
        base_url="https://api.example.com/v1",
        api_key="sk-test-secret",
        source="openai",
    )


def test_fallback_conversation_title_reuses_core_truncation() -> None:
    assert fallback_conversation_title("请分析这 4 个附件并生成 Q1 汇总报告\n第二行内容") == "请分析这 4 个附件"
    assert fallback_conversation_title("   \n  ") is None


def test_generate_core_conversation_title_calls_core_summary_and_validates() -> None:
    profile = _profile()
    settings = Settings(llm_default=profile.id, llm_profiles=(profile,))
    assert extract_summary_profile(settings) == profile

    with patch(
        "packages.runtime_adapter.session_summary.generate_session_summary",
        new=AsyncMock(return_value="分析附件生成 Q1 汇总报告"),
    ) as mock_gen:
        title = generate_core_conversation_title(
            thread_id="th_1",
            user_request="请分析这 4 个附件并生成 Q1 汇总报告",
            model_id=profile.id,
            settings=settings,
        )

    assert title == "分析附件生成 Q1 汇总报告"
    assert mock_gen.await_count == 1
    called_req, called_profile = mock_gen.await_args.args
    assert isinstance(called_req, SessionSummaryRequest)
    assert called_req.thread_id == "th_1"
    assert called_profile == profile


def test_generate_core_conversation_title_falls_back_when_model_fails() -> None:
    profile = _profile()
    settings = Settings(llm_default=profile.id, llm_profiles=(profile,))

    with patch(
        "packages.runtime_adapter.session_summary.generate_session_summary",
        new=AsyncMock(side_effect=RuntimeError("timeout")),
    ):
        title = generate_core_conversation_title(
            thread_id="th_err",
            user_request="帮我排查 Postgres 连接池泄漏问题",
            model_id=profile.id,
            settings=settings,
        )

    assert title == "帮我排查 Postg"


class _InMemoryConvRepo:
    def __init__(self, conv: Conversation) -> None:
        self.convs = {conv.conversation_id: conv}
        self.branches = {
            conv.default_branch_id: Branch(
                branch_id=conv.default_branch_id,
                conversation_id=conv.conversation_id,
                tenant_id=conv.tenant_id,
                name="main",
                runtime_thread_id="th_main",
                is_default=True,
            )
        }

    def get_conversation(self, ctx: TenantContext, conversation_id: str) -> Conversation | None:
        conv = self.convs.get(conversation_id)
        if conv is None or conv.status == "deleted":
            return None
        return conv

    def list_conversations(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        limit: int = 50,
        include_archived: bool = False,
        include_internal: bool = False,
        include_managed: bool = False,
    ) -> list[Conversation]:
        items = [c for c in self.convs.values() if c.status != "deleted"]
        if not include_managed:
            items = [c for c in items if c.manager_kind == "user"]
        if not include_archived:
            items = [c for c in items if c.status == "active"]
        return items[:limit]

    def list_branches(self, ctx: TenantContext, conversation_id: str) -> list[Branch]:
        return [b for b in self.branches.values() if b.conversation_id == conversation_id]

    def update_conversation_title(self, ctx, conversation_id, title, *, expected=None):
        if expected is not None and self.convs[conversation_id].title != expected:
            return False
        self.convs[conversation_id] = replace(self.convs[conversation_id], title=title)
        return True

    def update_conversation(
        self,
        ctx: TenantContext,
        conversation_id: str,
        *,
        title: str | None = None,
        project_id: str | None = None,
        update_project_id: bool = False,
        status: str | None = None,
    ) -> Conversation:
        cur = self.convs[conversation_id]
        nxt = replace(
            cur,
            title=title if title is not None else cur.title,
            project_id=project_id if update_project_id else cur.project_id,
            status=status if status is not None else cur.status,
        )
        self.convs[conversation_id] = nxt
        return nxt

    def delete_conversation(self, ctx: TenantContext, conversation_id: str) -> None:
        self.convs[conversation_id] = replace(self.convs[conversation_id], status="deleted")


def _make_service(conv: Conversation, proj: Project | None = None) -> tuple[AgentRunService, _InMemoryConvRepo]:
    ws = Workspace(
        workspace_id=conv.workspace_id,
        tenant_id=conv.tenant_id,
        name="Personal",
        kind=WorkspaceKind.PERSONAL,
        owner_principal_id=conv.owner_principal_id,
    )
    conv_repo = _InMemoryConvRepo(conv)
    ws_repo = MagicMock()
    ws_repo.get_workspace.return_value = ws
    tenancy = MagicMock()
    tenancy.get_project.return_value = proj
    tenancy.require_project_access.return_value = proj
    audits = MagicMock()
    svc = object.__new__(AgentRunService)
    svc._conversations = conv_repo  # type: ignore[assignment]
    svc._workspaces = ws_repo
    svc._tenancy = tenancy
    svc._audits = audits
    svc._runtime = MagicMock()
    return svc, conv_repo


def test_core_title_update_preserves_manual_rename() -> None:
    ctx = TenantContext(tenant_id="ten_1", principal_id="usr_1", role=TenantRole.MEMBER)
    conv = Conversation(
        conversation_id="conv_1",
        tenant_id="ten_1",
        workspace_id="ws_1",
        project_id=None,
        owner_principal_id="usr_1",
        title="帮我排查 Postg",
        default_branch_id="br_1",
        model_id="openai/test-model",
        permission_mode="ask",
        memory_policy=MemoryPolicy(),
    )
    svc, repo = _make_service(conv)
    settings = Settings(llm_default="openai/test-model", llm_profiles=(_profile(),))

    # Case 1: untouched fallback title gets upgraded to Core LLM summary
    with patch.object(
        svc._runtime, "generate_title",
        return_value="排查 Postgres 连接池泄漏",
    ):
        applied = svc._generate_and_apply_core_title(
            ctx,
            conversation_id="conv_1",
            expected_title="帮我排查 Postg",
            thread_id="th_main",
            user_request="帮我排查 Postgres 连接池泄漏问题",
            model_id="openai/test-model",
            settings=settings,
        )
    assert applied == "排查 Postgres 连接池泄漏"
    assert repo.get_conversation(ctx, "conv_1").title == "排查 Postgres 连接池泄漏"  # type: ignore[union-attr]

    # Case 2: user manually renamed before async summary returned -> must NOT overwrite
    repo.update_conversation_title(ctx, "conv_1", "用户自定义标题")
    with patch.object(
        svc._runtime, "generate_title",
        return_value="自动生成的迟到标题",
    ):
        skipped = svc._generate_and_apply_core_title(
            ctx,
            conversation_id="conv_1",
            expected_title="帮我排查 Postg",
            thread_id="th_main",
            user_request="帮我排查 Postgres 连接池泄漏问题",
            model_id="openai/test-model",
            settings=settings,
        )
    assert skipped is None
    assert repo.get_conversation(ctx, "conv_1").title == "用户自定义标题"  # type: ignore[union-attr]


def test_conversation_rename_move_archive_delete_and_owner_check() -> None:
    owner_ctx = TenantContext(tenant_id="ten_1", principal_id="usr_1", role=TenantRole.MEMBER)
    other_ctx = TenantContext(tenant_id="ten_1", principal_id="usr_2", role=TenantRole.ORG_ADMIN)
    proj = Project(
        project_id="proj_1",
        tenant_id="ten_1",
        workspace_id="ws_1",
        name="Alpha 项目",
    )
    conv = Conversation(
        conversation_id="conv_2",
        tenant_id="ten_1",
        workspace_id="ws_1",
        project_id=None,
        owner_principal_id="usr_1",
        title="初始对话",
        default_branch_id="br_2",
        model_id="default",
        permission_mode="ask",
        memory_policy=MemoryPolicy(),
    )
    svc, repo = _make_service(conv, proj=proj)

    # Non-owner cannot rename or delete
    with pytest.raises(AuthorizationError):
        svc.update_conversation(other_ctx, "conv_2", title="越权修改")
    with pytest.raises(AuthorizationError):
        svc.delete_conversation(other_ctx, "conv_2")

    # Rename
    renamed = svc.update_conversation(owner_ctx, "conv_2", title="  项目排期复盘  ")
    assert renamed.title == "项目排期复盘"

    # Move into project, then remove from project
    moved = svc.update_conversation(owner_ctx, "conv_2", project_id="proj_1", update_project_id=True)
    assert moved.project_id == "proj_1"
    removed = svc.update_conversation(owner_ctx, "conv_2", project_id=None, update_project_id=True)
    assert removed.project_id is None

    # Archive hides from default list_conversations
    archived = svc.update_conversation(owner_ctx, "conv_2", status="archived")
    assert archived.status == "archived"
    assert svc.list_conversations(owner_ctx, workspace_id="ws_1") == []
    assert len(svc.list_conversations(owner_ctx, workspace_id="ws_1", include_archived=True)) == 1

    # Soft delete hides completely
    svc.delete_conversation(owner_ctx, "conv_2")
    assert repo.get_conversation(owner_ctx, "conv_2") is None
