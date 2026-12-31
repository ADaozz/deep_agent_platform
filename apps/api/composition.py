"""Composition Root: the single place where concrete adapters are wired into application services."""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from agent.execution.policy import BindMount
from langgraph.checkpoint.postgres import PostgresSaver
from psycopg_pool import ConnectionPool

from apps.api.settings import PlatformSettings
from packages.contracts.runtime import SkillPin
from packages.platform_core.adapters import documents
from packages.platform_core.adapters.artifacts.libreoffice_preview import LibreOfficePreviewAdapter
from packages.platform_core.adapters.auth.oidc import OIDCTokenVerifier
from packages.platform_core.adapters.models.catalog_factory import DeepAgentModelFactory
from packages.platform_core.adapters.models.completion import complete
from packages.platform_core.adapters.models.retrieval import QwenRetrieval
from packages.platform_core.adapters.openbao.vault import OpenBaoVaultAdapter
from packages.platform_core.adapters.postgres.archives import PostgresArchiveRepository, PostgresArchiveSink
from packages.platform_core.adapters.postgres.artifacts import PostgresArtifactRepository
from packages.platform_core.adapters.postgres.attention import PostgresAttentionInbox
from packages.platform_core.adapters.postgres.audit import PostgresAuditRepository
from packages.platform_core.adapters.postgres.branch_convergence import PostgresBranchConvergenceRepository
from packages.platform_core.adapters.postgres.checkpointer import TenantScopedCheckpointer
from packages.platform_core.adapters.postgres.connectors import PostgresConnectorRepository
from packages.platform_core.adapters.postgres.conversations import PostgresConversationRepository
from packages.platform_core.adapters.postgres.credentials import PostgresCredentialRepository
from packages.platform_core.adapters.postgres.db import PostgresDatabase
from packages.platform_core.adapters.postgres.files import PostgresFileRepository
from packages.platform_core.adapters.postgres.group_execution import PostgresExecutionRepository
from packages.platform_core.adapters.postgres.groups import PostgresGroupRepository
from packages.platform_core.adapters.postgres.identity import PostgresPrincipalRepository
from packages.platform_core.adapters.postgres.knowledge import KnowledgeIndex
from packages.platform_core.adapters.postgres.leases import PostgresExecutionLeaseProvider
from packages.platform_core.adapters.postgres.memory import PostgresMemoryRepository
from packages.platform_core.adapters.postgres.model_configs import PostgresModelConfigRepository
from packages.platform_core.adapters.postgres.policies import PostgresPolicyRepository
from packages.platform_core.adapters.postgres.projects import PostgresProjectRepository, PostgresWorkspaceRepository
from packages.platform_core.adapters.postgres.quotas import PostgresQuotaRepository
from packages.platform_core.adapters.postgres.resource_links import PostgresResourceLinkRepository
from packages.platform_core.adapters.postgres.runs import PostgresRunRepository
from packages.platform_core.adapters.postgres.skills import PostgresSkillRepository
from packages.platform_core.adapters.postgres.tenants import PostgresTenantRepository
from packages.platform_core.adapters.postgres.threads import PostgresRuntimeThreadRegistry
from packages.platform_core.adapters.postgres.workflow_leases import PostgresWorkflowLeaseRepository
from packages.platform_core.adapters.postgres.workflows import PostgresWorkflowRepository
from packages.platform_core.adapters.redis.cache import RedisCacheAdapter
from packages.platform_core.adapters.redis.event_bus import RedisRunEventBus
from packages.platform_core.adapters.s3.storage import S3ObjectStorageAdapter
from packages.platform_core.adapters.temporal_dispatch import (
    TemporalDispatch,
    TemporalGroupDispatch,
    TemporalWorkflowDispatch,
)
from packages.platform_core.adapters.workspace_files import WorkspaceFiles
from packages.platform_core.application.agent_run_service import AgentRunService
from packages.platform_core.application.artifact_service import ArtifactService
from packages.platform_core.application.attention_service import AttentionService
from packages.platform_core.application.browser_session_service import BrowserSessionService
from packages.platform_core.application.cache_service import TenantCacheService
from packages.platform_core.application.connector_service import ConnectorService
from packages.platform_core.application.file_service import LibraryFileService
from packages.platform_core.application.group_service import GroupService
from packages.platform_core.application.group_turn import GroupTurnExecutor
from packages.platform_core.application.identity_service import IdentityService
from packages.platform_core.application.knowledge_service import KnowledgeService
from packages.platform_core.application.memory_service import MemoryService
from packages.platform_core.application.model_catalog_service import ModelCatalogService
from packages.platform_core.application.policy_service import PolicyService
from packages.platform_core.application.quota_service import QuotaService
from packages.platform_core.application.rag import HybridQA
from packages.platform_core.application.resource_link_service import ResourceLinkService
from packages.platform_core.application.skill_builder_service import SkillBuilderService
from packages.platform_core.application.skill_service import SkillService
from packages.platform_core.application.storage_service import TenantStorageService
from packages.platform_core.application.tenancy_service import TenancyService
from packages.platform_core.application.vault_service import CredentialVaultService
from packages.platform_core.application.workflow_model import WorkflowModel
from packages.platform_core.application.workflow_rate_limit import WorkflowApiRateLimiter, WorkflowRunWakeBus
from packages.platform_core.application.workflow_resource_lease import ResourceLeaseService
from packages.platform_core.application.workflow_service import WorkflowService
from packages.platform_core.application.workflow_webhook_outbox import WebhookOutboxService
from packages.platform_core.domain.attention import AttentionInbox
from packages.platform_core.domain.ports import ArtifactPreviewPort, AuditRepository, ModelFactoryPort, RunRepository
from packages.platform_core.domain.tenancy import TenantContext
from packages.runtime_adapter.agent_runtime import CoreRuntime
from packages.runtime_adapter.skill_packages import SkillPackages
from packages.runtime_adapter.skills_mount import skill_version


