# Runtime Reuse Audit (`deep_agent_cli` v0.4.1 & Existing `agent_platform`)

## 1. Audited Baselines

| Repository | Location / Remote | Branch / Version | Locked Commit | Audit Verdict |
|---|---|---|---|---|
| `deep_agent_cli` | `https://github.com/ADaozz/deep_agent_cli.git` | `main` (`v0.4.1`) | `1a1822480cdda08eaaef1714a9acabdd546ef7c8` | **Transitional baseline (R0)** — replaced by the independent Core wheel in R1. Direct CLI distribution dependency is an architecture defect, not the target state. |
| `agent_platform` | `/home/neo/project/agent_platform` | `main` | `c0b80c8` | **Selective Asset Reuse Only** — `platform_app/agent_core/` is an outdated forked copy of `deep_agent_cli` and MUST NOT be reused; `docx-ooxml-skill/`, `pptx-ooxml-skill/`, and specific utility patterns (`url_safety.py`, `office_review.py`, `office_repair.py`, `artifact_runtime.py`) are reusable. |

> Note: `git fetch` on `deep_agent_cli` confirmed `origin/main` is at `1a1822480cdda08eaaef1714a9acabdd546ef7c8`, matching the initial baseline with no newer commits on `main`.

> R1 update (2026-12-12): the target is **One Core, Multiple Products**. The platform must consume `deep-agent-core`, not the full CLI distribution. The reuse matrix below remains the capability inventory; see [Core boundary](../architecture/core-boundary.md) and [Core extraction plan](core-extraction-plan.md) for the dependency correction.

---

## 2. `deep_agent_cli` Reuse Matrix

