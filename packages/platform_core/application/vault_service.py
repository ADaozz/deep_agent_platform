"""Credential Vault application service enforcing OpenBao path isolation, Project RBAC & REVEAL prohibition."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.credentials import (
    CredentialGrant,
    CredentialMetadata,
    CredentialPermission,
    CredentialScope,
    CredentialType,
)
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.ports import (
    AuditRepository,
    CredentialRepository,
    CredentialVaultPort,
)
from packages.platform_core.domain.rbac import (
    AuthorizationResolver,
    authorize_credential_permission,
    require_org_admin,
)
from packages.platform_core.domain.scope import ProjectPermission
from packages.platform_core.domain.tenancy import ProjectMember, TenantContext


class CredentialVaultService:
    """Manages credential metadata in PostgreSQL and encrypted secret payloads in OpenBao."""

    def __init__(
        self,
        *,
        credentials: CredentialRepository,
        vault: CredentialVaultPort,
        audits: AuditRepository,
        tenancy: Any = None,
    ) -> None:
        self._credentials = credentials
        self._vault = vault
        self._audits = audits
        self._tenancy = tenancy

    def set_tenancy(self, tenancy: Any) -> None:
        self._tenancy = tenancy

    def _project_membership(self, ctx: TenantContext, project_id: str | None) -> ProjectMember | None:
        if not project_id or self._tenancy is None:
            return None
        return self._tenancy.get_project_member(ctx, project_id, ctx.principal_id)

    def _audit(
        self,
        ctx: TenantContext,
        *,
        action: str,
        credential_id: str,
        outcome: AuditOutcome,
        metadata: dict[str, object] | None = None,
    ) -> None:
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action=action,
                resource_type="credential",
                resource_id=credential_id,
                outcome=outcome,
                metadata=metadata or {},
            ),
        )

    def create_credential(
        self,
        ctx: TenantContext,
        *,
        name: str,
        credential_type: CredentialType,
        scope: CredentialScope,
        secret_payload: Mapping[str, str],
        project_id: str | None = None,
    ) -> CredentialMetadata:
        if credential_type is CredentialType.BROWSER_SESSION and scope is not CredentialScope.PERSONAL:
            raise AuthorizationError(
                "Browser session credentials are strictly restricted to personal scope "
                "and cannot be shared with organizations or projects"
            )
        if scope is CredentialScope.ORGANIZATION:
            require_org_admin(ctx, action="credential.create_org")
        elif scope is CredentialScope.PROJECT:
            if not project_id or not project_id.strip():
                raise ValueError("Project-scoped credential requires project_id")
            if self._tenancy is not None:
                proj = self._tenancy.get_project(ctx, project_id.strip())
                pm = self._tenancy.get_project_member(ctx, proj.project_id, ctx.principal_id)
                AuthorizationResolver.require_project_permission(
                    ctx,
                    project_tenant_id=proj.tenant_id,
                    membership=pm,
                    permission=ProjectPermission.MANAGE_CREDENTIALS,
                )
        if not secret_payload:
            raise ValueError("Credential secret_payload must not be empty")

        cred_id = f"cred_{uuid.uuid4().hex[:20]}"
        if scope is CredentialScope.PERSONAL:
            vault_path = f"tenants/{ctx.tenant_id}/principals/{ctx.principal_id}/credentials/{cred_id}"
        elif scope is CredentialScope.PROJECT and project_id:
            vault_path = f"tenants/{ctx.tenant_id}/projects/{project_id.strip()}/credentials/{cred_id}"
        else:
            vault_path = f"tenants/{ctx.tenant_id}/credentials/{cred_id}"

        self._vault.put_secret(vault_path, dict(secret_payload))
        meta = CredentialMetadata(
            credential_id=cred_id,
            tenant_id=ctx.tenant_id,
            owner_principal_id=ctx.principal_id,
            name=name.strip(),
            credential_type=credential_type,
            scope=scope,
            vault_path=vault_path,
            project_id=project_id.strip() if project_id and project_id.strip() else None,
        )
        created = self._credentials.create_credential(ctx, meta)
        self._audit(
            ctx,
            action="credential.create",
            credential_id=created.credential_id,
            outcome=AuditOutcome.ALLOW,
            metadata={"scope": scope.value, "type": credential_type.value, "project_id": created.project_id},
        )
        return created

    def grant_permission(
        self,
        ctx: TenantContext,
        *,
        credential_id: str,
        grantee_principal_id: str,
        permissions: frozenset[CredentialPermission],
    ) -> CredentialGrant:
        meta = self._credentials.get_credential(ctx, credential_id)
        if meta is None:
            raise ResourceNotFoundError(f"Credential '{credential_id}' not found")
        if meta.credential_type is CredentialType.BROWSER_SESSION:
            raise AuthorizationError(
                "Personal browser session credentials cannot be granted to other principals"
            )
        grants = self._credentials.list_grants(ctx, credential_id)
        pm = self._project_membership(ctx, meta.project_id)
        authorize_credential_permission(ctx, meta, CredentialPermission.MANAGE, grants, project_membership=pm)
        if CredentialPermission.REVEAL in permissions:
            raise AuthorizationError("Granting REVEAL permission is prohibited by platform policy")
        grant = CredentialGrant(
            grant_id=f"cgr_{uuid.uuid4().hex[:20]}",
            tenant_id=ctx.tenant_id,
            credential_id=credential_id,
            grantee_principal_id=grantee_principal_id,
            permissions=permissions,
        )
        created = self._credentials.upsert_grant(ctx, grant)
        self._audit(
            ctx,
            action="credential.grant",
            credential_id=credential_id,
            outcome=AuditOutcome.ALLOW,
            metadata={
                "grantee": grantee_principal_id,
                "permissions": sorted(p.value for p in permissions),
            },
        )
        return created

    def list_credentials(
        self,
        ctx: TenantContext,
        *,
        scope: CredentialScope | None = None,
        project_id: str | None = None,
    ) -> list[CredentialMetadata]:
        rows = self._credentials.list_credentials(ctx)
        if scope is not None:
            rows = [c for c in rows if c.scope is scope]
        if project_id is not None:
            rows = [c for c in rows if c.project_id == project_id]
        return rows

    def get_credential(self, ctx: TenantContext, credential_id: str) -> CredentialMetadata:
        meta = self._credentials.get_credential(ctx, credential_id)
        if meta is None:
            raise ResourceNotFoundError(f"Credential '{credential_id}' not found")
        return meta

    def list_grants(self, ctx: TenantContext, credential_id: str) -> list[CredentialGrant]:
        meta = self.get_credential(ctx, credential_id)
        grants = self._credentials.list_grants(ctx, credential_id)
        pm = self._project_membership(ctx, meta.project_id)
        authorize_credential_permission(ctx, meta, CredentialPermission.MANAGE, grants, project_membership=pm)
        return grants

    def revoke_grant(self, ctx: TenantContext, credential_id: str, grantee_principal_id: str) -> bool:
        meta = self.get_credential(ctx, credential_id)
        grants = self._credentials.list_grants(ctx, credential_id)
        pm = self._project_membership(ctx, meta.project_id)
        authorize_credential_permission(ctx, meta, CredentialPermission.MANAGE, grants, project_membership=pm)
        deleted = self._credentials.delete_grant(ctx, credential_id, grantee_principal_id)  # type: ignore[attr-defined]
        if deleted:
            self._audit(
                ctx,
                action="credential.grant_revoke",
                credential_id=credential_id,
                outcome=AuditOutcome.ALLOW,
                metadata={"grantee": grantee_principal_id},
            )
        return deleted

    def authorize_binding(self, ctx: TenantContext, credential_id: str) -> CredentialMetadata:
        """Verify caller can bind a credential to a model or connector (requires BIND or USE)."""
        meta = self.get_credential(ctx, credential_id)
        if meta.is_revoked:
            raise AuthorizationError("Cannot bind a revoked credential")
        grants = self._credentials.list_grants(ctx, credential_id)
        pm = self._project_membership(ctx, meta.project_id)
        try:
            authorize_credential_permission(ctx, meta, CredentialPermission.BIND, grants, project_membership=pm)
        except AuthorizationError:
            authorize_credential_permission(ctx, meta, CredentialPermission.USE, grants, project_membership=pm)
        return meta

    def rotate_credential(
        self,
        ctx: TenantContext,
        credential_id: str,
        *,
        secret_payload: Mapping[str, str],
    ) -> CredentialMetadata:
        """Rotate encrypted secret payload in OpenBao without exposing plaintext."""
        if not secret_payload:
            raise ValueError("Credential secret_payload must not be empty")
        meta = self.get_credential(ctx, credential_id)
        if meta.is_revoked:
            raise AuthorizationError("Cannot rotate a revoked credential")
        grants = self._credentials.list_grants(ctx, credential_id)
        pm = self._project_membership(ctx, meta.project_id)
        authorize_credential_permission(ctx, meta, CredentialPermission.MANAGE, grants, project_membership=pm)
        self._vault.put_secret(meta.vault_path, dict(secret_payload))
        rotated = self._credentials.mark_rotated(ctx, credential_id)  # type: ignore[attr-defined]
        assert rotated is not None
        self._audit(
            ctx,
            action="credential.rotate",
            credential_id=credential_id,
            outcome=AuditOutcome.ALLOW,
            metadata={"version": rotated.version},
        )
        return rotated

    def resolve_for_runtime_use(self, ctx: TenantContext, credential_id: str) -> dict[str, str]:
        """Internal runtime SecretBroker resolution (requires live USE; never exposed to HTTP clients)."""
        meta = self._credentials.get_credential(ctx, credential_id)
        if meta is None:
            raise ResourceNotFoundError(f"Credential '{credential_id}' not found")
        grants = self._credentials.list_grants(ctx, credential_id)
        pm = self._project_membership(ctx, meta.project_id)
        try:
            authorize_credential_permission(
                ctx,
                meta,
                CredentialPermission.USE,
                grants,
                project_membership=pm,
                is_runtime_execution=True,
            )
        except AuthorizationError:
            self._audit(ctx, action="credential.use", credential_id=credential_id, outcome=AuditOutcome.DENY)
            raise
        secret = self._vault.get_secret(meta.vault_path)
        if secret is None:
            raise ResourceNotFoundError(f"Vault secret missing for credential '{credential_id}'")
        self._audit(ctx, action="credential.use", credential_id=credential_id, outcome=AuditOutcome.ALLOW)
        return {str(k): str(v) for k, v in secret.items()}

    def reveal_secret(self, ctx: TenantContext, credential_id: str) -> dict[str, str]:
        """Explicitly checks REVEAL permission (denied by default even for USE holders, org_owner, and project_owner)."""
        meta = self._credentials.get_credential(ctx, credential_id)
        if meta is None:
            raise ResourceNotFoundError(f"Credential '{credential_id}' not found")
        grants = self._credentials.list_grants(ctx, credential_id)
        pm = self._project_membership(ctx, meta.project_id)
        try:
            authorize_credential_permission(ctx, meta, CredentialPermission.REVEAL, grants, project_membership=pm)
        except AuthorizationError:
            self._audit(ctx, action="credential.reveal", credential_id=credential_id, outcome=AuditOutcome.DENY)
            raise
        secret = self._vault.get_secret(meta.vault_path)
        if secret is None:
            raise ResourceNotFoundError(f"Vault secret missing for credential '{credential_id}'")
        self._audit(ctx, action="credential.reveal", credential_id=credential_id, outcome=AuditOutcome.ALLOW)
        return {str(k): str(v) for k, v in secret.items()}

    def revoke_credential(self, ctx: TenantContext, credential_id: str) -> CredentialMetadata:
        meta = self._credentials.get_credential(ctx, credential_id)
        if meta is None:
            raise ResourceNotFoundError(f"Credential '{credential_id}' not found")
        grants = self._credentials.list_grants(ctx, credential_id)
        pm = self._project_membership(ctx, meta.project_id)
        authorize_credential_permission(ctx, meta, CredentialPermission.REVOKE, grants, project_membership=pm)
        self._vault.delete_secret(meta.vault_path)
        revoked = self._credentials.revoke_credential(ctx, credential_id)
        assert revoked is not None
        self._audit(ctx, action="credential.revoke", credential_id=credential_id, outcome=AuditOutcome.ALLOW)
        return revoked
