# Phase 2 Gate 2 验收报告 — Web Agent & Artifact

**结论：Gate 2 通过。** 真实 Excel / Word / PDF / PNG 上传、真实 `deep_agent_cli` Agent 运行、HITL 审批、可交付 `.docx` 产物、LibreOffice PDF 预览、SSE 断线续传、浏览器关闭后后台继续运行，以及默认界面零原始工具日志，均已用真实基础设施验证。

- 验收日期：2026-12-10（Asia/Shanghai）
- 运行环境：WSL2 Ubuntu 24.04，PostgreSQL 17 + pgvector，Redis 7，MinIO，OpenBao，Bubblewrap
- 进程边界：`apps/api`（FastAPI）→ `deep_agent_cli AgentRunner` → Bubblewrap → 只读 Skill 挂载
- 关键约束：Agent 执行未复制或重写 `deep_agent_cli`，内核契约修改数为 `0`

---

## 1. 交付范围

| 能力 | 实现位置 | 验收结果 |
|---|---|---|
| Conversation / Branch / Message / Run 持久化 | `migrations/versions/0003_phase2_web_agent_artifact.py`、`packages/platform_core/adapters/postgres/phase2_repositories.py` | 真实 PostgreSQL 写入/读取通过 |
| 后台运行与 7 类控制命令 | `agent_run_service.py`、`apps/api/routers/v1_agent.py` | `approve/reject/submit_human_input/steer/follow_up/pause/cancel` 接口通过 |
| SSE 实时事件 + `Last-Event-ID` 断线续传 | `apps/api/routers/v1_agent.py`、`packages/runtime_adapter/event_projector.py` | 重放严格递增、去重、终态边界正确 |
| ChatGPT 式附件上传 / Library | `LibraryFileService`、`AttachmentTray`、`LibraryPickerModal` | 4 类真实文件上传与文件库复用通过 |
| Office 产物与预览 | `ArtifactService`、`docx-ooxml-author` Skill、`LibreOfficePreviewAdapter` | 生成真实 `.docx`，下载可解析，PDF 预览可用 |
| Rare UI / Streamdown 工作台 | `apps/web/src/components/chat/WorkspaceApp.tsx` | 生产构建、审批弹窗、产物 Inspector 通过 |
| Attention Management Level 0/1 | `PresentationProjector`、`AiStatus`、`StreamingResponse` | 默认界面无原始 stdout/参数/exit code |

---

## 2. 自动化验证结果

| # | 验证项 | 实际命令 | 结果 |
|---|---|---|---|
| 1 | 静态检查 | `uv run ruff check packages apps tests` | **All checks passed** |
| 2 | 后端单元 + Runtime 契约 + Gate 2 真实全栈集成 | `HOME=/tmp/dap-gate2-home uv run pytest tests/unit tests/contract tests/integration/test_phase2_web_agent_artifact.py -q` | **12 passed, 0 failed（8.71s）** |
| 3 | Gate 1 多租户隔离回归 | `HOME=/tmp/dap-gate2-home uv run pytest tests/integration/test_phase1_gate1_isolation.py -q` | **2 passed, 0 failed（4.25s）** |
| 4 | 前端 TypeScript | `npm run typecheck` | **0 errors** |
| 5 | 前端单元/交互测试 | `npm test` | **6 passed, 0 failed（2 test files）** |
| 6 | 前端生产构建 | `DAP_API_ORIGIN=http://127.0.0.1:28001 npm run build` | **Compiled successfully**，`/` 与 `/icon.svg` 静态路由生成 |
| 7 | 真实模型 live 后端链路 | 见 §3.1 | **COMPLETED**，产物 `live_report.docx` |
| 8 | 浏览器审批 → 完成状态切换 | 见 §3.2 | **COMPLETED**，无需刷新，active surface 自动收起 |
| 9 | 浏览器关闭后运行存活 | 见 §3.3 | **COMPLETED**，重开页面消息/产物完整 |
| 10 | 默认界面无原始工具日志 | 浏览器 `document.body.innerText` + SSE 断言 | **无泄漏** |

