"""Tenant-scoped PostgreSQL persistence for tenants."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Connection, text

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.groups import revoke_group_tasks
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.rbac import AuthorizationResolver
from packages.platform_core.domain.tenancy import (
    Membership,
    MembershipSpace,
    ProjectRole,
    Tenant,
    TenantContext,
    TenantRole,
    Workspace,
    WorkspaceKind,
)


def _write_member(conn: Connection, member: Membership) -> Membership:
    row = conn.execute(text("""
        INSERT INTO identity.memberships (tenant_id, principal_id, role)
        VALUES (:tenant_id, :principal_id, :role)
        ON CONFLICT (tenant_id, principal_id) DO UPDATE SET role = EXCLUDED.role
        RETURNING *
    """), vars(member)).mappings().one()
    return record(Membership, row, role=TenantRole(row["role"]))


def _personal_workspace(conn: Connection, candidate: Workspace) -> Workspace:
    row = conn.execute(text("""
        SELECT * FROM identity.workspaces WHERE kind = 'personal' AND owner_principal_id = :owner
        ORDER BY created_at, workspace_id LIMIT 1
    """), {"owner": candidate.owner_principal_id}).mappings().first()
    if not row:
        row = conn.execute(text("""
            INSERT INTO identity.workspaces (workspace_id, tenant_id, name, kind, owner_principal_id)
            VALUES (:workspace_id, :tenant_id, :name, :kind, :owner_principal_id) RETURNING *
        """), vars(candidate)).mappings().one()
    return record(Workspace, row, kind=WorkspaceKind(row["kind"]))


def _lock_roles(conn: Connection, ctx: TenantContext, *participants: str | None) -> dict[str, TenantRole]:
    # Serialise even invitations of new members, for whom a membership row cannot yet be locked.
    conn.execute(text("SELECT 1 FROM identity.tenants WHERE tenant_id = :tid FOR NO KEY UPDATE"),
                 {"tid": ctx.tenant_id}).one()
    rows = conn.execute(text("""
        SELECT principal_id, role FROM identity.memberships
        WHERE tenant_id = :tid AND (role = 'org_owner' OR principal_id = ANY(:ids))
        ORDER BY principal_id FOR UPDATE
    """), {"tid": ctx.tenant_id, "ids": [ctx.principal_id, *filter(None, participants)]})
    return {pid: TenantRole(role) for pid, role in rows}


def _scope_member(conn: Connection, principal_id: str) -> None:
    # Only for a verified membership mutation. Remain in the same transaction and tenant.
    conn.execute(text("SELECT set_config('app.principal_id', :pid, true)"), {"pid": principal_id})


class PostgresTenantRepository(PostgresRepository):
    def create_tenant_with_admin(
        self, tenant: Tenant, admin_membership: Membership, personal_workspace: Workspace, team_workspace: Workspace | None,
    ) -> Tenant:
        with self._db.raw_scoped_transaction(
            tenant_id=tenant.tenant_id, principal_id=admin_membership.principal_id,
        ) as conn:
            row = conn.execute(text("""
                INSERT INTO identity.tenants (tenant_id, slug, name, status, is_personal)
                VALUES (:tenant_id, :slug, :name, :status, :is_personal) RETURNING *
            """), vars(tenant)).mappings().one()
            _write_member(conn, admin_membership)
            _personal_workspace(conn, personal_workspace)
            if team_workspace:
                conn.execute(text("""
                    INSERT INTO identity.workspaces (workspace_id, tenant_id, name, kind, owner_principal_id)
                    VALUES (:workspace_id, :tenant_id, :name, :kind, :owner_principal_id)
                """), vars(team_workspace))
        return record(Tenant, row)

    def get_tenant(self, ctx: TenantContext) -> Tenant | None:
        row = self._db.row(ctx, "SELECT * FROM identity.tenants WHERE tenant_id = :tid", tid=ctx.tenant_id)
        return record(Tenant, row) if row else None

    def delete_tenant(self, ctx: TenantContext) -> bool:
        return self._db.execute(ctx, "DELETE FROM identity.tenants WHERE tenant_id = :tid", tid=ctx.tenant_id) > 0

    def list_spaces(self, principal_id: str) -> list[MembershipSpace]:
        with self._db.principal_transaction(principal_id) as conn:
            rows = conn.execute(text("SELECT * FROM identity.my_spaces()")).mappings()
            return [record(MembershipSpace, row, role=TenantRole(row["role"])) for row in rows]

    def get_membership(self, tenant_id: str, principal_id: str) -> Membership | None:
        with self._db.principal_transaction(principal_id) as conn:
            row = conn.execute(text("""
                SELECT * FROM identity.memberships WHERE tenant_id = :tid AND principal_id = :pid
            """), {"tid": tenant_id, "pid": principal_id}).mappings().first()
        return record(Membership, row, role=TenantRole(row["role"])) if row else None

    def resolve_invitee(self, ctx: TenantContext, email: str) -> str | None:
        rows = self._db.rows(ctx, """
            SELECT principal_id FROM identity.users WHERE lower(email) = :email AND is_active LIMIT 2
        """, email=email)
        if len(rows) > 1:
            raise ValueError("Email matches multiple accounts, use a principal ID")
        return rows[0]["principal_id"] if rows else None

    def add_membership(
        self, ctx: TenantContext, membership: Membership, personal_workspace: Workspace,
    ) -> tuple[Membership, Workspace]:
        pid = membership.principal_id
        if (ctx.tenant_id != membership.tenant_id or ctx.tenant_id != personal_workspace.tenant_id
                or pid != personal_workspace.owner_principal_id or personal_workspace.kind is not WorkspaceKind.PERSONAL):
            raise AuthorizationError("Invalid membership workspace")
        with self._db.tenant_transaction(ctx) as conn:
            roles = _lock_roles(conn, ctx, pid)
            AuthorizationResolver.require_membership_change(ctx, roles, pid, membership.role)
            if not conn.scalar(text("SELECT 1 FROM identity.users WHERE principal_id = :pid AND is_active FOR KEY SHARE"),
                               {"pid": pid}):
                raise ResourceNotFoundError("User not found")
            created = _write_member(conn, membership)
            _scope_member(conn, pid)
            return created, _personal_workspace(conn, personal_workspace)

    def update_membership_role(
        self, ctx: TenantContext, target_principal_id: str, new_role: TenantRole,
    ) -> tuple[Membership, TenantRole]:
        with self._db.tenant_transaction(ctx) as conn:
            roles = _lock_roles(conn, ctx, target_principal_id)
            AuthorizationResolver.require_membership_change(ctx, roles, target_principal_id, new_role)
            if target_principal_id not in roles:
                raise ResourceNotFoundError("Member not found")
            updated = _write_member(conn, Membership(ctx.tenant_id, target_principal_id, new_role))
            return updated, roles[target_principal_id]

    def transfer_org_ownership(
        self, ctx: TenantContext, *, to_principal_id: str, keep_former_as_admin: bool = True,
    ) -> tuple[Membership, Membership]:
        with self._db.tenant_transaction(ctx) as conn:
            roles = _lock_roles(conn, ctx, to_principal_id)
            if roles.get(ctx.principal_id) is not TenantRole.ORG_OWNER or ctx.principal_id == to_principal_id:
                raise AuthorizationError("Invalid organization ownership transfer")
            if to_principal_id not in roles:
                raise ResourceNotFoundError("Target is not a member of this organization")
            former = TenantRole.ORG_ADMIN if keep_former_as_admin else TenantRole.MEMBER
            return (
                _write_member(conn, Membership(ctx.tenant_id, to_principal_id, TenantRole.ORG_OWNER)),
                _write_member(conn, Membership(ctx.tenant_id, ctx.principal_id, former)),
            )

    def list_members(self, ctx: TenantContext) -> list[Membership]:
        rows = self._db.rows(ctx, """
            SELECT m.*, u.display_name, u.email FROM identity.memberships m
            JOIN identity.users u USING (principal_id) WHERE m.tenant_id = :tid ORDER BY m.created_at
        """, tid=ctx.tenant_id)
        return [record(Membership, row, role=TenantRole(row["role"])) for row in rows]

    def remove_membership(
        self,
        ctx: TenantContext,
        target_principal_id: str,
        *,
        reassign_projects_to: str | None = None,
    ) -> dict[str, Any]:
        """Concurrency-safe org member removal with full cascading revocation & sole-owner project handover."""
        reassigned_projects: list[str] = []
        pending_reassignment_projects: list[str] = []
        paused_schedules = 0
        cancelled_runs = 0
        revoked_connections = 0
        removed = False

        with self._db.tenant_transaction(ctx) as conn:
            roles = _lock_roles(conn, ctx, target_principal_id, reassign_projects_to)
            AuthorizationResolver.require_membership_change(ctx, roles, target_principal_id, None)
            if target_principal_id not in roles:
                return {"removed": False}

            if reassign_projects_to is not None:
                if reassign_projects_to == target_principal_id:
                    raise ValueError("Cannot reassign projects to the member being removed")
                if reassign_projects_to not in roles:
                    raise ValueError(f"Reassignment target '{reassign_projects_to}' is not an organization member")

            # Lock project memberships for all projects where target is a member
            pm_rows = conn.execute(
                text(
                    "SELECT project_id, principal_id, role FROM identity.project_members "
                    "WHERE project_id IN ("
                    "  SELECT project_id FROM identity.project_members WHERE principal_id = :pid"
                    ") ORDER BY project_id, principal_id FOR UPDATE"
                ),
                {"pid": target_principal_id},
            ).mappings().all()
            owners_by_project: dict[str, list[str]] = {}
            for r in pm_rows:
                if r["role"] == ProjectRole.PROJECT_OWNER.value:
                    owners_by_project.setdefault(r["project_id"], []).append(r["principal_id"])

            sole_owner_projects = [
                pid for pid, olist in owners_by_project.items() if olist == [target_principal_id]
            ]
            for proj_id in sole_owner_projects:
                if reassign_projects_to:
                    conn.execute(
                        text(
                            """
                            INSERT INTO identity.project_members (project_id, tenant_id, principal_id, role)
                            VALUES (:proj_id, :tid, :new_owner, 'project_owner')
                            ON CONFLICT (project_id, principal_id) DO UPDATE SET role = 'project_owner'
                            """
                        ),
                        {"proj_id": proj_id, "tid": ctx.tenant_id, "new_owner": reassign_projects_to},
                    )
                    conn.execute(
                        text(
                            "UPDATE identity.projects SET pending_owner_reassignment = FALSE, updated_at = NOW() "
                            "WHERE project_id = :proj_id"
                        ),
                        {"proj_id": proj_id},
                    )
                    reassigned_projects.append(proj_id)
                else:
                    conn.execute(
                        text(
                            "UPDATE identity.projects SET pending_owner_reassignment = TRUE, updated_at = NOW() "
                            "WHERE project_id = :proj_id"
                        ),
                        {"proj_id": proj_id},
                    )
                    pending_reassignment_projects.append(proj_id)

            conn.execute(
                text("DELETE FROM identity.project_members WHERE principal_id = :pid"),
                {"pid": target_principal_id},
            )
            group_ids = conn.scalars(
                text("DELETE FROM collab.group_members WHERE principal_id = :pid RETURNING group_id"),
                {"pid": target_principal_id},
            ).all()
            revoke_group_tasks(conn, ctx, target_principal_id, group_ids)
            conn.execute(
                text(
                    "UPDATE capability.connector_grants "
                    "SET revoked_at = NOW(), enabled = FALSE, updated_at = NOW() "
                    "WHERE principal_id = :pid AND revoked_at IS NULL"
                ),
                {"pid": target_principal_id},
            )
            conn.execute(
                text("DELETE FROM capability.credential_grants WHERE grantee_principal_id = :pid"),
                {"pid": target_principal_id},
            )
            sched_res = conn.execute(
                text(
                    "UPDATE workflow.schedules "
                    "SET status = 'paused', paused_reason = 'principal_revoked', updated_at = NOW() "
                    "WHERE execution_principal_id = :pid AND status = 'active'"
                ),
                {"pid": target_principal_id},
            )
            paused_schedules = sched_res.rowcount or 0
            res = conn.execute(
                text("DELETE FROM identity.memberships WHERE tenant_id = :tid AND principal_id = :pid"),
                {"tid": ctx.tenant_id, "pid": target_principal_id},
            )
            removed = res.rowcount > 0

            if removed:
                _scope_member(conn, target_principal_id)
                cc_res = conn.execute(
                    text(
                        "UPDATE capability.connector_connections "
                        "SET status = 'revoked', revoked_at = NOW(), updated_at = NOW() "
                        "WHERE principal_id = :pid AND revoked_at IS NULL"
                    ),
                    {"pid": target_principal_id},
                )
                revoked_connections = cc_res.rowcount or 0
                run_res = conn.execute(
                    text(
                        "UPDATE runtime.runs "
                        "SET status = 'CANCELLED', error_message = 'Organization membership revoked', "
                        "    completed_at = NOW(), updated_at = NOW() "
                        "WHERE principal_id = :pid "
                        "  AND status IN ('QUEUED', 'PREPARING', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT', 'PAUSED', 'RECOVERING')"
                    ),
                    {"pid": target_principal_id},
                )
                wf_run_res = conn.execute(
                    text(
                        "UPDATE workflow.runs "
                        "SET status = 'CANCELLED', error_message = 'Organization membership revoked', "
                        "    completed_at = NOW(), updated_at = NOW() "
                        "WHERE principal_id = :pid "
                        "  AND status IN ('PENDING', 'READY', 'RUNNING', 'WAITING_APPROVAL', 'WAITING_INPUT', 'CANCELLING')"
                    ),
                    {"pid": target_principal_id},
                )
                cancelled_runs = (run_res.rowcount or 0) + (wf_run_res.rowcount or 0)

        return {
            "removed": removed,
            "reassigned_projects": reassigned_projects,
            "pending_reassignment_projects": pending_reassignment_projects,
            "paused_schedules": paused_schedules,
            "cancelled_runs": cancelled_runs,
            "revoked_connections": revoked_connections,
        }
