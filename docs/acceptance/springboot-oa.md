# Spring Boot OA 联调与工作流验收

2026-12-31，在隔离的测试租户、测试部署和独立 H2 数据目录完成。浏览器访问真实的 Next、FastAPI 和 Spring Boot 服务。业务身份、部门和单据均为虚构数据。没有发起付款、变更真实设备或写入生产部署。

[OA 源码、两份流程和六个验证脚本](springboot-oa/oa-springboot-demo.zip) · [模型交付的对账单](springboot-oa/statement.md) · [重启证据](springboot-oa/restart.json) · [原平台重构验收](group-execution.md)

## 工作流配置

![工作流总览，采购审批在财务待办期间排在草稿之前](springboot-oa/workflows-active.png)

截图时共有 **3 个流程，1 个草稿，2 个已发布**。两个流程收到过外部请求。已发布的采购流程另有未发布更改，当前发布版为 v3，Spring Boot OA 测试部署仍运行 v2。安全租约使用 v1。统计按流程去重，排除归档。待审批计入外部运行，外部运行优先于置顶。切换筛选后标签数量跟随匹配范围。结束后仍保留被实际调用的版本与次数。

| 要核对的内容 | 实际操作和结果 |
| --- | --- |
| 谁调用、使用哪个版本 | [调用统计](springboot-oa/usage-pre.json)按工作流、应用 ID、环境、运行版本分组。配置了应用但没有外部运行时不会计作已调用。无编辑权限的读者看不到应用名称。 |
| 多项筛选是否命中同一条调用 | 两个调用应用同名。浏览器选择采购应用 ID、测试环境和非当前发布版，只返回采购流程，换成当前发布版后为空。[组合筛选](springboot-oa/oa-filtered.png) · [最终列表](springboot-oa/workflows-settled.png) |
| 如何进入正确位置 | 点击流程名称打开配置，点击调用行进入匹配的运行。待办优先，外部运行只能在 OA 审批。链接到测试部署时自动进入测试范围。[待审入口](springboot-oa/recovered-list.png) · [驳回详情](springboot-oa/version-entry.png) |
| 如何检查草稿条件 | 在隔离采购草稿中配置“金额 ≥ 50000，且类别是 IT 设备或部门是研发部”。刷新和重启后仍能读回 3 个值与原分组。[1600 像素画布](springboot-oa/canvas-versions.png) · [1366 像素画布](springboot-oa/canvas-compact.png) |
| 条件边界 | 每层选择全部或任一满足。未完成的条件不写入生效表达式，关闭编辑器会丢弃未应用内容。无法无损转换的表达式留在源码模式。IF 转多分支时保留原来两条并行出边和 ELSE 出边。拒绝重复分支名、歧义和悬空出口。新条件只存草稿，采购回执来自原 v2 部署。 |

列表与详情使用同一套 `publication_state`、`published_version_num` 和 `external_usage[]`。状态值为 `draft`、`published`、`changed`。调用组提供应用标识、环境、版本标识和引用、总数、活动数、等待数、最近运行及仍在进行的运行 ID。调用统计只读取已授权的运行元数据，不包含入参和审批正文。此增量无需新增数据库列。

[PostgreSQL 聚合](../../packages/platform_core/adapters/postgres/workflows.py) · [领域服务](../../packages/platform_core/application/workflow_service.py) · [工作流 API](../../apps/api/routers/workflows.py) · [列表逻辑](../../apps/web/src/features/workflows/workflowList.ts) · [调用入口](../../apps/web/src/features/workflows/WorkflowUsage.tsx) · [递归条件](../../apps/web/src/features/workflows/workflowConditions.ts) · [配置组件](../../apps/web/src/features/workflows/WorkflowConditionEditor.tsx) · [分支连线](../../apps/web/src/features/workflows/workflowGraph.ts) · [运行详情](../../apps/web/src/features/workflows/WorkflowRunsTabView.tsx)

## 外部 OA 真实采购

OA 以独立 HTTP 客户端发起版本化调用。平台推进确定性节点并返回待办和预算指令，OA 验证身份、审批资格、修订号和平台回执。OA 按指令 ID 执行预算变更，按事件 ID 去重。审批动作由自动化脚本使用不同的 OA 测试身份提交。模型仅在下一节参与只读对账。

