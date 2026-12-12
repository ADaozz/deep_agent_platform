# Runtime Contract Acceptance Criteria (Gate 0)

## 1. Automated Verification Commands

```bash
# 1. Upstream deep_agent_cli v0.4.1 (1a182248) baseline regression
(cd "$CLI_BASELINE" && .venv/bin/python -m pytest -q -rs)

# 2. Platform Phase 0 full verification (Contract + PG17 PostgresSaver + Temporal SDK + OCI Bubblewrap)
# Optionally supply TEST_POSTGRES_URI pointing at a disposable database.
bash scripts/verify_phase0.sh
```

## 2. Verified Contract Matrix

| Contract | Test Case | Expected Behavior |
|---|---|---|
| Tenant full-access prohibition | `test_runtime_scope_rejects_tenant_full_access` | `RuntimeScope(sandbox_mode="full-access")` raises `PermissionError`. |
| Dual-tenant execution & lease exclusivity | `test_scoped_runner_executes_and_isolates_two_tenants` | Two `ScopedAgentRunner` instances run real `deep_agent_cli` + Bubblewrap in isolated workspaces; duplicate `runtime_thread_id` raises `LeaseConflictError`; tenant B never sees tenant A's files. |
| Read-only pinned skills & symlink guard | `test_read_only_skill_mount_in_bubblewrap_and_symlink_guard` | Symlinked skill packages are rejected before mount; mounted `/platform-skills/<id>` is readable inside Bubblewrap and rejects writes (`EROFS`). |
| HITL approval lifecycle | `test_hitl_approval_flow_approve_and_reject` | `execute` in `ask` mode pauses with `PlatformRunStatus.WAITING_APPROVAL`; `approve_tool(toolCallId)` resumes execution and completes cleanly. |
| ContextArchiveSink lineage | `test_context_archive_sink_receives_chained_records` | `ContextManager.archive.offload_history` emits chained `ContextArchiveRecord`s with `tenant_id`, `branch_id`, and `parent_archive_ids`. |
| Attention Management projection | `test_presentation_projector_enforces_attention_management` | Suppresses `context_compaction`, `model_metrics`, `thinking` deltas; never exposes raw tool args/stdout/exit codes; aggregates consecutive reads. |
| PostgreSQL 17 Checkpointer recovery | `test_postgres_checkpointer_persistence_and_recovery` | `PostgresSaver` persists Turn 1 state; a brand-new `ScopedAgentRunner` on the same `runtime_thread_id` recovers full Turn 1 history on Turn 2. |
| Temporal + AgentRunner integration | `test_temporal_workflow_executes_agent_runner_activity` | Temporal Workflow dispatches an Activity that instantiates and runs `ScopedAgentRunner` via `PlatformRunnerFactory`. |
| OCI Container + Bubblewrap | `verify_phase0.sh` → `verify_oci_bwrap.sh` | Rootless runc launches `bwrap --unshare-all` with only CAP_SETFCAP in the parent namespace and a disposable rootfs. See the [test report](gate0-report.md) for scope. |
