"""Base Library & ChatGPT-style Attachment application service."""

from __future__ import annotations

import hashlib
import mimetypes
import re
import uuid
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryFile
from typing import BinaryIO

from packages.platform_core.domain.audit import AuditEvent, AuditOutcome
from packages.platform_core.domain.conversations import FileAttachmentRef, StoredFile
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.ports import (
    AuditRepository,
    FileRepository,
    ObjectStoragePort,
    WorkspaceRepository,
)
from packages.platform_core.domain.rbac import authorize_workspace_access
from packages.platform_core.domain.tenancy import TenantContext, TenantRole, Workspace, WorkspaceKind

DEFAULT_UPLOAD_MIB = 512
_UNSAFE_FILENAME_CHARS = re.compile(r"[^\w.\-\u4e00-\u9fff ]+", re.UNICODE)


def sanitize_filename(raw_name: str) -> str:
    base = Path(raw_name.replace("\\", "/")).name.strip()
    if not base or base in {".", ".."} or "\x00" in base:
        raise ValueError("Invalid filename")
    cleaned = _UNSAFE_FILENAME_CHARS.sub("_", base).strip(" .")
    if not cleaned:
        raise ValueError("Invalid filename")
    return cleaned[:180]


class LibraryFileService:
    """Manages tenant/workspace Base Library files shared with Chat Attachments."""

    def __init__(
        self,
        *,
        files: FileRepository,
        storage: ObjectStoragePort,
        workspaces: WorkspaceRepository,
        audits: AuditRepository,
        upload_limit_mib: int = DEFAULT_UPLOAD_MIB,
    ) -> None:
        self.max_upload_bytes = upload_limit_mib * 1024**2
        self._files = files
        self._storage = storage
        self._workspaces = workspaces
        self._audits = audits

    def _check_workspace(self, ctx: TenantContext, workspace_id: str, *, write: bool) -> Workspace:
        ws = self._workspaces.get_workspace(ctx, workspace_id)
        if ws is None:
            raise ResourceNotFoundError(f"Workspace '{workspace_id}' not found")
        authorize_workspace_access(ctx, ws, write=write)
        return ws

    def upload_file(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str,
        filename: str,
        data: bytes | BinaryIO,
        content_type: str | None = None,
        source: str = "upload",
        authorized_project_write: bool = False,
    ) -> StoredFile:
        if authorized_project_write and source in {"artifact", "knowledge"}:
            workspace = self._check_workspace(ctx, workspace_id, write=False)
            if workspace.kind is WorkspaceKind.PERSONAL and workspace.owner_principal_id != ctx.principal_id:
                raise AuthorizationError("Cannot write into another user's personal workspace")
        else:
            workspace = self._check_workspace(ctx, workspace_id, write=True)
            if source == "knowledge" and workspace.kind != WorkspaceKind.PERSONAL and not ctx.is_org_admin_or_owner:
                raise AuthorizationError("Private knowledge requires a personal workspace")
        if isinstance(data, bytes):
            size = len(data)
            digest = hashlib.sha256(data).hexdigest()
        else:
            data.seek(0, 2)
            size = data.tell()
            if size > self.max_upload_bytes:
                raise ValueError("File exceeds configured upload limit")
            data.seek(0)
            digest = hashlib.file_digest(data, "sha256").hexdigest()
            data.seek(0)
        if not size or size > self.max_upload_bytes:
            raise ValueError("Invalid file size")

        safe_name = sanitize_filename(filename)
        guessed_ct, _ = mimetypes.guess_type(safe_name)
        resolved_ct = (content_type or guessed_ct or "application/octet-stream").split(";")[0].strip()
        file_id = f"fil_{uuid.uuid4().hex[:20]}"
        object_key = f"tenants/{ctx.tenant_id}/workspaces/{workspace_id}/library/{file_id}/{safe_name}"

        if isinstance(data, bytes):
            self._storage.put_object(object_key, data, content_type=resolved_ct)
        else:
            self._storage.upload_stream(object_key, data, content_type=resolved_ct)
        record = StoredFile(
            file_id=file_id,
            tenant_id=ctx.tenant_id,
            workspace_id=workspace_id,
            owner_principal_id=ctx.principal_id,
            filename=safe_name,
            content_type=resolved_ct,
            size_bytes=size,
            sha256=digest,
            object_key=object_key,
            source=source,
        )
        created = self._files.create_file(ctx, record)
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action="library.upload",
                resource_type="file",
                resource_id=created.file_id,
                outcome=AuditOutcome.ALLOW,
                metadata={"filename": safe_name, "size_bytes": size, "source": source},
            ),
        )
        return created

    def list_files(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        query: str | None = None,
        limit: int = 100,
    ) -> list[StoredFile]:
        if workspace_id is not None:
            self._check_workspace(ctx, workspace_id, write=False)
        return self._files.list_files(ctx, workspace_id=workspace_id, query=query, limit=limit)

    def list_project_file_ids(self, ctx: TenantContext, project_id: str, *, limit: int = 30) -> list[str]:
        if hasattr(self._files, "list_project_file_ids"):
            return self._files.list_project_file_ids(ctx, project_id, limit=limit)
        return []

    def get_file(self, ctx: TenantContext, file_id: str) -> StoredFile:
        item = self._files.get_file(ctx, file_id)
        if item is None or item.status != "ready":
            raise ResourceNotFoundError(f"File '{file_id}' not found")
        self._check_workspace(ctx, item.workspace_id, write=False)
        return item

    @contextmanager
    def open_version(self, ctx: TenantContext, file_id: str):
        item = self.get_file(ctx, file_id)
        with TemporaryFile() as stream:
            self._storage.download_stream(item.object_key, stream)
            stream.seek(0)
            if hashlib.file_digest(stream, "sha256").hexdigest() != item.sha256:
                raise ValueError("File version mismatch")
            stream.seek(0)
            yield item, stream

    def download_file(self, ctx: TenantContext, file_id: str) -> tuple[StoredFile, bytes]:
        item = self.get_file(ctx, file_id)
        data = self._storage.get_object(item.object_key)
        return item, data

    def delete_file(self, ctx: TenantContext, file_id: str) -> None:
        item = self.get_file(ctx, file_id)
        self._check_workspace(ctx, item.workspace_id, write=True)
        if item.owner_principal_id != ctx.principal_id:
            self._check_workspace(ctx, item.workspace_id, write=True)
        self._storage.delete_object(item.object_key)
        self._files.mark_deleted(ctx, item.file_id)
        self._audits.append(
            ctx,
            AuditEvent(
                audit_id=f"aud_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                principal_id=ctx.principal_id,
                action="library.delete",
                resource_type="file",
                resource_id=item.file_id,
                outcome=AuditOutcome.ALLOW,
            ),
        )

    def restore_snapshot(self, ctx: TenantContext, root: Path, snapshot: Mapping[str, str]) -> None:
        """Restore into a new, unpublished branch only. Never read another branch's live workspace."""
        for relative, file_id in snapshot.items():
            path = Path(relative)
            if not path.is_relative_to("files") or ".." in path.parts or len(path.parts) < 2:
                raise ValueError("Invalid file snapshot")
            item, data = self.download_file(ctx, file_id)
            if hashlib.sha256(data).hexdigest() != item.sha256:
                raise ValueError("File version mismatch")
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as output:
                output.write(data)

    def apply_snapshot(self, ctx: TenantContext, root: Path, snapshot: Mapping[str, str]) -> None:
        """Apply a converged file snapshot to an existing branch workspace (overwriting changed files safely)."""
        validated: list[tuple[Path, bytes]] = []
        for relative, file_id in snapshot.items():
            path = Path(relative)
            if not path.is_relative_to("files") or ".." in path.parts or len(path.parts) < 2:
                raise ValueError("Invalid file snapshot")
            item, data = self.download_file(ctx, file_id)
            if hashlib.sha256(data).hexdigest() != item.sha256:
                raise ValueError("File version mismatch")
            validated.append((path, data))
        for path, data in validated:
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)

    def materialize_attachments_to_workspace(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str,
        attachment_ids: Sequence[str],
        sandbox_workspace_root: Path,
    ) -> tuple[tuple[FileAttachmentRef, ...], dict[str, str]]:
        """Copy attached files into `<sandbox_workspace_root>/files/` for immediate Agent access."""
        files_dir = sandbox_workspace_root / "files"
        if files_dir.is_symlink():
            raise ValueError("Invalid workspace files directory")
        files_dir.mkdir(parents=True, exist_ok=True)
        refs: list[FileAttachmentRef] = []
        for fid in attachment_ids:
            item, data = self.download_file(ctx, fid)
            if item.workspace_id != workspace_id:
                # Ensure cross-workspace personal files cannot be pulled into another workspace silently.
                ws = self._workspaces.get_workspace(ctx, item.workspace_id)
                if ws is None:
                    raise AuthorizationError("Unauthorized attachment workspace")
                authorize_workspace_access(ctx, ws, write=False)
            dest = files_dir / item.filename
            if dest.is_symlink():
                raise ValueError("Invalid attachment destination")
            dest.write_bytes(data)
            refs.append(
                FileAttachmentRef(
                    file_id=item.file_id,
                    filename=item.filename,
                    content_type=item.content_type,
                    size_bytes=item.size_bytes,
                )
            )
        baseline_hashes = snapshot_workspace_files_hashes(sandbox_workspace_root)
        return tuple(refs), baseline_hashes


def snapshot_workspace_files_hashes(sandbox_workspace_root: Path) -> dict[str, str]:
    """Compute relative-path -> sha256 snapshot of all regular files under `<workspace>/files/`."""
    files_dir = sandbox_workspace_root / "files"
    if files_dir.is_symlink() or not files_dir.is_dir():
        return {}
    result: dict[str, str] = {}
    for p in sorted(files_dir.rglob("*")):
        if p.is_file() and not p.is_symlink():
            rel = p.relative_to(sandbox_workspace_root).as_posix()
            result[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return result
