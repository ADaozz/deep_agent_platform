# Phase R0 — 当前实现审计

- 审计日期：2026-12-12（Asia/Shanghai）
- 平台仓库：`ADaozz/deep_agent_platform`
- 平台分支/提交：`main` / `1e0aba0b16f29c3ac5979431e6974ac74df85a6547f5276e885c5aee10e10df8`
- 内核仓库：`ADaozz/deep_agent_cli`
- 内核分支/提交：`main` / `1a1822480cdda08eaaef1714a9acabdd546ef7c8`（`pyproject.toml` 版本 `0.4.1`）
- 本地状态：审计开始时平台工作树干净；内核仓库为审计用浅克隆，未修改；本文件及 R0 文档是审计后新增，尚未提交
- 运行方式：平台 API / Web 在 Agent 沙箱内启动，基础设施使用本机 systemd 服务

## 1. 实际基线

### 1.1 仓库与依赖

| 项目 | 实际值 |
|---|---|
| 平台 Python | 3.12.16 |
| 平台 Node | 26.13.1 |
| Next.js | 15.5.29 |
| 平台依赖 | `deep-agent-cli` 固定 git rev `1a182248` |
| 内核硬依赖 | `rich`、`prompt-toolkit`、`pygments`、`pillow`、`langgraph-checkpoint-sqlite` 等 |
| 平台导入的 `agent.*` | `bootstrap.config`、`bootstrap.factory`、`context.manager`、`execution.*`、`models.client`、`runtime.*`、`secrets.store`、`sessions.*` |
| 平台源码中 `agent.cli` / `agent.companion` 导入 | 无直接导入 |
| 内核 Core → CLI 产品导入 | `agent/bootstrap/config.py` 导入 `agent.cli.display`、`agent.companion.config` |

内核 Core 包本身仍有产品耦合：`Settings` 同时承载 Runtime、UI 和 Companion 配置。平台通过 `Settings(config_dir=...)` 绕开默认配置，但 `Settings.load()` 和 `BubblewrapBackend` 的默认路径仍会访问 CLI 用户目录。

### 1.2 测试结果（本轮实际执行）

| 命令 | 结果 | 说明 |
|---|---|---|
| `.venv/bin/python -m pytest -q tests/unit tests/contract` | **29 passed**（2.81s） | 单元 + Runtime 契约 |
| `.venv/bin/python -m pytest -q tests/integration/test_phase1_gate1_isolation.py tests/integration/test_phase2_human_input.py` | **3 passed**（5.55s） | 多租户/RLS/RBAC、Temporal 持久服务、敏感输入 |
| `.venv/bin/python -m pytest -q tests/integration/test_phase2_web_agent_artifact.py` | **1 failed** | 真实上传、Agent 运行、DOCX 内容、SSE 断言均通过；在 LibreOffice PDF 预览断言处失败，返回 `application/octet-stream` |
| `.venv/bin/python -m pytest -q tests/integration/test_phase0_spikes.py` | **1 passed, 1 skipped** | Temporal Activity 通过；PostgreSQL spike 需要 `TEST_POSTGRES_URI`，本轮未提供 |
| `npm test` | **5 files / 21 tests passed** | Vitest |
| `npm run typecheck` | **0 errors** | tsc |
| `npm run build` | **成功** | Next.js 生产构建 |
| `.venv/bin/ruff check packages apps tests infrastructure/scripts` | **All checks passed** | 静态检查 |
| `git diff --check` | **通过** | 无空白错误 |
| CLI：`pytest -q`（`HOME=/tmp/dap-cli-home`） | **2443 passed, 12 failed, 14 errors, 6 skipped**（420s） | 失败集中在缺少 `sshd`、嵌套 full-access、长稳测试；不是平台回归 |

### 1.3 失败归因

- **LibreOffice 预览**：当前沙箱没有 `soffice` / `libreoffice`。`LibreOfficePreviewAdapter` 在二进制不存在时返回 `None`，API 回退为原始字节和 `application/octet-stream`。DOCX 本身、下载解析、SSE、Artifact 登记均已通过，失败是运行环境缺少外部二进制，不是 DOCX 生成回归。
- **CLI SSH/full-access**：`/usr/sbin/sshd` 不存在；嵌套沙箱无法完成 CLI 的 full-access 主机镜像测试。CLI 的 2443 项通过说明 Core 行为没有普遍退化。
- **PostgreSQL spike**：本轮没有可创建数据库的管理凭据，测试按设计 skip；Gate 1 集成已使用真实 PostgreSQL `PostgresSaver` 验证多轮 checkpoint 恢复。