> 说明：本机 `/home/neo/.deep-agent` 对当前工具沙箱不可读，`deep_agent_cli` 的沙箱布局会校验 `~/.deep-agent/skills`。测试进程使用可写的隔离 `HOME=/tmp/dap-gate2-home`，不改变任何业务代码或用户目录权限。

---

## 3. 真实运行证据

### 3.1 真实模型 + 真实基础设施（后端）

- API：持久化 `127.0.0.1:28000`，真实模型 `deepseek/deepseek-flash`
- 上传：真实 `.xlsx`（`Budget!B2 = 98765`）
- 运行：`run_e7d50820dc434a95b823` → `PREPARING → RUNNING → COMPLETED`（约 9 秒）
- 产物：`live_report.docx`（`art_3954f0395f0e46258f0e`），Agent 回复明确引用读取到的 `98765`
- SSE：检查全量事件流，`INTERNAL_RAW...`、`openpyxl.load_workbook`、`exit_code` 均不出现
- 结论：真实 LLM → 真实 Bubblewrap → 真实文件读取 → 真实 `.docx` 生成链路贯通

### 3.2 审批 → 完成状态切换（浏览器，最终构建）

- 文件：通过 Library Picker 复用 `budget.xlsx`、`brief.docx`、`spec.pdf`、`chart.png`
- 模式：`审批: 询问`
- 运行：`run_e8e01adbe5894dbcb66c`，待确认操作直接在运行区展开，显示 `操作：execute`
- 批准后：`COMPLETED`，`active-run-surface` 从 DOM 移除，助手消息与 `summary_report.docx` 产物卡直接出现，**无需刷新页面**
- 控制台：**0 errors**（仅 Motion 库的 `blur(-0.01px)` 精度 warning）
- 界面证据：[`gate2-inline-approval.png`](./gate2-inline-approval.png)、[`gate2-model-picker.png`](./gate2-model-picker.png)、[`gate2-model-picker-dark.png`](./gate2-model-picker-dark.png)、[`gate2-theme-toggle-light.png`](./gate2-theme-toggle-light.png)、[`gate2-theme-toggle-dark.png`](./gate2-theme-toggle-dark.png)、[`gate2-theme-dark.png`](./gate2-theme-dark.png)

### 3.3 浏览器关闭不终止运行

- 以 `审批: 自动` 启动 `run_a6fd0e0dd61048f18435` 后立即关闭浏览器
- 关闭后通过 API 轮询：运行继续执行并到达 `COMPLETED`
- 重开浏览器：会话列表、用户消息、助手消息、`summary_report.docx` 产物卡与预览均完整
- 结论：运行生命周期归属后台服务，不依赖 SSE 连接或浏览器页面

### 3.4 产物与预览

- 下载的 `.docx` 可被 `python-docx` 解析，正文包含 `Budget=125000`、`Pages=1`、`Image=(64, 64)`、`SkillRO=True`
- `/api/v1/artifacts/{id}/preview` 返回 `application/pdf` 且以 `%PDF-` 开头；浏览器 Artifact Inspector 内嵌 PDF 正常渲染
- 只读 Skill 挂载验证：`/platform-skills/docx-ooxml-author/SKILL.md` 可读，Skill 目录不可写
- 界面证据：[`gate2-frontend.png`](./gate2-frontend.png)

---

## 4. 本轮发现并修复的 Gate 2 缺陷

### 4.1 SSE 终态竞态导致 UI 永久停留在运行态

**现象**：审批后运行实际 `COMPLETED`，但浏览器仍显示“命令执行完成”与暂停/取消按钮，消息和产物只有在手动刷新后才出现。

**根因**：后台服务先更新 `runtime.runs.status = COMPLETED`，随后才持久化 `RunCompleted` 事件。SSE 重连在两者之间观察到终态并直接返回，客户端永远收不到边界事件。

**修复**：
- `agent_run_service.py`：先追加助手消息，再 `flush_terminal()` 持久化边界事件，最后更新 run 终态；
- 失败分支同样先发布 `RunCompleted(FAILED)`，再写终态。

**回归**：`docs/architecture/event-contracts.md` §4 新增终态边界顺序不变量。