| Platform Requirement | Existing `deep_agent_cli` Module / Symbol | Reuse Strategy | Gaps / Adapter Requirements |
|---|---|---|---|
| Agent Loop & Harness | `agent.bootstrap.factory.create_agent`, `build_agent`, `AgentSpec`, `PreparedAgent` | **Direct Reuse** | Pass platform-constructed `checkpointer`, `backend`, `settings`, `mcp`, `skills`, `extra_tools`, `interrupt_on`, `thread_id`. |
| Runner Lifecycle & Control | `agent.runtime.runner.AgentRunner`, `RunController` | **Direct Reuse** | Wrap via `PlatformRunnerFactory` + `ScopedAgentRunner`; enforce one active main Runner per `branch_id` (`runtime_thread_id`), never invoke concurrently on one instance. |
| Streaming & Structured Events | `agent.runtime.contracts.RunEvent`, `RunResult`, `on_delta`, `on_event` | **Direct Reuse** | Project raw `RunEvent` -> Domain Events -> Presentation Events (`Attention Management`) in `packages/runtime_adapter`. |
| HITL Approval & Human Input | `runner.approve_tool`, `reject_tool`, `decide_tools`, `submit_human_input`, `AutoApprovalMiddleware`, `ApprovalJournal` | **Direct Reuse + Adapter** | **Audit Finding #1**: `ApprovalJournal` (`agent/runtime/auto_approval.py`) checks `isinstance(saver, SqliteSaver)` and otherwise falls back to in-memory SQLite. For durable PostgreSQL deployments, attach a PostgreSQL-backed journal adapter via `saver._auto_approval_journal` (and propose upstream `ApprovalJournalStore` protocol). |
| Steering, Follow-up, Pause, Cancel | `runner.steer`, `follow_up`, `request_pause`, `continue_run`, `request_cancel`, `deliver_notifications` | **Direct Reuse** | Expose through platform command queue (`run_commands`) with idempotency keys; distinguish cancel request vs. run end vs. background process cleanup. |
| Session Persistence & Locking | `agent.sessions.contracts.SessionRepository`, `SessionLease`, `ImageReader`; `agent.sessions.store.SessionStore` | **Protocol Reuse + Platform Adapter** | **Audit Finding #2**: `AgentRunner` calls methods beyond `SessionRepository` (`checkpointer`, `attachment_store`, `path`, `touch`, `set_pending_config`, `append_model_metrics`, `save_turn_timing`, `cleanup_attachments`, `close`). Implement `PlatformSessionStoreAdapter` satisfying both `SessionRepository` and the concrete `AgentRunner` duck-typed contract, backed by PostgreSQL + distributed `ExecutionLeaseProvider`. |
| Checkpointing | `checkpointer` arg on `create_agent` / `AgentRunner` | **Direct Injection** | Inject `langgraph-checkpoint-postgres` (`PostgresSaver`) via `session_store.checkpointer`. Note: `runner.py:215` enforces `saver is self.session_store.checkpointer`. |
| Context Budget & Compaction | `agent.context.manager.ContextManager`, `ContextBudget`, `ContextThresholds`, `agent.context.compactors.*` | **Direct Reuse** | Do not reimplement Stage 1 pruning, Stage 2 summarization, or overflow recovery. |
| Context Archive | `agent.context.archive.ContextArchive` | **Direct Reuse + Sink Hook** | **Audit Finding #3**: `ContextArchive.offload_history()` writes to `{artifacts_root}/conversation_history/{session_id}.md`. Wrap or hook `ContextArchive` via `ContextArchiveSink` protocol so every compaction durably emits structured archive records (`archive_id`, `tenant_id`, `principal_id`, `conversation_id`, `branch_id`, `source_node_ids`, `checkpoint_ref`, `summary`, `parent_archive_ids`) into Base / Context Archive. |
| Skills Loading & Mounting | `deepagents` `SkillsMiddleware`, `SandboxConfig.extra_read_only_mounts` | **Direct Reuse + Security Hardening** | **Audit Finding #4**: `agent/execution/layout.py:113` mounts CLI `default_skills_dir()` at `/skills` as **read-write** (`False`). Platform must remove the default skills mount via backend reconfiguration before the first probe and mount a per-run materialized snapshot of authorized pinned skills via `SandboxConfig.extra_read_only_mounts` (read-only `True`) at `/platform-skills`, passing `skills=("/platform-skills",)` to `create_agent`. |
| Sandbox Isolation | `agent.execution.backend.BubblewrapBackend`, `WorkspaceCompositeBackend`, `SandboxPool`, `SandboxConfig` | **Direct Reuse** | Fail closed on `SandboxUnavailableError`. Default `SandboxMode.RESTRICTED`; disallow host `full-access` for tenants. Run inside isolated OCI containers with verified user/PID/mount namespaces. |
| MCP Integration | `agent.mcp.manager.MCPManager`, `MCPMiddleware`, `agent.mcp.contracts` | **Direct Reuse** | Isolate per-tenant/per-run `MCPManager` instances; never run untrusted user stdio MCP servers inside the shared API process. |
| Secrets & Redaction | `agent.secrets.store.SecretStore`, `agent.redaction.StreamingSecretRedactor` | **Direct Reuse + Broker** | Keep `SecretStore` for runtime injection (`resolve_sandbox_secrets`) and streaming redaction (`redaction_refs`, `acquire_redaction_hold`). Hydrate ephemeral run-scoped secrets from OpenBao via `SecretBroker` without exposing plaintext to prompts/logs/checkpoints. |
| SubAgents | `agent.subagents.runtime.SubAgentRuntime`, `SubAgentManager`, `SubAgentLogStore` | **Direct Reuse** | Isolate `SubAgentLogStore` directory per tenant/workspace (`settings.config_dir` scoped per run); project `subagents_changed` and `subagent_finished` into Level 1 summaries. |
| Model Profiles & Clients | `agent.models.profile.ModelProfile`, `agent.models.client.build_chat_model` | **Direct Reuse** | Resolve tenant/org/personal `ModelProfile` from platform DB and inject via `Settings` / `model=`. |

---

## 3. Historical `agent_platform` (`/home/neo/project/agent_platform`) Audit

