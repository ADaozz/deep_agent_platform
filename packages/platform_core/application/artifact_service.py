"""Deliverable Artifact versioning, S3 storage, and preview application service."""

from __future__ import annotations

import mimetypes
import uuid
from pathlib import Path

from packages.contracts.runtime import ExecutionCheck, RuntimeScope
from packages.platform_core.application.file_service import LibraryFileService
from packages.platform_core.domain.conversations import Artifact, ArtifactVersion
from packages.platform_core.domain.identity import AuthorizationError, ResourceNotFoundError
from packages.platform_core.domain.ports import (
    ArtifactPreviewPort,
    ArtifactRepository,
    ObjectStoragePort,
)
from packages.platform_core.domain.tenancy import TenantContext


class ArtifactService:
    """Captures deliverables produced under `<workspace>/files/`, versions them, and serves previews."""

    def __init__(
        self,
        *,
        artifacts: ArtifactRepository,
        file_service: LibraryFileService,
        storage: ObjectStoragePort,
        previewer: ArtifactPreviewPort | None = None,
    ) -> None:
        self._artifacts = artifacts
        self._files = file_service
        self._storage = storage
        self._previewer = previewer

    def capture_workspace_deliverables(
        self,
        ctx: TenantContext,
        *,
        scope: RuntimeScope,
        require_active: ExecutionCheck | None,
        baseline_hashes: dict[str, str],
        current_hashes: dict[str, str],
    ) -> list[tuple[Artifact, ArtifactVersion]]:
        """Detect new or modified files in `<workspace>/files/` and persist versioned Artifacts."""
        if scope.tenant_id != ctx.tenant_id or scope.principal_id != ctx.principal_id:
            raise AuthorizationError("Artifact run identity mismatch")
        captured: list[tuple[Artifact, ArtifactVersion]] = []
        for rel_path, digest in current_hashes.items():
            if baseline_hashes.get(rel_path) == digest:
                continue
            raw_bytes = self._files.workspace.read(
                scope.workspace_root, rel_path, digest, limit=self._files.max_upload_bytes,
            )
            if not raw_bytes:
                continue
            filename = Path(rel_path).name
            guessed_ct, _ = mimetypes.guess_type(filename)
            content_type = guessed_ct or "application/octet-stream"

            stored_file = self._files.store_deliverable(
                ctx, scope=scope, require_active=require_active,
                filename=filename, data=raw_bytes, content_type=content_type,
            )

            preview_key: str | None = None
            preview_ct: str | None = None
            if self._previewer is not None:
                preview_result = self._previewer.generate_preview(filename, raw_bytes, content_type)
                if preview_result is not None:
                    preview_bytes, preview_ct = preview_result
                    preview_ext = ".pdf" if preview_ct == "application/pdf" else ".bin"
                    preview_key = (
                        f"tenants/{ctx.tenant_id}/workspaces/{scope.workspace_id}/previews/"
                        f"{stored_file.file_id}{preview_ext}"
                    )
                    self._storage.put_object(preview_key, preview_bytes, content_type=preview_ct)

            artifact = Artifact(
                artifact_id=f"art_{uuid.uuid4().hex[:20]}",
                tenant_id=ctx.tenant_id,
                workspace_id=scope.workspace_id,
                conversation_id=scope.conversation_id,
                branch_id=scope.branch_id,
                run_id=scope.run_id,
                owner_principal_id=ctx.principal_id,
                filename=filename,
                relative_path=rel_path,
                content_type=content_type,
            )
            version = ArtifactVersion(
                version_id=f"av_{uuid.uuid4().hex[:20]}",
                artifact_id=artifact.artifact_id,
                tenant_id=ctx.tenant_id,
                version_number=1,
                file_id=stored_file.file_id,
                size_bytes=len(raw_bytes),
                sha256=stored_file.sha256,
                object_key=stored_file.object_key,
                preview_object_key=preview_key,
                preview_content_type=preview_ct,
            )
            saved_art, saved_ver = self._artifacts.upsert_artifact_with_version(ctx, artifact, version)
            captured.append((saved_art, saved_ver))
        return captured

    def list_artifacts(
        self,
        ctx: TenantContext,
        *,
        conversation_id: str | None = None,
        branch_id: str | None = None,
    ) -> list[Artifact]:
        items = self._artifacts.list_artifacts(ctx, conversation_id=conversation_id, branch_id=branch_id)
        visible: dict[tuple[str, str], bool] = {}
        result = []
        for art in items:
            if art.owner_principal_id != ctx.principal_id:
                continue
            key = art.conversation_id, art.workspace_id
            if key not in visible:
                try:
                    self._files.require_artifact_conversation(ctx, *key)
                except (AuthorizationError, ResourceNotFoundError):
                    visible[key] = False
                else:
                    visible[key] = True
            if visible[key]:
                result.append(art)
        return result

    def get_artifact(self, ctx: TenantContext, artifact_id: str) -> tuple[Artifact, list[ArtifactVersion]]:
        art = self._artifacts.get_artifact(ctx, artifact_id)
        if art is None or art.owner_principal_id != ctx.principal_id:
            raise ResourceNotFoundError(f"Artifact '{artifact_id}' not found")
        self._files.require_artifact_conversation(ctx, art.conversation_id, art.workspace_id)
        versions = self._artifacts.list_versions(ctx, art.artifact_id)
        return art, versions

    def download_artifact(self, ctx: TenantContext, artifact_id: str) -> tuple[Artifact, bytes]:
        art, _versions = self.get_artifact(ctx, artifact_id)
        latest = self._artifacts.get_latest_version(ctx, art.artifact_id)
        if latest is None:
            raise ResourceNotFoundError(f"No version found for artifact '{artifact_id}'")
        data = self._storage.get_object(latest.object_key)
        return art, data

    def preview_artifact(self, ctx: TenantContext, artifact_id: str) -> tuple[bytes, str, str]:
        art, _versions = self.get_artifact(ctx, artifact_id)
        latest = self._artifacts.get_latest_version(ctx, art.artifact_id)
        if latest is None:
            raise ResourceNotFoundError(f"No version found for artifact '{artifact_id}'")
        if latest.preview_object_key and latest.preview_content_type:
            return (
                self._storage.get_object(latest.preview_object_key),
                latest.preview_content_type,
                f"{Path(art.filename).stem}.pdf",
            )
        return self._storage.get_object(latest.object_key), art.content_type, art.filename
