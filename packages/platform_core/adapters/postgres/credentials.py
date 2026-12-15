"""Tenant-scoped PostgreSQL persistence for credentials."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text

from packages.platform_core.adapters.postgres.db import PostgresRepository
from packages.platform_core.adapters.postgres.records import record
from packages.platform_core.domain.credentials import (
    CredentialGrant,
    CredentialMetadata,
    CredentialPermission,
    CredentialScope,
    CredentialType,
)
from packages.platform_core.domain.tenancy import (
    TenantContext,
)


class PostgresCredentialRepository(PostgresRepository):
    _CRED_COLS = (
        "credential_id, tenant_id, owner_principal_id, name, "
        "credential_type, scope, vault_path, project_id, version, rotated_at, revoked_at, created_at, updated_at"
    )

    def create_credential(self, ctx: TenantContext, metadata: CredentialMetadata) -> CredentialMetadata:
        row = self._db.required_row(ctx, f"""
            INSERT INTO capability.credentials (
                credential_id, tenant_id, owner_principal_id, name,
                credential_type, scope, vault_path, project_id
            )
            VALUES (:cid, :tid, :owner, :name, :ctype, :scope, :vpath, :pid)
            RETURNING {self._CRED_COLS}
        """,
            cid=metadata.credential_id,
            tid=metadata.tenant_id,
            owner=metadata.owner_principal_id,
            name=metadata.name,
            ctype=metadata.credential_type.value,
            scope=metadata.scope.value,
            vpath=metadata.vault_path,
            pid=metadata.project_id,
        )
        return self._to_entity(row)

    def get_credential(self, ctx: TenantContext, credential_id: str) -> CredentialMetadata | None:
        row = self._db.row(
            ctx, f"SELECT {self._CRED_COLS} FROM capability.credentials WHERE credential_id = :cid",
            cid=credential_id,
        )
        return self._to_entity(row) if row else None

    def list_credentials(self, ctx: TenantContext) -> list[CredentialMetadata]:
        rows = self._db.rows(ctx, f"SELECT {self._CRED_COLS} FROM capability.credentials ORDER BY created_at DESC")
        return [self._to_entity(r) for r in rows]

    def mark_rotated(self, ctx: TenantContext, credential_id: str) -> CredentialMetadata | None:
        row = self._db.row(ctx, f"""
            UPDATE capability.credentials
            SET version = version + 1, rotated_at = NOW(), updated_at = NOW()
            WHERE credential_id = :cid AND revoked_at IS NULL
            RETURNING {self._CRED_COLS}
        """, cid=credential_id)
        return self._to_entity(row) if row else None

    def revoke_credential(self, ctx: TenantContext, credential_id: str) -> CredentialMetadata | None:
        row = self._db.row(ctx, f"""
            UPDATE capability.credentials
            SET revoked_at = NOW(), updated_at = NOW()
            WHERE credential_id = :cid
            RETURNING {self._CRED_COLS}
        """, cid=credential_id)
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
        row = self._db.required_row(ctx, """
            INSERT INTO capability.credential_grants (
                grant_id, tenant_id, credential_id, grantee_principal_id, permissions
            )
            VALUES (:gid, :tid, :cid, :grantee, :perms)
            ON CONFLICT (credential_id, grantee_principal_id)
            DO UPDATE SET permissions = EXCLUDED.permissions
            RETURNING grant_id, tenant_id, credential_id, grantee_principal_id, permissions, created_at
        """,
            gid=grant.grant_id,
            tid=grant.tenant_id,
            cid=grant.credential_id,
            grantee=grant.grantee_principal_id,
            perms=sorted(p.value for p in grant.permissions),
        )
        return CredentialGrant(
            grant_id=row["grant_id"],
            tenant_id=row["tenant_id"],
            credential_id=row["credential_id"],
            grantee_principal_id=row["grantee_principal_id"],
            permissions=frozenset(CredentialPermission(p) for p in row["permissions"]),
            created_at=row["created_at"],
        )

    def list_grants(self, ctx: TenantContext, credential_id: str) -> list[CredentialGrant]:
        rows = self._db.rows(ctx, """
            SELECT grant_id, tenant_id, credential_id, grantee_principal_id, permissions, created_at
            FROM capability.credential_grants
            WHERE credential_id = :cid
        """, cid=credential_id)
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
        return record(
            CredentialMetadata, row,
            credential_type=CredentialType(row["credential_type"]),
            scope=CredentialScope(row["scope"]),
            version=int(row.get("version", 1)),
            updated_at=row.get("updated_at") or row["created_at"],
        )
