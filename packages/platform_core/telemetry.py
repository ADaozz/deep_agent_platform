"""Backend-only OpenTelemetry & structlog correlation with automatic secret redaction.

Strictly isolated from end-user conversation surfaces; never emits internal span IDs
or raw credentials into PresentationEvents.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import structlog

try:  # Optional OpenTelemetry API integration; degrades gracefully when unconfigured.
    from opentelemetry import trace as _otel_trace  # type: ignore[import-not-found]
except Exception:  # noqa: BLE001
    _otel_trace = None

_SENSITIVE_KEY_RE = re.compile(r"(token|secret|password|api_?key|authorization|credential|cookie)", re.IGNORECASE)
_SENSITIVE_VAL_RE = re.compile(
    r"(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{16,}|Bearer\s+[A-Za-z0-9._-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)",
    re.IGNORECASE,
)


def redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return _SENSITIVE_VAL_RE.sub("[REDACTED]", value)
    if isinstance(value, Mapping):
        return redact_sensitive_mapping(value)
    if isinstance(value, (list, tuple)):
        return [redact_value(v) for v in value]
    return value


def redact_sensitive_mapping(data: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in data.items():
        key = str(k)
        if _SENSITIVE_KEY_RE.search(key):
            out[key] = "[REDACTED]"
        else:
            out[key] = redact_value(v)
    return out


@contextmanager
def traced_operation(
    name: str,
    *,
    tenant_id: str | None = None,
    principal_id: str | None = None,
    run_id: str | None = None,
    workflow_run_id: str | None = None,
    node_run_id: str | None = None,
    conversation_id: str | None = None,
    branch_id: str | None = None,
    group_id: str | None = None,
    attributes: Mapping[str, Any] | None = None,
) -> Iterator[dict[str, str]]:
    """Bind structured correlation IDs to structlog contextvars and an OpenTelemetry span."""
    corr: dict[str, str] = {"trace_op": name, "span_id": uuid.uuid4().hex[:16]}
    for key, val in (
        ("tenant_id", tenant_id),
        ("principal_id", principal_id),
        ("run_id", run_id),
        ("workflow_run_id", workflow_run_id),
        ("node_run_id", node_run_id),
        ("conversation_id", conversation_id),
        ("branch_id", branch_id),
        ("group_id", group_id),
    ):
        if val:
            corr[key] = str(val)

    safe_attrs = redact_sensitive_mapping(attributes or {})
    structlog.contextvars.bind_contextvars(**corr)
    try:
        if _otel_trace is not None:
            tracer = _otel_trace.get_tracer("deep_agent_platform")
            with tracer.start_as_current_span(name) as span:
                for k, v in corr.items():
                    span.set_attribute(f"dap.{k}", v)
                for k, v in safe_attrs.items():
                    if isinstance(v, (str, int, float, bool)):
                        span.set_attribute(f"dap.attr.{k}", v)
                yield corr
        else:
            yield corr
    finally:
        structlog.contextvars.unbind_contextvars(*corr.keys())
