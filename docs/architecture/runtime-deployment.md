# 平台运行与部署

## 当前进程

Web 使用 Next.js，通过 /api/v1 转发到 FastAPI。API 写入 Run 并向 Temporal 派发引用。独立 Worker 消费队列，重新验证身份和工作区权限，按分支租约构建 Runner。单机运行时在仓库根目录分别执行以下命令。

```bash
uv run python -m apps.agent_worker.main
uv run uvicorn apps.api.main:app --host 127.0.0.1 --port 28000
```

Worker 和 API 必须使用一致的 DAP_TEMPORAL_TARGET、DAP_AGENT_QUEUE、模型目录、凭证服务、数据库和受控文件路径。两者都需要访问同一 DAP_RUNTIME_DATA_DIR。不同机器上的同名本地目录无法共享工作区。原生模板为 [Agent Worker 单元](../../infrastructure/systemd/native/deep-agent-platform-agent-worker.service)。升级前先排空已有运行，完成迁移后再启动同一版本的两个进程。

0008 固定执行轮次，0009 固定内置 Skill 内容版本，0010 记录消息的文件快照，0011 支持归档和恢复，0012 保存引用边。旧 Run 默认无 Skill 授权。旧消息缺少文件快照时只恢复文本，绝不复制来源分支当前目录。

原生环境按 [systemd 手册](../../infrastructure/systemd/native/README.md) 管理。Compose 和原生基础设施二选一。两个方案均使用相同的 Python 锁文件。项目没有要求启动 CLI 的部署步骤。安装时保留 vendor 目录，使用 `uv sync --locked`。通过独立迁移角色配置 DAP_PG_ADMIN_URL 后执行 `uv run alembic upgrade head`。应用角色保持 NOBYPASSRLS。

0005 新建私有压缩引用表，0006 将普通聊天及运行记录限制给所有者。原来同租户其他成员能看到的未授权记录会变得不可见。迁移不删除原记录。部署前核对已有普通会话的所有者。

0007 添加同一租户和分支最多一个非终态 Run 的唯一索引。升级前用迁移角色检查下列查询。如有结果，先核实执行环境、任务及外部副作用。存在重复项时迁移会失败，不会自动终止任务或删除记录。

```sql
SELECT tenant_id, branch_id, count(*) FROM runtime.runs
WHERE status NOT IN ('COMPLETED', 'FAILED', 'CANCELLED')
GROUP BY tenant_id, branch_id HAVING count(*) > 1;
```

同分支忙碌或审批已经失效时接口返回 409。客户端应重取分支和 Run。表单统一提交到 POST /api/v1/runs/{run_id}/human-input。通用命令接口已删除 submit_human_input。API 意外停止后，未完成的 Run 可能继续占用分支，尚需人工核实。

## 模型

配置 DAP_MODELS 为 JSON 数组。下面的示例指向本地兼容服务，实际部署需提供对应的模型和地址。

```json
[{"id":"local/chat","source":"local","model":"my-model","api":"chat_completions","base_url":"http://127.0.0.1:8000/v1","credential":"local-chat","context_window":8192,"input":["text"]}]
```

由运营方把 api_key 放入 OpenBao KV v2 的 secret 挂载点，逻辑路径为 platform/models/local-chat。配置文件只放引用名。无配置时模型列表为空，提交时会在写入用户消息前拒绝。未指定范围的模型对所有已认证租户开放。组织配置指定 tenant_id，个人和项目配置分别再指定 principal_id 或 project_id。默认顺序依次为项目、个人、组织、平台，同一范围按数组顺序。可用 GET /api/v1/models?project_id=… 查询有权访问的项目。此版本的模型由运营方配置，用户自助配置和逐次模型请求的凭证撤销检查尚未完成。

## 身份与隔离

本机开发模式允许开发令牌。生产必须显式设置 DAP_ENVIRONMENT=production、DAP_OIDC_JWKS_URL、DAP_OIDC_ISSUER、DAP_OIDC_AUDIENCE 和 DAP_OIDC_ALGORITHMS，例如 RS256。此时不注册开发令牌路由。Web 登录仍需对接外部 OIDC，不能把本地开发构建当作生产可用版本。每个分支使用独立状态目录。必须支持 Bubblewrap 和用户命名空间，启动时隔离探针失败会拒绝执行。

## 故障处理

已派发的任务可在原 API 进程退出后执行。执行 Activity 限制为一次尝试。Worker 丢失后，新的 Worker 通过隔离 Activity 按轮次标记 CLEANUP_PENDING，阻止同分支新运行。运维人员需核对租约、进程、Checkpoint 和外部副作用，禁止无条件重放。数据库提交到 Temporal 接收之间仍有故障窗口，尚无自动对账。跨机器 PTY、后台进程和异步子任务的恢复尚未验收。
