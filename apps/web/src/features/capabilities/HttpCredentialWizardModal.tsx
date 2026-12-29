"use client";

import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  CheckCircle2,
  ExternalLink,
  Globe,
  KeyRound,
  Loader2,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import React, { useEffect, useState } from "react";

import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { SelectMenu } from "@/components/ui/select-menu";
import {
  type AuthSession,
  type ConnectorDefinitionItem,
  type ConnectorInstallationItem,
  type CredentialItem,
  browserSessionApi,
  connectorsApi,
  credentialsApi,
} from "@/lib/api";
import { cn } from "@/lib/utils";

export interface HttpCredentialWizardProps {
  session: AuthSession;
  mode?: "auto" | "refresh_browser" | "create_browser" | "create_http_api";
  scenarioId?: string | null;
  scenarioName?: string | null;
  defaultDomains?: string[];
  defaultEndpointUrl?: string | null;
  defaultProbeUrl?: string | null;
  defaultApiKeyHeader?: string | null;
  loginUrl?: string | null;
  existingCredentialId?: string | null;
  existingInstallationId?: string | null;
  scope?: "personal" | "project" | "organization";
  projectId?: string | null;
  forbidPersonal?: boolean;
}

export interface HttpCredentialWizardResult {
  changed: boolean;
  installationId?: string | null;
  credentialId?: string | null;
  testedOk?: boolean;
  message: string;
}

function makeSlug(name: string, prefix: string): string {
  const cleaned = name
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "_")
    .replace(/__+/g, "_")
    .replace(/^[^a-z]+/, "")
    .slice(0, 20);
  const rand = Math.random().toString(36).slice(2, 6);
  if (cleaned && /^[a-z][a-z0-9_-]{0,20}$/.test(cleaned)) {
    return `${cleaned}_${rand}`;
  }
  return `${prefix}_${rand}`;
}

function extractHost(url: string): string | null {
  try {
    const u = new URL(url.trim());
    return u.hostname.toLowerCase() || null;
  } catch {
    return null;
  }
}

