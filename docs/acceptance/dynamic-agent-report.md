# Dynamic Agent Runtime、实时流式与项目知识绑定验收报告

- 日期：2026-12-13
- 内核版本：`deep-agent-core==0.4.2`（新增公共 `extra_middleware` 扩展点，提交于 `../deep_agent_runtime` `2bcc8792`，`vendor/deep_agent_core-0.4.2-py3-none-any.whl` 锁定校验通过）
- 平台提交：`fed639f`（Dynamic Agent Runtime + Sprint 0 实时流式）+ P0-1（`0017_project_knowledge_spaces`）
- 真实模型与检索服务：`opencode-go/deepseek-v4.1-flash` + 本地 Qwen3 Embedding / Reranker（`127.0.0.1:39141`）+ PostgreSQL 17 + Redis + SeaweedFS + OpenBao + Temporal

---

## 1. 核心架构变更

1. **最小必要 Core 扩展（`deep-agent-core==0.4.2`）**
   - `AgentSpec` / `create_agent` 增加 `extra_middleware: Sequence[AgentMiddleware] | None = None`，拒绝覆写内核保留中间件，子 Agent 默认清空 `extra_middleware=()`。
   - 保持 Core 零平台业务依赖；`./scripts/verify_core_release.sh` 与 `tests/unit/test_core_dependency_boundary.py` 均通过。
2. **三层动态能力模型（Dynamic Agent, Static Core, Lazy Capabilities）**
   - 契约层（`packages/contracts/capabilities.py`）区分四类边界：`ToolCapabilityManifest`、`SkillCapabilityRef`、`ConnectorCapabilityRef`、`CredentialConsumerRef`。
   - 运行时中间件（`packages/runtime_adapter/dynamic_capabilities.py`）：
     - 提供轻量级 `discover_tools(query: str)` 工具，按 `RuntimeScope`、Manifest 与实时授权过滤，零额外 LLM 调用。
     - 通过 LangChain `wrap_model_call` / `awrap_model_call` 与 `wrap_tool_call` / `awrap_tool_call` 在下一次模型请求动态注入 `search_knowledge` Tool Schema 与渐进披露的 `KNOWLEDGE_INSTRUCTIONS`。
     - 能力状态（`run_id`、`branch_id`、`capability_id`、`capability_version`、`activation_state`、`authorized_scope`、`remaining_budget`）存入 LangGraph Checkpoint 私有通道，支持安全停用、实时撤权校验与 Worker 重启恢复。
3. **知识库范围语义与项目知识空间绑定（P0-1）**
   - 解除 `run.knowledge_space_id` 与 RAG 工具装配的静态绑定；默认范围包含用户 Base 文件库及当前项目显式绑定的知识空间，绝不自动扫描独立知识库或跨租户空间。
   - 新增迁移 `0017_project_knowledge_spaces`（`ENABLE` + `FORCE ROW LEVEL SECURITY`）与 `GET/PUT/DELETE /api/v1/knowledge/projects/{project_id}/spaces`，接入 `AgentRunService.project_space_resolver` 并在读取时实时复核项目成员权限。
   - `MemoryPolicy` 明确解耦 `allows_cross_session_recall` 与 `allows_file_knowledge_search`，关闭全局记忆不影响普通文件知识检索。
4. **Sprint 0：正文流式、思考流式与缩进可展开思考过程**
   - `PresentationProjector.on_delta` 支持 Core `StreamDeltaCallback` 的累积 `assistant`/`reasoning` 转增量，新增 `PresentationEventType.THINKING_DELTA`，并增加 `GET /api/v1/runs/{run_id}/trace` 轻量接口。
   - `_CoalescingRunEventSink` 调优聚合窗口（`32` 字符 / `60ms`），严格保证思考、正文、工具状态与结束事件顺序。
   - Next.js `next.config.ts` 将 `/api/v1/:path*` 代理移至 `fallback` 并设置 `compress: false`，由零缓冲 Route Handler（`apps/web/src/app/api/v1/runs/[runId]/events/route.ts`）直通 SSE；`WorkspaceApp.tsx` 按 `runId` 去重订阅，消除 `net::ERR_ABORTED`。
   - `StreamingResponse` 修复 CJK 无空格流式切词并支持流式 Markdown 表格；`RunTrace` 无步骤且无思考时自动隐藏，展开 `执行过程` 后以缩进同动效呈现 `正在思考`/`思考过程`（点击二次展开思考正文），同阶段步骤原地更新。

---

## 2. 真实模型动态加载与 Token 对比实测

