"""Abstract domain ports (Dependency Inversion Principle — adapters depend on these)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, BinaryIO, Protocol, runtime_checkable

from packages.contracts.runtime import MemoryPolicy, PlatformRunStatus, PresentationEvent, RuntimeModel
from packages.platform_core.domain.audit import AuditEvent
from packages.platform_core.domain.conversations import (
    Artifact,
    ArtifactVersion,
    Branch,
    Conversation,
    GraphNode,
    MessageNode,
    ModelOption,
    RunCommand,
    RunRecord,
    StoredFile,
)
from packages.platform_core.domain.credentials import CredentialGrant, CredentialMetadata
from packages.platform_core.domain.identity import AuthClaims, Principal
from packages.platform_core.domain.tenancy import (
    Membership,
    Project,
    ProjectMember,
    Tenant,
    TenantContext,
    Workspace,
)


@runtime_checkable
class TokenVerifierPort(Protocol):
    def verify_bearer_token(self, token: str) -> AuthClaims: ...


@runtime_checkable
class PrincipalRepository(Protocol):
    def get_by_subject(self, oidc_subject: str) -> Principal | None: ...
    def get_by_id(self, principal_id: str) -> Principal | None: ...
    def upsert_principal(self, principal: Principal) -> Principal: ...


@runtime_checkable
class TenantRepository(Protocol):
    def create_tenant_with_admin(
        self,
        tenant: Tenant,
        admin_membership: Membership,
        personal_workspace: Workspace,
    ) -> Tenant: ...
    def get_tenant(self, ctx: TenantContext) -> Tenant | None: ...
    def list_memberships_for_principal(self, principal_id: str) -> list[Membership]: ...
    def get_membership(self, tenant_id: str, principal_id: str) -> Membership | None: ...
    def add_membership(
        self,
        ctx: TenantContext,
        membership: Membership,
        personal_workspace: Workspace,
    ) -> Membership: ...
    def list_members(self, ctx: TenantContext) -> list[Membership]: ...


@runtime_checkable
class WorkspaceRepository(Protocol):
    def create_workspace(self, ctx: TenantContext, workspace: Workspace) -> Workspace: ...
    def get_workspace(self, ctx: TenantContext, workspace_id: str) -> Workspace | None: ...
    def list_workspaces(self, ctx: TenantContext) -> list[Workspace]: ...


@runtime_checkable
class ProjectRepository(Protocol):
    def create_project(self, ctx: TenantContext, project: Project, creator_member: ProjectMember) -> Project: ...
    def get_project(self, ctx: TenantContext, project_id: str) -> Project | None: ...
    def list_projects(self, ctx: TenantContext, *, workspace_id: str | None = None) -> list[Project]: ...
    def get_project_member(self, ctx: TenantContext, project_id: str, principal_id: str) -> ProjectMember | None: ...
    def add_project_member(self, ctx: TenantContext, member: ProjectMember) -> ProjectMember: ...


@runtime_checkable
class CredentialRepository(Protocol):
    def create_credential(self, ctx: TenantContext, metadata: CredentialMetadata) -> CredentialMetadata: ...
    def get_credential(self, ctx: TenantContext, credential_id: str) -> CredentialMetadata | None: ...
    def list_credentials(self, ctx: TenantContext) -> list[CredentialMetadata]: ...
    def revoke_credential(self, ctx: TenantContext, credential_id: str) -> CredentialMetadata | None: ...
    def upsert_grant(self, ctx: TenantContext, grant: CredentialGrant) -> CredentialGrant: ...
    def list_grants(self, ctx: TenantContext, credential_id: str) -> list[CredentialGrant]: ...


@runtime_checkable
class AuditRepository(Protocol):
    def append(self, ctx: TenantContext, event: AuditEvent) -> None: ...
    def list_events(self, ctx: TenantContext, *, limit: int = 100) -> list[AuditEvent]: ...


@runtime_checkable
class ObjectStoragePort(Protocol):
    def upload_stream(self, key: str, stream: BinaryIO, *, content_type: str) -> None: ...
    def download_stream(self, key: str, stream: BinaryIO) -> None: ...
    def put_object(self, key: str, data: bytes, *, content_type: str = "application/octet-stream") -> str: ...
    def get_object(self, key: str) -> bytes: ...
    def delete_object(self, key: str) -> None: ...
    def exists(self, key: str) -> bool: ...


@runtime_checkable
class CredentialVaultPort(Protocol):
    def put_secret(self, path: str, data: Mapping[str, Any]) -> None: ...
    def get_secret(self, path: str) -> dict[str, Any] | None: ...
    def delete_secret(self, path: str) -> None: ...


@runtime_checkable
class CachePort(Protocol):
    def set_value(self, key: str, value: str, *, ttl_seconds: int = 300) -> None: ...
    def get_value(self, key: str) -> str | None: ...
    def delete_value(self, key: str) -> None: ...


@runtime_checkable
class RuntimeThreadRegistryPort(Protocol):
    def register_thread(
        self,
        ctx: TenantContext,
        *,
        runtime_thread_id: str,
        scoped_thread_key: str,
        visibility: str = "private",
    ) -> None: ...
    def resolve_scoped_thread_key(self, ctx: TenantContext, runtime_thread_id: str) -> str | None: ...


@runtime_checkable
class ConversationRepository(Protocol):
    def create_conversation(
        self,
        ctx: TenantContext,
        conversation: Conversation,
        default_branch: Branch,
    ) -> tuple[Conversation, Branch]: ...
    def get_conversation(self, ctx: TenantContext, conversation_id: str) -> Conversation | None: ...
    def list_conversations(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        limit: int = 50,
        include_archived: bool = False,
    ) -> list[Conversation]: ...
    def update_conversation_title(self, ctx: TenantContext, conversation_id: str, title: str) -> None: ...
    def update_conversation(
        self,
        ctx: TenantContext,
        conversation_id: str,
        *,
        title: str | None = None,
        project_id: str | None = None,
        update_project_id: bool = False,
        status: str | None = None,
    ) -> Conversation: ...
    def delete_conversation(self, ctx: TenantContext, conversation_id: str) -> None: ...
    def update_conversation_memory_policy(
        self, ctx: TenantContext, conversation_id: str, policy: MemoryPolicy
    ) -> Conversation: ...
    def get_branch(self, ctx: TenantContext, branch_id: str) -> Branch | None: ...
    def list_branches(self, ctx: TenantContext, conversation_id: str) -> list[Branch]: ...
    def append_message(self, ctx: TenantContext, message: MessageNode) -> MessageNode: ...
    def update_branch(
        self, ctx: TenantContext, branch_id: str, *, name: str | None, archived: bool | None,
    ) -> Branch: ...
    def create_branch(self, ctx: TenantContext, branch: Branch) -> Branch: ...

    def graph_nodes(self, ctx: TenantContext, conversation_id: str) -> list[GraphNode]: ...
    def list_messages(self, ctx: TenantContext, branch_id: str, *, limit: int | None = None) -> list[MessageNode]: ...


@runtime_checkable
class RunRepository(Protocol):
    def input_message(self, ctx: TenantContext, run_id: str) -> MessageNode: ...
    def get_command(self, ctx: TenantContext, run_id: str, command_id: str) -> RunCommand: ...
    def controls(self, ctx: TenantContext, run_id: str) -> list[RunCommand]: ...
    def create_run(self, ctx: TenantContext, run: RunRecord) -> RunRecord: ...
    def get_run(self, ctx: TenantContext, run_id: str) -> RunRecord | None: ...
    def list_runs_for_branch(self, ctx: TenantContext, branch_id: str, *, limit: int = 50) -> list[RunRecord]: ...
    def update_run_state(
        self,
        ctx: TenantContext,
        run_id: str,
        *,
        status: PlatformRunStatus,
        output_text: str | None = None,
        error_message: str | None = None,
        pending_interaction: Mapping[str, Any] | None = None,
        started: bool = False,
        completed: bool = False,
        expected: RunRecord | None = None,
    ) -> RunRecord | None: ...
    def append_event(self, ctx: TenantContext, event: PresentationEvent) -> None: ...
    def list_events(
        self,
        ctx: TenantContext,
        run_id: str,
        *,
        after_sequence: int = 0,
        limit: int = 500,
    ) -> list[PresentationEvent]: ...
    def get_last_sequence(self, ctx: TenantContext, run_id: str) -> int: ...
    def record_command(self, ctx: TenantContext, command: RunCommand) -> tuple[RunCommand, bool]: ...
    def mark_command_processed(self, ctx: TenantContext, command_id: str, *, status: str = "processed") -> None: ...


@runtime_checkable
class FileRepository(Protocol):
    def create_file(self, ctx: TenantContext, stored_file: StoredFile) -> StoredFile: ...
    def get_file(self, ctx: TenantContext, file_id: str) -> StoredFile | None: ...
    def list_files(
        self,
        ctx: TenantContext,
        *,
        workspace_id: str | None = None,
        query: str | None = None,
        limit: int = 100,
    ) -> list[StoredFile]: ...
    def mark_deleted(self, ctx: TenantContext, file_id: str) -> bool: ...


@runtime_checkable
class ArtifactRepository(Protocol):
    def upsert_artifact_with_version(
        self,
        ctx: TenantContext,
        artifact: Artifact,
        version: ArtifactVersion,
    ) -> tuple[Artifact, ArtifactVersion]: ...
    def get_artifact(self, ctx: TenantContext, artifact_id: str) -> Artifact | None: ...
    def list_artifacts(
        self,
        ctx: TenantContext,
        *,
        conversation_id: str | None = None,
        branch_id: str | None = None,
    ) -> list[Artifact]: ...
    def list_versions(self, ctx: TenantContext, artifact_id: str) -> list[ArtifactVersion]: ...
    def get_latest_version(self, ctx: TenantContext, artifact_id: str) -> ArtifactVersion | None: ...


@runtime_checkable
class RunEventBusPort(Protocol):
    def publish_event(self, tenant_id: str, run_id: str, event_json: str) -> None: ...
    def subscribe_run(self, tenant_id: str, run_id: str, *, poll_timeout: float = 1.0) -> Iterator[str | None]: ...


@runtime_checkable
class ModelFactoryPort(Protocol):
    def list_models(self, ctx: TenantContext, project_id: str | None = None) -> list[ModelOption]: ...
    def build_model(
        self,
        model_id: str,
        *,
        ctx: TenantContext,
        project_id: str | None = None,
        session_id: str | None = None,
        reasoning_effort: str | None = None,
    ) -> RuntimeModel: ...


@runtime_checkable
class ArtifactPreviewPort(Protocol):
    def generate_preview(self, filename: str, raw_bytes: bytes, content_type: str) -> tuple[bytes, str] | None: ...
