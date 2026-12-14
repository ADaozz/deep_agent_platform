# 需求追踪矩阵 — V4.0 完成基线

- 基线：`deep_agent_platform` V4.0（`0023_groups_and_quotas`），单仓内核 `packages/deep_agent_core/`
- 日期：2026-12-14
- 状态定义：
  - **VERIFIED**：本轮真实运行通过，有命令/结果。
  - **IMPLEMENTED**：有实现，但本轮未完成充分验收。
  - **PARTIAL**：只有部分链路或部分数据模型。
  - **PLANNED**：只有设计/文档。
  - **MISSING**：没有实现。
  - **BROKEN**：有实现，但存在明确缺陷。
- 规则：页面占位、数据库表、接口声明、设计文档均不记为 VERIFIED。

## 1. 汇总

| 状态 | 数量 |
|---|---:|
| VERIFIED | 62 |
| IMPLEMENTED | 6 |
| PARTIAL | 6 |
| PLANNED | 0 |
| MISSING | 0 |
| BROKEN | 0 |
| **合计** | **74** |

## 2. 多租户、组织与个人空间

| ID | 需求 | 当前实现 | 源码 | 现有测试 | 实际验证 | 状态 | 缺口和实施计划 | 依赖 | 阶段验收 |
|---|---|---|---|---|---|---|---|---|---|
| TEN-01 | 个人工作空间 | Tenant + Workspace(kind=personal) + RLS | `domain/tenancy.py`、`tenancy_service.py`、`0001` | Gate 1 | Gate 1 通过个人 WS 隔离 | VERIFIED | — | 身份与 RLS | 组织内外访问矩阵无越权 |
| TEN-02 | 组织/团队工作空间 | Tenant、team workspace、membership | 同上 | Gate 1 | Gate 1 通过 | VERIFIED | 组织配额未实现 | 身份与 RLS | 组织内外访问矩阵无越权 |
| TEN-03 | 项目与项目成员 | Project + ProjectMember + API + 项目知识空间/默认模型/文件绑定与归档（`0017`/`0020`） | `domain/tenancy.py`、`v1.py`、`ProjectDrawer.tsx`、`agent_run_service.py` | Gate 1 + `test_sprint_f2_spaces_projects_convergence` + 22-case Case 16 | 项目内对话自动继承知识空间/模型/成员权限及撤权实测通过 | VERIFIED | — | 身份与 RLS | 组织内外访问矩阵无越权 |
| TEN-04 | Owner/Admin/Member/Guest 与项目角色 | `TenantRole`、`ProjectRole`、RBAC | `domain/rbac.py` | 单元 + Gate 1 | 通过 | PARTIAL | Guest 细粒度策略未单独验收 | 身份与 RLS | 组织内外访问矩阵无越权 |
| TEN-05 | DB/Checkpoint/S3/Redis/OpenBao 隔离 | RLS、scoped checkpointer、S3 prefix、Redis key、Vault grant | `adapters/*` | Gate 1 | Gate 1 五类边界通过 | VERIFIED | 索引/知识空间隔离待 Phase 4 | 身份与 RLS | 组织内外访问矩阵无越权 |
| TEN-06 | 组织/用户配额 | `governance.quotas`（RLS `0023`）+ `QuotaService` + `GET/PUT /api/v1/quotas` + `/usage` + HTTP 429 服务端拦截 | `0023_groups_and_quotas.py`、`adapters/postgres/quotas.py`、`quota_service.py`、`v1.py` | `test_stage5_hardening.py` | 管理员调整配额、普通成员 403 拒绝、超额 429 拦截实测通过 | VERIFIED | — | 身份与 RLS | 组织内外访问矩阵无越权 |
| TEN-07 | 审计 | `audit.audit_events`、append-only 权限 | `domain/audit.py`、`0001` | Gate 1 + Phase 2 | 通过 | VERIFIED | 前端审计页未做 | 身份与 RLS | 组织内外访问矩阵无越权 |
| TEN-08 | 生产禁用开发令牌 | 生产强制外部 JWKS，开发路由不注册 | settings.py、main.py | test_api_settings、Gate 1 | 路由 404 且 OpenAPI 不含该路径 | VERIFIED | 外部 IdP 实测 | 身份与 RLS | 组织内外访问矩阵无越权 |

## 3. Agent 对话与 Conversation Graph

