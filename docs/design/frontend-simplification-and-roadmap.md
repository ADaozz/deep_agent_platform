# 前端页面结构、组件清单与分期实施计划

- 依据评审结论：[product-interaction-model.md](../product/product-interaction-model.md)、[user-journeys.md](../product/user-journeys.md)、[information-architecture.md](../product/information-architecture.md)、[attention-management.md](../product/attention-management.md)、[feature-entry-matrix.md](../product/feature-entry-matrix.md)、[product-simplification-review.md](../product/product-simplification-review.md)
- 技术约束：继续使用现有 Next.js + React + Rare UI + shadcn/ui + React Flow + ELK + React Query + Zustand，**不引入任何新前端框架，不重做首页，不新增未经确认的一级导航**。

---

## 零、复杂度控制与注意力管理硬约束（F1–F4 强制准入红线）

1. **随使用生长**：界面随用户真实使用逐渐生长，不提前展示尚未使用的功能；隐藏空功能区域时，必须通过自然语言、上下文菜单或 `Cmd+K` 保留可发现的创建路径。
2. **默认零占位 + 临时作用域**：默认配置不占用界面空间，仅显示用户主动设置的偏离状态；所有临时配置必须具有明确的作用域与生命周期（例如单次运行 / 当前分支 / 当前会话，且可一键清除）。
3. **意图优先与反机械映射**：用户表达目标，Agent 自主发现和组合能力；不按后端领域模块、API 数量或表数量增加前端入口；每次新增组件或入口前，必须先检查能否通过现有入口、自然语言、上下文菜单或条件显现解决——如果可以，就不新增。
4. **四级注意力归属（L0–L3）**：所有新增信息必须归入 L0 正常阅读、L1 环境感知、L2 主动探索或 L3 必要干预；只有真正需要用户处理的 L3 事项才能主动争夺注意力；内部错误、自动恢复、动态工具加载、上下文压缩与资源清理默认静默。
5. **安全边界不可绕过 & 服务端风险权威**：保留全部安全确认与授权边界，不得以减少点击次数为由绕过安全策略；**审批风险等级（`risk_level: "standard" | "high"`）由后端可信策略确定，前端不得自行放宽权限**；管理员功能必须遵循后端实际 RBAC（Owner / Admin 等真实角色），不得仅靠前端隐藏控制权限。
6. **高阶能力降噪**：普通用户无需打开工作流画布即可创建、修改和运行工作流；分支收束优先使用自然语言，仅在冲突或潜在覆盖时请求额外确认；不新增独立 RAG/Skill/MCP Agent 或专用问答页。
7. **既有契约冻结**：保留现有引用胶囊、引用序号、文末汇总、右侧 Tab 与原文定位高亮；同一时刻最多显示一个主要右侧工作面板；单工作台路由必须支持深链接（URL query/hash）、刷新恢复与浏览器前进/后退历史导航。
8. **不建空壳 & 真实路径验收**：不提前创建后续阶段的空壳页面，不为尚不存在的需求设计复杂交互；每个 Sprint 必须通过真实用户操作路径验收，而不仅是 `tsc`、Vitest 和后端接口测试。

### F1 前置安全关闭项（已核查并补齐）

| 遗留安全项 | 根因与修复 | 实现位置 |
|---|---|---|
| **OAuth CSRF / 重定向绑定 / State 过期** | `complete_oauth` 强制要求一次性 `state`，严格校验 `installation_id` + `redirect_uri` + 10 分钟 TTL，Token 交换与刷新禁止重定向（`follow_redirects=False`） | `connector_service.py`、`capabilities.py` |
| **SSRF 防护** | 新增统一 `network_policy.py`（阻断云元数据 `169.254.169.254`/`metadata.google.internal`、链路本地、私网与生产 loopback/本地 `file://` Git），全量接入在线模型、MCP 连接器、OAuth 端点与 Git Skill 导入 | `domain/network_policy.py`、`model_catalog_service.py`、`connector_service.py`、`skill_service.py` |
| **MCP 工具安全分类 & 后端风险等级** | 无 `readOnlyHint=True` 的未知 MCP 工具默认 fail-closed 归为 `mutating=True`（需审批）；`event_projector.approval_risk_level` 在服务端产出可信 `risk_level` 写入 `pending_tool_calls`，前端只消费不放宽 | `connector_service.py`、`event_projector.py`、`agent_run_service.py` |
| **活跃 Skill 快照误删防护** | `SkillSnapshotMaterializer` + `ScopedAgentRunner` 为每个活跃快照目录持有目录外侧 OS 级 `flock` 锁；`cleanup_stale_snapshots` 清理前尝试非阻塞加锁，遇到活跃锁一律跳过（崩溃由内核自动释放） | `skills_mount.py`、`runner_factory.py`、`worker_reconciler.py` |

