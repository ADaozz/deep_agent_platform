# 群聊统筹与执行会话验收

基于 `057523d` 的工作区改动，2026-12-31。**核心链路通过定向验证，整体为部分完成。** 未部署生产，未宣称全部业务已自动化。本次按要求限制测试规模，不执行全库回归、百任务压力测试或长时间故障演练。

[架构、接口与迁移](../architecture/group-execution.md) · [能力边界](../product/platform-capabilities.md) · [逐路由矩阵](../product/platform-operations.md) · [红绿记录与 11 张截图](group-execution/evidence.md)

追加验收见 [Spring Boot OA、在线群聊对账与重启恢复](springboot-oa.md)。下文原六个场景的范围保留不变。新增场景使用在线模型选择执行人并生成文件，审批由 OA 测试身份完成。

## 代码审查与改动

| 初始判断 | 仓库中的路径和问题 | 本次处理 |
| --- | --- | --- |
| 可以直接复用 | Conversation、Branch、Run、群任务队列、工作流引擎、文件和注意力服务、多窗工作台 | 保留原领域模型、存储、权限与交互入口 |
| 需要重构 | 群回合使用工具黑名单，包含直接执行及恢复流程的工具 | 专用统筹运行器，显式绑定 12 项查询和调度能力 |
| 需要补充 | 派发与真实运行关联不足，缺少依赖、完成凭据、点击复核和操作清单 | 任务预留、分支关联、运行证据、版本化消息、能力目录和资源解析 |
| 存在重复实现 | 同步角色互调与托管会话并行，前端从正文和标题寻找目标 | 统一用托管会话执行。用户点名的多人发言仍按原消息顺序交接。资源只按 ID 解析 |
| 存在权限风险 | 群来源可能获得普通运行时能力，托管内容、连接器结果与私有摘要可能进入共享视图 | 权限上限叠加实时校验，受限会话 RLS，回执按读者投影，拒绝审计与事件脱敏 |
| 存在生产可靠性风险 | 先写后派、回调断点、扫描近期会话去重和控制者竞争可能丢任务或重复汇报 | 事务化受理、版本控制、稳定幂等键、一次汇报约束、Worker 对账和不明确结果隔离 |

## 阶段验收

| 阶段 | 结果 | 依据和范围 |
| --- | --- | --- |
| 0 审查与基线 | 已完成且验证通过 | 修改前的后端选测 13 项，前端群聊选测 14 项，均通过。未测其他基线。 |
| 1 职责和权限 | 已完成且验证通过 | 区分统筹、执行、普通会话与确定性工作流。无角色的群来源拒绝创建执行环境。 |
| 2 失败契约 | 已完成且验证通过 | 先复现白名单、动态发现、派发、接管等失败，再实现并复核。详见逐项红绿记录。 |
| 3 统筹运行时 | 已完成且验证通过 | 绑定实例、拒绝混合违规批次、无动态执行提供方。普通对话保留执行路径。 |
| 4 会话生命周期 | 已完成且验证通过 | 同键派发、排队、启动、会话复用、控制版本、待审批取消、接管与交还通过选测。 |
| 5 能力目录 | 部分完成 | 扫描 12 个 Web 页面、261 条 API，35 条有范围受限的同类动作。目录列出 47 个非人工动作及 22 个人工指引，含需配置的条件能力。 |
| 6 完成与补报 | 已完成且验证通过 | PostgreSQL 测试覆盖依赖放行、终态核对、故障补报、并发消费和部分成果。另验本地 Temporal 与两个 Worker 进程。未做集群故障演练。 |
| 7 消息块 | 已完成且验证通过 | v1 历史重读、任务组、实时刷新、资源失效、权限收缩和人工入口。旧协议停用。 |
| 8 导航与分屏 | 已完成且验证通过 | 会话、分支、群聊、工作流、文件、分屏聚焦、返回草稿及选中项通过定向检查。部分资源只覆盖组件和服务。 |
| 9 安全与故障 | 部分完成 | 覆盖短时竞争、权限变化、隔离、连接器过期、失败重放与拒绝审计。跨服务并发压力和大范围策略组合未测。 |
| 10 业务与视觉 | 部分完成 | 真实服务、浏览器、双窗、三窗、三种分辨率及暗色已检查。在线自主规划验证了 OA 对账。真实 OAuth 授权未测。 |
| 11 整理与回归 | 部分完成 | 更新架构、能力、迁移和验收材料。定向回归、静态检查和空库升级通过，未跑完整套件。 |

