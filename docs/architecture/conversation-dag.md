# 消息图与收束设计 · Phase 3

服务端从已授权的 conversation 和 branch 查询不可变节点。主父边决定阅读顺序，fork 固定起点，merge source 记录其余来源。所有边只允许从新节点引用同会话已提交节点，附件引用指向独立版本表。追加事务使用 tenant、branch、预期 head 和版本号条件更新，零行更新返回冲突，节点写入同步回滚。

从历史节点派生时新建线程与租约。先检查节点可见性和无挂起副作用的安全快照，否则仅从已授权消息构造上下文。禁止重放工具。按需生成 Git worktree 或 CoW 清单，记录每个文件的基准摘要，不继承活动进程、授权或后续消息。

prepare 固定来源 head、目标版本、策略、证据和文件差异。Reference 只保留引用，Synthesis 产生带引文的候选结论，Adopt 选择版本，Apply 生成文件补丁。冲突保留各方版本。commit 需确认、幂等键、重新授权和 head 比较。先暂存不可变对象，再事务提交 merge node、引用及最终清单，未引用对象异步回收。已发送邮件等外部操作单独列示，不能用回退 head 撤销。

验收包括源分支推进、目标并发写入、权限收回、循环尝试、相同请求重放和导入失败。当前线性消息路径不代表已支持 DAG 合并。

### 引用式收束

Prepare 是只读操作，服务端返回目标头、来源头、末条内容和文件版本差异。提交时把版本标识视为不可信输入，重新验证归属，按分支 ID 排序加锁，检查头及活跃运行。将引用写为 system 节点，主父边保留目标阅读顺序，source_heads 保存来源分支与节点的对应关系。目标、父节点及排序后来源共同决定幂等 ID。引用不追加外部指令，不修改文件，不恢复其他分支的 Checkpoint。比较只显示已提交版本，无法由引用推断外部操作可撤销。

### 当前实现边界

历史查询从 head_node_id 递归沿主父边读取，允许跨分支读取同一会话中的祖先。追加消息在同一事务校验旧头。分支创建时复制该节点 file_snapshot 引用的可授权文件，核对 SHA256 后写入新目录。历史无快照的节点只恢复文本。第一次运行在空线程上调用 LangGraph update_state，只传用户和助手已提交的文字，跳过引用节点及工具记录。已有检查点时由 Core 接管恢复。

| API | 作用 |
|---|---|
| POST /api/v1/branches/{id}/forks | 从当前路径可见的用户或助手节点派生，接受 node_id 和可选 name |
| PATCH /api/v1/branches/{id} | 修改 name 或 archived，主干受保护，归档和启动运行竞争同一分支锁 |
| GET /api/v1/conversations/{id}/graph | 按授权返回节点、主父边、引用边和至多 96 字符的文字预览 |
| POST /api/v1/branches/{id}/references/prepare | 选择同一会话的来源 branches，返回目标和来源版本、末条消息及文件差异 |
| POST /api/v1/branches/{id}/references/commit | 提交预览 revision，重复提交返回同一个节点，头变化或存在活跃运行时返回 409 |

当前文件差异按同路径不同文件 ID 判定。内容相同的重新上传可能被标记为不同版本。缺少工作区完整文件历史、Git worktree、Synthesis、Adopt 和 Apply。