| Module in Legacy `agent_platform` | Decision | Rationale |
|---|---|---|
| `agent-runtime/platform_app/agent_core/` | **Do NOT Reuse** | Copied snapshot of an older `deep_agent_cli` version; violates *One Harness, Multiple Surfaces* and lacks v0.4.1 context/secrets/SSH/subagent architecture. |
| `backend/` (Spring Boot 2.6 / JDK 8 / SQLite) | **Do NOT Reuse** | Replaced by Python 3.12 / FastAPI / SQLAlchemy 2.x / PostgreSQL 17 modular monolith per Master Prompt Section 3.1. |
| `frontEnd/` (Vue 3) | **Do NOT Reuse** | Replaced by Next.js / React / TypeScript / Rare UI / AI Elements / React Flow per Section 3.2. |
| `agent-runtime/docx-ooxml-skill/` (v0.6.1) | **Reuse in Phase 2+** | Standard `SKILL.md` Office Skill for transactional DOCX authoring, LibreOffice visual review, and OOXML validation. |
| `agent-runtime/pptx-ooxml-skill/` (v3.x) | **Reuse in Phase 2+** | Standard `SKILL.md` Office Skill with 60 style references, native charts/tables, and visual review. |
| `agent-runtime/platform_app/url_safety.py`, `office_review.py`, `office_repair.py`, `artifact_runtime.py` | **Reference / Adapt in Phase 2+** | Clean, small modules (<160 LOC each) covering SSRF URL validation and Office artifact versioning/preview rules. |
| `deploy/nginx/`, `deploy/redis/` | **Reference in Phase 1 / 9** | Useful operational reference for TLS termination and Redis hardening. |

---

## 4. Proposed Upstream Contributions to `deep_agent_cli`

To keep `deep_agent_cli` clean and avoid platform leakage while eliminating duck-typing friction, we identify four minimal, general-purpose upstream ports for future contribution:
1. `ContextArchiveSink` callback/protocol on `ContextArchive` / `ContextManager` (for structured compaction event emission).
2. `ApprovalJournalStore` protocol in `agent/runtime/auto_approval.py` (so non-SQLite checkpointers like `PostgresSaver` can plug in durable approval journals cleanly).
3. `skills_read_only: bool = False` option on `SandboxConfig` (defaulting to `False` for CLI backwards compatibility, `True` for multi-tenant platforms).
4. Complete `SessionStoreProtocol` extending `SessionRepository` with `touch`, `set_pending_config`, `append_model_metrics`, `save_turn_timing`, `cleanup_attachments`, and `checkpointer`.

## 本次复核范围

相邻 `../agent_platform` 为空。上面的旧路径和旧仓库结论来自历史记录。本轮审阅的是当前 deep_agent_platform 内已有的适配器、API 装配、领域服务、前端和测试。相邻 CLI 的开发分支保持原状。以 fetch 后的 origin/main 和独立归档运行基线。

调用链为 API 装配 → AgentRunService → PlatformRunnerFactory → create_agent / AgentSpec / PreparedAgent → AgentRunner.invoke 或既有控制方法 → LangGraph。工作区、运行线程、租约和凭证作用域在装配时确定，流事件通过 PresentationProjector 转为有限用户事件。模型、MCP、SecretStore 和 SubAgent 路径仍由内核管理。外部 OAuth、真实模型与多租户协作未完成端到端验证。

### SessionStore 公共接口核对

| 职责 | CLI 成员 | 平台边界 |
|---|---|---|
| 构造与存储 | for_workspace, path, checkpointer, attachment_store | 平台工厂代替本地构造入口，Runner 与会话共享同一个 saver |
| 锁与关闭 | try_acquire_session, wait_acquire_session, close | 平台租约，保留 CLI flock |
| 会话访问 | create_session, get, list_sessions, resolve_prefix, set_summary_if_empty, touch, set_pending_config | 适配器内存元数据，业务会话由平台存储 |
| 恢复与附件 | has_checkpoint, cleanup_attachments, attachment_storage_keys | 检查注入的 saver，使用工作区附件存储。全量键枚举仅用于 CLI |
| 观测 | append_model_metrics, model_metrics_history, save_turn_timing, turn_timings | 当前适配器内存记录，进程退出后不可作为审计来源 |
