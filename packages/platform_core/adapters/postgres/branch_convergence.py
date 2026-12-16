"""PostgreSQL RLS-enforced repository for Prepare/Commit branch convergence records."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.tenancy import TenantContext


class PostgresBranchConvergenceRepository:
    """Persists and queries `conversation.branch_convergences` under tenant RLS."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def create(
        self,
        ctx: TenantContext,
        *,
        convergence_id: str,
        conversation_id: str,
        target_branch_id: str,
        mode: str,
        target_head_node_id: str,
        source_heads: Mapping[str, str],
        file_plan: Mapping[str, str],
        conflicts: list[dict[str, Any]],
        summary: str,
    ) -> None:
        self._db.execute(ctx, """
            INSERT INTO conversation.branch_convergences (
                convergence_id, tenant_id, conversation_id, target_branch_id,
                mode, status, target_head_node_id, source_heads,
                file_plan, conflicts, summary, created_by
            ) VALUES (
                :cid, :tid, :conv_id, :tbid,
                :mode, 'prepared', :thead, CAST(:sheads AS jsonb),
                CAST(:fplan AS jsonb), CAST(:conflicts AS jsonb), :summary, :pid
            )
        """,
            cid=convergence_id,
            tid=ctx.tenant_id,
            conv_id=conversation_id,
            tbid=target_branch_id,
            mode=mode,
            thead=target_head_node_id,
            sheads=json.dumps(dict(source_heads)),
            fplan=json.dumps(dict(file_plan)),
            conflicts=json.dumps(conflicts),
            summary=summary,
            pid=ctx.principal_id,
        )

    def get(self, ctx: TenantContext, convergence_id: str) -> dict[str, Any] | None:
        row = self._db.row(ctx, """
            SELECT convergence_id, tenant_id, conversation_id, target_branch_id,
                   mode, status, target_head_node_id, source_heads, file_plan,
                   conflicts, summary, commit_node_id, created_by, created_at, committed_at
            FROM conversation.branch_convergences
            WHERE convergence_id = :cid
        """, cid=convergence_id)
        return dict(row) if row else None

    def mark_status(
        self,
        ctx: TenantContext,
        convergence_id: str,
        *,
        status: str,
        expected_status: str | None = None,
        commit_node_id: str | None = None,
        summary: str | None = None,
        file_plan: Mapping[str, str] | None = None,
    ) -> bool:
        where = "WHERE convergence_id = :cid"
        params: dict[str, Any] = {
            "cid": convergence_id,
            "status": status,
            "cnid": commit_node_id,
            "summary": summary,
            "fplan": json.dumps(dict(file_plan)) if file_plan is not None else None,
        }
        if expected_status is not None:
            where += " AND status = :expected_status"
            params["expected_status"] = expected_status
        row = self._db.row(
            ctx,
            f"""
            UPDATE conversation.branch_convergences
               SET status = :status,
                   commit_node_id = COALESCE(:cnid, commit_node_id),
                   summary = COALESCE(:summary, summary),
                   file_plan = COALESCE(CAST(:fplan AS jsonb), file_plan),
                   committed_at = CASE WHEN :status = 'committed' THEN NOW() ELSE committed_at END
             {where}
            RETURNING convergence_id
            """,
            **params,
        )
        return row is not None

    def list_for_branch(
        self,
        ctx: TenantContext,
        *,
        target_branch_id: str,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        rows = self._db.rows(ctx, """
            SELECT convergence_id, conversation_id, target_branch_id, mode, status,
                   target_head_node_id, source_heads, conflicts, summary, commit_node_id,
                   created_at, committed_at
            FROM conversation.branch_convergences
            WHERE target_branch_id = :tbid
            ORDER BY created_at DESC
            LIMIT :lim
        """, tbid=target_branch_id, lim=limit)
        return [
            {
                "convergence_id": r["convergence_id"],
                "conversation_id": r["conversation_id"],
                "target_branch_id": r["target_branch_id"],
                "mode": r["mode"],
                "status": r["status"],
                "target_head_node_id": r["target_head_node_id"],
                "source_heads": dict(r["source_heads"] or {}),
                "conflicts": list(r["conflicts"] or []),
                "summary": r["summary"],
                "commit_node_id": r["commit_node_id"],
                "created_at": r["created_at"].isoformat(),
                "committed_at": r["committed_at"].isoformat() if r["committed_at"] else None,
            }
            for r in rows
        ]
