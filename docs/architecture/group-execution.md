# 群聊统筹与执行会话

## 设计约束

用户在群里提出业务目标。群角色只持有元数据和托管控制工具。普通交流不创建任务会话。执行角色在独立会话里使用业务工具。确定性流程仍由工作流服务推进。群里只显示可见的执行状态与经服务端验证的资源。

| 现有路径 | 变更边界 |
| --- | --- |
| 群回合和托管会话共用 group 来源 | 保留来源以沿用隐私策略，额外区分 group_coordinator 和 session_executor |
| Bot 黑名单、知识库动态加载、工作流运行与人工审批 | 只绑定受信任的统筹工具实例，模型请求和调用时都校验 |
| 同步角色互调和异步托管并存 | 自动执行统一用 Conversation、Branch 和 Run。人类点名聊天仍走群回合 |
| 创建前扫描最近 100 条记录 | 使用持久化幂等键，绑定发起人、来源任务和指令 |
| 在完成回调中截取输出首行发到群 | 按受理任务关联的运行终态结算，汇报独立重试，正文不含执行原文 |
| 前端通过标题和正文匹配 | 新消息带版本化 blocks。按稳定 ID 定位，读取与点击分别授权 |

## 状态与依赖

群回合持有来源消息和派发者。一次派发有独立的任务标识。任务关联执行角色、会话、分支和本次 Run。追加新一轮保留会话和分支，创建新的 Run。正在执行时追加的指导是控制命令。交接控制权递增 control_version。数据库写入时检查原版本，防止交还后老命令重新生效。

计划只能依赖同一次群回合先前受理的步骤，形成有向无环图。预留与启动分开，等待依赖不占执行名额。并发限制按群执行，独立任务不阻塞统筹回合。仅在前置成功且有有效结果时继续。失败和取消阻断依赖。等待授权、人工输入与暂停保留未完成状态。

运行记录是执行事实来源。回调推进后续任务，Worker 对账负责修复漏投递。按来源回合收齐结果后写入一条幂等的确定性汇报。未知的外部副作用需要核实。重试汇报不能触发业务重跑。

## 权限和显示

派发上限来自服务端的发起人、租户、工作空间、项目、群和执行角色。运行时重新求交，不接受模型声明的授权。受限会话只对仍有权限的发起人开放。群事件只负责失效通知，客户端从授权 API 重读。消息块存资源标识，在读取和点击时向对应领域服务验证。没有资源证据的会话结束只代表运行终结。工作流已启动不代表业务已完成。

## 设计取舍

三份独立设计在权限边界、任务依赖、恢复与可见性上达成一致。选用现有群任务与运行调度，保留群分支的事务写入。单靠隐藏工具会遗漏动态加载和提前执行的中间件。另建聊天或工作流系统会增加两套状态的同步成本。三个可用并行席位使用同一指定模型，按项目约束跳过跨家族评审。

## 运行边界

| 上下文 | 入口与运行权限 |
| --- | --- |
| 群聊统筹 `group_coordinator` | [GroupTurnExecutor](../../packages/platform_core/application/group_turn.py) 创建一次性统筹回合。[CoordinatorRunner](../../packages/runtime_adapter/coordinator_runner.py) 只接收当前作用域绑定的具体工具实例，没有工作区执行、插件发现、通用工具加载或子任务中间件。 |
| 托管执行 `session_executor` | [AgentRunService](../../packages/platform_core/application/agent_run_service.py) 在授权会话、分支和运行中装配执行工具，复用沙箱、文件、知识库、工作流和连接器服务。禁止递归委派和主动发群消息。 |
| 普通对话 `interactive` | 沿用普通会话的执行链。群聊来源缺少显式角色时拒绝创建运行环境。 |
| 确定性工作流 | 沿用 WorkflowService、运行快照和原有 Worker。群来源运行在创建和推进时重新核对发起会话、项目、角色和任务限制。 |

[统筹白名单](../../packages/platform_core/application/coordinator_tools.py)限定 12 个工具。发现与定位用 `discover_platform_capabilities`、`query_group_resources`、`query_attention_inbox`、`discover_workflows`、`list_workflow_runs`、`get_workflow_run` 和 `list_group_agents`。调度用 `create_managed_session`、`list_managed_sessions`、`inspect_managed_session`、`instruct_managed_session` 和 `control_managed_session`。实际集合还受当前策略约束。调用前校验整批名称、实例、租约和身份。同名工具、未注册的 Provider 和工具返回的指令均不能授予新权限。

