# R0–R2 运行时验收 · 2026-12-12

## 发行边界

平台基线为 1e0aba0b，内核来自 deep_agent_cli 的 1a182248。两个远程 main 已复核。独立工作树 ../deep_agent_runtime 的本地分支 refactor/shared-runtime 提交为 `1780bc10a50d2b85b7cdd8aa528fda6f10cc7464`。未推送，未切换用户的 feat/exec-and-secrets 工作树。

同一代码树用两个 Hatch 构建配置。packages/core/agent 链接到仓库内 agent，每个 Wheel 文件与源码路径一一对应。Core 包含 128 个文件和 MIT License。CLI Wheel 单独提供 UI、Companion、启动入口、YAML 发现、SQLite 会话和预览。两个 Wheel 没有重叠文件。构建源包再生成 Wheel 也通过。平台使用 vendor 中原样发行物，SHA256 为 `2cd5da5ed8db0f1efc54c0606050bbfc5f99b1cf02beefaaf0fcced537ccfc9f`。

- [Wheel 清单及依赖元数据](core-wheel.txt)和[平台依赖树](platform-dependencies.txt)列出实际构建结果。
- `bash scripts/verify_core_release.sh` 从指定 Git 对象重新构建并逐字节对照成功。上游升级时先验证两个产品，更新构建版本、来源提交、Wheel 和 uv.lock。平台部署不依赖本地源码仓库。
- 移除 deep-agent-cli、prompt-toolkit、wcwidth、langgraph-checkpoint-sqlite、sqlite-vec 和 aiosqlite。Rich 经 langchain 的 MCP extra、FastMCP 和 Cyclopts 引入。Pillow 也是 python-pptx 的依赖。平台与 Core 均不直接导入 UI 组件。

## 运行链路

平台注入 runtime_settings.Settings、SandboxConfig、SessionRepository 和模型客户端。writable_skills_dir 仅由 CLI 主动传入，fixed_mode 禁止平台切换沙箱模式。保留 Shell、PTY、SSH、审批策略及 Bubblewrap 探针。PostgresApprovalJournal 直接提供 has_thread_entries，删除模拟 SQLite 游标的适配代码。

模型目录由 DAP_MODELS 及服务端身份决定。模型 ID 解析在写入 Run 前完成，客户端构造时按引用读取 OpenBao。普通聊天和运行记录通过 0006 的附加限制性 RLS 策略绑定所有者。0005 存储指向真实摘要和证据的私有引用。未修改历史迁移，未迁移用户现有数据库。见[归档语义](../architecture/context-archive.md)与[部署指南](../architecture/runtime-deployment.md)。

## 实测

| 验证 | 结果 |
|---|---|
| uv sync --locked，uv lock --check，uv run ruff check packages apps tests，git diff --check | 通过 |
| uv run pytest -q tests/unit tests/contract | Python 3.12 和 3.13 各 46 通过，含同步、异步、归档失败重试、空和冲突 HOME |
| pytest tests/integration | 7 通过。独立 PostgreSQL 17.12 加 pgvector，0001 至 0007 全部迁移，独立测试身份。覆盖同租户隔离、恢复、归档重建、生产开发令牌 404、HITL、Office 交付、PDF 预览和 SSE |
| scripts/verify_phase0.sh | 使用临时 PG17，执行时 32 项单元和契约、2 项基础设施测试通过，OCI_CONTAINER_BWRAP_OK |
| 干净 Python 3.12 安装 Core Wheel | 真实模型及 Runner 完成。另跑 18 项通过，含真实 Bubblewrap 审批与拒绝、MCP HTTP、SubAgent、压缩。仅依赖 CLI SQLite 的 MCP 关闭测试在双包环境另跑 |
| 终端独立安装 | deep-agent --version 输出 0.4.1，临时 HOME 首次启动创建配置和 Skills |
| npm test、npm run typecheck、NEXT_TELEMETRY_DISABLED=1 npm run build | 21 项通过，类型检查和生产构建成功 |
| Chromium + Next 生产构建 + FastAPI + OpenBao + 真实推理 | 通过。在临时环境用 ONNX Runtime 加载 SmolLM2-135M-Instruct，经本机流式 HTTP 服务和 Core 客户端得到 The capital of France is Paris.。截图为[桌面浅色](r1-chat-light.png)、[窄屏深色](r1-chat-mobile-dark.png)。临时密钥记录已清理 |

| CLI 全量 pytest -q | 首轮修复测试用 SSH 服务连接限制后 2468 通过，6 跳过，1 项分层检查失败。将预览移入仅 CLI 打包的 sessions/sqlite_preview.py 后分层、会话和 MCP 回归 94 项通过 |