---

## 一、冻结后的页面结构（3 区骨架）

全产品仅维持 **1 个统一工作台路由**（`/`），内部由三个职责清晰的区域组成：

1. **左侧栏（`Sidebar`）**
   - 顶部：品牌名 + 搜索（`Cmd+K`）+ 主题切换 + 关于
   - 核心入口（固定 2 项）：`新建对话`、`资料`（原 `文件库` 收敛升级）
   - 条件入口：`待处理 · N`（**仅 `N > 0` 时渲染**，点击弹出待处理清单并一键跳转定位）
   - 上下文树：
     - `项目`（轻量可折叠区；1 字段新建，展开见项目下对话）
     - `群组`（**仅组织空间渲染**，个人空间完全隐藏）
     - `流程`（**仅用户拥有已保存流程时渲染**，零流程完全隐藏）
     - `最近对话`（保留现有极简列表，行尾仅做轻量状态点：运行中 / 未读完成 / 待处理）
   - 底部：空间与身份切换（单空间仅显用户名；多空间显 `个人空间 ⌄` / `XX 组织 ⌄`）+ `设置`
2. **中央主工作台（`squircle-card`）**
   - 极简上下文顶栏（仅非默认态出现：项目名入口 / ≥2 分支时的 `BranchNavigation` / 群组成员头）
   - 主视口：个人对话（保留现有长文阅读布局）/ 组织群组（IM 气泡布局）/ `资料` 管理视图
   - 底部统一 `PromptBox`：
     - 底栏仅留高频：`语音`、`+`（上传 / 选资料 / 限定知识来源 / 临时偏离默认记忆或审批）、`ModelPicker`（长按发送选推理深度）
     - 输入框上方动态偏离态胶囊：`知识来源 · XXX ×`、`本次不启用记忆 ×`、`本次自动执行 ×`（默认态零占位）
3. **右侧互斥抽屉（默认关闭，同一时刻最多开 1 个）**
   - `CitationPreviewDrawer`（保留分页 A4/PDF 原件高亮与统一 Tab）
   - `ArtifactInspector`（保留原件预览与下载）
   - `ContextDrawer`（按需承载：项目概览与绑定 / 群组信息 Sheet / 流程详情）
   - 超宽图谱视图（`ConversationGraph` / 工作流 L2 高级画布）：复用宽幅 `ModalHost`（`{ wide: true }`）

---

## 二、前端组件清单（保留 / 改造 / 轻量新增）

### 1. 严格保留（不破坏既有确认体验）
- `apps/web/src/components/citation/*`（`InlineCitationPill`、`CitationFooterBar`、`CitationPreviewDrawer`、分页高亮 Viewer）
- `apps/web/src/components/chat/ArtifactInspector.tsx`、`RunTrace.tsx`、`CopyMessageButton.tsx`、`VoiceRecorderButton.tsx`
- `apps/web/src/components/interaction/InteractionHost.tsx`、`HumanInputInteraction.tsx`
- `apps/web/src/components/modal/ModalHost.tsx`、`apps/web/src/components/ui/select-menu.tsx`

