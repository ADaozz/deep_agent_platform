"""Pure domain model, versioned Workflow DSL, safe condition evaluator, validator, and repository port.

Clean Architecture invariant: ZERO imports from SQLAlchemy, FastAPI, Temporal, or adapter packages.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
from collections import deque
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from packages.platform_core.domain.identity import AuthorizationError
from packages.platform_core.domain.tenancy import TenantContext
from packages.platform_core.domain.workflow_masking import validate_custom_regex
from packages.platform_core.domain.workflow_wire import validate_xml_tag

WorkflowNodeType = Literal[
    "input",
    "file_parse",
    "llm",
    "tool",
    "http_request",
    "knowledge",
    "code",
    "condition",
    "merge",
    "human_review",
    "subworkflow",
    "timer",
    "for_each",
    "resource_lease",
    "output",
]

WorkflowVisibility = Literal["personal", "project", "tenant"]
WorkflowTriggerType = Literal["manual", "schedule", "test", "api"]
WorkflowExecutionChannel = Literal["internal", "external_api"]
WorkflowEnvironment = Literal["debug", "test", "prod", "legacy"]


def execution_channel_of(trigger_type: str | None) -> WorkflowExecutionChannel:
    """Strictly separate in-platform runs from external versioned API runs."""
    return "external_api" if str(trigger_type or "").strip().lower() == "api" else "internal"
WorkflowScheduleType = Literal["once", "cron", "interval"]
WorkflowEdgeKind = Literal["normal", "loop_back"]
WorkflowWireFormat = Literal["json", "xml"]
WorkflowFileTransferMode = Literal["multipart", "base64", "file_id", "download_url"]
MaskingScope = Literal["input_to_llm", "node_output", "logs_and_trace", "api_response"]
MaskingStrategy = Literal["mask_partial", "redact", "placeholder_token"]
MaskingPreset = Literal["phone_cn", "id_card_cn", "bank_card", "email", "ipv4", "secret_key"]


class WorkflowConfirmationRequired(AuthorizationError):
    """The user must confirm an operation in the workflow UI."""


class WorkflowRunStatus(StrEnum):
    PENDING = "PENDING"
    READY = "READY"
    RUNNING = "RUNNING"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    WAITING_INPUT = "WAITING_INPUT"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    CANCELLING = "CANCELLING"
    CANCELLED = "CANCELLED"


TERMINAL_WORKFLOW_STATUSES = frozenset(
    {
        WorkflowRunStatus.COMPLETED,
        WorkflowRunStatus.FAILED,
        WorkflowRunStatus.SKIPPED,
        WorkflowRunStatus.CANCELLED,
    }
)


class WorkflowInputSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["string", "number", "boolean", "date_range", "file", "json", "array"] = "string"
    required: bool = False
    default: Any = None
    description: str = Field(default="", max_length=300)


class WorkflowIOContract(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: WorkflowWireFormat = "json"
    xml_root: str = Field(default="payload", max_length=64)
    carry_files: bool = False
    file_transfer_mode: WorkflowFileTransferMode = "multipart"
    max_files: int = Field(default=5, ge=1, le=20)
    accepted_file_types: list[str] = Field(default_factory=list, max_length=20)


class WorkflowResponseFieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["string", "number", "boolean", "array", "object", "file"] = "string"
    description: str = Field(default="", max_length=300)
    required: bool = True
    value_template: str = Field(default="", max_length=2000)
    default: Any = None


class MaskingCustomPattern(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=48)
    pattern: str = Field(min_length=1, max_length=200)
    replacement: str = Field(default="***", max_length=64)


class NodeMaskingPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    apply_to: list[MaskingScope] = Field(default_factory=lambda: ["input_to_llm", "logs_and_trace"])
    strategy: MaskingStrategy = "mask_partial"
    presets: list[MaskingPreset] = Field(default_factory=list, max_length=12)
    target_fields: list[str] = Field(default_factory=list, max_length=40)
    custom_patterns: list[MaskingCustomPattern] = Field(default_factory=list, max_length=12)


class WorkflowOutputFieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["string", "number", "boolean", "array", "object"] = "string"
    description: str = Field(default="", max_length=300)
    required: bool = True
    enum: list[str] = Field(default_factory=list, max_length=30)


class WorkflowStateFieldSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["string", "number", "boolean", "json", "list"] = "string"
    default: Any = None
    reducer: Literal["replace", "append", "merge"] = "replace"
    description: str = Field(default="", max_length=300)


class WorkflowConditionCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=32)
    label: str = Field(default="", max_length=64)
    expression: str = Field(default="", max_length=500)

    @field_validator("id")
    @classmethod
    def _validate_case_id(cls, value: str) -> str:
        clean = value.strip()
        if not clean or clean.lower() == "else":
            raise ValueError(f"Invalid condition case id {value!r}")
        if not _NODE_ID_RE.match(clean):
            raise ValueError(f"Invalid condition case id {value!r}: must start with a letter and use [a-zA-Z0-9_-]")
        return clean


class WorkflowRetryPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_attempts: int = Field(default=2, ge=1, le=5)
    backoff_seconds: int = Field(default=5, ge=1, le=300)
    retry_on_side_effect: bool = False


class WorkflowFailurePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    on_error: Literal["fail", "skip", "fallback"] = "fail"
    fallback_value: Any = None


class WorkflowResourceBudget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_steps: int = Field(default=25, ge=1, le=100)
    max_tokens: int = Field(default=200_000, ge=1000, le=2_000_000)
    max_duration_seconds: int = Field(default=1800, ge=10, le=86_400)
    max_parallel_nodes: int = Field(default=4, ge=1, le=16)


_NODE_ID_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")


class WorkflowHumanNotifyChannel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(default="", max_length=64)
    channel_type: Literal["connector", "webhook"] = "connector"
    label: str = Field(default="", max_length=80)
    connector_id: str | None = Field(default=None, max_length=128)
    tool_name: str | None = Field(default=None, max_length=128)
    tool_args: dict[str, Any] = Field(default_factory=dict)
    webhook_url: str | None = Field(default=None, max_length=500)
    recipients: list[str] = Field(default_factory=list, max_length=32)
    title_template: str = Field(default="", max_length=200)
    message_template: str = Field(default="", max_length=2000)


class WorkflowExternalRoleSpec(BaseModel):
    """Non-PII external role / approval group dictionary entry (resolved locally inside OA)."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=200)


class WorkflowAssigneePolicy(BaseModel):
    """Zero-PII external approver policy evaluated inside the caller's own OA directory."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["submitter_manager", "submitter_dept_head", "biz_dept_owner", "role", "input_var"]
    code: str = Field(default="", max_length=120)
    level: int = Field(default=1, ge=1, le=5)
    label: str = Field(default="", max_length=120)


class WorkflowCommandSpec(BaseModel):
    """Declarative business command returned in external API responses (Return-Intent pattern)."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=80)
    params: dict[str, Any] = Field(default_factory=dict)


class WorkflowNodeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    type: WorkflowNodeType
    title: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=500)
    system_prompt: str = Field(default="", max_length=6000)
    instruction: str = Field(default="", max_length=6000)
    model_id: str | None = Field(default=None, max_length=128)
    reasoning_effort: Literal["default", "quick", "think", "deep"] = "quick"
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    response_format: Literal["text", "json_schema"] = "text"
    output_schema: dict[str, WorkflowOutputFieldSpec] = Field(default_factory=dict)
    skill_refs: list[dict[str, str]] = Field(default_factory=list)
    knowledge_space_ids: list[str] = Field(default_factory=list)
    connector_id: str | None = Field(default=None, max_length=128)
    tool_name: str | None = Field(default=None, max_length=128)
    tool_args: dict[str, Any] = Field(default_factory=dict)
    credential_slot: str | None = Field(default=None, max_length=128)
    http_entry_kind: Literal["web_collect", "api_request"] | None = None
    http_scenario: str | None = Field(default=None, max_length=64)
    http_auth_mode: Literal["none", "connector"] = "connector"
    http_method: Literal["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    http_url: str = Field(default="", max_length=2048)
    http_headers: dict[str, str] = Field(default_factory=dict)
    http_query_params: dict[str, Any] = Field(default_factory=dict)
    http_body_type: Literal["none", "json", "text"] = "none"
    http_body: Any = None
    http_parse_mode: Literal["auto", "json", "html_text", "raw"] = "auto"
    http_expected_domains: list[str] = Field(default_factory=list, max_length=12)
    query: str = Field(default="", max_length=1000)
    file_source: str = Field(default="", max_length=1000)
    file_ids: list[str] = Field(default_factory=list, max_length=10)
    parse_mode: Literal["auto", "text", "table", "template"] = "auto"
    expression: str = Field(default="", max_length=500)
    cases: list[WorkflowConditionCase] = Field(default_factory=list, max_length=12)
    code: str = Field(default="", max_length=12000)
    code_language: Literal["python"] = "python"
    artifact_type: Literal["text", "markdown", "json", "html", "docx", "xlsx", "pptx"] | None = None
    artifact_filename: str | None = Field(default=None, max_length=180)
    output_fields: dict[str, WorkflowResponseFieldSpec] = Field(default_factory=dict)
    output_contract: WorkflowIOContract | None = None
    output_file_sources: list[str] = Field(default_factory=list, max_length=12)
    masking_policy: NodeMaskingPolicy | None = None
    review_prompt: str = Field(default="", max_length=1000)
    review_fields: list[dict[str, Any]] = Field(default_factory=list)
    allow_skip: bool = False
    reviewer_principal_ids: list[str] = Field(default_factory=list, max_length=32)
    reviewer_roles: list[str] = Field(default_factory=list, max_length=16)
    assignee_policy: WorkflowAssigneePolicy | None = None
    approval_mode: Literal["any_one", "all"] = "any_one"
    status_text: str = Field(default="", max_length=160)
    emit_commands: list[WorkflowCommandSpec] = Field(default_factory=list, max_length=10)
    allow_agent_review: bool = False
    notify_platform: bool = True
    notify_channels: list[WorkflowHumanNotifyChannel] = Field(default_factory=list, max_length=8)
    review_attachment_sources: list[str] = Field(default_factory=list, max_length=12)
    allow_response_attachments: bool = True
    require_reason_on_reject: bool = False
    on_reject: Literal["cancel", "continue"] = "cancel"
    subworkflow_id: str | None = Field(default=None, max_length=64)
    subworkflow_version_id: str | None = Field(default=None, max_length=64)
    subworkflow_name: str = Field(default="", max_length=140)
    # Composable merge semantics (enables 会签 / 或签 / N-of-K quorum via parallel + merge topology)
    merge_join_mode: Literal["all", "any", "quorum"] = "all"
    merge_quorum: int = Field(default=1, ge=1, le=32)
    merge_cancel_remaining: bool = True
    # Durable timer wait primitive
    timer_mode: Literal["duration", "until"] = "duration"
    timer_delay_seconds: int = Field(default=60, ge=1, le=31_536_000)
    timer_until: str = Field(default="", max_length=120)
    # Batch item decomposition & partial-failure tolerant fan-out primitive
    items_source: str = Field(default="", max_length=500)
    item_var: str = Field(default="item", max_length=64)
    for_each_mode: Literal["code", "tool", "subworkflow"] = "code"
    for_each_on_error: Literal["continue", "fail_fast"] = "continue"
    for_each_concurrency: int = Field(default=4, ge=1, le=16)
    # Declarative resource lease & desired-state reconciliation primitive
    lease_action: Literal["claim", "release", "query"] = "claim"
    lease_resource_type: str = Field(default="firewall_ip", max_length=80)
    lease_keys_source: str = Field(default="", max_length=500)
    lease_desired_state: str = Field(default="blocked", max_length=80)
    lease_ttl_seconds: int | None = Field(default=86400, ge=1, le=31_536_000)
    lease_ttl_template: str = Field(default="", max_length=200)
    lease_merge_policy: Literal["presence_union", "highest_priority", "numeric_sum"] = "presence_union"
    lease_priority: int = Field(default=100, ge=0, le=10000)
    lease_reconcile_mode: Literal["connector", "pull_ack", "hybrid"] = "hybrid"
    lease_wait_convergence: bool = False
    lease_reconcile_tool_activate: str | None = Field(default=None, max_length=128)
    lease_reconcile_tool_deactivate: str | None = Field(default=None, max_length=128)
    input_mapping: dict[str, str] = Field(default_factory=dict)
    state_updates: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: int = Field(default=300, ge=5, le=7200)
    retry_policy: WorkflowRetryPolicy = Field(default_factory=WorkflowRetryPolicy)
    failure_policy: WorkflowFailurePolicy = Field(default_factory=WorkflowFailurePolicy)
    has_side_effect: bool = False
    position: dict[str, float] | None = None

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        clean = value.strip()
        if not _NODE_ID_RE.match(clean):
            raise ValueError(f"Invalid node id {value!r}: must start with a letter and use [a-zA-Z0-9_-]")
        return clean


class WorkflowEdgeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str | None = Field(default=None, max_length=128)
    source: str = Field(min_length=1, max_length=64)
    target: str = Field(min_length=1, max_length=64)
    condition_label: str | None = Field(default=None, max_length=32)
    edge_kind: WorkflowEdgeKind = "normal"
    max_iterations: int = Field(default=3, ge=1, le=20)
    stagnation_key: str | None = Field(default=None, max_length=160)
    loop_condition: str | None = Field(default=None, max_length=500)


class WorkflowEnvVarSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=64)
    value_type: Literal["string", "number", "secret", "llm"] = "string"
    value: Any = ""
    description: str = Field(default="", max_length=300)