| 金额 | 走过的节点 | 业务结果 | 运行 ID |
| ---: | --- | --- | --- |
| 49,999.99 | 直属主管、财务直通 | 通过，转应付，修订 7 | `wfr_b8d568b1e85741208cc0` |
| 50,000.00 | 直属主管、财务与法务并行、总经理 | 通过，转应付，修订 13 | `wfr_bc8b5cb880cc4ea3b27f` |
| 65,000.00 | 主管通过、法务驳回、撤销财务待办，未进入总经理审批 | 驳回，释放预算，修订 8 | `wfr_e557623df60040ccab8c` |

[三笔交叉核验记录](springboot-oa/verified.json)以 OA 单据详情与平台版本化运行查询独立比对。三笔流程的技术状态均为 `COMPLETED`，其中一笔的业务结论为 `rejected`。同一单号、运行 ID、业务结果、指令序列及修订号均吻合。采购使用 `v2-b7ff812a8c3c`，两笔核准合计应付 **99,999.99 元**，一笔释放 **65,000.00 元**。

[并行会签](springboot-oa/parallel.png) · [1920×1080 终审](springboot-oa/approved.png) · [驳回](springboot-oa/rejected.png) · [OA 回执页面](springboot-oa/oa-receipt.png) · [回查结果](springboot-oa/receipt.json) · [1366×768](springboot-oa/compact.png) · [390×844](springboot-oa/mobile.png)

安全租约使用 `v1-a54adc256925`。两份工单共享一个文档示例 IP，释放第一份后仅独占地址解除，释放第二份后共享地址解除。重复对账新增应用次数为 0。平台使用真实租约接口，OA 设备为 H2 模拟设备。第一次脚本因确认按钮定位错误中断，更正定位后接着完成原工单。没有等待到期，也没有把完整脚本重跑算作一次通过。[暗色安全运营](springboot-oa/leases.png) · [租约结果](springboot-oa/leases.json)

## 在线自主规划与交付

群里只给业务目标和约束。原始请求如下。

> 请从 OA 采购台账核对最近三笔采购，逐笔列出单号、金额、审批结论和预算状态，算出合计应付和已释放金额，指出下一步。保存为一份 Markdown 对账单供我下载，群里只发完成情况和文件入口。只读核对，不要修改 OA 或发起付款。

