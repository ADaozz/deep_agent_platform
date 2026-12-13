"""PostgreSQL 17 RLS-backed repository adapters implementing Domain Ports."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.credentials import (
    CredentialGrant,
    CredentialMetadata,
    CredentialPermission,
    CredentialScope,
    CredentialType,
)
from packages.platform_core.domain.identity import Principal
from packages.platform_core.domain.tenancy import (
    Membership,
    Project,
    ProjectMember,
    ProjectRole,
    Tenant,
    TenantContext,
    TenantRole,
    Workspace,
    WorkspaceKind,
)


class PostgresPrincipalRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def get_by_subject(self, oidc_subject: str) -> Principal | None:
        with self._db.unscoped_transaction() as conn:
            row = conn.execute(
                text(
                    "SELECT principal_id, oidc_subject, email, display_name, is_active, created_at "
                    "FROM identity.users WHERE oidc_subject = :sub"
                ),
                {"sub": oidc_subject},
            ).mappings().first()
        return self._to_entity(row) if row else None

    def get_by_id(self, principal_id: str) -> Principal | None:
        with self._db.unscoped_transaction() as conn:
            row = conn.execute(
                text(
                    "SELECT principal_id, oidc_subject, email, display_name, is_active, created_at "
                    "FROM identity.users WHERE principal_id = :pid"
                ),
                {"pid": principal_id},
            ).mappings().first()
        return self._to_entity(row) if row else None

    def upsert_principal(self, principal: Principal) -> Principal:
        with self._db.unscoped_transaction() as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO identity.users (principal_id, oidc_subject, email, display_name, is_active)
                    VALUES (:pid, :sub, :email, :name, :active)
                    ON CONFLICT (oidc_subject) DO UPDATE
                        SET email = EXCLUDED.email, display_name = EXCLUDED.display_name
                    RETURNING principal_id, oidc_subject, email, display_name, is_active, created_at
                    """
                ),
                {
                    "pid": principal.principal_id,
                    "sub": principal.oidc_subject,
                    "email": principal.email,
                    "name": principal.display_name,
                    "active": principal.is_active,
                },
            ).mappings().one()
        return self._to_entity(row)

    @staticmethod
    def _to_entity(row: Any) -> Principal:
        return Principal(
            principal_id=row["principal_id"],
            oidc_subject=row["oidc_subject"],
            email=row["email"],
            display_name=row["display_name"],
            is_active=row["is_active"],
            created_at=row["created_at"],
        )


class PostgresTenantRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def create_tenant_with_admin(
        self,
        tenant: Tenant,
        admin_membership: Membership,
        personal_workspace: Workspace,
    ) -> Tenant:
        with self._db.raw_scoped_transaction(
            tenant_id=tenant.tenant_id,
            principal_id=admin_membership.principal_id,
        ) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO identity.tenants (tenant_id, slug, name, status)
                    VALUES (:tid, :slug, :name, :status)
                    RETURNING tenant_id, slug, name, status, created_at
                    """
                ),
                {"tid": tenant.tenant_id, "slug": tenant.slug, "name": tenant.name, "status": tenant.status},
            ).mappings().one()
            conn.execute(
                text(
                    """
                    INSERT INTO identity.memberships (tenant_id, principal_id, role)
                    VALUES (:tid, :pid, :role)
                    """
                ),
                {
                    "tid": admin_membership.tenant_id,
                    "pid": admin_membership.principal_id,
                    "role": admin_membership.role.value,
                },
            )
            conn.execute(
                text(
                    """
                    INSERT INTO identity.workspaces (workspace_id, tenant_id, name, kind, owner_principal_id)
                    VALUES (:wid, :tid, :name, :kind, :owner)
                    """
                ),
                {
                    "wid": personal_workspace.workspace_id,
                    "tid": personal_workspace.tenant_id,
                    "name": personal_workspace.name,
                    "kind": personal_workspace.kind.value,
                    "owner": personal_workspace.owner_principal_id,
                },
            )
        return Tenant(
            tenant_id=row["tenant_id"],
            slug=row["slug"],
            name=row["name"],
            status=row["status"],
            created_at=row["created_at"],
        )

    def get_tenant(self, ctx: TenantContext) -> Tenant | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text("SELECT tenant_id, slug, name, status, created_at FROM identity.tenants WHERE tenant_id = :tid"),
                {"tid": ctx.tenant_id},
            ).mappings().first()
        if not row:
            return None
        return Tenant(
            tenant_id=row["tenant_id"],
            slug=row["slug"],
            name=row["name"],
            status=row["status"],
            created_at=row["created_at"],
        )

    def list_memberships_for_principal(self, principal_id: str) -> list[Membership]:
        with self._db.principal_transaction(principal_id) as conn:
            rows = conn.execute(
                text(
                    "SELECT tenant_id, principal_id, role, created_at "
                    "FROM identity.memberships WHERE principal_id = :pid ORDER BY created_at"
                ),
                {"pid": principal_id},
            ).mappings().all()
        return [
            Membership(
                tenant_id=r["tenant_id"],
                principal_id=r["principal_id"],
                role=TenantRole(r["role"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def get_membership(self, tenant_id: str, principal_id: str) -> Membership | None:
        with self._db.principal_transaction(principal_id) as conn:
            row = conn.execute(
                text(
                    "SELECT tenant_id, principal_id, role, created_at "
                    "FROM identity.memberships WHERE tenant_id = :tid AND principal_id = :pid"
                ),
                {"tid": tenant_id, "pid": principal_id},
            ).mappings().first()
        if not row:
            return None
        return Membership(
            tenant_id=row["tenant_id"],
            principal_id=row["principal_id"],
            role=TenantRole(row["role"]),
            created_at=row["created_at"],
        )

    def add_membership(
        self,
        ctx: TenantContext,
        membership: Membership,
        personal_workspace: Workspace,
    ) -> Membership:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO identity.memberships (tenant_id, principal_id, role)
                    VALUES (:tid, :pid, :role)
                    ON CONFLICT (tenant_id, principal_id) DO UPDATE SET role = EXCLUDED.role
                    RETURNING tenant_id, principal_id, role, created_at
                    """
                ),
                {"tid": membership.tenant_id, "pid": membership.principal_id, "role": membership.role.value},
            ).mappings().one()
            conn.execute(
                text(
                    """
                    INSERT INTO identity.workspaces (workspace_id, tenant_id, name, kind, owner_principal_id)
                    VALUES (:wid, :tid, :name, :kind, :owner)
                    """
                ),
                {
                    "wid": personal_workspace.workspace_id,
                    "tid": personal_workspace.tenant_id,
                    "name": personal_workspace.name,
                    "kind": personal_workspace.kind.value,
                    "owner": personal_workspace.owner_principal_id,
                },
            )
        return Membership(
            tenant_id=row["tenant_id"],
            principal_id=row["principal_id"],
            role=TenantRole(row["role"]),
            created_at=row["created_at"],
        )

    def list_members(self, ctx: TenantContext) -> list[Membership]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text("SELECT tenant_id, principal_id, role, created_at FROM identity.memberships ORDER BY created_at")
            ).mappings().all()
        return [
            Membership(
                tenant_id=r["tenant_id"],
                principal_id=r["principal_id"],
                role=TenantRole(r["role"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def remove_membership(self, ctx: TenantContext, target_principal_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            conn.execute(
                text("DELETE FROM identity.project_members WHERE principal_id = :pid"),
                {"pid": target_principal_id},
            )
            conn.execute(
                text(
                    "UPDATE capability.connector_connections "
                    "SET status = 'revoked', revoked_at = NOW(), updated_at = NOW() "
                    "WHERE principal_id = :pid AND revoked_at IS NULL"
                ),
                {"pid": target_principal_id},
            )
            conn.execute(
                text(
                    "UPDATE capability.connector_grants "
                    "SET revoked_at = NOW() "
                    "WHERE principal_id = :pid AND revoked_at IS NULL"
                ),
                {"pid": target_principal_id},
            )
            res = conn.execute(
                text("DELETE FROM identity.memberships WHERE principal_id = :pid"),
                {"pid": target_principal_id},
            )
            return res.rowcount > 0


class PostgresWorkspaceRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def create_workspace(self, ctx: TenantContext, workspace: Workspace) -> Workspace:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO identity.workspaces (workspace_id, tenant_id, name, kind, owner_principal_id)
                    VALUES (:wid, :tid, :name, :kind, :owner)
                    RETURNING workspace_id, tenant_id, name, kind, owner_principal_id, created_at
                    """
                ),
                {
                    "wid": workspace.workspace_id,
                    "tid": workspace.tenant_id,
                    "name": workspace.name,
                    "kind": workspace.kind.value,
                    "owner": workspace.owner_principal_id,
                },
            ).mappings().one()
        return self._to_entity(row)

    def get_workspace(self, ctx: TenantContext, workspace_id: str) -> Workspace | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    "SELECT workspace_id, tenant_id, name, kind, owner_principal_id, created_at "
                    "FROM identity.workspaces WHERE workspace_id = :wid"
                ),
                {"wid": workspace_id},
            ).mappings().first()
        return self._to_entity(row) if row else None

    def list_workspaces(self, ctx: TenantContext) -> list[Workspace]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    "SELECT workspace_id, tenant_id, name, kind, owner_principal_id, created_at "
                    "FROM identity.workspaces ORDER BY created_at"
                )
            ).mappings().all()
        return [self._to_entity(r) for r in rows]

    @staticmethod
    def _to_entity(row: Any) -> Workspace:
        return Workspace(
            workspace_id=row["workspace_id"],
            tenant_id=row["tenant_id"],
            name=row["name"],
            kind=WorkspaceKind(row["kind"]),
            owner_principal_id=row["owner_principal_id"],
            created_at=row["created_at"],
        )


class PostgresProjectRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def create_project(self, ctx: TenantContext, project: Project, creator_member: ProjectMember) -> Project:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO identity.projects (project_id, tenant_id, workspace_id, name, description)
                    VALUES (:pid, :tid, :wid, :name, :desc)
                    RETURNING project_id, tenant_id, workspace_id, name, description, archived, created_at
                    """
                ),
                {
                    "pid": project.project_id,
                    "tid": project.tenant_id,
                    "wid": project.workspace_id,
                    "name": project.name,
                    "desc": project.description,
                },
            ).mappings().one()
            conn.execute(
                text(
                    """
                    INSERT INTO identity.project_members (project_id, tenant_id, principal_id, role)
                    VALUES (:pid, :tid, :uid, :role)
                    """
                ),
                {
                    "pid": creator_member.project_id,
                    "tid": creator_member.tenant_id,
                    "uid": creator_member.principal_id,
                    "role": creator_member.role.value,
                },
            )
        return self._to_entity(row)

    def get_project(self, ctx: TenantContext, project_id: str) -> Project | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    "SELECT project_id, tenant_id, workspace_id, name, description, archived, created_at "
                    "FROM identity.projects WHERE project_id = :pid"
                ),
                {"pid": project_id},
            ).mappings().first()
        return self._to_entity(row) if row else None

    def list_projects(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        include_archived: bool = False,
    ) -> list[Project]:
        archive_filter = "" if include_archived else " AND archived = false"
        with self._db.tenant_transaction(ctx) as conn:
            if workspace_id is not None:
                rows = conn.execute(
                    text(
                        "SELECT project_id, tenant_id, workspace_id, name, description, archived, created_at "
                        f"FROM identity.projects WHERE workspace_id = :wid{archive_filter} ORDER BY created_at"
                    ),
                    {"wid": workspace_id},
                ).mappings().all()
            else:
                where_sql = "" if include_archived else "WHERE archived = false "
                rows = conn.execute(
                    text(
                        "SELECT project_id, tenant_id, workspace_id, name, description, archived, created_at "
                        f"FROM identity.projects {where_sql}ORDER BY created_at"
                    )
                ).mappings().all()
        return [self._to_entity(r) for r in rows]

    def update_project(
        self,
        ctx: TenantContext,
        project_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
        archived: bool | None = None,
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
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"UPDATE identity.projects SET {', '.join(sets)} "
                    "WHERE project_id = :pid "
                    "RETURNING project_id, tenant_id, workspace_id, name, description, archived, created_at"
                ),
                params,
            ).mappings().first()
        return self._to_entity(row) if row else None

    def list_project_members(self, ctx: TenantContext, project_id: str) -> list[ProjectMember]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    "SELECT project_id, tenant_id, principal_id, role, created_at "
                    "FROM identity.project_members WHERE project_id = :pid ORDER BY created_at"
                ),
                {"pid": project_id},
            ).mappings().all()
        return [
            ProjectMember(
                project_id=r["project_id"],
                tenant_id=r["tenant_id"],
                principal_id=r["principal_id"],
                role=ProjectRole(r["role"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    def remove_project_member(self, ctx: TenantContext, project_id: str, principal_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text("DELETE FROM identity.project_members WHERE project_id = :pid AND principal_id = :uid"),
                {"pid": project_id, "uid": principal_id},
            )
            return res.rowcount > 0

    def get_project_member(self, ctx: TenantContext, project_id: str, principal_id: str) -> ProjectMember | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    "SELECT project_id, tenant_id, principal_id, role, created_at "
                    "FROM identity.project_members WHERE project_id = :pid AND principal_id = :uid"
                ),
                {"pid": project_id, "uid": principal_id},
            ).mappings().first()
        if not row:
            return None
        return ProjectMember(
            project_id=row["project_id"],
            tenant_id=row["tenant_id"],
            principal_id=row["principal_id"],
            role=ProjectRole(row["role"]),
            created_at=row["created_at"],
        )

    def add_project_member(self, ctx: TenantContext, member: ProjectMember) -> ProjectMember:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO identity.project_members (project_id, tenant_id, principal_id, role)
                    VALUES (:pid, :tid, :uid, :role)
                    ON CONFLICT (project_id, principal_id) DO UPDATE SET role = EXCLUDED.role
                    RETURNING project_id, tenant_id, principal_id, role, created_at
                    """
                ),
                {
                    "pid": member.project_id,
                    "tid": member.tenant_id,
                    "uid": member.principal_id,
                    "role": member.role.value,
                },
            ).mappings().one()
        return ProjectMember(
            project_id=row["project_id"],
            tenant_id=row["tenant_id"],
            principal_id=row["principal_id"],
            role=ProjectRole(row["role"]),
            created_at=row["created_at"],
        )

    @staticmethod
    def _to_entity(row: Any) -> Project:
        return Project(
            project_id=row["project_id"],
            tenant_id=row["tenant_id"],
            workspace_id=row["workspace_id"],
            name=row["name"],
            description=row["description"],
            archived=bool(row.get("archived", False)),
            created_at=row["created_at"],
        )


class PostgresCredentialRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    _CRED_COLS = (
        "credential_id, tenant_id, owner_principal_id, name, "
        "credential_type, scope, vault_path, project_id, version, rotated_at, revoked_at, created_at, updated_at"
    )

    def create_credential(self, ctx: TenantContext, metadata: CredentialMetadata) -> CredentialMetadata:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"""
                    INSERT INTO capability.credentials (
                        credential_id, tenant_id, owner_principal_id, name,
                        credential_type, scope, vault_path, project_id
                    )
                    VALUES (:cid, :tid, :owner, :name, :ctype, :scope, :vpath, :pid)
                    RETURNING {self._CRED_COLS}
                    """
                ),
                {
                    "cid": metadata.credential_id,
                    "tid": metadata.tenant_id,
                    "owner": metadata.owner_principal_id,
                    "name": metadata.name,
                    "ctype": metadata.credential_type.value,
                    "scope": metadata.scope.value,
                    "vpath": metadata.vault_path,
                    "pid": metadata.project_id,
                },
            ).mappings().one()
        return self._to_entity(row)

    def get_credential(self, ctx: TenantContext, credential_id: str) -> CredentialMetadata | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(f"SELECT {self._CRED_COLS} FROM capability.credentials WHERE credential_id = :cid"),
                {"cid": credential_id},
            ).mappings().first()
        return self._to_entity(row) if row else None

    def list_credentials(self, ctx: TenantContext) -> list[CredentialMetadata]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(f"SELECT {self._CRED_COLS} FROM capability.credentials ORDER BY created_at DESC")
            ).mappings().all()
        return [self._to_entity(r) for r in rows]

    def mark_rotated(self, ctx: TenantContext, credential_id: str) -> CredentialMetadata | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"""
                    UPDATE capability.credentials
                    SET version = version + 1, rotated_at = NOW(), updated_at = NOW()
                    WHERE credential_id = :cid AND revoked_at IS NULL
                    RETURNING {self._CRED_COLS}
                    """
                ),
                {"cid": credential_id},
            ).mappings().first()
        return self._to_entity(row) if row else None

    def revoke_credential(self, ctx: TenantContext, credential_id: str) -> CredentialMetadata | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    f"""
                    UPDATE capability.credentials
                    SET revoked_at = NOW(), updated_at = NOW()
                    WHERE credential_id = :cid
                    RETURNING {self._CRED_COLS}
                    """
                ),
                {"cid": credential_id},
            ).mappings().first()
        return self._to_entity(row) if row else None

    def delete_grant(self, ctx: TenantContext, credential_id: str, grantee_principal_id: str) -> bool:
        with self._db.tenant_transaction(ctx) as conn:
            res = conn.execute(
                text(
                    "DELETE FROM capability.credential_grants "
                    "WHERE credential_id = :cid AND grantee_principal_id = :grantee"
                ),
                {"cid": credential_id, "grantee": grantee_principal_id},
            )
            return int(res.rowcount or 0) > 0

    def upsert_grant(self, ctx: TenantContext, grant: CredentialGrant) -> CredentialGrant:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO capability.credential_grants (
                        grant_id, tenant_id, credential_id, grantee_principal_id, permissions
                    )
                    VALUES (:gid, :tid, :cid, :grantee, :perms)
                    ON CONFLICT (credential_id, grantee_principal_id)
                    DO UPDATE SET permissions = EXCLUDED.permissions
                    RETURNING grant_id, tenant_id, credential_id, grantee_principal_id, permissions, created_at
                    """
                ),
                {
                    "gid": grant.grant_id,
                    "tid": grant.tenant_id,
                    "cid": grant.credential_id,
                    "grantee": grant.grantee_principal_id,
                    "perms": sorted(p.value for p in grant.permissions),
                },
            ).mappings().one()
        return CredentialGrant(
            grant_id=row["grant_id"],
            tenant_id=row["tenant_id"],
            credential_id=row["credential_id"],
            grantee_principal_id=row["grantee_principal_id"],
            permissions=frozenset(CredentialPermission(p) for p in row["permissions"]),
            created_at=row["created_at"],
        )

    def list_grants(self, ctx: TenantContext, credential_id: str) -> list[CredentialGrant]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    "SELECT grant_id, tenant_id, credential_id, grantee_principal_id, permissions, created_at "
                    "FROM capability.credential_grants WHERE credential_id = :cid"
                ),
                {"cid": credential_id},
            ).mappings().all()
        return [
            CredentialGrant(
                grant_id=r["grant_id"],
                tenant_id=r["tenant_id"],
                credential_id=r["credential_id"],
                grantee_principal_id=r["grantee_principal_id"],
                permissions=frozenset(CredentialPermission(p) for p in r["permissions"]),
                created_at=r["created_at"],
            )
            for r in rows
        ]

    @staticmethod
    def _to_entity(row: Any) -> CredentialMetadata:
        return CredentialMetadata(
            credential_id=row["credential_id"],
            tenant_id=row["tenant_id"],
            owner_principal_id=row["owner_principal_id"],
            name=row["name"],
            credential_type=CredentialType(row["credential_type"]),
            scope=CredentialScope(row["scope"]),
            vault_path=row["vault_path"],
            project_id=row["project_id"],
            version=int(row.get("version", 1)),
            rotated_at=row.get("rotated_at"),
            revoked_at=row["revoked_at"],
            created_at=row["created_at"],
            updated_at=row.get("updated_at") or row["created_at"],
        )


