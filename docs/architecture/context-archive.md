# 压缩归档与恢复

Core 的同步和异步压缩均由 LangGraph 保存摘要事件。平台以已提交的根线程 Checkpoint 为事实来源。写临时历史文件不会触发归档。同步入口为 ScopedAgentRunner.sync_archives，正常回合及手动压缩结束后调用。读取当前 Checkpoint 后沿 parent_config 回溯，按摘要通道版本找到首次保存该事件的 Checkpoint，使用 graph.get_state 还原消息增量。记录的摘要取自 summary_message，原始引用是 Core 消息 ID，尚未建立完整的 Web MessageNode 映射。

PostgreSQL 的 runtime.context_archives 按租户、主体、分支和 Checkpoint 建立私有索引。父记录先提交，重复写入由唯一键去重。摘要、原文及工具证据留在原始 Checkpoint 中，索引不另存明文或 Worker 本地文件路径。归档可见性依赖会话所有者及分支关联。删除 Checkpoint 前必须先处理其归档引用。

索引写入晚于 Checkpoint 提交。缺失父快照或证据时同步失败，可重新调用 sync_archives 补写，禁止为补索引重放模型或工具。当前没有独立后台补偿作业。跨会话召回、撤权传播、文件版本、长期记忆提炼与评测仍待 Phase 4。