### 4.2 前端审批后从 `sequence=0` 重连

**现象**：审批后重新订阅会重放旧的 `ApprovalRequired`，可能让 UI 显示过期审批或错过后续事件。

**修复**：
- `WorkspaceApp.tsx` 按 `run_id` 记录最后收到的 `sequence`，审批/继续后从该序列续传；
- `api.ts` 在流“无边界事件正常关闭”时按退避重试，而不是直接结束；
- 新增 `apps/web/src/__tests__/stream.test.ts`，覆盖“无终态关闭 → 从最后序列重连”和“终态事件停止重连”。

### 4.3 前端控制台错误与 favicon 缺失

- `ai-status.tsx` 将 three-bar `motion.line` 的 `y1` 属性动画改为 `motion.rect` 的 `scaleY` 动画，消除 SVG `y1="undefined"` 控制台错误；
- 新增 `apps/web/src/app/icon.svg`，消除 `/favicon.ico` 404。

### 4.4 HITL 审批改为内联展开，移除运行区“取消”

- `InlineApproval` 在 `WAITING_APPROVAL` 时直接展示待执行操作与 `拒绝` / `允许执行`，不再需要“查看并确认”二次点击；
- 运行区只保留 `暂停`，移除重复的 `取消` 按钮；Composer 的停止按钮仍作为快速取消入口；
- 新增 `apps/web/src/__tests__/workspace.test.tsx` 内联审批测试。

### 4.5 模型目录供应商修复与 Rare UI 全量接入

- **供应商问题根因**：`DeepAgentModelFactory` 读取了不存在的 `Settings.models`，回退到 `llm_default` 并硬编码 `provider="deep-agent-cli"`，导致 Model Picker 显示内部适配器名与 “Configured default model profile”。
- **修复**：枚举 `Settings.list_profiles()`，按 `profile.source` 映射真实供应商（DeepSeek / OpenAI / …），仅展示上下文窗口、图片输入、推理等真实能力；默认 profile 排首位；前端同时对旧 API 响应隐藏 `deep-agent-cli`、去掉模型 ID 的供应商前缀。
- **主题**：侧栏使用 Rare UI 官方 `Toggle theme` 按钮（半圆亮度图标）一键切换；About → 外观保留官方 `ThemeSelector` 预览选择。`ThemeProvider` 使用 `html.dark` + `localStorage`，Tailwind 改为 class-based dark variant，所有组件统一跟随。背景色固定为：浅色聊天区 `#ebebeb` / 菜单栏 `#ffffff`，深色聊天区 `#121212` / 菜单栏 `#000000`。
- **聊天区几何**：聊天区为 `rounded-[45px]` + `corner-shape: squircle` 的大卡片，外部留 8px 画框边距；菜单为 `rounded-[23px]` 卡片，1280px 视口下宽 `360px`，配合 8px 画框与 8px 间距得到与 Rare UI 文档页一致的 `360 : 896` 菜单/聊天比例。侧栏与聊天区取消 `border-r`，仅用底色差异区分。截图见 [`gate2-ratio-light.png`](./gate2-ratio-light.png)、[`gate2-ratio-dark.png`](./gate2-ratio-dark.png)。
- **可见性修正**：`PromptBox` 增加双层阴影与更高对比边框（浅色/深色分别配置），附件卡增加 `shadow-sm`，弹窗改为 `shadow-2xl + ring`，修复白底上输入框“看不见”的问题。
- **AI Kit 覆盖**：`AIStatus`、`PromptBox`、`StreamingResponse`、`ModelPicker` 已在用；新增 `FluidOrb`（空会话）、`MatrixOrb`（录音监听）、`GridReveal`（图片产物加载）、`WebSearch`（回答中的真实引用来源）、`VoiceNote`（语音附件播放）与 `VoiceRecorderButton`（MediaRecorder 录音上传）。
- **回归**：`npm test` 17 passed；`npm run typecheck` 0 errors；`npm run build` 成功。

### 4.6 shadcn/ui Human Interaction + Command Palette