## 2. 模块现状

### 2.1 平台已存在

| 领域 | 代码 | 状态 |
|---|---|---|
| 身份 / 租户 / 工作空间 / 项目 / 成员 | `packages/platform_core/domain/{identity,tenancy,rbac}.py`、`application/{identity,tenancy}_service.py`、PostgreSQL repositories | 已实现，Gate 1 验证 |
| RBAC / RLS / 审计 | `domain/rbac.py`、`migrations/0001`、`audit` schema | 已实现，Gate 1 验证 |
| Conversation / Branch / Message / Run | `domain/conversations.py`、`migrations/0003`、`agent_run_service.py` | 基础实现，只有默认分支 |
| Runtime Adapter | `packages/runtime_adapter/*` | 已实现，契约测试覆盖 |
| 附件 / Library / Artifact | `file_service.py`、`artifact_service.py`、S3 adapter、Office Skills | 大部分验证，PDF 预览受环境限制 |
| HITL / SSE / 投影 | `agent_run_service.py`、`event_projector.py`、Web `InteractionHost` | 已实现，契约/集成验证 |
| 凭证 Vault | `vault_service.py`、OpenBao adapter、grant/reveal/revoke | 已实现，RBAC 单测覆盖 |
| 本机基础设施 | `infrastructure/systemd/native/`、健康探针 | 已实现，外部服务运行中 |

### 2.2 平台明确缺失

| 能力 | 证据 |
|---|---|
| Knowledge Base / 自定义知识空间 | 无 domain、migration、route、worker |
| Docling / 混合检索 / pgvector index | 仅有 `CREATE EXTENSION vector`，无索引表、无检索服务 |
| Global Memory / 记忆维护 | 仅 `MemoryPolicy` 数据类，无存储、无提炼、无召回 |
| Context Archive 持久化 | 仅 `ContextArchiveSink` 协议与测试 sink，生产组装未注入；`context_archive_hook` 仍是 Monkey Patch |
| Workflow DSL / Temporal Executor / Studio | 无 domain、migration、route、worker、React Flow |
| Connectors / OAuth / MCP 平台化 | 内核有 `MCPManager`，平台无 Connector 领域和 API |
| 群组聊天 / 多 Agent 调度 | 无 domain、migration、route、UI |
| 分支派生 / 图谱 / 收束 | 只有默认 branch；无 fork API、无 React Flow、无 merge |
| 配额 / 限流 / 用量 | 无 quota 表、无服务、无 API |
| 独立 Agent Worker | `AgentRunService` 使用进程内 `ThreadPoolExecutor` 和 `_active_runners` |
| OpenTelemetry | 未引入 |

### 2.3 文档与实现差距

`docs/architecture/system-architecture.md` 已描述 `apps/agent_worker`、`apps/workflow_worker`、`apps/knowledge_worker`，但仓库中只有 `apps/api` 和 `apps/web`。`docs/development-plan.md` 将 Phase 1/2 标为已过 Gate，但 Knowledge/Memory/Workflow/Group 仍只有设计文档。R0 以源码和运行结果为准，不把规划当交付。

## 3. 关键架构缺陷

| ID | 缺陷 | 证据 | 影响 |
|---|---|---|---|
| F-01 | 平台直接依赖完整 CLI 发行包 | `pyproject.toml` `deep-agent-cli`；平台 venv 安装 `rich`、`prompt-toolkit`、`pygments`、`pillow` | 无法满足 Core/CLI/Platform 边界 |
| F-02 | Core `Settings` 导入 CLI/Companion | `agent/bootstrap/config.py:15-16` | 即使只导入 Core 也会加载产品模块 |
| F-03 | Core 隐式访问 `~/.deep-agent` | `bootstrap/config.py`、`execution/policy.py`、`execution/layout.py`、`prompts.py`、`sessions/store.py`、`ssh/*` | 平台依赖伪造 HOME；`BubblewrapBackend` 构造即创建 `~/.deep-agent/skills` |
| F-04 | 归档 Monkey Patch | `context_archive_hook.py` 替换 `offload_history`/`aoffload_history` | summary 是消息预览；父链仅在进程内；`checkpoint_ref` 用 `session_id`；Runner 重建后链断 |
| F-05 | API 进程内执行 Agent | `agent_run_service.py` `ThreadPoolExecutor` / `_active_runners` | API 重启即丢失活跃 Runner；无独立 Worker/心跳/fencing 生命周期 |
| F-06 | 产品领域缺失 | 无 knowledge/memory/workflow/group/connector 代码 | 产品需求大部分仍是 MISSING |
| F-07 | 前端单一 active run | `WorkspaceApp.tsx` + `store.ts` 只保存一个 active conversation/branch/run | 无法支持多分支并行、分支切换与群组 |
| F-08 | 默认路径过期 | `apps/api/settings.py` 默认 `/home/neo/project/...` | 未用 `.env` 时指向错误路径 |
| F-09 | 模型配置依赖 CLI 用户目录 | `catalog_factory.py` `Settings.load()` | 干净 HOME 下只剩占位 profile；平台无组织/个人模型配置 |
| F-10 | 文档超前 | system architecture 列出不存在的 worker | 容易把规划误判为已交付 |
| F-11 | 依赖树含 CLI UI 包 | `rich`、`prompt_toolkit`、`pygments`、`pillow` | 平台安装体积、攻击面和边界测试均不满足 |
| F-12 | 归档未接入生产 | `attach_context_archive_sink` 仅在契约测试使用 | 压缩产物没有进入平台 Base/Archive |

