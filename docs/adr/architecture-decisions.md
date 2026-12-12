# Architecture Decision Records (ADR)

## ADR-001: Pin `deep_agent_cli` as External Dependency ("One Harness, Multiple Surfaces")
- **Status**: Accepted
- **Context**: Legacy `agent_platform` copied `agent_core/` into the platform repo, causing drift from `deep_agent_cli` v0.4.1's context compaction, secrets redaction, subagents, and sandbox hardening.
- **Decision**: Depend directly on `deep-agent-cli` pinned at commit `1a1822480cdda08eaaef1714a9acabdd546ef7c8` in `pyproject.toml` and `uv.lock`. Build a thin `packages/runtime_adapter/` layer implementing platform scopes, persistence, leasing, event projection, and archive hooks.
- **Consequences**: Zero duplication of Agent loop/tools/compaction; no CLI source changes; upstreamable ports are tracked explicitly in `docs/research/runtime-reuse-audit.md`.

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
平台运行仅从可信、已授权的版本目录生成快照。每次尝试使用独立临时目录，拒绝符号链接、特殊文件和空版本。将快照加入 `extra_read_only_mounts`，挂载到 `/platform-skills`，交给原有 SkillsMiddleware。快照在 Runner 成功关闭后删除。注册表内容摘要与版本签名校验留待能力中心。

## ADR-006 · 沙箱强制隔离（已采用）

组合后端禁用 skills 路由仍会留下 CLI 默认物理挂载。平台从 `select_backend(check=False)` 获取原有 BubblewrapBackend，在首次执行前通过 `reconfigure` 移除默认目录，实际探测沙箱内不存在 `/skills`，再关闭探测池。任何失败都阻止 Runner 启动。租户运行固定 restricted，禁止切换模式。该实现依赖上游配置接口，升级后需要重跑挂载和预检契约。

rootless runc 内嵌 Bubblewrap 已通过最小执行测试。生产 Worker 仍需独立配额、清理和故障测试。面向不可信租户前需评估 gVisor、Kata 或 MicroVM。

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

## ADR-009 · 本机持久化基础设施（仅开发环境）

当前 WSL 无可用 Docker，镜像拉取返回 401，尝试的 MinIO 归档返回 410。采用原生 systemd 用户单元与 linger。对象存储使用 SeaweedFS 的 S3 接口，应用继续使用同一 boto3 适配器。实测匿名请求受拒、上传、读取与重启后持久化。成本包括独立维护二进制及本机配置，尚未覆盖完整 S3 兼容矩阵。迁移需复制对象、核验键及校验和、切换端点与授权并复测历史引用。不能将本机 Raft 解封方式、Temporal start-dev、HTTP 回环端口和开发令牌签发带入生产。

## ADR-010 · 交互与群组边界（已选型，群组待开发）

沿用 base-nova 和 Rare UI 主题。InteractionHost 直接消费既有审批与人工输入协议。高风险确认与删除共用 ModalHost.confirm，批量操作以同一次 decide_tools 提交。群组沿用消息和 Runner 契约，采用独立气泡布局。持久 Agent 成员与临时 SubAgent 分开授权和计费，不引入额外前端 Agent Runtime。详见[群组设计](../design/group-conversation.md)。