| ID | 需求 | 当前实现 | 源码 | 现有测试 | 实际验证 | 状态 | 缺口和实施计划 | 依赖 | 阶段验收 |
|---|---|---|---|---|---|---|---|---|---|
| CONV-01 | 流式回答 | SSE（零缓冲直通）+ `PresentationProjector`（正文/思考增量）+ CJK `StreamingResponse` | `v1_agent.py`、`event_projector.py`、`events/route.ts` | Gate 2 + `test_event_streaming_projector` + `streaming-trace.test` | 真实模型浏览器逐段流式、零 `ERR_ABORTED`、嵌套可展开思考过程实测通过 | VERIFIED | — | Core、Run、分支 | Gate 3 三分支并行、收束可追溯 |
| CONV-02 | 模型选择与推理强度 | 受权目录、真实 Profile 注入、PromptBox 推理档位 | `catalog_factory.py`、`WorkspaceApp.tsx` | 模型单测 + 真实浏览器 | 真实模型 `quick`/`deep` 档位流式推理与回答实测通过 | VERIFIED | 多模型在线切换待多模型配置实测 | Core、Run、分支 | Gate 3 三分支并行、收束可追溯 |
| CONV-03 | 文件附件/Library | AttachmentTray、LibraryFileService、S3 | `file_service.py`、`WorkspaceApp.tsx` | Gate 2 + 前端 21 | 4 类真实上传/库复用通过 | VERIFIED | 视频/连接器文件未验收 | Core、Run、分支 | Gate 3 三分支并行、收束可追溯 |
| CONV-04 | 工具审批/补充输入 | `InteractionHost`、`decide_tools`、`request_human_input` | `interaction/*`、`agent_run_service.py` | 契约 + Phase 2 | 通过 | VERIFIED | — | Core、Run、分支 | Gate 3 三分支并行、收束可追溯 |
| CONV-05 | 暂停/继续/取消 | Runner 控制方法 + 命令表 | `agent_run_service.py` | 契约 3 项 | 通过 | VERIFIED | 长任务取消清理需更多场景 | Core、Run、分支 | Gate 3 三分支并行、收束可追溯 |
| CONV-06 | Steering / Follow-up | `RunCommandType.STEER/FOLLOW_UP` | `agent_run_service.py` | 无 | 代码审阅 | IMPLEMENTED | 增加流中 steer/follow-up 集成测试 | Core、Run、分支 | Gate 3 三分支并行、收束可追溯 |
| CONV-07 | SubAgent | Core SubAgentRuntime | `agent/subagents/*` | 无平台测试 | 未执行 | IMPLEMENTED | 平台配额、日志隔离、UI 投影 | Core、Run、分支 | Gate 3 三分支并行、收束可追溯 |
| CONV-08 | Artifact 交付与预览 | 通用成果及 PDF 预览 | artifact_service.py | test_phase2_web_agent_artifact | DOCX、XLSX、PPTX 下载解析、PDF 页、派生继承 | PARTIAL | 版本 Diff、指定历史版下载 | Core、Run、分支 | Gate 3 三分支并行、收束可追溯 |
| CONV-09 | SSE 断线续传/去重 | `Last-Event-ID` + sequence | `v1_agent.py`、`api.ts` | Gate 2 + stream.test | 通过 | VERIFIED | — | Core、Run、分支 | Gate 3 三分支并行、收束可追溯 |
| CONV-10 | 分支 DAG | 父边、派生点、引用/综合/采纳/应用收束边、归档恢复 | `phase2_repositories.py`、`branch_convergence.py`、`0010–0012`、`0020` | `test_branch_fork` + `test_sprint_f2_spaces_projects_convergence` + Case 22 | 210 节点、重复引用、过期头冲突、自然语言综合收束实测通过 | VERIFIED | — | Core、Run、分支 | Gate 3 三分支并行、收束可追溯 |
| CONV-11 | 分支运行隔离 | 分支线程、租约、唯一索引 | agent_run_service.py | test_branch_fork | 三个模型调用同步屏障通过 | VERIFIED | 多机压力测试 | Core、Run、分支 | Gate 3 三分支并行、收束可追溯 |
| CONV-12 | 分支树 UI/快捷切换 | 右侧分支树、React Flow 和 ELK | features/conversation-graph、store.ts | branch-graph、branch-state | 真实 Chromium 切换、深浅色和窄屏 | VERIFIED | 超大图性能验证 | Core、Run、分支 | Gate 3 三分支并行、收束可追溯 |
| CONV-13 | Context Fork / Workspace Fork | 可见消息重建、附件和成果版本独立复制 | runner_factory.py、file_service.py | test_branch_fork | 同名文件变更、嵌套分支和跨 200 条历史 | PARTIAL | Git、完整目录及旧消息无快照 | Core、Run、分支 | Gate 3 三分支并行、收束可追溯 |
| CONV-14 | 收束 Prepare/Commit | Reference/Synthesis/Adopt/Apply 四模式两阶段收束、冲突检测、动态分支能力 | `agent_run_service.py`、`branch_convergence.py`、`0020` | `test_sprint_f2_spaces_projects_convergence` + 22-case Case 22 | 两侧头变化拒绝、文件冲突决议、运行中自然语言综合提交实测通过 | VERIFIED | — | Core、Run、分支 | Gate 3 三分支并行、收束可追溯 |

