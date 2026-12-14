"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Globe, KeyRound, Loader2, Plus, RefreshCw, ShieldOff } from "lucide-react";
import React, { useState } from "react";

import { SelectMenu } from "@/components/ui/select-menu";
import type { PanelScopeContext } from "@/features/capabilities/SkillsPanel";
import { type AuthSession, type CredentialItem, browserSessionApi, credentialsApi } from "@/lib/api";

export function CredentialsPanel({
  session,
  scopeFilter = "all",
  scopeContext,
}: {
  session: AuthSession | null;
  scopeFilter?: "personal" | "all";
  scopeContext?: PanelScopeContext;
}) {
  const queryClient = useQueryClient();
  const [creating, setCreating] = useState(false);
  const [browserSyncOpen, setBrowserSyncOpen] = useState(false);
  const [browserMode, setBrowserMode] = useState<"cdp" | "import">("cdp");
  const [browserName, setBrowserName] = useState("");
  const [browserDomains, setBrowserDomains] = useState("");
  const [browserCdpUrl, setBrowserCdpUrl] = useState("http://127.0.0.1:9222");
  const [browserImportFormat, setBrowserImportFormat] = useState<"cookie_header" | "curl" | "storage_state">("cookie_header");
  const [browserPayload, setBrowserPayload] = useState("");
  const [browserConfirmed, setBrowserConfirmed] = useState(false);
  const [browserCreateConnector, setBrowserCreateConnector] = useState(true);
  const [name, setName] = useState("");
  const [scope, setScope] = useState<CredentialItem["scope"]>(scopeContext?.scopeType ?? "personal");
  const [credType, setCredType] = useState<CredentialItem["credential_type"]>("api_key");
  const [secretValue, setSecretValue] = useState("");
  const [rotatingId, setRotatingId] = useState<string | null>(null);
  const [rotateValue, setRotateValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);

  const effectiveProjectId = scopeContext?.scopeType === "project" ? (scopeContext.projectId ?? null) : null;
  const canManage = scopeContext?.canManage ?? true;
  const lockedScope = scopeContext?.scopeType ?? (scopeFilter === "personal" ? "personal" : null);
  const allowBrowserSession = !scopeContext || scopeContext.scopeType === "personal";

  const { data: allCreds = [], isLoading, refetch } = useQuery({
    queryKey: ["credentials", session?.tenantId, lockedScope ?? "all", effectiveProjectId ?? "none"],
    queryFn: () =>
      credentialsApi(session!).list(
        scopeContext
          ? { scope: scopeContext.scopeType, project_id: effectiveProjectId }
          : undefined,
      ),
    enabled: !!session,
  });

  const creds = scopeContext
    ? allCreds.filter((c) => {
        if (scopeContext.scopeType === "project") {
          return c.scope === "project" && c.project_id === effectiveProjectId;
        }
        return c.scope === scopeContext.scopeType;
      })
    : scopeFilter === "personal"
      ? allCreds.filter((c) => c.scope === "personal")
      : allCreds;
  const effectiveScope: CredentialItem["scope"] = lockedScope ?? scope;

  if (!session) return <div className="py-6 text-center text-xs text-muted-foreground">请先登录</div>;

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !secretValue.trim()) return;
    setBusy(true);
    setFeedback(null);
    try {
      const keyName = credType === "oauth_token" ? "access_token" : "api_key";
      await credentialsApi(session).create({
        name: name.trim(),
        credential_type: credType,
        scope: effectiveScope,
        project_id: effectiveProjectId,
        secret_payload: { [keyName]: secretValue.trim() },
      });
      setCreating(false);
      setName("");
      setSecretValue("");
      await refetch();
      setFeedback("凭证已加密写入 OpenBao（仅支持使用，不返回明文）");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "创建失败");
    } finally {
      setBusy(false);
    }
  };

  const handleRotate = async (cred: CredentialItem) => {
    if (!rotateValue.trim()) return;
    setBusy(true);
    setFeedback(null);
    try {
      const keyName = cred.credential_type === "oauth_token" ? "access_token" : "api_key";
      await credentialsApi(session).rotate(cred.credential_id, { [keyName]: rotateValue.trim() });
      setRotatingId(null);
      setRotateValue("");
      await refetch();
      setFeedback("密钥轮换完成");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "轮换失败");
    } finally {
      setBusy(false);
    }
  };

  const handleRevoke = async (credentialId: string) => {
    setFeedback(null);
    try {
      await credentialsApi(session).revoke(credentialId);
      await refetch();
      setFeedback("凭证已撤销并销毁 OpenBao 密文");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "撤销失败");
    }
  };

  const handleBrowserSessionSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const domains = browserDomains
      .split(/[,\n]/)
      .map((d) => d.trim())
      .filter(Boolean);
    if (domains.length === 0 || !browserConfirmed || busy) return;
    setBusy(true);
    setFeedback(null);
    try {
      const summary =
        browserMode === "cdp"
          ? await browserSessionApi(session).syncCdp({
              name: browserName.trim() || `Chrome · ${domains[0]}`,
              allowed_domains: domains,
              cdp_url: browserCdpUrl.trim() || "http://127.0.0.1:9222",
              user_confirmed: true,
              create_connector: browserCreateConnector,
            })
          : await browserSessionApi(session).importSession({
              name: browserName.trim() || `Chrome · ${domains[0]}`,
              allowed_domains: domains,
              source_format: browserImportFormat,
              payload: browserPayload,
              user_confirmed: true,
              create_connector: browserCreateConnector,
            });
      setBrowserSyncOpen(false);
      setBrowserName("");
      setBrowserDomains("");
      setBrowserPayload("");
      setBrowserConfirmed(false);
      await Promise.all([
        refetch(),
        queryClient.invalidateQueries({ queryKey: ["connectors"] }),
      ]);
      setFeedback(
        `已安全加密存储 ${summary.cookie_count} 条白名单域名会话 Cookie（域名：${summary.allowed_domains.join(", ")}），仅个人可见`,
      );
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "同步浏览器登录态失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3" data-testid="credentials-panel">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-xs text-muted-foreground">密文由 OpenBao 托管，Use / Reveal 严格分离</div>
        {canManage && (
          <div className="flex items-center gap-1.5">
            {allowBrowserSession && (
              <button
                type="button"
                data-testid="open-browser-session-sync"
                onClick={() => {
                  setCreating(false);
                  setBrowserSyncOpen((v) => !v);
                }}
                className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-foreground hover:bg-muted"
              >
                <Globe className="size-3.5" />
                {browserSyncOpen ? "取消同步" : "复用 Chrome 登录态"}
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                setBrowserSyncOpen(false);
                setCreating((v) => !v);
              }}
              className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-foreground px-2.5 py-1.5 text-xs font-medium text-background"
            >
              <Plus className="size-3.5" />
              {creating ? "取消" : "新增凭证"}
            </button>
          </div>
        )}
      </div>

      {feedback && (
        <div className="rounded-lg border border-border bg-muted/60 px-3 py-1.5 text-xs text-foreground">
          {feedback}
        </div>
      )}

      {canManage && allowBrowserSession && browserSyncOpen && (
        <form
          data-testid="browser-session-sync-form"
          onSubmit={handleBrowserSessionSubmit}
          className="space-y-2.5 rounded-xl border border-border bg-muted/20 p-3 text-xs"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="inline-flex rounded-lg bg-black/[0.06] p-0.5 dark:bg-muted">
              <button
                type="button"
                onClick={() => setBrowserMode("cdp")}
                className={`rounded-md px-2.5 py-1 font-medium transition-colors ${
                  browserMode === "cdp" ? "bg-background text-foreground shadow-xs" : "text-muted-foreground"
                }`}
              >
                本地 Chrome 同步 (CDP)
              </button>
              <button
                type="button"
                onClick={() => setBrowserMode("import")}
                className={`rounded-md px-2.5 py-1 font-medium transition-colors ${
                  browserMode === "import" ? "bg-background text-foreground shadow-xs" : "text-muted-foreground"
                }`}
              >
                导入 Cookie / cURL
              </button>
            </div>
            <span className="text-[11px] text-muted-foreground">仅限个人空间 · 禁止共享给组织/项目</span>
          </div>

          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <input
              value={browserName}
              onChange={(e) => setBrowserName(e.target.value)}
              placeholder="会话名称（如 内网 GitLab 会话）"
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
            <input
              required
              value={browserDomains}
              onChange={(e) => setBrowserDomains(e.target.value)}
              placeholder="白名单域名（逗号分隔，如 github.com）"
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
          </div>

          {browserMode === "cdp" ? (
            <div className="space-y-1.5">
              <div
                data-testid="browser-cdp-deployment-boundary"
                className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[11px] leading-relaxed text-amber-800 dark:text-amber-200"
              >
                适用范围：本地 CDP 采集仅适用于<strong>本机或自托管同机部署</strong>（API 服务与您的 Chrome 处于同一主机的回环地址{" "}
                <code>127.0.0.1</code>）。若平台部署在<strong>远程服务器 / SaaS 环境</strong>，服务端无法直连您本机浏览器，请切换至「导入 Cookie / cURL」在本地导出后加密导入。
              </div>
              <input
                value={browserCdpUrl}
                onChange={(e) => setBrowserCdpUrl(e.target.value)}
                placeholder="本地 Chrome CDP 地址（默认 http://127.0.0.1:9222）"
                className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 font-mono text-xs outline-none focus:ring-1 focus:ring-ring"
              />
              <div className="text-[11px] text-muted-foreground">
                启动命令示例：<code className="rounded bg-muted px-1 py-0.5">google-chrome --remote-debugging-port=9222</code>
                （仅采集白名单域名 Cookie，不读取全量浏览器数据）
              </div>
            </div>
          ) : (
            <div className="space-y-2">
              <SelectMenu
                ariaLabel="导入格式"
                value={browserImportFormat}
                onChange={(v) => setBrowserImportFormat(v as "cookie_header" | "curl" | "storage_state")}
                options={[
                  { value: "cookie_header", label: "Cookie 请求头 (key=val; ...)" },
                  { value: "curl", label: "Chrome Copy as cURL" },
                  { value: "storage_state", label: "Playwright StorageState JSON" },
                ]}
              />
              <textarea
                required
                rows={4}
                value={browserPayload}
                onChange={(e) => setBrowserPayload(e.target.value)}
                placeholder="粘贴目标站点的 Cookie / cURL / StorageState（提交后密文写入 OpenBao，界面不回显）"
                className="w-full rounded-lg border border-border bg-background p-2 font-mono text-xs outline-none focus:ring-1 focus:ring-ring"
              />
            </div>
          )}

          <div className="space-y-1.5 pt-1">
            <label className="flex cursor-pointer items-center gap-2 text-[11px] text-foreground">
              <input
                type="checkbox"
                checked={browserConfirmed}
                onChange={(e) => setBrowserConfirmed(e.target.checked)}
              />
              <span>我确认显式授权采集上述白名单域名的个人登录态（加密托管于个人 OpenBao，不共享给组织/项目）</span>
            </label>
            <label className="flex cursor-pointer items-center gap-2 text-[11px] text-muted-foreground">
              <input
                type="checkbox"
                checked={browserCreateConnector}
                onChange={(e) => setBrowserCreateConnector(e.target.checked)}
              />
              <span>同时创建对应的个人 HTTP 会话连接器供 Agent 按需调用</span>
            </label>
          </div>

          <div className="flex justify-end">
            <button
              type="submit"
              disabled={busy || !browserConfirmed || !browserDomains.trim() || (browserMode === "import" && !browserPayload.trim())}
              className="inline-flex items-center gap-1.5 rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-40"
            >
              {busy && <Loader2 className="size-3.5 animate-spin" />}
              加密同步到个人保险库
            </button>
          </div>
        </form>
      )}

      {canManage && creating && (
        <form onSubmit={handleCreate} className="space-y-2.5 rounded-xl border border-border bg-muted/20 p-3">
          <div className={`grid grid-cols-1 gap-2 ${lockedScope ? "sm:grid-cols-2" : "sm:grid-cols-3"}`}>
            <input
              required
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="凭证名称"
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
            <SelectMenu
              ariaLabel="凭证类型"
              value={credType}
              onChange={(v) => setCredType(v as CredentialItem["credential_type"])}
              options={[
                { value: "api_key", label: "API Key / Bearer" },
                { value: "oauth_token", label: "OAuth Token" },
                { value: "service_account", label: "服务账号" },
              ]}
            />
            {!lockedScope && (
              <SelectMenu
                ariaLabel="凭证范围"
                value={scope}
                onChange={(v) => setScope(v as CredentialItem["scope"])}
                options={[
                  { value: "personal", label: "个人" },
                  { value: "organization", label: "组织" },
                ]}
              />
            )}
          </div>
          <div className="flex items-center gap-2">
            <input
              required
              type="password"
              value={secretValue}
              onChange={(e) => setSecretValue(e.target.value)}
              placeholder="密钥值（提交后不可查看明文）"
              className="min-w-0 flex-1 rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
            <button
              type="submit"
              disabled={busy}
              className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-50"
            >
              {busy && <Loader2 className="size-3.5 animate-spin" />}
              保存
            </button>
          </div>
        </form>
      )}

      {isLoading ? (
        <div className="py-6 text-center text-xs text-muted-foreground">加载中...</div>
      ) : creds.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border py-6 text-center text-xs text-muted-foreground">
          暂无凭证
        </div>
      ) : (
        <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
          {creds.map((cred) => (
            <div key={cred.credential_id} className="space-y-2 rounded-xl border border-border/80 px-3 py-2.5">
              <div className="flex items-center justify-between gap-2">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <KeyRound className="size-3.5 shrink-0 text-muted-foreground" />
                    <span className="truncate text-sm font-medium">{cred.name}</span>
                    <span className="rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                      {cred.scope === "organization" ? "组织" : cred.scope === "project" ? "项目" : "个人"}
                    </span>
                    <span className="rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                      v{cred.version ?? 1}
                    </span>
                    {cred.is_revoked && (
                      <span className="rounded-md bg-destructive/15 px-1.5 py-0.5 text-[10px] text-destructive">
                        已撤销
                      </span>
                    )}
                  </div>
                  <div className="mt-0.5 text-[11px] text-muted-foreground">
                    {cred.credential_type === "browser_session" ? "浏览器会话" : cred.credential_type} · ••••••••
                  </div>
                </div>
                {!cred.is_revoked && canManage && (
                  <div className="flex shrink-0 items-center gap-1">
                    <button
                      type="button"
                      onClick={() => {
                        setRotatingId(rotatingId === cred.credential_id ? null : cred.credential_id);
                        setRotateValue("");
                      }}
                      className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs hover:bg-muted"
                    >
                      <RefreshCw className="size-3" />
                      轮换
                    </button>
                    <button
                      type="button"
                      aria-label={`撤销 ${cred.name}`}
                      onClick={() => void handleRevoke(cred.credential_id)}
                      className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs text-destructive hover:bg-destructive/10"
                    >
                      <ShieldOff className="size-3" />
                      撤销
                    </button>
                  </div>
                )}
              </div>

              {rotatingId === cred.credential_id && (
                <div className="flex items-center gap-2 pt-1">
                  <input
                    type="password"
                    value={rotateValue}
                    onChange={(e) => setRotateValue(e.target.value)}
                    placeholder="输入新密钥值"
                    className="min-w-0 flex-1 rounded-lg border border-border bg-background px-2.5 py-1 text-xs outline-none focus:ring-1 focus:ring-ring"
                  />
                  <button
                    type="button"
                    disabled={busy || !rotateValue.trim()}
                    onClick={() => void handleRotate(cred)}
                    className="rounded-lg bg-foreground px-2.5 py-1 text-xs font-medium text-background disabled:opacity-50"
                  >
                    确认轮换
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
