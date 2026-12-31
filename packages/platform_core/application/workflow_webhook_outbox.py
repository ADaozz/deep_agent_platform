"""Transactional Webhook Outbox delivery with HMAC-SHA256 signing, host allowlist (incl. intranet OA),
exponential backoff (1m / 5m / 30m / 2h), Dead-Letter Queue (DEAD), and manual replay."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import socket
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.identity import ResourceNotFoundError
from packages.platform_core.domain.tenancy import TenantContext

logger = logging.getLogger(__name__)

RETRY_BACKOFF_SECONDS = (60, 300, 1800, 7200)  # 1m, 5m, 30m, 2h -> then DEAD


def sign_webhook_body(timestamp_ms: str, raw_body: bytes, secret: str) -> str:
    """Standard HMAC-SHA256(timestamp + '\\n' + raw_body, secret) hex signature."""
    msg = f"{timestamp_ms}\n".encode("utf-8") + raw_body
    return hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def validate_outbox_target_url(raw_url: str, *, allow_hosts: Sequence[str] = ()) -> str:
    """Validate target URL: blocks cloud metadata IPs unconditionally; permits intranet hosts ONLY if explicitly allowlisted."""
    url = (raw_url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("回调地址必须为有效的 http:// 或 https:// URL")
    host = parsed.hostname.strip().lower()
    if host in {"metadata.google.internal", "169.254.169.254"}:
        raise ValueError(f"禁止访问云元数据地址: {host}")

    normalized_allow = {str(h).strip().lower() for h in allow_hosts if str(h).strip()}
    explicitly_allowed = host in normalized_allow or any(
        h.startswith("*.") and host.endswith(h[1:]) for h in normalized_allow
    )
    if explicitly_allowed:
        return url

    if host in {"localhost", "localhost.localdomain"}:
        raise ValueError(f"未在应用白名单内禁止访问本机地址: {host}")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"无法解析回调主机名 {host}: {exc}") from exc
    for _fam, _type, _proto, _canon, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise ValueError(f"内网地址 ({ip}) 必须先登记至应用 outbound_allow_hosts 白名单")
    return url


class WebhookOutboxService:
    def __init__(
        self,
        db: PostgresDatabase,
        *,
        http_sender: Callable[[str, bytes, dict[str, str]], tuple[int, str]] | None = None,
    ) -> None:
        self._db = db
        self._http_sender = http_sender

    def configure_application_webhook(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str,
        application_id: str,
        callback_url: str | None,
        callback_secret: str | None = None,
        callback_enabled: bool = True,
        outbound_allow_hosts: Sequence[str] = (),
    ) -> dict[str, Any]:
        clean_hosts = sorted({str(h).strip().lower() for h in outbound_allow_hosts if str(h).strip()})[:50]
        if callback_url:
            validate_outbox_target_url(callback_url, allow_hosts=clean_hosts)
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    UPDATE workflow.applications
                    SET callback_url = :url,
                        callback_secret = COALESCE(:secret, callback_secret),
                        callback_enabled = :enabled,
                        outbound_allow_hosts = CAST(:hosts AS jsonb),
                        updated_at = now()
                    WHERE workflow_id = :wid AND application_id = :aid
                    RETURNING application_id, workflow_id, name, callback_url, callback_enabled, outbound_allow_hosts,
                              (callback_secret IS NOT NULL AND callback_secret <> '') AS has_secret
                    """
                ),
                {
                    "url": (callback_url or "").strip() or None,
                    "secret": callback_secret.strip() if callback_secret and callback_secret.strip() else None,
                    "enabled": bool(callback_enabled and (callback_url or "").strip()),
                    "hosts": json.dumps(clean_hosts, ensure_ascii=False),
                    "wid": workflow_id,
                    "aid": application_id,
                },
            ).mappings().first()
            if row is None:
                raise ResourceNotFoundError(f"Workflow application '{application_id}' not found")
        return dict(row)

    def enqueue_event(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str,
        workflow_run_id: str | None,
        application_id: str,
        deployment_id: str | None,
        environment: str,
        event_id: str,
        event_type: str,
        payload: Mapping[str, Any],
    ) -> str | None:
        """Enqueue webhook delivery ONLY when target application has callback_enabled + callback_url."""
        with self._db.tenant_transaction(ctx) as conn:
            app_row = conn.execute(
                text(
                    """
                    SELECT callback_url, callback_enabled
                    FROM workflow.applications
                    WHERE application_id = :aid AND workflow_id = :wid
                    """
                ),
                {"aid": application_id, "wid": workflow_id},
            ).mappings().first()
            if not app_row or not app_row["callback_enabled"] or not app_row["callback_url"]:
                return None
            oid = f"wfo_{uuid.uuid4().hex[:20]}"
            row = conn.execute(
                text(
                    """
                    INSERT INTO workflow.webhook_outbox (
                        outbox_id, tenant_id, workflow_id, workflow_run_id,
                        application_id, deployment_id, environment,
                        event_id, event_type, target_url, payload, status
                    )
                    VALUES (
                        :oid, :tid, :wid, :rid,
                        :aid, :did, :env,
                        :eid, :etype, :url, CAST(:payload AS jsonb), 'pending'
                    )
                    ON CONFLICT (tenant_id, application_id, event_id) DO NOTHING
                    RETURNING outbox_id
                    """
                ),
                {
                    "oid": oid,
                    "tid": ctx.tenant_id,
                    "wid": workflow_id,
                    "rid": workflow_run_id,
                    "aid": application_id,
                    "did": deployment_id,
                    "env": environment,
                    "eid": event_id,
                    "etype": event_type,
                    "url": str(app_row["callback_url"]),
                    "payload": json.dumps(dict(payload), ensure_ascii=False, default=str),
                },
            ).mappings().first()
        return str(row["outbox_id"]) if row else None

    def list_outbox(
        self,
        ctx: TenantContext,
        *,
        workflow_id: str,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses = ["workflow_id = :wid"]
        params: dict[str, Any] = {"wid": workflow_id, "lim": max(1, min(200, int(limit)))}
        if status:
            clauses.append("status = :st")
            params["st"] = status
        rows = self._db.rows(
            ctx,
            f"SELECT * FROM workflow.webhook_outbox WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT :lim",
            **params,
        )
        return [
            {
                "outbox_id": str(r["outbox_id"]),
                "workflow_id": str(r["workflow_id"]),
                "workflow_run_id": r.get("workflow_run_id"),
                "application_id": str(r["application_id"]),
                "environment": str(r["environment"]),
                "event_id": str(r["event_id"]),
                "event_type": str(r["event_type"]),
                "target_url": str(r["target_url"]),
                "status": str(r["status"]),
                "attempts": int(r["attempts"] or 0),
                "max_attempts": int(r["max_attempts"] or 5),
                "last_status_code": r.get("last_status_code"),
                "last_error": r.get("last_error"),
                "next_attempt_at": r["next_attempt_at"].isoformat() if r.get("next_attempt_at") else None,
                "delivered_at": r["delivered_at"].isoformat() if r.get("delivered_at") else None,
                "created_at": r["created_at"].isoformat() if r.get("created_at") else None,
            }
            for r in rows
        ]

    def replay_outbox(self, ctx: TenantContext, *, workflow_id: str, outbox_id: str) -> dict[str, Any]:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    UPDATE workflow.webhook_outbox
                    SET status = 'pending',
                        attempts = 0,
                        next_attempt_at = now(),
                        last_error = NULL,
                        updated_at = now()
                    WHERE workflow_id = :wid AND outbox_id = :oid
                    RETURNING outbox_id, status, attempts, next_attempt_at
                    """
                ),
                {"wid": workflow_id, "oid": outbox_id},
            ).mappings().first()
            if row is None:
                raise ResourceNotFoundError(f"Webhook outbox '{outbox_id}' not found")
        return {
            "outbox_id": str(row["outbox_id"]),
            "status": str(row["status"]),
            "attempts": int(row["attempts"]),
            "next_attempt_at": row["next_attempt_at"].isoformat(),
        }

    def sweep_due_deliveries(self, *, now: datetime | None = None, limit: int = 25) -> int:
        ts = now or datetime.now(UTC)
        with self._db.unscoped_transaction() as conn:
            conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
            due_rows = conn.execute(
                text(
                    """
                    WITH due AS (
                        SELECT outbox_id
                        FROM workflow.webhook_outbox
                        WHERE status IN ('pending', 'retrying') AND next_attempt_at <= :now
                        ORDER BY next_attempt_at ASC
                        FOR UPDATE SKIP LOCKED
                        LIMIT :lim
                    )
                    UPDATE workflow.webhook_outbox o
                    SET next_attempt_at = :now + interval '30 seconds', updated_at = :now
                    FROM due
                    WHERE o.outbox_id = due.outbox_id
                    RETURNING o.*
                    """
                ),
                {"now": ts, "lim": max(1, min(100, int(limit)))},
            ).mappings().all()
            app_meta: dict[str, Mapping[str, Any]] = {}
            app_ids = sorted({str(r["application_id"]) for r in due_rows})
            if app_ids:
                for arow in conn.execute(
                    text(
                        """
                        SELECT application_id, callback_secret, outbound_allow_hosts
                        FROM workflow.applications
                        WHERE application_id = ANY(:aids)
                        """
                    ),
                    {"aids": app_ids},
                ).mappings().all():
                    app_meta[str(arow["application_id"])] = dict(arow)

        processed = 0
        for item in due_rows:
            oid = str(item["outbox_id"])
            app_cfg = app_meta.get(str(item["application_id"]), {})
            secret = str(app_cfg.get("callback_secret") or "")
            allow_hosts = list(app_cfg.get("outbound_allow_hosts") or [])
            raw_body = json.dumps(dict(item["payload"] or {}), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            ts_ms = str(int(ts.timestamp() * 1000))
            headers = {
                "Content-Type": "application/json; charset=utf-8",
                "X-Wf-Event-Id": str(item["event_id"]),
                "X-Wf-Event": str(item["event_type"]),
                "X-Wf-Timestamp": ts_ms,
                "X-Wf-Signature": sign_webhook_body(ts_ms, raw_body, secret) if secret else "",
            }
            status_code: int | None = None
            err_msg: str | None = None
            ok = False
            try:
                target_url = validate_outbox_target_url(str(item["target_url"]), allow_hosts=allow_hosts)
                if self._http_sender is not None:
                    status_code, body_txt = self._http_sender(target_url, raw_body, headers)
                    ok = 200 <= int(status_code) < 300
                    if not ok:
                        err_msg = f"HTTP {status_code}: {body_txt[:240]}"
                else:
                    with httpx.Client(timeout=5.0, trust_env=False, follow_redirects=False) as client:
                        resp = client.post(target_url, content=raw_body, headers=headers)
                        status_code = resp.status_code
                        ok = 200 <= resp.status_code < 300
                        if not ok:
                            err_msg = f"HTTP {resp.status_code}: {resp.text[:240]}"
            except Exception as exc:  # noqa: BLE001
                err_msg = f"{type(exc).__name__}: {str(exc)[:240]}"

            next_attempts = int(item["attempts"] or 0) + 1
            max_attempts = int(item["max_attempts"] or 5)
            with self._db.unscoped_transaction() as conn:
                conn.execute(text("SELECT set_config('app.system_scheduler', 'on', true)"))
                if ok:
                    conn.execute(
                        text(
                            """
                            UPDATE workflow.webhook_outbox
                            SET status = 'delivered', attempts = :att, last_status_code = :code,
                                last_error = NULL, delivered_at = :now, updated_at = :now
                            WHERE outbox_id = :oid
                            """
                        ),
                        {"att": next_attempts, "code": status_code, "now": ts, "oid": oid},
                    )
                else:
                    is_dead = next_attempts >= max_attempts
                    delay_idx = min(next_attempts - 1, len(RETRY_BACKOFF_SECONDS) - 1)
                    next_at = ts + timedelta(seconds=RETRY_BACKOFF_SECONDS[delay_idx])
                    conn.execute(
                        text(
                            """
                            UPDATE workflow.webhook_outbox
                            SET status = :st, attempts = :att, last_status_code = :code,
                                last_error = :err, next_attempt_at = :nat, updated_at = :now
                            WHERE outbox_id = :oid
                            """
                        ),
                        {
                            "st": "dead" if is_dead else "retrying",
                            "att": next_attempts,
                            "code": status_code,
                            "err": (err_msg or "delivery_failed")[:400],
                            "nat": ts if is_dead else next_at,
                            "now": ts,
                            "oid": oid,
                        },
                    )
            processed += 1
        return processed