## 4. Knowledge Engine

| ID | 需求 | 当前实现 | 源码 | 现有测试 | 实际验证 | 状态 | 缺口和实施计划 | 依赖 | 阶段验收 |
|---|---|---|---|---|---|---|---|---|---|
| KNOW-01 | Base/Library | 个人 Base 默认检索本人普通上传；全局长期记忆、混合检索、压缩归档与 Conversation Index MVP 均已接入 | `file_service.py`、`memory_service.py`、`adapters/postgres/memory.py` | `test_knowledge.py`、`test_global_memory_and_archives.py`、`test_v3_wrapup.py` | 普通上传命中、混合向量记忆与跨会话对话检索均通过 | VERIFIED | — | 文件版本、ACL | [Capability Center 验收](../acceptance/capability-center-report.md) |
| KNOW-02 | 自定义知识空间 | 私人/组织共享（`visibility='tenant'`）知识库、专用上传、批量引入/移除与项目显式绑定（`0017`/`0020`/`0021`） | `KnowledgePanel.tsx`、`knowledge.py`、`0017`、`0020`、`0021` | `test_knowledge.py`、`test_sprint_f2_spaces_projects_convergence`、22-case Case 15–17 | 显式范围隔离、项目继承与跨成员组织共享检索实测通过 | VERIFIED | — | 文件版本、ACL | 22-case Real-Model Benchmark |
| KNOW-03 | Docling 结构化解析 | Docling Markdown、Office、PDF 与纯文本解析 | `adapters/documents.py` | `test_knowledge.py`、22-case Benchmark | 23.69MB/57,655行 Markdown（7.2s 28,828块）、DOCX、XLSX、TXT 实测 | PARTIAL | PDF/PPTX OCR | 文件版本、ACL | [Gate 4 增量](../acceptance/knowledge-report.md) |
| KNOW-04 | 关键词+向量混合检索 | Qwen3 语义向量、SQL BM25、RRF、单批精排与精确编号快路径 | `adapters/postgres/knowledge.py`、`rag.py`、`agent_knowledge.py` | `test_knowledge.py`、22-case Benchmark | 23.69MB 超长语料 22/22 回答 100%、13/13 引用 100% | VERIFIED | — | 文件版本、ACL | 22-case Real-Model Benchmark |
| KNOW-05 | 引用与来源呈现 | 序号内联胶囊、文末论文式紧凑汇总、右侧原件分页高亮预览与 Rare UI 统一搜索胶囊 | `InlineCitationPill`、`CitationFooterBar`、`CitationPreviewDrawer`、`RunTrace.tsx` | `citations.test.ts`、`unified-search-trace.test.tsx` + 实机浏览器 | 文件/网页检索胶囊、原件 PDF 高亮预览与真实 Favicon 浏览器验收通过 | VERIFIED | — | 文件版本、ACL | 22-case Real-Model Benchmark |
| KNOW-06 | `search_knowledge` 工具 | `DynamicCapabilityMiddleware` + `discover_tools` + 按需 `search_knowledge` 与渐进指令 | `dynamic_capabilities.py`、`agent_knowledge.py` | 单元/契约/集成 + 22-case 真实模型 | 普通问答零加载、自主发现检索、Worker 恢复不重置预算全通过 | VERIFIED | — | 文件版本、ACL | [Dynamic Agent 验收](../acceptance/dynamic-agent-report.md) |
| KNOW-07 | 知识 ACL/撤权 | 用户/租户/组织共享 RLS（含 `search_index`/`ingestion` `0021`）、删除清除索引与派生记忆撤权传播 | `0013`、`0020`、`0021`、`knowledge.py` | `test_knowledge.py`、`test_sprint_f2_spaces_projects_convergence`、22-case Case 17–18 | 组织共享跨成员检索、移除文件后引用即时归零、跨租户零泄露实测通过 | VERIFIED | — | 文件版本、ACL | 22-case Real-Model Benchmark |

## 5. Global Memory 与 Context Archive

