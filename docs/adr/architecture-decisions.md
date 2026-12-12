# Architecture Decision Records (ADR)

## ADR-001 · 已由 ADR-011 取代

旧设计直接依赖 CLI，导致平台安装终端组件并继承本地用户配置。平台已切换到独立 Core。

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

Core 的 SandboxConfig 默认不挂载可写 Skills，平台通过 fixed_mode 锁定 restricted，实际探测沙箱中不存在 /skills。CLI 自行注入可写目录。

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

## ADR-011 · Agent Core 与产品解耦（已采用，R1 执行中）

- **Status**: Accepted
- **Context**: R0 时平台直接依赖完整 `deep-agent-cli` 发行包，导致 Rich/prompt_toolkit/TUI 依赖、CLI 用户目录假设和产品配置耦合进入 Web 平台。当时 Core 内 `Settings` 导入 `agent.cli.display` 与 `agent.companion.config`，`BubblewrapBackend` 会隐式创建 `~/.deep-agent/skills`，平台只能通过 `reconfigure` 和伪造隔离目录绕过。
- **Decision**: 采用 **One Core, Multiple Products**。新增独立 `deep-agent-core`，CLI 与 Platform 都只消费 Core；Core 不导入任何 CLI/Companion/TUI 模块，不默认读取 `~/.deep-agent`，Sandbox/Skills/Session/配置路径全部显式注入；Platform 不安装 `deep-agent-cli`，不启动 CLI 子进程。首选在内核仓库拆分 Core；若内核仓库不可写，允许从固定 Commit 提取带 MIT License、源码映射和同步测试的过渡包，但不得复制 CLI 产品层，也不得把过渡包当作最终架构。
- **Consequences**: Core 可独立构建、测试和发行；CLI 保持独立产品；Platform 去掉 CLI UI 依赖和用户目录假设。迁移期需要同时维护 CLI/Core 测试，R1 Gate 通过前不得在旧依赖上继续堆叠 Knowledge/Workflow/Group 功能。当前 R0 审计、可行性 spike 与 R1 计划见 `docs/research/current-state-audit.md`、`docs/research/core-extraction-plan.md`、`docs/architecture/core-boundary.md`。

## ADR-012 · Skill 与平台呈现独立

版本选择和授权属于平台，包内容由 Core 的 SkillsMiddleware 消费。内置包以内容摘要固定，Worker 只解析 Run 已授权的版本，快照不一致时拒绝执行。禁止以 Skill 名称、脚本、模板或输出协议选择组件。文件预览由通用 Artifact 类型与权限决定。跨进程版本漂移和专用组件依赖由测试守卫覆盖。
