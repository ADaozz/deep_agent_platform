# Agent Core 与产品边界

2026-12-13 更新：平台已将 `deep-agent-core` 收编为单仓本地可编辑包 `packages/deep_agent_core/`（移除 `vendor/*.whl`），支持单仓开发、热重载与全量 CI 验证，同时保持严格的零反向依赖与产品边界（Core 不导入 `packages.*`/`apps.*` 或任何 CLI 产品层）。历史提取报告见[报告](../acceptance/core-extraction-report.md)。

## 1. 目标

```text
                    deep-agent-core
                    ↑            ↑
          deep-agent-cli    deep-agent-platform
          （终端产品）        （工作空间产品）
```

- **One Core, Multiple Products.** Agent 执行能力只有一份实现。
- Core 不反向依赖任何具体产品。
- CLI 与 Platform 各自拥有配置、身份、会话目录、UI 和生命周期。
- 平台不安装、不启动、不导入 CLI 产品层。

## 2. 包职责

| 层 | 负责 | 不负责 |
|---|---|---|
| `deep-agent-core` | Agent Loop、LangGraph 图、模型客户端、上下文预算/压缩/归档原语、工具、审批、沙箱、PTY、SubAgent、MCP、Skills 发现、Secrets、RunEvent | TUI、终端渲染、CLI 命令、CLI 用户目录发现、平台数据库、平台 UI |
| `deep-agent-cli` | 终端入口、Rich/prompt_toolkit 渲染、CLI 命令与快捷键、Companion、CLI 本地 SQLite 会话、CLI 默认配置/Skills 目录 | Agent Loop、平台多租户、平台 Web |
| `deep-agent-platform` | 多租户、身份、RBAC/RLS、Conversation DAG、Web/SSE、知识/记忆、能力中心、工作流、群组、部署 | 重新实现 Agent Loop、工具循环、压缩算法、MCP 协议、审批语义 |

## 3. 强制依赖规则

### Core 禁止

- `import agent.cli`、`agent.companion` 或任何 CLI 产品模块。
- 依赖 `rich`、`prompt_toolkit`、`pygments`、`pillow` 作为硬依赖（如确有传递依赖，必须记录来源）。
- 默认读取 `~/.deep-agent/config.yaml`、`~/.deep-agent/mcp.json`、`~/.deep-agent/skills`、CLI SQLite 会话目录。
- 让 `SandboxConfig` / `BubblewrapBackend` 隐式创建或挂载 CLI 用户 Skills 目录。
- 把终端 ANSI 文本、CLI 状态栏或 Companion 事件作为公共事件。

### Platform 禁止

- 在 `pyproject.toml` / `uv.lock` 中依赖 `deep-agent-cli` 发行包。
- 导入 `agent.cli`、`agent.companion` 或启动 `deep-agent` 子进程。
- 解析 ANSI 终端输出。
- 依赖本地 CLI 已登录账号或手工伪造 `HOME` 才能运行。
- 复制整棵 CLI 源码作为长期运行内核。

### CLI 允许

- 依赖 Core，并向 Core 提供 CLI 产品配置与本地适配器。
- 保留自己的 TUI、命令、主题、Companion、SQLite 会话和默认目录。

## 4. 配置与路径边界

Core 只接受显式配置：

```text
CoreSettings
  model_profiles
  llm_default
  subagents
  compaction
  sandbox: SandboxConfig
  config_dir: Path | None
  instructions
  trust_env / timeout / proxy
```

以下值由产品注入，Core 不猜：

| 值 | CLI 注入 | Platform 注入 |
|---|---|---|
| `config_dir` | `~/.deep-agent` | 每 tenant/branch 隔离目录 |
| `skills_dir` | `~/.deep-agent/skills` | 每 run 只读快照 |
| `state_path` | CLI SQLite 路径 | PostgreSQL Checkpoint + 平台状态 |
| `MCP` 配置路径 | `~/.deep-agent/mcp.json` | 平台 Connector/凭证解析结果 |
| `SecretStore` | CLI 本地目录 | OpenBao SecretBroker |
| `SandboxConfig` | CLI 默认 | 平台显式 mounts/env/limits |

`SandboxConfig` 应显式携带 `skills_dir`、`config_dir`、`extra_read_only_mounts`、`extra_read_write_mounts`、`env_set`、`protected_files`；`BubblewrapBackend` 不得在构造时隐式创建 `~/.deep-agent/skills`。

## 5. 运行与状态边界

- **Runtime Session State**（Checkpoint、恢复、HITL interrupt）属于 Core 契约。
- **Product Conversation**（标题、分支、项目、成员、UI）属于 Platform。
- Core 只依赖 `SessionRepository` / `Checkpointer` 等必要接口；CLI 的 SQLite `SessionStore` 是 CLI 适配器，平台的 `PlatformSessionStoreAdapter` 是 Platform 适配器。
- 平台通过 `RunEvent -> Domain Event -> PresentationEvent` 投影，不把 Raw Event 直接送到默认 UI。
- 归档、记忆、知识索引属于 Platform；Core 只提供压缩原语和正式生命周期钩子，不提供 Monkey Patch。

## 6. 迁移顺序

1. 在 CLI 仓库建立 Core 包（首选），CLI 改为消费者。
2. 若内核仓库不可写，按固定 Commit 提取 Core 到独立发行包，记录来源、License、源码映射与同步脚本；这只是受权限限制的过渡路径。
3. 平台切换依赖、删除 CLI 产品层导入、通过干净环境与边界测试。
4. 再进入模型配置、Skills、归档、Worker 等平台运行时改造。

详细审计与计划见：

- [当前状态审计](../research/current-state-audit.md)
- [Core 提取计划](../research/core-extraction-plan.md)
- [需求追踪矩阵](../product/requirement-traceability-matrix.md)
