# Capability Center V3.0 阶段验收报告

- 仓库：`deep_agent_platform`
- 起始基线：`4ffe1e7`（`0018_global_memory_and_archives`）
- 本轮数据库迁移：`0019_capability_center`（`migrations/versions/0019_capability_center_and_fencing.py`）
- 内核版本：`deep-agent-core@0.4.2`（复用了 `agent.models.client.build_chat_model`、`agent.mcp.adapter`、`agent.mcp.contracts`、`agent.redaction.SecretRef`、`SkillsMiddleware` 与 `HumanInTheLoopMiddleware`）
- 验收日期：2026-12-13

## 1. 交付范围概览

1. **现有功能收尾（Section II）**
   - 混合记忆召回：`PostgresMemoryRepository.search_active_hybrid` 解除最近 200 条候选盲区，复用现有 Qwen3 Embedding + pgvector 余弦相似度与全库词项检索。
   - 自然语言记忆实测：新增无固定编号（`[C-01]` 等）的偏好、历史决策、冲突更新与删除测试。
   - 归档墓碑清洗：`list_tombstoned_records` 与 `MemoryService` 清洗归档 `summary_text`、`constraints`、`decisions`，杜绝已撤销/过期/被覆盖记忆重新暴露。
   - Conversation Index MVP：`search_conversations` + `GET /api/v1/memories/conversations/search`（受 PostgreSQL RLS 隔离）。
   - 运行期记忆策略实时复核：`_resolve_live_memory_policy` 在归档写入与回合后提取阶段均读取最新会话 `MemoryPolicy`。
   - Worker 可靠性：`runtime.runs.fencing_token` 全关键写路径校验（`RUNNING`、助手消息写入、终态提交）、`PostgresRunRepository.quarantine` 修复 `NULL turn_revision` 处理、`worker_reconciler.py` 对账与陈旧快照定期清理。
   - 保留现有内联引用胶囊、回答内独立序号、文末气泡汇总、右侧原件预览 Tab 与高亮定位未改动。

2. **在线模型与凭证管理（Section III）**
   - `capability.model_configs`（RLS）：支持个人、组织、项目级默认 OpenAI-compatible 模型配置（`chat_completions` / `responses`、上下文长度、多模态与推理档位），保留 `DAP_MODELS` 作为兜底与迁移来源。
   - `ModelCatalogService`：统一整合在线模型与静态模型，支持真实连通性测试（`POST /api/v1/model-configs/{id}/test`）、自定义请求头与 `{session_id}` 注入。
   - 凭证中心增强：`POST /api/v1/credentials/{id}/rotate` 密钥轮换、`GET/DELETE /api/v1/credentials/{id}/grants` 授权管理、`authorize_binding` 绑定校验，`USE` 与 `REVEAL` 严格分离（默认 `403` 拒绝明文）。

3. **Skill Center（Section IV）**
   - 遵循 `agentskills.io` 规范（`parse_agentskills_markdown` 校验 YAML frontmatter 与正文）。
   - `capability.skills`、`capability.skill_versions`、`capability.project_skills`（RLS）：支持个人上传、组织发布、ZIP 导入（防 zip-slip/软链逃逸）、Git 固定版本导入。
   - 不可变版本归档：每个版本打包 `.tar.gz` 存入 S3 对象存储，校验 SHA256，支持项目级锁定历史版本与跨缓存清空重装。
   - 沙箱测试与渐进披露：`POST /api/v1/skills/{id}/test` 在真实 Bubblewrap 中验证只读挂载；运行时由 Core `SkillsMiddleware` 仅向模型披露元信息与 `/platform-skills/<slug>/SKILL.md` 路径，正文按需读取。

4. **Connector Center 与动态 MCP 集成（Section V & VI）**
   - 严格区分四类实体：`ConnectorDefinition`、`ConnectorInstallation`、`ConnectorConnection`、`ConnectorGrant`（均启用 `FORCE ROW LEVEL SECURITY`）。
   - 支持个人连接器、组织安装+成员独立授权、组织 Service Identity；支持 Streamable HTTP MCP、受控 stdio MCP（API 共享进程默认 `allow_stdio_mcp=False` 拒绝 `403`，仅隔离 Worker 在 Bubblewrap `--clearenv` 下运行）；支持 `none` / `api_key` / `bearer` / `oauth`（含 OAuth 授权码交换与 `refresh_token` 自动刷新写回 OpenBao）。
   - 安全不变量：个人授权失效/撤销后严格 fail-closed，绝不回退至更高权限的组织服务凭证。
   - 统一动态能力接入：`ConnectorCapabilityProvider` 接入现有 `DynamicCapabilityMiddleware` + `discover_tools`；默认模型请求零 MCP Tool Schema、零外部连接；发现后在同一 Runner/Run/Thread 中按需注入；单次运行调用预算持久化在 `runtime.runs.connector_calls`（跨 Worker 重启不重置）；写操作工具在 `ask` 模式下接入 Core `interrupt_on` 审批且不盲目重试；`PresentationProjector` 仅投影单行中文摘要（`正在调用外部服务` / `已获取外部服务响应`）。

