"""Tenant-isolated object storage application service."""

from __future__ import annotations

import uuid
from pathlib import PurePosixPath

from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.ports import AuditRepository, ObjectStoragePort, WorkspaceRepository
from packages.platform_core.domain.rbac import authorize_workspace_access
from packages.platform_core.domain.tenancy import TenantContext


def _sanitize_relative_path(relative_path: str) -> str:
    if not relative_path or "\x00" in relative_path:
        raise ValueError("Invalid object path")
    raw = relative_path.strip().replace("\\", "/")
    if raw.startswith("/"):
        raise AuthorizationError("Absolute object paths are prohibited")
    parts = PurePosixPath(raw).parts
    if not parts or any(p in {"", ".", ".."} for p in parts):
        raise AuthorizationError("Path traversal detected in object path")
    return "/".join(parts)


class TenantStorageService:
    """Enforces workspace authorization and strict tenant key prefixing over ObjectStoragePort."""

    def __init__(
        self,
        *,
        storage: ObjectStoragePort,
        workspaces: WorkspaceRepository,
        audits: AuditRepository,
    ) -> None:
        self._storage = storage
        self._workspaces = workspaces
        self._audits = audits

    def _resolve_object_key(self, ctx: TenantContext, workspace_id: str, relative_path: str, *, write: bool) -> str:
        ws = self._workspaces.get_workspace(ctx, workspace_id)
        if ws is None:
            raise ResourceNotFoundError(f"Workspace '{workspace_id}' not found")
        authorize_workspace_access(ctx, ws, write=write)
        safe_rel = _sanitize_relative_path(relative_path)
        return f"tenants/{ctx.tenant_id}/workspaces/{ws.workspace_id}/{safe_rel}"

    def upload_file(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str,
        relative_path: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> str:
        key = self._resolve_object_key(ctx, workspace_id, relative_path, write=True)
        stored_key = self._storage.put_object(key, data, content_type=content_type)
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action="storage.upload",
                resource_type="object",
                resource_id=stored_key,
                outcome=AuditOutcome.ALLOW,
                metadata={"bytes": len(data), "workspace_id": workspace_id},
            ),
        )
        return stored_key

    def download_file(self, ctx: TenantContext, *, workspace_id: str, relative_path: str) -> bytes:
        key = self._resolve_object_key(ctx, workspace_id, relative_path, write=False)
        data = self._storage.get_object(key)
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action="storage.download",
                resource_type="object",
                resource_id=key,
                outcome=AuditOutcome.ALLOW,
                metadata={"workspace_id": workspace_id},
            ),
        )
        return data
