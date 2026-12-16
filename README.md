# Deep Agent Platform

面向个人与企业团队的 **Agent 原生协作工作空间**。

Deep Agent Platform 围绕 **组织 / 个人 / 项目多级资源作用域（Scoped RBAC）**，将 **智能体深度对话**、**多 Agent 群聊与角色托管会话**、**可视化可控自动化工作流**、**资料空间** 与 **全局注意力中心** 统一在同一个多租户安全执行底座上，支持工作流从单次探索对话平滑演进为团队协同、人工托管推进与可重复调度的固化流程（`Explore → Execute → Converge → Evolve`）。

---

## 核心产品能力

### 1. 智能体工作空间、外置附件集合与分支探索

- **统一极简体验**：深浅主题自适应、全局统一胶囊输入框（支持图片、音频、视频、文档附件与语音输入）、侧栏项目文件夹归类与近期对话自动摘要、置顶与快捷管理。
- **深度执行与可信溯源**：依托 Bubblewrap (`bwrap`) 隔离沙箱执行代码与文档处理（DOCX / XLSX / PPTX / PDF / HTML），折叠展示思考过程与执行耗时；联网与知识库结论支持内联引用卡片与原文查看。
- **消息外置附件集合与分支探索**：附件从消息气泡内剥离为外置扇形堆叠卡片（`ChatAttachmentDeck`），支持自适应折叠数量展示、悬停/点击展开、一键预览及批量下载；支持在任意消息节点分叉探索多条路径并对比收束，全链路遵循 **配置时授权、运行时自主执行、越权直接拒绝** 原则。

![智能体工作空间、外置附件集合与对话流](docs/screenshots/workspace-home.png)

---

### 2. 多 Agent 群聊协同与角色托管会话

- **平台级群聊交互协议**：内置研发、研究、创意、决策等角色预设，支持 `@成员`、`@全体` 顺位接力分工、受控跨角色委派、Discord 式轻量化外置引用与 Message Spotlight 跳转高亮。
- **团队扩展与群聊治理**：支持自定义角色与自建团队管理、生成并加入可分享邀请链接，以及群创建者专属群聊管理（成员移除与解散群聊）。
- **角色异步托管与接管态**：群聊角色可创建、恢复并异步推进多个独立托管会话；进入托管会话默认呈现代理持续执行中的半锁定接管态（Takeover），可随时滚动回看历史或一键「接手会话」取回控制权；点击群聊顶部标题即可在右侧展开悬浮活动面板追踪实时进度，同时通过 Fail-Closed 隐私墙严格隔离每位成员的个人记忆、个人资料与私有凭证。

![多 Agent 群聊协同与悬浮活动面板](docs/screenshots/group-collaboration.png)

---

### 3. AI 原生可控自动化工作流

- **Canvas-first 画布优先工作空间**：细密双层点阵背景与鼠标径向高亮、方向流动连线、自适应节点聚焦（Adaptive Node Focus）、远视角缩略分级显示（LOD）、小地图总览、`Ctrl+Z` / `Ctrl+C` / `Ctrl+V` / `Delete` 快捷键编辑，以及普通/专注模式共用的一体化磨砂玻璃浮动 AI 助手。
- **完整企业级节点体系**：
  - `输入` / `文件解析`（确定性解析 Excel、CSV、PDF、Word、PPT、Markdown、JSON 及模板结构）
  - `LLM`（支持模型与思考强度配置、结构化 JSON Schema 输出）
  - `Python 代码 / 校验`（零 Token 安全沙箱，内置语法高亮、行号与 `.py` 脚本导入）
  - `知识检索` / `工具调用`（区分个人与组织已授权连接器，涵盖原生 SMTP 邮件与受控浏览器会话等能力）
  - `条件分支`（可视化 `IF / ELIF / ELSE` 多路规则与表达式同步）
  - `人工确认`（支持多渠道提醒、自定义审批表单、带附件审核及结果/原因回传）
  - `子工作流`（引用已有工作流作为可复用节点接入）
  - `成果输出`（支持交互式 HTML 表单/报告渲染、Word、Excel、PPT、Markdown、JSON）
- **状态机与三 Tab 配置结构**：支持共享状态 Reducer（`replace / append / merge`）、受控循环回退与停滞熔断；加宽节点配置面板统一拆分为 **基础设置 / 高级设置 / 执行详情** 三个 Tab，完整呈现耗时、Token 用量、节点运行日志与输出摘要。
- **不可变版本与调度执行**：每次发布生成独立不可变版本，支持版本切换、编辑版本名称、正式运行及 Cron 定时执行调度，并依托 Temporal 实现持久运行与故障恢复。

