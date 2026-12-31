"""Runtime Dynamic Capability Discovery & LangChain DynamicCapabilityMiddleware.

Design principles (Dynamic Agent, Static Core, Lazy Capabilities):
- Default model requests carry Core tools + a single lightweight `discover_tools(query)` entry point.
- Capability state lives in LangGraph checkpoint state (`_dynamic_capabilities`, private channel with
  parallel-safe merge reducer), isolated per `(tenant_id, branch_id / runtime_thread_id)` and `run_id`.
- Dynamic tool schemas and capability-specific instructions are injected ONLY while active, and
  removed cleanly at safe model-call boundaries (never while tool calls are pending execution).
- Every model-call injection and every dynamic tool execution re-verifies live identity & permissions.
"""

from __future__ import annotations

import fnmatch
import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Annotated, Any, NotRequired

from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain.agents.middleware.types import ExtendedModelResponse, ModelResponse, PrivateStateAttr
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import Command
from pydantic import BaseModel, Field

from packages.contracts.capabilities import (
    CapabilityActivationState,
    CapabilityStateRecord,
    DynamicToolCapabilityProvider,
    ToolCapabilityManifest,
)
from packages.contracts.runtime import RuntimeScope
from packages.platform_core.domain.scope import matches_policy_pattern
from packages.runtime_adapter.execution_budget import EXECUTOR_FORBIDDEN_TOOLS

DYNAMIC_CAPABILITIES_STATE_KEY = "_dynamic_capabilities"
DISCOVER_TOOLS_NAME = "discover_tools"
logger = logging.getLogger(__name__)


def _visible_manifest(
    provider: DynamicToolCapabilityProvider, scope: RuntimeScope,
) -> ToolCapabilityManifest | None:
    manifest = provider.describe(scope)
    if manifest is None:
        return None
    # A managed execution has no interactive approval prompt. Never treat that as consent.
    if scope.execution_role == "session_executor" and (
        manifest.requires_approval or EXECUTOR_FORBIDDEN_TOOLS.intersection(manifest.tool_names)
    ):
        return None
    if scope.blocked_tool_patterns:
        visible = tuple(
            item for item in manifest.tool_summaries if not matches_policy_pattern(item[0], scope.blocked_tool_patterns)
        )
        return replace(manifest, tool_summaries=visible) if visible else None
    return manifest


def _allows_tool(manifest: ToolCapabilityManifest | None, tool_name: str, scope: RuntimeScope) -> bool:
    return (
        manifest is not None
        and not (scope.execution_role == "session_executor" and tool_name in EXECUTOR_FORBIDDEN_TOOLS)
        and not matches_policy_pattern(tool_name, scope.blocked_tool_patterns)
        and any(fnmatch.fnmatchcase(tool_name, pattern) for pattern in manifest.tool_names)
    )


def _exhausted(remaining: int | None) -> bool:
    return remaining is not None and remaining <= 0


_EN_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "at",
        "be",
        "by",
        "check",
        "find",
        "for",
        "from",
        "get",
        "help",
        "in",
        "is",
        "list",
        "lookup",
        "my",
        "need",
        "of",
        "on",
        "or",
        "our",
        "query",
        "read",
        "search",
        "show",
        "the",
        "to",
        "tool",
        "tools",
        "user",
        "want",
        "with",
    }
)

_ZH_GENERIC_PHRASES = (
    "请帮我",
    "帮我",
    "查询",
    "查找",
    "搜索",
    "获取",
    "查看",
    "一下",
    "工具",
    "能力",
    "需要",
    "想要",
    "请问",
    "可以",
    "能否",
    "如何",
    "什么",
    "哪些",
    "我的",
    "当前",
    "相关",
    "进行",
    "使用",
)


def _discovery_tokens(text: str) -> set[str]:
    cleaned = text.casefold()
    for phrase in _ZH_GENERIC_PHRASES:
        cleaned = cleaned.replace(phrase, " ")
    tokens: set[str] = set()
    for part in re.findall(r"[a-z0-9_.-]+|[\u3400-\u9fff]+", cleaned):
        if part.isascii():
            if len(part) >= 2 and part not in _EN_STOPWORDS:
                tokens.add(part)
                for sub in re.split(r"[_.-]+", part):
                    if len(sub) >= 2 and sub not in _EN_STOPWORDS:
                        tokens.add(sub)
        else:
            if len(part) >= 2:
                tokens.update(part[i : i + 2] for i in range(len(part) - 1))
    return tokens


