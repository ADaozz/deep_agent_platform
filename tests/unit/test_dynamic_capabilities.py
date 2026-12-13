"""Unit tests for dynamic capability discovery, scope semantics, memory policy, and UI projection."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from agent.runtime.contracts import RunEvent

from packages.contracts.capabilities import (
    CapabilityActivationState,
    CapabilityKind,
    CapabilityStateRecord,
    ConnectorCapabilityRef,
    CredentialConsumerRef,
    SkillCapabilityRef,
    ToolCapabilityManifest,
)
from packages.contracts.runtime import MemoryPolicy, PresentationEventType, RuntimeScope
from packages.platform_core.application.agent_knowledge import (
    KNOWLEDGE_CAPABILITY_ID,
    KnowledgeRagCapabilityProvider,
    resolve_knowledge_scope,
)
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext, TenantRole
from packages.runtime_adapter.dynamic_capabilities import (
    CapabilityDiscoveryService,
    _merge_capability_states,
)
from packages.runtime_adapter.event_projector import PresentationProjector


class _FakeIndex:
    def __init__(self, spaces: dict[str, str], remaining: int = 6) -> None:
        self._spaces = dict(spaces)
        self._remaining = remaining

    def require_space(self, ctx: TenantContext, space: str) -> None:
        if space not in self._spaces:
            raise ResourceNotFoundError("Knowledge space not found")

    def space_name(self, ctx: TenantContext, space: str) -> str | None:
        return "个人文件库（Base）" if space == "base" else self._spaces.get(space)

    def remaining_searches(self, ctx: TenantContext, run_id: str) -> int:
        return self._remaining


def _scope(
    tmp_path: Path,
    *,
    tenant_id: str = "t1",
    principal_id: str = "u1",
    memory_policy: MemoryPolicy | None = None,
) -> RuntimeScope:
    return RuntimeScope(
        tenant_id=tenant_id,
        principal_id=principal_id,
        workspace_id="ws1",
        conversation_id="conv1",
        branch_id="br1",
        runtime_thread_id="th1",
        run_id="run1",
        workspace_root=tmp_path / "ws",
        memory_policy=memory_policy or MemoryPolicy(),
    )


def _ctx(tenant_id: str = "t1", principal_id: str = "u1") -> TenantContext:
    return TenantContext(tenant_id=tenant_id, principal_id=principal_id, role=TenantRole.MEMBER)


def test_discovery_matches_knowledge_queries_and_rejects_unrelated_queries(tmp_path: Path) -> None:
    index = _FakeIndex({"sp_arch": "研发规范库", "sp_secret": "未绑定私有库"})
    service = SimpleNamespace(index=index, qa=None)
    run = SimpleNamespace(run_id="run1", tenant_id="t1", principal_id="u1", knowledge_space_id=None)
    provider = KnowledgeRagCapabilityProvider(
        service=service,
        run=run,
        resolve_context=lambda pid, tid: _ctx(tid, pid),
    )
    discovery = CapabilityDiscoveryService([provider])
    scope = _scope(tmp_path)

    for positive_query in (
        "检索用户历史上传的文件",
        "查询组织内部开发规范",
        "查询历史项目决策",
        "查一下之前上传的差旅报销文件",
        "search uploaded policy documents",
        "search_knowledge",
    ):
        matches = discovery.discover(positive_query, scope)
        assert len(matches) == 1, f"Expected match for {positive_query!r}"
        assert matches[0].manifest.capability_id == KNOWLEDGE_CAPABILITY_ID
        assert matches[0].manifest.tool_names == ("search_knowledge",)
        # Never leaks unrelated standalone space names in default discovery manifest.
        assert "未绑定私有库" not in matches[0].manifest.scope_summary
        assert "未绑定私有库" not in matches[0].manifest.discovery_keywords

    for negative_query in (
        "查询 GitHub Pull Request",
        "查看今天北京天气",
        "send slack notification",
    ):
        matches = discovery.discover(negative_query, scope)
        assert matches == [], f"Unexpected match for {negative_query!r}: {matches}"


def test_discovery_hides_unauthorized_capabilities(tmp_path: Path) -> None:
    index = _FakeIndex({})
    service = SimpleNamespace(index=index, qa=None)
    run = SimpleNamespace(run_id="run1", tenant_id="t1", principal_id="u1", knowledge_space_id=None)

    def revoked_context(pid: str, tid: str) -> TenantContext:
        raise AuthorizationError("Tenant membership revoked")

    provider = KnowledgeRagCapabilityProvider(service=service, run=run, resolve_context=revoked_context)
    discovery = CapabilityDiscoveryService([provider])
    assert discovery.discover("检索历史上传文件", _scope(tmp_path)) == []


def test_scope_semantics_default_project_explicit_and_memory_independence(tmp_path: Path) -> None:
    index = _FakeIndex({"sp_proj": "项目知识库", "sp_other": "其他独立库"})
    service = SimpleNamespace(index=index, qa=None)
    ctx = _ctx()

    # 1. Default mode: Base + explicitly project-bound space ONLY (never sp_other).
    default_scope = resolve_knowledge_scope(
        service=service,
        ctx=ctx,
        explicit_space_id=None,
        project_id="proj_1",
        project_space_resolver=lambda _ctx, pid: ["sp_proj"] if pid == "proj_1" else [],
    )
    assert default_scope.mode == "default"
    assert default_scope.spaces == ("base", "sp_proj")
    assert "sp_other" not in default_scope.spaces

    # 2. Explicit mode: strictly pinned to selected standalone space, never mixes Base or project space.
    explicit_scope = resolve_knowledge_scope(
        service=service,
        ctx=ctx,
        explicit_space_id="sp_other",
        project_id="proj_1",
        project_space_resolver=lambda _ctx, _pid: ["sp_proj"],
    )
    assert explicit_scope.mode == "explicit"
    assert explicit_scope.spaces == ("sp_other",)
    assert "base" not in explicit_scope.spaces
    assert "sp_proj" not in explicit_scope.spaces

    # 3. Global memory switch disabled MUST NOT disable file knowledge RAG.
    no_global_memory = MemoryPolicy(
        global_read=False,
        global_write=False,
        archive_recall=False,
        project_memory=True,
        base_library_search=True,
    )
    assert not no_global_memory.allows_cross_session_recall
    assert no_global_memory.allows_file_knowledge_search

    run = SimpleNamespace(run_id="run1", tenant_id="t1", principal_id="u1", knowledge_space_id=None)
    provider = KnowledgeRagCapabilityProvider(
        service=service,
        run=run,
        resolve_context=lambda pid, tid: _ctx(tid, pid),
    )
    scope = _scope(tmp_path, memory_policy=no_global_memory)
    manifest = provider.describe(scope)
    assert manifest is not None
    assert manifest.capability_id == KNOWLEDGE_CAPABILITY_ID
    assert provider.pre_discovery_hint(scope) is None


def test_capability_extension_boundaries_remain_distinct() -> None:
    tool_manifest = ToolCapabilityManifest(
        capability_id="knowledge.rag",
        capability_version="1.0.0",
        title="Knowledge",
        description="Search",
        tool_summaries=(("search_knowledge", "Search docs"),),
        discovery_keywords=("knowledge",),
        scope_summary="Base",
    )
    skill_ref = SkillCapabilityRef(skill_id="pptx", version="1", summary="Slides", mount_path="/platform-skills/pptx")
    connector_ref = ConnectorCapabilityRef(connector_id="gh", service_name="GitHub", summary="PRs", authorized_tools=("list_prs",))
    cred_ref = CredentialConsumerRef(credential_id="cred_1", consumer_id="mcp:gh", scope="host")

    assert tool_manifest.kind is CapabilityKind.TOOL
    assert skill_ref.kind is CapabilityKind.SKILL
    assert connector_ref.kind is CapabilityKind.CONNECTOR
    assert cred_ref.kind is CapabilityKind.CREDENTIAL
    assert len({type(tool_manifest), type(skill_ref), type(connector_ref), type(cred_ref)}) == 4


def test_state_reducer_preserves_revocation_and_lower_budget() -> None:
    base = {
        "knowledge.rag": CapabilityStateRecord(
            run_id="r1",
            branch_id="b1",
            capability_id="knowledge.rag",
            capability_version="1.0.0",
            activation_state=CapabilityActivationState.ACTIVATED,
            remaining_budget=4,
            tool_names=("search_knowledge",),
        ).to_dict()
    }
    stale_higher_budget = {
        "knowledge.rag": CapabilityStateRecord(
            run_id="r1",
            branch_id="b1",
            capability_id="knowledge.rag",
            capability_version="1.0.0",
            activation_state=CapabilityActivationState.ACTIVATED,
            remaining_budget=5,
            tool_names=("search_knowledge",),
        ).to_dict()
    }
    merged = _merge_capability_states(base, stale_higher_budget)
    assert merged["knowledge.rag"]["remaining_budget"] == 4

    revoked = {
        "knowledge.rag": CapabilityStateRecord(
            run_id="r1",
            branch_id="b1",
            capability_id="knowledge.rag",
            capability_version="1.0.0",
            activation_state=CapabilityActivationState.REVOKED,
            remaining_budget=4,
            tool_names=("search_knowledge",),
        ).to_dict()
    }
    merged_revoked = _merge_capability_states(revoked, stale_higher_budget)
    assert merged_revoked["knowledge.rag"]["activation_state"] == "revoked"


def test_presentation_projector_hides_discovery_and_shows_truthful_search_summary(tmp_path: Path) -> None:
    projector = PresentationProjector(_scope(tmp_path))

    # discover_tools & internal capability lifecycle events MUST NEVER surface in Level 0/1 UI.
    assert projector.on_event(RunEvent(type="tool_started", name="discover_tools", arguments={"query": "报销"})) is None
    assert projector.on_event(RunEvent(type="tool_completed", name="discover_tools", result={"capabilities": []})) is None
    assert projector.on_event(RunEvent(type="capability_activated", name="knowledge.rag")) is None

    # search_knowledge projects to concise single-line summaries without raw data.
    started = projector.on_event(
        RunEvent(type="tool_started", name="search_knowledge", arguments={"query": "杭州住宿费上限"})
    )
    assert started is not None
    assert started.event_type is PresentationEventType.ACTIVITY_SUMMARY_UPDATED
    assert started.payload["summary"] == "正在检索相关资料"
    assert "杭州" not in str(started.payload)
    assert "search_knowledge" not in str(started.payload)

    completed = projector.on_event(
        RunEvent(
            type="tool_completed",
            name="search_knowledge",
            content='{"evidence": [{"key": "K1", "text": "SECRET"}, {"key": "K2", "text": "X"}, {"key": "K3", "text": "Y"}, {"key": "K4", "text": "Z"}, {"key": "K5", "text": "W"}], "remaining": 5}',
        )
    )
    assert completed is not None
    assert completed.payload["summary"] == "已找到 5 条相关依据"
    assert "SECRET" not in str(completed.payload)
    assert "K1" not in str(completed.payload)