平台群聊 Bot 和采购审计员使用 `opencode-go/deepseek-v4.1-flash`。隔离 Worker 的请求观测确认了模型名和 `thinking.type=disabled`，未改写请求。三个回合合计观测到 25 个模型 HTTP 200 响应。HTTP 成功只说明模型请求返回，业务结果另按文件和 OA 记录验证。配置参考 [OpenCode Go](https://opencode.ai/docs/console/go/) 与 [DeepSeek 思考模式](https://api-docs.deepseek.com/guides/thinking_mode)。

Bot 自行查询群资源和可用角色，选择采购审计员并派发。后两次通过群聊追加自然语言要求。Bot 查找原会话后追加指令。三次尝试复用 `conv_77ed192197a442de88dd`。本次没有让模型接管人工审批。没有重新导入模型凭据来做重启验证。

| 尝试 | 执行 Run | 实际结果与修复 |
| --- | --- | --- |
| 1 | `run_451a06e00efa5778901e` | 成功读取台账，未交付文件。单任务也按 12 份固定切分群预算。改成计划结束后按实际任务数分配，保留派发时的角色上限。 |
| 2 | `run_850ff2961bf552668fad` | 续办没有绑定原任务所需的连接器，工具发现失败，随后预算耗尽。修复后继承安装标识并重新验权，保留角色额度上限。 |
| 3 | `run_864c8f7f73f25e29b1f3` | 同一会话继续，执行者只读查询一次 OA，写入并复读 Markdown。群里交付一份文件。平台计时约 35.6 秒。 |

[观测记录](springboot-oa/online.json)保留角色、工具名、HTTP 计数、任务、运行、文件及核验标识。前两次失败按失败展示。重启后仍能从原群进入执行会话并下载同一份文件。浏览器下载件、重启后下载件和服务端原件均为 2,880 字节，SHA-256 为 `16a3a61187a1ef07d14b86f33523e6453516c685c93a7e00f45b09e44ac65499`。核验脚本逐行比对了单号、运行 ID、金额、审批结论、预算状态、汇总结果和下一步。群消息只出现一个文件入口，未包含这三笔单号。重启和界面复验使用的两笔额外订单发生在对账之后，不计入该文件。

[恢复后的原群](springboot-oa/restored-group.png) · [执行会话](springboot-oa/execution.png) · [文件预览](springboot-oa/file-fit.png) · [重启后文件校验](springboot-oa/restored.json) · [下载原件](springboot-oa/statement.md)

[模型接入](../../packages/platform_core/adapters/models/catalog_factory.py) · [预算](../../packages/platform_core/domain/group_execution.py) · [会话派发](../../packages/platform_core/application/group_execution.py) · [托管连接器](../../packages/platform_core/application/agent_connectors.py) · [群消息块](../../packages/platform_core/application/group_blocks.py) · [Markdown 预览](../../apps/web/src/features/knowledge/FilePreviewModal.tsx)

## 审批中途重启

第四单 `PO-E28B848B0BDD3515B7B2` 金额 12,800.00 元。主管已通过且预算已锁。强制中止工作流 Worker，重启 API、Agent Worker 及 Spring Boot，保留 PostgreSQL、Temporal 服务、H2 数据文件、Redis 和 OpenBao。四个进程的 PID 均改变。此次顺序重启从发出信号到平台 API 可用为 10.245 秒，至 OA 登录入口也可用为 15.051 秒。期间 Next 页面有 3 个代理请求返回 500，刷新后恢复访问。服务短时中断，未验证无缝切换。

| 取证项 | 中断前 | 重启后重新登录 | 原待办办结 |
| --- | --- | --- | --- |
| 运行 | `wfr_151191da85274cc68abb` | 同一运行 | 同一运行 |
| 版本 | `v2-b7ff812a8c3c` | 同一版本 | 同一版本 |
| 修订号与待办 | 5，`wft_5d569b98cdf8463bbadc` | 5，同一财务待办 | 7，待办清空 |
| 预算指令 | 1 次锁定 | 原指令 ID，仍锁定 | 原锁定加 1 次转应付 |
| 审批轨迹 | 主管 | 主管 | 主管、财务各 1 次 |

同键重发原申请返回原 Run。重放主管旧决策和重复财务审批各返回 409。最终该订单只有一行，第二次同步新增 0 条事件。重启前后调用统计按字段完全相同。

[进程及耗时](springboot-oa/restart-processes.json) · [中断前列表数据](springboot-oa/usage-pre.json) · [恢复后列表数据](springboot-oa/usage-post.json) · [前后回执与最终状态](springboot-oa/restart.json) · [原待办](springboot-oa/recovered-run.png) · [办结画面](springboot-oa/recovered-completed.png)

复查发现外部审批后详情先变为已完成，时间线仍取旧的待处理记录。将审批查询绑定到运行修订号，选中行使用较新的运行详情。用第五单在 Chrome 中实际验证，全程保持详情页打开，OA 决策、重放检查和页面同步共 2,327 毫秒，主文档导航为 0 次。这个单次观测不代表吞吐或延迟保证。[复验记录](springboot-oa/live.json) · [同步后的页面](springboot-oa/live.png)

## 代码审查和定向验证

原 OA 在页面加载时自动登录全部七个角色。基线请求显示未授权读取安全页面数据返回 200，非法审批动作被当成批准，单据接口包含原始手机号。已切换为服务端 HttpOnly 会话，默认要求配置密码，只有显式启用的回环演示模式可选择测试身份。采购列表、详情和回执按发起人、待办资格或既往审批关系限制。拒绝请求记录状态与安全提示。项目中的外部 OA 源目录为平台仓库的同级目录 `../oa-springboot-demo`，源码包按允许列表收录 24 个文件，未收录本机私有配置、H2 数据、构建产物或密钥。

| 检查 | 先观察到的失败 | 实际通过范围 |
| --- | --- | --- |
| OA 服务、浏览器和角色 | 新会话接口 404，登录选择器不存在，采购身份能看到安全流程标识 | `contracts.cjs`、`workspace.cjs` 两阶段与 `identity.cjs`。未登录 401，安全账号读采购回执 403，旧标签页身份不符 409，非法审批动作 400 |
| 模型与只读工具 | 模型配置失败 2 项，导入器无法解析 1m，回环端点测试 1 项失败 | 分别 3、1、2 项通过。回环连接器要求协议、主机、端口和路径一致。只读策略拒绝 POST |
| 执行预算、续办、汇报 | 预算 2 项失败，续办 2 项失败，失败汇报带无关查询资源 | 预算 5 项通过。续办第一轮只允许 GET 的测试遗漏了受限请求工具，修正为核验 GET 和 HEAD 且拒绝写入，最终 2 项通过。汇报后端 2 项、前端 3 项通过 |
| 平台工作流 | 缺少发布与调用字段、模板响应异常、错误定位待审批运行 | 初始基线 2 项。定向集成选集 6 项通过。列表详情一致性增补后 [3 项集成测试](../../tests/integration/test_workflow_usage.py) 通过，8.73 秒。涉及真实 PostgreSQL，用例含内联执行、构造历史记录。外部 OA 另经独立服务验收 |
| 组合条件与分支 | 条件编辑初始 5 项失败。转换 ELIF 后保留旧出口，校验未拒绝错误出口 | 编辑器 6 项、分支前端 2 项、领域校验 3 项通过。覆盖分组优先级、输入类型、金额边界和无效表达式 |
| 列表、版本与时间线 | 错误展示定时信息、外部运行选错测试范围、已办待办仍显示待处理 | 列表与运行联合选集 4 项、画布版本选集 2 项、审批刷新 2 项通过。浏览器实测无刷新变化。Markdown 对账表全屏时曾用 708 像素容纳 870 像素内容，调整后普通和全屏的表格宽度都与容器一致 |

[分次测试输出摘要](springboot-oa/test-runs.json)直接摘自 pytest 和 Vitest 结果行，各选集有交集，未累计总数。构建使用 Maven 3.8.7、JDK 17、Spring Boot 2.2.11、H2 1.4.197。平台使用 Python 3.12.3、PostgreSQL、MinIO、Temporal 开发服务器和独立 Worker。浏览器为 Chrome 152，Node 22.23.2。Maven 离线打包、TypeScript 增量类型检查、改动 Python 文件 Ruff、JavaScript 语法检查与 `git diff --check` 通过。打包跳过 Maven 测试，OA 验证来自运行中服务。

## 范围与上线前风险

- 这次短测只允许一次隔离凭据导入。模型密钥已从隔离 OpenBao 删除并复查不存在。隔离服务和临时数据库已关闭清理，单独核对了临时 OpenBao 文件不存在，测试租户对象存储前缀清理后为 0 项。平台运行时不读取终端目录。验收资料仅含测试标识、必要结果、真实截图和可复跑源码，未附请求原文日志、授权头、原始模型响应或推理内容。
- 过程包括两次失败和两次群聊续办。第三次才交付。在线模型验证覆盖只读对账，未验证全自动生成并发布 OA 流程。群聊其他能力的完成度见[逐路由矩阵](../product/platform-operations.md)和[阶段验收](group-execution.md)。
- 服务重启发生在已持久化的财务待审点，未覆盖写入与回执之间断电、数据库和 Temporal 服务重启、模型生成中断重连及多机故障。没有跑全量、百任务压力或长时间测试。上线前优先验证写入后响应丢失与撤权期间的恢复。
- 演示版 OA 保留本地身份目录、文件数据库及单套当前部署凭据。切换部署前须处理在途订单。部署版本不匹配会拒绝采信回执。生产接入前应接入企业身份和凭据管理，升级 Spring Boot 与 H2 依赖，配置版本轮换和审计保留。
- 平台升级步骤与无兼容切换见[迁移与回退](../architecture/group-execution.md#切换与数据)。本次未修改本机原 OA 的配置或数据，未对原部署执行发布或切流。
