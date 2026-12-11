# Event Contracts & SSE Protocol (Phase 2)

## 1. Three-Layer Event Pipeline

```text
deep_agent_cli RunEvent (Raw)
    │ redacted & filtered inside packages/runtime_adapter/event_projector.py
    ▼
Domain State Transitions (runtime.runs status updates)
    │
    ▼
PresentationEvent (Level 0/1 ONLY, persisted in runtime.run_events + Redis PubSub)
    │
    ▼
GET /api/v1/runs/{run_id}/events (SSE stream with Last-Event-ID reconnect)
```

## 2. Canonical PresentationEvent Envelope

Every SSE event carries:

```json
{
  "event_id": "evt_...",
  "sequence": 4,
  "schema_version": "1.0",
  "tenant_id": "ten_...",
  "conversation_id": "conv_...",
  "branch_id": "br_...",
  "run_id": "run_...",
  "event_type": "ActivitySummaryUpdated",
  "payload": {
    "summary": "已阅读 2 个文件或目录",
    "phase": "reading",
    "active": false
  },
  "timestamp": "2026-12-10T08:00:00Z"
}
```

## 3. Attention Management Guarantees

- **Level 0**: `MessageDelta` (answer text only; private `thinking` deltas are stripped), `ArtifactAvailable`, `RunCompleted`.
- **Level 1**: `ActivitySummaryUpdated` (single-line deterministic summary), `RunStateChanged`, `ApprovalRequired`, `HumanInputRequired`.
- **Strictly Excluded from Default SSE**: Raw tool arguments, `STDOUT`/`STDERR`, exit codes, CPU/RAM/token telemetry, `context_compaction`, `mcp_discovery`, `credential_refreshed`.
- **Reconnect & Deduplication**: Clients send `Last-Event-ID: <sequence>` (or `?after_sequence=<seq>`). Server replays persisted events from `runtime.run_events WHERE sequence > :after` in strict ascending order, then streams live Redis PubSub events with deduplication.
- **No Per-Token DB Transactions**: Streaming text deltas are buffered/coalesced before persistence to avoid per-token DB write amplification.

## 4. Terminal Boundary Ordering (Gate 2 invariant)

A terminal/interrupt `PresentationEvent` (`RunCompleted`, `ApprovalRequired`, `HumanInputRequired`) MUST be persisted **before** `runtime.runs.status` is exposed as terminal (`COMPLETED` / `FAILED` / `WAITING_APPROVAL` / `WAITING_INPUT`).

Reason: an SSE reconnect can observe the terminal status while the boundary event row is still uncommitted. Returning immediately in that window would leave the Web UI stuck in the active-run surface forever. The run service therefore appends the assistant message, flushes the boundary event, then updates the run status. Clients additionally reconnect from their last seen `sequence` when a stream closes without a boundary event, covering the short worker hand-off after an approval decision.