class WorkflowDSL(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    name: str = Field(min_length=1, max_length=140)
    description: str = Field(default="", max_length=1000)
    inputs: dict[str, WorkflowInputSpec] = Field(default_factory=dict)
    input_contract: WorkflowIOContract = Field(
        default_factory=lambda: WorkflowIOContract(format="json", xml_root="request", file_transfer_mode="multipart")
    )
    state_schema: dict[str, WorkflowStateFieldSpec] = Field(default_factory=dict)
    env_vars: list[WorkflowEnvVarSpec] = Field(default_factory=list, max_length=100)
    external_roles: list[WorkflowExternalRoleSpec] = Field(default_factory=list, max_length=100)
    nodes: list[WorkflowNodeSpec] = Field(min_length=1, max_length=100)
    edges: list[WorkflowEdgeSpec] = Field(default_factory=list, max_length=300)
    budget: WorkflowResourceBudget = Field(default_factory=WorkflowResourceBudget)
    default_trigger: Literal["manual", "schedule"] = "manual"
    schedule_cron: str | None = Field(default=None, max_length=100)
    schedule_timezone: str = Field(default="Asia/Shanghai", max_length=64)
    metadata: dict[str, Any] = Field(default_factory=dict)

    def canonical_hash(self) -> str:
        data = self.model_dump(mode="json")
        data.pop("metadata", None)
        payload = json.dumps(data, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Safe Restricted Condition Evaluator (Zero eval/exec; strict AST whitelist)
# ---------------------------------------------------------------------------

_ALLOWED_COMPARE_OPS = (ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn)
_ALLOWED_BOOL_OPS = (ast.And, ast.Or)
_ALLOWED_UNARY_OPS = (ast.Not, ast.USub, ast.UAdd)


class UnsafeExpressionError(ValueError):
    """Raised when a workflow condition expression violates the safe AST grammar."""


def _validate_ast_node(node: ast.AST, depth: int = 0) -> None:
    if depth > 20:
        raise UnsafeExpressionError("Expression nesting exceeds maximum allowed depth")
    if isinstance(node, ast.Expression):
        _validate_ast_node(node.body, depth + 1)
    elif isinstance(node, ast.BoolOp):
        if not isinstance(node.op, _ALLOWED_BOOL_OPS):
            raise UnsafeExpressionError(f"Unsupported boolean operator: {type(node.op).__name__}")
        for val in node.values:
            _validate_ast_node(val, depth + 1)
    elif isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, _ALLOWED_UNARY_OPS):
            raise UnsafeExpressionError(f"Unsupported unary operator: {type(node.op).__name__}")
        _validate_ast_node(node.operand, depth + 1)
    elif isinstance(node, ast.Compare):
        _validate_ast_node(node.left, depth + 1)
        for op in node.ops:
            if not isinstance(op, _ALLOWED_COMPARE_OPS):
                raise UnsafeExpressionError(f"Unsupported comparison operator: {type(op).__name__}")
        for comp in node.comparators:
            _validate_ast_node(comp, depth + 1)
    elif isinstance(node, ast.Constant):
        if not isinstance(node.value, (str, int, float, bool, type(None))):
            raise UnsafeExpressionError(f"Unsupported constant type: {type(node.value).__name__}")
    elif isinstance(node, ast.Name):
        if node.id.startswith("_"):
            raise UnsafeExpressionError(f"Private identifier not permitted: {node.id}")
    elif isinstance(node, ast.Attribute):
        if node.attr.startswith("_"):
            raise UnsafeExpressionError(f"Private attribute access not permitted: {node.attr}")
        _validate_ast_node(node.value, depth + 1)
    elif isinstance(node, ast.Subscript):
        _validate_ast_node(node.value, depth + 1)
        _validate_ast_node(node.slice, depth + 1)
    elif isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        for elt in node.elts:
            _validate_ast_node(elt, depth + 1)
    elif isinstance(node, ast.Dict):
        for k in node.keys:
            if k is None:
                raise UnsafeExpressionError("Dict unpacking not permitted")
            _validate_ast_node(k, depth + 1)
        for v in node.values:
            _validate_ast_node(v, depth + 1)
    else:
        raise UnsafeExpressionError(f"Disallowed expression construct: {type(node).__name__}")


def _eval_ast_node(node: ast.AST, env: Mapping[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body, env)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id == "true":
            return True
        if node.id == "false":
            return False
        if node.id == "null":
            return None
        return env.get(node.id)
    if isinstance(node, ast.Attribute):
        base = _eval_ast_node(node.value, env)
        if isinstance(base, Mapping):
            return base.get(node.attr)
        return None
    if isinstance(node, ast.Subscript):
        base = _eval_ast_node(node.value, env)
        key = _eval_ast_node(node.slice, env)
        if isinstance(base, Mapping):
            return base.get(key)
        if isinstance(base, Sequence) and not isinstance(base, (str, bytes)) and isinstance(key, int):
            return base[key] if -len(base) <= key < len(base) else None
        return None
    if isinstance(node, ast.List):
        return [_eval_ast_node(e, env) for e in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_eval_ast_node(e, env) for e in node.elts)
    if isinstance(node, ast.Set):
        return {_eval_ast_node(e, env) for e in node.elts}
    if isinstance(node, ast.Dict):
        return {_eval_ast_node(k, env): _eval_ast_node(v, env) for k, v in zip(node.keys, node.values, strict=True) if k is not None}
    if isinstance(node, ast.UnaryOp):
        val = _eval_ast_node(node.operand, env)
        if isinstance(node.op, ast.Not):
            return not bool(val)
        if isinstance(node.op, ast.USub):
            return -val
        if isinstance(node.op, ast.UAdd):
            return +val
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            res: Any = True
            for v in node.values:
                res = _eval_ast_node(v, env)
                if not res:
                    return False
            return bool(res)
        if isinstance(node.op, ast.Or):
            for v in node.values:
                res = _eval_ast_node(v, env)
                if res:
                    return True
            return False
    if isinstance(node, ast.Compare):
        left = _eval_ast_node(node.left, env)
        for op, comp in zip(node.ops, node.comparators, strict=True):
            right = _eval_ast_node(comp, env)
            ok = False
            if isinstance(op, ast.Eq):
                ok = left == right
            elif isinstance(op, ast.NotEq):
                ok = left != right
            elif isinstance(op, ast.Lt):
                ok = left is not None and right is not None and left < right
            elif isinstance(op, ast.LtE):
                ok = left is not None and right is not None and left <= right
            elif isinstance(op, ast.Gt):
                ok = left is not None and right is not None and left > right
            elif isinstance(op, ast.GtE):
                ok = left is not None and right is not None and left >= right
            elif isinstance(op, ast.In):
                ok = right is not None and left in right
            elif isinstance(op, ast.NotIn):
                ok = right is None or left not in right
            if not ok:
                return False
            left = right
        return True
    raise UnsafeExpressionError(f"Unsupported AST node at runtime: {type(node).__name__}")


def validate_safe_condition(expression: str) -> None:
    clean = expression.strip()
    if not clean:
        raise UnsafeExpressionError("Condition expression cannot be empty")
    try:
        tree = ast.parse(clean, mode="eval")
    except SyntaxError as exc:
        raise UnsafeExpressionError(f"Invalid condition syntax: {exc.msg}") from exc
    _validate_ast_node(tree)


def evaluate_safe_condition(expression: str, context: Mapping[str, Any]) -> bool:
    clean = expression.strip()
    validate_safe_condition(clean)
    tree = ast.parse(clean, mode="eval")
    return bool(_eval_ast_node(tree, context))


_SAFE_CODE_MODULES = frozenset(
    {
        "json",
        "re",
        "math",
        "datetime",
        "collections",
        "itertools",
        "statistics",
        "string",
        "functools",
        "decimal",
        "copy",
    }
)
_FORBIDDEN_CODE_NAMES = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "open",
        "__import__",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "input",
        "breakpoint",
        "exit",
        "quit",
        "memoryview",
        "type",
    }
)


class UnsafeCodeError(ValueError):
    """Raised when a workflow `code` node violates static safety constraints."""


def validate_safe_python_code(code: str) -> None:
    clean = (code or "").strip()
    if not clean:
        raise UnsafeCodeError("Code node requires non-empty Python code")
    try:
        tree = ast.parse(clean, mode="exec")
    except SyntaxError as exc:
        raise UnsafeCodeError(f"Invalid Python syntax on line {exc.lineno}: {exc.msg}") from exc

    has_main = False
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "main":
            has_main = True
        elif isinstance(node, ast.AsyncFunctionDef) and node.name == "main":
            raise UnsafeCodeError("Code node main() must be a synchronous function")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".", 1)[0]
                if root_mod not in _SAFE_CODE_MODULES:
                    raise UnsafeCodeError(f"Disallowed import module: {alias.name!r}")
        elif isinstance(node, ast.ImportFrom):
            root_mod = (node.module or "").split(".", 1)[0]
            if node.level > 0 or root_mod not in _SAFE_CODE_MODULES:
                raise UnsafeCodeError(f"Disallowed import from module: {node.module!r}")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                raise UnsafeCodeError(f"Private/dunder attribute access not permitted: {node.attr!r}")
        elif isinstance(node, ast.Name):
            if node.id in _FORBIDDEN_CODE_NAMES or node.id.startswith("__"):
                raise UnsafeCodeError(f"Disallowed identifier: {node.id!r}")
        elif isinstance(node, ast.Global):
            raise UnsafeCodeError("global statement is not permitted")

    if not has_main:
        raise UnsafeCodeError("Code node must define `def main(inputs, nodes, state):`")


