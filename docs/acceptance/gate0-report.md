# Phase 0 复核报告 · 2026-12-12

本轮核对已有平台运行时，并按要求回归现有 Web 和 API。历史的 [Gate 2 记录](gate2-report.md)单独保留。产品、知识、工作流与群组的设计文档描述目标能力，未实现的功能不计入本轮验收。

## 版本与复用

- `git -C ../deep_agent_cli fetch origin main` 后，origin/main 为 `1a1822480cdda08eaaef1714a9acabdd546ef7c8`，与 v0.4.1 基线、pyproject.toml 和 uv.lock 一致。未改相邻开发分支，未改内核公共契约，未复制 agent 源码到平台。
- [复用矩阵和 SessionStore 接口](../research/runtime-reuse-audit.md)覆盖 Runner、图、会话、模型、上下文、工具、审批、凭证、MCP 和 SubAgent。平台工厂继续调用 create_agent 和 AgentRunner。使用控制器原有的暂停、继续、审批、拒绝、输入和取消方法。Temporal 验证以整个 Runner 调用为 Activity，限制重试次数。
- [ADR](../adr/architecture-decisions.md)记录平台选择。[开发计划](../development-plan.md)列出后续门槛。相邻旧平台目录为空，无法重新验证旧仓库历史版本。

## 已修复的问题

| 范围 | 改动与原因 |
|---|---|
| 运行边界 | 收紧平台 RuntimeScope 路径标识和 restricted 限制，移除可绕开校验的后端注入。禁用默认 CLI Skills 的物理挂载和路由，启动前真实探测，失败拒绝执行 |
| 资源清理 | Skill 快照按尝试独立生成，校验目录并只读挂载。Runner 关闭失败时保留租约，成功关闭后清理。增加重试和竞争契约测试 |
| 运行结果 | PostgresSaver 用新连接和新实例恢复历史。屏蔽原始异常和未知子任务成功信息。敏感输入测试按 RLS 租户事务核验 |
| 工具链 | 解决 uv 解释器软链接在沙箱中失效的问题。仅只读挂载所需 Python 发行目录和 site-packages。实际生成 DOCX 并用 LibreOffice 预览 |
| Web | 保留 Rare UI、base-nova 与 InteractionHost。修复侧栏挤压输入区、暗色与缩放、长文件名、状态残留、批量审批展开重复、过期确认和文件删除后弹窗不关闭。统一高风险确认接口，上传可取消，切换会话清理草稿附件 |
| 运维 | 新增原生 systemd 单元、续期、解封和健康探针。详见[本机服务手册](../../infrastructure/systemd/native/README.md) |

## 运行验证

环境为 WSL Linux、Python 3.12.16、Node 26.13.1、Next.js 15.5.29、rootless runc 1.4.0 和 Bubblewrap。只统计实际运行结果。未测性能分位数。

| 命令或路径 | 本轮结果 |
|---|---|
| `TEST_POSTGRES_URI='postgresql:///postgres?host=/tmp/dap0/pgdata' bash scripts/verify_phase0.sh` | 29 项单元与契约、2 项 PostgreSQL 和 Temporal 集成通过，另有 OCI_CONTAINER_BWRAP_OK。该临时 PostgreSQL 已停止，复跑需另备可丢弃数据库，或由脚本启动 Docker |
| `.venv/bin/python -m pytest -q tests/integration/test_phase{1,2}*py` | 4 项通过。覆盖多租户、常驻 Temporal 服务、敏感输入、真实 XLSX / DOCX / PDF / PNG 上传、DOCX 交付、PDF 预览和 SSE。运行模型使用可重复的脚本化响应，真实执行工具和存储 |
| `.venv/bin/ruff check packages apps tests infrastructure/scripts` 与 `git diff --check` | 通过 |
| apps/web 中 `npm ci --no-audit --no-fund`、`npm test`、`npm run typecheck`、`NEXT_TELEMETRY_DISABLED=1 npm run build` | 5 个测试文件、21 项通过，类型检查和生产构建成功 |
| `bash infrastructure/scripts/healthcheck-infra.sh` 与 `curl -fsS http://127.0.0.1:23000/api/v1/health` | 五个用户服务均 enabled 和 active。两个 PostgreSQL 角色非超级用户且无 BYPASSRLS。Web 转发返回 200 |
| `systemctl --user restart deep-agent-platform-infra.target` | 重启前写入随机标记，重启后读取并清理 PostgreSQL、Redis、S3、OpenBao 标记。重启后 Temporal 工作流通过。Linger=yes，未重启 WSL 或宿主机 |

### 浏览器复验

使用 Chromium DevTools Protocol，无 Playwright。打开本机生产构建，分别验证 [1280×800](phase0-wide.png)、[390×710](phase0-phone.png)、[320×710 暗色和 125% 根字号](phase0-narrow.png)。检查导航、发送和附件菜单可达，输入框宽度分别为 526、332、248 CSS 像素。上传[长文件名附件](phase0-attach2.png)返回 201。进入文件库，再缩窄视口，打开[删除确认](phase0-delete2.png)，删除测试文件返回 204，弹窗消失，列表刷新为空。

审批联调用临时脚本化模型驱动真实 Runner，浏览器提交后沙箱确实写入 result.txt。重建测试模型导致第二次独立审批请求，第二项已拒绝。最终构建的审批确认生命周期另由组件测试覆盖。临时模型已撤下，本机开发数据库保留了测试对话。浏览器取消上传只能中止客户端传输，不能撤回已提交到服务端的对象。

### CLI 基线

用锁定提交的独立 git archive，安装 requirements.lock 和当前包。在隔离挂载命名空间内提供测试用 OpenSSH，未启用全局 SSH 服务。最初缺少可安装包和 sshd，补齐后有一项 full-access 测试因外层 HOME 只读失败。切换至隔离可写临时 HOME 后该项单测通过，随后重新跑全套。平台租户始终禁止 full-access。
