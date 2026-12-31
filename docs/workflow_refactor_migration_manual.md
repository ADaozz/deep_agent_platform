# Workflow 企业级全栈重构：迁移、回滚与接口契约手册

本文档覆盖 Alembic 迁移 `0041_workflow_deployments_tasks_events_isolation`（基于 `0040_workflow_business_api_and_keys`，不改写历史 `0040`）、存量未锁版 API Key 处置、功能开关、安全回滚顺序与固定版本 Business API 契约。

---

## 1. 迁移预检统计（上线前必跑）

在执行 `alembic upgrade head` 前，先以只读账号统计存量数据分布与受影响对象：

```sql
-- 1) 统计存量工作流 API Key 分布（识别未锁版 Key 与包含 respond_review 权限的 Key）
SELECT
    count(*) AS total_keys,
    count(*) FILTER (WHERE revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())) AS active_keys,
    count(*) FILTER (WHERE pinned_version_id IS NULL AND revoked_at IS NULL) AS active_unpinned_keys,
    count(*) FILTER (WHERE scopes ? 'respond_review' AND revoked_at IS NULL) AS active_review_keys
FROM workflow.api_keys;

-- 2) 列出所有活跃的未锁版 Key 供业务方提前替换/绑定
SELECT api_key_id, tenant_id, workflow_id, name, key_prefix, scopes, created_by, created_at, last_used_at
FROM workflow.api_keys
WHERE pinned_version_id IS NULL AND revoked_at IS NULL
ORDER BY last_used_at DESC NULLS LAST;

-- 3) 统计在途审批实例与定时任务（迁移中不得重复创建待办或触发回写）
SELECT status, trigger_type, count(*)
FROM workflow.runs
GROUP BY status, trigger_type
ORDER BY status, trigger_type;

SELECT status, count(*)
FROM workflow.schedules
GROUP BY status;
```

---

## 2. 渐进式迁移与双写步骤

1. **阶段 A — 扩表（零停机向后兼容）**：
   ```bash
   .venv/bin/alembic upgrade 0041_workflow_deployments_tasks_events_isolation
   ```
   - 新增表：`workflow.applications`、`workflow.deployments`、`workflow.deployment_applications`、`workflow.idempotency_records`、`workflow.dispatch_intents`、`workflow.side_effect_ledger`、`workflow.approval_tasks`、`workflow.event_streams`、`workflow.domain_events`。
   - 扩展列：`workflow.workflows.environment_configs`、`workflow.api_keys.(deployment_id, application_id, environment, key_kind, rotated_from_key_id, allowed_delegated_approvers)`、`workflow.runs.(environment, deployment_id, application_id, api_key_id, business_key, revision, caller_principal_type)`、`workflow.schedules.(environment, deployment_id)`。
   - **保守回填原则**：仅将 `trigger_type = 'test'` 的历史运行回填为 `environment = 'debug'`；其余历史运行一律标记为 `environment = 'legacy'`，不臆测应用归属，不批量暴露给新部署 Key，仅授权管理端可查。
   - **在途审批兼容**：未迁移前进入等待的节点继续保存在 `workflow.node_runs`，审批读取与决策服务同时支持 `workflow.approval_tasks` 与历史 `node_runs` 兼容读取，且不会对既有等待节点重复生成待办或重跑外部回写。

2. **阶段 B — 存量未锁版 API Key 显式绑定与停用方案**：
   - **禁止静默指向最新版**：新鉴权逻辑对 `pinned_version_id IS NULL` 的存量 Key 直接拒绝（`403 AuthorizationError`），防止版本升级或版本删除导致密钥升级为全版本通行证。
   - **外键约束收紧**：`workflow.api_keys.pinned_version_id` 与 `workflow.runs.version_id` 的外键已从 `ON DELETE SET NULL` 收紧为 `ON DELETE RESTRICT`。
   - **显式迁移工具 / 接口**：
     1. 管理员先为目标工作流创建应用 `POST /api/v1/workflows/{workflow_id}/applications` 与部署 `POST /api/v1/workflows/{workflow_id}/deployments`（绑定具体 `version_id` 与 `test|prod` 环境）。
     2. 通过显式绑定接口将存量未锁版 Key 绑定到目标部署与应用：
        ```http
        POST /api/v1/workflows/{workflow_id}/api-keys/{api_key_id}/bind
        Content-Type: application/json
        {"deployment_id": "wfd_...", "application_id": "wfa_..."}
        ```
     3. 或推荐通过密钥轮换 `POST /api/v1/workflows/{workflow_id}/api-keys/{api_key_id}/rotate` 下发新 Key，接入方平滑切换后再吊销旧 Key（`DELETE /api/v1/workflows/{workflow_id}/api-keys/{api_key_id}`）。
   - **权限收紧差异说明**：
     - 新建 API Key 默认作用域收窄为 `["invoke", "read_run"]`（不再默认授予 `respond_review`）。
     - 通过 API Key 调用审批接口（`/tasks/{task_id}/complete` 或旧 `/nodes/{node_id}/respond`）必须同时满足：Key 含 `respond_review` 作用域 + 配置了 `allowed_delegated_approvers` 白名单 + 请求头提供可信 `X-Delegated-Approver-Id` 且该审批人满足节点配置的候选人/角色约束；**严禁使用 `api_key.created_by` 代为审批，严禁请求体自报审批人，严禁空请求体默认通过**。
     - `GET /api/v1/workflows/{workflow_id}/api-keys` 已收紧为工作流写权限（Owner / Project Admin / Org Admin）。