def apply_state_reducer(spec: WorkflowStateFieldSpec | None, current: Any, incoming: Any) -> Any:
    reducer = spec.reducer if spec is not None else "replace"
    if reducer == "append":
        base = list(current) if isinstance(current, list) else ([] if current is None else [current])
        if isinstance(incoming, list):
            return [*base, *incoming]
        return [*base, incoming]
    if reducer == "merge":
        base_dict = dict(current) if isinstance(current, Mapping) else {}
        if isinstance(incoming, Mapping):
            return {**base_dict, **dict(incoming)}
        return base_dict
    return incoming


_TEMPLATE_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}")


def resolve_context_path(path: str, context: Mapping[str, Any]) -> Any:
    cur: Any = context
    for part in path.split("."):
        if part.startswith("_"):
            return None
        if isinstance(cur, Mapping) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def resolve_template_string(template: str, context: Mapping[str, Any]) -> str:
    def _replace(match: re.Match[str]) -> str:
        val = resolve_context_path(match.group(1), context)
        if val is None:
            return ""
        if isinstance(val, (dict, list)):
            return json.dumps(val, ensure_ascii=False)
        return str(val)

    return _TEMPLATE_RE.sub(_replace, template)


def resolve_templates(value: Any, context: Mapping[str, Any]) -> Any:
    if isinstance(value, str):
        exact = _TEMPLATE_RE.fullmatch(value.strip())
        if exact:
            resolved = resolve_context_path(exact.group(1), context)
            if resolved is not None:
                return resolved
        return resolve_template_string(value, context)
    if isinstance(value, list):
        return [resolve_templates(v, context) for v in value]
    if isinstance(value, dict):
        return {k: resolve_templates(v, context) for k, v in value.items()}
    return value


# ---------------------------------------------------------------------------
# Static Graph, Schema, Template, Permission & Budget Validator
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WorkflowValidationIssue:
    code: str
    severity: Literal["error", "warning"]
    message: str
    node_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "node_id": self.node_id,
        }


@dataclass(frozen=True)
class WorkflowValidationReport:
    valid: bool
    issues: tuple[WorkflowValidationIssue, ...]
    topological_order: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "issues": [i.to_dict() for i in self.issues],
            "topological_order": list(self.topological_order),
        }


_CRON_FIVE_FIELD_RE = re.compile(r"^\s*(\S+\s+){4}\S+\s*$")
_FORBIDDEN_HTTP_NODE_HEADERS = frozenset(
    {
        "cookie",
        "authorization",
        "proxy-authorization",
        "host",
        "x-api-key",
        "private-token",
    }
)
_HTTP_URL_SECRET_QUERY_RE = re.compile(
    r"(?i)(?:[?&])(token|access_token|api_key|apikey|password|secret|private_token|bearer)=([^&{}\s]+)"
)


class WorkflowGraph:
    """The validator and execution planner share the same forward edges and bounded back-edges."""

    def __init__(self, dsl: WorkflowDSL) -> None:
        issues: list[WorkflowValidationIssue] = []
        node_by_id: dict[str, WorkflowNodeSpec] = {}
        for node in dsl.nodes:
            if node.id in node_by_id:
                issues.append(WorkflowValidationIssue("duplicate_node_id", "error", f"Duplicate node id '{node.id}'", node.id))
            node_by_id[node.id] = node

        adj: dict[str, list[str]] = {nid: [] for nid in node_by_id}
        indegree: dict[str, int] = {nid: 0 for nid in node_by_id}
        incoming: dict[str, list[WorkflowEdgeSpec]] = {nid: [] for nid in node_by_id}
        edge_pairs: set[tuple[str, str, str | None, str]] = set()
        loop_edges: list[WorkflowEdgeSpec] = []
        for edge in dsl.edges:
            if edge.source not in node_by_id:
                issues.append(WorkflowValidationIssue("missing_edge_source", "error", f"Edge source '{edge.source}' not found"))
                continue
            if edge.target not in node_by_id:
                issues.append(WorkflowValidationIssue("missing_edge_target", "error", f"Edge target '{edge.target}' not found"))
                continue
            if edge.source == edge.target:
                issues.append(WorkflowValidationIssue("self_loop", "error", f"Self-loop on node '{edge.source}'", edge.source))
                continue
            source = node_by_id[edge.source]
            if source.type == "condition" and source.cases and edge.condition_label is not None:
                label = edge.condition_label.strip().lower()
                if label != "else" and all(case.id.lower() != label for case in source.cases):
                    issues.append(WorkflowValidationIssue(
                        "unknown_condition_branch", "error", f"Unknown condition branch '{label}'", source.id,
                    ))
            key = (edge.source, edge.target, edge.condition_label, edge.edge_kind)
            if key in edge_pairs:
                issues.append(WorkflowValidationIssue("duplicate_edge", "warning", f"Duplicate edge {edge.source}->{edge.target}"))
                continue
            edge_pairs.add(key)
            if edge.edge_kind == "loop_back":
                loop_edges.append(edge)
                continue
            adj[edge.source].append(edge.target)
            indegree[edge.target] += 1
            incoming[edge.target].append(edge)

        # Topological sort (Kahn) on normal edges to enforce an acyclic forward backbone.
        queue: deque[str] = deque(sorted(nid for nid, deg in indegree.items() if deg == 0))
        topo: list[str] = []
        while queue:
            cur = queue.popleft()
            topo.append(cur)
            for nxt in adj[cur]:
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    queue.append(nxt)
        self.nodes, self.incoming, self.outgoing = node_by_id, incoming, adj
        self.order, self.loops, self.issues = topo, loop_edges, issues
        inputs = [n.id for n in dsl.nodes if n.type == "input"]
        self.disconnected = node_by_id.keys() - self.reachable(inputs) if inputs else set()

    def reachable(self, sources: Sequence[str]) -> set[str]:
        seen = set()
        stack = list(sources)
        while stack:
            key = stack.pop()
            if key not in seen:
                seen.add(key)
                stack.extend(self.outgoing[key])
        return seen