![AI 原生工作流画布、版本管理与三 Tab 代码节点配置](docs/screenshots/workflow-canvas.png)

![Canvas-first 专注模式、磨砂 AI 助手与多分支循环总览](docs/screenshots/workflow-branching.png)

---

### 4. 统一资源管理、大屏文件预览与全局注意力中心

- **统一扁平资源列表**：资料、群聊、工作流三端采用一致的页头、胶囊主操作按钮、搜索/筛选/排序工具栏、Flat Resource List、统一操作菜单与底部翻页，兼顾各自业务字段与清晰层级。
- **独立大屏文件预览**：资料页点击文件弹出大尺寸居中 Lightbox 预览弹窗，统一支持图片、PDF、Word、PPT、Excel、HTML、Markdown、代码与媒体文件的阅读/源码切换、缩放分页与下载，关闭后无感恢复列表位置与筛选状态。
- **全局注意力中心（Attention Center）**：右下角可拖拽吸附悬浮球与自适应防裁切展开面板，基于统一阻塞投影与 Redis SSE 实时推送实现 Human-in-the-loop 与异常阻塞的树状归属聚合、24 小时非 AI SQL 动态概览（默认零额外 LLM 消耗）及精准定位跳转高亮。

![统一工作流资源列表与全局注意力中心](docs/screenshots/attention-center.png)

![资料空间与独立大屏居中文件预览](docs/screenshots/library-preview.png)

---

### 5. 多级资源作用域、Scoped RBAC 与安全底座

- **三层统一作用域（ResourceScope）**：统一抽象 **组织（Organization）/ 个人（Personal）/ 项目（Project）** 能力边界，将组织治理权限与项目业务权限严格分离；支持同租户跨项目显式授权引用（`ResourceLink`），不复制实体且不因关联而隐式扩大权限。
- **细粒度权限与执行收敛**：底层支持 Discover / Read / Use / Edit / Manage / Share / Reveal 权限分离；统一执行授权上下文（`ExecutionAuthContext`）在单 Agent、群聊委派、工作流、子工作流、Temporal Worker 与定时任务间单向衰减，越权即时拒绝。
- **隔离与智能检索底座**：PostgreSQL 17 行级安全（RLS）+ `pgvector`、本地 Qwen3 嵌入与重排检索 sidecar（`apps/retrieval`）、Bubblewrap (`bwrap`) 沙箱、OpenBao 密文凭证保险库（Use/Reveal 严格分离）与全链路审计日志。

---

## 系统架构

```text
apps/web                 Next.js + React + TypeScript 前端工作空间（对话 / 群聊 / 资料 / 工作流画布 / 注意力中心）
apps/api                 FastAPI 控制面（REST API + SSE 实时事件流）
apps/agent_worker        隔离 Agent 执行面（Bubblewrap 沙箱 + deep-agent-core）与 Temporal Worker
apps/retrieval           本地 Qwen3 向量嵌入与重排检索 sidecar 服务
apps/knowledge_worker    知识文档异步解析与向量索引 Worker
packages/platform_core   平台领域与模块化单体（身份、租户、作用域 RBAC、会话、群组、知识库、工作流、注意力、审计）
packages/runtime_adapter 平台能力与 deep-agent-core 的动态按需适配层
packages/contracts       跨进程共享契约与事件模型
```

数据与基础组件：**PostgreSQL 17**（RLS + `pgvector` + LangGraph Checkpointer）、**Redis 7**（缓存 + SSE Pub/Sub）、**S3 / MinIO**（文件与交付成果存储）、**OpenBao**（凭证密文托管）、**Temporal**（工作流持久编排）。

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

# 5. （可选）启动本地 Qwen3 检索 sidecar
uvicorn apps.retrieval.main:app --host 127.0.0.1 --port 39141

# 6. 启动 Web 工作空间
cd apps/web && npm install && npm run dev
```

> 本机原生 systemd 服务部署参见 [原生服务手册](infrastructure/systemd/native/README.md)，模型与凭证配置参见 [运行部署手册](docs/architecture/runtime-deployment.md)。

### 回归测试

```bash
# 后端单元测试与核心契约/集成测试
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