5. **前端设置与能力中心（Section VII）**
   - 复用 `SettingsModal`（宽模态框）、`ModalHost`、`SelectMenu` 与 Rare UI + shadcn/ui，在现有「设置」弹窗内新增「模型服务」「凭证管理」「技能中心」「连接器」四个低频配置页签，未增加主侧栏导航入口，未重做首页与统一聊天输入框。

## 2. 验收场景实测结果（Case 1 – Case 7）

| 场景 | 测试文件 / 方式 | 真实依赖 | 结果 |
|---|---|---|---|
| **Case 1：在线模型配置** | `tests/integration/test_models_and_credentials.py` + `tests/integration/test_v3_acceptance_real_llm.py` | 真实 OpenBao、PostgreSQL RLS、上游 DeepSeek (`deepseek-v4.1-flash`) 与本地 OpenAI 兼容端点 | **PASS**（在线建凭证+建模型+连通测试+真实对话+轮换密钥均通过） |
| **Case 2：个人 Skill** | `tests/integration/test_skill_center.py` + `tests/integration/test_v3_acceptance_real_llm.py` | 真实 MinIO S3、本地 Git 仓库、Bubblewrap 只读沙箱、真实 DeepSeek | **PASS**（首轮提示不含正文、真实模型自主读取 `/platform-skills/.../SKILL.md` 并输出 `AUDIT-PASS-9827`） |
| **Case 3：动态 MCP** | `tests/integration/test_connector_center_and_dynamic_mcp.py` + `tests/integration/test_v3_acceptance_real_llm.py` | 真实本地 Streamable HTTP `FastMCP` 服务、OAuth2 刷新服务、真实 DeepSeek | **PASS**（普通问答零 `mcp__*` schema 与零调用；工单任务经 `discover_tools` 同 Runner 动态加载并查出 `INC-7741`） |
| **Case 4：组合能力** | `tests/integration/test_v3_acceptance_real_llm.py` | 单一统一 Agent 同时调用真实 DeepSeek、Qwen3 Base RAG、Global Memory、FastMCP、个人 Skill 与 Artifact 交付 | **PASS**（同一 Run 生成 `combined_report.md` 成果文件，同时包含 135 元餐补、工单 `INC-8802`、`清风研发组` 署名偏好与 `AUDIT-PASS-9827` 印章） |
| **Case 5：组织隔离** | `tests/integration/test_connector_center_and_dynamic_mcp.py` | 组织安装 + Alice / Bob 各自独立凭证 + PostgreSQL RLS | **PASS**（Alice 仅见 `ALICE_CORP`、Bob 仅见 `BOB_CORP`；撤销 Alice 个人连接后 fail-closed 且不回退；撤销 Grant 后 Bob 即刻受阻） |
| **Case 6：故障恢复** | `tests/integration/test_connector_center_and_dynamic_mcp.py` + `tests/integration/test_v3_wrapup.py` | 重建新 `PlatformContainer` 模拟 Worker 重启 + Core `interrupt_on` + Postgres 预算表 + Fencing Token | **PASS**（`create_ticket` 进入 `WAITING_APPROVAL` 无提前副作用；重启后审批恢复仅执行一次且预算保留为 1；陈旧 fencing token 写入被拒绝） |
| **Case 7：原有功能回归** | Backend pytest（59 项）+ Frontend `tsc` & Vitest（12 文件 43 项）+ Ruff（0 错误） | 完整后端单元/集成与前端单测 | **PASS**（59/59 后端测试、1/1 真实大模型端到端套件、43/43 前端测试全通过） |

## 3. 首轮失败、根因分析与修复记录（遵循 Section IX）

1. **数据库迁移 0019 索引语法与版本号长度超限**
   - **首轮失败**：`alembic upgrade head` 报错 `syntax error at or near "CASE"`，随后报错 `alembic_version.version_num` 超过 `varchar(32)`。
   - **修复**：函数唯一索引中将 `(CASE WHEN ... END)` 用括号包裹；将迁移 revision 缩短为 `0019_capability_center`（22 字符）。
   - **复验**：`alembic downgrade 0018_global_memory_and_archives && alembic upgrade head` 双向通过。

