# Phase R1 — Agent Core 提取计划

2026-12-12 复核采用上游独立双包构建。实现与验证见[报告](../acceptance/core-extraction-report.md)。下文保留设计阶段的候选路径。

- 输入基线：`deep_agent_cli` `1a1822480cdda08eaaef1714a9acabdd546ef7c8`（v0.4.1）
- 平台基线：`deep_agent_platform` `1e0aba0b16f29c3ac5979431e6974ac74df85a6547f5276e885c5aee10e10df8`
- 目标：`deep-agent-core` 独立发行包，CLI 与 Platform 都只消费 Core

## 1. 结论

首选仍是在 `deep_agent_cli` 原仓库内做包拆分：

```text
deep_agent_cli/
├── packages/deep_agent_core/
├── apps/cli/
├── tests/
└── pyproject.toml
```

当前会话只有平台仓库的写权限，内核仓库只在本地浅克隆，不能把拆分结果发布为可被平台锁定的 Commit。因此 R1 分两条路径：

1. **首选路径**：内核仓库建立 Core 包，CLI 改为消费者，发布 Core wheel；平台锁定该 wheel 的版本/Commit。
2. **受权限限制的过渡路径**：从固定 Commit 提取 Core 到平台仓库的独立 `packages/deep_agent_core`，保留 MIT License、源码映射、同步脚本和边界测试；不复制 CLI/Companion/TUI，不把整棵 CLI 当运行时。

在首选路径可执行前，不允许把过渡路径包装成“已完成 Core 解耦”。

## 2. 已完成的可行性验证

真实 spike（`/tmp/dap-core-spike`，未提交）：

| 项 | 结果 |
|---|---|
| 构建 | `deep_agent_core-0.4.1-py3-none-any.whl`，362 KB，131 个文件 |
| 排除 | `agent/cli/`、`agent/companion/`、`agent/bootstrap/setup.py` |
| 配置解耦 | 新增 `bootstrap/ui_compat.py`，替代 `cli.display` / `companion.config` 导入 |
| 干净 venv | 安装 Core wheel，**未安装** `deep-agent-cli` |
| UI 依赖 | `prompt-toolkit`、`pillow` 未安装；`rich`/`pygments` 仅由 `fastmcp`/`cyclopts` 传递引入 |
| 导入边界 | `agent.cli`、`agent.companion` 均未加载 |
| 简单运行 | `AgentRunner.invoke("hello core")` → `completed / core-ok` |
| 工具 + 审批 | `execute` → `waiting_confirmation` → `approve_tool` → `CORE_TOOL_OK` |

Spike 暴露的剩余问题：

- `BubblewrapBackend.__init__` 仍调用 `_validated_skills_dir()`，创建 `~/.deep-agent/skills`。
- `Settings.load()` 仍默认 `config_dir=None`，可读取 CLI 配置。
- `AgentRunner` 仍导入具体 `SessionStore`（SQLite）。
- `rich`/`pygments` 仍由 MCP 客户端栈传递引入。

### 2.1 本地 R1.2/R1.3 补丁结果

内核仓库本地分支 `r1-core-extraction` 已完成并验证：

- `agent/config_types.py` 承载 `UiDisplayLimits` / `CompanionConfig`，Core 配置不再导入 `agent.cli` / `agent.companion`。
- `select_backend(..., skills_dir=...)` 与 `BubblewrapBackend(..., skills_dir=...)` 支持显式 `None`；默认仍保留 CLI 行为。
- `SSHManager` 显式接收 `local_skills_dir`，不再隐式创建 CLI Skills。
- `AgentRunner` 只在 `enable_sessions` 时延迟导入 SQLite `SessionStore`。
- Clean HOME + `skills_dir=None` 运行后不再出现 `~/.deep-agent`。
- Core wheel 的简单 invoke 与 `execute` 审批仍通过。
- 已建立 `packages/deep_agent_core/pyproject.toml` 过渡骨架：`agent` symlink + 排除 CLI/Companion/setup/store，`uv build --wheel` 成功。
- 已建立 `apps/cli/pyproject.toml` 过渡包：只打包 CLI/Companion/setup/SQLite store，并声明 `deep-agent-core` 依赖；两个 wheel 同时安装后 `deep-agent 0.4.1` 可启动。
- CLI 定向 376 项、全量 2444 项通过；全量失败数与 R0 基线相同（12 failed / 14 errors，均为缺少 sshd / 嵌套 full-access）。

仍未完成：CLI 发行包切换为 Core 消费者、平台依赖切换、`Settings.load()` 去 CLI、Session Protocol、归档接口、真实模型/SubAgent/MCP/压缩验收。

## 3. 模块分类

### 3.1 进入 Core