| ID | 需求 | 当前实现 | 源码 | 现有测试 | 实际验证 | 状态 | 缺口和实施计划 | 依赖 | 阶段验收 |
|---|---|---|---|---|---|---|---|---|---|
| MEM-01 | 全局/项目/隔离记忆 | `memory.items`（RLS）+ `MemoryService` + 动态 `search_memory` 能力 | `0018`、`domain/memory.py`、`memory_service.py`、`agent_memory.py` | `test_global_memory_and_archives.py` | 全局/项目/隔离策略及跨租户隔离、真实模型浏览器实测通过 | VERIFIED | 群组场景待 P2-2 | 归档与授权 | [跨压缩与记忆验收](../acceptance/memory-recall-benchmark.md) |
| MEM-02 | 压缩归档 | Checkpoint 投影、结构化约束/决策提取、父链与可检索归档 | `context_archive_hook.py`、`archives.py`、`0005`、`0018` | 契约 + Gate 1 + `test_global_memory_and_archives.py` | 3x/5x 真实 Core 压缩父链、重启恢复与跨主体隔离通过 | VERIFIED | — | 归档与授权 | [跨压缩与记忆验收](../acceptance/memory-recall-benchmark.md) |
| MEM-03 | 跨压缩召回 | 跨压缩有效约束版本化召回 + 防作废僵尸召回 | `memory_service.py`、`agent_memory.py` | `test_cross_compaction_3x_and_5x_recall_benchmark` | 3x（100% ≥95%）与 5x（100% ≥90%）压缩+重启实测通过，0 泄漏 | VERIFIED | 群组场景待 P2-2 | 归档与授权 | [跨压缩与记忆验收](../acceptance/memory-recall-benchmark.md) |
| MEM-04 | 记忆维护 | 提取、去重、冲突升版本、过期、编辑、删除与管理弹窗 | `memory_service.py`、`routers/memory.py`、`MemoryModal.tsx` | `test_memory_service.py`、`test_global_memory_and_archives.py`、`memory-modal.test.tsx` | 集成测试与真实浏览器 CRUD（v1→v2→删除）通过 | VERIFIED | 后续可选异步 LLM 精炼器 | 归档与授权 | [跨压缩与记忆验收](../acceptance/memory-recall-benchmark.md) |
| MEM-05 | 记忆开关 | 会话级 `MemoryPolicy` 持久化、`PATCH` API 与前端 `记忆开`/`记忆关` | `v1_agent.py`、`WorkspaceApp.tsx`、`agent_memory.py` | `test_global_memory_and_archives.py` + 真实浏览器 | 真实模型关闭记忆拦截 `search_memory` 且文件 RAG 正常命中 | VERIFIED | — | 归档与授权 | [跨压缩与记忆验收](../acceptance/memory-recall-benchmark.md) |
| MEM-06 | 删除/撤权传播 | `memory.lineage` + 文件删除触发器 `revoke_memory_on_file_delete` + 撤权传播 API | `0018`、`adapters/postgres/memory.py`、`routers/memory.py` | `test_global_memory_and_archives.py` | 删除源文件与撤销会话后派生记忆及归档即时失效 | VERIFIED | 组织共享撤权待组织知识库 | 归档与授权 | [跨压缩与记忆验收](../acceptance/memory-recall-benchmark.md) |

## 6. 能力中心