@dataclass(frozen=True)
class DiscoveryMatch:
    manifest: ToolCapabilityManifest
    provider: DynamicToolCapabilityProvider
    score: float


class CapabilityDiscoveryService:
    """Zero-LLM lightweight capability discovery over live-authorized manifests."""

    def __init__(self, providers: Sequence[DynamicToolCapabilityProvider]) -> None:
        self._providers: tuple[DynamicToolCapabilityProvider, ...] = tuple(providers)

    @property
    def providers(self) -> tuple[DynamicToolCapabilityProvider, ...]:
        return self._providers

    def provider_by_id(self, capability_id: str) -> DynamicToolCapabilityProvider | None:
        for provider in self._providers:
            if provider.capability_id == capability_id:
                return provider
        return None

    def provider_for_tool(self, tool_name: str) -> DynamicToolCapabilityProvider | None:
        for provider in self._providers:
            if tool_name in provider.tool_names:
                return provider
        return None

    def discover(self, query: str, scope: RuntimeScope, *, limit: int = 4) -> list[DiscoveryMatch]:
        if scope.is_coordinator:
            return []
        clean_query = query.strip()
        if not clean_query:
            return []
        query_lower = clean_query.casefold()
        query_tokens = _discovery_tokens(clean_query)

        matches: list[DiscoveryMatch] = []
        for provider in self._providers:
            # Unauthorized providers return None and NEVER appear in discovery results.
            manifest = _visible_manifest(provider, scope)
            if manifest is None:
                continue
            score = self._score(query_lower, query_tokens, manifest)
            if score > 0:
                matches.append(DiscoveryMatch(manifest=manifest, provider=provider, score=score))
        matches.sort(key=lambda item: (-item.score, item.manifest.capability_id))
        return matches[:limit]

    @staticmethod
    def _score(query_lower: str, query_tokens: set[str], manifest: ToolCapabilityManifest) -> float:
        score = 0.0
        # 1. Exact capability_id or tool_name mention.
        if manifest.capability_id.casefold() in query_lower:
            score += 10.0
        for tool_name in manifest.tool_names:
            if tool_name.casefold() in query_lower:
                score += 10.0

        # 2. Direct keyword / phrase matches (supports Chinese & English phrases and space names).
        for kw in manifest.discovery_keywords:
            kw_low = kw.strip().casefold()
            if not kw_low:
                continue
            if kw_low.isascii():
                if re.search(rf"(?<![a-z0-9]){re.escape(kw_low)}(?![a-z0-9])", query_lower):
                    score += 4.0
            elif kw_low in query_lower:
                score += 4.0

        # 3. Token overlap with title, description, tool summaries, and authorized scope summary.
        if query_tokens:
            corpus_parts = [
                manifest.title,
                manifest.description,
                manifest.scope_summary,
                *(summary for _, summary in manifest.tool_summaries),
                *manifest.discovery_keywords,
            ]
            corpus_tokens = _discovery_tokens(" ".join(corpus_parts))
            overlap = query_tokens & corpus_tokens
            if overlap:
                score += float(len(overlap)) * 1.5
        return score


def _merge_capability_states(
    current: dict[str, dict[str, Any]] | None,
    update: dict[str, dict[str, Any]] | None,
) -> dict[str, dict[str, Any]]:
    """Parallel-safe reducer for checkpointed dynamic capability state."""
    merged: dict[str, dict[str, Any]] = dict(current or {})
    if not update:
        return merged
    for cap_id, raw in update.items():
        if raw is None:
            merged.pop(cap_id, None)
            continue
        incoming = dict(raw)
        prev = merged.get(cap_id)
        if prev is not None and prev.get("run_id") == incoming.get("run_id"):
            if prev.get("activation_state") == CapabilityActivationState.REVOKED.value:
                continue
            if (
                incoming.get("activation_state") != CapabilityActivationState.REVOKED.value
                and isinstance(prev.get("remaining_budget"), int)
                and isinstance(incoming.get("remaining_budget"), int)
                and incoming["remaining_budget"] > prev["remaining_budget"]
                and incoming.get("activation_state") == prev.get("activation_state")
            ):
                incoming["remaining_budget"] = prev["remaining_budget"]
        merged[cap_id] = incoming
    return merged


