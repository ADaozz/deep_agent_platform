# System Architecture — Deep Agent Platform

## 1. Architectural Thesis

**One Core. Graph-native Conversation. Persistent Knowledge. Global Memory. Composable Capabilities. Durable Workflows. Tenant Isolation. Minimal Cognitive Load.**

The platform is an **Agent-native Workspace** structured around the loop:

`Explore -> Execute -> Converge -> Evolve`

> FastAPI dispatches Agent turns through Temporal to `apps/agent_worker`. The separate workflow and knowledge workers remain planned. See [platform verification](../acceptance/platform-branches-report.md).

---

## 2. Layered Topology

```text
Web Presentation (apps/web)
  Next.js + React + TypeScript
  Rare UI (Primary AI Kit) + shadcn/ui + Vercel AI Elements + React Flow + ELK.js + Streamdown

API / Control Plane (apps/api)
  FastAPI + Uvicorn + Pydantic v2 + OIDC / RBAC
  SSE Presentation Stream (/api/v1) + HTTP Control Commands

Platform Domain (packages/platform_core — Modular Monolith)
  identity | tenancy | conversations | branching | projects
  runtime | events | artifacts | knowledge | memory
  workflows | capabilities | policies | quotas | audit

Durable Orchestration (apps/workflow_worker)
  Temporal Python SDK (lifecycle, multi-node workflows, human review, retries, schedules)

Runtime Adapter (packages/runtime_adapter + packages/contracts)
  RuntimeScope | ExecutionLeaseProvider | PlatformSessionStoreAdapter
  SkillSnapshotMaterializer | ContextArchiveSink | PresentationProjector

Execution Plane (apps/agent_worker — Isolated OCI + Bubblewrap)
  deep-agent-core (independent wheel, 0.4.1)
  AgentRunner | create_agent | LangGraph | ContextManager | ContextArchive
  MCPManager | SecretStore | BubblewrapBackend | SubAgentRuntime

Knowledge Ingestion Plane (apps/knowledge_worker)
  Docling + openpyxl + Structure-aware Chunking + pgvector + Keyword Index

Infrastructure
  PostgreSQL 17 (RLS + pgvector + LangGraph PostgresSaver)
  Redis 7 (Cache + SSE Pub/Sub)
  S3-compatible Object Storage (Files + Artifacts)
  OpenBao (Credential Encryption & Vault)
```

---

## 3. Data Authority Boundaries

| Store | Authoritative Ownership | Explicitly Prohibited |
|---|---|---|
| **PostgreSQL 17** | Tenants, principals, RBAC, Conversation DAG, Branches, Runs, Knowledge metadata, Memory records, Capability registry, Workflows, Audit logs | Storing plaintext credentials; granting `BYPASSRLS` to app roles |
| **LangGraph `PostgresSaver`** | Agent internal message graph & HITL interrupt checkpoints per `runtime_thread_id` | Direct dict-merging across branches; restoring dead OS background processes |
| **Temporal** | Durable platform task & workflow orchestration, parallel branches, timers, schedules, human-review waits | Re-implementing Agent loop; splitting every LLM/tool call into an Activity |
| **Object Storage (S3)** | Immutable file versions, user uploads, Office/code/PDF artifacts | Serving unauthenticated direct object URLs across tenants |
| **OpenBao** | Encrypted credential material & key wrapping | Exposing plaintext into prompts, logs, RAG, or Temporal History |
| **Redis 7** | Short-lived caches, SSE fan-out, rate limits | Acting as sole durable source of truth for run/workflow state |
| **pgvector** | Rebuildable vector & hybrid retrieval index | Unfiltered retrieval before tenant/principal authorization |

---

## 4. Non-Negotiable Security & Isolation Boundaries

1. **Multi-Tenant Isolation**: Every tenant resource carries `tenant_id`; personal resources carry `principal_id`. PostgreSQL RLS enforces isolation alongside server-side RBAC.
2. **Sandbox Fail-Closed**: `BubblewrapBackend` (`restricted` mode) runs inside isolated OCI worker containers. If `bwrap` preflight fails (`SandboxUnavailableError`), execution fails closed—never falling back to host execution. Host `full-access` is prohibited for tenant scopes.
3. **Read-Only Pinned Skills**: Each run receives a per-run materialized snapshot of authorized, version-pinned skills mounted read-only at `/platform-skills`. Host `~/.deep-agent/skills` is never mounted RW.
4. **Attention Management**: Three-layer event pipeline (`Raw RunEvent -> Domain Event -> PresentationEvent`). Default UI renders Level 0/1 only; Level 3 audit logs are authorization-gated server-side.
