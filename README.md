# deep_agent_platform

本机运行与复核见[原生服务手册](infrastructure/systemd/native/README.md)和[Phase 0 验收记录](docs/acceptance/gate0-report.md)。下文包含规划架构和另一路 Docker 部署说明，原生服务已运行时不要混装同名单元。

UI by [Rare UI](https://www.rareui.com).

Multi-tenant Agent-native Workspace Platform built on top of `deep_agent_cli`.

The platform runs every Agent execution (Web Chat, background tasks, workflow Agent nodes, SubAgents) through a single
harness — `deep_agent_cli` — and adds multi-tenant isolation, a graph-native conversation model, persistent knowledge,
durable workflows and composable capabilities on top of it.

Execution loop: `Explore -> Execute -> Converge -> Evolve`.

## Architecture

```text
apps/web              Next.js + React + TypeScript presentation layer
apps/api              FastAPI control plane (SSE presentation stream + HTTP commands)
apps/agent_worker     Isolated Agent execution plane (OCI + Bubblewrap, deep_agent_cli)
apps/workflow_worker  Temporal-based durable orchestration
packages/platform_core  Platform domain (modular monolith: identity, tenancy, conversations,
                        runtime, artifacts, knowledge, workflows, policies, audit)
packages/runtime_adapter  Adapter contracts binding platform concerns to deep_agent_cli
packages/contracts      Shared contracts / DTOs
```

Data authority: PostgreSQL 17 (RLS + pgvector + LangGraph `PostgresSaver`), Redis 7 (cache + SSE pub/sub),
S3-compatible object storage (files + artifacts), OpenBao (credential vault), Temporal (durable orchestration).

## Requirements

- Python 3.12 – 3.13, [`uv`](https://docs.astral.sh/uv/)
- Node.js 20+ (web app)
- Docker (PostgreSQL 17, Redis, MinIO, OpenBao) and WSL2 `systemd` support
- `bwrap` (Bubblewrap) — mandatory for local sandbox execution; the platform fails closed without it

## Quick start

```bash
# Python dependencies
uv sync

# Local infrastructure
docker compose -f infrastructure/docker-compose.yml up -d

# Database migrations
uv run alembic upgrade head

# Tests
uv run pytest tests/unit tests/contract
uv run pytest tests/integration   # requires local infrastructure

# Web app
cd apps/web && npm install && npm run dev
```

Phase 0 end-to-end verification: `scripts/verify_phase0.sh`.

## Documentation

- System architecture: `docs/architecture/system-architecture.md`
- Database design: `docs/architecture/database-design.md`
- Tenancy & security: `docs/architecture/tenancy-security.md`
- Event contracts: `docs/architecture/event-contracts.md`
- Runtime integration: `docs/architecture/runtime-integration.md`
- Architecture decisions: `docs/adr/architecture-decisions.md`
- Development plan (gate-driven): `docs/development-plan.md`
- Contribution / agent guidelines: `AGENTS.md`

## Status

Early development. Delivery is gate-driven: each phase ships design docs, implementation, tests, real execution
verification and a gate report before the next phase starts. See `docs/development-plan.md` for the current gate.