def validate_workflow_dsl(
    raw: WorkflowDSL | Mapping[str, Any],
    *,
    authorized_knowledge_spaces: set[str] | None = None,
    authorized_connectors: set[str] | None = None,
    authorized_skills: set[str] | None = None,
) -> tuple[WorkflowDSL | None, WorkflowValidationReport]:
    issues: list[WorkflowValidationIssue] = []
    if isinstance(raw, WorkflowDSL):
        dsl = raw
    else:
        try:
            dsl = WorkflowDSL.model_validate(raw)
        except Exception as exc:  # noqa: BLE001
            issues.append(WorkflowValidationIssue("schema_error", "error", str(exc)))
            return None, WorkflowValidationReport(valid=False, issues=tuple(issues))

    graph = WorkflowGraph(dsl)
    issues.extend(graph.issues)
    node_by_id, topo = graph.nodes, graph.order
    if len(topo) != len(node_by_id):
        issues.append(
            WorkflowValidationIssue(
                "graph_cycle",
                "error",
                "Normal edges contain a cycle; mark intentional back-edges as edge_kind='loop_back' with max_iterations",
            )
        )

    # Ancestor map along forward DAG edges for template scope & loop_back validation.
    ancestors: dict[str, set[str]] = {nid: set() for nid in node_by_id}
    for nid in topo:
        anc: set[str] = set()
        for edge in graph.incoming[nid]:
            anc.add(edge.source)
            anc.update(ancestors[edge.source])
        ancestors[nid] = anc

    # Validate explicit bounded loop_back edges: target must be a forward ancestor of source.
    for edge in graph.loops:
        if len(topo) == len(node_by_id) and edge.target not in ancestors[edge.source]:
            issues.append(
                WorkflowValidationIssue(
                    "invalid_loop_back",
                    "error",
                    f"Loop-back edge {edge.source}->{edge.target} must target an upstream ancestor node",
                    edge.source,
                )
            )
        if edge.loop_condition and edge.loop_condition.strip():
            try:
                validate_safe_condition(edge.loop_condition)
            except UnsafeExpressionError as exc:
                issues.append(
                    WorkflowValidationIssue(
                        "unsafe_loop_condition",
                        "error",
                        f"Loop-back condition on {edge.source}->{edge.target}: {exc}",
                        edge.source,
                    )
                )

    if graph.disconnected:
        for node in dsl.nodes:
            if node.id in graph.disconnected:
                issues.append(
                    WorkflowValidationIssue(
                        "disconnected_node",
                        "error",
                        f"Node '{node.id}' is not connected to the input entry flow; connect an upstream edge before running",
                        node.id,
                    )
                )

    # Per-node semantic, expression, template, code, budget, and capability checks.
    for node in dsl.nodes:
        if node.type == "llm" and not node.instruction.strip():
            issues.append(WorkflowValidationIssue("missing_instruction", "error", "LLM node requires non-empty instruction", node.id))
        if node.type == "code":
            if not node.code.strip():
                issues.append(WorkflowValidationIssue("missing_code", "error", "Code node requires non-empty Python code", node.id))
            else:
                try:
                    validate_safe_python_code(node.code)
                except UnsafeCodeError as exc:
                    issues.append(WorkflowValidationIssue("unsafe_code", "error", str(exc), node.id))
        if node.type == "knowledge" and not (node.query.strip() or node.instruction.strip()):
            issues.append(WorkflowValidationIssue("missing_query", "error", "Knowledge node requires query or instruction", node.id))
        if node.type == "file_parse" and not (node.file_source.strip() or node.file_ids):
            issues.append(
                WorkflowValidationIssue(
                    "missing_file_source",
                    "error",
                    "File parse node requires file_source variable or pinned file_ids",
                    node.id,
                )
            )
        if node.type == "tool" and not node.tool_name:
            issues.append(WorkflowValidationIssue("missing_tool_name", "error", "Tool node requires tool_name", node.id))
        if node.type == "http_request":
            issues.append(
                WorkflowValidationIssue(
                    "disabled_node_type",
                    "error",
                    "数据接口请求与网页采集节点当前已禁用，无法发布或运行，请先移除该节点",
                    node.id,
                )
            )
        if node.type == "output":
            if node.output_contract is not None and node.output_contract.format == "xml":
                try:
                    validate_xml_tag(node.output_contract.xml_root, fallback="response")
                except ValueError as exc:
                    issues.append(WorkflowValidationIssue("invalid_xml_root", "error", str(exc), node.id))
            for fname in node.output_fields:
                if not re.match(r"^[a-zA-Z_][a-zA-Z0-9_-]{0,63}$", fname):
                    issues.append(
                        WorkflowValidationIssue(
                            "invalid_output_field_name",
                            "error",
                            f"输出字段名 '{fname}' 不合法：必须以字母或下划线开头，仅支持字母、数字、下划线和连字符",
                            node.id,
                        )
                    )
        if node.masking_policy is not None and node.masking_policy.enabled:
            for cpat in node.masking_policy.custom_patterns:
                try:
                    validate_custom_regex(cpat.pattern)
                except ValueError as exc:
                    issues.append(
                        WorkflowValidationIssue(
                            "invalid_masking_regex",
                            "error",
                            f"脱敏规则「{cpat.name}」：{exc}",
                            node.id,
                        )
                    )
        if node.type == "subworkflow" and not (node.subworkflow_id or "").strip():
            issues.append(
                WorkflowValidationIssue(
                    "missing_subworkflow",
                    "error",
                    "Subworkflow node requires a target subworkflow_id",
                    node.id,
                )
            )
        if node.type == "timer" and node.timer_mode == "until" and not (node.timer_until or "").strip():
            issues.append(
                WorkflowValidationIssue(
                    "missing_timer_until",
                    "error",
                    "定时等待节点在指定时刻模式下必须填写目标时间（ISO-8601 或模板变量）",
                    node.id,
                )
            )
        if node.type == "for_each":
            if not (node.items_source or "").strip():
                issues.append(
                    WorkflowValidationIssue(
                        "missing_items_source",
                        "error",
                        "批量拆项节点需要配置列表来源（如 {{inputs.ips}}）",
                        node.id,
                    )
                )
            if node.for_each_mode == "code" and not (node.code or "").strip():
                issues.append(
                    WorkflowValidationIssue(
                        "missing_code",
                        "error",
                        "批量拆项节点（代码模式）需要提供 Python main() 处理逻辑",
                        node.id,
                    )
                )
            elif node.for_each_mode == "code" and (node.code or "").strip():
                try:
                    validate_safe_python_code(node.code)
                except UnsafeCodeError as exc:
                    issues.append(WorkflowValidationIssue("unsafe_code", "error", str(exc), node.id))
            elif node.for_each_mode == "subworkflow" and not (node.subworkflow_id or "").strip():
                issues.append(
                    WorkflowValidationIssue(
                        "missing_subworkflow",
                        "error",
                        "批量拆项节点（子流程模式）需要选择目标子工作流",
                        node.id,
                    )
                )
        if node.type == "resource_lease":
            if not (node.lease_resource_type or "").strip():
                issues.append(
                    WorkflowValidationIssue(
                        "missing_lease_resource_type",
                        "error",
                        "资源租约节点需要指定资源类型（如 firewall_ip / iam_grant）",
                        node.id,
                    )
                )
            if node.lease_action in {"claim", "query"} and not (node.lease_keys_source or "").strip():
                issues.append(
                    WorkflowValidationIssue(
                        "missing_lease_keys",
                        "error",
                        "资源租约节点需要配置资源键列表来源（如 {{inputs.ips}}）",
                        node.id,
                    )
                )
        if node.type == "human_review":
            for ch in node.notify_channels:
                if ch.channel_type == "connector":
                    if not (ch.connector_id and ch.tool_name):
                        issues.append(
                            WorkflowValidationIssue(
                                "missing_notify_channel",
                                "error",
                                "外部通知连接器渠道需要选择已授权的连接器与工具",
                                node.id,
                            )
                        )
                    elif authorized_connectors is not None and ch.connector_id not in authorized_connectors:
                        issues.append(
                            WorkflowValidationIssue(
                                "unauthorized_connector",
                                "error",
                                f"Notify connector '{ch.connector_id}' is not authorized in this scope",
                                node.id,
                            )
                        )
                elif ch.channel_type == "webhook":
                    url = (ch.webhook_url or "").strip()
                    if not url.startswith(("https://", "http://")):
                        issues.append(
                            WorkflowValidationIssue(
                                "invalid_webhook_url",
                                "error",
                                "Webhook 通知地址必须以 http:// 或 https:// 开头",
                                node.id,
                            )
                        )
        if node.type == "condition":
            if node.cases:
                seen_case_ids: set[str] = set()
                for case in node.cases:
                    if case.id.lower() in seen_case_ids:
                        issues.append(WorkflowValidationIssue("duplicate_condition_case", "error", f"Duplicate condition case '{case.id}'", node.id))
                    seen_case_ids.add(case.id.lower())
                    try:
                        validate_safe_condition(case.expression)
                    except UnsafeExpressionError as exc:
                        issues.append(WorkflowValidationIssue("unsafe_condition", "error", f"Case '{case.label or case.id}': {exc}", node.id))
            else:
                try:
                    validate_safe_condition(node.expression)
                except UnsafeExpressionError as exc:
                    issues.append(WorkflowValidationIssue("unsafe_condition", "error", str(exc), node.id))
        if node.has_side_effect and node.retry_policy.retry_on_side_effect and node.retry_policy.max_attempts > 1:
            issues.append(
                WorkflowValidationIssue(
                    "unsafe_side_effect_retry",
                    "error",
                    "External side-effect node must not blindly retry without idempotency guard",
                    node.id,
                )
            )
        # Validate {{inputs.x}} / {{nodes.y...}} / {{state.z}} references
        upstream_texts_to_scan = [
            node.system_prompt,
            node.instruction,
            node.query,
            node.file_source,
            node.review_prompt,
            *node.review_attachment_sources,
            *(ch.title_template for ch in node.notify_channels),
            *(ch.message_template for ch in node.notify_channels),
            *(r for ch in node.notify_channels for r in ch.recipients),
            *(
                v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
                for ch in node.notify_channels
                for v in ch.tool_args.values()
            ),
            *node.input_mapping.values(),
            *(f.value_template for f in node.output_fields.values() if f.value_template),
            *node.output_file_sources,
            *(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for v in node.tool_args.values()),
            node.http_url,
            *node.http_headers.values(),
            node.timer_until,
            node.items_source,
            node.lease_keys_source,
            node.lease_ttl_template,
            *(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for v in node.http_query_params.values()),
            *(
                [node.http_body if isinstance(node.http_body, str) else json.dumps(node.http_body, ensure_ascii=False)]
                if node.http_body is not None
                else []
            ),
        ]
        state_update_texts = [
            v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for v in node.state_updates.values()
        ]
        for allow_self, txt_list in ((False, upstream_texts_to_scan), (True, state_update_texts)):
            for txt in txt_list:
                for ref in _TEMPLATE_RE.findall(txt or ""):
                    parts = ref.split(".")
                    if parts[0] == "inputs" and len(parts) >= 2 and dsl.inputs and parts[1] not in dsl.inputs:
                        issues.append(
                            WorkflowValidationIssue(
                                "unknown_input_ref",
                                "warning",
                                f"References undeclared input '{parts[1]}'",
                                node.id,
                            )
                        )
                    elif parts[0] == "state" and len(parts) >= 2 and dsl.state_schema and parts[1] not in dsl.state_schema:
                        issues.append(
                            WorkflowValidationIssue(
                                "unknown_state_ref",
                                "warning",
                                f"References undeclared state field '{parts[1]}'",
                                node.id,
                            )
                        )
                    elif parts[0] == "nodes" and len(parts) >= 2:
                        ref_nid = parts[1]
                        if ref_nid not in node_by_id:
                            issues.append(
                                WorkflowValidationIssue("unknown_node_ref", "error", f"References unknown node '{ref_nid}'", node.id)
                            )
                        elif len(topo) == len(node_by_id) and ref_nid not in ancestors[node.id] and not (allow_self and ref_nid == node.id):
                            issues.append(
                                WorkflowValidationIssue(
                                    "non_ancestor_ref",
                                    "error",
                                    f"Node '{node.id}' references '{ref_nid}' which is not an upstream dependency",
                                    node.id,
                                )
                            )
        # Live capability authorization checks when provided.
        if authorized_knowledge_spaces is not None:
            for sp in node.knowledge_space_ids:
                if sp not in authorized_knowledge_spaces:
                    issues.append(
                        WorkflowValidationIssue(
                            "unauthorized_knowledge_space",
                            "error",
                            f"Knowledge space '{sp}' is not authorized in this scope",
                            node.id,
                        )
                    )
        if authorized_connectors is not None and node.connector_id and node.connector_id not in authorized_connectors:
            issues.append(
                WorkflowValidationIssue(
                    "unauthorized_connector",
                    "error",
                    f"Connector '{node.connector_id}' is not authorized in this scope",
                    node.id,
                )
            )
        if authorized_skills is not None:
            for sref in node.skill_refs:
                sid = str(sref.get("skill_id") or "")
                if sid and sid not in authorized_skills:
                    issues.append(
                        WorkflowValidationIssue(
                            "unauthorized_skill",
                            "error",
                            f"Skill '{sid}' is not authorized in this scope",
                            node.id,
                        )
                    )

    if dsl.input_contract.format == "xml":
        try:
            validate_xml_tag(dsl.input_contract.xml_root, fallback="request")
        except ValueError as exc:
            issues.append(WorkflowValidationIssue("invalid_input_xml_root", "error", str(exc)))

    if dsl.default_trigger == "schedule" and dsl.schedule_cron and not _CRON_FIVE_FIELD_RE.match(dsl.schedule_cron):
        issues.append(WorkflowValidationIssue("invalid_cron", "error", f"Invalid 5-field cron expression: {dsl.schedule_cron!r}"))

    if len(dsl.nodes) > dsl.budget.max_steps:
        issues.append(
            WorkflowValidationIssue(
                "budget_exceeded",
                "error",
                f"Workflow has {len(dsl.nodes)} nodes, exceeding budget.max_steps ({dsl.budget.max_steps})",
            )
        )

    valid = not any(i.severity == "error" for i in issues)
    return dsl, WorkflowValidationReport(valid=valid, issues=tuple(issues), topological_order=tuple(topo))


