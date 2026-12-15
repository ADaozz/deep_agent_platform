"""Workflow model selection, structured output and a single repair attempt."""

from __future__ import annotations

import json
import uuid
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from packages.contracts.runtime import RuntimeModel
from packages.platform_core.application.model_resolution import resolve_model
from packages.platform_core.domain.ports import ModelFactoryPort
from packages.platform_core.domain.tenancy import TenantContext
from packages.platform_core.domain.workflows import WorkflowNodeSpec, WorkflowOutputFieldSpec


@dataclass(frozen=True)
class ModelOutput:
    text: str
    data: dict[str, Any]
    model: str
    usage: dict[str, int]
    run_id: str = field(default_factory=lambda: f"wfl_{uuid.uuid4().hex[:20]}")


class WorkflowModelPort(Protocol):
    def __call__(
        self, ctx: TenantContext, spec: WorkflowNodeSpec, *, project_id: str | None, allowed: Collection[str] | None,
        session_id: str, system_prompt: str, user_prompt: str,
    ) -> ModelOutput: ...


def _instructions(schema: dict[str, WorkflowOutputFieldSpec]) -> str:
    lines = ["你必须严格只输出一个合法 JSON 对象（不要包含 Markdown 代码块或任何额外解释文字），字段契约如下："]
    for name, spec in schema.items():
        required = "必填" if spec.required else "可选"
        choices = f"，允许值={spec.enum}" if spec.enum else ""
        lines.append(f'- "{name}" ({spec.type}, {required}{choices}): {spec.description}')
    return "\n".join(lines)


_TYPES = {"string": (str,), "number": (int, float), "boolean": (bool,), "array": (list,), "object": (dict,)}
_RESERVED = frozenset({"_usage", "_metrics", "_model", "runtime_thread_id", "llm_run_id"})


def _parse(text: str, schema: dict[str, WorkflowOutputFieldSpec]) -> dict[str, Any]:
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        # Also accept a fenced object or a short explanation outside the object.
        value = json.loads(text[text.find("{"):text.rfind("}") + 1])
    if not isinstance(value, dict):
        raise ValueError("输出不是合法 JSON 对象")  # noqa: TRY004
    for name, spec in schema.items():
        if value.get(name) is None:
            if spec.required:
                raise ValueError(f"缺少必填字段 '{name}'")
        elif type(value[name]) not in _TYPES[spec.type]:
            raise ValueError(f"字段 '{name}' 必须为 {spec.type}")
        elif spec.enum and value[name] not in spec.enum:
            raise ValueError(f"字段 '{name}' 不在允许集合 {spec.enum} 中")
    return {k: v for k, v in value.items() if k not in _RESERVED}


@dataclass(frozen=True)
class WorkflowModel:
    models: ModelFactoryPort
    complete: Callable[[RuntimeModel, str, Sequence[str], float | None], tuple[str, dict[str, int]]]

    def __call__(
        self, ctx: TenantContext, spec: WorkflowNodeSpec, *, project_id: str | None, allowed: Collection[str] | None,
        session_id: str, system_prompt: str, user_prompt: str,
    ) -> ModelOutput:
        binding = resolve_model(
            self.models, spec.model_id or "default", ctx=ctx, project_id=project_id, session_id=session_id,
            allowed=allowed, reasoning_effort=spec.reasoning_effort,
        )
        model = binding.model_id or spec.model_id or "default"
        schema = spec.output_schema if spec.response_format == "json_schema" else {}
        system = system_prompt.strip()
        if schema:
            system = f"{system}\n\n{_instructions(schema)}".strip()
        prompts = [user_prompt]
        usage: Counter[str] = Counter()
        for attempt in range(2):
            text, counts = self.complete(binding, system, prompts, spec.temperature)
            usage.update(counts)
            if not schema:
                return ModelOutput(text, {}, model, dict(usage))
            try:
                data = _parse(text, schema)
                encoded = json.dumps(data, ensure_ascii=False, allow_nan=False)
                return ModelOutput(encoded, data, model, dict(usage))
            except (ValueError, RecursionError) as exc:
                if attempt:
                    raise ValueError(f"LLM node '{spec.id}' JSON output failed schema validation: {exc}") from exc
                prompts.append(f"上一次输出未满足 JSON 字段契约（问题：{exc}）：\n{text[:1800]}\n\n请修复并仅输出一个合法 JSON 对象。")
        raise AssertionError("unreachable")