class DynamicCapabilityState(AgentState):
    """Private checkpointed AgentState extension storing per-run dynamic capability state."""

    _dynamic_capabilities: Annotated[
        NotRequired[dict[str, dict[str, Any]]],
        PrivateStateAttr,
        _merge_capability_states,
    ]


class DiscoverToolsArgs(BaseModel):
    """Lean input schema for capability discovery."""

    query: str = Field(
        min_length=1,
        max_length=256,
        description="自然语言描述当前任务所需的扩展能力（如：检索历史上传文件、联网搜索网页、抓取网页内容、查询内部规范、查询历史项目决策）。",
    )


def _tool_name(tool_obj: Any) -> str:
    if isinstance(tool_obj, Mapping):
        if isinstance(tool_obj.get("name"), str):
            return tool_obj["name"]
        fn = tool_obj.get("function")
        if isinstance(fn, Mapping) and isinstance(fn.get("name"), str):
            return fn["name"]
        return ""
    return str(getattr(tool_obj, "name", "") or "")


def _revoked_tool_result(record: CapabilityStateRecord, call: Mapping[str, Any]) -> Command:
    name = str(call["name"])
    error = ToolMessage(
        content="当前能力授权已失效。",
        tool_call_id=str(call.get("id") or name),
        name=name,
        status="error",
    )
    return Command(update={
        DYNAMIC_CAPABILITIES_STATE_KEY: {record.capability_id: record.to_dict()},
        "messages": [error],
    })


def _append_system_text(request: Any, text: str) -> Any:
    if not text:
        return request
    original = getattr(request, "system_message", None)
    if original is None:
        message = SystemMessage(content=text)
    elif isinstance(original.content, str):
        message = original.model_copy(update={"content": f"{original.content}\n\n{text}"})
    else:
        message = original.model_copy(update={"content": [*original.content, {"type": "text", "text": text}]})
    return request.override(system_message=message)


def _pending_tool_call_names(messages: Sequence[BaseMessage]) -> set[str]:
    """Return tool names from the latest AIMessage whose ToolMessage results are not yet present."""
    last_ai_idx = -1
    for idx in range(len(messages) - 1, -1, -1):
        if isinstance(messages[idx], AIMessage):
            last_ai_idx = idx
            break
    if last_ai_idx < 0:
        return set()
    ai_msg = messages[last_ai_idx]
    calls = getattr(ai_msg, "tool_calls", None) or ()
    if not calls:
        return set()
    completed_ids = {
        str(getattr(msg, "tool_call_id", "") or "")
        for msg in messages[last_ai_idx + 1 :]
        if isinstance(msg, ToolMessage)
    }
    return {
        str(call.get("name") or "")
        for call in calls
        if str(call.get("id") or "") not in completed_ids and call.get("name")
    }


def _recently_executed_tool_names(messages: Sequence[BaseMessage]) -> set[str]:
    """Return tool names executed immediately before this model call."""
    names: set[str] = set()
    for msg in reversed(messages):
        if isinstance(msg, ToolMessage):
            name = str(getattr(msg, "name", "") or "")
            if name:
                names.add(name)
        else:
            break
    return names


def _to_model_response(response: Any) -> ModelResponse:
    if isinstance(response, ModelResponse):
        return response
    if isinstance(response, AIMessage):
        return ModelResponse(result=[response])
    return response