## 平台增量回归

- 使用 strace -f -e trace=%file 跟踪 22 项平台契约测试，全部通过。真实用户目录下的 .deep-agent 路径访问为零。临时冲突目录只有测试夹具写入与前后检查，没有读取配置或 Skills。
- 通用命令接口原本接受表单并在校验前持久化。删除通用表单命令，专用接口按当前字段定义分流。五种误投均返回 422，正确提交后验证命令、事件、运行文本和审计记录中没有测试密钥。
- 依据真实参数生成有限集合的审批摘要。复合命令保守显示通用描述。未实现受控原始命令检查器。Office 场景实际投影为“执行 Python 代码”。
- 0007 以部分唯一索引限制分支并发，先预留再物化附件。等待审批时第二次启动从错误的附件查询 404 改为 409，不增加消息。恢复使用状态和更新时间条件更新。已完成任务上的过期审批此前返回 202，现拒绝并保留原终态。
- 释放租约改为将记录过期。此前重新取得租约时版本号从 2 回到 1，现持续递增。同名旧所有者再次释放不能影响新租约。尚无独立 Worker 的持续续租和所有写入的版本校验。

## 阶段判断

R0 已建立实测基线。R1 独立构建和平台消费链路已验证，终端产品最后一次全量复跑已主动停止，未取得全绿结果。R2 尚未完整通过。平台显式提供运行目录，部分 Core 独立构造路径仍有用户目录默认值，本次 strace 仅覆盖平台契约测试。归档引用 Core 消息 ID，尚未与全部 Web 消息逐条映射。模型按部署配置授权，尚无在线配置管理，未导入用户本地凭证。R3 仍需把 API 进程内执行迁到独立 Worker，后续产品阶段未验收。

---

## 历史 Spike（以下仅为旧基线）

# Core Extraction Report — R1 Spike

- 日期：2026-12-12
- 状态：**R1.2/R1.3 本地补丁验证通过；Gate R1 未通过**
- 目的：验证从 `deep_agent_cli@1a182248` 提取独立 Core 的可行性，不宣称平台已完成去 CLI 化。

## 1. 产物

| 产物 | 值 |
|---|---|
| Spike 目录 | `/tmp/dap-core-spike`（未提交） |
| Wheel | `deep_agent_core-0.4.1-py3-none-any.whl` |
| 大小 | 362 KB |
| 文件数 | 131 |
| 排除 | `agent/cli/`、`agent/companion/`、`agent/bootstrap/setup.py` |
| 配置兼容层 | `agent/bootstrap/ui_compat.py` |
| 干净 venv | `/tmp/dap-core-venv` |

## 2. 真实运行结果

| 检查 | 结果 |
|---|---|
| 安装 Core wheel，不安装 `deep-agent-cli` | 通过 |
| `import agent` / `AgentRunner` / `create_agent` | 通过 |
| 简单 `invoke("hello core")` | `completed / core-ok` |
| `execute` 工具 + 审批 | `waiting_confirmation` → `approve_tool` → `CORE_TOOL_OK` |
| `agent.cli` / `agent.companion` 加载 | 均未加载 |
| `prompt-toolkit` / `pillow` | 未安装 |
| `rich` / `pygments` | 仍由 `fastmcp` / `cyclopts` 传递引入 |

## 3. 本地 R1.2/R1.3 补丁

内核仓库本地分支 `r1-core-extraction`（未提交、未推送）：

| 文件 | 改动 | 目的 |
|---|---|---|
| `agent/config_types.py` | 新增 `UiDisplayLimits`、`CompanionConfig`、`DEFAULT_UI_TIMEZONE` | Core 配置不再导入 `agent.cli` / `agent.companion` |
| `agent/cli/display.py` | 从 `config_types` 重导出 | CLI 行为不变 |
| `agent/companion/config.py` | 从 `config_types` 重导出 | Companion 行为不变 |
| `agent/bootstrap/config.py` | 改从 `config_types` 导入 | 移除 Core → CLI/Companion 导入 |
| `agent/execution/backend.py` / `layout.py` | `select_backend(..., skills_dir=...)`、`BubblewrapBackend(..., skills_dir=...)`，默认仍为 CLI Skills | 平台可传 `None`，不再隐式创建 `~/.deep-agent/skills` |
| `agent/runtime/runner.py` | SQLite `SessionStore` 改为 `enable_sessions` 时延迟导入；`state_path` 不再强制导入 | Core 可排除 SQLite store |
| `agent/ssh/manager.py` | `local_skills_dir` 显式传入 | 避免 SSHManager 构造时隐式创建 CLI Skills |
| `agent/__init__.py` | 移除 `SessionStore` 公共导出 | CLI 直接导入自己的 SQLite store |

