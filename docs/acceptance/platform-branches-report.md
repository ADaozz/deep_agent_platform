# 平台增量验收 · 2026-12-12

## 范围与判定

以平台工作树现有的 Core 适配、RLS、独立 Agent Worker 和 0005 至 0008 迁移为起点。使用独立临时 PostgreSQL 17.12、pgvector、Redis、SeaweedFS S3、OpenBao、Temporal 和工作目录。用户数据库未执行迁移，原生服务未替换。

**R3 部分通过。** 复用 AgentRunService、Temporal 派发与现有租约。提交后关闭 API 再启动 Worker 可以执行。另在 Worker 已处于 RUNNING 时强杀 API 进程，替代 API 取得 WAITING_INPUT，SSE 中只出现一次输入请求，随后可取消。强杀 Worker 后新 Worker 将原任务隔离为 CLEANUP_PENDING，竞争运行收到 409。缺少数据库与 Temporal 间派发对账、全写入路径 fencing 和进程亲和性验收。

**Gate 3 部分通过。** 复用 Conversation、Branch、MessageNode、PostgresSaver、文件库与成果。没有新建会话系统。三分支的模型调用在同一 Worker 内用屏障证明同时在执行。使用 RLS 仓库写入 210 条历史消息，再从第 10、204 条派生，晚分支经真实 Worker 验证首条及截止消息，排除之后消息。并非运行 105 轮大模型。覆盖分支再派生、Thread 隔离、同名附件版本、成果副本、主干保护、归档、恢复、来源与目标推进冲突、跨会话拒绝、引用幂等及后续执行。引用只建立可回看的证据边。未实现其他三种收束策略、Git 工作树、完整目录快照和历史文件回填。

**Skill 边界。** 产品源码未发现内置包专属展示分派。保留原有 Office 包。新增静态守卫和 SHA256 清单复核，修改资源后拒绝装载，跨进程替换包后运行安全失败。没有用户上传审核、在线注册表或旧版本仓库。测试使用脚本模型通过 Core 执行 Python，验证三种 Office 文件的内容、下载、PDF 页和分支恢复。该测试不证明模型自主遵循了每个 Office Skill 的全部作者规范。

## 变更与证据

0009 至 0012 分别持久化 Run 授权版本、消息文件引用、分支归档状态和引用节点。旧消息无版本信息时只恢复文字。预览不复制源目录。新增前端依赖为 @xyflow/react 和 elkjs，图谱在 ModalHost 内按需加载。后端继续使用已有平台锁定的 Core 和工具链。

Chromium 158 连接 Next.js 生产构建、FastAPI、独立 Agent Worker 和临时 OpenBao 模型凭证。通过本机流式服务以 ONNX Runtime 运行 SmolLM2-135M-Instruct，主干问法国首都得到 Paris，派生后问意大利首都得到 Rome，切回主干无后续问题。实际执行命名、归档、恢复、比较、引用并打开来源。图谱 7 个节点、7 条边，点击分支节点后切换到对应历史。实测桌面 1360×850、窄屏 390×844。未覆盖全部浏览器、字体缩放与超大图性能。

[分支树](branch-tree.png) · [桌面图谱](branch-graph-light.png) · [窄屏深色图谱](branch-graph-mobile-dark.png) · [比较](branch-comparison.png) · [来源](branch-reference.png)

## 验证命令

| 命令 | 结果 |
|---|---|
| uv run alembic upgrade head | 临时库逐步迁移到 0012 |
| uv run ruff check packages apps tests | 通过 |
| uv run pytest -q tests/unit tests/contract | 48 通过 |
| uv run pytest -q tests/integration | 12 通过，含三分支同步屏障、长历史、文件快照、引用冲突与进程故障 |
| bash scripts/verify_phase0.sh | 使用独立 phase0db，48 项单元及契约、2 项基础设施测试通过，verify_oci_bwrap.sh 输出 OCI_CONTAINER_BWRAP_OK |
| npm test、npm run typecheck、npm run build | apps/web 下 23 项通过，类型检查与生产构建成功 |
| git diff --check | 通过 |
