"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Globe,
  KeyRound,
  Link2,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldOff,
} from "lucide-react";
import React, { useMemo, useState } from "react";

import { useOptionalModalHost } from "@/components/modal/ModalHost";
import { SelectMenu } from "@/components/ui/select-menu";
import { formatShortDate } from "@/features/capabilities/ExtensionChrome";
import { HttpCredentialWizardModal } from "@/features/capabilities/HttpCredentialWizardModal";
import type { PanelScopeContext } from "@/features/capabilities/SkillsPanel";
import {
  type AuthSession,
  type CredentialItem,
  type CredentialType,
  browserSessionApi,
  connectorsApi,
  credentialsApi,
} from "@/lib/api";
import { cn } from "@/lib/utils";

const CREDENTIAL_TYPE_LABELS: Record<CredentialType, string> = {
  browser_session: "Chrome 登录态",
  api_key: "API Key",
  bearer_token: "Bearer Token",
  username_password: "账号密码 (Basic)",
  oauth_token: "OAuth Token",
  ssh_key: "SSH 密钥",
  service_account: "服务账号",
  webhook_secret: "Webhook 密钥",
};

type CredCategory = "all" | "browser" | "token" | "account";

function credCategory(type: CredentialType): Exclude<CredCategory, "all"> {
  if (type === "browser_session") return "browser";
  if (type === "api_key" || type === "bearer_token" || type === "oauth_token" || type === "webhook_secret") {
    return "token";
  }
  return "account";
}