class PostgresAuditRepository:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def append(self, ctx: TenantContext, event: AuditEvent) -> None:
        with self._db.tenant_transaction(ctx) as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO audit.audit_events (
                        audit_id, tenant_id, principal_id, action,
                        resource_type, resource_id, outcome, metadata
                    )
                    VALUES (:aid, :tid, :pid, :action, :rtype, :rid, :outcome, CAST(:meta AS jsonb))
                    """
                ),
                {
                    "aid": event.audit_id,
                    "tid": event.tenant_id,
                    "pid": event.principal_id,
                    "action": event.action,
                    "rtype": event.resource_type,
                    "rid": event.resource_id,
                    "outcome": event.outcome.value,
                    "meta": json.dumps(dict(event.metadata), ensure_ascii=False, default=str),
                },
            )

    def list_events(self, ctx: TenantContext, *, limit: int = 100) -> list[AuditEvent]:
        with self._db.tenant_transaction(ctx) as conn:
            rows = conn.execute(
                text(
                    "SELECT audit_id, tenant_id, principal_id, action, resource_type, resource_id, "
                    "outcome, metadata, created_at "
                    "FROM audit.audit_events ORDER BY created_at DESC LIMIT :lim"
                ),
                {"lim": limit},
            ).mappings().all()
        return [
            AuditEvent(
                audit_id=r["audit_id"],
                tenant_id=r["tenant_id"],
                principal_id=r["principal_id"],
                action=r["action"],
                resource_type=r["resource_type"],
                resource_id=r["resource_id"],
                outcome=AuditOutcome(r["outcome"]),
                metadata=dict(r["metadata"] or {}),
                created_at=r["created_at"],
            )
            for r in rows
        ]


class PostgresRuntimeThreadRegistry:
    def __init__(self, db: PostgresDatabase) -> None:
        self._db = db

    def register_thread(
        self,
        ctx: TenantContext,
        *,
        runtime_thread_id: str,
        scoped_thread_key: str,
        visibility: str = "private",
    ) -> None:
        with self._db.tenant_transaction(ctx) as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO runtime.runtime_threads (
                        runtime_thread_id, tenant_id, principal_id, scoped_thread_key, visibility
                    )
                    VALUES (:rtid, :tid, :pid, :skey, :vis)
                    ON CONFLICT DO NOTHING
                    """
                ),
                {
                    "rtid": runtime_thread_id,
                    "tid": ctx.tenant_id,
                    "pid": ctx.principal_id,
                    "skey": scoped_thread_key,
                    "vis": visibility,
                },
            )

    def resolve_scoped_thread_key(self, ctx: TenantContext, runtime_thread_id: str) -> str | None:
        with self._db.tenant_transaction(ctx) as conn:
            row = conn.execute(
                text(
                    "SELECT scoped_thread_key FROM runtime.runtime_threads WHERE runtime_thread_id = :rtid"
                ),
                {"rtid": runtime_thread_id},
            ).first()
        return str(row[0]) if row else None
