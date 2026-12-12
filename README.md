# deep_agent_platform

本机运行与复核见[原生服务手册](infrastructure/systemd/native/README.md)和[Phase 0 验收记录](docs/acceptance/gate0-report.md)。下文包含规划架构和另一路 Docker 部署说明，原生服务已运行时不要混装同名单元。

UI by [Rare UI](https://www.rareui.com).

Multi-tenant Agent-native Workspace Platform built on top of a shared Agent Core.

平台通过独立的 `deep-agent-core` Wheel 执行 Web Agent。安装、OpenBao 模型配置、身份认证和数据库迁移见[运行手册](docs/architecture/runtime-deployment.md)。请先配置 DAP_MODELS，服务不会导入本机 CLI 账号。
当前可运行范围包括独立 Agent Worker、聊天、附件、审批、用户输入、成果、SSE、[历史分支与引用收束](docs/acceptance/platform-branches-report.md)。知识库、工作流和群组尚未验收。
See [current state audit](docs/research/current-state-audit.md), [Core boundary](docs/architecture/core-boundary.md) and
[requirement traceability matrix](docs/product/requirement-traceability-matrix.md).

Execution loop: `Explore -> Execute -> Converge -> Evolve`.

## Target architecture

```text
apps/web              Next.js + React + TypeScript presentation layer
apps/api              FastAPI control plane (SSE presentation stream + HTTP commands)
apps/agent_worker     Isolated Agent execution plane (OCI + Bubblewrap, deep-agent-core)
apps/workflow_worker  Temporal-based durable orchestration
packages/platform_core  Platform domain (modular monolith: identity, tenancy, conversations,
                        runtime, artifacts, knowledge, workflows, policies, audit)
packages/runtime_adapter  Adapter contracts binding platform concerns to deep-agent-core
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
uv sync --locked

# Local infrastructure
docker compose -f infrastructure/docker-compose.yml up -d

# Database migrations
uv run alembic upgrade head

# Tests
uv run pytest tests/unit tests/contract
uv run pytest tests/integration   # requires local infrastructure

# Start these processes in separate terminals with the same platform configuration
uv run python -m apps.agent_worker.main
uv run uvicorn apps.api.main:app --host 127.0.0.1 --port 28000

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