[执行授权](../../packages/platform_core/application/execution_authority.py)以服务端真实身份、领域策略、当前成员关系和执行角色绑定计算权限。会话创建与每次委派记录权限上限，后续调用同时受两个上限和实时权限约束。撤销会缩小范围，提权不扩大已派任务。指定连接器后限制到该安装。受限上游文本仅能进入同一计划中具有足够权限的下游，必须保持原始授权，资源逐项复核。授权变化阻止执行时保留拒绝审计。API 拒绝审计使用路由模板、端点和状态码，不记录请求正文、路径实值或凭证。

## 任务、会话和控制契约

- 群消息使用 `node_id`。用户提交的 `idempotency_key` 标识一次发送。受理事务关联来源节点、群和被点名的统筹角色。机器人汇报不能触发互相应答。
- [群任务](../../packages/platform_core/domain/group_execution.py)的 `payload.kind` 明确为 `coordinator` 或 `execution`。根任务记录来源群、消息、发起人和统筹者。子任务的 `parent_task_id` 关联根任务，`owner_agent_id` 标识执行者。任务表上的 `idempotency_key` 对应 `assignment_id`，绑定租户、群、发起人和根任务。相同派发键与不同指令或依赖的组合会被拒绝。
- [派发](../../packages/platform_core/application/group_execution.py)在同一事务中预留任务和会话分支，或绑定已有受管会话。受理结果含 `task_id`、`assignment_id`、`parent_task_id`、`source_message_id`、`coordinator_agent_id`、`manager_agent_id`、`conversation_id`、`branch_id`、`control_version`、`status` 和可空的 `run_id`。租户、工作空间、项目、发起人和时间戳沿用原记录。排队阶段没有虚构的 Run。
- 统筹最多 8 步、12 次工具调用。子任务数上限取 12 和群协作轮次乘并发数的较小值，并检查委派深度和总预算。统筹期间按 12 份保守预留。统筹结束时，事务记录实际派发数。之后按实际份数分配计划预算，受当前群预算及派发时角色上限共同约束。运行最多 32 轮模型调用、64 次工具调用。提供方未报告用量时按消息和工具估计。任务顺序由当前统筹回合选择，服务端只接受对本轮已受理任务的依赖。
- 续办保留原会话指定的连接器安装 ID。新运行重新解析授权并装配所需工具，模型不能替换授权范围。托管 HTTP 读取仅允许 GET 或 HEAD，回环地址另核对协议、主机、端口及路径。见[外部 OA 在线验收](../acceptance/springboot-oa.md)。
- [会话控制](../../packages/platform_core/application/session_control.py)用 `expected_version`、`expected_run_id` 和 `idempotency_key` 绑定命令。取消尚无运行的任务另传 `expected_task_id`。接管与交还用最新控制版本。人接管后 Bot 不能继续下指令。追加到已结束会话会生成新的任务和运行，原会话、分支及已交付的报告不变。在途指导可收紧 `draft_only`，阻止尚未开始的试运行、运行和恢复。已经生效的业务变化不自动撤回。
- `QUEUED` 在缺少依赖或并发名额时保留。启动事务创建 Run 并更新为 `RUNNING`。暂停、人工输入、授权、工作流等待和恢复通过当前运行与关联流程投影。调度终态为 `COMPLETED`、`FAILED`、`CANCELLED`。任务结果另存 `status`、`verification`、`warnings` 和 `requires_user_action`。只有 `valid_output` 为真且权限仍有效的前置任务可释放后续步骤。

## 结果与恢复

[结果服务](../../packages/platform_core/application/execution_results.py)从原 Run、受信服务回执及资源现状结算。检索记录只用于定位。草稿创建或修改需校验通过，文件需实际生成，流程运行需到达完成态。分析结果只标记为可在会话查看。发生中断但已有已核验成果时，调度失败并阻断下游，汇报保留部分成果。取消也不会撤销已提交的草稿。未知副作用进入待核实状态。接管后仅允许对符合条件、没有已开始工具操作或已交付成果的失败运行进行私有重试。

