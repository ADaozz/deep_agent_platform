"""Tenant-scoped PostgreSQL persistence for projects."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Connection, text

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.groups import revoke_group_tasks
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.identity import AuthorizationError, ResourceConflictError, ResourceNotFoundError
from packages.platform_core.domain.rbac import AuthorizationResolver
from packages.platform_core.domain.scope import OrgPermission, ProjectPermission
from packages.platform_core.domain.tenancy import (
    MemberProject,
    Project,
    ProjectMember,
    ProjectRole,
    TenantContext,
    Workspace,
    WorkspaceKind,
)


class PostgresWorkspaceRepository(PostgresRepository):
    def create_workspace(self, ctx: TenantContext, workspace: Workspace) -> Workspace:
        row = self._db.required_row(ctx, """
            INSERT INTO identity.workspaces (workspace_id, tenant_id, name, kind, owner_principal_id)
            VALUES (:wid, :tid, :name, :kind, :owner)
            RETURNING workspace_id, tenant_id, name, kind, owner_principal_id, created_at
        """,
            wid=workspace.workspace_id,
            tid=workspace.tenant_id,
            name=workspace.name,
            kind=workspace.kind.value,
            owner=workspace.owner_principal_id,
        )
        return self._to_entity(row)

    def get_workspace(self, ctx: TenantContext, workspace_id: str) -> Workspace | None:
        row = self._db.row(ctx, """
            SELECT workspace_id, tenant_id, name, kind, owner_principal_id, created_at
            FROM identity.workspaces
            WHERE workspace_id = :wid
        """, wid=workspace_id)
        return self._to_entity(row) if row else None

    def list_workspaces(self, ctx: TenantContext) -> list[Workspace]:
        rows = self._db.rows(ctx, """
            SELECT workspace_id, tenant_id, name, kind, owner_principal_id, created_at
            FROM identity.workspaces
            ORDER BY created_at
        """)
        return [self._to_entity(r) for r in rows]

    @staticmethod
    def _to_entity(row: Any) -> Workspace:
        return record(Workspace, row, kind=WorkspaceKind(row["kind"]))


def _locked_members(
    conn: Connection, ctx: TenantContext, project_id: str, target: str,
) -> tuple[dict[str, ProjectMember], bool]:
    # Match the lock order used on organization departure. A missing target may be a new invitee.
    org = dict(conn.execute(text("""
        SELECT principal_id, role FROM identity.memberships WHERE tenant_id = :tid
        AND principal_id = ANY(:ids) ORDER BY principal_id FOR SHARE
    """), {"tid": ctx.tenant_id, "ids": [ctx.principal_id, target]}).all())
    if org.get(ctx.principal_id) != ctx.role:
        raise AuthorizationError("Organization permissions changed")
    if not conn.scalar(text("SELECT 1 FROM identity.projects WHERE project_id = :pid FOR NO KEY UPDATE"),
                       {"pid": project_id}):
        raise ResourceNotFoundError(f"Project '{project_id}' not found")
    rows = conn.execute(text("""
        SELECT * FROM identity.project_members WHERE project_id = :pid
        AND (role = 'project_owner' OR principal_id = ANY(:ids)) ORDER BY principal_id FOR UPDATE
    """), {"pid": project_id, "ids": [ctx.principal_id, target]}).mappings()
    members = {r["principal_id"]: record(ProjectMember, r, role=ProjectRole(r["role"])) for r in rows}
    return members, target in org


def _write_member(conn: Connection, member: ProjectMember) -> ProjectMember:
    row = conn.execute(text("""
        INSERT INTO identity.project_members (project_id, tenant_id, principal_id, role)
        VALUES (:project_id, :tenant_id, :principal_id, :role)
        ON CONFLICT (project_id, principal_id) DO UPDATE SET role = EXCLUDED.role RETURNING *
    """), vars(member)).mappings().one()
    if member.role is ProjectRole.PROJECT_OWNER:
        conn.execute(text("""
            UPDATE identity.projects SET pending_owner_reassignment = false, updated_at = now()
            WHERE project_id = :pid AND pending_owner_reassignment
        """), {"pid": member.project_id})
    elif member.role is ProjectRole.VIEWER:
        _pause_schedules(conn, member, "project_role_downgraded")
    return record(ProjectMember, row, role=ProjectRole(row["role"]))


def _pause_schedules(conn: Connection, member: ProjectMember, reason: str) -> None:
    conn.execute(text("""
        UPDATE workflow.schedules SET status = 'paused', paused_reason = :reason, updated_at = now()
        WHERE execution_principal_id = :uid AND status = 'active'
          AND workflow_id IN (SELECT workflow_id FROM workflow.workflows WHERE project_id = :pid)
    """), {"pid": member.project_id, "uid": member.principal_id, "reason": reason})


class PostgresProjectRepository(PostgresRepository):
    @staticmethod
    def _insert_project(conn: Connection, project: Project, creator_member: ProjectMember) -> Project:
        row = conn.execute(text("""
            INSERT INTO identity.projects (project_id, tenant_id, workspace_id, name, description)
            VALUES (:project_id, :tenant_id, :workspace_id, :name, :description) RETURNING *
        """), vars(project)).mappings().one()
        _write_member(conn, creator_member)
        return record(Project, row)

    def create_project(self, ctx: TenantContext, project: Project, creator_member: ProjectMember) -> Project:
        with self._db.tenant_transaction(ctx) as conn:
            return self._insert_project(conn, project, creator_member)

    def create_project_once(
        self, ctx: TenantContext, project: Project, creator_member: ProjectMember, *,
        group_id: str, key_digest: str, creation_fingerprint: str,
    ) -> tuple[Project, bool]:
        params = {"tid": ctx.tenant_id, "uid": ctx.principal_id, "wid": project.workspace_id, "gid": group_id,
                  "key": key_digest, "fingerprint": creation_fingerprint, "pid": project.project_id}
        with self._db.tenant_transaction(ctx) as conn:
            if not conn.scalar(text("""
                SELECT 1 FROM collab.groups g JOIN collab.group_members m USING (tenant_id, group_id)
                WHERE g.tenant_id = :tid AND g.group_id = :gid AND g.workspace_id = :wid
                  AND g.scope = 'organization' AND g.project_id IS NULL AND NOT g.archived
                  AND m.principal_id = :uid FOR SHARE OF g, m
            """), params):
                raise AuthorizationError("Group unavailable")
            inserted = conn.scalar(text("""
                INSERT INTO identity.project_creation_requests
                    (tenant_id, principal_id, workspace_id, group_id, key_digest, request_fingerprint, project_id)
                VALUES (:tid, :uid, :wid, :gid, :key, :fingerprint, :pid)
                ON CONFLICT DO NOTHING RETURNING project_id
            """), params)
            if inserted:
                return self._insert_project(conn, project, creator_member), True
            row = conn.execute(text("""
                SELECT p.*, r.request_fingerprint FROM identity.project_creation_requests r
                JOIN identity.projects p USING (tenant_id, workspace_id, project_id)
                JOIN identity.project_members m USING (tenant_id, project_id, principal_id)
                WHERE r.tenant_id = :tid AND r.principal_id = :uid AND r.workspace_id = :wid
                  AND r.group_id = :gid AND r.key_digest = :key AND NOT p.archived
            """), params).mappings().first()
            if not row or row["request_fingerprint"] != creation_fingerprint:
                raise ResourceConflictError("Project creation request changed or no longer available")
            return record(Project, row), False

    def get_project(self, ctx: TenantContext, project_id: str) -> Project | None:
        row = self._db.row(
            ctx, "SELECT * FROM identity.projects WHERE project_id = :pid",
            pid=project_id,
        )
        return record(Project, row) if row else None

    def list_member_projects(
        self, ctx: TenantContext, *, workspace_id: str | None, include_archived: bool,
    ) -> list[MemberProject]:
        rows = self._db.rows(ctx, """
            SELECT p.*, m.role AS my_role FROM identity.projects p
            JOIN identity.project_members m USING (tenant_id, project_id)
            WHERE m.principal_id = :uid AND (:archived OR NOT p.archived)
              AND (CAST(:wid AS text) IS NULL OR p.workspace_id = :wid)
            ORDER BY p.created_at, p.project_id
        """, uid=ctx.principal_id, wid=workspace_id, archived=include_archived)
        return [record(MemberProject, r, my_role=ProjectRole(r["my_role"])) for r in rows]

    def project_directory(self, ctx: TenantContext, *, include_archived: bool) -> list[dict[str, Any]]:
        rows = self._db.rows(ctx, """
            WITH stats AS MATERIALIZED (
                SELECT project_id, count(*) AS member_count,
                       max(role) FILTER (WHERE principal_id = :actor) AS my_project_role,
                       array_agg(principal_id ORDER BY created_at, principal_id)
                           FILTER (WHERE role = 'project_owner') AS owner_ids
                FROM identity.project_members WHERE tenant_id = :tenant_id GROUP BY project_id
            )
            SELECT p.project_id, p.tenant_id, p.workspace_id, p.name, p.description,
                   p.archived, p.pending_owner_reassignment, p.created_at,
                   coalesce(m.member_count, 0) AS member_count, m.my_project_role,
                   coalesce(m.owner_ids, ARRAY[]::text[]) AS owner_principal_ids
            FROM identity.projects p
            LEFT JOIN stats m USING (project_id)
            WHERE p.tenant_id = :tenant_id AND (:archived OR NOT p.archived)
            ORDER BY p.created_at, p.project_id
        """, actor=ctx.principal_id, tenant_id=ctx.tenant_id, archived=include_archived)
        return [
            {**r, "owner_count": len(r["owner_principal_ids"]), "created_at": r["created_at"].isoformat()}
            for r in rows
        ]

    def update_project(
        self,
        ctx: TenantContext,
        project_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        archived: bool | None = None,
        expected_updated_at: datetime | None = None,
    ) -> Project | None:
        sets = ["updated_at = NOW()"]
        params: dict[str, Any] = {"pid": project_id}
        if name is not None:
            sets.append("name = :name")
            params["name"] = name
        if description is not None:
            sets.append("description = :desc")
            params["desc"] = description
        if archived is not None:
            sets.append("archived = :archived")
            sets.append("archived_at = CASE WHEN :archived THEN NOW() ELSE NULL END")
            params["archived"] = archived
        where = "project_id = :pid"
        if expected_updated_at is not None:
            where += " AND updated_at = :expected AND NOT archived"
            params["expected"] = expected_updated_at
        with self._db.tenant_transaction(ctx) as conn:
            if expected_updated_at is not None:
                members, _ = _locked_members(conn, ctx, project_id, ctx.principal_id)
                AuthorizationResolver.require_project_permission(
                    ctx, project_tenant_id=ctx.tenant_id, membership=members.get(ctx.principal_id),
                    permission=ProjectPermission.MANAGE_RESOURCES,
                )
            row = conn.execute(text(f"""
                UPDATE identity.projects SET {', '.join(sets)} WHERE {where} RETURNING *
            """), params).mappings().first()
        return record(Project, row) if row else None

    def delete_project(self, ctx: TenantContext, project_id: str) -> bool:
        return self._db.execute(ctx, "DELETE FROM identity.projects WHERE project_id = :pid", pid=project_id) > 0

    def list_project_members(self, ctx: TenantContext, project_id: str) -> list[ProjectMember]:
        rows = self._db.rows(ctx, """
            SELECT m.*, u.display_name, u.email
            FROM identity.project_members m JOIN identity.users u USING (principal_id)
            WHERE m.project_id = :pid
            ORDER BY m.created_at
        """, pid=project_id)
        return [record(ProjectMember, r, role=ProjectRole(r["role"])) for r in rows]

    def get_project_member(self, ctx: TenantContext, project_id: str, principal_id: str) -> ProjectMember | None:
        row = self._db.row(ctx, """
            SELECT * FROM identity.project_members WHERE project_id = :pid AND principal_id = :uid
        """, pid=project_id, uid=principal_id)
        return record(ProjectMember, row, role=ProjectRole(row["role"])) if row else None

    def save_project_member(
        self, ctx: TenantContext, member: ProjectMember, *, update_only: bool,
    ) -> tuple[ProjectMember, ProjectRole | None]:
        if member.tenant_id != ctx.tenant_id:
            raise AuthorizationError("Invalid project tenant")
        with self._db.tenant_transaction(ctx) as conn:
            members, in_org = _locked_members(conn, ctx, member.project_id, member.principal_id)
            AuthorizationResolver.require_project_member_change(
                ctx, member.project_id, members, member.principal_id, member.role,
            )
            existing = members.get(member.principal_id)
            if update_only and not existing:
                raise ResourceNotFoundError("Project member not found")
            if not in_org:
                raise ValueError("Principal must belong to this organization first")
            return _write_member(conn, member), existing.role if existing else None

    def remove_project_member(self, ctx: TenantContext, project_id: str, principal_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            members, _ = _locked_members(conn, ctx, project_id, principal_id)
            AuthorizationResolver.require_project_member_change(ctx, project_id, members, principal_id, None)
            if principal_id not in members:
                return False
            conn.execute(text("""
                DELETE FROM identity.project_members WHERE project_id = :pid AND principal_id = :uid
            """), {"pid": project_id, "uid": principal_id})
            group_ids = conn.scalars(text("""
                SELECT g.group_id FROM collab.groups g JOIN collab.group_members m USING (tenant_id, group_id)
                WHERE g.project_id=:pid AND m.principal_id=:uid
            """), {"pid": project_id, "uid": principal_id}).all()
            revoke_group_tasks(conn, ctx, principal_id, group_ids)
            _pause_schedules(conn, members[principal_id], "project_member_removed")
            return True

    def transfer_project_ownership(
        self, ctx: TenantContext, project_id: str, *, to_principal_id: str, keep_former_as_admin: bool,
    ) -> tuple[ProjectMember, ProjectMember]:
        with self._db.tenant_transaction(ctx) as conn:
            members, in_org = _locked_members(conn, ctx, project_id, to_principal_id)
            AuthorizationResolver.require_project_permission(
                ctx, project_tenant_id=ctx.tenant_id, membership=members.get(ctx.principal_id),
                permission=ProjectPermission.TRANSFER_OWNERSHIP,
            )
            if to_principal_id == ctx.principal_id or not in_org:
                raise ValueError("Transfer ownership to another member of this organization")
            previous = ProjectRole.PROJECT_ADMIN if keep_former_as_admin else ProjectRole.EDITOR
            return (
                _write_member(conn, ProjectMember(project_id, ctx.tenant_id, to_principal_id, ProjectRole.PROJECT_OWNER)),
                _write_member(conn, ProjectMember(project_id, ctx.tenant_id, ctx.principal_id, previous)),
            )

    def governance_reassign_project_owner(
        self, ctx: TenantContext, project_id: str, new_owner_principal_id: str,
    ) -> ProjectMember:
        with self._db.tenant_transaction(ctx) as conn:
            _, in_org = _locked_members(conn, ctx, project_id, new_owner_principal_id)
            AuthorizationResolver.require_org_permission(ctx, OrgPermission.GOVERN_PROJECTS)
            if not in_org:
                raise ValueError("Owner must belong to this organization")
            member = ProjectMember(project_id, ctx.tenant_id, new_owner_principal_id, ProjectRole.PROJECT_OWNER)
            return _write_member(conn, member)
