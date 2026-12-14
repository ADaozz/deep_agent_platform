# Deep Agent Platform

面向个人与企业团队的 **Agent 原生协作工作空间**。

Deep Agent Platform 将 **智能体深度对话**、**多 Agent 群聊协作**、**可视化可控自动化工作流** 与 **个人/组织资料库** 统一在同一个多租户安全执行底座上，支持从一次探索对话平滑演进为团队协同与可重复执行的固化流程（`Explore → Execute → Converge → Evolve`）。

---

## 核心产品能力

### 1. 智能体工作空间与分支探索

- **统一极简体验**：深浅主题自适应、全局统一胶囊输入框（支持图片、音频、视频、文档附件与语音输入）、近期对话自动摘要、置顶与快捷管理。
- **深度执行与可信溯源**：独立沙箱执行代码与文档处理（DOCX / XLSX / PPTX / PDF / HTML），实时折叠展示执行摘要与思考过程，联网与知识库结论提供内联引用卡片与原文预览。
- **分支探索与人工门禁**：支持在任意消息节点分叉探索多条路径并对比收束；敏感外部操作支持可视化人工审批与安全输入；个人资料与持久化凭证独立管理。

![智能体工作区首页](docs/screenshots/workspace-home.png)

---

### 2. 多 Agent 群聊协同与悬浮活动面板

- **真实团队式多角色协作**：内置研发、研究、创意、决策等角色与团队预设；支持 `@成员`、`@全体` 顺位接力分工与受控跨角色委派，避免复述与重复劳动，默认回复简洁直接，支持轻量表情回应与引用跳转。
- **独立悬浮活动面板**：点击群聊置顶标题即可在右侧展开悬浮活动汇总与单任务时间线，不挤压消息流，实时呈现所有 Agent 的执行状态与关键进展。
- **联动同空间工作流 + 隐私硬隔离**：群内 Agent 可直接排查同工作空间的工作流运行状态、修改校验草稿并审批干预挂起节点；同时通过 Fail-Closed 隐私墙严格隔离每位成员的个人记忆、个人资料库与私有凭证。

![多 Agent 群聊协同与悬浮活动面板](docs/screenshots/group-collaboration.png)

---

### 3. AI 原生可控自动化工作流

- **Canvas-first 画布优先工作空间**：细密双层点阵背景与鼠标径向高亮、方向流动连线、自适应节点聚焦、小地图总览，以及与画布无缝共存的可折叠磨砂玻璃 AI 助手，用自然语言即可增删改节点与连线。
- **企业级完整节点体系**：
  - `输入` / `文件解析`（确定性解析 Excel、CSV、PDF、Word、PPT、Markdown、JSON 及模板结构）
  - `LLM`（支持模型与思考强度配置、结构化 JSON Schema 输出）
  - `Python 代码`（零 Token 确定性安全沙箱，内置语法高亮、行号与 `.py` 脚本导入）
  - `知识库` / `工具`（区分个人与组织作用域连接器，写操作自带试运行保护）
  - `条件分支`（可视化 `IF / ELIF / ELSE` 多路规则与表达式双向同步）
  - `人工确认`（支持自定义审批表单、通过/拒绝/跳过）
  - `成果输出`（支持交互式 HTML 表单/报告沙箱预览、Word、Excel、PPT、Markdown、JSON）
- **LangGraph 级别状态机与清晰配置结构**：支持共享状态（`replace / append / merge` Reducer）、受控循环回退与停滞熔断、节点连通性校验；右侧加宽面板统一拆分为 **基础设置 / 高级设置 / 执行详情** 三个 Tab，完整呈现真实耗时、Token 用量、节点运行日志与输出摘要。
- **清晰发布与持久执行语义**：严格区分草稿试运行、不可变版本发布、正式运行与 Cron 定时调度，依托 Temporal 实现断点恢复与故障闭环。

![AI 原生工作流画布与三 Tab 代码节点配置](docs/screenshots/workflow-canvas.png)

![条件多路分支、循环回退与流动连线](docs/screenshots/workflow-branching.png)

---

### 4. 资料库、能力中心与多租户隔离

- **资料与知识库**：支持个人资料库与组织共享知识库自动解析索引（PostgreSQL + pgvector），对话、群聊与工作流按权限统一检索引用；资料、群聊、工作流列表均支持搜索、筛选、分页及统一的置顶/重命名/归档操作。
- **能力按需懒加载**：模型目录、OpenBao 密文凭证保险库、内置/组织 Skills 与 MCP 连接器均遵循按需发现加载，普通对话零工具冗余。
- **安全与隔离底座**：PostgreSQL 行级安全（RLS）多租户隔离、Bubblewrap (`bwrap`) 本地沙箱隔离、凭证 Use/Reveal 严格分离与全链路审计日志。

---

## 系统架构

```text
apps/web                 Next.js + React + TypeScript 前端工作空间（对话 / 群聊 / 资料 / 工作流画布）
apps/api                 FastAPI 控制面（REST API + SSE 实时事件流）
apps/agent_worker        隔离 Agent 执行面（Bubblewrap 沙箱 + deep-agent-core） & Temporal Worker
packages/platform_core   平台领域与模块化单体（身份、租户、会话、群组、知识库、工作流、凭证、审计）
packages/runtime_adapter 平台能力与 deep-agent-core 的动态按需适配层
packages/contracts       跨进程共享契约与事件模型
```

数据与基础组件：**PostgreSQL 17**（RLS + pgvector + LangGraph Checkpointer）、**Redis 7**（缓存 + SSE Pub/Sub）、**S3/MinIO**（文件与交付成果存储）、**OpenBao**（凭证密文托管）、**Temporal**（工作流持久编排）。

---

## 快速启动

### 环境依赖

- Python 3.12 – 3.13、[`uv`](https://docs.astral.sh/uv/)
- Node.js 20+
- Docker（PostgreSQL 17 / Redis / MinIO / OpenBao / Temporal）
- Linux / WSL2 环境与 `bwrap`（Bubblewrap，沙箱执行必需）

### 本地开发运行

```bash
# 1. 安装后端依赖
uv sync --locked

# 2. 启动基础依赖服务
docker compose -f infrastructure/docker-compose.yml up -d

# 3. 执行数据库迁移
uv run alembic upgrade head

# 4. 启动 API 与后台执行 Worker（分终端运行）
uv run uvicorn apps.api.main:app --host 127.0.0.1 --port 28000
uv run python -m apps.agent_worker.main

# 5. 启动 Web 工作空间
cd apps/web && npm install && npm run dev
```

> 本机原生 systemd 服务部署参见 [原生服务手册](infrastructure/systemd/native/README.md)，模型与凭证配置参见 [运行部署手册](docs/architecture/runtime-deployment.md)。

### 回归测试

```bash
# 后端单元测试与核心集成测试
uv run pytest tests/unit tests/contract
uv run pytest tests/integration

# 前端类型检查与单元测试
cd apps/web && npm run typecheck && npm run test
```

---

## 相关文档

- 系统架构：`docs/architecture/system-architecture.md`
- 核心边界：`docs/architecture/core-boundary.md`
- 数据库与多租户安全：`docs/architecture/database-design.md`、`docs/architecture/tenancy-security.md`
- 事件契约与运行时集成：`docs/architecture/event-contracts.md`、`docs/architecture/runtime-integration.md`
- 架构决策记录：`docs/adr/architecture-decisions.md`
- 协作与开发规范：`AGENTS.md`

UI 组件灵感参考 [Rare UI](https://www.rareui.com)。