export function HttpCredentialWizardModal({
  session,
  mode = "auto",
  scenarioId,
  scenarioName,
  defaultDomains = [],
  defaultEndpointUrl,
  defaultProbeUrl,
  defaultApiKeyHeader,
  loginUrl,
  existingCredentialId,
  existingInstallationId,
  scope: initialScope,
  projectId,
  forbidPersonal = false,
  resolve,
  dismiss,
}: HttpCredentialWizardProps & ModalComponentProps<HttpCredentialWizardResult>) {
  const isRefreshBrowser = mode === "refresh_browser" || Boolean(existingCredentialId || existingInstallationId);
  const initialTab: "browser" | "http_api" =
    forbidPersonal || mode === "create_http_api"
      ? "http_api"
      : "browser";

  const [tab, setTab] = useState<"browser" | "http_api">(initialTab);

  // Chrome browser session state
  const [captureMode, setCaptureMode] = useState<"cdp" | "import">("import");
  const [browserName, setBrowserName] = useState(
    scenarioName ? `Chrome · ${scenarioName}` : defaultDomains[0] ? `Chrome · ${defaultDomains[0]}` : "",
  );
  const [browserDomains, setBrowserDomains] = useState(defaultDomains.join(", "));
  const [cdpUrl, setCdpUrl] = useState("http://127.0.0.1:9222");
  const [importFormat, setImportFormat] = useState<"curl" | "cookie_header" | "storage_state">("curl");
  const [importPayload, setImportPayload] = useState("");
  const [userConfirmed, setUserConfirmed] = useState(true);

  // HTTP API connector state
  const lockedScope = forbidPersonal
    ? (initialScope && initialScope !== "personal" ? initialScope : projectId ? "project" : "organization")
    : initialScope;
  const [apiScope, setApiScope] = useState<"personal" | "project" | "organization">(lockedScope ?? "personal");
  const [apiName, setApiName] = useState(scenarioName ? `${scenarioName} 接口` : "");
  const [endpointUrl, setEndpointUrl] = useState(
    defaultEndpointUrl && !defaultEndpointUrl.includes("{{")
      ? defaultEndpointUrl
      : defaultProbeUrl || (defaultDomains[0] ? `https://${defaultDomains[0]}` : ""),
  );
  const [probeUrl, setProbeUrl] = useState(defaultProbeUrl ?? "");
  const [apiDomains, setApiDomains] = useState(defaultDomains.join(", "));
  const [authType, setAuthType] = useState<ConnectorDefinitionItem["auth_type"]>(
    defaultApiKeyHeader && defaultApiKeyHeader !== "X-API-Key" ? "api_key" : "bearer",
  );
  const [apiKeyHeader, setApiKeyHeader] = useState(defaultApiKeyHeader || "X-API-Key");
  const [secretSource, setSecretSource] = useState<"new" | "existing">("new");
  const [selectedVaultCredId, setSelectedVaultCredId] = useState("");
  const [sharedServiceAuth, setSharedServiceAuth] = useState(forbidPersonal);
  const [tokenSecret, setTokenSecret] = useState("");
  const [basicUsername, setBasicUsername] = useState("");
  const [basicPassword, setBasicPassword] = useState("");
  const [accountLabel, setAccountLabel] = useState("");

  // Shared run state
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [testOutcome, setTestOutcome] = useState<{
    ok: boolean;
    message: string;
    installationId?: string | null;
    credentialId?: string | null;
  } | null>(null);

  const { data: cdpStatus, isLoading: cdpLoading } = useQuery({
    queryKey: ["browser-cdp-status", session.tenantId, cdpUrl],
    queryFn: () => browserSessionApi(session).cdpStatus(cdpUrl),
    enabled: tab === "browser" && !forbidPersonal,
    staleTime: 10_000,
  });

  useEffect(() => {
    if (cdpStatus?.reachable) {
      setCaptureMode("cdp");
    }
  }, [cdpStatus?.reachable]);

  const { data: vaultCreds = [] } = useQuery({
    queryKey: ["credentials", session.tenantId, "wizard", apiScope, projectId ?? "none"],
    queryFn: () =>
      credentialsApi(session).list(
        apiScope === "project" && projectId ? { scope: "project", project_id: projectId } : undefined,
      ),
    enabled: tab === "http_api" && authType !== "none",
  });

  const eligibleVaultCreds = vaultCreds.filter((c: CredentialItem) => {
    if (c.is_revoked || c.credential_type === "browser_session") return false;
    if (apiScope !== "personal" && c.scope === "personal" && sharedServiceAuth) return false;
    return true;
  });

  const parseDomains = (raw: string, fallbackUrl?: string): string[] => {
    const items = raw
      .split(/[,\n\s]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (items.length > 0) return items;
    if (fallbackUrl) {
      const h = extractHost(fallbackUrl);
      if (h) return [h];
    }
    return [];
  };

  const handleBrowserSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const domains = parseDomains(browserDomains, defaultProbeUrl || defaultEndpointUrl || loginUrl || undefined);
    if (domains.length === 0) {
      setError("请至少填写一个明确的目标域名（如 www.xiaohongshu.com）");
      return;
    }
    if (!userConfirmed) {
      setError("请先勾选授权确认");
      return;
    }
    if (captureMode === "import" && !importPayload.trim()) {
      setError("请粘贴从 Chrome DevTools 复制的 cURL、Cookie 或 StorageState");
      return;
    }

    setBusy(true);
    setError(null);
    setTestOutcome(null);
    try {
      const bApi = browserSessionApi(session);
      const cApi = connectorsApi(session);

      if (isRefreshBrowser) {
        const refreshed = await bApi.refresh({
          mode: captureMode,
          credential_id: existingCredentialId ?? undefined,
          installation_id: existingInstallationId ?? undefined,
          allowed_domains: domains,
          cdp_url: cdpUrl.trim() || "http://127.0.0.1:9222",
          source_format: captureMode === "import" ? importFormat : undefined,
          payload: captureMode === "import" ? importPayload.trim() : undefined,
          user_confirmed: true,
          run_test: true,
        });
        const instId = refreshed.summary.installation_id ?? existingInstallationId ?? null;
        const testRes = refreshed.test_result;
        if (!testRes || testRes.ok) {
          resolve({
            changed: true,
            installationId: instId,
            credentialId: refreshed.summary.credential_id,
            testedOk: true,
            message: `Chrome 登录态已刷新（${refreshed.summary.cookie_count} 条 Cookie）且连接测试通过`,
          });
          return;
        }
        setTestOutcome({
          ok: false,
          installationId: instId,
          credentialId: refreshed.summary.credential_id,
          message: `登录态已更新，但测试连接仍未通过：${testRes.error || "请先在 Chrome 重新登录后再次同步"}`,
        });
        return;
      }

      const baseProbe = defaultProbeUrl || (defaultEndpointUrl && !defaultEndpointUrl.includes("{{") ? defaultEndpointUrl : `https://${domains[0]}`);
      const summary =
        captureMode === "cdp"
          ? await bApi.syncCdp({
              name: browserName.trim() || `Chrome · ${domains[0]}`,
              allowed_domains: domains,
              cdp_url: cdpUrl.trim() || "http://127.0.0.1:9222",
              user_confirmed: true,
              create_connector: true,
              base_url: baseProbe,
            })
          : await bApi.importSession({
              name: browserName.trim() || `Chrome · ${domains[0]}`,
              allowed_domains: domains,
              source_format: importFormat,
              payload: importPayload.trim(),
              user_confirmed: true,
              create_connector: true,
              base_url: baseProbe,
            });

      if (summary.installation_id) {
        try {
          const t = await cApi.testInstallation(summary.installation_id);
          if (t.ok) {
            resolve({
              changed: true,
              installationId: summary.installation_id,
              credentialId: summary.credential_id,
              testedOk: true,
              message: `已同步 ${summary.cookie_count} 条白名单 Cookie，连接测试通过（HTTP ${t.status_code ?? 200}）`,
            });
            return;
          }
          setTestOutcome({
            ok: false,
            installationId: summary.installation_id,
            credentialId: summary.credential_id,
            message: `已保存会话，但连接测试未通过：${t.error || "请确认已在 Chrome 登录目标站点"}`,
          });
          return;
        } catch (testErr) {
          setTestOutcome({
            ok: false,
            installationId: summary.installation_id,
            credentialId: summary.credential_id,
            message: `已保存会话，测试失败：${testErr instanceof Error ? testErr.message : "请检查网络或重新登录"}`,
          });
          return;
        }
      }

      resolve({
        changed: true,
        credentialId: summary.credential_id,
        testedOk: true,
        message: `已安全存储 ${summary.cookie_count} 条白名单 Cookie`,
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "同步 Chrome 登录态失败");
    } finally {
      setBusy(false);
    }
  };

  const handleHttpApiSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanEndpoint = endpointUrl.trim();
    if (!cleanEndpoint.startsWith("http://") && !cleanEndpoint.startsWith("https://")) {
      setError("请填写以 http:// 或 https:// 开头的目标接口地址");
      return;
    }
    const domains = parseDomains(apiDomains, cleanEndpoint);
    if (domains.length === 0) {
      setError("无法识别允许域名，请检查目标接口地址");
      return;
    }

    setBusy(true);
    setError(null);
    setTestOutcome(null);
    try {
      const cApi = connectorsApi(session);
      const vApi = credentialsApi(session);
      const effScope = lockedScope ?? apiScope;
      const effProjectId = effScope === "project" ? (projectId ?? null) : null;
      const title = apiName.trim() || `${domains[0]} 接口`;

      let credIdForService: string | null = null;
      const secretPayload: Record<string, string> = {};

      if (authType !== "none") {
        if (secretSource === "existing") {
          if (!selectedVaultCredId) {
            throw new Error("请选择凭证保险库中的已有凭证");
          }
          credIdForService = selectedVaultCredId;
        } else if (authType === "basic") {
          if (!basicUsername.trim() && !basicPassword.trim()) {
            throw new Error("请填写 Basic 认证用户名或密码");
          }
          secretPayload.username = basicUsername.trim();
          secretPayload.password = basicPassword.trim();
        } else if (authType === "api_key") {
          if (!tokenSecret.trim()) throw new Error("请填写 API Key");
          secretPayload.api_key = tokenSecret.trim();
        } else {
          if (!tokenSecret.trim()) throw new Error("请填写访问令牌（Bearer Token）");
          secretPayload.token = tokenSecret.trim();
        }
      }

      const useOrgServiceMode = effScope !== "personal" && sharedServiceAuth && authType !== "none";
      if (useOrgServiceMode && !credIdForService) {
        const createdCred = await vApi.create({
          name: `${title} 服务凭证`,
          credential_type:
            authType === "basic"
              ? "username_password"
              : authType === "bearer"
                ? "bearer_token"
                : "api_key",
          scope: effScope,
          project_id: effProjectId,
          secret_payload: secretPayload,
        });
        credIdForService = createdCred.credential_id;
      }

      const defn = await cApi.createDefinition({
        scope: effScope,
        project_id: effProjectId,
        slug: makeSlug(title, "http"),
        display_name: title,
        description: scenarioName ? `${scenarioName} HTTP/HTTPS 数据接口` : `HTTP/HTTPS 接口 (${domains[0]})`,
        transport: "http_api",
        endpoint_url: cleanEndpoint,
        auth_type: authType,
        api_key_header: apiKeyHeader.trim() || "X-API-Key",
        oauth_config: {
          allowed_domains: domains,
          ...(probeUrl.trim() ? { probe_url: probeUrl.trim() } : {}),
          ...(scenarioId ? { scenario_id: scenarioId } : {}),
        },
      });

      const authMode: ConnectorInstallationItem["auth_mode"] =
        authType === "none"
          ? "none"
          : useOrgServiceMode
            ? "org_service_identity"
            : effScope === "personal"
              ? "personal_secret"
              : "member_personal";

      const inst = await cApi.createInstallation({
        definition_id: defn.definition_id,
        scope: effScope,
        project_id: effProjectId,
        auth_mode: authMode,
        service_credential_id: useOrgServiceMode ? credIdForService : null,
      });

      let boundCredId = credIdForService;
      if (!useOrgServiceMode && authType !== "none") {
        const conn = await cApi.connectPersonal(inst.installation_id, {
          credential_id: secretSource === "existing" ? selectedVaultCredId : undefined,
          secret_payload: secretSource === "new" ? secretPayload : undefined,
          account_label: accountLabel.trim() || basicUsername.trim() || title,
        });
        boundCredId = conn.credential_id;
      }

      try {
        const t = await cApi.testInstallation(inst.installation_id);
        if (t.ok) {
          resolve({
            changed: true,
            installationId: inst.installation_id,
            credentialId: boundCredId,
            testedOk: true,
            message: `已添加「${title}」，连接测试通过（HTTP ${t.status_code ?? 200}）`,
          });
          return;
        }
        setTestOutcome({
          ok: false,
          installationId: inst.installation_id,
          credentialId: boundCredId,
          message: `已保存连接器「${title}」，但测试未通过：${t.error || "请检查接口地址与凭证权限"}`,
        });
      } catch (testErr) {
        setTestOutcome({
          ok: false,
          installationId: inst.installation_id,
          credentialId: boundCredId,
          message: `已保存连接器「${title}」，测试异常：${testErr instanceof Error ? testErr.message : "请检查网络"}`,
        });
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建 HTTP API 连接器失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-w-0 space-y-4" data-testid="http-credential-wizard-modal">
      <div className="flex items-start gap-3 pr-8">
        <div className="flex size-10 shrink-0 items-center justify-center rounded-xl border border-teal-500/20 bg-teal-500/10 text-teal-600 dark:text-teal-300">
          {tab === "browser" ? <Globe className="size-5" /> : <KeyRound className="size-5" />}
        </div>
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-base font-semibold text-foreground">
            {isRefreshBrowser
              ? "刷新 Chrome 登录态"
              : scenarioName
                ? `配置「${scenarioName}」凭证`
                : "添加网页 / 接口凭证"}
          </h2>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {tab === "browser"
              ? "仅同步目标白名单域名会话，密文存入个人保险库，永不返回明文"
              : "支持 API Key（自定义请求头）、Bearer Token、Basic 账号密码及项目/组织共享"}
          </p>
        </div>
      </div>

      {!isRefreshBrowser && !forbidPersonal && (
        <div className="grid grid-cols-2 gap-1.5 rounded-xl bg-muted/60 p-1">
          <button
            type="button"
            onClick={() => {
              setTab("browser");
              setError(null);
              setTestOutcome(null);
            }}
            className={cn(
              "inline-flex h-8 items-center justify-center gap-1.5 rounded-lg text-xs font-medium transition-colors",
              tab === "browser" ? "bg-background text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground",
            )}
          >
            <Globe className="size-3.5" />
            Chrome 登录态（个人）
          </button>
          <button
            type="button"
            onClick={() => {
              setTab("http_api");
              setError(null);
              setTestOutcome(null);
            }}
            className={cn(
              "inline-flex h-8 items-center justify-center gap-1.5 rounded-lg text-xs font-medium transition-colors",
              tab === "http_api" ? "bg-background text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground",
            )}
          >
            <KeyRound className="size-3.5" />
            API / 令牌凭证
          </button>
        </div>
      )}

      {forbidPersonal && (
        <div className="flex items-start gap-2 rounded-xl border border-amber-500/25 bg-amber-500/[0.08] px-3 py-2 text-xs text-amber-800 dark:text-amber-300">
          <ShieldCheck className="mt-0.5 size-3.5 shrink-0" />
          <span>当前为共享工作流，仅支持项目或组织级 HTTP API 凭证（个人 Chrome 登录态严格隔离）。</span>
        </div>
      )}

      {error && (
        <div role="alert" className="flex items-start gap-2 rounded-xl border border-destructive/25 bg-destructive/[0.08] px-3 py-2 text-xs text-destructive">
          <AlertCircle className="mt-0.5 size-3.5 shrink-0" />
          <span className="min-w-0 break-words">{error}</span>
        </div>
      )}

      {testOutcome && (
        <div
          role={testOutcome.ok ? "status" : "alert"}
          className={cn(
            "space-y-2 rounded-xl border px-3 py-2.5 text-xs",
            testOutcome.ok
              ? "border-emerald-500/25 bg-emerald-500/[0.08] text-emerald-700 dark:text-emerald-300"
              : "border-amber-500/30 bg-amber-500/[0.08] text-amber-800 dark:text-amber-300",
          )}
        >
          <div className="flex items-start gap-2">
            {testOutcome.ok ? (
              <CheckCircle2 className="mt-0.5 size-3.5 shrink-0" />
            ) : (
              <AlertCircle className="mt-0.5 size-3.5 shrink-0" />
            )}
            <span className="min-w-0 break-words">{testOutcome.message}</span>
          </div>
          {!testOutcome.ok && (
            <div className="flex flex-wrap items-center justify-end gap-2">
              {loginUrl && (
                <a
                  href={loginUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex h-7 items-center gap-1 rounded-lg border border-current/25 px-2.5 text-[11px] font-medium hover:bg-black/[0.04]"
                >
                  前往目标站点登录
                  <ExternalLink className="size-3" />
                </a>
              )}
              <button
                type="button"
                onClick={() =>
                  resolve({
                    changed: true,
                    installationId: testOutcome.installationId,
                    credentialId: testOutcome.credentialId,
                    testedOk: false,
                    message: testOutcome.message,
                  })
                }
                className="inline-flex h-7 items-center rounded-lg bg-foreground px-2.5 text-[11px] font-medium text-background"
              >
                保留配置先关闭
              </button>
            </div>
          )}
        </div>
      )}

      {tab === "browser" ? (
        <form onSubmit={handleBrowserSubmit} className="space-y-3">
          {loginUrl && (
            <div className="flex items-center justify-between gap-2 rounded-xl border border-border/70 bg-muted/30 px-3 py-2 text-xs">
              <span className="text-muted-foreground">第 1 步：请先确保 Chrome 已登录目标站点</span>
              <a
                href={loginUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex shrink-0 items-center gap-1 font-medium text-foreground hover:underline"
              >
                打开登录页
                <ExternalLink className="size-3" />
              </a>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="inline-flex rounded-lg bg-muted p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setCaptureMode("cdp")}
                className={cn(
                  "rounded-md px-2.5 py-1 font-medium transition-colors",
                  captureMode === "cdp" ? "bg-background text-foreground shadow-xs" : "text-muted-foreground",
                )}
              >
                本地 Chrome 直连 (CDP)
              </button>
              <button
                type="button"
                onClick={() => setCaptureMode("import")}
                className={cn(
                  "rounded-md px-2.5 py-1 font-medium transition-colors",
                  captureMode === "import" ? "bg-background text-foreground shadow-xs" : "text-muted-foreground",
                )}
              >
                粘贴 cURL / Cookie
              </button>
            </div>
            <span className="text-[11px] text-muted-foreground">
              {cdpLoading
                ? "检测本地 Chrome..."
                : cdpStatus?.reachable
                  ? `已连通 ${cdpStatus.browser || "Chrome"}`
                  : "未检测到 CDP 端口，推荐粘贴 cURL"}
            </span>
          </div>

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            {!isRefreshBrowser && (
              <div className="space-y-1">
                <label className="text-xs font-medium text-foreground">会话名称</label>
                <input
                  value={browserName}
                  onChange={(e) => setBrowserName(e.target.value)}
                  placeholder="例如：Chrome · 小红书"
                  className="h-9 w-full rounded-lg border border-border bg-background px-2.5 text-xs outline-none focus:border-foreground/40"
                />
              </div>
            )}
            <div className={cn("space-y-1", isRefreshBrowser && "sm:col-span-2")}>
              <label className="text-xs font-medium text-foreground">白名单域名（逗号分隔，禁止通配符）</label>
              <input
                required
                value={browserDomains}
                onChange={(e) => setBrowserDomains(e.target.value)}
                placeholder="www.xiaohongshu.com, edith.xiaohongshu.com"
                className="h-9 w-full rounded-lg border border-border bg-background px-2.5 font-mono text-xs outline-none focus:border-foreground/40"
              />
            </div>
          </div>

          {captureMode === "cdp" ? (
            <div className="space-y-1">
              <label className="text-xs font-medium text-foreground">本地 Chrome 调试地址（仅限 127.0.0.1 / localhost）</label>
              <input
                value={cdpUrl}
                onChange={(e) => setCdpUrl(e.target.value)}
                placeholder="http://127.0.0.1:9222"
                className="h-9 w-full rounded-lg border border-border bg-background px-2.5 font-mono text-xs outline-none focus:border-foreground/40"
              />
            </div>
          ) : (
            <div className="space-y-2">
              <div className="space-y-1">
                <label className="text-xs font-medium text-foreground">导入格式</label>
                <SelectMenu
                  ariaLabel="导入格式"
                  value={importFormat}
                  onChange={(v) => setImportFormat(v as "curl" | "cookie_header" | "storage_state")}
                  className="h-9 w-full rounded-lg border-border font-normal shadow-none"
                  options={[
                    { value: "curl", label: "Chrome DevTools「Copy as cURL」（推荐，含 UA/Referer）" },
                    { value: "cookie_header", label: "Cookie 请求头字符串" },
                    { value: "storage_state", label: "StorageState JSON" },
                  ]}
                />
              </div>
              <textarea
                required
                rows={4}
                value={importPayload}
                onChange={(e) => setImportPayload(e.target.value)}
                placeholder={
                  importFormat === "curl"
                    ? "在 Chrome F12 → Network 右键请求 → Copy as cURL (bash) 后粘贴到此处"
                    : importFormat === "cookie_header"
                      ? "粘贴 Cookie 字符串，如 sid=xxx; session=yyy"
                      : '{"cookies": [...]}'
                }
                className="w-full rounded-lg border border-border bg-background p-2.5 font-mono text-xs outline-none focus:border-foreground/40"
              />
            </div>
          )}

          <label className="flex cursor-pointer items-center gap-2 text-xs text-foreground">
            <input
              type="checkbox"
              checked={userConfirmed}
              onChange={(e) => setUserConfirmed(e.target.checked)}
            />
            <span>确认仅同步上述白名单域名登录态并加密保存至个人保险库</span>
          </label>

          <div className="flex items-center justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={dismiss}
              className="h-8 rounded-lg px-3 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={busy || !userConfirmed}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-foreground px-3.5 text-xs font-medium text-background hover:opacity-90 disabled:opacity-50"
            >
              {busy ? <Loader2 className="size-3.5 animate-spin" /> : <RefreshCw className="size-3.5" />}
              {isRefreshBrowser ? "刷新并测试连接" : "同步并测试连接"}
            </button>
          </div>
        </form>
      ) : (
        <form onSubmit={handleHttpApiSubmit} className="space-y-3">
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <div className="space-y-1">
              <label className="text-xs font-medium text-foreground">连接名称</label>
              <input
                required
                value={apiName}
                onChange={(e) => setApiName(e.target.value)}
                placeholder="例如：GitHub API、内网 GitLab"
                className="h-9 w-full rounded-lg border border-border bg-background px-2.5 text-xs outline-none focus:border-foreground/40"
              />
            </div>
            {!lockedScope && (
              <div className="space-y-1">
                <label className="text-xs font-medium text-foreground">凭证作用域</label>
                <SelectMenu
                  ariaLabel="凭证作用域"
                  value={apiScope}
                  onChange={(v) => setApiScope(v as "personal" | "organization")}
                  className="h-9 w-full rounded-lg border-border font-normal shadow-none"
                  options={[
                    { value: "personal", label: "个人（仅本人可用）" },
                    { value: "organization", label: "组织共享" },
                  ]}
                />
              </div>
            )}
          </div>

          <div className="space-y-1">
            <label className="text-xs font-medium text-foreground">接口基准地址（Endpoint URL）</label>
            <input
              required
              value={endpointUrl}
              onChange={(e) => {
                setEndpointUrl(e.target.value);
                const h = extractHost(e.target.value);
                if (h && !apiDomains.trim()) setApiDomains(h);
              }}
              placeholder="https://api.github.com"
              className="h-9 w-full rounded-lg border border-border bg-background px-2.5 font-mono text-xs outline-none focus:border-foreground/40"
            />
          </div>

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <div className="space-y-1">
              <label className="text-xs font-medium text-foreground">允许访问域名（逗号分隔）</label>
              <input
                value={apiDomains}
                onChange={(e) => setApiDomains(e.target.value)}
                placeholder="默认取接口地址域名"
                className="h-9 w-full rounded-lg border border-border bg-background px-2.5 font-mono text-xs outline-none focus:border-foreground/40"
              />
            </div>
            <div className="space-y-1">
              <label className="text-xs font-medium text-foreground">连通性测试地址（可选）</label>
              <input
                value={probeUrl}
                onChange={(e) => setProbeUrl(e.target.value)}
                placeholder="例如 https://api.github.com/rate_limit"
                className="h-9 w-full rounded-lg border border-border bg-background px-2.5 font-mono text-xs outline-none focus:border-foreground/40"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <div className="space-y-1">
              <label className="text-xs font-medium text-foreground">认证方式</label>
              <SelectMenu
                ariaLabel="认证方式"
                value={authType}
                onChange={(v) => setAuthType(v as ConnectorDefinitionItem["auth_type"])}
                className="h-9 w-full rounded-lg border-border font-normal shadow-none"
                options={[
                  { value: "bearer", label: "Bearer Token" },
                  { value: "api_key", label: "API Key / 自定义头（如 PRIVATE-TOKEN）" },
                  { value: "basic", label: "Basic 账号密码" },
                  { value: "none", label: "免认证公开接口" },
                ]}
              />
            </div>
            {authType === "api_key" && (
              <div className="space-y-1">
                <label className="text-xs font-medium text-foreground">请求头名称</label>
                <input
                  value={apiKeyHeader}
                  onChange={(e) => setApiKeyHeader(e.target.value)}
                  placeholder="X-API-Key 或 PRIVATE-TOKEN"
                  className="h-9 w-full rounded-lg border border-border bg-background px-2.5 font-mono text-xs outline-none focus:border-foreground/40"
                />
              </div>
            )}
          </div>

          {authType !== "none" && (
            <div className="space-y-2.5 rounded-xl border border-border/70 bg-muted/20 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="inline-flex rounded-lg bg-muted p-0.5 text-[11px]">
                  <button
                    type="button"
                    onClick={() => setSecretSource("new")}
                    className={cn(
                      "rounded-md px-2 py-1 font-medium",
                      secretSource === "new" ? "bg-background text-foreground shadow-xs" : "text-muted-foreground",
                    )}
                  >
                    录入新凭证
                  </button>
                  <button
                    type="button"
                    onClick={() => setSecretSource("existing")}
                    className={cn(
                      "rounded-md px-2 py-1 font-medium",
                      secretSource === "existing" ? "bg-background text-foreground shadow-xs" : "text-muted-foreground",
                    )}
                  >
                    绑定保险库已有凭证 ({eligibleVaultCreds.length})
                  </button>
                </div>

                {(lockedScope ?? apiScope) !== "personal" && (
                  <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-muted-foreground">
                    <input
                      type="checkbox"
                      checked={sharedServiceAuth}
                      onChange={(e) => setSharedServiceAuth(e.target.checked)}
                    />
                    <span>作为共享服务凭证（团队统一使用）</span>
                  </label>
                )}
              </div>

              {secretSource === "existing" ? (
                eligibleVaultCreds.length === 0 ? (
                  <p className="text-[11px] text-muted-foreground">暂无可复用的保险库凭证，请切换到“录入新凭证”。</p>
                ) : (
                  <SelectMenu
                    ariaLabel="选择已有凭证"
                    value={selectedVaultCredId}
                    onChange={setSelectedVaultCredId}
                    placeholder="选择保险库中的凭证"
                    className="h-9 w-full rounded-lg border-border font-normal shadow-none"
                    options={eligibleVaultCreds.map((c) => ({
                      value: c.credential_id,
                      label: `${c.name} (${c.credential_type} · ${c.scope === "organization" ? "组织" : c.scope === "project" ? "项目" : "个人"})`,
                    }))}
                  />
                )
              ) : authType === "basic" ? (
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  <input
                    required
                    value={basicUsername}
                    onChange={(e) => setBasicUsername(e.target.value)}
                    placeholder="用户名 / 账号"
                    className="h-9 rounded-lg border border-border bg-background px-2.5 text-xs outline-none focus:border-foreground/40"
                  />
                  <input
                    required
                    type="password"
                    value={basicPassword}
                    onChange={(e) => setBasicPassword(e.target.value)}
                    placeholder="密码 / 应用令牌"
                    className="h-9 rounded-lg border border-border bg-background px-2.5 text-xs outline-none focus:border-foreground/40"
                  />
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-[1.4fr_1fr]">
                  <input
                    required
                    type="password"
                    value={tokenSecret}
                    onChange={(e) => setTokenSecret(e.target.value)}
                    placeholder={authType === "api_key" ? "输入 API Key / Access Token" : "输入 Bearer Token（提交后不可见）"}
                    className="h-9 rounded-lg border border-border bg-background px-2.5 text-xs outline-none focus:border-foreground/40"
                  />
                  <input
                    value={accountLabel}
                    onChange={(e) => setAccountLabel(e.target.value)}
                    placeholder="账户备注（可选）"
                    className="h-9 rounded-lg border border-border bg-background px-2.5 text-xs outline-none focus:border-foreground/40"
                  />
                </div>
              )}
            </div>
          )}

          <div className="flex items-center justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={dismiss}
              className="h-8 rounded-lg px-3 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={busy}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-foreground px-3.5 text-xs font-medium text-background hover:opacity-90 disabled:opacity-50"
            >
              {busy && <Loader2 className="size-3.5 animate-spin" />}
              保存并测试连接
            </button>
          </div>
        </form>
      )}
    </div>
  );
}