| ID | 需求 | 当前实现 | 源码 | 现有测试 | 实际验证 | 状态 | 缺口和实施计划 | 依赖 | 阶段验收 |
|---|---|---|---|---|---|---|---|---|---|
| CAP-01 | Skill Registry/上传/启用 | `agentskills.io` 注册表、个人/组织发布、ZIP/Git 固定版本导入、项目绑定、启停删与 Bubblewrap 沙箱测试 | `skill_service.py`、`adapters/postgres/skills.py`、`SkillsPanel.tsx` | `test_skill_center.py`、`test_v3_acceptance_real_llm.py`、`capability-center.test.tsx` | 真实上传/ZIP/Git 导入、沙箱只读校验与真实模型按需读取通过 | VERIFIED | — | 身份、Vault | [Capability Center 验收](../acceptance/capability-center-report.md) |
| CAP-02 | 不可变 Skill Version | 每版本 `.tar.gz` 不可变归档入 S3 + SHA256 校验 + 项目锁历史版 | `skill_service.py`、`skills_mount.py`、`0019` | `test_skill_center.py`、`test_skill_boundary`、`test_worker_restart` | 缓存清空后仍可重装历史版本，跨进程漂移拒绝通过 | VERIFIED | — | 身份、Vault | [Capability Center 验收](../acceptance/capability-center-report.md) |
| CAP-03 | Skill Builder | `SkillBuilderService` + 惰性 `SkillBuilderCapabilityProvider`（格式/密钥/越权扫描 + Bubblewrap 只读沙箱实测 + 显式确认发布） | `skill_builder_service.py`、`agent_skill_builder.py`、`capabilities.py` | `test_skill_builder.py` + V4.0 Case 8 真实模型 | 阻断凭证/sudo/越权提权、真实 Bubblewrap 测试并通过真实模型发布不可变版本 | VERIFIED | — | 身份、Vault | Gate 5 不共享个人凭证 |
| CAP-04 | Connectors（MCP/OAuth/API） | 四实体领域、Streamable HTTP + 隔离 stdio、PKCE OAuth 浏览器回调页（`/oauth/callback`）与自动刷新、动态 MCP 注入与审批 | `connector_service.py`、`agent_connectors.py`、`ConnectorsPanel.tsx`、`oauth/callback/page.tsx`、`0019` | `test_connector_center_and_dynamic_mcp.py`、`test_v3_acceptance_real_llm.py` | 真实 FastMCP 动态发现、OAuth PKCE/刷新、双用户隔离、撤销 fail-closed 与重启恢复通过 | VERIFIED | — | 身份、Vault | [Capability Center 验收](../acceptance/capability-center-report.md) |
| CAP-05 | Credential Vault | OpenBao + 绑定校验 + 密钥轮换 + 授权/撤销 + Use/Reveal 严格分离 | `vault_service.py`、`v1.py`、`CredentialsPanel.tsx`、`0019` | Gate 1 + `test_models_and_credentials.py` + `capability-center.test.tsx` | 轮换、绑定、默认拒绝 REVEAL 与模型/MCP 运行时消费通过 | VERIFIED | — | 身份、Vault | [Capability Center 验收](../acceptance/capability-center-report.md) |
| CAP-06 | Capability Manifest | Tool/Skill/Connector/Credential 四类独立契约 + `CapabilityDiscoveryService`（RAG/Memory/MCP 统一动态发现） | `contracts/capabilities.py`、`dynamic_capabilities.py`、`agent_connectors.py` | `test_dynamic_capabilities.py`、`test_connector_center_and_dynamic_mcp.py`、`test_v3_acceptance_real_llm.py` | 单一 Agent 同时组合 RAG+Memory+MCP+Skill 真实模型实测通过 | VERIFIED | — | 身份、Vault | [Capability Center 验收](../acceptance/capability-center-report.md) |
| CAP-07 | 组织、个人、项目模型 | 在线 `model_configs`（RLS）+ OpenBao 凭证 + 连通测试 + `DAP_MODELS` 兜底 | `model_catalog_service.py`、`adapters/postgres/model_configs.py`、`ModelsPanel.tsx` | `test_models_and_credentials.py`、`test_v3_acceptance_real_llm.py` | 在线新增模型、绑定凭证、实测连通与真实对话通过 | VERIFIED | — | 身份、Vault | [Capability Center 验收](../acceptance/capability-center-report.md) |
| CAP-08 | Skill 与呈现解耦 | 通用消息、文件和成果 | apps/web/src、event_projector.py | test_skill_boundary | 包名、路径守卫及通用 Office 交付 | IMPLEMENTED | 继续审查新增包的专用协议 | 通用 Artifact 契约 | 增删 Skill 不改变 UI，界面不读取包或挂载路径 |

## 7. 可视化工作流

