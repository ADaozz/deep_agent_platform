# Architecture Decision Records (ADR)

## ADR-001: Pin `deep_agent_cli` as External Dependency ("One Harness, Multiple Surfaces")
- **Status**: Accepted
- **Context**: Legacy `agent_platform` copied `agent_core/` into the platform repo, causing drift from `deep_agent_cli` v0.4.1's context compaction, secrets redaction, subagents, and sandbox hardening.
- **Decision**: Depend directly on `deep-agent-cli` pinned at commit `1a1822480cdda08eaaef1714a9acabdd546ef7c8` in `pyproject.toml` and `uv.lock`. Build a thin `packages/runtime_adapter/` layer implementing platform scopes, persistence, leasing, event projection, and archive hooks.
- **Consequences**: Zero duplication of Agent loop/tools/compaction; CLI remains 100% backwards compatible; upstreamable ports are tracked explicitly in `docs/research/runtime-reuse-audit.md`.

## ADR-002: Modular Monolith Control Plane + Isolated Execution Plane
- **Status**: Accepted
- **Context**: Prematurely splitting 15 platform domains into microservices adds distributed transaction complexity, latency, and operational overhead.
- **Decision**: Implement `packages/platform_core/` as a modular monolith served by FastAPI (`apps/api`), with dedicated worker processes (`apps/agent_worker`, `apps/workflow_worker`, `apps/knowledge_worker`) for isolated execution, Temporal workflows, and document ingestion.
- **Consequences**: Single PostgreSQL 17 database with schema boundaries and RLS; low operational overhead; clear module boundaries for future extraction if load demands it.

## ADR-003: Temporal for Durable Platform Orchestration, LangGraph for Agent State
- **Status**: Accepted
- **Context**: Agent runs and multi-node workflows must survive worker crashes, browser disconnects, and multi-hour human approvals.
- **Decision**: Temporal orchestrates platform-level lifecycle (run scheduling, multi-node workflows, parallel branches, human review waits, retries, cancellation, schedules). LangGraph (`PostgresSaver`) owns internal Agent graph state and checkpoints. Each Agent node executes inside a Temporal Activity invoking `AgentRunner`, NEVER splitting individual LLM/tool calls into separate Temporal Activities.
- **Consequences**: Clean separation of concerns; explicit idempotency keys and intent records required for Activities with external side effects; background shell processes inside a sandbox cannot be restored from a LangGraph checkpoint and must be explicitly marked lost/terminated on worker crash recovery.

## ADR-004: PostgreSQL 17 + `langgraph-checkpoint-postgres` + RLS as Primary Authority
- **Status**: Accepted
- **Context**: Multi-tenant isolation must be enforced at the database layer, not solely in application code.
- **Decision**: Use PostgreSQL 17 with `pgvector` for business data, LangGraph checkpoints (`PostgresSaver`), and vector/keyword retrieval. Enable Row-Level Security (RLS) on all tenant-scoped tables using session-scoped `app.tenant_id` / `app.principal_id` settings; application DB roles MUST NOT have `BYPASSRLS`.
- **Consequences**: Strong defense-in-depth; requires explicit `SET LOCAL` tenant context per DB transaction/session and connection pool hygiene.

## ADR-005: Read-Only Pinned Skill Snapshots per Run
- **Status**: Accepted
- **Context**: `deep_agent_cli`'s default CLI layout mounts `~/.deep-agent/skills` read-write at `/skills`. In a multi-tenant platform, mounting a shared skills directory RW risks cross-run tampering and tenant leakage.
- **Decision**: Set `SandboxConfig(mount_skills=False)` for all platform runs. Materialize only the authorized, version-pinned skills from the run's `CapabilityManifest` into a per-run immutable directory and mount it read-only (`BindMount(..., read_only=True)`) at `/platform-skills`, passing `skills=("/platform-skills",)` to `create_agent`.
- **Consequences**: Verified `EROFS` write protection inside Bubblewrap; deterministic skill versioning per run; zero exposure of unauthorized tenant skills.

## ADR-006: Sandbox Isolation & Fail-Closed Execution Policy
- **Status**: Accepted
- **Context**: Tenant-executed code and commands are untrusted.
- **Decision**: Retain `deep_agent_cli`'s `BubblewrapBackend` in `SandboxMode.RESTRICTED` inside isolated OCI worker containers. Never fall back to unsandboxed host execution if Bubblewrap preflight fails (`SandboxUnavailableError`). Disallow tenant host `full-access`. Document security boundary honestly: standard OCI container + Bubblewrap is sufficient for trusted/internal tenants; hostile untrusted multi-tenant deployments require gVisor, Kata Containers, or MicroVM worker isolation.
- **Consequences**: Guaranteed fail-closed behavior; container runtime requires user/PID/mount namespace capability (verified in Phase 0 spike).

## ADR-007: Three-Layer Event Pipeline for Attention Management
- **Status**: Accepted
- **Context**: Exposing raw `RunEvent` tool arguments, stdout/stderr, and token metrics in the default chat UI overwhelms users and risks leaking internal details.
- **Decision**: Separate events into Raw Runtime Events (redacted, persisted for Level 2/3), Domain Events (internal state transitions), and Presentation Events (SSE stream to Web UI). Use deterministic `PresentationProjector` rules to merge consecutive similar tool calls into single-line natural-language summaries without extra LLM calls.
- **Consequences**: Zero added LLM latency for status summaries; strict Level 0–3 progressive disclosure; sensitive Level 3 logs are never transmitted to unauthorized browsers.

## ADR-008: DAG-Based Conversation Graph with Split Context vs. Workspace Forking
- **Status**: Accepted
- **Context**: Copying entire chat histories or duplicating heavy workspaces on every branch is wasteful and breaks provenance during merges.
- **Decision**: Model conversations as a DAG (`MessageNode`, `MessageEdge`, `Branch`, `BranchHead`, `MergeRecord`). Default forks are lightweight `Context Fork`s (independent `runtime_thread_id` + checkpoint/context copy); file-editing tasks lazily materialize a `Workspace Fork` (Git worktree for Git repos, CoW/immutable manifest for plain files). Merges use two-phase `Prepare Merge -> Commit Merge` with optimistic locking on `BranchHead`.
- **Consequences**: Fast branching, concurrent branch execution, auditable citations on merge, and no destructive LangGraph state-dict merging.