def apply_workflow_patch(dsl: WorkflowDSL, operations: Sequence[Mapping[str, Any]]) -> tuple[WorkflowDSL, list[str]]:
    """Apply structured patch ops to a WorkflowDSL draft without regenerating the entire graph."""
    data = dsl.model_dump(mode="json")
    nodes: list[dict[str, Any]] = list(data["nodes"])
    edges: list[dict[str, Any]] = list(data["edges"])
    changes: list[str] = []

    for op in operations:
        kind = str(op.get("op") or "").strip().lower()
        if kind == "add_node":
            node_spec = dict(op.get("node") or {})
            if str(node_spec.get("type") or "").strip() == "http_request":
                raise ValueError("数据接口请求与网页采集节点当前已禁用，不可新增")
            nid = str(node_spec.get("id") or "")
            if any(n["id"] == nid for n in nodes):
                raise ValueError(f"Node '{nid}' already exists")
            nodes.append(node_spec)
            changes.append(f"新增节点 {node_spec.get('title') or nid}")
        elif kind == "update_node":
            nid = str(op.get("node_id") or op.get("id") or "")
            patch = dict(op.get("patch") or {})
            if str(patch.get("type") or "").strip() == "http_request":
                raise ValueError("数据接口请求与网页采集节点当前已禁用")
            matched = next((n for n in nodes if n["id"] == nid), None)
            if matched is None:
                raise ValueError(f"Node '{nid}' not found")
            patch.pop("id", None)
            matched.update(patch)
            changes.append(f"更新节点 {matched.get('title') or nid}")
        elif kind == "remove_node":
            nid = str(op.get("node_id") or op.get("id") or "")
            before = len(nodes)
            nodes = [n for n in nodes if n["id"] != nid]
            if len(nodes) == before:
                raise ValueError(f"Node '{nid}' not found")
            edges = [e for e in edges if e["source"] != nid and e["target"] != nid]
            changes.append(f"移除节点 {nid}")
        elif kind == "add_edge":
            edge_spec = dict(
                op.get("edge")
                or {
                    k: op[k]
                    for k in ("source", "target", "condition_label", "id", "edge_kind", "max_iterations", "stagnation_key", "loop_condition")
                    if k in op
                }
            )
            edges.append(edge_spec)
            changes.append(f"连接 {edge_spec.get('source')} → {edge_spec.get('target')}")
        elif kind == "remove_edge":
            src = str(op.get("source") or "")
            tgt = str(op.get("target") or "")
            edges = [e for e in edges if not (e["source"] == src and e["target"] == tgt)]
            changes.append(f"断开 {src} → {tgt}")
        elif kind == "set_metadata":
            for fld in ("name", "description"):
                if fld in op and op[fld] is not None:
                    data[fld] = str(op[fld])
            changes.append("更新工作流基本信息")
        elif kind == "set_schedule":
            data["default_trigger"] = "schedule" if op.get("cron") else "manual"
            data["schedule_cron"] = op.get("cron")
            if op.get("timezone"):
                data["schedule_timezone"] = str(op["timezone"])
            changes.append(f"更新触发规则（{op.get('cron') or '手动'}）")
        elif kind == "set_inputs":
            data["inputs"] = dict(op.get("inputs") or {})
            if "input_contract" in op and op["input_contract"] is not None:
                data["input_contract"] = dict(op["input_contract"])
            changes.append("更新工作流输入参数")
        elif kind == "set_input_contract":
            data["input_contract"] = dict(op.get("input_contract") or {})
            changes.append("更新工作流输入报文协议")
        elif kind == "set_state_schema":
            data["state_schema"] = dict(op.get("state_schema") or {})
            changes.append("更新工作流共享状态定义")
        elif kind == "set_budget":
            data["budget"] = {**data.get("budget", {}), **dict(op.get("budget") or {})}
            changes.append("更新资源预算")
        else:
            raise ValueError(f"Unsupported patch operation: {kind!r}")

    data["nodes"] = nodes
    data["edges"] = edges
    return WorkflowDSL.model_validate(data), changes


