"""Durable PostgreSQL ApprovalJournal adapter for deep_agent_cli AutoApprovalMiddleware.

Resolves Phase 0 Audit Finding #1: replaces the in-memory SQLite fallback when running
deep_agent_cli with langgraph-checkpoint-postgres (`PostgresSaver`).
"""

from __future__ import annotations

from threading import Lock

from agent.runtime.approval_policy import Decision
from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.tenancy import TenantContext

_MAX_CONSECUTIVE_BLOCKS = 3
_MAX_SESSION_BLOCKS = 20
_STALE = "审批环境已变化，请在当前权限下重新发起。"
_REPLAY = "此调用已处理或执行结果未知，已阻止重复执行。"


class _CursorShim:
    def __init__(self, row: tuple[int] | None) -> None:
        self._row = row

    def fetchone(self) -> tuple[int] | None:
        return self._row


class _HasThreadConnShim:
    """Bridges deep_agent_cli ApprovalJournal.has_thread(saver, thread) to PostgreSQL without modifying CLI."""

    def __init__(self, journal: PostgresApprovalJournal) -> None:
        self._journal = journal

    def execute(self, sql: str, params: tuple[object, ...] = ()) -> _CursorShim:
        if "sqlite_master" in sql:
            return _CursorShim((1,))
        if params and isinstance(params[0], str):
            thread = params[0].rstrip(":")
            return _CursorShim((1,) if self._journal.has_thread_entries(thread) else None)
        return _CursorShim(None)


class PostgresApprovalJournal:
    """RLS-scoped durable approval journal matching deep_agent_cli's ApprovalJournal contract."""

    def __init__(self, db: PostgresDatabase, ctx: TenantContext) -> None:
        self._db = db
        self._ctx = ctx
        self._lock = Lock()
        self.lock = self._lock
        self.conn = _HasThreadConnShim(self)
        self._blocks: dict[str, tuple[int, int]] = {}

    @staticmethod
    def _extract_thread(call_key: str) -> str:
        return call_key.split(":", 1)[0] if ":" in call_key else call_key

    def has_thread_entries(self, thread: str) -> bool:
        with self._db.tenant_transaction(self._ctx) as conn:
            row = conn.execute(
                text("SELECT 1 FROM runtime.auto_approvals WHERE thread_id = :th LIMIT 1"),
                {"th": thread},
            ).first()
        return row is not None

    def lookup(self, key: str) -> Decision | None:
        with self._db.tenant_transaction(self._ctx) as conn:
            row = conn.execute(
                text("SELECT decision, reason FROM runtime.auto_approvals WHERE call_key = :k"),
                {"k": key},
            ).first()
        return Decision(str(row[0]), str(row[1])) if row else None

    def thread_summary(self, thread: str) -> str:
        if not thread:
            return ""
        with self._db.tenant_transaction(self._ctx) as conn:
            rows = conn.execute(
                text(
                    "SELECT decision, execution, COUNT(*) FROM runtime.auto_approvals "
                    "WHERE thread_id = :th GROUP BY decision, execution"
                ),
                {"th": thread},
            ).all()
        if not rows:
            return ""
        counts: dict[str, int] = {}
        for decision, execution, n in rows:
            if execution == "approved":
                counts["user_approved"] = counts.get("user_approved", 0) + int(n)
            elif execution == "rejected":
                counts["user_rejected"] = counts.get("user_rejected", 0) + int(n)
            elif decision == "allow":
                counts["auto_allowed"] = counts.get("auto_allowed", 0) + int(n)
            elif decision == "deny":
                counts["auto_denied"] = counts.get("auto_denied", 0) + int(n)
        return ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))

    def record(self, key: str, result: Decision, fingerprint: str) -> Decision | None:
        thread = self._extract_thread(key)
        with self._db.tenant_transaction(self._ctx) as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO runtime.auto_approvals (
                        call_key, tenant_id, thread_id, decision, reason, policy_fingerprint
                    )
                    VALUES (:k, :tid, :th, :dec, :reason, :fp)
                    ON CONFLICT (call_key) DO NOTHING
                    """
                ),
                {
                    "k": key,
                    "tid": self._ctx.tenant_id,
                    "th": thread,
                    "dec": result.decision,
                    "reason": result.reason,
                    "fp": fingerprint,
                },
            )
        return self.lookup(key)

    def count_review(self, thread: str, decision: Decision) -> bool:
        with self._lock:
            streak, total = self._blocks.get(thread, (0, 0))
            if decision.decision == "allow":
                streak = 0
            elif decision.decision == "deny":
                streak, total = streak + 1, total + 1
            reached = streak >= _MAX_CONSECUTIVE_BLOCKS or total >= _MAX_SESSION_BLOCKS
            self._blocks[thread] = (0, 0) if reached else (streak, total)
            return reached

    def transition(self, key: str, before: str, after: str) -> bool:
        with self._db.tenant_transaction(self._ctx) as conn:
            res = conn.execute(
                text("UPDATE runtime.auto_approvals SET execution = :after WHERE call_key = :k AND execution = :before"),
                {"after": after, "k": key, "before": before},
            )
        return res.rowcount == 1

    def can_claim(self, key: str, before: str, fingerprint: str) -> bool:
        with self._db.tenant_transaction(self._ctx) as conn:
            row = conn.execute(
                text("SELECT execution, policy_fingerprint FROM runtime.auto_approvals WHERE call_key = :k"),
                {"k": key},
            ).first()
        return bool(row and row[0] == before and row[1] == fingerprint)

    def claim(self, key: str, before: str, fingerprint: str, *, interactive: bool = False) -> str | None:
        after = before if interactive else "started"
        with self._db.tenant_transaction(self._ctx) as conn:
            res = conn.execute(
                text(
                    """
                    UPDATE runtime.auto_approvals
                    SET execution = :after
                    WHERE call_key = :k AND execution = :before AND policy_fingerprint = :fp
                    """
                ),
                {"after": after, "k": key, "before": before, "fp": fingerprint},
            )
            if res.rowcount:
                return None
            row = conn.execute(
                text("SELECT execution FROM runtime.auto_approvals WHERE call_key = :k"),
                {"k": key},
            ).first()
        return _STALE if (row and row[0] == before) else _REPLAY

    def claim_batch(self, items: list[tuple[str, str]], fingerprint: str) -> dict[str, str]:
        if not items:
            return {}
        with self._db.tenant_transaction(self._ctx) as conn:
            errors: dict[str, str] = {}
            for key, before in items:
                row = conn.execute(
                    text("SELECT execution, policy_fingerprint FROM runtime.auto_approvals WHERE call_key = :k"),
                    {"k": key},
                ).first()
                if row and row[0] == before and row[1] == fingerprint:
                    continue
                errors[key] = _STALE if (row and row[0] == before) else _REPLAY
            if errors:
                return errors
            for key, before in items:
                conn.execute(
                    text(
                        """
                        UPDATE runtime.auto_approvals
                        SET execution = 'started'
                        WHERE call_key = :k AND execution = :before AND policy_fingerprint = :fp
                        """
                    ),
                    {"k": key, "before": before, "fp": fingerprint},
                )
            return {}