def discover_builtin_skills(skills_root: Path) -> tuple[SkillPin, ...]:
    if not skills_root.is_dir():
        return ()
    pins: list[SkillPin] = []
    for child in sorted(skills_root.iterdir()):
        if child.is_dir() and not child.is_symlink() and (child / "SKILL.md").is_file():
            pins.append(SkillPin(skill_id=child.name, version=skill_version(child), source_dir=child))
    return tuple(pins)


@dataclass
class PlatformContainer:
    settings: PlatformSettings
    db: PostgresDatabase
    runs: RunRepository
    audits: AuditRepository
    attention: AttentionInbox
    attention_service: AttentionService
    runtime: CoreRuntime
    checkpoint_pool: ConnectionPool
    redis: RedisCacheAdapter
    event_bus: RedisRunEventBus
    storage: S3ObjectStorageAdapter
    vault: OpenBaoVaultAdapter
    thread_registry: PostgresRuntimeThreadRegistry
    identity_service: IdentityService
    tenancy_service: TenancyService
    policy_service: PolicyService
    resource_link_service: ResourceLinkService
    storage_service: TenantStorageService
    vault_service: CredentialVaultService
    model_catalog_service: ModelCatalogService
    skill_service: SkillService
    connector_service: ConnectorService
    browser_session_service: BrowserSessionService
    cache_service: TenantCacheService
    spreadsheet_preview: Callable[[BinaryIO], list[dict[str, Any]]]
    previewer: ArtifactPreviewPort
    file_service: LibraryFileService
    knowledge_service: KnowledgeService
    memory_service: MemoryService
    artifact_service: ArtifactService
    agent_run_service: AgentRunService
    workflow_service: WorkflowService
    group_service: GroupService
    skill_builder_service: SkillBuilderService
    quota_service: QuotaService
    dispatch: Callable[[dict[str, str]], None]
    groups: PostgresGroupRepository
    dispatch_group: Callable[[dict[str, str]], None] | None = None
    retrieval_client: QwenRetrieval | None = None
    workflow_rate_limiter: WorkflowApiRateLimiter | None = None
    resource_lease_service: ResourceLeaseService | None = None
    webhook_outbox_service: WebhookOutboxService | None = None

    def close(self) -> None:
        closers: list[Callable[[], Any]] = [
            self.event_bus.close,
            self.vault.close,
            self.redis.close,
            self.checkpoint_pool.close,
            self.db.dispose,
        ]
        if self.retrieval_client is not None:
            closers.insert(0, self.retrieval_client.close)
        for fn in closers:
            try:
                fn()
            except Exception as exc:  # noqa: BLE001 - isolate cleanup failures so all pools/sockets release
                import logging

                logging.getLogger(__name__).debug("container.close_ignored: %s", exc)


