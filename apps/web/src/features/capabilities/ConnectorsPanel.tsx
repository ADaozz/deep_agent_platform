"use client";

import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, ChevronDown, Link2, Loader2, Play, Plug, Plus, Trash2, Unplug, XCircle } from "lucide-react";
import React, { useState } from "react";

import { SelectMenu } from "@/components/ui/select-menu";
import {
  type AuthSession,
  type ConnectorBundleItem,
  type ConnectorDefinitionItem,
  type ConnectorInstallationItem,
  connectorsApi,
} from "@/lib/api";

function autoSlug(displayName: string): string {
  const cleaned = displayName
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "_")
    .replace(/__+/g, "_")
    .replace(/^[^a-z]+/, "")
    .slice(0, 24);
  if (cleaned && /^[a-z][a-z0-9_-]{0,31}$/.test(cleaned)) return cleaned;
  return `svc_${Date.now().toString(36).slice(-6)}`;
}

import type { PanelScopeContext } from "@/features/capabilities/SkillsPanel";

export function ConnectorsPanel({
  session,
  scopeContext,
}: {
  session: AuthSession | null;
  scopeContext?: PanelScopeContext;
}) {
  const [creating, setCreating] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [scope, setScope] = useState<"personal" | "project" | "organization">(
    scopeContext?.scopeType ?? "personal",
  );
  const [slug, setSlug] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [description, setDescription] = useState("");
  const [transport, setTransport] = useState<ConnectorDefinitionItem["transport"]>("streamable_http");
  const [endpointUrl, setEndpointUrl] = useState("");
  const [stdioCommand, setStdioCommand] = useState("");
  const [authType, setAuthType] = useState<ConnectorDefinitionItem["auth_type"]>("bearer");
  const [initialToken, setInitialToken] = useState("");
  const [smtpUsername, setSmtpUsername] = useState("");
  const [connectingId, setConnectingId] = useState<string | null>(null);
  const [connectToken, setConnectToken] = useState("");
  const [accountLabel, setAccountLabel] = useState("");
  const [testingId, setTestingId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);

  const effectiveScope: "personal" | "project" | "organization" = scopeContext?.scopeType ?? scope;
  const effectiveProjectId = scopeContext?.scopeType === "project" ? (scopeContext.projectId ?? null) : null;
  const canManage = scopeContext?.canManage ?? true;

  const { data: rawBundles = [], isLoading, refetch } = useQuery({
    queryKey: ["connectors", session?.tenantId],
    queryFn: () => connectorsApi(session!).listInstallations(),
    enabled: !!session,
  });

  const bundles = scopeContext
    ? rawBundles.filter((b) => {
        if (scopeContext.scopeType === "project") {
          return b.installation.scope === "project" && b.installation.project_id === effectiveProjectId;
        }
        return b.installation.scope === scopeContext.scopeType;
      })
    : rawBundles;

  if (!session) return <div className="py-6 text-center text-xs text-muted-foreground">请先登录</div>;

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setFeedback(null);
    try {
      const effectiveAuthType: ConnectorDefinitionItem["auth_type"] =
        transport === "smtp" ? "api_key" : authType;
      const def = await connectorsApi(session).createDefinition({
        scope: effectiveScope,
        project_id: effectiveProjectId,
        slug: slug.trim() || autoSlug(displayName.trim()),
        display_name: displayName.trim(),
        description: description.trim(),
        transport,
        endpoint_url: transport === "streamable_http" || transport === "smtp" ? endpointUrl.trim() : null,
        stdio_command: transport === "stdio" ? stdioCommand.trim() : null,
        auth_type: effectiveAuthType,
      });
      const effectiveMode: ConnectorInstallationItem["auth_mode"] =
        effectiveAuthType === "none"
          ? "none"
          : effectiveScope === "organization" || effectiveScope === "project"
            ? "member_personal"
            : "personal_secret";
      const inst = await connectorsApi(session).createInstallation({
        definition_id: def.definition_id,
        scope: effectiveScope,
        project_id: effectiveProjectId,
        auth_mode: effectiveMode,
      });
      if (initialToken.trim() && effectiveAuthType !== "none") {
        if (transport === "smtp") {
          await connectorsApi(session).connectPersonal(inst.installation_id, {
            secret_payload: {
              username: smtpUsername.trim(),
              password: initialToken.trim(),
            },
            account_label: smtpUsername.trim() || "个人邮箱",
          });
        } else {
          const keyField = effectiveAuthType === "api_key" ? "api_key" : "token";
          await connectorsApi(session).connectPersonal(inst.installation_id, {
            secret_payload: { [keyField]: initialToken.trim() },
            account_label: "个人账户",
          });
        }
      }
      // Auto-test HTTP / SMTP connectors right after save so tools are discovered immediately.
      let testSummary = "已连接服务，任务需要时会自动按需调用";
      if (
        (transport === "streamable_http" && (effectiveAuthType === "none" || initialToken.trim())) ||
        (transport === "smtp" && smtpUsername.trim() && initialToken.trim())
      ) {
        try {
          const t = await connectorsApi(session).testInstallation(inst.installation_id);
          if (t.ok) {
            testSummary = `已连接服务，发现 ${t.tool_count ?? t.tools.length} 项可用能力`;
          } else if (t.error) {
            testSummary = `已保存服务（测试未通过：${t.error}）`;
          }
        } catch {
          testSummary = "已保存服务（暂未连通，稍后可点击测试）";
        }
      }
      setCreating(false);
      setShowAdvanced(false);
      setSlug("");
      setDisplayName("");
      setDescription("");
      setEndpointUrl("");
      setStdioCommand("");
      setInitialToken("");
      setSmtpUsername("");
      await refetch();
      setFeedback(testSummary);
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "添加失败");
    } finally {
      setBusy(false);
    }
  };

  const handleConnect = async (bundle: ConnectorBundleItem) => {
    if (!connectToken.trim()) return;
    setBusy(true);
    setFeedback(null);
    try {
      const payload: Record<string, string> =
        bundle.definition.transport === "smtp"
          ? { username: accountLabel.trim(), password: connectToken.trim() }
          : { [bundle.definition.auth_type === "api_key" ? "api_key" : "token"]: connectToken.trim() };
      await connectorsApi(session).connectPersonal(bundle.installation.installation_id, {
        secret_payload: payload,
        account_label: accountLabel.trim() || "个人账户",
      });
      setConnectingId(null);
      setConnectToken("");
      setAccountLabel("");
      await refetch();
      setFeedback("账户已连接");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "连接失败");
    } finally {
      setBusy(false);
    }
  };

  const handleTest = async (installationId: string) => {
    setTestingId(installationId);
    setFeedback(null);
    try {
      const res = await connectorsApi(session).testInstallation(installationId);
      await refetch();
      setFeedback(
        res.ok ? `连接正常，可用 ${res.tool_count ?? res.tools.length} 项能力` : `连接异常：${res.error || "请检查配置"}`,
      );
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "测试失败");
    } finally {
      setTestingId(null);
    }
  };

  const handleDisconnect = async (connectionId: string) => {
    setFeedback(null);
    try {
      await connectorsApi(session).revokeConnection(connectionId);
      await refetch();
      setFeedback("已断开个人连接");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "断开失败");
    }
  };

  const handleRevokeInstall = async (installationId: string) => {
    setFeedback(null);
    try {
      await connectorsApi(session).revokeInstallation(installationId);
      await refetch();
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "移除失败");
    }
  };

  return (
    <div className="space-y-3" data-testid="connectors-panel">
      {canManage && (
        <div className="flex items-center justify-end">
          <button
            type="button"
            onClick={() => setCreating((v) => !v)}
            className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-foreground px-2.5 py-1.5 text-xs font-medium text-background"
          >
            <Plus className="size-3.5" />
            {creating ? "取消" : "添加服务"}
          </button>
        </div>
      )}

      {feedback && (
        <div className="rounded-lg border border-border bg-muted/60 px-3 py-1.5 text-xs text-foreground">
          {feedback}
        </div>
      )}

      {canManage && creating && (
        <form onSubmit={handleCreate} className="space-y-2.5 rounded-xl border border-border bg-muted/20 p-3">
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <input
              required
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="服务名称（如 GitHub、工单系统）"
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
            {transport === "streamable_http" ? (
              <input
                required
                value={endpointUrl}
                onChange={(e) => setEndpointUrl(e.target.value)}
                placeholder="服务地址（https://...）"
                className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
              />
            ) : transport === "smtp" ? (
              <input
                required
                value={endpointUrl}
                onChange={(e) => setEndpointUrl(e.target.value)}
                placeholder="SMTP 服务器（如 smtps://smtp.163.com:465）"
                className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
              />
            ) : (
              <input
                required
                value={stdioCommand}
                onChange={(e) => setStdioCommand(e.target.value)}
                placeholder="可执行命令（仅隔离 Worker 沙箱运行）"
                className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
              />
            )}
          </div>
          <input
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="用途说明（可选，帮助助手识别何时调用，如：发送审批提醒邮件）"
            className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
          />

          {transport === "smtp" ? (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <input
                required
                type="email"
                value={smtpUsername}
                onChange={(e) => setSmtpUsername(e.target.value)}
                placeholder="发件邮箱账号（如 name@163.com）"
                className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
              />
              <input
                required
                type="password"
                value={initialToken}
                onChange={(e) => setInitialToken(e.target.value)}
                placeholder="SMTP 授权码（加密存入保险库）"
                className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
              />
            </div>
          ) : (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <SelectMenu
                ariaLabel="认证方式"
                value={authType}
                onChange={(v) => setAuthType(v as ConnectorDefinitionItem["auth_type"])}
                options={[
                  { value: "bearer", label: "访问令牌（Token）" },
                  { value: "api_key", label: "API Key" },
                  { value: "none", label: "无需认证" },
                  { value: "oauth", label: "OAuth 授权" },
                ]}
              />
              {authType !== "none" && authType !== "oauth" && (
                <input
                  type="password"
                  value={initialToken}
                  onChange={(e) => setInitialToken(e.target.value)}
                  placeholder="密钥 / Token（加密存储）"
                  className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
                />
              )}
            </div>
          )}

          <button
            type="button"
            onClick={() => setShowAdvanced((v) => !v)}
            className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
          >
            <ChevronDown className={`size-3 transition-transform ${showAdvanced ? "rotate-180" : ""}`} />
            高级连接设置
          </button>

          {showAdvanced && (
            <div className={`grid grid-cols-1 gap-2 ${scopeContext ? "sm:grid-cols-2" : "sm:grid-cols-3"}`}>
              {!scopeContext && (
                <SelectMenu
                  ariaLabel="作用域"
                  value={scope}
                  onChange={(v) => setScope(v as "personal" | "organization")}
                  options={[
                    { value: "personal", label: "仅本人" },
                    { value: "organization", label: "组织安装" },
                  ]}
                />
              )}
              <SelectMenu
                ariaLabel="连接协议"
                value={transport}
                onChange={(v) => setTransport(v as ConnectorDefinitionItem["transport"])}
                options={[
                  { value: "streamable_http", label: "远程 HTTP MCP" },
                  { value: "smtp", label: "邮箱 SMTP（163 / QQ / 企业邮）" },
                  { value: "stdio", label: "受控本地 Stdio" },
                ]}
              />
              <input
                value={slug}
                onChange={(e) => setSlug(e.target.value)}
                placeholder="自定义标识（留空自动生成）"
                className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
              />
            </div>
          )}

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={busy}
              className="inline-flex items-center gap-1 rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-50"
            >
              {busy && <Loader2 className="size-3.5 animate-spin" />}
              保存并连接
            </button>
          </div>
        </form>
      )}

      {isLoading ? (
        <div className="py-6 text-center text-xs text-muted-foreground">加载中...</div>
      ) : bundles.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border py-6 text-center text-xs text-muted-foreground">
          暂未连接外部服务
        </div>
      ) : (
        <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
          {bundles.map((b) => {
            const { installation: inst, definition: defn, my_connection: conn } = b;
            const connected = conn && conn.status === "active" && !conn.revoked_at;
            return (
              <div key={inst.installation_id} className="space-y-2 rounded-xl border border-border/80 px-3 py-2.5">
                <div className="flex items-center justify-between gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Plug className="size-3.5 shrink-0 text-muted-foreground" />
                      <span className="truncate text-sm font-medium">{defn.display_name}</span>
                      <span className="rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                        {inst.scope === "organization" ? "组织" : inst.scope === "project" ? "项目" : "个人"}
                      </span>
                      {connected && (
                        <span className="rounded-md bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-600 dark:text-emerald-400">
                          已连接{conn.account_label ? ` · ${conn.account_label}` : ""}
                        </span>
                      )}
                      {conn && (conn.status === "expired" || conn.status === "error") && (
                        <span className="rounded-md bg-amber-500/15 px-1.5 py-0.5 text-[10px] text-amber-700 dark:text-amber-300">
                          需重新授权
                        </span>
                      )}
                      {inst.last_test_status === "ok" && <CheckCircle2 className="size-3.5 text-emerald-500" />}
                      {inst.last_test_status === "error" && <XCircle className="size-3.5 text-destructive" />}
                    </div>
                    <div className="mt-0.5 truncate text-[11px] text-muted-foreground">
                      {defn.description || "外部扩展服务"}
                      {inst.cached_tools.length > 0 && ` · ${inst.cached_tools.length} 项能力`}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    {defn.auth_type === "oauth" && !connected && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={async () => {
                          try {
                            const redirectUri = `${window.location.origin}/oauth/callback`;
                            const started = await connectorsApi(session).startOAuth(inst.installation_id, redirectUri);
                            window.sessionStorage.setItem(
                              "dap.oauth.pending",
                              JSON.stringify({
                                installationId: inst.installation_id,
                                state: started.state,
                                tenantId: session.tenantId,
                                token: session.token,
                                principalId: session.principalId,
                                workspaceId: session.workspaceId,
                                displayName: session.displayName,
                                email: session.email,
                              }),
                            );
                            window.location.assign(started.authorization_url);
                          } catch (err) {
                            setFeedback(err instanceof Error ? err.message : "OAuth 授权启动失败");
                          }
                        }}
                        className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs hover:bg-muted disabled:opacity-50"
                      >
                        <Link2 className="size-3" />
                        OAuth 授权
                      </button>
                    )}
                    {defn.auth_type !== "none" && defn.auth_type !== "oauth" && !connected && (
                      <button
                        type="button"
                        onClick={() => setConnectingId(connectingId === inst.installation_id ? null : inst.installation_id)}
                        className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs hover:bg-muted"
                      >
                        <Link2 className="size-3" />
                        连接账户
                      </button>
                    )}
                    {connected && (
                      <button
                        type="button"
                        onClick={() => void handleDisconnect(conn.connection_id)}
                        className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs text-muted-foreground hover:bg-muted"
                      >
                        <Unplug className="size-3" />
                        断开
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={testingId === inst.installation_id}
                      onClick={() => void handleTest(inst.installation_id)}
                      className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs hover:bg-muted disabled:opacity-50"
                    >
                      {testingId === inst.installation_id ? (
                        <Loader2 className="size-3 animate-spin" />
                      ) : (
                        <Play className="size-3" />
                      )}
                      测试
                    </button>
                    {canManage && (
                      <button
                        type="button"
                        aria-label={`移除 ${defn.display_name}`}
                        onClick={() => void handleRevokeInstall(inst.installation_id)}
                        className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-destructive"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    )}
                  </div>
                </div>

                {inst.cached_tools.length > 0 && (
                  <div className="flex flex-wrap gap-1">
                    {inst.cached_tools.slice(0, 8).map((t) => (
                      <span
                        key={t.name}
                        className="rounded-md border border-border/70 bg-muted/40 px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground"
                      >
                        {t.remote_name}
                      </span>
                    ))}
                    {inst.cached_tools.length > 8 && (
                      <span className="text-[10px] text-muted-foreground">+{inst.cached_tools.length - 8}</span>
                    )}
                  </div>
                )}

                {connectingId === inst.installation_id && (
                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    <input
                      value={accountLabel}
                      onChange={(e) => setAccountLabel(e.target.value)}
                      placeholder="账户备注（如 alice@corp）"
                      className="w-36 rounded-lg border border-border bg-background px-2 py-1 text-xs outline-none focus:ring-1 focus:ring-ring"
                    />
                    <input
                      type="password"
                      value={connectToken}
                      onChange={(e) => setConnectToken(e.target.value)}
                      placeholder="输入个人访问令牌 / API Key"
                      className="min-w-0 flex-1 rounded-lg border border-border bg-background px-2 py-1 text-xs outline-none focus:ring-1 focus:ring-ring"
                    />
                    <button
                      type="button"
                      disabled={busy || !connectToken.trim()}
                      onClick={() => void handleConnect(b)}
                      className="rounded-lg bg-foreground px-2.5 py-1 text-xs font-medium text-background disabled:opacity-50"
                    >
                      确认连接
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
