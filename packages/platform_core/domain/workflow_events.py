"""Domain primitives for workflow idempotency, safe snapshots, side-effect IDs, and HMAC event cursors."""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
from collections.abc import Mapping, Sequence
from typing import Any

from packages.platform_core.domain.conversations import RunConflictError


class IdempotencyConflictError(RunConflictError):
    """Same idempotency key was reused with a different request fingerprint."""


class InvalidEventCursorError(ValueError):
    """Cursor is malformed, tampered, or bound to a different authorization scope."""


class EventCursorExpiredError(RuntimeError):
    """Cursor points before the stream's retention floor and requires reconciliation."""

    def __init__(
        self,
        message: str,
        *,
        stream_key: str,
        requested_seq: int,
        min_available_seq: int,
        retention_days: int = 30,
    ) -> None:
        super().__init__(message)
        self.stream_key = stream_key
        self.requested_seq = requested_seq
        self.min_available_seq = min_available_seq
        self.retention_days = retention_days


def stream_key_for(
    *,
    tenant_id: str,
    workflow_id: str,
    deployment_id: str | None,
    application_id: str | None,
    environment: str,
) -> str:
    """Stable event stream identifier scoped strictly to tenant + workflow + deployment + app + environment.

    Deliberately excludes api_key_id so key rotation preserves continuous cursor consumption.
    """
    dep = (deployment_id or "").strip()
    app = (application_id or "").strip()
    env = (environment or "legacy").strip().lower()
    raw = f"{tenant_id}|{workflow_id}|{dep}|{app}|{env}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]
    return f"wfs_{digest}"


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_decode(token: str) -> bytes:
    pad = "=" * ((4 - len(token) % 4) % 4)
    return base64.urlsafe_b64decode(token + pad)


def _cursor_scope_hash(
    *,
    tenant_id: str,
    workflow_id: str,
    deployment_id: str | None,
    application_id: str | None,
    environment: str,
    filter_hash: str = "",
) -> str:
    canonical = json.dumps(
        {
            "t": tenant_id,
            "w": workflow_id,
            "d": deployment_id or "",
            "a": application_id or "",
            "e": environment,
            "f": filter_hash or "",
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def encode_event_cursor(
    *,
    secret: str,
    tenant_id: str,
    workflow_id: str,
    deployment_id: str | None,
    application_id: str | None,
    environment: str,
    seq: int,
    filter_hash: str = "",
) -> str:
    """Mint an opaque, tamper-evident, scope-bound cursor token."""
    payload = {
        "v": 1,
        "s": max(0, int(seq)),
        "h": _cursor_scope_hash(
            tenant_id=tenant_id,
            workflow_id=workflow_id,
            deployment_id=deployment_id,
            application_id=application_id,
            environment=environment,
            filter_hash=filter_hash,
        ),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).digest()
    return f"{_b64url_encode(raw)}.{_b64url_encode(sig)}"


def decode_event_cursor(
    cursor: str,
    *,
    secret: str,
    tenant_id: str,
    workflow_id: str,
    deployment_id: str | None,
    application_id: str | None,
    environment: str,
    filter_hash: str = "",
) -> int:
    """Verify HMAC signature and exact authorization scope binding of an event cursor."""
    token = (cursor or "").strip()
    if "." not in token:
        raise InvalidEventCursorError("Invalid event cursor format")
    body_b64, sig_b64 = token.split(".", 1)
    try:
        raw = _b64url_decode(body_b64)
        supplied_sig = _b64url_decode(sig_b64)
    except Exception as exc:
        raise InvalidEventCursorError("Malformed event cursor encoding") from exc
    expected_sig = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).digest()
    if not hmac.compare_digest(supplied_sig, expected_sig):
        raise InvalidEventCursorError("Event cursor signature mismatch")
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise InvalidEventCursorError("Corrupted event cursor payload") from exc
    if not isinstance(data, dict) or data.get("v") != 1 or not isinstance(data.get("s"), int) or data["s"] < 0:
        raise InvalidEventCursorError("Unsupported event cursor version")
    expected_scope = _cursor_scope_hash(
        tenant_id=tenant_id,
        workflow_id=workflow_id,
        deployment_id=deployment_id,
        application_id=application_id,
        environment=environment,
        filter_hash=filter_hash,
    )
    if not hmac.compare_digest(str(data.get("h") or ""), expected_scope):
        raise InvalidEventCursorError("Event cursor does not match caller authorization scope or filters")
    return int(data["s"])


def compute_request_fingerprint(
    *,
    inputs: Mapping[str, Any],
    business_key: str | None = None,
    file_digests: Sequence[Mapping[str, Any]] = (),
    extra: Mapping[str, Any] | None = None,
) -> str:
    """Deterministic SHA-256 fingerprint over normalized inputs, business key, and uploaded file digests."""
    normalized_files = sorted(
        (
            (
                {
                    "field": str(item.get("field") or ""),
                    "filename": str(item.get("filename") or ""),
                    "sha256": str(item.get("sha256") or ""),
                    "size": int(item.get("size") or 0),
                }
                if isinstance(item, Mapping)
                else {"field": "", "filename": "", "sha256": str(item), "size": 0}
            )
            for item in file_digests
        ),
        key=lambda x: (x["field"], x["filename"], x["sha256"]),
    )
    doc: dict[str, Any] = {
        "business_key": (business_key or "").strip() or None,
        "inputs": dict(inputs or {}),
        "files": normalized_files,
    }
    if extra:
        doc["extra"] = dict(extra)
    canonical = json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def side_effect_id_for(
    *,
    tenant_id: str,
    environment: str,
    workflow_run_id: str,
    node_id: str,
    attempt: int,
    operation_key: str,
) -> str:
    raw = f"{tenant_id}|{environment}|{workflow_run_id}|{node_id}|{attempt}|{operation_key}"
    return f"wfse_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:28]}"


_REDACTED_METADATA_KEYS = {
    "execution_auth",
    "api_key",
    "api_key_hash",
    "secret",
    "secrets",
    "credentials",
    "credential_id",
    "connector_secrets",
    "auth_headers",
    "headers",
    "authorization",
}


def sanitize_dsl_snapshot(snapshot: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Return a deep-copied read-only DSL view stripped of execution_auth, credentials, and internal secrets."""
    if not isinstance(snapshot, Mapping) or not snapshot:
        return None
    cleaned = copy.deepcopy(dict(snapshot))
    meta = cleaned.get("metadata")
    if isinstance(meta, dict):
        for key in list(meta.keys()):
            if key.lower() in _REDACTED_METADATA_KEYS:
                meta.pop(key, None)
    nodes = cleaned.get("nodes")
    if isinstance(nodes, list):
        for node in nodes:
            if not isinstance(node, dict):
                continue
            for secret_key in ("http_headers", "auth_headers", "credentials", "api_key", "secret", "bearer_token"):
                node.pop(secret_key, None)
            http_cfg = node.get("http_config")
            if isinstance(http_cfg, dict):
                http_cfg.pop("headers", None)
                http_cfg.pop("auth", None)
            tool_args = node.get("tool_args")
            if isinstance(tool_args, dict):
                for tk in list(tool_args.keys()):
                    if any(s in tk.lower() for s in ("secret", "token", "password", "api_key", "authorization")):
                        tool_args[tk] = "***"
    return cleaned