| ID | 需求 | 当前实现 | 源码 | 现有测试 | 实际验证 | 状态 | 缺口和实施计划 | 依赖 | 阶段验收 |
|---|---|---|---|---|---|---|---|---|---|
| WF-01 | 版本化 Workflow DSL | Pydantic v2 `WorkflowDSL`（9 类节点、类型化输入输出、预算/重试策略）+ 不可变版本存储（`0022_workflows` RLS） | `domain/workflows.py`、`adapters/postgres/workflows.py`、`0022_workflows.py` | `test_workflow_dsl.py`、`test_workflows_f3.py` | 双向迁移、发布后改草稿不污染已发布版本实测通过 | VERIFIED | — | 能力清单、Temporal | Gate 6–7 实际执行并复用不同输入 |
| WF-02 | 类型/图/权限校验 | 纯 AST 受限条件求值器、DAG 环路/祖先引用/能力权限/预算与不安全副作用重试校验 + 安全测试模式 | `domain/workflows.py`、`workflow_service.py` | `test_workflow_dsl.py`、`test_workflows_f3.py` | 拦截代码注入/环路/未授权空间，测试模式拦截外部副作用通过 | VERIFIED | — | 能力清单、Temporal | Gate 6–7 实际执行并复用不同输入 |
| WF-03 | React Flow/ELK 编辑器 | 两层交互：对话内 `WorkflowCard`（拓扑步骤条）+ 右侧 `WorkflowCanvasDrawer`（React Flow + ELK 自动布局、拖拽连线、撤销重做、节点配置、运行历史、定时管理） | `WorkflowCard.tsx`、`WorkflowCanvasDrawer.tsx`、`WorkspaceApp.tsx` | `workflow-ui.test.tsx` + V4.0 真实浏览器实机截图 | 卡片渲染、打开画布、ELK 布局、点击节点查看配置与运行输出均实机通过 | VERIFIED | — | 能力清单、Temporal | Gate 6–7 实际执行并复用不同输入 |
| WF-04 | Temporal 工作流执行 | `WorkflowExecution` Temporal 多节点波次并行引擎、复用统一 Core `AgentRunner`、人工审核接入 `/attention`、断点续跑不重放已完成节点、Cron 定时与成员撤权自动吊销 | `workflow_service.py`、`temporal_dispatch.py`、`apps/agent_worker/main.py` | `test_workflows_f3.py` + V4.0 Case 4 真实运行 | 并行节点、人工确认暂停/恢复、上游 `attempt==1` 不重放、DOCX 交付与撤权吊销通过 | VERIFIED | — | 能力清单、Temporal | Gate 6–7 实际执行并复用不同输入 |
| WF-05 | 自然语言生成工作流 | 惰性 `WorkflowCapabilityProvider`（`workflow.automation`，普通问答零膨胀）+ 增量 `patch_workflow` | `agent_workflows.py`、`agent_run_service.py` | `test_workflows_f3.py` + V4.0 Case 1/2/9 真实模型 | 真实模型自主发现、创建草稿、原地插入 `human_review` 且普通问答 0 膨胀通过 | VERIFIED | — | 能力清单、Temporal | Gate 6–7 实际执行并复用不同输入 |
| WF-06 | 对话/分支提炼工作流 | `extract_workflow_from_conversation` + Cmd+K「从当前对话保存为工作流」快捷入口（脱敏抽象参数与稳定步骤） | `workflow_service.py`、`agent_workflows.py`、`CommandPalette.tsx` | `test_workflows_f3.py` | 对话蓝图提炼、参数化输入与复用执行通过 | VERIFIED | — | 能力清单、Temporal | Gate 6–7 实际执行并复用不同输入 |

## 8. 群组协作

| ID | 需求 | 当前实现 | 源码 | 现有测试 | 实际验证 | 状态 | 缺口和实施计划 | 依赖 | 阶段验收 |
|---|---|---|---|---|---|---|---|---|---|
| GRP-01 | 群组创建/成员/Agent 成员 | `collab.*`（RLS `0023`）复用统一 `Conversation`/`MessageNode`/Core `AgentRunner`，支持组织成员与持久化 Agent 成员配置 | `domain/groups.py`、`adapters/postgres/groups.py`、`group_service.py`、`routers/groups.py` | `test_groups_f4.py` + V4.0 Case 6 真实模型 | 多用户 + 双持久化 Agent 协作、成员管理与归档通过 | VERIFIED | — | 消息、成员与授权 | Gate 8 不泄漏私有上下文 |
| GRP-02 | @/路由/预算/停止条件 | 确定性 `@Agent` 精准唤醒、人类间 `@成员` 静默、未提及时单默认 Agent 响应 + `group_tasks` 并发/轮数/委派深度防死循环上限 | `domain/groups.py`、`group_service.py`、`agent_groups.py` | `test_groups_f4.py` + V4.0 Case 6 真实模型 | `@测试官` 仅唤醒目标 Agent、超委派深度 409 拦截通过 | VERIFIED | — | 消息、成员与授权 | Gate 8 不泄漏私有上下文 |
| GRP-03 | IM 气泡 UI | Dots 风格 `GroupChatView`（己方右对齐/他方与 Agent 左对齐、连续消息折叠、`@mention` 弹窗、引用回复、行内引用胶囊）+ 右侧 `GroupDrawer` | `GroupChatView.tsx`、`GroupDrawer.tsx`、`CreateGroupModal.tsx` | `group-chat.test.tsx` + V4.0 真实浏览器实机截图 | IM 气泡布局、`@mention` 弹窗、引用胶囊与右侧管理抽屉实机通过 | VERIFIED | — | 消息、成员与授权 | Gate 8 不泄漏私有上下文 |
| GRP-04 | 群组隔离 | 强制 `GROUP_SAFE_MEMORY_POLICY`、仅允许组织共享（`visibility='tenant'`）知识库与组织连接器、移除成员即时触发 PostgreSQL RLS 撤权 | `domain/groups.py`、`group_service.py`、`0023_groups_and_quotas.py` | `test_groups_f4.py` + V4.0 Case 7 真实模型攻击测试 | 阻止 `base`/个人库接入，真实模型下私有记忆与私有文件 0 泄露，移出即 403 | VERIFIED | — | 消息、成员与授权 | Gate 8 不泄漏私有上下文 |

