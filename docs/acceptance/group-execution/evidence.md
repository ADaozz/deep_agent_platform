# 定向测试记录

各行取自同一改动的失败轮与修复后选测轮。通过轮有时带上相邻回归用例，选集可不同，行与行也有重叠。数字保留测试程序输出，未把跳过或未选中项算作通过。

| 行为 | 失败原因 | Red | Green |
| --- | --- | --- | --- |
| 统筹白名单 | 仍向群回合注入执行能力，工作流工具超出只读集 | 2 failed, 1 deselected in 1.09s | 13 passed, 1 deselected in 2.08s |
| 运行时发现 | 未在动态加载前隔离群角色 | 2 failed in 1.02s | 2 passed in 0.87s |
| 派发去重 | 缺少 dispatch_execution | 1 failed in 4.26s | 1 passed in 3.56s |
| 用户接管 | 追加指令没有预期版本校验 | 1 failed, 1 deselected in 3.77s | 1 passed, 1 deselected in 5.89s |
| 审批逻辑 | 缺少可逐级驳回的审批模板 | 1 failed in 0.40s | 4 passed in 0.36s |
| 执行者创建与修改草稿 | 缺少 executor_tools，随后修复权限与资源校验 | 1 failed, 2 deselected in 4.71s | 1 passed, 2 deselected in 3.89s |
| 结果与回调 | 缺少受理和独立汇报，成员间可见性不正确 | 2 failed, 3 deselected in 5.03s | 2 passed, 3 deselected in 7.66s |
| 授权与原运行恢复 | 不能声明受限连接器 | 1 failed, 8 deselected in 4.21s | 1 passed, 8 deselected in 5.33s |
| 私有事件 | 内部文本出现在投影事件中 | 5 failed, 1 passed in 1.66s | 6 passed in 1.50s |
| 派发上限与工作进程中断 | 依赖没有取消，项目工作空间校验失败 | 3 failed, 13 deselected in 9.27s | 3 passed, 13 deselected in 9.48s |
| 审批运行停止 | 执行器返回后停止操作与状态冲突。另一次失败来自测试辅助函数的参数重名 | 2 failed, 16 deselected in 8.25s | 2 passed, 16 deselected in 7.41s |
| 会话与资料回放 | 同名会话丢失，项目授权资料没有资源块 | 2 failed, 18 deselected in 9.15s | 2 passed, 18 deselected in 8.08s |
| 依赖和待处理定位 | 缺少实际节点，解绑后下游仍启动 | 2 failed, 20 deselected in 6.16s | 3 passed, 19 deselected in 7.82s |
| 团队交付文件 | 普通成员无法交付自己的受限文件 | 1 failed in 4.40s | 1 passed in 5.28s |
| Worker 对账 | 按租户扫描时混入其他发起人的任务，缺少补报 | 1 failed in 4.19s | 3 passed in 5.29s |
| 按点名顺序交接 | 回复写入后未保留下个角色的执行名额 | 1 failed, 9 deselected in 4.09s | 9 passed, 22 deselected in 9.87s |
| 连接器和网页工具 | 授权失效后工具返回了原始结果 | 3 failed, 1 passed in 1.97s | 4 passed in 1.53s |
| 版本和草稿约束 | 缺少 draft_only、共享历史隔离和排队任务绑定 | 4 failed, 16 deselected in 8.22s | 4 passed, 16 deselected in 8.96s |
| 排队取消、授权入口、重试 | 恢复或取消重放丢失原任务约束，目录与接口不一致 | 4 failed, 23 deselected in 8.05s | 5 passed, 22 deselected in 10.15s |
| 人工入口服务端 | 没有生成可复核的手工操作入口 | 1 failed, 23 deselected in 4.65s | 2 passed, 23 deselected in 3.93s |
| 建群与群资料 | 缺少 group 产物契约和群版本信息 | 2 failed, 24 deselected in 5.40s | 4 passed, 31 deselected in 6.15s |
| 拒绝审计 | 缺少拒绝事件。回归中核实路由模板为路由声明路径，并补充端点和状态码断言 | 3 failed, 42 deselected in 3.92s | 4 passed, 41 deselected in 4.68s |
| 中断后部分成果 | 工作流草稿已核验，执行中断后却报告全部失败 | 1 failed, 27 deselected in 5.99s | 3 passed, 28 deselected in 11.18s |
| 能力矩阵准确性 | 错把服务返回对象字段及日期格式化方法记为服务成员 | 1 failed, 1 deselected in 0.20s | 2 passed in 0.30s |
| 运行先落库、回调缺失 | 对账补发了汇报，会话仍错误显示 running | 1 failed, 1 deselected in 4.47s | 2 passed, 28 deselected in 5.32s |
| Worker 异常边界 | 模拟服务异常中的敏感标记在群任务失败日志中出现 | 1 failed, 1 deselected in 2.73s | 2 passed in 2.25s |
| 紧凑消息块 | 会话块及点击行为与协议不符 | 4 failed，20 skipped (24) · 2.27s | 29 passed (29) · 3.32s |
| 分屏重挂载 | 草稿与任务组展开状态丢失 | 2 failed，21 skipped (23) · 1.82s | 7 passed，22 skipped (29) · 3.65s |
| 按标识导航 | 没有定位正确分支或聚焦已有分屏 | 3 failed，8 skipped (11) · 5.19s | 5 passed，6 skipped (11) · 2.37s |
| 排队控制请求 | 取消时缺少预期任务 ID | 1 failed，10 skipped (11) · 2.24s | 1 passed，10 skipped (11) · 2.15s |
| 选中项定位 | 恢复群聊后选中项没有 aria-current | 1 failed，23 skipped (24) · 1.83s | 4 passed，20 skipped (24) · 2.50s |
| 人工入口客户端 | 解析器未识别 manual_action | 1 failed，24 skipped (25) · 2.14s | 2 passed，23 skipped (25) · 1.73s |

