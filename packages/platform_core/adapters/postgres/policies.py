"""PostgreSQL RLS repository adapter for organization and project security policies."""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.scope import ScopeType, SecurityPolicy
from packages.platform_core.domain.tenancy import TenantContext

_POLICY_COLS = (
    "policy_id, tenant_id, scope_type, project_id, "
    "allow_member_project_creation, allow_personal_connectors, allow_stdio_mcp, "
    "allowed_model_ids, blocked_tool_patterns, require_approval_tool_patterns, "
    "blocked_connector_targets, enforce_credential_reveal_ban, "
    "max_workflow_loop_iterations, updated_by, updated_at"
)


def _to_policy(row: Any) -> SecurityPolicy:
    return SecurityPolicy(
        policy_id=str(row["policy_id"]),
        tenant_id=str(row["tenant_id"]),
        scope_type=ScopeType(str(row["scope_type"])),
        project_id=row["project_id"],
        allow_member_project_creation=bool(row["allow_member_project_creation"]),
        allow_personal_connectors=bool(row["allow_personal_connectors"]),
        allow_stdio_mcp=bool(row["allow_stdio_mcp"]),
        allowed_model_ids=tuple(str(x) for x in (row["allowed_model_ids"] or [])),
        blocked_tool_patterns=tuple(str(x) for x in (row["blocked_tool_patterns"] or [])),
        require_approval_tool_patterns=tuple(str(x) for x in (row["require_approval_tool_patterns"] or [])),
        blocked_connector_targets=tuple(str(x) for x in (row["blocked_connector_targets"] or [])),
        enforce_credential_reveal_ban=bool(row["enforce_credential_reveal_ban"]),
        max_workflow_loop_iterations=int(row["max_workflow_loop_iterations"]),
        updated_by=row["updated_by"],
        updated_at=row["updated_at"],
    )


class PostgresPolicyRepository:
    """RLS-isolated repository for `governance.policies`."""

    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def get_org_policy(self, ctx: TenantContext) -> SecurityPolicy | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"SELECT {_POLICY_COLS} FROM governance.policies "
                    "WHERE scope_type = 'organization' AND project_id IS NULL"
                )
            ).mappings().first()
        return _to_policy(row) if row else None

    def get_project_policy(self, ctx: TenantContext, project_id: str) -> SecurityPolicy | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"SELECT {_POLICY_COLS} FROM governance.policies "
                    "WHERE scope_type = 'project' AND project_id = :pid"
                ),
                {"pid": project_id},
            ).mappings().first()
        return _to_policy(row) if row else None

    def upsert_policy(self, ctx: TenantContext, policy: SecurityPolicy) -> SecurityPolicy:
        pid = policy.policy_id or f"pol_{uuid.uuid4().hex[:20]}"
        params = {
            "pol_id": pid,
            "tid": ctx.tenant_id,
            "scope": policy.scope_type.value,
            "proj": policy.project_id,
            "allow_proj": bool(policy.allow_member_project_creation),
            "allow_pconn": bool(policy.allow_personal_connectors),
            "allow_stdio": bool(policy.allow_stdio_mcp),
            "models": json.dumps(list(policy.allowed_model_ids), ensure_ascii=False),
            "blocked_tools": json.dumps(list(policy.blocked_tool_patterns), ensure_ascii=False),
            "approval_tools": json.dumps(list(policy.require_approval_tool_patterns), ensure_ascii=False),
            "blocked_targets": json.dumps(list(policy.blocked_connector_targets), ensure_ascii=False),
            "max_loop": int(policy.max_workflow_loop_iterations),
            "upd_by": ctx.principal_id,
        }
        with self._db.tenant_transaction(ctx) as conn:
            existing = conn.execute(
                text(
                    "SELECT policy_id FROM governance.policies "
                    "WHERE scope_type = :scope AND COALESCE(project_id, '') = COALESCE(:proj, '')"
                ),
                {"scope": policy.scope_type.value, "proj": policy.project_id},
            ).scalar_one_or_none()
            if existing:
                params["pol_id"] = str(existing)
                row = conn.execute(
                    text(
                        f"""
                        UPDATE governance.policies
                        SET allow_member_project_creation = :allow_proj,
                            allow_personal_connectors = :allow_pconn,
                            allow_stdio_mcp = :allow_stdio,
                            allowed_model_ids = CAST(:models AS jsonb),
                            blocked_tool_patterns = CAST(:blocked_tools AS jsonb),
                            require_approval_tool_patterns = CAST(:approval_tools AS jsonb),
                            blocked_connector_targets = CAST(:blocked_targets AS jsonb),
                            enforce_credential_reveal_ban = TRUE,
                            max_workflow_loop_iterations = :max_loop,
                            updated_by = :upd_by,
                            updated_at = NOW()
                        WHERE policy_id = :pol_id
                        RETURNING {_POLICY_COLS}
                        """
                    ),
                    params,
                ).mappings().one()
            else:
                row = conn.execute(
                    text(
                        f"""
                        INSERT INTO governance.policies (
                            policy_id, tenant_id, scope_type, project_id,
                            allow_member_project_creation, allow_personal_connectors, allow_stdio_mcp,
                            allowed_model_ids, blocked_tool_patterns, require_approval_tool_patterns,
                            blocked_connector_targets, enforce_credential_reveal_ban,
                            max_workflow_loop_iterations, updated_by
                        ) VALUES (
                            :pol_id, :tid, :scope, :proj,
                            :allow_proj, :allow_pconn, :allow_stdio,
                            CAST(:models AS jsonb), CAST(:blocked_tools AS jsonb),
                            CAST(:approval_tools AS jsonb), CAST(:blocked_targets AS jsonb),
                            TRUE, :max_loop, :upd_by
                        )
                        RETURNING {_POLICY_COLS}
                        """
                    ),
                    params,
                ).mappings().one()
        return _to_policy(row)