2. **过期运行隔离（`quarantine`）在 `turn_revision IS NULL` 时未生效**
   - **首轮失败**：`test_v3_wrapup.py` 中对过期 `RUNNING` 任务执行对账隔离返回 `quarantined == 0`。
   - **修复**：`PostgresRunRepository.quarantine` 改用 `COALESCE(turn_revision, updated_at) = CAST(:rev AS timestamptz)` 并返回布尔更新结果，`reconcile_tenant_runs` 仅计入确认隔离行。
   - **复验**：`tests/integration/test_v3_wrapup.py` 5/5 通过。

3. **动态 MCP 预算读取签名不匹配 & `FastMCP` 4.x 默认过滤 `Authorization` 请求头**
   - **首轮失败**：`ConnectorCapabilityProvider.remaining_budget` 向 `get_connector_calls(ctx, run_id)` 传入了多余参数；修复后测试中 `FastMCP` 4.2.8 `get_http_headers()` 默认剔除 `authorization` 导致模拟 MCP 服务误判未认证。
   - **修复**：对齐 `get_connector_calls` / `increment_connector_call` 的 `(allowed, remaining)` 契约；测试服务端使用 `get_http_headers(include_all=True)` 验证真实 Bearer Token 透传。
   - **复验**：`tests/integration/test_connector_center_and_dynamic_mcp.py` 通过（含 OAuth 刷新、Alice/Bob 隔离、`WAITING_APPROVAL` 与 Worker 重启恢复）。

4. **在线模型连通测试在需要 `x-opencode-session` 请求头的上游端点返回 HTTP 400**
   - **首轮失败**：Case 1 针对真实 `https://opencode.ai/inference/go/openai/v1` 调用 `POST /api/v1/model-configs/{id}/test` 返回 `400 - Request is missing x-opencode-session`。
   - **修复**：`ModelCatalogService.test_connectivity` 显式传入 `session_id=f"probe-{config_id}"`；`_resolve_secret` 支持解析 OpenBao 凭证中的自定义 `headers`（含 `{session_id}` 占位符）；按目标主机自动区分本地回环与外部代理。
   - **复验**：`tests/integration/test_v3_acceptance_real_llm.py`（Case 1–4）全链路 72.43s 一次通过。

## 4. 验证命令摘要

- 迁移：`alembic upgrade head` -> `0019_capability_center` 成功。
- 真实大模型 4 项端到端验收：`.venv/bin/pytest tests/integration/test_v3_acceptance_real_llm.py -q` -> **1 passed in 72.43s**。
- 后端单元与集成回归（含 Case 5、6、7）：`.venv/bin/pytest tests/unit tests/integration/test_v3_wrapup.py tests/integration/test_models_and_credentials.py tests/integration/test_skill_center.py tests/integration/test_connector_center_and_dynamic_mcp.py tests/integration/test_global_memory_and_archives.py tests/integration/test_project_knowledge_binding.py tests/integration/test_dynamic_agent_runtime.py tests/integration/test_branch_fork.py tests/integration/test_phase2_human_input.py tests/integration/test_phase1_gate1_isolation.py -q` -> **59 passed in 91.42s**。
- 后端代码检查：`.venv/bin/ruff check ...` -> **All checks passed!**。
- 前端类型与单测：`cd apps/web && npx tsc --noEmit && npm test -- --run` -> **12 test files, 43 passed**。

## 5. 已知限制

1. **实时 Chrome 远程调试未开启**：本轮尝试通过 Chrome DevTools 挂载本机 Chrome 验证「设置与能力中心」弹窗时，因宿主机未开启 Chrome Remote Debugging（缺少 `/home/neo/.config/google-chrome/DevToolsActivePort`）未能截屏；前端 4 个新面板已通过 TypeScript 严格检查与 Vitest 组件集成测试（含接口调用与状态切换），待开启 Chrome 远程调试后可补录实机截图。
2. **OAuth 浏览器回调界面**：后端已提供 `/oauth/start` 与 `/oauth/complete` 完整交换与自动刷新链路，前端当前支持直接绑定个人 Token/API Key 与查看连接状态，完整 OAuth 浏览器重定向回调页将在下一阶段联调外部 IdP 时补齐。
3. **复杂 Skill Builder / Marketplace 与专用 SaaS 适配器**：按 V3.0 计划明确延后，本轮优先交付标准 `agentskills.io` 注册表与通用 MCP 连接器体系。
