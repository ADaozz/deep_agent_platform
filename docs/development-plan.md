# Development Plan (Gate-Driven)

Each phase requires design documentation, real implementation, unit/integration/contract tests, real execution verification, security review, and a formal Gate Report before advancing.

## Current Refactor Track (2026-12-12)

Phase 0/1/2 are historical baselines and are not re-run wholesale. The current track is:

| Phase | Name | Core Deliverables | Exit Gate |
|---|---|---|---|
| **R0** | **Current State Audit** | [Current State Audit](research/current-state-audit.md), [Requirement Traceability Matrix](product/requirement-traceability-matrix.md), [Core Extraction Plan](research/core-extraction-plan.md), real test baseline, module/dependency graph. | **Gate R0: PASSED** — baseline recorded; CLI/Core/Platform boundary defects identified. |
| **R1** | **Core Extraction** | Independent `deep-agent-core`; CLI and Platform consume it; no CLI distribution/`agent.cli`/`agent.companion` in Platform; explicit config/sandbox/session boundaries; dependency guard. | Gate R1: clean env installs Core only and passes real model/tool/approval/compaction/SubAgent/MCP; CLI regression no new failures; platform regression passes. |
| **R2** | **Native Platform Runtime** | Platform model/credential resolver, explicit Skills/Sandbox/Session config, formal `ContextArchiveSink`, no Monkey Patch, no `~/.deep-agent` access. | Gate R2: platform runs under clean HOME; conflicting HOME config has no effect; archive chain survives restart. |
| **R3** | **Durable Execution Plane** | Agent Worker, Temporal runtime integration, persistent dispatch, lease/heartbeat/fencing, control command delivery, checkpoint recovery. | Gate R3: API restart does not kill independent Worker; worker failure recovers or fails safely; one owner per branch. |

Then continue Phase 3 → Phase 9.

[R1/R2 verification](acceptance/core-extraction-report.md) tracks the current implementation. [Platform verification](acceptance/platform-branches-report.md) covers API exits both before and during Worker execution, a Worker crash, three concurrent branches, file snapshots, graph navigation and reference commits. R3 and Gate 3 remain open.

## Historical Phases

| Phase | Name | Core Deliverables | Exit Gate |
|---|---|---|---|
| **Phase 0** | **Repository Audit & Runtime Foundation** | Audit `deep_agent_cli` v0.4.1 (`1a182248`) & legacy `agent_platform`; [CLI baseline regression and local results](acceptance/gate0-report.md); ADRs; PG17 `PostgresSaver`, Temporal SDK, OCI Bubblewrap, RO Skills, `ContextArchiveSink` spikes; minimal `packages/runtime_adapter/` + Contract Test Suite. | Gate 0 (historical) |
| **Phase 1** | **Multi-Tenant Platform Foundation** | PostgreSQL 17 + Alembic + `pgvector` + RLS; Redis; MinIO/S3; OpenBao; Keycloak/OIDC + RBAC; PostgreSQL `ExecutionLeaseProvider` + `ApprovalJournal`; FastAPI `/api/v1` skeleton + Audit log. | Gate 1: Cross-tenant isolation verified across DB, files, checkpoints, cache, jobs, credentials. |
| **Phase 2** | **Web Agent & Artifact** | Next.js + Rare UI + shadcn/ui + Streamdown; ChatGPT-style attachment tray & Library; SSE streaming with reconnect/dedup; `PresentationProjector` live; HITL Approval/Input/Steer/Pause/Cancel; Artifact preview & Office Skills (`docx-ooxml-skill`, `pptx-ooxml-skill`). | Gate 2: Real Excel/Word/PDF/Image uploads -> real Agent run -> usable artifacts; browser close does not stop run; zero raw tool logs in default UI. |
| **Phase 3** | **Conversation Graph** | DAG schema (`MessageNode`, `MessageEdge`, `Branch`, `BranchHead`, `MergeRecord`); Context Fork & Workspace Fork (Git Worktree / CoW); parallel branch execution; React Flow + ELK.js Graph View; two-phase Prepare/Commit Merge with citations. | Gate 3: 100+ turn conversation with 3+ concurrent branches; verified isolation & merge provenance. |
| **Phase 4** | **Knowledge & Memory** | Base Knowledge Space (`Library`, `Global Memory`, `Context Archive`, `Conversation Index`); Custom & Org Knowledge Spaces; Docling + openpyxl parsing; Hybrid retrieval (pgvector + Chinese FTS + RRF + Rerank); Cross-compaction recall; Memory controls & deletion propagation. | Gate 4: RAG benchmark (Recall@20 >= 90%, Citation >= 95%), Cross-compaction recall (3x >= 95%, 5x >= 90%), zero unauthorized/isolated-mode recall. |
| **Phase 5** | **Capability Center** | Unified UI (`Skills`, `Connectors`, `Credentials`, `Models`); Skill Registry (ZIP/Git + security scan); Org/Personal Connectors (Delegated OAuth, Service Identity, MCP); OpenBao Credential Vault + `SecretBroker`; `CapabilityManifest` per run. | Gate 5: Independent Org/Personal connector auth verified; shared workflows never leak creator personal credentials. |
| **Phase 6** | **Workflow Studio** | Versioned Workflow DSL + Graph/Type/Permission validation; Temporal Executor wrapping `AgentRunner`; 9 core nodes; React Flow UI (`BaseNode`, `NodeStatusIndicator`, `AnimatedEdge`, ELK layout); Node retry & idempotency. | Gate 6: Real multi-node workflow (parallel Agent + Knowledge + Human Review + Artifact) survives worker kill safely without blind side-effect replay. |
| **Phase 7** | **AI-Native Automation** | Controlled workflow editing tools (`create_workflow_draft`, `add_workflow_node`, etc.); NL -> Workflow Draft -> Validate -> Test -> Publish; Conversation/Branch-to-Workflow; Conversation-to-Skill & Skill Builder. | Gate 7: NL-generated & conversation-distilled workflows execute cleanly on new input files. |
| **Phase 8** | **Product Refinement** | Project Workspace, [group conversations](design/group-conversation.md), Team Collaboration, Global Search, Cmd+K, Keyboard Shortcuts, Inspectors, Activity/Approval Centers, Usage/Quotas, A11y, Dark/Light themes, Attention Management Audit. | Gate 8: Fluid UX, zero admin-panel clutter, all complex config properly nested. |
| **Phase 9** | **Production Hardening** | Tenant isolation, sandbox escape, credential leakage, MCP SSRF, malicious skill, prompt injection, failure injection, DB/Redis/SSE/Temporal recovery, benchmarks, full CLI regression, Ops manual. | Gate 9: V1.0 Release. |