验证结果：

| 检查 | 结果 |
|---|---|
| Core wheel 重新构建 | 通过，仍为 131 文件左右 |
| 干净 HOME + `select_backend(skills_dir=None)` | `~/.deep-agent` 不再创建 |
| Core 简单 invoke + `execute` 审批 | `completed / core-ok`、`CORE_TOOL_OK` |
| CLI 定向测试（config/companion/sandbox/runner/session） | **376 passed, 5 deselected** |
| CLI 全量 | **2444 passed, 12 failed, 14 errors, 6 skipped**，与 R0 基线相同 |
| CLI 默认行为 | `select_backend()` 仍使用 `~/.deep-agent/skills` |

当前仍未完成：物理 Core 包/发行配置、平台依赖切换、真实模型/SubAgent/MCP/压缩验收。内核仓库推送被 GitHub 403 拒绝（令牌只读），因此上述补丁只存在于本地工作树。

### 3.1 Core 包骨架

已在本地内核仓库新增：

```text
packages/deep_agent_core/
├── pyproject.toml     # deep-agent-core, 无 CLI UI 依赖
├── README.md
└── agent -> ../../agent
```

- 用 symlink 保持单一源码树，构建时排除 `agent/cli`、`agent/companion`、`agent/bootstrap/setup.py`、`agent/sessions/store.py`。
- `uv build --wheel` 成功生成 359 KB wheel。
- 干净 venv 安装后：`deep-agent-cli`、`prompt-toolkit`、`pillow` 均未安装；`agent.cli` / `agent.companion` 未加载；`skills_dir=None` 时 `~/.deep-agent` 不创建。
- CLI 发行包尚未改为依赖 Core，平台也尚未切换；因此这是 R1.1/R1.3 的过渡骨架，不是 Gate R1 完成。

### 3.2 双 Wheel 验证

本地内核仓库新增 `apps/cli` 过渡包：

| 包 | 文件数 | 内容 | 依赖 |
|---|---:|---|---|
| `deep-agent-core` | 130 | Core（无 `agent/cli`/`agent/companion`/`setup.py`/SQLite store） | 无 `rich` / `prompt-toolkit` / `pillow` / `langgraph-checkpoint-sqlite` |
| `deep-agent-cli` | 97 | `agent/cli`、`agent/companion`、`bootstrap/setup.py`、`sessions/store.py` | `deep-agent-core` + Rich/prompt_toolkit/pygments/pillow/SQLite |

验证：

- 两个 wheel 同时安装到干净 venv；
- `deep-agent --version` 输出 `deep-agent 0.4.1`；
- `agent.AgentRunner`、`agent.cli.display`、`agent.companion.config`、`agent.sessions.store` 均可导入；
- CLI wheel 不包含 `agent/runtime/runner.py`，Core wheel 不包含 `agent/cli`；
- `deep-agent-cli` 的元数据明确依赖 `deep-agent-core`。

仍未完成：把 `apps/cli` 设为正式构建入口、根 `pyproject.toml`/`uv.lock` 切换、平台依赖切换、推送与发布。

## 4. 未通过项

| 项 | 证据 | 影响 |
|---|---|---|
| 隐式 CLI Skills 目录 | 显式 `skills_dir=None` 已不再创建；默认 `select_backend()` 仍创建 CLI 目录 | 平台接入时必须显式传 `None` |
| `Settings.load()` 默认路径 | `config_dir=None` | 仍可能读取 CLI 配置 |
| SQLite SessionStore | 已改为 `enable_sessions` 时延迟导入；尚未定义正式 Protocol | Core 仍带 CLI 本地持久化路径 |
| 归档 Monkey Patch | 未改 | 归档链/摘要/Checkpoint 关联仍不达标 |
| 平台依赖切换 | `pyproject.toml` 仍为 `deep-agent-cli` | Gate R1 未通过 |
| 真实模型 / SubAgent / MCP / 压缩 | 未执行 | Gate R1 覆盖不足 |

## 5. Gate R1 判定

**不通过。** Spike 证明 Core 可独立构建、可执行工具和审批，但配置、Sandbox、Session、归档和平台依赖仍是过渡态。

下一步按 [Core 提取计划](../research/core-extraction-plan.md) 的 R1.2–R1.5 执行：

1. `CoreSettings` 与 CLI `Settings` 拆分。
2. `config_dir` / `skills_dir` 显式化，禁止隐式 `~/.deep-agent`。
3. Session Protocol + 延迟 SQLite。
4. 平台切换 Core wheel，删除 `deep-agent-cli`。
5. 增加 distribution/wheel 边界测试和干净 HOME 测试。