| 目录 | 内容 | 说明 |
|---|---|---|
| `agent/runtime/` | `AgentRunner`、`RunController`、事件、审批策略、图执行、取消、权限 | 运行内核 |
| `agent/bootstrap/` | `factory.py`、Core 配置；排除 `setup.py` | `create_agent` / `AgentSpec` / `PreparedAgent` |
| `agent/context/` | budget、compaction、archive、ledger、projection、recovery | 不重写算法 |
| `agent/core/` | 原子 IO、路径规则、错误分类、usage、搜索 | 基础能力 |
| `agent/execution/` | Bubblewrap、pool、process、filesystem、policy、worker、PTY/pipe | 保留完整执行能力 |
| `agent/middleware/` | context、model hooks、steering、workspace filesystem | 不依赖 TUI |
| `agent/models/` | profile、client、messages、stream | 模型客户端 |
| `agent/mcp/` | manager、adapter、bridge、config、contracts | 协议栈 |
| `agent/secrets/` | SecretStore | 凭证消费 |
| `agent/sessions/` | contracts、images、attachments、locks；`store.py` 待拆分 | 运行状态契约 |
| `agent/subagents/` | runtime、manager、configuration、logs | 同步/异步委派 |
| `agent/tools/` | filesystem、execute、human input、web、ssh transfer、catalog | 执行工具 |
| `agent/ssh/` | transport、manager、known_hosts、askpass | 执行内核能力，保留 |
| `agent/redaction.py`、`agent/prompts.py` | 脱敏、系统提示 | 核心 |
| `agent/version.py` | 改为 `deep-agent-core` | 元数据 |

### 3.2 留在 CLI 产品

| 目录/文件 | 原因 |
|---|---|
| `agent/cli/`（44 文件） | Rich/prompt_toolkit TUI、命令、快捷键、主题、终端状态 |
| `agent/companion/`（13 文件） | 终端 Companion、像素头像、终端监控 |
| `agent/bootstrap/setup.py` | 首次启动创建 CLI 用户目录、Companion 文件 |
| `agent/cli/*display*`、`agent/companion/config.py` | UI/Companion 配置类型 |
| `agent/sessions/store.py` + SQLite 依赖 | CLI 本地会话目录；平台用 Postgres adapter |
| `agent/cli/ssh_ui.py` | CLI SSH 界面；SSH transport 留在 Core |

### 3.3 平台侧

| 模块 | 处理 |
|---|---|
| `packages/runtime_adapter/*` | 保留；只替换 `agent.*` 导入为 Core 导入 |
| `packages/platform_core/adapters/models/catalog_factory.py` | 改为平台 ModelProfileResolver，不再 `Settings.load()` |
| `packages/platform_core/application/agent_run_service.py` | 保留业务流程；R3 移到 Worker |
| `apps/api/composition.py` | 保留组装根；显式注入 Core 配置/路径 |

## 4. 必须完成的代码改动

### P0 — 解耦 Core 的产品导入

1. 将 `UiDisplayLimits`、`DEFAULT_UI_TIMEZONE`、`CompanionConfig` 移到 CLI 产品包；Core `Settings` 删除 UI/Companion 字段，或拆成 `CoreSettings` + `CliSettings`。
2. Core `bootstrap/factory.py` / `runtime/runner.py` 接收 `CoreSettings`，不再 `Settings()` 裸构造。
3. 更新 `agent/__init__.py`，只导出 Core 公共 API；`SessionStore` 改为 CLI 适配器导出。

### P0 — 显式路径与 Sandbox

1. `SandboxConfig` 增加显式 `config_dir` / `skills_dir`（或 `skills_dir: Path | None`）。
2. `BubblewrapBackend.__init__(..., skills_dir=...)` 不再隐式 `default_skills_dir()`。
3. `select_backend(config, *, check=True, skills_dir=...)` 传递显式值。
4. `sandbox_config_dir(config)` 必须要求 `config_dir`，不再回退 `Path.home()/.deep-agent`。
5. `prompts.resolve_agents_md`、`ssh` 配置、`MCPManager`、`SessionStore` 都接受显式路径；CLI 负责提供默认值。
6. 平台 `PlatformRunnerFactory` 直接传 `skills_dir=None`/租户路径，删除 `_tenant_backend` 的 `reconfigure` 兼容层。

### P1 — Session 与 Checkpoint 边界

1. 定义 `SessionStoreProtocol`（`checkpointer`、`attachment_store`、`touch`、`set_pending_config`、`append_model_metrics`、`save_turn_timing`、`cleanup_attachments`、`close`）。
2. `AgentRunner` 只依赖 Protocol；SQLite `SessionStore` 延迟导入或由 CLI 注入。
3. 平台 `PlatformSessionStoreAdapter` 实现同一 Protocol；PostgreSQL `PostgresSaver` 保持注入。
4. 增加持久化 `ApprovalJournalStore` 接口，移除对 `saver._auto_approval_journal` 的私有写法依赖。

### P1 — 依赖拆分

Core `pyproject.toml` 目标依赖：

```text
deepagents
langchain-core
langchain-openai
langchain[mcp] 或 fastmcp-slim[client]
langgraph
langgraph-prebuilt
httpx[socks]
cryptography
py-key-value-aio[filetree]
pyyaml
ripgrep-bin
```

不包含：