3. **阶段 C — 功能开关与环境变量**：
   - `DAP_WORKFLOW_CURSOR_SECRET`：用于对增量事件游标执行 HMAC-SHA256 签名防篡改（未设置时回退 `DAP_JWT_SECRET`）。轮换前建议平滑维护窗口。
   - `workflow.deployments.status` 支持 `active` / `paused` / `retired`：停用新调用（`paused`/`retired`）、撤销密钥（`revoked_at`）与取消既有运行实例（`POST /workflow-runs/{id}/cancel`）完全解耦。

---

## 3. 安全回滚顺序

> **铁律**：回滚代码或数据库时，**严禁**重新放开 `workflow.api_keys` 在 `app.api_key_lookup = 'on'` 下的跨租户写权限，亦**严禁**放开跨环境访问或生产连接器回退。

1. 将所有新部署状态切换为 `paused`，等待在途异步队列排空（`SELECT count(*) FROM workflow.dispatch_intents WHERE status = 'pending'` 为 0）。
2. 先回滚 API 与 Agent Worker 应用镜像至上一兼容版本（如仍保留 `0041` 表结构，旧版本仅读写既有列，可实现零数据丢失应用回滚）。
3. 仅在确需回退数据库结构时执行：
   ```bash
   .venv/bin/alembic downgrade 0040_workflow_business_api_and_keys
   ```
   - `0041` 的 `downgrade()` 会**保留**收紧后的 `workflow.api_keys` 读写分离 RLS 策略（`SELECT` 与 `INSERT/UPDATE/DELETE` 分离），确保回滚不会重新暴露跨租户写入面。
   - 同时保留 `db.py` 事务开头的会话变量重置（`app.api_key_lookup` / `app.system_scheduler` / `app.invite_lookup` 显式置 `off`），防止连接池复用串味。

---

## 4. 固定版本 Business API 契约总览

基路径：`B = /api/v1/workflows/{workflow_id}/versions/{version_ref}`（例如 `v2-a1b2c3d4e5f6`）。

| 接口 | 所需 Scope | 说明与关键语义 |
|---|---|---|
| `GET B/schema` | `read_run` | 返回入参/出参契约、文件规则、权限说明、状态枚举、错误码、幂等约定与游标轮询契约 |
| `POST B/invoke?mode=async` | `invoke` | **OA 推荐入口**。请求头支持 `Idempotency-Key`（同键同指纹返回原 run，异参 `409`）与 `X-Business-Key`（独立业务号，不污染 DSL 字段）。受理提交后立即返回 `202` + `Location` + `Retry-After`，**绝不在 HTTP 请求线程内联执行业务节点**；保留 `?mode=sync` 兼容旧调用 |
| `GET B/runs/{run_id}?view=summary\|full` | `read_run` | 强制 7 元组归属校验（`tenant + workflow + non-null version + deployment + application + environment + run`）。保留原 envelope，新增 `revision`、`business_key`、`environment`、`current_steps[]`、`next_poll_after`、`business_outcome` |
| `GET B/runs/{run_id}/approvals` | `read_run` | 返回有权读取的逐级审批轨迹（`task_id`、`activation_seq`、`decision`、`decided_by_label`、脱敏摘要、时间） |
| `GET B/runs/{run_id}/files/{file_id}` | `read_run` | 经 7 元组 + 实例关联校验后的安全文件下载 |
| `GET B/tasks?status=pending` | `read_run` | 查询当前应用/部署授权范围内的审批待办 |
| `POST B/tasks/{task_id}/complete` | `respond_review` | 显式决策（`action` / `approved` 必填，拒绝空体），支持 `expected_revision`、`Idempotency-Key`、`X-Delegated-Approver-Id`；竞争/过期/冲突返回 `409` |
| `POST B/runs/{run_id}/nodes/{node_id}/respond` | `respond_review` | 旧审批入口兼容；走同一鉴权与幂等服务；禁止空请求默认通过；节点进入循环重入（`attempt > 1`）时强制要求提供 `task_id` |
| `GET B/events?cursor=...&limit=100` | `read_events` | 应用/部署级增量事件流（基于行锁连续序列，绝不跳过晚提交事务）。游标 HMAC 防篡改，绑定范围不绑定 Key（支持无感轮换）；过期游标返回 `410 Gone` + 对账恢复指引 |
| `GET B/reconcile?limit=100&offset=0` | `read_events` | 单事务一致性高水位快照（含活跃单、终态单及审批历史）与 `resume_cursor`，用于 `410` 过期后重建状态 |

可运行 OA 调用与事件消费端参考代码见：[oa_workflow_client.py](examples/oa_workflow_client.py)。