[PostgreSQL 执行仓储](../../packages/platform_core/adapters/postgres/group_execution.py)保存受理、控制、完成和待汇报状态。回调按 Run 查任务，收齐后按根任务写入一次汇报。`report_pending` 使补报与业务执行分离。[Worker 对账](../../packages/platform_core/application/worker_reconciler.py)按租户和发起人恢复未送达的排队项，核对租约和版本，对失联运行隔离为 `CLEANUP_PENDING`。结算事务会修复运行终态已持久化、会话状态却未同步的断点，只作用于相同所有者、会话与默认分支的最新运行。待核实项需要人工核对，外部业务无通用的恰好一次保证。

[活动异常边界](../../packages/platform_core/adapters/temporal_activity.py)只记录操作、受控标识和错误类型。普通失败不把原异常、上下文链或供应商响应送入 Temporal，保留原有活动重试限制和取消语义。

## 消息与导航

消息只读写 `schema_version=1`。正文沿用消息节点，块描述持久化到 `collab.message_meta.blocks`。模型只能通过当前受信调用产生候选资源。持久化描述符绑定任务和块 ID，列表返回给当前读者的投影附带标题、状态、定位信息与可用操作。后续统筹回合只读共享正文。群事件触发授权列表刷新，不广播私有摘要。点击时再请求 `GET /api/v1/groups/{group_id}/messages/{node_id}/blocks/{block_id}`，核对块、任务、类型、资源及坐标。

| 块类型 | 目标与降级 |
| --- | --- |
| `execution_session`、`conversation` | 用会话和分支 ID 定位，支持消息坐标。已打开时聚焦分屏。可显式新开分屏，返回群聊恢复草稿、展开、滚动和选中位置。 |
| `task_group` | 默认折叠显示计数，展开后分别进入各执行会话。每组最多 12 项。 |
| `workflow`、`workflow_run` | 定位工作流画布或运行详情，按返回坐标选择版本和节点。草稿更新后显示版本变化。 |
| `file`、`artifact`、`knowledge_space` | 复用文件预览、成果检查器和资料空间面板。 |
| `project`、`group` | 进入指定项目或群聊。项目列表重新检查租户和归档状态。 |
| `attention`、`approval` | 重新读取未关闭的待办，进入对应流程、执行会话或授权入口。 |
| `manual_action` | 只能打开目录允许的页面或设置项，用户自行完成敏感操作。 |
| `error` | 仅显示不可用提示。无权限的其他群成员拿不到任务详情或资源标题。 |

[前端协议](../../apps/web/src/lib/api/groupBlocks.ts)拒绝任意 URL、未知类型、重复标识和超限列表。每条消息最多 20 个顶层块。展示由 [GroupMessageBlocks](../../apps/web/src/features/groups/GroupMessageBlocks.tsx) 负责，资源分派由 [groupResourceNavigation](../../apps/web/src/components/chat/groupResourceNavigation.tsx) 负责。分屏定位仅适用于工作台现有的群聊和会话窗口。

## 切换与数据

1. 备份数据库和文件，排空原群任务，暂停旧 API、Worker 和前端写入。部署前核对组织群使用团队工作空间。新组织同步建立团队空间，只有个人空间的既有组织需要管理员创建团队空间。
2. 使用迁移角色执行 `alembic upgrade head`。[0043](../../migrations/versions/0043_group_execution.py) 增加受限会话 RLS 与任务索引。[0044](../../migrations/versions/0044_group_blocks.py) 增加消息版本、块和按租户、群、根任务唯一的 `report_for`。[0045](../../migrations/versions/0045_project_creation.py) 增加带强制 RLS 的项目创建回执表，绑定租户、用户、工作空间、群、键摘要及请求指纹。
3. 同步切换 API、Worker 与 Web。旧行留在库内，不做数据回填。缺少 v1 版本的旧群消息不会出现在界面或模型上下文中。缺少显式任务种类的旧任务不会按新规则调度。缺少发起人授权记录的旧托管会话不可用。无正文推断、标题匹配或旧工具回退。
4. 用测试身份核对授权、派发、接管和补报。降级会删除新字段和幂等记录，不能恢复已经产生的业务副作用。生产回退前需停写，核对外部结果并使用一致备份恢复。

[完整能力矩阵](../product/platform-operations.md) · [验收与未覆盖范围](../acceptance/group-execution.md)