```text
rich
prompt-toolkit
pygments
pillow
langgraph-checkpoint-sqlite（若 SessionStore 移出 Core）
```

若 `fastmcp` 仍传递 `rich`/`pygments`，在 Core 中使用 `fastmcp-slim[client]` 或记录为“MCP 协议栈必要传递依赖”，并加入依赖边界白名单。

### P2 — 归档正式接口

1. 在 Core `ContextArchive` 增加正式 `archive_sink` / 生命周期回调，禁止平台替换 `offload_history`。
2. 回调必须在压缩事务边界提交后触发，携带真实摘要、源节点、checkpoint、父链、offload 位置。
3. 平台 `ContextArchiveSink` 持久化到 PostgreSQL/Base；Runner 重建后从存储恢复父链。
4. 删除 `context_archive_hook.py` 的 Monkey Patch；保留契约测试并改为真实接口测试。

## 5. 迁移步骤

| 阶段 | 动作 | 退出条件 |
|---|---|---|
| R1.1 | 在内核仓库建立 `deep-agent-core` 包骨架；CLI 改为依赖 Core | Core wheel 可构建，CLI 导入路径不变 |
| R1.2 | 拆 `CoreSettings` 与 CLI `Settings`；UI/Companion 类型回 CLI | Core 导入不触发 `agent.cli`/`agent.companion` |
| R1.3 | 显式 `config_dir`/`skills_dir`；Sandbox 不再创建 CLI 目录 | 干净 HOME 下 Core 运行不产生 `~/.deep-agent` |
| R1.4 | Session Protocol + 延迟 SQLite；依赖拆分 | Core wheel 无 CLI UI 包；平台 adapter 仍通过 |
| R1.5 | 平台切换依赖、删除 `_tenant_backend` 兼容层、模型配置平台化 | 平台干净环境测试通过 |
| R1.6 | 依赖边界测试、源码映射/License/同步脚本 | CI 可阻止回归 |

## 6. 边界测试

新增 `tests/unit/test_core_dependency_boundary.py` / CI 脚本，至少检查：

1. `packages/`、`apps/` 不出现 `import agent.cli`、`import agent.companion`、`from agent.cli`。
2. `packages/runtime_adapter`、`packages/platform_core`、`apps/api` 不导入 `rich`、`prompt_toolkit`、`pygments`、`PIL`。
3. `pyproject.toml` 不含 `deep-agent-cli`；`uv.lock` 中不出现 CLI 产品包。
4. Core wheel 清单不包含 `agent/cli/`、`agent/companion/`、`bootstrap/setup.py`。
5. 干净 venv 安装 Core 后，`import agent`、`AgentRunner.invoke`、`execute` + 审批通过。
6. 干净 HOME 下运行不创建 `~/.deep-agent`；放入冲突配置也不影响结果。
7. `grep -R "Path.home() / \".deep-agent\""` 只允许出现在 CLI 产品层，不允许出现在 Core。

## 7. Gate R1 验收

必须实际提供：

- Core wheel 文件清单与 `METADATA` 依赖树；
- 平台 `uv.lock`/`pyproject.toml` 已切换 Core，且无 `deep-agent-cli`；
- 干净 venv 真实模型调用、工具执行、审批、上下文压缩、SubAgent、MCP 测试记录；
- 原 CLI 测试回归（R1 当前 2444 passed / 12 failed / 14 errors，失败需先归因或修复环境）；
- 平台 29 单元/契约、3 集成、前端 21 测试回归；
- `ruff`、`git diff --check`；
- 依赖边界测试通过；
- 源码映射、MIT License、同步策略文档。

## 8. 风险

| 风险 | 处理 |
|---|---|
| Core 文件多（~120），一次搬迁回归面大 | 先做包骨架与边界测试，再逐目录迁移；每步跑契约 |
| `agent` 顶层包与 CLI 产品包冲突 | Core 与 CLI 使用同一 `agent` 命名空间合并安装，或 Core 改名并重写导入；先验证 wheel 合并 |
| `fastmcp` 强制 rich/pygments | 使用 slim client extra；无法移除时保留白名单并说明来源 |
| SessionStore/SQLite 与平台 Postgres 冲突 | Protocol + 延迟导入；CLI 注入 SQLite，平台注入 Postgres adapter |
| 归档接口改动影响压缩 | 保留原算法；新增回调只观察，不改变压缩结果 |
| 无法写内核仓库 | 使用固定 Commit 的过渡包，记录来源/许可/同步脚本；不把它当最终架构 |
| 迁移期间双重维护 | 设定 R1 截止条件；过渡包只读上游，禁止平台侧二次修改 Core 行为 |

## 9. 当前决定

- 不直接把 `deep-agent-cli` 改名成 `deep-agent-core`。
- 不把 `agent/cli` 或 `agent/companion` 复制进平台。
- 不开始 R3/R4 的大功能开发，直到 R1 的 Core 边界通过 Gate。
- 下一步先完成 R1.1/R1.2 的包骨架与配置拆分；若内核仓库仍不可写，再启用过渡包。