- 初始化官方 shadcn/ui `base-nova`（Base UI）配置，实际安装 `questionnaire`、`field`、`input`、`input-group`、`textarea`、`input-otp`、`collapsible`、`alert-dialog`、`attachment`、`message-scroller`、`trace`、`command`、`dialog`、`tooltip`、`kbd`、`toggle` 等组件。
- 新增统一 `InteractionHost`：审批使用逐项决策 + 二次 `AlertDialog` + 批量提交 + 单行回执；结构化 human input 使用 `Questionnaire` / `Field` 表单；secret 字段只走 `POST /api/v1/runs/{run_id}/human-input` 独立通道，不进入普通 values、run_commands、run_events、审计 metadata 或模型上下文。
- `MessageScroller`、`Attachment`、`Trace` 已替换聊天区手写滚动/附件/过程展示；Trace 仅按需读取 `ActivitySummaryUpdated`。
- 全局搜索入口移入 Header（`Search` 图标），删除了独占一行的侧栏搜索项；`Ctrl/Cmd+K` 与按钮打开同一 Command Palette。面板 640px 宽、56px 搜索区、40px 结果项、36px 固定 footer、16px 圆角、22vh 顶部定位、40% 遮罩 + 2px blur，搜索/空/错误状态与焦点恢复均已验证。截图见 [`gate2-command-palette.png`](./gate2-command-palette.png)、[`gate2-command-palette-dark.png`](./gate2-command-palette-dark.png)。
- 实测：`tests/integration/test_phase2_human_input.py` 通过；后端单元/契约/Gate 1/Gate 2 + human-input 合计 **20 passed**；前端 Vitest **17 passed**；`typecheck` 与生产构建通过。
- **长按思考强度**：`PromptBox` 的 `quick/think/deep` 已贯穿 `StartRunRequest.reasoning_effort` → `runtime.runs.reasoning_effort`（migration `0004`）→ 模型 profile 的 `reasoning_efforts` → `build_chat_model`；真实 long-press 实测 run 记录为 `deep`。

---

## 5. 已知限制（不阻塞 Gate 2）

1. **持久化 API 已重启并加载本轮修复**：2026-12-10 通过 `busctl --user --address=unix:path=/run/user/1000/bus call ... Manager.RestartUnit` 完成 `deep-agent-platform-api.service` 重启（当前 shell 的 `systemctl --user` 私有总线不可达）；`/api/v1/models` 已返回 47 个真实 profiles（首项 `DeepSeek / deepseek-flash`），新建会话 + 真实模型运行已完成（`restart-ok`）。
2. **真实模型验收使用 `deepseek/deepseek-flash`**；UI 审批/关闭浏览器场景使用确定性脚本模型，以便可重复验证状态机。两者都经过真实 `deep_agent_cli`、Bubblewrap、PostgreSQL、Redis、MinIO 与 Office Skill。
3. **PPTX Skill 未纳入本轮真实产物验收**：本轮真实产物为 `.docx`；`pptx-ooxml-author` 的接入路径与 DOCX 相同，但未生成真实 `.pptx`。
4. **OpenBao 重启后需解封**：沿用 Gate 1 限制，WSL 重启后需运行一次解封流程。
5. **Motion 库 warning**：`filter: blur(-0.01px)` 为 Rare UI 动画的浮点精度提示，不影响功能与视觉。

---

## 6. Gate 2 判定

| Gate 2 验收条件 | 结果 |
|---|---|
| 真实 Excel / Word / PDF / Image 上传 | **通过**（4 类真实文件） |
| 真实 Agent 运行（非 Mock Loop） | **通过**（`deep_agent_cli` + Bubblewrap） |
| 可用产物（下载/预览） | **通过**（真实 `.docx` + LibreOffice PDF） |
| 浏览器关闭不中断运行 | **通过**（关闭后 `COMPLETED`，重开可见） |
| 默认 UI 零原始工具日志 | **通过**（后端 SSE + 浏览器 DOM 双重断言） |
| SSE 重连/去重/顺序 | **通过**（后端集成 + 前端回归） |
| 审批 / 继续 / 取消控制 | **通过**（HITL 审批闭环） |

**Gate 2：PASSED。**