## 其他实测记录

验证前基线与最后复核执行了不同选集。测试环境使用独立数据库、测试身份和存储桶。原始日志可能包含运行参数，仓库只保存摘要。

- 变更前的后端选测 · 13 passed in 2.05s
- 变更前群聊前端 · 14 passed (14) · 2.71s
- 执行配额 · 14 passed in 3.51s
- 最终事件脱敏 · 7 passed in 1.83s
- 工作流诊断 · 12 passed in 0.32s
- 人工确认中止 · 1 passed, 10 deselected in 5.28s
- 连接器权限与策略 · 12 passed in 1.56s
- 接管后重试限制 · 2 passed in 9.29s
- 连接器交互选测 · 2 passed，3 skipped (5) · 3.21s
- 消息发送 · 3 passed，25 skipped (28) · 2.17s
- 同名任务切换与断开重连单独复跑 · 1 passed，21 skipped (22) · 2.60s
- 任务组展开状态 · 3 passed，19 skipped (22) · 2.45s
- 统筹、托管会话、运行时和清单 · 25 passed in 2.39s

同名任务用例在一次组合运行中出现 5 秒超时，单项复跑通过，后来与选中项和资源撤权一起执行也通过。未以提高超时阈值解决。

## 检查方法

- [统筹约束](../../../tests/unit/test_bot_coordinator_and_project_sessions.py)与[运行时](../../../tests/unit/test_coordinator_runtime.py)覆盖实例绑定、混合调用、动态提供方、配额和取消。[连接器策略](../../../tests/unit/test_managed_connector_policy.py)使用本地测试身份和受控传输。另一次回环 HTTP 检查观察到 `GET /read`、`HEAD /read` 和 `GET /expired`。401 结果指向原安装，返回内容未含已知测试凭证。
- [会话、授权和结果](../../../tests/integration/test_group_execution.py)、[队列](../../../tests/integration/test_coordinator_queue.py)、[交付文件](../../../tests/integration/test_execution_files.py)及[重试](../../../tests/integration/test_managed_retry.py)使用隔离数据库。外部派发在边界捕获，按场景推进运行状态。[Worker 恢复](../../../tests/integration/test_worker_reconciliation.py)的租约与重复投递用例使用实际 PostgreSQL 租约和模拟 Temporal 客户端。同一文件另有独立的真实进程用例，结果见下节。
- [群聊界面](../../../apps/web/src/__tests__/group-chat.test.tsx)、[执行会话](../../../apps/web/src/__tests__/managed-sessions-ui.test.tsx)与[分屏](../../../apps/web/src/__tests__/multi-pane-workspace.test.tsx)在 Vitest 内验证组件交互。下方截图另由真实浏览器产生。
- 空库迁移到 `0045_project_creation` 耗时 0.88 秒，核对新增的 5 个索引与 2 条策略。此数值不代表有业务数据时的迁移耗时。Web `tsc --noEmit --pretty false` 退出码为 0。

## 实际 Temporal 与 Worker

在单独创建且迁移到 0045 的空数据库、独立队列和本地 Temporal CLI 1.10.2（Server 1.32.3，内存存储）上单独执行 `test_temporal_delivers_assignment_then_fresh_worker_repairs_missing_callback`。统筹任务由测试驱动领取，执行会话使用真实 TemporalDispatch 和两次独立启动的 Agent Worker。没有模型调用，也没有实际访问测试连接器的远端。

1. 在 Worker 启动前，已派发的 Run 处于 `QUEUED`。
2. 启动第一个进程，过期的测试授权使运行进入 `WAITING_INPUT`，对应群消息块显示 `waiting_authorization`。
3. 结束该进程。由测试在仓储提交 `CANCELLED`，有意省略回调，模拟落库后未通知的断点。此时仍只有用户消息和受理消息。
4. 启动第二个进程，启动对账恢复原会话状态，群消息变为三条，原分支仍只有一个 Run。再次对账没有生成第二条汇报。

首次执行为 `1 passed, 2 deselected in 11.23s`。随后给七个活动入口增加异常脱敏，并用同一用例复核，结果为 `1 passed, 2 deselected in 16.64s`。两次均已停止临时服务器并删除对应的临时数据库。这是同一用例的复验，未做运行中强杀或集群容灾。应用层的异常边界用例另校验日志、对外异常与异常链，见[断言](../../../tests/unit/test_worker_reconciliation_startup.py)。

## 页面取证

尺寸直接读取 Chrome 截图的 PNG 文件头。

| 页面 | 视口 |
| --- | --- |
| [群聊](group-light.png) | 1920 × 1080 |
| [并行任务展开](group-expanded.png) | 1600 × 900 |
| [暗色群聊](group-dark.png) | 1366 × 768 |
| [用户接管](handover.png) | 1600 × 900 |
| [暗色执行会话](session-dark.png) | 1366 × 768 |
| [双窗](dual-pane.png) | 1600 × 900 |
| [三窗选中任务](triple-pane.png) | 1366 × 768 |
| [三级审批画布](canvas.png) | 1600 × 900 |
| [文件预览](file-report.png) | 1600 × 900 |
| [人工授权入口](manual-action.png) | 1600 × 900 |
| [连接器设置](manual-target.png) | 1600 × 900 |