| 验收用例 | 真实模型与环境 | 核心结果 |
|---|---|---|
| **Case 1：普通问答（`解释 Python GIL。`）** | `deepseek-v4.1-flash` | 仅 1 次模型调用；未注入 `search_knowledge` Schema 与 RAG 指令；`embedding_calls=0`、`rerank_calls=0`。与静态常驻 RAG 同口径对比：单轮默认节省 **59 input tokens**、系统提示减少 **245 chars**（动态加载后 `search_knowledge` schema +352 chars、RAG 指令 +312 chars，合计 +531 input tokens）。 |
| **Case 2：未选知识库的自主资料问答** | `deepseek-v4.1-flash` + Qwen3 | Call 1 仅含 `discover_tools`（13 工具）；自主发现并加载 `search_knowledge`（Call 2 变为 14 工具）；正确检索 Base 中《差旅报销规定》，回答 **每人每晚 480 元（TRV-HZ-01）[K1]**，记录 3 条来源引用。 |
| **Case 3：任务执行中动态加载 RAG** | `deepseek-v4.1-flash` + Qwen3 | Call 1 先调用 `read` 检查工作区申报单（此时无 RAG Schema/指令）；Call 2 自主调用 `discover_tools`；Call 3 起在同一 Run / Runner / Thread 中动态加载 `search_knowledge` 完成比对，未丢失上下文。 |
| **Case 4：显式知识库范围** | `deepseek-v4.1-flash` + Qwen3 | 4a 普通问答不强制调用 RAG（`embedding_calls=0`）；4b 显式选定独立空间「研发规范库」仅命中 `dev_standard.md`（REV-204），对 Base 中的杭州住宿标准明确拒答，零跨库混入。 |
| **Case 5：多租户隔离与撤权** | 真实双租户 + 集成测试 | Tenant A 命中 480 元，Tenant B 仅命中 720 元；跨租户查询 `/sources` 返回 `404`；权限撤销后已加载工具在 `wrap_tool_call` 被实时拦截。 |
| **Case 6：Worker 暂停/重启恢复** | 真实模型 + 多进程 Temporal Worker | 重启前预算剩余 `4`，重建 Runner 恢复后预算仍为 `4` 且 `search_knowledge` 自动恢复可用，副作用文件 `side_effect.log` 仅写入 1 次（无重放）。 |
| **P0-1：项目知识空间绑定** | PostgreSQL RLS + FastAPI | `test_project_knowledge_binding.py` 通过：项目对话默认检索 `Base` + 项目绑定空间，排除未绑定独立空间，跨租户访问返回 403/404，解绑后即时生效。 |

---

## 3. 真实浏览器流式与 UI 验收结果

在 `http://127.0.0.1:23000/` 实机 Chromium 复验（后端 Uvicorn + Agent Worker + Qwen3 + Next.js）：
- **零 SSE 中断**：`/api/v1/runs/{run_id}/events?after_sequence=0` 全程 HTTP `200`，`net::ERR_ABORTED = 0`。
- **实时思考与正文流式**：`深入思考` 档位下，思考过程从 `t = 3.9s` 起每 ~600ms 持续增长（`534 → 768 → 982 → ... → 5141` chars）；展开 `执行过程` 可见缩进同动效 `正在思考`（`data-status="running"`），点击二次展开可实时查看推理内容。
- **动态 RAG 过程与刷新持久化**：无选库提问触发 `正在准备执行环境` → `正在思考` → `正在检索相关资料` → 原地更新为 `已找到 3 条相关依据`（`执行过程 · 1 步`）→ 流式正文 + `来源引用 · 1`；无 `discover_tools` / Middleware / 原始工具 JSON 泄漏；页面刷新后 `执行过程`、嵌套 `思考过程` 与 `来源引用` 完整持久化。

---

## 4. 自动化测试结果

- 内核仓库（`../deep_agent_runtime`）：`pytest` **117 passed**
- 平台单元与契约测试（`.venv/bin/pytest tests/unit tests/contract -q`）：**63 passed**
- 平台动态能力、项目绑定与回归集成测试：`test_dynamic_agent_runtime.py`、`test_project_knowledge_binding.py`、`test_agent_knowledge.py`、`test_knowledge.py`、`test_worker_restart.py`、`test_branch_fork.py`、`test_phase2_human_input.py`、`test_phase2_web_agent_artifact.py`、`test_phase1_gate1_isolation.py` 全部通过
- 前端类型检查与单测（`cd apps/web && npx tsc --noEmit && npm test -- --run`）：**31 passed**
- 代码与边界校验：`./scripts/verify_core_release.sh` 与 `.venv/bin/ruff check packages apps tests` 零错误

---

## 5. 已知限制

1. 当前本机开发环境仅配置 1 个模型（`deepseek-v4.1-flash`，即使在 `快速` 档位仍输出少量推理 token），因此无思考且无工具的空 `执行过程` 隐藏逻辑由 Vitest 组件单测覆盖，待多模型配置后补实机对照。
2. 组织共享知识空间、全局长期记忆与跨压缩归档召回属于后续阶段（P0-2 及 P1）。
3. `discover_tools` 当前已接入 RAG 工具能力，MCP 连接器与用户上传 Skill 的动态发现接入将在 P1-2 完成。