def build_container(
    settings: PlatformSettings | None = None,
    *,
    model_factory: ModelFactoryPort | None = None,
    allow_stdio_mcp: bool = False,
) -> PlatformContainer:
    cfg = settings or PlatformSettings()
    db = PostgresDatabase(cfg.pg_app_url)
    checkpoint_pool = ConnectionPool(
        conninfo=cfg.pg_checkpoint_url,
        min_size=1,
        max_size=20,
        timeout=15.0,
        check=ConnectionPool.check_connection,
        open=True,
        kwargs={"autocommit": True, "prepare_threshold": 0},
    )
    raw_saver = PostgresSaver(checkpoint_pool)
    raw_saver.setup()

    redis_adapter = RedisCacheAdapter(cfg.redis_url)
    event_bus = RedisRunEventBus(cfg.redis_url)
    s3_adapter = S3ObjectStorageAdapter(
        endpoint_url=cfg.s3_endpoint_url,
        access_key=cfg.s3_access_key,
        secret_key=cfg.s3_secret_key,
        bucket=cfg.s3_bucket,
        region_name=cfg.s3_region,
    )
    vault_adapter = OpenBaoVaultAdapter(
        addr=cfg.openbao_addr,
        token=cfg.resolved_openbao_token(),
    )
    algos = tuple(a.strip() for a in cfg.oidc_algorithms.split(",") if a.strip())
    verifier = OIDCTokenVerifier(
        issuer=cfg.oidc_issuer,
        audience=cfg.oidc_audience,
        jwks_url=cfg.oidc_jwks_url,
        hmac_secret=cfg.resolved_oidc_hmac_secret(),
        algorithms=algos,
    )

    principals = PostgresPrincipalRepository(db)
    tenants = PostgresTenantRepository(db)
    workspaces = PostgresWorkspaceRepository(db)
    projects = PostgresProjectRepository(db)
    credentials = PostgresCredentialRepository(db)
    audits = PostgresAuditRepository(db)
    thread_registry = PostgresRuntimeThreadRegistry(db)
    conversations = PostgresConversationRepository(db)
    runs = PostgresRunRepository(db)
    files = PostgresFileRepository(db)
    artifacts = PostgresArtifactRepository(db)

    def _make_checkpointer(ctx: TenantContext, *, visibility: str = "private") -> Any:
        return TenantScopedCheckpointer(
            inner=raw_saver, registry=thread_registry, ctx=ctx, visibility=visibility,
        )

    def _make_lease_provider(ctx: TenantContext) -> PostgresExecutionLeaseProvider:
        return PostgresExecutionLeaseProvider(db, ctx, ttl_seconds=60)

    toolchain_mounts: tuple[BindMount, ...] = ()
    sandbox_env: dict[str, str] = {}
    venv_path = Path(sys.prefix).resolve()
    if (venv_path / "pyvenv.cfg").is_file():
        # uv environments often symlink to a managed interpreter outside /usr.
        # Mount only the interpreter distribution and site packages, never the user's home.
        python_root = Path(sys.base_prefix).resolve()
        version = f"python{sys.version_info.major}.{sys.version_info.minor}"
        site_packages = venv_path / "lib" / version / "site-packages"
        if not python_root.is_relative_to("/usr"):
            if not (python_root / "lib" / version / "os.py").is_file() or python_root in (Path("/"), Path.home()):
                raise RuntimeError("Invalid Python distribution for sandbox")
            toolchain_mounts = (
                BindMount(source=python_root, destination="/opt/dap-python"),
                BindMount(source=site_packages, destination="/opt/dap-packages"),
            )
            sandbox_env = {"PATH": "/opt/dap-python/bin:/usr/local/bin:/usr/bin:/bin", "PYTHONPATH": "/opt/dap-packages"}
        else:
            toolchain_mounts = (BindMount(source=venv_path, destination="/opt/dap-venv"),)
            sandbox_env = {"PATH": "/opt/dap-venv/bin:/usr/local/bin:/usr/bin:/bin"}

    quota_service = QuotaService(repo=PostgresQuotaRepository(db), audits=audits)
    policy_service = PolicyService(repo=PostgresPolicyRepository(db), projects=projects, audits=audits)
    tenancy = TenancyService(
        tenants=tenants,
        workspaces=workspaces,
        projects=projects,
        audits=audits,
        policy_service=policy_service,
    )
    previewer = LibreOfficePreviewAdapter()
    file_service = LibraryFileService(
        require_conversation=lambda ctx, cid: agent_run_service._require_conversation(ctx, cid),
        files=files, storage=s3_adapter, tenancy=tenancy, workspace=WorkspaceFiles(), audits=audits,
        upload_limit_mib=cfg.upload_limit_mib,
        quota_check=quota_service.enforce,
    )
    artifact_service = ArtifactService(
        artifacts=artifacts,
        file_service=file_service,
        storage=s3_adapter,
        previewer=previewer,
    )

    resource_link_service = ResourceLinkService(
        repo=PostgresResourceLinkRepository(db), tenancy=tenancy, audits=audits
    )
    identity = IdentityService(token_verifier=verifier, principals=principals, tenants=tenants)
    vault_service = CredentialVaultService(
        credentials=credentials, vault=vault_adapter, audits=audits, tenancy=tenancy
    )
    model_catalog_service = ModelCatalogService(
        repo=PostgresModelConfigRepository(db),
        vault_service=vault_service,
        provider=DeepAgentModelFactory(cfg.models, vault_adapter),
        tenancy=tenancy,
        audits=audits,
    )
    factory = model_factory or model_catalog_service
    index = KnowledgeIndex(db)
    retrieval_client = QwenRetrieval(cfg.retrieval_port)
    qa = HybridQA(
        index,
        retrieval_client,
        factory,
        cfg.knowledge_model_id,
        cfg.retrieval_generation,
        identity.worker_context,
    )
    knowledge = KnowledgeService(
        index, file_service, documents.parse_document, documents.FORMATS, qa,
        tenancy=tenancy, quota_check=quota_service.enforce,
    )
    memory_repo = PostgresMemoryRepository(db)
    memory_service = MemoryService(
        archives=PostgresArchiveRepository(db),
        repo=memory_repo,
        tenancy=tenancy,
        audits=audits,
        embedder=lambda texts, is_query: retrieval_client.embed(texts, query=is_query),
    )
    builtin_skills = discover_builtin_skills(Path(cfg.builtin_skills_dir).resolve())
    skill_service = SkillService(
        repo=PostgresSkillRepository(db),
        storage=s3_adapter,
        packages=SkillPackages(Path(cfg.runtime_data_dir).resolve()),
        builtin_skills=builtin_skills,
        tenancy=tenancy,
        audits=audits,
        resource_links=resource_link_service,
    )
    connector_service = ConnectorService(
        repo=PostgresConnectorRepository(db),
        vault_service=vault_service,
        vault_port=vault_adapter,
        tenancy=tenancy,
        audits=audits,
        policy_service=policy_service,
        resource_links=resource_link_service,
        allow_stdio_exec=allow_stdio_mcp,
    )
    browser_session_service = BrowserSessionService(
        vault_service=vault_service,
        connector_service=connector_service,
        audits=audits,
        allow_chrome_cdp=cfg.allow_server_chrome_cdp,
    )
    connector_service.set_browser_session_service(browser_session_service)
    runtime = CoreRuntime(
        data_dir=Path(cfg.runtime_data_dir).resolve(), toolchain_mounts=toolchain_mounts, sandbox_env=sandbox_env,
        checkpointer=_make_checkpointer, leases=_make_lease_provider,
        archives=lambda ctx, pid, notify: PostgresArchiveSink(db, ctx, project_id=pid, on_archive_written=notify),
    )
    agent_dispatch = TemporalDispatch(cfg.temporal_target, cfg.agent_queue)
    agent_run_service = AgentRunService(
        runtime=runtime,
        knowledge=knowledge,
        memory_service=memory_service,
        skill_service=skill_service,
        connector_service=connector_service,
        resolve_context=identity.worker_context,
        project_space_resolver=knowledge.bound_project_space_ids,
        web_search_enabled_resolver=lambda _ctx: cfg.web_search_enabled,
        web_search_mcp_url=cfg.web_search_mcp_url,
        web_search_api_key_resolver=lambda _ctx: (cfg.parallel_api_key or "").strip() or None,
        web_search_trust_env=cfg.web_search_trust_env,
        dispatch=agent_dispatch,
        vault=vault_adapter,
        tenancy=tenancy,
        conversations=conversations,
        runs=runs,
        workspaces=workspaces,
        audits=audits,
        file_service=file_service,
        artifact_service=artifact_service,
        event_bus=event_bus,
        model_factory=factory,
        builtin_skills=builtin_skills,
        branch_convergences=PostgresBranchConvergenceRepository(db),
        policy_service=policy_service,
        quota_check=quota_service.enforce,
    )

    workflow_rate_limiter = WorkflowApiRateLimiter(
        redis_adapter, requests_per_minute=cfg.workflow_api_rate_limit_rpm
    )
    workflow_wake_bus = WorkflowRunWakeBus(redis_adapter)
    workflow_service = WorkflowService(
        authorize_group_workflow=lambda ctx, run, auth: group_service.authority.workflow(ctx, run, auth),
        workflow_model=WorkflowModel(factory, complete),
        repo=PostgresWorkflowRepository(db),
        tenancy=tenancy,
        audits=audits,
        agent_run_service=agent_run_service,
        file_service=file_service,
        knowledge_service=knowledge,
        skill_service=skill_service,
        connector_service=connector_service,
        resolve_context=identity.worker_context,
        dispatch_workflow=TemporalWorkflowDispatch(cfg.temporal_target, cfg.workflow_queue),
        quota_service=quota_service,
        policy_service=policy_service,
        resource_links=resource_link_service,
        wake_bus=workflow_wake_bus,
    )
    resource_lease_service = ResourceLeaseService(
        repo=PostgresWorkflowLeaseRepository(db),
        connector_service=connector_service,
        resolve_context=identity.worker_context,
    )
    webhook_outbox_service = WebhookOutboxService(db)
    workflow_service.set_resource_lease_service(resource_lease_service)
    workflow_service.set_webhook_outbox_service(webhook_outbox_service)
    agent_run_service.set_workflow_service(workflow_service)

    attention_repo = PostgresAttentionInbox(db)
    attention_service = AttentionService(repo=attention_repo, event_bus=event_bus, audits=audits)

    groups_repo = PostgresGroupRepository(db)
    group_dispatch = TemporalGroupDispatch(cfg.temporal_target, cfg.agent_queue)
    group_service = GroupService(
        repo=groups_repo,
        execution_store=PostgresExecutionRepository(db),
        tenancy=tenancy,
        agent_runs=agent_run_service,
        turn=GroupTurnExecutor(
            conversations=conversations, runs=runs, audits=audits, bus=event_bus, tenancy=tenancy,
            policies=policy_service, skills=skill_service, knowledge=knowledge, connectors=connector_service,
            files=file_service, models=factory, runtime=runtime, workflows=workflow_service,
            resolve_context=identity.worker_context,
            web_search_enabled_resolver=lambda _ctx: cfg.web_search_enabled,
            web_search_mcp_url=cfg.web_search_mcp_url,
            web_search_api_key_resolver=lambda _ctx: (cfg.parallel_api_key or "").strip() or None,
            web_search_trust_env=cfg.web_search_trust_env,
            attention=attention_service,
        ),
        audits=audits,
        knowledge=knowledge,
        connectors=connector_service,
        files=file_service,
        event_bus=event_bus,
        quota_check=quota_service.enforce,
        resource_links=resource_link_service,
        dispatch_group=group_dispatch,
    )
    agent_run_service.set_group_service(group_service)
    skill_builder_service = SkillBuilderService(
        skill_service=skill_service,
        agent_runs=agent_run_service,
        audits=audits,
    )
    agent_run_service.set_skill_builder_service(skill_builder_service)
    agent_run_service.set_attention_notifier(attention_service)
    workflow_service.set_attention_notifier(attention_service)
    connector_service.set_attention_notifier(attention_service)
    group_service.set_attention_notifier(attention_service)

    return PlatformContainer(
        spreadsheet_preview=documents.spreadsheet_preview,
        previewer=previewer,
        attention=attention_repo,
        attention_service=attention_service,
        runtime=runtime,
        runs=runs,
        audits=audits,
        settings=cfg,
        db=db,
        checkpoint_pool=checkpoint_pool,
        redis=redis_adapter,
        event_bus=event_bus,
        storage=s3_adapter,
        vault=vault_adapter,
        thread_registry=thread_registry,
        identity_service=identity,
        tenancy_service=tenancy,
        policy_service=policy_service,
        resource_link_service=resource_link_service,
        storage_service=TenantStorageService(storage=s3_adapter, workspaces=workspaces, audits=audits),
        vault_service=vault_service,
        model_catalog_service=model_catalog_service,
        skill_service=skill_service,
        connector_service=connector_service,
        browser_session_service=browser_session_service,
        cache_service=TenantCacheService(cache=redis_adapter),
        knowledge_service=knowledge,
        memory_service=memory_service,
        file_service=file_service,
        artifact_service=artifact_service,
        agent_run_service=agent_run_service,
        workflow_service=workflow_service,
        group_service=group_service,
        skill_builder_service=skill_builder_service,
        quota_service=quota_service,
        dispatch=agent_dispatch,
        dispatch_group=group_dispatch,
        groups=groups_repo,
        retrieval_client=retrieval_client,
        workflow_rate_limiter=workflow_rate_limiter,
        resource_lease_service=resource_lease_service,
        webhook_outbox_service=webhook_outbox_service,
    )