## 六个业务场景

| 场景 | 实际走过的路径 | 结论与边界 |
| --- | --- | --- |
| 三级审批 | 从群聊派发，经执行工具创建 `tpl_sequential_approval` 草稿并校验，三个人工审批节点各有驳回出口。解释器覆盖全部同意与逐级驳回。群汇报返回真实草稿 ID。浏览器打开[画布](group-execution/canvas.png)。 | 已验证服务、解释器与页面。未调用在线模型决定派发。 |
| 改为两级 | 在同一会话创建新 Run，执行者读取最新 DSL，按 `expected_updated_at` 修改并校验。过期编辑被拒绝，单独打开编辑器不污染托管上下文。 | 已验证真实服务和数据库。未做双浏览器同时编辑。 |
| 资料分析报告 | 真实项目库上传、索引、分页读文档、解绑后隐藏。另验工作区文件变为受限成果、撤权后无法预览。浏览器打开由检查驱动根据实际审批 DSL 生成的 [203 字节报告](group-execution/file-report.png)。 | 分段通过。未以模型自动分析全部需求文档并生成同一报告。 |
| 并行检查 | 同一计划中 A、B 获得独立运行，C 仅在 A 有有效输出后启动。B 先失败，补报故障恢复后仅有一条汇报。[任务组](group-execution/group-expanded.png)可逐项进入会话。 | 已验证调度、诊断和汇报。未计量多个真实模型同时运行的吞吐。 |
| 重新授权 | 创建测试安装并令连接失效，原运行进入等待，只有本人获得待办和授权入口。提前恢复被拒绝，以原凭证引用重新连接后原 Run 进入恢复，同键只产生一个命令。另验[授权入口](group-execution/manual-action.png)打开[连接器设置](group-execution/manual-target.png)。 | 本地授权状态机通过。未访问外部 OAuth 或验证远端副作用。 |
| 中途改为仅草稿 | 对原任务收紧 `draft_only`，在工具和工作流推进时检查，禁止借私有重试解除限制。已提交的草稿在后续失败时仍标为部分成果，后续步骤停止。 | 结构化约束通过选测。发布由用户在工作流页面完成。自然语言识别和远端发布竞态未测。 |

## 数据与测试边界

环境为隔离的 PostgreSQL 17.12、无 BYPASSRLS 的应用角色、隔离的 MinIO 桶、Python 3.12.3、Node 22.23.2、Next 15.5.29、FastAPI 和 Chrome 152。使用测试租户与测试身份。浏览器连接本地运行的前后端。浏览器场景的驱动调用已绑定的统筹工具和执行工具，捕获外部派发并向运行服务提交完成状态，走实际群任务、会话、结果、文件和工作流持久化。没有向线上模型、外部连接器或生产系统提交这些测试任务。

