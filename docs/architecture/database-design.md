# Database Design & PostgreSQL 17 RLS Schema (Phase 1 Baseline)

## 1. Database & Roles

- **Engine**: PostgreSQL 17 + `pgvector` + `pgcrypto` (persistent WSL `systemd` service `deep-agent-platform-postgres.service` on `127.0.0.1:25432`).
- **Migration Role**: `dap_admin` (DDL / Alembic only).
- **Runtime Application Role**: `dap_app` (`NOSUPERUSER NOBYPASSRLS`).

## 2. Schemas & Phase 1 Tables

Schemas provisioned by Alembic revision `0001_phase1_foundation`:

| Schema | Table | RLS Policy | Purpose |
|---|---|---|---|
| `identity` | `users` | Principal-accessible via self or shared tenant membership | Canonical user identity (`principal_id`, `oidc_subject`, `email`, `display_name`). |
| `identity` | `tenants` | `tenant_id = app.tenant_id` (or bootstrap creation via security-definer function) | Organizations / tenants. |
| `identity` | `memberships` | `tenant_id = app.tenant_id` | Organization roles (`org_admin`, `member`). |
| `identity` | `workspaces` | `tenant_id = app.tenant_id AND (kind = 'team' OR owner_principal_id = app.principal_id)` | Personal (private) and Team workspaces. |
| `identity` | `projects` | `tenant_id = app.tenant_id` | Projects inside workspaces. |
| `identity` | `project_members` | `tenant_id = app.tenant_id` | Project-level RBAC (`project_admin`, `editor`, `viewer`). |
| `runtime` | `runtime_threads` | `tenant_id = app.tenant_id AND (visibility = 'team' OR principal_id = app.principal_id)` | Authoritative ownership mapping for LangGraph `PostgresSaver` checkpoints. |
| `runtime` | `run_leases` | `tenant_id = app.tenant_id` | Distributed execution leases with monotonic `fencing_token` and `expires_at`. |
| `runtime` | `auto_approvals` | `tenant_id = app.tenant_id` | Durable PostgreSQL `ApprovalJournal` replacing in-memory SQLite fallback. |
| `capability` | `credentials` | `tenant_id = app.tenant_id AND (scope <> 'personal' OR owner_principal_id = app.principal_id)` | Credential metadata & OpenBao reference pointer (zero plaintext in PG). |
| `capability` | `credential_grants` | `tenant_id = app.tenant_id` | Granular permissions (`DISCOVER`, `USE`, `BIND`, `MANAGE`, `REVOKE`, `REVEAL`). |
| `audit` | `audit_events` | `tenant_id = app.tenant_id` (append-only; `UPDATE`/`DELETE` revoked for `dap_app`) | Tamper-resistant security and action audit log. |

> Note: Future phase tables (`conversations`, `branches`, `message_nodes`, `knowledge_spaces`, `memory_records`, `workflows`, etc.) will be added in their respective phases via Alembic migrations following the exact same RLS template (`ENABLE + FORCE ROW LEVEL SECURITY`).
