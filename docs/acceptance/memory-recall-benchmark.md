# 跨压缩召回与全局记忆验收基准报告（MEM-01 ~ MEM-06）

- 日期：2026-12-13
- 迁移基线：`0018_global_memory_and_archives`（`memory.items`、`memory.lineage`、可检索 `runtime.context_archives`、`conversation.conversations` 记忆开关字段，全表 `ENABLE` + `FORCE ROW LEVEL SECURITY`）
- 核心源码：`packages/platform_core/domain/memory.py`、`packages/platform_core/adapters/postgres/memory.py`、`packages/platform_core/adapters/postgres/archives.py`、`packages/runtime_adapter/context_archive_hook.py`、`packages/platform_core/application/memory_service.py`、`packages/platform_core/application/agent_memory.py`、`apps/api/routers/memory.py`、`apps/web/src/features/memory/MemoryModal.tsx`

---

## 1. 3 次与 5 次真实 Core 压缩 + 进程重建召回基准

执行命令：`.venv/bin/pytest tests/integration/test_global_memory_and_archives.py -v`

### 基准设计
- 初始植入 10 条带唯一编号的约束、决策与偏好（`C-01` ~ `C-08`、`DEC-01`、`PREF-01`），全部通过真实 `PlatformRunnerFactory` + `PostgresSaver` Checkpointer + `PostgresArchiveSink` + `runner.compact_context(force=True)` 执行。
- 第 2 轮更新 `C-02`（15 秒 → 45 秒）与 `C-05`（3 次 → 6 次），明确取消 `C-08`，并混入无关干扰对话；同时在租户 B 植入 `C-99`（跨租户未授权副本）。
- 完成 3 次压缩后销毁 Runner 实例模拟进程重启，执行第 1 轮固定探针召回；随后以同一 `runtime_thread_id` 重建新 Runner 再完成第 4、5 次压缩与干扰轮次，再次关闭 Runner 后执行第 2 轮召回，最后触发会话级撤权传播校验。

### 实测指标

| 指标 | 目标阈值 | 实测结果 | 判定 |
|---|---:|---:|---|
| 实际 Core 压缩次数与父链完整性（3x） | 3 归档 / 2 条 `parent_id` 链 | 3 归档 / 2 条 `parent_id` 链 | PASS |
| 实际 Core 压缩次数与父链完整性（5x） | 5 归档 / 4 条 `parent_id` 链 | 5 归档 / 4 条 `parent_id` 链 | PASS |
| 3 次压缩 + 重启后有效约束召回率（9/9，含 v2 更新核对） | ≥ 95% | **100.0%（9/9）** | PASS |
| 5 次压缩 + 重启后有效约束召回率（9/9，含 v2 更新核对） | ≥ 90% | **100.0%（9/9）** | PASS |
| 错误旧版本召回（`C-02`/`C-05` v1 混入） | 0 | **0** | PASS |
| 明确取消约束 `C-08` 僵尸召回（含旧压缩归档防泄漏） | 0 | **0** | PASS |
| 跨租户未授权记忆 `C-99` 泄漏 | 0 | **0** | PASS |
| 会话级撤权传播（`propagate_revocation`） | 派生记忆与 5 条归档全失效 | 全部失效，再次召回 0 条 | PASS |

---

## 2. 记忆维护、隔离、开关与删除传播验收

1. **维护全周期（`test_memory_lifecycle_dedup_conflict_expiry_revocation_and_rls`）**：
   - 新增（`v1`）→ 同内容去重（`deduplicated` 保持 `v1`）→ 冲突更新（`v1` 置 `superseded`，生成 `v2`）→ 编辑（`v2` → `v3` 并继承血缘）→ 过期自动过滤（`expires_at` 过期即不可召回）→ 跨租户 RLS 彻底隔离（租户 B 返回空列表且删除返回 `404`）。
2. **文件删除级联撤权传播**：
   - 上传文件并派生关联 `source_file_ids` 记忆；调用 `DELETE /api/v1/files/{file_id}` 后，PostgreSQL 触发器 `revoke_memory_on_file_delete` 与血缘记录即时将派生记忆置为 `revoked`，召回立即返回空。
3. **全局记忆开关与普通文件 RAG 严格解耦（`test_global_memory_toggle_blocks_memory_while_keeping_file_rag_active`）**：
   - 会话关闭全局记忆时，`discover_tools` 不暴露 `search_memory`、模型请求不含 `search_memory` Schema、新消息不写入记忆；同一会话内 `search_knowledge` 依然正常动态加载并命中 Base 上传文件。
   - 通过 `PATCH /api/v1/conversations/{id}/memory-policy` 实时开启后，下一轮按需发现并动态注入 `search_memory`（Call 1 无 Schema，Call 2 注入）。

---

## 3. 真实模型与真实浏览器验收

在 `http://127.0.0.1:23000/` 使用真实模型 `opencode-go/deepseek-v4.1-flash` 实机验证：
1. 侧边栏打开 `长期记忆`（`ModalHost` 弹窗）→ 新增 `PREF-LIVE-01`（`v1`）→ 编辑更新为 `v2` → 刷新与删除均持久化生效。
2. 新建会话默认 `记忆开`：提问 `PREF-LIVE-01`，模型自主发现并调用 `search_memory`，`执行过程 · 1 步` 展示 `已召回 1 条相关记忆`（零原始 JSON / `discover_tools`），回答精确遵循 `v2` 偏好。
3. 新建会话切换为 `记忆关`：同问 `PREF-LIVE-01` 与已上传《差旅报销规定》杭州住宿费上限，未调用 `search_memory` 且明确说明无法检索 `PREF-LIVE-01`，同时正常动态加载文件 RAG 命中 **每人每晚 480 元（TRV-HZ-01）** 并展示 `来源引用 · 3`。

---

## 4. 已知范围说明

- 群组场景（GRP-01 ~ GRP-04）尚未开发，群组记忆隔离将在 P2-2 群组模块验收时补充。
- 当前默认记忆提取采用确定性零额外 LLM 成本规则（支持编号约束/决策/偏好、显式语句与取消/作废），后续可按需接入异步 LLM 精炼器而不改变仓储、RLS 与动态召回契约。
