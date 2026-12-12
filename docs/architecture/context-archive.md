# 压缩归档与恢复

锁定版 CLI 的 ContextManager 负责预算与压缩。平台在实例级包装 archive.offload_history 和 aoffload_history。当前 sink 记录作用域、位置和链，进程内父链与 session_id 占位引用不能提供持久的 checkpoint 对应关系。当前 summary 为消息片段，只允许在受控测试使用。生产接入前须完成脱敏与下述提交协议。

1. 用授权后的源节点 ID、租户、主体、分支、原始文件版本和压缩代次确定幂等键。无持久 ID 时保留原始消息并暂停归档提交。
2. 以 prepared 状态记录源引用、上次已提交父链、可见范围、约束、决策和成果，验证对象摘要可读后才准许 checkpoint 推进。
3. 同一提交边界内写 checkpoint 引用与 outbox，异库时先写可恢复意图，再按 checkpoint 元数据对账。索引器可重放但不得重复生成记录。
4. 回收器只清理已确认无引用的对象。禁止只留下压缩摘要。删除或撤权时先拒绝检索，再沿来源传播到派生记录。

故障注入点为对象写入、checkpoint 前后、索引重试和 Worker 重启。验收要求原始证据在保留期内可追溯且跨轮召回达到[基准](../acceptance/memory-recall-benchmark.md)。
