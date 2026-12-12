# 本机服务运维

适用范围为已配置的单用户 Linux / WSL 开发机。此目录保存已安装的 unit 模板。二进制、初始数据库、服务配置、密码与数据卷均在仓库外。模板无法独立初始化一台空机器。勿与同名 Docker units 混用。

| 单元后缀 | 本机端口 | 存储或角色 |
|---|---|---|
| postgres | 25432 | PostgreSQL 17.12，pgvector 1.0.0。业务库 deep_agent_platform 用 dap_app，dap_checkpoints 用 dap_checkpoint |
| redis | 26379 | Redis 7.4.12，鉴权与 AOF |
| s3 | 29000 | SeaweedFS 4.57，桶 dap-objects |
| openbao | 28200 | OpenBao 2.7.3，Raft、KV v2 和 transit |
| temporal | 27233，UI 28233 | CLI 1.10.2，Server 1.32.3，开发模式，SQLite 文件 |

在仓库根目录执行检查。用户管理器随本机 systemd 启动，WSL 发行版仍需启动。linger 不会主动启动 Windows 上的 WSL。

```bash
loginctl show-user "$USER" -p Linger
systemctl --user is-enabled deep-agent-platform-infra.target deep-agent-platform-renew.timer
systemctl --user list-dependencies deep-agent-platform-infra.target
systemctl --user list-timers deep-agent-platform-renew.timer
bash infrastructure/scripts/healthcheck-infra.sh
```

数据根目录为 `~/.local/share/deep-agent-platform`，包含 data、config、bin、usr 等目录。单元在 `~/.config/systemd/user`。升级模板后先核对安装路径和端口，再按以下步骤更新。重启会中断已有连接，需安排空闲窗口。

```bash
install -m 600 infrastructure/systemd/native/deep-agent-platform-* ~/.config/systemd/user/
install -m 600 infrastructure/scripts/unseal-local.py ~/.local/share/deep-agent-platform/bin/
systemctl --user daemon-reload
systemctl --user enable --now deep-agent-platform-infra.target deep-agent-platform-renew.timer
systemctl --user restart deep-agent-platform-infra.target
bash infrastructure/scripts/healthcheck-infra.sh
```

应用服务按需手动启动。已配置的本机可在独立终端分别运行以下命令。

```bash
.venv/bin/uvicorn apps.api.main:app --host 127.0.0.1 --port 28000
(cd apps/web && NEXT_TELEMETRY_DISABLED=1 npm run build && npm run start)
curl -fsS http://127.0.0.1:23000/api/v1/health
```

迁移使用本机 Unix socket 和管理身份。服务进程仅使用非超级用户账号。数据库升级前先备份。

```bash
DAP_PG_ADMIN_URL="postgresql+psycopg:///deep_agent_platform?host=$HOME/.local/share/deep-agent-platform/data/postgres&port=25432" .venv/bin/alembic upgrade head
```

## 安全和恢复

- `.env` 与 config 下的本机密钥文件权限为 0600，服务根目录为 0700。不要把内容放入日志、工单或 Git。
- `unseal-local.py` 在本机自动解封。初始密钥与根令牌在同机 config/openbao-init.json。应用使用单独令牌。renew.timer 每天续期，长期停机导致令牌过期需重新颁发并同步应用和 config/renew.env。禁止删除初始化文件来修复解封失败。
- 所有服务仅供本机开发。回环地址上的明文 HTTP、单机密钥、对象存储管理端口与开发令牌签发都要求信任本机用户。部署前配置独立密钥托管、TLS、正式身份提供方与隔离的 Worker。
- 验收只覆盖服务组重启。主机断电、灾备恢复和生产高可用另行验收。