# ---------------------------------------------------------------------------
# Domain Records & Repository Port
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WorkflowRecord:
    workflow_id: str
    tenant_id: str
    workspace_id: str
    project_id: str | None
    owner_principal_id: str
    visibility: WorkflowVisibility
    name: str
    description: str
    draft_dsl: dict[str, Any]
    latest_version_num: int
    published_version_id: str | None
    source_conversation_id: str | None
    source_branch_id: str | None
    archived: bool
    created_at: datetime
    updated_at: datetime
    environment_configs: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WorkflowVersionRecord:
    version_id: str
    tenant_id: str
    workflow_id: str
    version_num: int
    dsl: dict[str, Any]
    dsl_hash: str
    created_by: str
    created_at: datetime
    name: str = ""


@dataclass(frozen=True)
class WorkflowRunRecord:
    workflow_run_id: str
    tenant_id: str
    workflow_id: str
    version_id: str | None
    workspace_id: str
    principal_id: str
    trigger_type: WorkflowTriggerType
    schedule_id: str | None
    status: WorkflowRunStatus
    inputs: dict[str, Any]
    outputs: dict[str, Any]
    dsl_snapshot: dict[str, Any]
    error_message: str | None
    fencing_token: int
    temporal_workflow_id: str | None
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    environment: WorkflowEnvironment = "legacy"
    deployment_id: str | None = None
    application_id: str | None = None
    api_key_id: str | None = None
    business_key: str | None = None
    revision: int = 1
    caller_principal_type: Literal["user", "application", "schedule", "system"] = "user"


@dataclass(frozen=True)
class NodeRunRecord:
    node_run_id: str
    tenant_id: str
    workflow_run_id: str
    node_id: str
    node_type: str
    attempt: int
    status: WorkflowRunStatus
    inputs: dict[str, Any]
    output_text: str
    output_data: dict[str, Any]
    artifact_ids: list[str]
    agent_run_id: str | None
    runtime_thread_id: str | None
    pending_interaction: dict[str, Any] | None
    error_message: str | None
    side_effect_committed: bool
    started_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class WorkflowApprovalTaskRecord:
    task_id: str
    tenant_id: str
    workflow_id: str
    workflow_run_id: str
    environment: WorkflowEnvironment
    deployment_id: str | None
    application_id: str | None
    node_id: str
    activation_seq: int
    run_revision: int
    revision: int
    status: Literal["pending", "approved", "rejected", "skipped", "cancelled", "expired"]
    title: str
    prompt: str
    allowed_actions: list[str]
    candidate_principal_ids: list[str]
    candidate_roles: list[str]
    review_fields: list[dict[str, Any]]
    decision: str | None = None
    decided_by_actor_type: str | None = None
    decided_by_principal_id: str | None = None
    decided_by_label: str | None = None
    decided_by_api_key_id: str | None = None
    comment: str | None = None
    values: dict[str, Any] = field(default_factory=dict)
    attachment_file_ids: list[str] = field(default_factory=list)
    idempotency_key: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    decided_at: datetime | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


@dataclass
class WorkflowProgress:
    """One consistent view of an execution. Replace immutable records instead of mutating their payloads."""

    run: WorkflowRunRecord
    nodes: dict[str, NodeRunRecord]
    pending_events: list[dict[str, Any]] = field(default_factory=list)
    pending_dispatch: dict[str, Any] | None = None
    pending_approval_tasks: list[WorkflowApprovalTaskRecord] = field(default_factory=list)
    approval_task_updates: list[dict[str, Any]] = field(default_factory=list)
    cancel_pending_tasks: bool = False

    def update(self, **fields: Any) -> None:
        if "revision" not in fields:
            fields["revision"] = int(self.run.revision or 1) + 1
        self.run = replace(self.run, updated_at=datetime.now(UTC), **fields)

    def change_node(self, node_id: str, **fields: Any) -> NodeRunRecord:
        node = replace(self.nodes[node_id], updated_at=datetime.now(UTC), **fields)
        self.nodes[node_id] = node
        return node

    def emit_event(
        self,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        dedup_key: str | None = None,
    ) -> None:
        self.pending_events.append(
            {
                "event_type": event_type,
                "payload": dict(payload or {}),
                "dedup_key": dedup_key,
            }
        )

    def queue_dispatch(self, *, reason: str = "resume", principal_id: str | None = None) -> None:
        self.pending_dispatch = {
            "reason": reason,
            "principal_id": principal_id or self.run.principal_id,
        }

    def cancel(self, now: datetime, reason: str | None = None) -> None:
        for key, node in self.nodes.items():
            if node.status not in TERMINAL_WORKFLOW_STATUSES:
                self.change_node(key, status=WorkflowRunStatus.CANCELLED, pending_interaction=None, completed_at=now)
        self.cancel_pending_tasks = True
        self.update(status=WorkflowRunStatus.CANCELLED, completed_at=now, error_message=reason)
        self.emit_event(
            "run.cancelled",
            {"status": WorkflowRunStatus.CANCELLED.value, "reason": (reason or "")[:300]},
            dedup_key=f"run.cancelled:{self.run.workflow_run_id}",
        )

    def expired(self, token: int | None) -> bool:
        return token is not None and self.run.fencing_token != token


@dataclass(frozen=True)
class WorkflowScheduleRecord:
    schedule_id: str
    tenant_id: str
    workflow_id: str
    version_id: str
    workspace_id: str
    owner_principal_id: str
    execution_principal_id: str
    name: str
    schedule_type: WorkflowScheduleType
    cron_expr: str | None
    run_at: datetime | None
    timezone: str
    inputs: dict[str, Any]
    budget_override: dict[str, Any]
    status: Literal["active", "paused", "cancelled", "revoked"]
    last_run_id: str | None
    last_run_at: datetime | None
    next_run_at: datetime | None
    temporal_schedule_id: str | None
    created_at: datetime
    updated_at: datetime
    environment: Literal["test", "prod"] = "prod"
    deployment_id: str | None = None


@dataclass(frozen=True)
class ScheduleOccurrence:
    plan: WorkflowScheduleRecord
    fired_at: datetime
    next_run_at: datetime | None


class StaleScheduleError(RuntimeError):
    """A concurrent worker or user already changed the observed plan."""


