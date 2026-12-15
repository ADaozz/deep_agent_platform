# 平台专项排查清单

对照 `4fc87cc`。历史[需求矩阵](../product/requirement-traceability-matrix.md)的 74 条记录中有 62 条在原验收时标为通过，7 条已实现但验收不充分，5 条部分实现。历史结果只作为排查入口。下面按本次实际修改、复现证据和保留范围分开记录。同一编号可能覆盖多条使用路径。时间及规模见[性能记录](platform-performance.md)。

## 业务路径

| 范围 | 已修改或检查 | 仍需单独核对的边界 |
|---|---|---|
| TEN-01～05、07、08 | 成员邀请与角色变更、撤销、项目目录、团队和个人工作区隔离、审计、账号上下文。`test_member_directory`、`test_file_delivery`、`test_scoped_rbac_enterprise_e2e_audit` | 组织角色只有所有者、管理员、成员。没有独立 Guest 角色 |
| TEN-06 | 查阅配置、并发计数与调用关系 | 工作流配额未组装，存储、查询及并发使用量口径需核对 |
| CONV-01～09 | 消息聚合、工具轨迹、SSE、模型授权、文件、密文输入、取消与恢复。`test_event_replay`、`test_phase2_web_agent_artifact`、`test_phase2_human_input` | 追加指令、子代理、产物历史版本、连续输出下的浏览器耗时 |
| CONV-10～14 | 分支附件、快照恢复、流式会话权限。`test_branch_fork`、`test_workspace_files` | 并行收束与老消息无快照时的恢复边界 |
| KNOW-01～07 | 解析、分批入库、版本核验与引用撤权。`test_knowledge_index`、`test_project_knowledge_binding`、`test_agent_knowledge` | 检索冷启动与无文本层扫描文件 |
| MEM-01～06 | 记忆开关、冲突与跨压缩召回有现有回归，取消空解绑造成的错误撤销 | 逐资源撤销传播、归档召回排序和并发修改 |
| CAP-01～08 | Skill 归档、只读快照、模型配置和项目授权、密钥及浏览器会话不可共享 | OAuth、远程协议故障、生产凭证与模型可用性 |
| WF-01～06 | 画布、校验、草稿、版本、循环、人工审核、调度、执行并发。`test_workflow_consistency`、`test_workflow_transitions` | 队列跨进程恢复、历史节点重放、真实模型生成 |
| GRP-01～04 | 群组分页、引用、反应、并发抢占、任务停止、成员及资源可见性。`test_group_consistency`、`test_groups_f4` | 跨群配额竞争及完整多端交互 |
| UI-01～09 | 弹窗队列、媒体预览、群聊输入与事件合并、工作流画布选中和变量检查 | 主工作台、快捷搜索、审批、移动端与字体缩放 |
| OPS-01～06 | 真正的 HTTP 流、Worker 生命周期、隔离的测试栈、迁移上下行、应用角色与查询次数 | 生产部署及第三方长时间中断 |
| CORE-01～06 | 保持内核锁定版本，检查应用与领域层依赖方向。`test_platform_dependencies` | 平台验收不替代内核发行验收 |

## 证据边界

- 只修改符合现有产品契约的路径。历史矩阵中的 Guest、产物对比、Git 工作区复制和扫描文件 OCR 需要各自产品规则，不能据现有测试声称具备。
- 测试环境使用本机隔离服务、受控外部响应及合成数据。外部模型未配置时单列跳过项。没有从本机推断生产环境性能或可用性。
- 发现基线汇总与逐行状态不符，修正汇总数字，保留原有 74 行验收结论。`test_requirement_matrix` 自动检查唯一编号、各项计数与总数。
