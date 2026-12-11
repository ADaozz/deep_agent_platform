# Runtime Integration Architecture (`packages/runtime_adapter`)

## 1. Core Principle

All Agent execution in Deep Agent Platform delegates directly to `deep_agent_cli` v0.4.1 (`1a1822480cdda08eaaef1714a9acabdd546ef7c8`) via `packages/runtime_adapter/`. We NEVER copy `agent/` or re-implement the Agent loop.

## 2. Runner Lifecycle & Concurrency Model

- Every active conversation **Branch** maps to a dedicated `runtime_thread_id`.
- `ExecutionLeaseProvider` guarantees **at most one active main `AgentRunner`** per `runtime_thread_id`, issuing monotonic `fencing_token`s.
- Different branches (and different conversations for the same user) run concurrently in independent `ScopedAgentRunner` instances with separate workspaces, `config_dir`s, and `SecretStore` instances.
- Browser disconnects or branch switches do not cancel running branches; control commands (`steer`, `follow_up`, `request_pause`, `request_cancel`, `approve_tool`, `reject_tool`, `decide_tools`, `submit_human_input`) are dispatched asynchronously with idempotency keys.

## 3. Adapter Components Implemented in Phase 0

| Module | Responsibility |
|---|---|
| `packages/contracts/runtime.py` | `RuntimeScope`, `PlatformRunStatus` (12 states), `SkillPin`, `MemoryPolicy`, `ContextArchiveRecord`, `PresentationEvent`, and Protocols (`ExecutionLeaseProvider`, `ContextArchiveSink`, `RunEventSink`, `SecretProvider`, `CapabilityResolver`, `PolicyProvider`, `WorkspaceSnapshotProvider`). |
| `packages/runtime_adapter/leases.py` | Exclusive lease management with monotonic fencing tokens (`InMemoryExecutionLeaseProvider` in Phase 0; PostgreSQL/Redis distributed implementation in Phase 1). |
| `packages/runtime_adapter/session_store.py` | `PlatformSessionStoreAdapter` bridging `AgentRunner`'s `session_store` contract to arbitrary LangGraph checkpointers (verified with PostgreSQL 17 `PostgresSaver`). |
| `packages/runtime_adapter/skills_mount.py` | `SkillSnapshotMaterializer`: validates skill trees (rejects symlinks, path traversal, missing `SKILL.md`) and creates a per-run `BindMount` mounted read-only at `/platform-skills` (`SandboxConfig.extra_read_only_mounts`), with host `~/.deep-agent/skills` disabled (`WorkspaceCompositeBackend(..., skills_dir=None)`). |
| `packages/runtime_adapter/context_archive_hook.py` | `attach_context_archive_sink`: wraps `ContextManager.archive.offload_history` / `aoffload_history` to emit chained `ContextArchiveRecord`s (`parent_archive_ids`) to `ContextArchiveSink` without altering `deep_agent_cli` compaction logic. |
| `packages/runtime_adapter/event_projector.py` | `PresentationProjector`: deterministic, zero-LLM projector turning `RunEvent` + text deltas into Level 0/1 `PresentationEvent`s. Suppresses internal noise (`context_compaction`, `model_metrics`, `thinking` deltas) and aggregates consecutive reads/writes/searches into truthful single-line summaries. |
| `packages/runtime_adapter/runner_factory.py` | `PlatformRunnerFactory` + `ScopedAgentRunner`: wires `RuntimeScope`, fail-closed `select_backend(sandbox_cfg)`, `create_agent`, `AgentRunner`, lease acquisition/release, archive sink, and projector. |

## 4. Known Runtime Limitations & Explicit Recovery Semantics

1. **Background OS Processes vs. Checkpoints**: LangGraph checkpoints (`PostgresSaver`) durably persist conversation messages, tool results, and HITL interrupt states across worker restarts. However, **in-flight OS background processes spawned inside a Bubblewrap sandbox CANNOT be restored from a checkpoint** after a worker crash. Upon recovery, any previously active background executions must be explicitly transitioned to `FAILED`/`CANCELLED` (lost on worker crash) and surfaced truthfully to the user/workflow.
2. **`ApprovalJournal` Persistence**: `deep_agent_cli`'s `ApprovalJournal` currently persists to SQLite when `saver` is a `SqliteSaver` and falls back to in-memory SQLite for `PostgresSaver`. Phase 1 will attach a PostgreSQL-backed `ApprovalJournal` adapter via `saver._auto_approval_journal` (and propose an upstream `ApprovalJournalStore` protocol).
3. **Host `full-access` Prohibited**: `RuntimeScope` rejects `sandbox_mode="full-access"` unless explicitly overridden for trusted local diagnostics (`allow_host_full_access=True`, never enabled in production multi-tenant paths).