### 2. 存量简化改造（先做减法）
| 组件文件 | 改造内容 | 对应评审结论 |
|---|---|---|
| `components/chat/WorkspaceApp.tsx` | 移除底栏常驻 `审批询问`/`记忆开` Toggle；输入框上方支持偏离态胶囊；接入条件显现的 `待处理 · N` 与即时分支派生（移除强制命名弹窗） | 简化审查 #1、#7、#9 |
| `components/chat/AttachmentTray.tsx` | `+` 菜单补充轻量临时切换项（`本次关闭记忆` / `本次免逐项审批`） | 简化审查 #1 |
| `features/knowledge/KnowledgePanel.tsx` | **移除独立 RAG 问答框**；新增「基于此资料集提问」直跳主对话带范围胶囊；理清默认资料（Base）与专题资料集的上传边界 | 简化审查 #2 |
| `features/settings/SettingsModal.tsx` | 从 6 个平级技术 Tab 重组为：`通用` / `记忆` / `扩展能力` + 折叠/角色门控的 `高级与管理` | 简化审查 #6 |
| `features/capabilities/ConnectorsPanel.tsx` | 隐藏 `Slug / Streamable HTTP / Stdio / 四实体` 至高级折叠区；保存连接自动触发连通测试与工具发现；组织预装连接器对成员仅显一键授权/断开 | 简化审查 #3 |
| `features/capabilities/ModelsPanel.tsx` | 自动生成 `model_id`；折叠 `api_format / context_window` 至高级；默认内联填密钥托管入 OpenBao | 简化审查 #4 |
| `features/capabilities/SkillsPanel.tsx` | 列表卡片隐藏 `sha256` 与「沙箱测试」按钮（导入时自动后台预检，失败才提示）；原始 `SKILL.md`、Git 与版本切换收敛进「详情」 | 简化审查 #5 |
| `features/conversation-graph/BranchNavigation.tsx` | 移除派生前强制 `BranchNameDialog`，支持首句自动起名 + 事后行内重命名 | 简化审查 #7 |
| `components/interaction/ApprovalInteraction.tsx` | 风险分级：常规工作区命令/写操作一步允许提交；外部连接器写操作（`mcp__*`）与删除/覆盖高风险动作保留二次确认 | 简化审查 #8 |

### 3. 轻量新增组件（按阶段落地，不提前堆壳）
| 阶段 | 新增组件 | 职责 |
|---|---|---|
| **Sprint F1** | `features/attention/AttentionPopover.tsx` | 侧栏 `待处理 · N` 轻量弹出列表（支持按类型展示 1 行摘要、一键跳回对应对话/分支/重连、忽略已读失败项） |
| **Sprint F2** | `features/workspace/SpaceSwitcher.tsx` | 侧栏底部空间与身份切换弹出层（单空间静默，多空间显式切换） |
| **Sprint F2** | `features/projects/ProjectSidebarSection.tsx` & `ProjectDrawer.tsx` | 侧栏轻量折叠项目组（1 字段建项目）+ 右侧项目概览抽屉（资料/记忆/技能/默认模型绑定） |
| **Sprint F2** | `features/conversation-graph/BranchMergeCard.tsx` | 对话内自然语言收束预览确认卡（复用 `InteractionHost` 样式，展示结论差异、覆盖文件与冲突确认） |
| **Sprint F3** | `features/workflows/WorkflowDraftCard.tsx` & `WorkflowCanvasModal.tsx` | 对话内自然语言流程步骤草稿/修改差异卡（主入口）+ 按需 L2 React Flow 高级画布（次级视图） |
| **Sprint F4** | `features/groups/GroupChatStream.tsx` & `GroupInfoDrawer.tsx` | 组织空间 IM 气泡流（复用 `AttachmentTray`、`InteractionHost`、引用与成果抽屉）+ 右侧群组信息 Sheet |

---

## 三、分期可执行实施计划（4 个 Sprint）

### Sprint F1：现有体验减法 + 统一「待处理」闭环（最高优先级）
- **后端最小配套**：
  - 新增 `GET /api/v1/attention`（严格按当前 `(tenant_id, principal_id)` 聚合持久化待处理事项：`WAITING_APPROVAL` / `WAITING_INPUT` / 未读 `FAILED` & `CLEANUP_PENDING` 运行、阻塞中的失效连接器；支持 `POST /api/v1/attention/{id}/dismiss` 消除已读失败项）。
  - `POST /api/v1/branches/{id}/forks` 允许 `name` 为空（默认自动命名为“新分支”，首条消息发送时自动替换为首句摘要）。
- **前端改动**：
  - 落地上述 **全部 9 项存量组件减法改造**（输入栏精简 + 偏离态胶囊明确作用域/生命周期、移除文件库独立问答框、Settings 分层与 3 个能力面板去技术化、分支零命名即时派生、审批严格遵循后端 `risk_level` 不得前端放宽）。
  - 单工作台路由支持深链接（如 `?conv=...&branch=...&view=...`）、刷新状态恢复与浏览器历史前进/后退导航。
  - 接入 `AttentionPopover` 与侧栏条件显现的 `待处理 · N` 徽章（基于服务端 `GET /api/v1/attention`，刷新页面/跨对话不丢状态）。