## 9. 前端与交互

| ID | 需求 | 当前实现 | 源码 | 现有测试 | 实际验证 | 状态 | 缺口和实施计划 | 依赖 | 阶段验收 |
|---|---|---|---|---|---|---|---|---|---|
| UI-01 | Attention Management | Projector + AiStatus + Trace | `event_projector.py`、`ai-status.tsx` | 契约 + Gate 2 | 无原始日志泄漏 | VERIFIED | 增加分支/群组作用域 | Web、SSE | 浏览器实测，默认无原始工具日志 |
| UI-02 | 审批动作摘要 | 服务端按真实参数投影 | event_projector.py、ApprovalInteraction.tsx | test_approval_summary、Gate 2 | 9 项单测和 Python 审批通过 | IMPLEMENTED | 补充影响、目标和受控详情 | Web、SSE | 浏览器实测，默认无原始工具日志 |
| UI-03 | 结构化 Human Input | Questionnaire/Field/Other | `HumanInputInteraction.tsx` | workspace.test | 多选/自定义通过 | VERIFIED | 多步骤边界更多场景 | Web、SSE | 浏览器实测，默认无原始工具日志 |
| UI-04 | 敏感输入 | 独立 human-input 接口 + Secret 字段 | `agent_run_service.py` | Phase 2 | 五种错误提交 422，正确提交后查库和事件通过 | VERIFIED | 前端密码强度/生命周期 | Web、SSE | 浏览器实测，默认无原始工具日志 |
| UI-05 | 附件体验 | 上传/取消/重试/拖拽/粘贴 | `AttachmentTray.tsx`、`store.ts` | 21 tests | 通过 | VERIFIED | 进度百分比、视频预览 | Web、SSE | 浏览器实测，默认无原始工具日志 |
| UI-06 | 设计系统/Rare UI | base-nova + Rare UI | `components/ui/*` | theme.test | 通过 | IMPLEMENTED | 已复核桌面和移动聊天，其他页面待验 | Web、SSE | 浏览器实测，默认无原始工具日志 |
| UI-07 | 响应式/缩放 | container query + 移动导航 | `WorkspaceApp.tsx`、`globals.css` | 无本轮 | 历史截图；未重跑 | IMPLEMENTED | 320/390/1280 + 125% 复验 | Web、SSE | 浏览器实测，默认无原始工具日志 |
| UI-08 | Command Palette | Cmd+K + 搜索 | `CommandPalette.tsx` | 无专门 | 组件存在 | IMPLEMENTED | 接全局搜索/项目/知识 | Web、SSE | 浏览器实测，默认无原始工具日志 |
| UI-09 | 默认 UI 零原始工具日志 | Projector 过滤 | `event_projector.py` | Gate 2 | SSE 断言通过 | VERIFIED | 分支/工作流事件同样约束 | Web、SSE | 浏览器实测，默认无原始工具日志 |

## 10. 执行平面与运维

