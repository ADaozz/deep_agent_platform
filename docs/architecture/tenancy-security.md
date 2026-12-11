# Multi-Tenant Isolation & Security Architecture (Phase 1)

## 1. Clean Architecture & Dependency Inversion

Phase 1 strictly follows inward-pointing Clean Architecture (`AGENTS.md` Section 2):

```text
apps/api (Composition Root + HTTP Delivery)
    │ depends on
    ▼
packages/platform_core/adapters (PostgreSQL RLS, Redis, MinIO/S3, OpenBao, OIDC)
    │ implements Ports defined in
    ▼
packages/platform_core/application (Use Cases: Tenancy, Storage, Vault, Cache, Audit)
    │ depends ONLY on
    ▼
packages/platform_core/domain (Entities, Value Objects, RBAC Rules, Port Protocols)
```

- `domain/` imports ZERO third-party infrastructure libraries (no SQLAlchemy, FastAPI, Redis, boto3, OpenBao, httpx).
- `application/` orchestrates business rules, RBAC enforcement, and audit recording through pure Port Protocols.
- `adapters/` isolate external technologies so swapping PostgreSQL, Redis, S3, OpenBao, or OIDC IdP requires only swapping the adapter in `apps/api/composition.py`.

---

## 2. Resource & Identity Hierarchy

```text
Tenant / Organization (tenant_id)
├── Memberships (principal_id, role: org_admin | member)
├── Personal Workspaces (workspace_id, kind='personal', owner_principal_id)  <-- strictly private to owner
├── Team Workspaces (workspace_id, kind='team')
│   └── Projects (project_id)
│       └── Project Members (principal_id, role: project_admin | editor | viewer)
├── Runtime Threads & Leases (runtime_thread_id, tenant_id, principal_id, fencing_token)
├── Credential Metadata & Grants (credential_id -> OpenBao path)
└── Audit Events (immutable append-only per tenant)
```

### Mandatory Security Invariants

1. **Never Trust Client Tenant IDs**: Every authenticated request first verifies the OIDC JWT (`sub`) via `TokenVerifierPort`, then checks server-side `memberships` in PostgreSQL before constructing `TenantContext`. A missing or unauthorized `tenant_id` returns `403 Forbidden`.
2. **Personal Workspace Privacy**: Joining an organization NEVER exposes a user's Personal Workspace (`kind='personal'`) to other members or even `org_admin`. Enforced at BOTH application RBAC and PostgreSQL RLS (`kind = 'team' OR owner_principal_id = app.principal_id`).
3. **PostgreSQL RLS + `NOBYPASSRLS`**:
   - Migrations run under privileged `dap_admin`.
   - Application & workers connect ONLY as `dap_app` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`).
   - Every tenant table enables `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY`.
   - Every database transaction executes `SET LOCAL app.tenant_id = :tid` and `SET LOCAL app.principal_id = :pid`. Without these settings, RLS policies evaluate to `false` (fail-closed: zero rows visible).
4. **Cross-Layer Namespace Isolation**:
   - **Checkpoints (`PostgresSaver`)**: Wrapped by `TenantScopedCheckpointer`, which validates ownership in RLS-protected `runtime.runtime_threads` and scopes LangGraph thread keys to `{tenant_id}:{runtime_thread_id}`.
   - **Object Storage (MinIO / S3)**: Object keys are server-derived under `tenants/{tenant_id}/workspaces/{workspace_id}/...`; path traversal (`..`, leading `/`) is rejected before reaching S3.
   - **Cache (Redis 7)**: All keys are namespaced under `dap:t:{tenant_id}:...` by `RedisTenantCacheAdapter`.
   - **Credentials (OpenBao)**: Secret material is stored ONLY in OpenBao under `secret/data/tenants/{tenant_id}/...` (org/project) or `secret/data/tenants/{tenant_id}/principals/{principal_id}/...` (personal). Permission `REVEAL` is denied by default (`USE` never returns plaintext to API clients).
   - **Background Jobs / Leases**: Distributed `PostgresExecutionLeaseProvider` persists `tenant_id`, `principal_id`, `owner_id`, `fencing_token`, and `expires_at` under RLS; stale workers with an outdated fencing token cannot renew or release another worker's lease.