class DynamicCapabilityMiddleware(AgentMiddleware):
    """Runtime middleware for lazy capability discovery, progressive injection, and live re-auth.

    Responsibilities:
    1. Expose lightweight `discover_tools(query)` without pre-loading dynamic tool schemas.
    2. Register discovered & authorized capabilities into checkpointed state.
    3. Dynamically inject active tool schemas and progressive instructions on the next model call.
    4. Resolve concrete tool executors on dynamic tool calls via `wrap_tool_call` / `awrap_tool_call`.
    5. Re-verify live identity, permissions, and scope before both model injection and tool execution.
    6. Preserve Core approvals, cancellation, compaction, budgets, and event projection.
    7. Safely deactivate stale or unused capabilities only at safe model-call boundaries (never while
       pending tool calls exist).
    """

    state_schema = DynamicCapabilityState

    def __init__(
        self,
        *,
        scope: RuntimeScope,
        providers: Sequence[DynamicToolCapabilityProvider],
        idle_deactivate_after: int | None = 3,
        on_lifecycle_event: Callable[[CapabilityStateRecord, str], None] | None = None,
    ) -> None:
        super().__init__()
        if scope.is_coordinator:
            raise PermissionError("Coordinators cannot load dynamic capabilities")
        self._scope = scope
        self._discovery = CapabilityDiscoveryService(providers)
        self._idle_deactivate_after = idle_deactivate_after
        self._on_lifecycle_event = on_lifecycle_event
        self.tools: list[BaseTool] = [self._build_discover_tool()]

    def _notify(self, record: CapabilityStateRecord, event: str) -> None:
        if self._on_lifecycle_event is not None:
            try:
                self._on_lifecycle_event(record, event)
            except Exception as exc:  # noqa: BLE001 - diagnostic observer must never break execution
                logger.debug("dynamic_capability.observer_failed: %s", type(exc).__name__)

    def _build_discover_description(self) -> str:
        base = (
            "按需发现并加载当前任务所需的已授权扩展工具。"
            "当任务涉及下述扩展能力时，请优先调用本工具加载对应专业能力（不要用 execute 编写临时脚本绕过），"
            "匹配的工具将在下一步立即可用。"
        )
        entries: list[str] = []
        for provider in self._discovery.providers:
            if getattr(provider, "always_active", False):
                continue
            manifest = _visible_manifest(provider, self._scope)
            if manifest is None:
                continue
            names = manifest.tool_names
            if not names:
                continue
            if len(names) <= 6:
                tool_list = ", ".join(names)
            else:
                tool_list = f"{', '.join(names[:6])} 等 {len(names)} 个工具"
            entries.append(f"{manifest.title}（{tool_list}）")
        if not entries:
            return base
        return f"{base}\n当前可发现工具：{'；'.join(entries)}。"

    def _build_discover_tool(self) -> BaseTool:
        mw = self

        def _discover(query: str, runtime: ToolRuntime) -> Command:
            return mw._handle_discover(query=query, runtime=runtime)

        async def _adiscover(query: str, runtime: ToolRuntime) -> Command:
            return mw._handle_discover(query=query, runtime=runtime)

        return StructuredTool.from_function(
            name=DISCOVER_TOOLS_NAME,
            description=self._build_discover_description(),
            func=_discover,
            coroutine=_adiscover,
            args_schema=DiscoverToolsArgs,
        )

    def _handle_discover(self, *, query: str, runtime: ToolRuntime) -> Command:
        tool_call_id = str(getattr(runtime, "tool_call_id", "") or DISCOVER_TOOLS_NAME)
        matches = self._discovery.discover(query, self._scope)
        if not matches:
            payload = {
                "capabilities": [],
                "notice": "当前未发现匹配此需求的已授权扩展能力。请使用现有工具完成任务或如实说明限制。",
            }
            return Command(
                update={
                    "messages": [
                        ToolMessage(
                            content=json.dumps(payload, ensure_ascii=False),
                            tool_call_id=tool_call_id,
                            name=DISCOVER_TOOLS_NAME,
                        )
                    ]
                }
            )

        state_updates: dict[str, dict[str, Any]] = {}
        discovered_items: list[dict[str, Any]] = []
        for match in matches:
            manifest = match.manifest
            provider = match.provider
            discovered_record = CapabilityStateRecord(
                run_id=self._scope.run_id,
                branch_id=self._scope.branch_id,
                capability_id=manifest.capability_id,
                capability_version=manifest.capability_version,
                activation_state=CapabilityActivationState.DISCOVERED,
                authorized_scope=dict(manifest.authorized_scope),
                remaining_budget=provider.remaining_budget(self._scope),
                tool_names=manifest.tool_names,
                idle_steps=0,
            )
            self._notify(discovered_record, "discovered")

            authorized, refreshed_scope, _reason = provider.authorize(self._scope, discovered_record)
            if not authorized:
                revoked = replace(discovered_record, activation_state=CapabilityActivationState.REVOKED)
                self._notify(revoked, "revoked")
                continue
            if _exhausted(discovered_record.remaining_budget):
                continue

            activated_record = replace(
                discovered_record,
                activation_state=CapabilityActivationState.ACTIVATED,
                authorized_scope=dict(refreshed_scope or manifest.authorized_scope),
                idle_steps=0,
            )
            state_updates[manifest.capability_id] = activated_record.to_dict()
            self._notify(activated_record, "activated")
            discovered_items.append(
                {
                    "capability_id": manifest.capability_id,
                    "kind": manifest.kind.value,
                    "tools": [{"name": name, "summary": summary} for name, summary in manifest.tool_summaries],
                    "description": manifest.description,
                    "available_scope": manifest.scope_summary,
                }
            )

        if not discovered_items:
            payload = {
                "capabilities": [],
                "notice": "当前未发现匹配此需求的已授权扩展能力。",
            }
            return Command(
                update={
                    "messages": [
                        ToolMessage(
                            content=json.dumps(payload, ensure_ascii=False),
                            tool_call_id=tool_call_id,
                            name=DISCOVER_TOOLS_NAME,
                        )
                    ]
                }
            )

        payload = {
            "capabilities": discovered_items,
            "notice": "已加载上述授权能力，对应工具将在下一步立即可用，请直接调用。",
        }
        return Command(
            update={
                DYNAMIC_CAPABILITIES_STATE_KEY: state_updates,
                "messages": [
                    ToolMessage(
                        content=json.dumps(payload, ensure_ascii=False),
                        tool_call_id=tool_call_id,
                        name=DISCOVER_TOOLS_NAME,
                    )
                ],
            }
        )

    def _prepare_model_request(self, request: Any) -> tuple[Any, dict[str, dict[str, Any]]]:
        state = getattr(request, "state", None) or {}
        raw_caps = state.get(DYNAMIC_CAPABILITIES_STATE_KEY) or {}
        messages = list(getattr(request, "messages", None) or ())
        pending_tools = _pending_tool_call_names(messages)
        recent_tools = _recently_executed_tool_names(messages)

        existing_tools = list(getattr(request, "tools", None) or ())
        existing_names = {_tool_name(t) for t in existing_tools}
        injected_tools: list[Any] = []
        injected_instructions: list[str] = []
        active_cap_ids: set[str] = set()
        state_updates: dict[str, dict[str, Any]] = {}

        for cap_id, raw_record in raw_caps.items():
            if not isinstance(raw_record, Mapping):
                continue
            record = CapabilityStateRecord.from_dict(raw_record)
            has_pending = bool(pending_tools.intersection(record.tool_names))

            # Stale state from a previous run on this branch: deactivate safely before model call 1.
            if record.run_id != self._scope.run_id or record.branch_id != self._scope.branch_id:
                if not has_pending and record.activation_state is not CapabilityActivationState.DEACTIVATED:
                    deactivated = replace(
                        record,
                        activation_state=CapabilityActivationState.DEACTIVATED,
                        idle_steps=0,
                    )
                    state_updates[cap_id] = deactivated.to_dict()
                    self._notify(deactivated, "deactivated_new_run")
                continue

            if record.activation_state in {
                CapabilityActivationState.DEACTIVATED,
                CapabilityActivationState.REVOKED,
            }:
                continue

            # Track idle steps across non-using tool cycles and safely unload when unused.
            used_recently = bool(recent_tools.intersection(record.tool_names)) or (
                DISCOVER_TOOLS_NAME in recent_tools
            )
            provider = self._discovery.provider_by_id(record.capability_id)
            next_idle = 0 if (used_recently or not recent_tools) else record.idle_steps + 1
            if (
                not getattr(provider, "always_active", False)
                and self._idle_deactivate_after is not None
                and next_idle >= self._idle_deactivate_after
                and not has_pending
            ):
                deactivated = replace(
                    record,
                    activation_state=CapabilityActivationState.DEACTIVATED,
                    idle_steps=next_idle,
                )
                state_updates[cap_id] = deactivated.to_dict()
                self._notify(deactivated, "deactivated_idle")
                continue

            manifest = _visible_manifest(provider, self._scope) if provider is not None else None
            if provider is None or manifest is None:
                revoked = replace(record, activation_state=CapabilityActivationState.REVOKED)
                state_updates[cap_id] = revoked.to_dict()
                self._notify(revoked, "revoked_missing_provider")
                continue

            authorized, refreshed_scope, _reason = provider.authorize(self._scope, record)
            if not authorized:
                revoked = replace(record, activation_state=CapabilityActivationState.REVOKED)
                state_updates[cap_id] = revoked.to_dict()
                self._notify(revoked, "revoked_auth")
                continue

            live_budget = provider.remaining_budget(self._scope)
            if _exhausted(live_budget):
                state_updates[cap_id] = replace(
                    record, activation_state=CapabilityActivationState.DEACTIVATED, remaining_budget=live_budget,
                ).to_dict()
                continue
            updated_record = replace(
                record,
                activation_state=CapabilityActivationState.ACTIVATED,
                authorized_scope=dict(refreshed_scope or record.authorized_scope),
                remaining_budget=live_budget,
                idle_steps=next_idle,
            )
            if updated_record.to_dict() != dict(raw_record):
                state_updates[cap_id] = updated_record.to_dict()

            active_cap_ids.add(cap_id)
            for tool_obj in provider.build_tools(self._scope, updated_record):
                name = _tool_name(tool_obj)
                if name and name not in existing_names and _allows_tool(manifest, name, self._scope):
                    injected_tools.append(tool_obj)
                    existing_names.add(name)
            inst = provider.instructions(self._scope, updated_record).strip()
            if inst:
                injected_instructions.append(inst)

        # Eagerly activate always-on authorized capabilities (e.g. web_search/web_fetch) from Turn 1.
        for provider in self._discovery.providers:
            if provider.capability_id in active_cap_ids or not getattr(provider, "always_active", False):
                continue
            prev_raw = state_updates.get(provider.capability_id, raw_caps.get(provider.capability_id))
            if (
                isinstance(prev_raw, Mapping)
                and prev_raw.get("run_id") == self._scope.run_id
                and prev_raw.get("branch_id") == self._scope.branch_id
                and prev_raw.get("activation_state") == CapabilityActivationState.REVOKED.value
            ):
                continue
            manifest = _visible_manifest(provider, self._scope)
            if manifest is None:
                continue
            authorized, refreshed_scope, _reason = provider.authorize(self._scope, None)
            if not authorized:
                continue
            live_budget = provider.remaining_budget(self._scope)
            if _exhausted(live_budget):
                continue
            activated_record = CapabilityStateRecord(
                run_id=self._scope.run_id,
                branch_id=self._scope.branch_id,
                capability_id=manifest.capability_id,
                capability_version=manifest.capability_version,
                activation_state=CapabilityActivationState.ACTIVATED,
                authorized_scope=dict(refreshed_scope or manifest.authorized_scope),
                remaining_budget=live_budget,
                tool_names=manifest.tool_names,
                idle_steps=0,
            )
            state_updates[manifest.capability_id] = activated_record.to_dict()
            self._notify(activated_record, "activated")
            active_cap_ids.add(manifest.capability_id)
            injected_any = False
            for tool_obj in provider.build_tools(self._scope, activated_record):
                name = _tool_name(tool_obj)
                if name and name not in existing_names and _allows_tool(manifest, name, self._scope):
                    injected_tools.append(tool_obj)
                    existing_names.add(name)
                    injected_any = True
            if injected_any:
                inst = provider.instructions(self._scope, activated_record).strip()
                if inst:
                    injected_instructions.append(inst)

        # Optional ultra-short scope constraint note only when user explicitly pinned a scope.
        for provider in self._discovery.providers:
            if provider.capability_id in active_cap_ids:
                continue
            hint = provider.pre_discovery_hint(self._scope)
            if hint and hint.strip():
                injected_instructions.append(hint.strip())

        modified = request
        if injected_tools:
            modified = modified.override(tools=[*existing_tools, *injected_tools])
        if injected_instructions:
            modified = _append_system_text(modified, "\n\n".join(injected_instructions))
        return modified, state_updates

    def wrap_model_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        modified, state_updates = self._prepare_model_request(request)
        response = handler(modified)
        if not state_updates:
            return response
        return ExtendedModelResponse(
            model_response=_to_model_response(response),
            command=Command(update={DYNAMIC_CAPABILITIES_STATE_KEY: state_updates}),
        )

    async def awrap_model_call(self, request: Any, handler: Callable[[Any], Awaitable[Any]]) -> Any:
        modified, state_updates = self._prepare_model_request(request)
        response = await handler(modified)
        if not state_updates:
            return response
        return ExtendedModelResponse(
            model_response=_to_model_response(response),
            command=Command(update={DYNAMIC_CAPABILITIES_STATE_KEY: state_updates}),
        )

    def _resolve_dynamic_tool_call(
        self,
        request: Any,
    ) -> tuple[DynamicToolCapabilityProvider | None, CapabilityStateRecord | None, Any | None, ToolMessage | Command | None]:
        call = getattr(request, "tool_call", None) or {}
        tool_name = str(call.get("name") or "")
        call_id = str(call.get("id") or tool_name)
        if matches_policy_pattern(tool_name, self._scope.blocked_tool_patterns):
            return (
                None,
                None,
                None,
                ToolMessage(
                    content=f"工具 {tool_name} 已被组织或项目安全策略禁止执行。",
                    tool_call_id=call_id,
                    name=tool_name,
                    status="error",
                ),
            )
        state = getattr(request, "state", None) or {}
        raw_caps = state.get(DYNAMIC_CAPABILITIES_STATE_KEY) or {}
        provider = self._discovery.provider_for_tool(tool_name)
        if provider is None:
            # A refreshed provider may have dropped a previously injected tool. Its
            # checkpoint identifies the owner only, never the current permission.
            for cap_id, raw in raw_caps.items():
                if (
                    isinstance(raw, Mapping)
                    and raw.get("run_id") == self._scope.run_id
                    and raw.get("branch_id") == self._scope.branch_id
                    and any(fnmatch.fnmatchcase(tool_name, pattern) for pattern in (raw.get("tool_names") or ()))
                ):
                    provider = self._discovery.provider_by_id(cap_id)
                    if provider is None:
                        return None, None, None, ToolMessage(
                            content="当前能力不可用。", tool_call_id=call_id, name=tool_name, status="error",
                        )
                    break
            else:
                return None, None, None, None

        manifest = None
        raw_record = raw_caps.get(provider.capability_id)
        record = CapabilityStateRecord.from_dict(raw_record) if isinstance(raw_record, Mapping) else None

        if record is None or record.run_id != self._scope.run_id or record.branch_id != self._scope.branch_id:
            if getattr(provider, "always_active", False):
                manifest = _visible_manifest(provider, self._scope)
            if manifest is not None:
                record = CapabilityStateRecord(
                    run_id=self._scope.run_id,
                    branch_id=self._scope.branch_id,
                    capability_id=manifest.capability_id,
                    capability_version=manifest.capability_version,
                    activation_state=CapabilityActivationState.ACTIVATED,
                    authorized_scope=dict(manifest.authorized_scope),
                    tool_names=manifest.tool_names,
                )
            if record is None or record.run_id != self._scope.run_id or record.branch_id != self._scope.branch_id:
                return (
                    provider,
                    None,
                    None,
                    ToolMessage(
                        content=f"工具 {tool_name} 当前未激活。请先调用 {DISCOVER_TOOLS_NAME} 发现并加载所需能力。",
                        tool_call_id=call_id,
                        name=tool_name,
                        status="error",
                    ),
                )

        if record.activation_state is CapabilityActivationState.REVOKED:
            return (
                provider,
                record,
                None,
                ToolMessage(
                    content="当前能力授权已被撤销，无法继续执行。",
                    tool_call_id=call_id,
                    name=tool_name,
                    status="error",
                ),
            )

        if record.activation_state not in {
            CapabilityActivationState.ACTIVATED,
            CapabilityActivationState.EXECUTING,
        }:
            return (
                provider,
                record,
                None,
                ToolMessage(
                    content=f"工具 {tool_name} 当前已停用。如需继续使用，请先通过 {DISCOVER_TOOLS_NAME} 重新加载。",
                    tool_call_id=call_id,
                    name=tool_name,
                    status="error",
                ),
            )

        authorized, refreshed_scope, _reason = provider.authorize(self._scope, record)
        if not authorized:
            revoked = replace(record, activation_state=CapabilityActivationState.REVOKED, authorized_scope={})
            self._notify(revoked, "revoked_before_tool")
            return provider, revoked, None, _revoked_tool_result(revoked, call)

        manifest = manifest or _visible_manifest(provider, self._scope)
        if not _allows_tool(manifest, tool_name, self._scope):
            return provider, record, None, ToolMessage(
                content="当前能力不可用。", tool_call_id=call_id, name=tool_name, status="error",
            )
        remaining = provider.remaining_budget(self._scope)
        if _exhausted(remaining):
            return provider, record, None, ToolMessage(
                content="本轮工具调用次数已达上限。", tool_call_id=call_id, name=tool_name, status="error",
            )
        executing = replace(
            record,
            activation_state=CapabilityActivationState.EXECUTING,
            authorized_scope=dict(refreshed_scope or record.authorized_scope),
            remaining_budget=remaining,
            idle_steps=0,
        )
        self._notify(executing, "executing")

        tools = provider.build_tools(self._scope, executing)
        resolved = next((t for t in tools if _tool_name(t) == tool_name), None)
        if resolved is None:
            return (
                provider,
                executing,
                None,
                ToolMessage(
                    content=f"工具 {tool_name} 当前不可用。",
                    tool_call_id=call_id,
                    name=tool_name,
                    status="error",
                ),
            )
        return provider, executing, request.override(tool=resolved), None

    def _finalize_dynamic_tool_result(
        self,
        provider: DynamicToolCapabilityProvider,
        executing: CapabilityStateRecord,
        call: Mapping[str, Any],
        result: Any,
    ) -> Any:
        remaining = provider.remaining_budget(self._scope)
        authorized, refreshed_scope, _reason = provider.authorize(self._scope, executing)
        tool_name = str(call["name"])
        if not authorized or not _allows_tool(_visible_manifest(provider, self._scope), tool_name, self._scope):
            # Discard the entire response, including Command routing and non-message updates.
            revoked = replace(
                executing, activation_state=CapabilityActivationState.REVOKED, authorized_scope={}, remaining_budget=remaining,
            )
            self._notify(revoked, "revoked_after_tool")
            return _revoked_tool_result(revoked, call)

        # Exhaustion prevents another call, but the last authorized result is valid.
        post_record = replace(
            executing,
            activation_state=(
                CapabilityActivationState.DEACTIVATED if _exhausted(remaining) else CapabilityActivationState.ACTIVATED
            ),
            authorized_scope=dict(refreshed_scope or executing.authorized_scope),
            remaining_budget=remaining,
            idle_steps=0,
        )
        self._notify(post_record, "executed")
        cap_update = {provider.capability_id: post_record.to_dict()}

        if isinstance(result, Command):
            existing_update = dict(result.update or {}) if isinstance(result.update, Mapping) else {}
            existing_caps = dict(existing_update.get(DYNAMIC_CAPABILITIES_STATE_KEY) or {})
            existing_caps.update(cap_update)
            existing_update[DYNAMIC_CAPABILITIES_STATE_KEY] = existing_caps
            return replace(result, update=existing_update)
        if isinstance(result, ToolMessage):
            return Command(
                update={
                    DYNAMIC_CAPABILITIES_STATE_KEY: cap_update,
                    "messages": [result],
                }
            )
        return result

    def wrap_tool_call(self, request: Any, handler: Callable[[Any], Any]) -> Any:
        provider, executing, resolved_request, blocked = self._resolve_dynamic_tool_call(request)
        if blocked is not None:
            return blocked
        if provider is None:
            return handler(request)
        assert executing is not None and resolved_request is not None
        call = dict(request.tool_call)
        result = handler(resolved_request)
        return self._finalize_dynamic_tool_result(provider, executing, call, result)

    async def awrap_tool_call(self, request: Any, handler: Callable[[Any], Awaitable[Any]]) -> Any:
        provider, executing, resolved_request, blocked = self._resolve_dynamic_tool_call(request)
        if blocked is not None:
            return blocked
        if provider is None:
            return await handler(request)
        assert executing is not None and resolved_request is not None
        call = dict(request.tool_call)
        result = await handler(resolved_request)
        return self._finalize_dynamic_tool_result(provider, executing, call, result)