@dataclass(frozen=True)
class WorkflowExternalUsage:
    application_id: str | None
    application_name: str | None
    environment: WorkflowEnvironment
    version_id: str | None
    version_num: int | None
    dsl_hash: str | None
    run_count: int
    active_count: int
    waiting_count: int
    latest_run_id: str
    latest_status: WorkflowRunStatus
    latest_at: datetime
    active_run_id: str | None


@dataclass(frozen=True)
class WorkflowActivity:
    workflow_id: str
    active_run_count: int
    waiting_human_count: int
    latest_run_id: str | None
    latest_run_status: str | None
    latest_run_at: datetime | None
    latest_trigger_type: WorkflowTriggerType | None
    schedule_status: str
    cron_expr: str | None
    next_run_at: datetime | None
    schedule_id: str | None = None
    schedule_timezone: str | None = None
    schedule_last_run_at: datetime | None = None
    published_version_num: int | None = None
    publication_state: Literal["draft", "published", "changed"] = "draft"
    external_usage: list[WorkflowExternalUsage] = field(default_factory=list)


@dataclass(frozen=True)
class WorkflowApplicationRecord:
    application_id: str
    tenant_id: str
    workspace_id: str
    project_id: str | None
    workflow_id: str
    name: str
    description: str
    status: Literal["active", "disabled"]
    created_by: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class WorkflowDeploymentRecord:
    deployment_id: str
    tenant_id: str
    workspace_id: str
    project_id: str | None
    workflow_id: str
    version_id: str
    environment: Literal["test", "prod"]
    status: Literal["active", "paused", "retired"]
    connector_config_version: int
    connector_bindings: dict[str, str]
    execution_policy: dict[str, Any]
    created_by: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class WorkflowIdempotencyRecord:
    idempotency_id: str
    tenant_id: str
    workflow_id: str
    deployment_id: str
    application_id: str
    environment: WorkflowEnvironment
    operation: str
    idempotency_key: str
    request_fingerprint: str
    resource_id: str
    response_status: int
    response_payload: dict[str, Any]
    created_at: datetime


@dataclass(frozen=True)
class WorkflowDispatchIntentRecord:
    intent_id: str
    tenant_id: str
    workflow_id: str
    workflow_run_id: str
    principal_id: str
    fencing_token: int
    run_revision: int
    reason: str
    status: Literal["pending", "dispatched", "completed", "cancelled", "failed"]
    attempts: int
    next_attempt_at: datetime
    dispatched_at: datetime | None
    last_error: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class WorkflowDomainEventRecord:
    event_id: str
    stream_key: str
    stream_seq: int
    tenant_id: str
    workflow_id: str
    deployment_id: str
    application_id: str
    environment: WorkflowEnvironment
    version_id: str | None
    workflow_run_id: str
    business_key: str | None
    run_revision: int
    event_type: str
    contract_version: str
    payload: dict[str, Any]
    dedup_key: str | None
    occurred_at: datetime


@dataclass(frozen=True)
class WorkflowEventStreamRecord:
    stream_key: str
    tenant_id: str
    workflow_id: str
    deployment_id: str
    application_id: str
    environment: WorkflowEnvironment
    last_seq: int
    min_available_seq: int
    retention_days: int
    updated_at: datetime


@dataclass(frozen=True)
class WorkflowApiKeyRecord:
    api_key_id: str
    tenant_id: str
    workflow_id: str
    pinned_version_id: str | None
    name: str
    key_prefix: str
    key_hash: str
    scopes: list[str]
    created_by: str
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime
    deployment_id: str | None = None
    application_id: str | None = None
    environment: Literal["test", "prod"] | None = None
    key_kind: Literal["legacy", "deployment"] = "legacy"
    rotated_from_key_id: str | None = None
    allowed_delegated_approvers: list[str] | None = None


class WorkflowRepositoryPort(Protocol):
    def list_activity(self, ctx: TenantContext, workflow_ids: Sequence[str]) -> dict[str, WorkflowActivity]: ...
    def create_workflow(self, ctx: TenantContext, wf: WorkflowRecord) -> WorkflowRecord: ...
    def get_workflow(self, ctx: TenantContext, workflow_id: str) -> WorkflowRecord | None: ...
    def list_workflows(self, ctx: TenantContext, *, workspace_id: str | None = None, include_archived: bool = False) -> list[WorkflowRecord]: ...
    def set_source_conversation(
        self, ctx: TenantContext, workflow_id: str, *, conversation_id: str, branch_id: str,
    ) -> WorkflowRecord: ...
    def update_workflow_draft(self, ctx: TenantContext, workflow_id: str, *, name: str, description: str, draft_dsl: dict[str, Any], expected_updated_at: datetime | None = None) -> WorkflowRecord: ...
    def set_workflow_archived(self, ctx: TenantContext, workflow_id: str, *, archived: bool) -> WorkflowRecord: ...

    def delete_workflow(self, ctx: TenantContext, workflow_id: str, *, expected_updated_at: datetime) -> None: ...
    def publish_version(self, ctx: TenantContext, workflow_id: str, version: WorkflowVersionRecord) -> WorkflowVersionRecord: ...
    def update_version_name(self, ctx: TenantContext, version_id: str, *, name: str) -> WorkflowVersionRecord: ...
    def get_version(self, ctx: TenantContext, version_id: str) -> WorkflowVersionRecord | None: ...
    def get_version_by_num(self, ctx: TenantContext, workflow_id: str, version_num: int) -> WorkflowVersionRecord | None: ...
    def list_versions(self, ctx: TenantContext, workflow_id: str) -> list[WorkflowVersionRecord]: ...
    def create_api_key(self, ctx: TenantContext, key: WorkflowApiKeyRecord) -> WorkflowApiKeyRecord: ...
    def list_api_keys(self, ctx: TenantContext, workflow_id: str) -> list[WorkflowApiKeyRecord]: ...
    def revoke_api_key(self, ctx: TenantContext, workflow_id: str, api_key_id: str) -> WorkflowApiKeyRecord: ...
    def lookup_api_key_by_hash(self, key_hash: str) -> WorkflowApiKeyRecord | None: ...
    def touch_api_key_used(self, api_key_id: str, used_at: datetime) -> None: ...
    def create_run(
        self, ctx: TenantContext, run: WorkflowRunRecord, *, occurrence: ScheduleOccurrence | None = None
    ) -> WorkflowRunRecord:
        """Atomically advance this occurrence, persist the snapshot and seed all PENDING nodes."""
        ...
    def get_run(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowRunRecord | None: ...
    def list_runs(self, ctx: TenantContext, workflow_id: str, *, limit: int = 30) -> list[WorkflowRunRecord]: ...
    def execution_scope(self, ctx: TenantContext, workflow_run_id: str) -> tuple[WorkflowRecord, bool]: ...
    def progress(self, ctx: TenantContext, workflow_run_id: str) -> WorkflowProgress: ...
    def edit_run(
        self, ctx: TenantContext, workflow_run_id: str, *, node_id: str | None = None,
    ) -> AbstractContextManager[WorkflowProgress]:
        """Serialize short mutations. Commit changed records together on normal exit, roll back on error."""
        ...
    def create_schedule(self, ctx: TenantContext, sched: WorkflowScheduleRecord) -> WorkflowScheduleRecord: ...
    def get_schedule(self, ctx: TenantContext, schedule_id: str) -> WorkflowScheduleRecord | None: ...
    def list_schedules(self, ctx: TenantContext, *, workflow_id: str | None = None) -> list[WorkflowScheduleRecord]: ...
    def update_schedule(self, ctx: TenantContext, schedule_id: str, **fields: Any) -> WorkflowScheduleRecord: ...
    def deactivate_due_schedule(self, plan: WorkflowScheduleRecord, *, reason: str) -> None: ...
    def list_due_schedules(self, now: datetime, *, limit: int = 10) -> list[WorkflowScheduleRecord]: ...
