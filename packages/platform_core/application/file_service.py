"""Base Library & ChatGPT-style Attachment application service."""

from __future__ import annotations

import hashlib
import logging
import mimetypes
import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryFile
from typing import Any, BinaryIO

from packages.contracts.runtime import ExecutionCheck, RuntimeScope
from packages.platform_core.application.audit import audit
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.domain.conversations import Conversation, FileAttachmentRef, StoredFile
from packages.platform_core.domain.identity import AuthorizationError, ResourceConflictError, ResourceNotFoundError
from packages.platform_core.domain.ports import (
    AuditRepository,
    FileRepository,
    ObjectStoragePort,
    WorkspaceFilesPort,
)
from packages.platform_core.domain.tenancy import ProjectRole, TenantContext, WorkspaceKind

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
        tenancy: TenancyService,
        workspace: WorkspaceFilesPort,
        audits: AuditRepository,
        upload_limit_mib: int = DEFAULT_UPLOAD_MIB,
        quota_check: Any = None,
        require_conversation: Callable[[TenantContext, str], Conversation] | None = None,
    ) -> None:
        self.max_upload_bytes = upload_limit_mib * 1024**2
        self.workspace = workspace
        self._files = files
        self._storage = storage
        self._tenancy = tenancy
        self._audits = audits
        self._quota_check = quota_check
        self._require_conversation = require_conversation

    def require_artifact_conversation(
        self, ctx: TenantContext, conversation_id: str, workspace_id: str,
    ) -> Conversation:
        """Apply the originating conversation's live access rules to every file version."""
        if self._require_conversation is None:
            raise AuthorizationError("Conversation access unavailable")
        conv = self._require_conversation(ctx, conversation_id)
        if (conv.tenant_id != ctx.tenant_id or conv.owner_principal_id != ctx.principal_id
                or conv.workspace_id != workspace_id or conv.conversation_id != conversation_id):
            raise AuthorizationError("Artifact conversation unavailable")
        return conv

    def store_deliverable(
        self, ctx: TenantContext, *, scope: RuntimeScope, require_active: ExecutionCheck | None,
        filename: str, data: bytes, content_type: str,
    ) -> StoredFile:
        if scope.execution_role == "session_executor":
            conv = self.require_artifact_conversation(ctx, scope.conversation_id, scope.workspace_id)
            if (require_active is None or scope.initiator_principal_id != ctx.principal_id
                    or conv.manager_kind != "group_agent" or conv.manager_agent_id != scope.agent_id
                    or conv.project_id != scope.project_id):
                raise AuthorizationError("Invalid artifact execution scope")
            require_active("write_file")
        else:
            self._tenancy.get_workspace(ctx, scope.workspace_id, write=True)
        return self._store_file(
            ctx, workspace_id=scope.workspace_id, filename=filename, data=data, content_type=content_type, source="artifact",
        )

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
            workspace = self._tenancy.get_workspace(ctx, workspace_id, write=False)
            if workspace.kind is WorkspaceKind.PERSONAL and workspace.owner_principal_id != ctx.principal_id:
                raise AuthorizationError("Cannot write into another user's personal workspace")
        else:
            workspace = self._tenancy.get_workspace(ctx, workspace_id, write=True)
            if source == "knowledge" and workspace.kind != WorkspaceKind.PERSONAL and not ctx.is_org_admin_or_owner:
                raise AuthorizationError("Private knowledge requires a personal workspace")
        return self._store_file(
            ctx, workspace_id=workspace_id, filename=filename, data=data, content_type=content_type, source=source,
        )

    def _store_file(
        self, ctx: TenantContext, *, workspace_id: str, filename: str, data: bytes | BinaryIO,
        content_type: str | None, source: str,
    ) -> StoredFile:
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
        if self._quota_check is not None:
            self._quota_check(ctx, "storage_bytes", additional_bytes=size)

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
        try:
            created = self._files.create_file(ctx, record)
        except Exception:
            try:
                self._storage.delete_object(object_key)
            except Exception as del_exc:  # noqa: BLE001
                logging.getLogger(__name__).warning("Failed to clean orphaned S3 object %s: %s", object_key, del_exc)
            raise
        audit(
            self._audits, ctx, "library.upload", "file", created.file_id,
            metadata={"filename": safe_name, "size_bytes": size, "source": source},
        )
        return created

    def list_files(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        query: str | None = None,
        conversation_id: str | None = None,
        limit: int = 100,
    ) -> list[StoredFile]:
        if workspace_id is not None:
            self._tenancy.get_workspace(ctx, workspace_id, write=False)
        return self._files.list_files(
            ctx,
            workspace_id=workspace_id,
            query=query,
            conversation_id=conversation_id,
            limit=limit,
        )

    def list_participated_file_ids(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
    ) -> set[str]:
        if workspace_id is not None:
            self._tenancy.get_workspace(ctx, workspace_id, write=False)
        return self._files.list_participated_file_ids(ctx, workspace_id=workspace_id)

    def list_project_file_ids(self, ctx: TenantContext, project_id: str, *, limit: int = 30) -> list[str]:
        return self._files.list_project_file_ids(ctx, project_id, limit=limit)

    def list_project_files(self, ctx: TenantContext, project_id: str) -> list[StoredFile]:
        self._tenancy.require_project_access(ctx, project_id)
        return self._files.list_project_files(ctx, project_id)

    def set_project_file(self, ctx: TenantContext, project_id: str, file_id: str, *, attach: bool) -> bool:
        """Return whether an old project lost access and its derived memories need revocation."""
        self._tenancy.require_project_access(ctx, project_id, minimum_role=ProjectRole.EDITOR)
        if not attach:
            return self._files.change_project(ctx, file_id, project_id, None)
        previous = self.get_file(ctx, file_id).project_id
        if previous == project_id:
            return False
        if previous:
            self._tenancy.require_project_access(ctx, previous, minimum_role=ProjectRole.EDITOR)
        if not self._files.change_project(ctx, file_id, previous, project_id):
            raise ResourceConflictError("File changed during project assignment")
        return previous is not None

    def get_file(self, ctx: TenantContext, file_id: str) -> StoredFile:
        item = self._files.get_file(ctx, file_id)
        if item is None or item.status != "ready":
            raise ResourceNotFoundError(f"File '{file_id}' not found")
        if item.source == "artifact":
            # Standalone workflow outputs have no conversation version.
            conversation_id = self._files.artifact_conversation_id(ctx, file_id)
            if conversation_id is not None:
                if item.owner_principal_id != ctx.principal_id:
                    raise ResourceNotFoundError(f"File '{file_id}' not found")
                self.require_artifact_conversation(ctx, conversation_id, item.workspace_id)
                return item
        self._tenancy.get_workspace(ctx, item.workspace_id, write=False)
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
        self._tenancy.get_workspace(ctx, item.workspace_id, write=True)
        # Mark deleted in PostgreSQL first so a DB failure never leaves a ready row pointing at a deleted S3 object.
        self._files.mark_deleted(ctx, item.file_id)
        self._storage.delete_object(item.object_key)
        audit(self._audits, ctx, "library.delete", "file", item.file_id)

    def _verified(self, ctx: TenantContext, file_id: str) -> tuple[StoredFile, bytes]:
        item, data = self.download_file(ctx, file_id)
        if hashlib.sha256(data).hexdigest() != item.sha256:
            raise ValueError("File version mismatch")
        return item, data

    def apply_snapshot(
        self,
        ctx: TenantContext,
        root: Path,
        snapshot: Mapping[str, str],
        *,
        exclusive: bool = False,
        prune_missing: bool = False,
    ) -> None:
        entries = ((path, self._verified(ctx, fid)[1]) for path, fid in snapshot.items())
        self.workspace.write(root, entries, exclusive=exclusive, prune_missing=prune_missing)

    def materialize_attachments_to_workspace(
        self, ctx: TenantContext, *, workspace_id: str, attachment_ids: Sequence[str], sandbox_workspace_root: Path,
    ) -> tuple[tuple[FileAttachmentRef, ...], set[str]]:
        """Keep each attachment distinct. download_file checks access to the source workspace."""
        refs: list[FileAttachmentRef] = []
        names: set[str] = set()

        def entries():
            for fid in dict.fromkeys(attachment_ids):
                item, data = self._verified(ctx, fid)
                filename = item.filename
                index = 1
                while filename in names:
                    index += 1
                    path = Path(item.filename)
                    filename = f"{path.stem} ({index}){path.suffix}"
                names.add(filename)
                refs.append(FileAttachmentRef(item.file_id, filename, item.content_type, item.size_bytes))
                yield f"files/{filename}", data

        if attachment_ids:
            self.workspace.write(sandbox_workspace_root, entries())
        return tuple(refs), self.workspace.paths(sandbox_workspace_root)