- **验收标准**：
  - 真实用户端到端路径验收（不仅是 `tsc`/Vitest/接口测试）：覆盖深链接刷新恢复、历史回退、偏离态胶囊生效与清除、资料集直跳主对话、设置去技术化配置、跨会话待处理点击直达审批并核验服务端 `risk_level` 边界。

### Sprint F2：个人/组织空间切换 + 组织共享知识库与项目上下文 + 撤权传播 + 分支自然语言收束
- **后端最小配套**：
  - **组织共享知识库与撤权传播**：支持组织级共享知识空间（RLS + 角色授权）、项目上下文继承（项目知识/记忆/技能/默认模型），并确保**组织成员或项目成员被撤权/移除后，其对共享知识库及由该共享资料派生的记忆与归档权限立即失效传播**。
  - **完整 RBAC 校验**：所有组织/项目写操作与管理接口严格按后端实际角色（Owner / Admin / Project Admin 等）强制鉴权，绝不依赖前端隐藏。
  - **分支收束全模式**：补齐 Synthesis / Adopt / Apply 工作区文件合并与冲突检测，提供自然语言意图解析 → Prepare 预览（无冲突/无覆盖可精简确认，有冲突或潜在覆盖强制显式确认）。
- **前端改动**：
  - `SpaceSwitcher`（个人/组织切换，切换后清空旧空间缓存并刷新对话/项目/权限，支持深链接恢复）。
  - `ProjectSidebarSection` + `ProjectDrawer`（1 字段建项目，项目内新对话自动继承项目资料、记忆、技能与默认模型；组织空间可见组织共享资料）。
  - `BranchMergeCard`（在主线对话直接用自然语言发起收束，展示变更与文件覆盖/冲突预览，1 键确认合入）。
- **验收标准**：
  - 个人空间与组织空间切换零串数据；组织共享知识库成员可读、被移除/撤权后检索与派生记忆即时拦截；项目内连开 2 个新对话自动命中项目绑定资料与默认模型。
  - 在主线用自然语言发起分支收束，无冲突路径顺畅、文件覆盖/冲突路径明确拦截确认且源节点可追溯。

### Sprint F3：工作流（自然语言优先 + 成功任务提炼 + L2 高级画布）
- **后端最小配套**：
  - 版本化 Workflow DSL（Schema、图/权限校验、不可变版本）、Temporal 多节点执行器（并行、条件、人工审批点、定时触发、幂等防重复副作用）。
  - 从成功 Run 提炼自然语言步骤与 DSL 草稿的服务；自然语言增量修改草稿的 patch 服务。
- **前端改动**：
  - `WorkflowDraftCard`（对话内展示自然语言步骤、输入参数、审批点与触发方式，支持自然语言继续修改与一键启用）。
  - 侧栏条件显现「流程」区（仅用户拥有流程时显示）+ `Cmd+K` 快捷运行；工作流异常/审批自动汇入 `待处理 · N`。
  - `WorkflowCanvasModal`（卡片上点击「以流程图编辑（高级）」按需打开 React Flow + ELK 画布）。
- **验收标准**：
  - 真实多步成功任务可 2 步提炼为可复用流程，换新输入跑出新成果。
  - 普通用户全程不打开画布即可用自然语言创建、修改并运行含审批点与定时触发的工作流。

### Sprint F4：组织多用户 / 多 Agent 群组协作与管理员治理
- **后端最小配套**：
  - 群组领域（成员、持久化 Agent 成员、`@` 路由、群共享资料/上下文、定向审批门控、严格禁止个人记忆/个人凭证穿透）。
  - 组织配额与用量接口补齐。
- **前端改动**：
  - 组织空间侧栏显现「群组」区（个人空间完全隐藏）；`GroupChatStream`（IM 气泡布局，同任务原地更新 L1 进度，长文转成果）+ `GroupInfoDrawer`。
  - `SettingsModal` 管理员区补齐组织成员/角色管理、配额查看与安全审计视图（仅 `ORG_ADMIN` 可见）。
- **验收标准**：
  - 群内 `@Agent` 响应正常、普通成员互聊不插嘴；个人私有记忆与个人连接器零泄漏；群内审批仅指定决策者可操作，非决策者只见状态。