| 检查 | 观察结果 |
| --- | --- |
| 单元与契约 | 统筹、托管、运行时和清单选集 25 项通过，2.39 秒。矩阵新增服务成员断言后单独 2 项通过，0.30 秒。工作流审批路径 4 项通过，0.36 秒。不同选集有重复。 |
| 集成与安全 | 组织、项目和群成员关系、授权撤回、同名定位、会话私有性、文件、连接器恢复、控制版本和拒绝审计有定向证据。审批取消、草稿校验、失败重试等见[记录](group-execution/evidence.md)。 |
| 并发与队列 | 两个线程同键派发仅产生一个任务、一个会话和一次运行投递，该选测耗时 3.56 秒。三任务场景初始两项投递、一项等待，放行后共三次投递。两名补报消费者只写入一条有效汇报。含该路径的三项选测共 7.82 秒。 |
| 故障与恢复 | 触发写汇报失败后重建应用服务恢复，未重新派发业务。Worker 的三项选测用时 5.29 秒，覆盖启动对账、保留活租约、隔离失联运行和扫描失败补报。该选集中的 Temporal 客户端使用测试替身。时间均为选测墙钟耗时，未采集单请求延迟、长期积压或恢复时间分位数。 |
| 本地 Temporal | 真实派发后，首个 Worker 将执行会话推进到等待授权。模拟取消落库后漏发回调，第二个 Worker 启动后修正会话状态并补报。只有一个 Run、一条有效汇报。单项 11.23 秒，异常脱敏后复验 16.64 秒。[复现步骤](group-execution/evidence.md#实际-temporal-与-worker) |
| 浏览器 | 主场景中 8 次块解析请求成功，观察到 3 个不同执行会话、画布和文件预览，未观察到 4xx、5xx 或页面异常。检查 1920×1080、1600×900、1366×768、暗色与分屏，页面无横向滚动。三窗选中项定位修正后在可视区。另一次重启后的辅助脚本曾在空白页访问存储失败，重新进入实际页面后完成人工入口检查。 |
| 静态与迁移 | 修改范围的 Python 文件 Ruff 检查、Web TypeScript 类型检查和 `git diff --check` 通过。新建空库升级到 `0045_project_creation` 并核对索引和策略，耗时 0.88 秒。 |

## 主要文件

| 职责 | 实现 |
| --- | --- |
| 角色与统筹 | [RuntimeScope](../../packages/contracts/runtime.py)、[群回合](../../packages/platform_core/application/group_turn.py)、[工具策略](../../packages/platform_core/application/coordinator_tools.py)、[运行器](../../packages/runtime_adapter/coordinator_runner.py) |
| 委派与控制 | [派发](../../packages/platform_core/application/group_execution.py)、[会话控制](../../packages/platform_core/application/session_control.py)、[执行授权](../../packages/platform_core/application/execution_authority.py)、[运行服务](../../packages/platform_core/application/agent_run_service.py) |
| 事务和恢复 | [任务仓储](../../packages/platform_core/adapters/postgres/group_execution.py)、[群事务](../../packages/platform_core/adapters/postgres/groups.py)、[运行事务](../../packages/platform_core/adapters/postgres/runs.py)、[Worker 对账](../../packages/platform_core/application/worker_reconciler.py)、[活动异常边界](../../packages/platform_core/adapters/temporal_activity.py) |
| 能力 | [元数据](../../packages/platform_core/application/platform_capability_catalog.py)、[领域工具](../../packages/platform_core/application/platform_capabilities.py)、[工作流](../../packages/platform_core/application/agent_workflows.py)、[连接器](../../packages/platform_core/application/agent_connectors.py)、[清单生成](../../scripts/platform_inventory.py) |
| 汇报和交付 | [结果结算](../../packages/platform_core/application/execution_results.py)、[消息投影](../../packages/platform_core/application/group_messages.py)、[资源复核](../../packages/platform_core/application/group_blocks.py)、[群路由](../../apps/api/routers/groups.py)、[会话路由](../../apps/api/routers/conversations.py) |
| 页面 | [协议](../../apps/web/src/lib/api/groupBlocks.ts)、[消息块](../../apps/web/src/features/groups/GroupMessageBlocks.tsx)、[执行会话](../../apps/web/src/components/chat/ManagedSession.tsx)、[资源导航](../../apps/web/src/components/chat/groupResourceNavigation.tsx)、[分屏](../../apps/web/src/components/chat/multiPane.ts)、[群位置](../../apps/web/src/features/groups/groupPosition.ts) |

## 上线前仍需处理

| 完成度 | 范围 |
| --- | --- |
| 已完成且验证通过 | 包括前表的统筹、执行会话、审批草稿、故障补报和浏览器主路径。结论限于[逐项实测](group-execution/evidence.md)。 |
| 已完成但尚未验证 | 生产投递、不同部署拓扑下的租约恢复、含实际历史数据的升级及部分资源的浏览器路径需要在预发布环境验证。 |
| 部分完成 | 226 条路由没有直接群聊动作，含认证、治理、集成内部接口和可继续补充的业务功能。当前只给发起人展示私有工作成果，其他群成员看到安全状态。部分人工指引进入所属页面，需用户再选具体对象。 |
| 外部依赖阻塞 | 未接入第三方 OAuth 账号和生产规模的 Temporal 集群。在线模型只在后续独立的 OA 只读对账场景中启用。 |
| 尚未实现 | 通用的跨项目授权会话全文检索、所有业务页面对应的自动化工具、任意外部写操作的确认后自动执行，以及对所有资源类型统一分屏。发布、变更成员权限、删除、认证与外部副作用仍需用户在原页面操作。 |

短测不能证明生产容量。已补测外部审批等待期间强制中断工作流 Worker 和服务重启。百任务、多群长期积压、外部写入过程中强杀和长连接故障演练未执行。

切换前先备份、排空旧队列，按[迁移流程](../architecture/group-execution.md#切换与数据)统一升级。无旧逻辑兼容或自动回填。原群消息没有 v1 版本时不会显示，缺少发起人授权的旧托管会话不可进入。生产放量前优先验证真实身份和模型下的受理、撤权、重连与补报。