| ID | 需求 | 当前实现 | 源码 | 现有测试 | 实际验证 | 状态 | 缺口和实施计划 | 依赖 | 阶段验收 |
|---|---|---|---|---|---|---|---|---|---|
| OPS-01 | API 与 Agent Worker 分离 | 独立进程执行 + 对账与快照清理 | `apps/agent_worker/main.py`、`worker_reconciler.py` | `test_worker_restart`、`test_v3_wrapup.py` | 提交后关闭 API、强杀 API 及过期任务对账均通过 | VERIFIED | — | PostgreSQL、Temporal | [Capability Center 验收](../acceptance/capability-center-report.md) |
| OPS-02 | Temporal 外层编排 | 外层 AgentTurn、隔离 Activity 与未派发重派对账 | `temporal_dispatch.py`、`worker_reconciler.py` | `test_worker_restart`、`test_v3_wrapup.py` | 独立 Temporal 执行与未派发重派实测通过 | VERIFIED | — | PostgreSQL、Temporal | [Capability Center 验收](../acceptance/capability-center-report.md) |
| OPS-03 | Execution Lease/Fencing | 单调租约、心跳与关键写路径 `fencing_token` 强校验 | `leases.py`、`phase2_repositories.py`、`agent_run_service.py`、`0019` | `test_worker_restart`、`test_v3_wrapup.py` | 同分支冲突拒绝、陈旧 token 写状态/消息均被拒绝 | VERIFIED | — | PostgreSQL、Temporal | [Capability Center 验收](../acceptance/capability-center-report.md) |
| OPS-04 | 崩溃恢复 | 超时隔离 `CLEANUP_PENDING`、快照定时清理、动态能力与预算持久化恢复 | `phase2_repositories.py`、`worker_reconciler.py`、`agent_connectors.py` | `test_worker_restart`、`test_v3_wrapup.py`、`test_connector_center_and_dynamic_mcp.py` | 强杀不重放、重启后预算不重置、外部写操作审批防盲目重试通过 | VERIFIED | PTY 后台进程恢复 | PostgreSQL、Temporal | [Capability Center 验收](../acceptance/capability-center-report.md) |
| OPS-05 | 部署 | 原生 systemd 模板 + API/Web 手动 | `infrastructure/systemd/native` | 健康探针 | 五服务运行 | PARTIAL | Agent/Workflow/Knowledge Worker 单元 | PostgreSQL、Temporal | Gate R3/9 故障与恢复验证 |
| OPS-06 | 可观测性 | `telemetry.py` 后端 OpenTelemetry Span + `structlog.contextvars` 关联（`tenant_id`/`run_id`/`workflow_run_id`/`group_id`）与凭证自动脱敏 | `packages/platform_core/telemetry.py` | `test_stage5_hardening.py` | 脱敏与上下文关联单测通过，严禁透出到用户对话 UI | VERIFIED | 可按需配置 OTLP Exporter | PostgreSQL、Temporal | Gate R3/9 故障与恢复验证 |

## 11. Core 边界

| ID | 需求 | 当前实现 | 源码 | 现有测试 | 实际验证 | 状态 | 缺口和实施计划 | 依赖 | 阶段验收 |
|---|---|---|---|---|---|---|---|---|---|
| CORE-01 | 独立 Core 包 | 双构建，独立源分发和 Wheel | upstream packages/core | clean install | 128 文件，MIT，独立执行 | VERIFIED | 发布前校验版本 | 独立构建 | Gate R1 干净安装及执行 |
| CORE-02 | Core 不导入 CLI | 移除 UI 配置和本地 SQLite | runtime_settings.py | test_core_dependency_boundary | AST 和 Wheel 清单通过 | VERIFIED | 持续守卫 | 独立构建 | Gate R1 干净安装及执行 |
| CORE-03 | Core 无直接 UI 依赖 | 无 prompt-toolkit，Rich 经 FastMCP 传递 | uv.lock | uv tree | 已查依赖来源 | VERIFIED | 跟踪 MCP 依赖更新 | 独立构建 | Gate R1 干净安装及执行 |
| CORE-04 | 干净 HOME 可运行 | 显式 Skills 和隔离目录 | runner_factory.py | test_runner_ignores_cli_home | 空目录、冲突配置、实际 invoke 通过 | VERIFIED | 独立 Core 非平台默认路径仍须清理 | 独立构建 | Gate R1 干净安装及执行 |
| CORE-05 | 依赖边界测试 | AST、安装元数据、Wheel SHA256 | test_core_dependency_boundary.py | pytest | 两版本均通过 | VERIFIED | 扩展动态加载检测 | 独立构建 | Gate R1 干净安装及执行 |
| CORE-06 | 平台切换 Core 依赖 | 本地锁定 Wheel | pyproject.toml、uv.lock | uv sync --locked | 3.12、3.13 均通过 | VERIFIED | 发布渠道待定 | 独立构建 | Gate R1 干净安装及执行 |

## 12. 证据索引

见[Capability Center V3.0 验收](../acceptance/capability-center-report.md)、[Dynamic Agent 与流式验收](../acceptance/dynamic-agent-report.md)、[跨压缩召回与全局记忆验收](../acceptance/memory-recall-benchmark.md)、[平台分支与 Worker 验收](../acceptance/platform-branches-report.md)和[运行时验收](../acceptance/core-extraction-report.md)。范围覆盖已有平台及本轮增量。阶段验收为目标，单项状态以该行的实际验证范围为限。组织项目管理前端、完整分支收束、可视化工作流、群组协作及生产验收为下一阶段重点。