## 4. Core 提取可行性 Spike

本轮在 `/tmp/dap-core-spike` 做了真实构建验证，未改仓库：

- 从固定 Commit 复制 `agent/`，排除 `agent/cli`、`agent/companion`、`agent/bootstrap/setup.py`。
- 用 `agent/bootstrap/ui_compat.py` 替代 Core 对 CLI/Companion 配置类型的导入。
- 生成 `deep_agent_core-0.4.1-py3-none-any.whl`（362 KB，131 个文件）。
- 在干净 venv 安装 Core wheel，确认：
  - 未安装 `deep-agent-cli`；
  - 未安装 `prompt-toolkit`、`pillow`；
  - `rich`、`pygments` 仍作为 `fastmcp`/`cyclopts` 的传递依赖出现；
  - `agent.cli` / `agent.companion` 未加载；
  - 简单 `AgentRunner.invoke` 返回 `core-ok`；
  - 真实 `execute` 工具调用 + 审批返回 `CORE_TOOL_OK`。

这说明 Core 可独立构建和运行，但还不是 Gate R1 完成态：`BubblewrapBackend` 仍创建了 `~/.deep-agent/skills`，`Settings.load()` 仍默认 `config_dir=None`，SQLite SessionStore 仍是 Core 导入。

## 5. Gate R0 结论

**R0 通过（基线已建立，允许进入 R1）。**

已明确：

- 平台当前真实功能边界；
- CLI/Core/Platform 的错误依赖方向；
- 归档、Worker、模型配置、Skills、路径五类具体缺陷；
- 平台与 CLI 的可复现测试结果；
- Core 提取的可行性与剩余阻塞点。

未完成：

- Core 包正式落库与平台依赖切换；
- 干净 HOME 下平台运行验证；
- 独立 Agent Worker；
- 知识/记忆/工作流/群组/连接器；
- LibreOffice、SSH、PostgreSQL spike 的环境补齐。

下一阶段见 [Core 提取计划](core-extraction-plan.md)。

## 2026-12-12 工作区复核（覆盖上文历史结果）

远程 main 分别为平台 1e0aba0b、CLI 1a182248。平台已有七份修改和六个未跟踪文件，含矩阵、审计和边界测试。CLI 本地为干净的 feat/exec-and-secrets@e203f74，另建 refactor/shared-runtime 工作树。无需重置或切换用户分支。

解除外层沙箱限制后 uv run --frozen pytest -q tests/unit tests/contract 通过 30 项，tests/integration 通过 5 项，缺 TEST_POSTGRES_URI 跳过 1 项。Office 预览本次通过。npm test 21 项通过，npm run typecheck 和 NEXT_TELEMETRY_DISABLED=1 npm run build 成功。前一次受限执行的 Bubblewrap 和 Next 配置写入失败不计作产品失败。Web Agent 集成使用测试模型，不证明在线推理。systemctl 未列出匹配名称的服务，不能据此判断服务不可用。

另发现 Runner 构造 SSHManager 时会再次创建默认 Skills，单独清理 Shell 挂载不足以隔离。R1 将分拆配置与发行物并检查此路径。

## 平台增量复核

保留前述 R0 基线。当前工作区已使用独立 Temporal Worker，分支、文件版本、图谱及引用收束见[平台增量验收](../acceptance/platform-branches-report.md)。F-05 中的进程内执行描述仅适用于旧基线。独立执行的故障覆盖仍有限。