function credHealth(cred: CredentialItem): { label: string; tone: "ok" | "warn" | "error" | "muted" } {
  if (cred.is_revoked) return { label: "已撤销", tone: "error" };
  const bindings = cred.bindings ?? [];
  if (bindings.some((b) => b.status === "expired" || b.status === "error")) {
    return { label: cred.credential_type === "browser_session" ? "登录态已过期" : "连接失效", tone: "warn" };
  }
  if (cred.browser_meta?.expires_at) {
    const exp = Date.parse(cred.browser_meta.expires_at);
    if (!Number.isNaN(exp) && exp <= Date.now()) {
      return { label: "Cookie 已过期", tone: "warn" };
    }
  }
  return { label: "有效", tone: "ok" };
}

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
  const modal = useOptionalModalHost();
  const [category, setCategory] = useState<CredCategory>("all");
  const [creating, setCreating] = useState(false);
  const [browserSyncOpen, setBrowserSyncOpen] = useState(false);
  const [browserMode, setBrowserMode] = useState<"cdp" | "import">("cdp");
  const [browserName, setBrowserName] = useState("");
  const [browserDomains, setBrowserDomains] = useState("");
  const [browserCdpUrl, setBrowserCdpUrl] = useState("http://127.0.0.1:9222");
  const [browserImportFormat, setBrowserImportFormat] = useState<"cookie_header" | "curl" | "storage_state">("curl");
  const [browserPayload, setBrowserPayload] = useState("");
  const [browserConfirmed, setBrowserConfirmed] = useState(false);
  const [browserCreateConnector, setBrowserCreateConnector] = useState(true);

  const [name, setName] = useState("");
  const [scope, setScope] = useState<CredentialItem["scope"]>(scopeContext?.scopeType ?? "personal");
  const [credType, setCredType] = useState<CredentialType>("api_key");
  const [secretValue, setSecretValue] = useState("");
  const [usernameValue, setUsernameValue] = useState("");

  const [rotatingId, setRotatingId] = useState<string | null>(null);
  const [rotateValue, setRotateValue] = useState("");
  const [rotateUsername, setRotateUsername] = useState("");
  const [testingInstId, setTestingInstId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ tone: "neutral" | "success" | "error"; text: string } | null>(null);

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

  const scopedCreds = useMemo(
    () =>
      scopeContext
        ? allCreds.filter((c) => {
            if (scopeContext.scopeType === "project") {
              return c.scope === "project" && c.project_id === effectiveProjectId;
            }
            return c.scope === scopeContext.scopeType;
          })
        : scopeFilter === "personal"
          ? allCreds.filter((c) => c.scope === "personal")
          : allCreds,
    [allCreds, scopeContext, effectiveProjectId, scopeFilter],
  );

  const creds = useMemo(
    () => (category === "all" ? scopedCreds : scopedCreds.filter((c) => credCategory(c.credential_type) === category)),
    [scopedCreds, category],
  );

  const effectiveScope: CredentialItem["scope"] = lockedScope ?? scope;

  if (!session) return <div className="py-6 text-center text-xs text-muted-foreground">请先登录</div>;

  const refreshAll = async () => {
    await Promise.all([
      refetch(),
      queryClient.invalidateQueries({ queryKey: ["connectors"] }),
    ]);
  };

  const buildSecretPayload = (type: CredentialType, secret: string, username?: string): Record<string, string> => {
    if (type === "username_password") {
      return { username: (username || "").trim(), password: secret.trim() };
    }
    if (type === "ssh_key") {
      return { private_key: secret.trim() };
    }
    if (type === "bearer_token") {
      return { token: secret.trim() };
    }
    if (type === "oauth_token") {
      return { access_token: secret.trim() };
    }
    return { api_key: secret.trim() };
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !secretValue.trim()) return;
    setBusy(true);
    setFeedback(null);
    try {
      await credentialsApi(session).create({
        name: name.trim(),
        credential_type: credType,
        scope: effectiveScope,
        project_id: effectiveProjectId,
        secret_payload: buildSecretPayload(credType, secretValue, usernameValue),
      });
      setCreating(false);
      setName("");
      setSecretValue("");
      setUsernameValue("");
      await refreshAll();
      setFeedback({ tone: "success", text: "凭证已加密写入 OpenBao 保险库（仅支持运行时安全注入，不返回明文）" });
    } catch (err) {
      setFeedback({ tone: "error", text: err instanceof Error ? err.message : "创建失败" });
    } finally {
      setBusy(false);
    }
  };

  const handleRotate = async (cred: CredentialItem) => {
    if (!rotateValue.trim()) return;
    setBusy(true);
    setFeedback(null);
    try {
      const res = await credentialsApi(session).rotate(
        cred.credential_id,
        buildSecretPayload(cred.credential_type, rotateValue, rotateUsername),
      );
      setRotatingId(null);
      setRotateValue("");
      setRotateUsername("");
      await refreshAll();
      const reactivated = res.reactivated_connections ?? 0;
      setFeedback({
        tone: "success",
        text: reactivated > 0 ? `密钥轮换完成，已自动重新激活 ${reactivated} 个关联连接器` : "密钥轮换完成",
      });
    } catch (err) {
      setFeedback({ tone: "error", text: err instanceof Error ? err.message : "轮换失败" });
    } finally {
      setBusy(false);
    }
  };

  const handleRevoke = async (credentialId: string) => {
    if (modal) {
      const ok = await modal.confirm({
        title: "撤销凭证",
        description: "撤销后密文将永久销毁，已绑定的模型、连接器或工作流节点会立即失效。",
        action: "确认撤销",
        destructive: true,
      });
      if (!ok) return;
    }
    setFeedback(null);
    try {
      await credentialsApi(session).revoke(credentialId);
      await refreshAll();
      setFeedback({ tone: "neutral", text: "凭证已撤销" });
    } catch (err) {
      setFeedback({ tone: "error", text: err instanceof Error ? err.message : "撤销失败" });
    }
  };

  const handleOpenChromeWizard = async (existingCred?: CredentialItem) => {
    if (!modal) {
      setCreating(false);
      setBrowserSyncOpen((v) => !v);
      return;
    }
    const boundInst = existingCred?.bindings?.find((b) => b.transport === "http_session")?.installation_id ?? null;
    const res = await modal.open(HttpCredentialWizardModal, {
      session,
      mode: (existingCred ? "refresh_browser" : "create_browser") as "refresh_browser" | "create_browser",
      existingCredentialId: existingCred?.credential_id ?? null,
      existingInstallationId: boundInst,
      defaultDomains: existingCred?.browser_meta?.allowed_domains ?? [],
    });
    if (res?.changed) {
      await refreshAll();
      setFeedback({ tone: res.testedOk ? "success" : "neutral", text: res.message });
    }
  };

  const handleTestBoundConnector = async (installationId: string, label: string) => {
    setTestingInstId(installationId);
    setFeedback(null);
    try {
      const res = await connectorsApi(session).testInstallation(installationId);
      await refreshAll();
      if (res.ok) {
        setFeedback({
          tone: "success",
          text: `「${label}」测试通过（HTTP ${res.status_code ?? 200}${res.latency_ms ? ` · ${res.latency_ms}ms` : ""}）`,
        });
      } else {
        setFeedback({
          tone: "error",
          text: `「${label}」测试未通过：${res.error || "请刷新凭证或登录态"}`,
        });
      }
    } catch (err) {
      setFeedback({ tone: "error", text: err instanceof Error ? err.message : "测试失败" });
    } finally {
      setTestingInstId(null);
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
      await refreshAll();
      setFeedback({
        tone: "success",
        text: `已安全加密存储 ${summary.cookie_count} 条白名单域名会话 Cookie（域名：${summary.allowed_domains.join(", ")}），仅个人可见`,
      });
    } catch (err) {
      setFeedback({ tone: "error", text: err instanceof Error ? err.message : "同步浏览器登录态失败" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3" data-testid="credentials-panel">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1" role="tablist" aria-label="凭证分类">
          {(
            [
              { id: "all", label: `全部 (${scopedCreds.length})` },
              ...(allowBrowserSession ? [{ id: "browser", label: "Chrome 登录态" }] : []),
              { id: "token", label: "API / 令牌" },
              { id: "account", label: "账号与密钥" },
            ] as Array<{ id: CredCategory; label: string }>
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={category === item.id}
              onClick={() => setCategory(item.id)}
              className={cn(
                "h-7 rounded-md px-2 text-xs font-medium transition-colors",
                category === item.id
                  ? "bg-foreground/[0.08] text-foreground"
                  : "text-muted-foreground hover:bg-foreground/[0.04] hover:text-foreground",
              )}
            >
              {item.label}
            </button>
          ))}
        </div>

        {canManage && (
          <div className="flex flex-wrap items-center gap-1.5">
            {allowBrowserSession && (
              <button
                type="button"
                data-testid="open-browser-session-sync"
                onClick={() => void handleOpenChromeWizard()}
                className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-border px-2.5 py-1.5 text-xs font-medium text-foreground hover:bg-muted"
              >
                <Globe className="size-3.5" />
                复用 Chrome 登录态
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
        <div
          className={cn(
            "flex items-center gap-2 rounded-lg border px-3 py-1.5 text-xs",
            feedback.tone === "success"
              ? "border-emerald-500/25 bg-emerald-500/[0.08] text-emerald-700 dark:text-emerald-300"
              : feedback.tone === "error"
                ? "border-destructive/25 bg-destructive/[0.08] text-destructive"
                : "border-border bg-muted/60 text-foreground",
          )}
        >
          {feedback.tone === "success" ? (
            <CheckCircle2 className="size-3.5 shrink-0" />
          ) : feedback.tone === "error" ? (
            <ShieldAlert className="size-3.5 shrink-0" />
          ) : null}
          <span className="min-w-0 break-words">{feedback.text}</span>
        </div>
      )}

      {/* Fallback inline Chrome form only when rendered outside ModalHost */}
      {canManage && allowBrowserSession && browserSyncOpen && (
        <form
          data-testid="browser-session-sync-form"
          onSubmit={handleBrowserSessionSubmit}
          className="space-y-2.5 rounded-xl border border-border bg-muted/20 p-3 text-xs"
        >
          <div className="inline-flex rounded-lg bg-black/[0.06] p-0.5 dark:bg-muted">
            <button
              type="button"
              onClick={() => setBrowserMode("cdp")}
              className={`rounded-md px-2.5 py-1 font-medium transition-colors ${
                browserMode === "cdp" ? "bg-background text-foreground shadow-xs" : "text-muted-foreground"
              }`}
            >
              本地 Chrome (CDP)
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
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <input
              value={browserName}
              onChange={(e) => setBrowserName(e.target.value)}
              placeholder="会话名称"
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
            <input
              required
              value={browserDomains}
              onChange={(e) => setBrowserDomains(e.target.value)}
              placeholder="白名单域名（如 github.com）"
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
          </div>
          {browserMode === "cdp" ? (
            <input
              value={browserCdpUrl}
              onChange={(e) => setBrowserCdpUrl(e.target.value)}
              placeholder="http://127.0.0.1:9222"
              className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 font-mono text-xs outline-none focus:ring-1 focus:ring-ring"
            />
          ) : (
            <div className="space-y-2">
              <SelectMenu
                ariaLabel="导入格式"
                value={browserImportFormat}
                onChange={(v) => setBrowserImportFormat(v as "cookie_header" | "curl" | "storage_state")}
                options={[
                  { value: "curl", label: "Copy as cURL" },
                  { value: "cookie_header", label: "Cookie 请求头" },
                  { value: "storage_state", label: "StorageState JSON" },
                ]}
              />
              <textarea
                required
                rows={4}
                value={browserPayload}
                onChange={(e) => setBrowserPayload(e.target.value)}
                placeholder="粘贴 Cookie / cURL / StorageState"
                className="w-full rounded-lg border border-border bg-background p-2 font-mono text-xs outline-none focus:ring-1 focus:ring-ring"
              />
            </div>
          )}
          <div className="space-y-1.5 pt-1">
            <label className="flex cursor-pointer items-center gap-2 text-xs text-foreground">
              <input
                type="checkbox"
                checked={browserConfirmed}
                onChange={(e) => setBrowserConfirmed(e.target.checked)}
              />
              <span>授权采集白名单域名登录态</span>
            </label>
            <label className="flex cursor-pointer items-center gap-2 text-xs text-muted-foreground">
              <input
                type="checkbox"
                checked={browserCreateConnector}
                onChange={(e) => setBrowserCreateConnector(e.target.checked)}
              />
              <span>同时创建个人 HTTP 会话连接器</span>
            </label>
          </div>
          <div className="flex justify-end">
            <button
              type="submit"
              disabled={busy || !browserConfirmed || !browserDomains.trim() || (browserMode === "import" && !browserPayload.trim())}
              className="inline-flex items-center gap-1.5 rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-40"
            >
              {busy && <Loader2 className="size-3.5 animate-spin" />}
              同步到保险库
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
              placeholder="凭证名称（如 GitLab PRIVATE-TOKEN）"
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
            <SelectMenu
              ariaLabel="凭证类型"
              value={credType}
              onChange={(v) => setCredType(v as CredentialType)}
              options={[
                { value: "api_key", label: "API Key / 自定义头密钥" },
                { value: "bearer_token", label: "Bearer Token" },
                { value: "username_password", label: "账号密码 (Basic)" },
                { value: "oauth_token", label: "OAuth Token" },
                { value: "ssh_key", label: "SSH 密钥（Git 仓库）" },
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

          {credType === "username_password" ? (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-[1fr_1fr_auto]">
              <input
                required
                value={usernameValue}
                onChange={(e) => setUsernameValue(e.target.value)}
                placeholder="用户名 / 账号"
                className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
              />
              <input
                required
                type="password"
                value={secretValue}
                onChange={(e) => setSecretValue(e.target.value)}
                placeholder="密码（提交后不可查看明文）"
                className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
              />
              <button
                type="submit"
                disabled={busy}
                className="inline-flex shrink-0 items-center justify-center gap-1 rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-50"
              >
                {busy && <Loader2 className="size-3.5 animate-spin" />}
                保存
              </button>
            </div>
          ) : credType === "ssh_key" ? (
            <div className="space-y-2">
              <textarea
                required
                rows={4}
                value={secretValue}
                onChange={(e) => setSecretValue(e.target.value)}
                placeholder="粘贴 OpenSSH 私钥（-----BEGIN OPENSSH PRIVATE KEY-----）"
                className="w-full rounded-lg border border-border bg-background p-2 font-mono text-xs outline-none focus:ring-1 focus:ring-ring"
              />
              <div className="flex justify-end">
                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex items-center gap-1 rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-50"
                >
                  {busy && <Loader2 className="size-3.5 animate-spin" />}
                  保存私钥
                </button>
              </div>
            </div>
          ) : (
            <div className="flex items-center gap-2">
              <input
                required
                type="password"
                value={secretValue}
                onChange={(e) => setSecretValue(e.target.value)}
                placeholder="密钥 / Token 值（提交后不可查看明文）"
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
          )}
        </form>
      )}

      {isLoading ? (
        <div className="py-6 text-center text-xs text-muted-foreground">加载中...</div>
      ) : creds.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border py-6 text-center text-xs text-muted-foreground">
          暂无匹配凭证
        </div>
      ) : (
        <div className="max-h-96 space-y-2 overflow-y-auto pr-1">
          {creds.map((cred) => {
            const health = credHealth(cred);
            const isBrowser = cred.credential_type === "browser_session";
            const bindings = cred.bindings ?? [];
            return (
              <div
                key={cred.credential_id}
                className="space-y-2 rounded-xl border border-border/80 bg-card/50 px-3 py-2.5"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {isBrowser ? (
                        <Globe className="size-3.5 shrink-0 text-teal-600 dark:text-teal-300" />
                      ) : (
                        <KeyRound className="size-3.5 shrink-0 text-muted-foreground" />
                      )}
                      <span className="truncate text-sm font-medium">{cred.name}</span>
                      <span className="rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                        {CREDENTIAL_TYPE_LABELS[cred.credential_type] ?? cred.credential_type}
                      </span>
                      <span className="rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                        {cred.scope === "organization" ? "组织" : cred.scope === "project" ? "项目" : "个人"}
                      </span>
                      <span className="rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                        v{cred.version ?? 1}
                      </span>
                      <span
                        className={cn(
                          "rounded-md px-1.5 py-0.5 text-[10px] font-medium",
                          health.tone === "ok"
                            ? "bg-emerald-500/12 text-emerald-700 dark:text-emerald-300"
                            : health.tone === "warn"
                              ? "bg-amber-500/15 text-amber-800 dark:text-amber-300"
                              : "bg-destructive/15 text-destructive",
                        )}
                      >
                        {health.label}
                      </span>
                    </div>

                    {isBrowser && cred.browser_meta ? (
                      <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                        <span>{cred.browser_meta.cookie_count} 条 Cookie</span>
                        {cred.browser_meta.allowed_domains.map((dom) => (
                          <span key={dom} className="rounded bg-muted/80 px-1.5 py-0.5 font-mono text-[10px] text-foreground/80">
                            {dom}
                          </span>
                        ))}
                        {cred.browser_meta.synced_at && (
                          <span>· 同步于 {formatShortDate(cred.browser_meta.synced_at)}</span>
                        )}
                        {cred.browser_meta.expires_at && (
                          <span>· 预计过期 {formatShortDate(cred.browser_meta.expires_at)}</span>
                        )}
                      </div>
                    ) : (
                      <div className="text-[11px] text-muted-foreground">
                        OpenBao 加密托管 · ••••••••
                        {cred.rotated_at && ` · 上次轮换 ${formatShortDate(cred.rotated_at)}`}
                      </div>
                    )}

                    {bindings.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                        {bindings.map((b) => (
                          <div
                            key={`${b.installation_id}-${b.binding_kind}`}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-border/70 bg-background/80 px-2 py-0.5 text-[11px]"
                          >
                            <span
                              className={cn(
                                "size-1.5 rounded-full",
                                b.status === "active"
                                  ? "bg-emerald-500"
                                  : b.status === "expired" || b.status === "error"
                                    ? "bg-amber-500"
                                    : "bg-muted-foreground/50",
                              )}
                            />
                            <Link2 className="size-3 text-muted-foreground" />
                            <span className="max-w-[140px] truncate text-foreground">{b.display_name}</span>
                            {!cred.is_revoked && (
                              <button
                                type="button"
                                disabled={testingInstId === b.installation_id}
                                onClick={() => void handleTestBoundConnector(b.installation_id, b.display_name)}
                                className="inline-flex items-center gap-0.5 text-[10px] font-medium text-muted-foreground hover:text-foreground disabled:opacity-50"
                              >
                                {testingInstId === b.installation_id ? (
                                  <Loader2 className="size-2.5 animate-spin" />
                                ) : (
                                  <Play className="size-2.5" />
                                )}
                                测试
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  {!cred.is_revoked && canManage && (
                    <div className="flex shrink-0 items-center gap-1">
                      {isBrowser ? (
                        <button
                          type="button"
                          onClick={() => void handleOpenChromeWizard(cred)}
                          className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs hover:bg-muted"
                        >
                          <RefreshCw className="size-3" />
                          刷新登录态
                        </button>
                      ) : (
                        <button
                          type="button"
                          onClick={() => {
                            setRotatingId(rotatingId === cred.credential_id ? null : cred.credential_id);
                            setRotateValue("");
                            setRotateUsername("");
                          }}
                          className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs hover:bg-muted"
                        >
                          <RefreshCw className="size-3" />
                          轮换
                        </button>
                      )}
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

                {rotatingId === cred.credential_id && !isBrowser && (
                  <div className="flex flex-wrap items-center gap-2 pt-1">
                    {cred.credential_type === "username_password" && (
                      <input
                        value={rotateUsername}
                        onChange={(e) => setRotateUsername(e.target.value)}
                        placeholder="新用户名"
                        className="min-w-[120px] flex-1 rounded-lg border border-border bg-background px-2.5 py-1 text-xs outline-none focus:ring-1 focus:ring-ring"
                      />
                    )}
                    <input
                      type="password"
                      value={rotateValue}
                      onChange={(e) => setRotateValue(e.target.value)}
                      placeholder={cred.credential_type === "ssh_key" ? "粘贴新私钥" : "输入新密钥值"}
                      className="min-w-[160px] flex-1 rounded-lg border border-border bg-background px-2.5 py-1 text-xs outline-none focus:ring-1 focus:ring-ring"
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
            );
          })}
        </div>
      )}
    </div>
  );
}
