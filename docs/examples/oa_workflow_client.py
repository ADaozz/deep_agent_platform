"""Runnable OA Outbound-HTTP Workflow Integration & Incremental Event Consumer Example.

Demonstrates:
1. Reliable async submission (`POST .../invoke?mode=async`) with `Idempotency-Key` & `X-Business-Key`.
2. Safe retry after network timeout (deduplicated to a single workflow run).
3. Outbound-HTTP-only incremental event polling (`GET .../events?cursor=...&limit=100`) with:
   - SQLite local transactional state store (applying business state + `event_id` dedup + cursor in ONE tx)
   - `has_more=true` immediate paging vs 10-30s jittered idle backoff
   - `429 Too Many Requests` honoring `Retry-After`
   - Offline disconnect & replay safety (at-least-once delivery deduplicated by `event_id`)
   - `410 Gone` expired-cursor recovery via `GET .../reconcile` high-water snapshot + `resume_cursor`
4. Optional single-run status lookup (`GET .../runs/{run_id}?view=summary`) & approval history (`GET .../runs/{run_id}/approvals`).

Usage (local / isolated test environment only — never pass production secrets on CLI):
    export DAP_BASE_URL="http://127.0.0.1:28000"
    export DAP_WORKFLOW_ID="wf_..."
    export DAP_VERSION_REF="v2-a1b2c3d4e5f6"
    export DAP_WORKFLOW_API_KEY="dap_wf_YOUR_API_KEY"
    python docs/examples/oa_workflow_client.py --demo-submit --business-key OA-PO-2026-0065 --amount 65000
    python docs/examples/oa_workflow_client.py --poll-once
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class OAWorkflowConfig:
    base_url: str
    workflow_id: str
    version_ref: str
    api_key: str
    state_db: Path = Path("oa_consumer_state.sqlite3")
    timeout_seconds: float = 15.0

    @property
    def version_base(self) -> str:
        return f"{self.base_url.rstrip('/')}/api/v1/workflows/{self.workflow_id}/versions/{self.version_ref}"


class LocalOAStateStore:
    """Transactional local OA ledger storing orders, approvals, processed event IDs, and stream cursor."""

    def __init__(self, db_path: Path) -> None:
        self._conn = sqlite3.connect(str(db_path))
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS consumer_cursor (
                stream_id TEXT PRIMARY KEY,
                cursor TEXT NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS processed_events (
                event_id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                workflow_run_id TEXT NOT NULL,
                stream_seq INTEGER NOT NULL,
                processed_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS oa_orders (
                workflow_run_id TEXT PRIMARY KEY,
                business_key TEXT,
                status TEXT NOT NULL,
                revision INTEGER NOT NULL,
                business_outcome TEXT,
                pending_task_id TEXT,
                payload_json TEXT NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS oa_approval_log (
                task_id TEXT PRIMARY KEY,
                workflow_run_id TEXT NOT NULL,
                node_id TEXT,
                status TEXT NOT NULL,
                decision TEXT,
                decided_by TEXT,
                updated_at REAL NOT NULL
            );
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def get_cursor(self, stream_id: str) -> str | None:
        row = self._conn.execute("SELECT cursor FROM consumer_cursor WHERE stream_id = ?", (stream_id,)).fetchone()
        return str(row[0]) if row else None

    def apply_event_batch(self, stream_id: str, events: list[dict[str, Any]], next_cursor: str) -> int:
        """Apply events + event_id dedup + cursor update inside a SINGLE local ACID transaction."""
        applied = 0
        now = time.time()
        with self._conn:
            for ev in events:
                eid = str(ev["event_id"])
                inserted = self._conn.execute(
                    """
                    INSERT OR IGNORE INTO processed_events (event_id, event_type, workflow_run_id, stream_seq, processed_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (eid, str(ev["type"]), str(ev["workflow_run_id"]), int(ev.get("stream_seq") or 0), now),
                )
                if inserted.rowcount == 0:
                    continue  # Safe at-least-once replay deduplication
                applied += 1
                self._apply_single_event_in_tx(ev, now)
            self._conn.execute(
                """
                INSERT INTO consumer_cursor (stream_id, cursor, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(stream_id) DO UPDATE SET cursor = excluded.cursor, updated_at = excluded.updated_at
                """,
                (stream_id, next_cursor, now),
            )
        return applied

    def _apply_single_event_in_tx(self, ev: dict[str, Any], now: float) -> None:
        rid = str(ev["workflow_run_id"])
        ev_type = str(ev["type"])
        rev = int(ev.get("revision") or 1)
        bkey = ev.get("business_key")
        status_map = {
            "run.created": "PENDING",
            "run.running": "RUNNING",
            "approval.created": "WAITING_APPROVAL",
            "approval.completed": "RUNNING",
            "run.completed": "COMPLETED",
            "run.failed": "FAILED",
            "run.cancelled": "CANCELLED",
        }
        next_status = str(ev.get("status") or status_map.get(ev_type) or "RUNNING")
        pending_task = str(ev["task_id"]) if ev_type == "approval.created" and ev.get("task_id") else None
        outcome = ev.get("business_outcome")
        self._conn.execute(
            """
            INSERT INTO oa_orders (workflow_run_id, business_key, status, revision, business_outcome, pending_task_id, payload_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(workflow_run_id) DO UPDATE SET
                business_key = COALESCE(excluded.business_key, oa_orders.business_key),
                status = CASE WHEN excluded.revision >= oa_orders.revision THEN excluded.status ELSE oa_orders.status END,
                revision = MAX(oa_orders.revision, excluded.revision),
                business_outcome = COALESCE(excluded.business_outcome, oa_orders.business_outcome),
                pending_task_id = CASE
                    WHEN ? = 'approval.created' THEN excluded.pending_task_id
                    WHEN ? IN ('approval.completed', 'run.completed', 'run.cancelled', 'run.failed') THEN NULL
                    ELSE oa_orders.pending_task_id
                END,
                payload_json = excluded.payload_json,
                updated_at = excluded.updated_at
            """,
            (rid, bkey, next_status, rev, outcome, pending_task, json.dumps(ev, ensure_ascii=False), now, ev_type, ev_type),
        )
        if ev_type in {"approval.created", "approval.completed"} and ev.get("task_id"):
            self._conn.execute(
                """
                INSERT INTO oa_approval_log (task_id, workflow_run_id, node_id, status, decision, decided_by, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    status = excluded.status,
                    decision = COALESCE(excluded.decision, oa_approval_log.decision),
                    decided_by = COALESCE(excluded.decided_by, oa_approval_log.decided_by),
                    updated_at = excluded.updated_at
                """,
                (
                    str(ev["task_id"]),
                    rid,
                    ev.get("node_id"),
                    "pending" if ev_type == "approval.created" else str(ev.get("decision") or "completed"),
                    ev.get("decision"),
                    ev.get("decided_by_label"),
                    now,
                ),
            )

    def apply_reconcile_snapshot(self, stream_id: str, items: list[dict[str, Any]], resume_cursor: str) -> int:
        now = time.time()
        with self._conn:
            for item in items:
                rid = str(item["workflow_run_id"])
                self._conn.execute(
                    """
                    INSERT INTO oa_orders (workflow_run_id, business_key, status, revision, business_outcome, pending_task_id, payload_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, NULL, ?, ?)
                    ON CONFLICT(workflow_run_id) DO UPDATE SET
                        business_key = COALESCE(excluded.business_key, oa_orders.business_key),
                        status = excluded.status,
                        revision = MAX(oa_orders.revision, excluded.revision),
                        business_outcome = COALESCE(excluded.business_outcome, oa_orders.business_outcome),
                        payload_json = excluded.payload_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        rid,
                        item.get("business_key"),
                        str(item["status"]),
                        int(item.get("revision") or 1),
                        item.get("business_outcome"),
                        json.dumps(item, ensure_ascii=False),
                        now,
                    ),
                )
                for app in item.get("approvals") or []:
                    if not app.get("task_id"):
                        continue
                    self._conn.execute(
                        """
                        INSERT INTO oa_approval_log (task_id, workflow_run_id, node_id, status, decision, decided_by, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(task_id) DO UPDATE SET
                            status = excluded.status,
                            decision = COALESCE(excluded.decision, oa_approval_log.decision),
                            decided_by = COALESCE(excluded.decided_by, oa_approval_log.decided_by),
                            updated_at = excluded.updated_at
                        """,
                        (
                            str(app["task_id"]),
                            rid,
                            app.get("node_id"),
                            str(app.get("status") or "unknown"),
                            app.get("decision"),
                            app.get("decided_by_label"),
                            now,
                        ),
                    )
            self._conn.execute(
                """
                INSERT INTO consumer_cursor (stream_id, cursor, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(stream_id) DO UPDATE SET cursor = excluded.cursor, updated_at = excluded.updated_at
                """,
                (stream_id, resume_cursor, now),
            )
        return len(items)


class OAWorkflowClient:
    """Outbound-HTTP-only OA integration client for Deep Agent Platform."""

    def __init__(self, config: OAWorkflowConfig, store: LocalOAStateStore) -> None:
        self.cfg = config
        self.store = store
        self.stream_id = f"{config.workflow_id}:{config.version_ref}"

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        url = f"{self.cfg.version_base}{path}"
        headers = {
            "X-Workflow-Api-Key": self.cfg.api_key,
            "Accept": "application/json",
        }
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.cfg.timeout_seconds) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, dict(resp.headers.items()), (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                parsed = {"detail": raw}
            return err.code, dict(err.headers.items()), parsed

    def submit_purchase_order_async(
        self,
        *,
        business_key: str,
        idempotency_key: str,
        payload: dict[str, Any],
    ) -> tuple[int, dict[str, str], dict[str, Any]]:
        """Submit purchase order asynchronously; safe to retry on timeout with the same Idempotency-Key."""
        return self._request(
            "POST",
            "/invoke?mode=async",
            body=payload,
            extra_headers={
                "Idempotency-Key": idempotency_key,
                "X-Business-Key": business_key,
            },
        )

    def get_run_summary(self, run_id: str) -> tuple[int, dict[str, Any]]:
        status, _, data = self._request("GET", f"/runs/{run_id}?view=summary")
        return status, data

    def get_run_approvals(self, run_id: str) -> tuple[int, dict[str, Any]]:
        status, _, data = self._request("GET", f"/runs/{run_id}/approvals")
        return status, data

    def reconcile_after_expiry(self) -> str:
        """Recover from HTTP 410 Gone by fetching a consistent snapshot + resume_cursor."""
        offset = 0
        limit = 100
        resume_cursor = ""
        while True:
            status, _, data = self._request("GET", f"/reconcile?limit={limit}&offset={offset}")
            if status != 200:
                raise RuntimeError(f"Reconcile failed with HTTP {status}: {data}")
            resume_cursor = str(data["resume_cursor"])
            items = list(data.get("items") or [])
            self.store.apply_reconcile_snapshot(self.stream_id, items, resume_cursor)
            if not data.get("has_more"):
                break
            offset += limit
        return resume_cursor

    def poll_events_once(self, *, limit: int = 100) -> dict[str, Any]:
        """Pull one page of incremental events, handling 410 reconciliation & 429 Retry-After."""
        cursor = self.store.get_cursor(self.stream_id)
        qs = f"?limit={limit}"
        if cursor:
            qs += f"&cursor={urllib.parse.quote(cursor, safe='')}"
        status, headers, data = self._request("GET", f"/events{qs}")
        if status == 429:
            retry_after = int(headers.get("Retry-After") or headers.get("retry-after") or 10)
            return {"status": 429, "applied": 0, "has_more": False, "sleep_seconds": retry_after}
        if status == 410:
            # Cursor expired past retention window: run consistent snapshot reconciliation, NEVER skip silently!
            resume_cursor = self.reconcile_after_expiry()
            return {"status": 410, "reconciled": True, "resume_cursor": resume_cursor, "has_more": True, "sleep_seconds": 0}
        if status != 200:
            raise RuntimeError(f"Events poll failed with HTTP {status}: {data}")
        items = list(data.get("items") or [])
        next_cursor = str(data["next_cursor"])
        applied = self.store.apply_event_batch(self.stream_id, items, next_cursor)
        has_more = bool(data.get("has_more"))
        if has_more:
            sleep_s = 0.0
        else:
            base_poll = float(data.get("next_poll_after") or 15)
            sleep_s = max(10.0, min(30.0, base_poll)) + random.uniform(0.0, 3.0)
        return {
            "status": 200,
            "received": len(items),
            "applied": applied,
            "has_more": has_more,
            "next_cursor": next_cursor,
            "sleep_seconds": sleep_s,
        }

    def run_consumer_loop(self, *, max_iterations: int | None = None) -> None:
        count = 0
        while max_iterations is None or count < max_iterations:
            count += 1
            res = self.poll_events_once()
            print(json.dumps(res, ensure_ascii=False))
            if not res.get("has_more") and res.get("sleep_seconds", 0) > 0:
                if max_iterations is not None and count >= max_iterations:
                    break
                time.sleep(float(res["sleep_seconds"]))


def main() -> None:
    parser = argparse.ArgumentParser(description="OA Outbound-HTTP Workflow Client & Event Consumer")
    parser.add_argument("--base-url", default=os.environ.get("DAP_BASE_URL", "http://127.0.0.1:28000"))
    parser.add_argument("--workflow-id", default=os.environ.get("DAP_WORKFLOW_ID", ""))
    parser.add_argument("--version-ref", default=os.environ.get("DAP_VERSION_REF", ""))
    parser.add_argument("--api-key", default=os.environ.get("DAP_WORKFLOW_API_KEY", "dap_wf_YOUR_API_KEY"))
    parser.add_argument("--state-db", default="oa_consumer_state.sqlite3")
    parser.add_argument("--demo-submit", action="store_true")
    parser.add_argument("--business-key", default="OA-PO-2026-0065")
    parser.add_argument("--amount", type=float, default=65000.0)
    parser.add_argument("--poll-once", action="store_true")
    parser.add_argument("--poll-loop", action="store_true")
    args = parser.parse_args()

    cfg = OAWorkflowConfig(
        base_url=args.base_url,
        workflow_id=args.workflow_id,
        version_ref=args.version_ref,
        api_key=args.api_key,
        state_db=Path(args.state_db),
    )
    store = LocalOAStateStore(cfg.state_db)
    client = OAWorkflowClient(cfg, store)
    try:
        if args.demo_submit:
            idem = f"submit-{args.business_key}-r1"
            payload = {"title": f"采购申请 {args.business_key}", "amount": args.amount, "applicant": "OA-System"}
            st1, h1, b1 = client.submit_purchase_order_async(
                business_key=args.business_key, idempotency_key=idem, payload=payload
            )
            print("First submit:", st1, h1.get("Location"), b1)
            # Simulate timeout retry with identical Idempotency-Key -> returns exact same run_id
            st2, h2, b2 = client.submit_purchase_order_async(
                business_key=args.business_key, idempotency_key=idem, payload=payload
            )
            print("Idempotent retry:", st2, h2.get("Location"), b2)
        if args.poll_once:
            print(json.dumps(client.poll_events_once(), ensure_ascii=False, indent=2))
        elif args.poll_loop:
            client.run_consumer_loop()
    finally:
        store.close()


if __name__ == "__main__":
    main()
