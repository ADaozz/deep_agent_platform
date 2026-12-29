"use client";

import { useQuery } from "@tanstack/react-query";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  Globe,
  Link2,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
  Unplug,
  XCircle,
} from "lucide-react";
import React, { useState } from "react";

import { type ModalComponentProps, useModalHost } from "@/components/modal/ModalHost";
import { SelectMenu } from "@/components/ui/select-menu";
import { Switch } from "@/components/ui/switch";
import {
  BrandIconTile,
  SourceBadge,
  StatusDotLine,
  type StatusTone,
  formatShortDate,
  resolveConnectorBrandKey,
  scopeLabel,
} from "@/features/capabilities/ExtensionChrome";
import { HttpCredentialWizardModal } from "@/features/capabilities/HttpCredentialWizardModal";
import type { PanelScopeContext } from "@/features/capabilities/SkillsPanel";
import {
  type AuthSession,
  type ConnectorBundleItem,
  type ConnectorCatalogTemplateItem,
  type ConnectorDefinitionItem,
  type ConnectorInstallationItem,
  connectorsApi,
} from "@/lib/api";
import { cn } from "@/lib/utils";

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

function transportLabel(transport: ConnectorDefinitionItem["transport"]): string {
  if (transport === "smtp") return "SMTP 邮件";
  if (transport === "streamable_http") return "Streamable HTTP MCP";
  if (transport === "http_api") return "HTTP / REST API";
  if (transport === "http_session") return "Chrome 登录态";
  return "本地 Stdio MCP";
}

function endpointHost(raw?: string | null): string | null {
  if (!raw) return null;
  try {
    const parsed = new URL(raw);
    return parsed.host || raw;
  } catch {
    return raw;
  }
}

export function deriveConnectorStatus(bundle: ConnectorBundleItem): {
  tone: StatusTone;
  label: string;
  needsAuth: boolean;
  connected: boolean;
} {
  const { installation: inst, definition: defn, my_connection: conn } = bundle;
  const connected = Boolean(conn && conn.status === "active" && !conn.revoked_at);
  const authIssue = Boolean(conn && (conn.status === "expired" || conn.status === "error"));

  if (!inst.enabled) {
    return { tone: "muted", label: "已停用", needsAuth: false, connected };
  }
  if (authIssue) {
    return { tone: "warning", label: "授权失效", needsAuth: true, connected: false };
  }
  if (defn.auth_type !== "none" && !connected && inst.auth_mode !== "org_service_identity") {
    return { tone: "warning", label: "待授权", needsAuth: true, connected: false };
  }
  if (inst.last_test_status === "error") {
    return { tone: "error", label: "连接异常", needsAuth: false, connected };
  }
  if (connected) {
    return {
      tone: "connected",
      label: conn?.account_label || "已连接",
      needsAuth: false,
      connected: true,
    };
  }
  if (inst.last_test_status === "ok" || defn.auth_type === "none" || inst.auth_mode === "org_service_identity") {
    const toolCount = inst.cached_tools.length;
    return {
      tone: "connected",
      label: toolCount > 0 ? `已就绪 · ${toolCount} 项能力` : "已启用",
      needsAuth: false,
      connected: true,
    };
  }
  return { tone: "muted", label: "已添加", needsAuth: false, connected: false };
}

export interface ConnectModalResult {
  feedback: string;
  tone: "success" | "neutral" | "error";
  changed: boolean;
}

export function ConnectorConnectModal({
  session,
  scopeContext,
  template,
  existingDefinition,
  resolve,
  dismiss,
}: {
  session: AuthSession;
  scopeContext?: PanelScopeContext;
  template?: ConnectorCatalogTemplateItem | null;
  existingDefinition?: ConnectorDefinitionItem | null;
} & ModalComponentProps<ConnectModalResult>) {
  const lockedScope = scopeContext?.scopeType;
  const effectiveProjectId = lockedScope === "project" ? (scopeContext?.projectId ?? null) : null;

  const isExistingDef = Boolean(existingDefinition);
  const [scope, setScope] = useState<"personal" | "project" | "organization">(
    lockedScope ?? existingDefinition?.scope ?? "personal",
  );
  const [slug, setSlug] = useState(template?.slug ?? existingDefinition?.slug ?? "");
  const [displayName, setDisplayName] = useState(template?.display_name ?? existingDefinition?.display_name ?? "");
  const [description, setDescription] = useState(template?.description ?? existingDefinition?.description ?? "");
  const [transport, setTransport] = useState<ConnectorDefinitionItem["transport"]>(
    existingDefinition?.transport ?? template?.transport ?? "streamable_http",
  );
  const [endpointUrl, setEndpointUrl] = useState(
    existingDefinition?.endpoint_url ?? template?.endpoint_url ?? "",
  );
  const [stdioCommand, setStdioCommand] = useState(existingDefinition?.stdio_command ?? "");
  const [stdioArgsText, setStdioArgsText] = useState((existingDefinition?.stdio_args ?? []).join(" "));
  const [authType, setAuthType] = useState<ConnectorDefinitionItem["auth_type"]>(
    existingDefinition?.auth_type ?? template?.auth_type ?? "bearer",
  );
  const [apiKeyHeader, setApiKeyHeader] = useState(existingDefinition?.api_key_header ?? "X-API-Key");
  const [oauthAuthUrl, setOauthAuthUrl] = useState("");
  const [oauthTokenUrl, setOauthTokenUrl] = useState("");
  const [oauthClientId, setOauthClientId] = useState("");
  const [oauthScopes, setOauthScopes] = useState("");
  const [accountLabel, setAccountLabel] = useState("");
  const [secretToken, setSecretToken] = useState("");
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const effectiveScope = lockedScope ?? scope;
  const brandKey =
    template?.brand_key ??
    resolveConnectorBrandKey(slug || displayName, displayName || "MCP", transport);

  const endpointEditable = !isExistingDef && (template ? template.endpoint_editable : true);
  const showOAuthFields = !isExistingDef && authType === "oauth";

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const api = connectorsApi(session);
      const effectiveAuthType: ConnectorDefinitionItem["auth_type"] =
        transport === "smtp"
          ? "api_key"
          : template?.slug === "github_api" && authType === "bearer" && !secretToken.trim()
            ? "none"
            : authType;

      let defId = existingDefinition?.definition_id;
      if (!defId) {
        const oauthConfig =
          effectiveAuthType === "oauth"
            ? {
                authorize_url: oauthAuthUrl.trim(),
                token_url: oauthTokenUrl.trim(),
                client_id: oauthClientId.trim(),
                scopes: oauthScopes
                  .split(/[\s,]+/)
                  .map((s) => s.trim())
                  .filter(Boolean),
              }
            : {};
        const createdDef = await api.createDefinition({
          scope: effectiveScope,
          project_id: effectiveProjectId,
          slug: slug.trim() || autoSlug(displayName.trim()),
          display_name: displayName.trim(),
          description: description.trim(),
          transport,
          endpoint_url:
            transport === "streamable_http" || transport === "http_api" || transport === "smtp"
              ? endpointUrl.trim()
              : null,
          stdio_command: transport === "stdio" ? stdioCommand.trim() : null,
          stdio_args:
            transport === "stdio" && stdioArgsText.trim()
              ? stdioArgsText.trim().split(/\s+/)
              : [],
          auth_type: effectiveAuthType,
          api_key_header: apiKeyHeader.trim() || "X-API-Key",
          oauth_config: oauthConfig,
        });
        defId = createdDef.definition_id;
      }

      const authMode: ConnectorInstallationItem["auth_mode"] =
        effectiveAuthType === "none"
          ? "none"
          : effectiveAuthType === "oauth"
            ? "member_oauth"
            : effectiveScope === "organization" || effectiveScope === "project"
              ? "member_personal"
              : "personal_secret";

      const inst = await api.createInstallation({
        definition_id: defId,
        scope: effectiveScope,
        project_id: effectiveProjectId,
        auth_mode: authMode,
      });

      const hasCredentialInput =
        secretToken.trim().length > 0 &&
        effectiveAuthType !== "none" &&
        effectiveAuthType !== "oauth";

      if (hasCredentialInput) {
        if (transport === "smtp" || effectiveAuthType === "basic") {
          await api.connectPersonal(inst.installation_id, {
            secret_payload: {
              username: accountLabel.trim(),
              password: secretToken.trim(),
            },
            account_label: accountLabel.trim() || (transport === "smtp" ? "邮箱账户" : "Basic 账户"),
          });
        } else {
          const keyField = effectiveAuthType === "api_key" ? "api_key" : "token";
          await api.connectPersonal(inst.installation_id, {
            secret_payload: { [keyField]: secretToken.trim() },
            account_label: accountLabel.trim() || "个人账户",
          });
        }
      }

      // Auto-verify live connectivity for HTTP/SMTP when ready.
      let feedback = "已添加服务，任务需要时会自动按需调用";
      let tone: "success" | "neutral" | "error" = "success";
      const shouldAutoTest =
        ((transport === "streamable_http" || transport === "http_api") &&
          (effectiveAuthType === "none" || hasCredentialInput)) ||
        (transport === "smtp" && accountLabel.trim().length > 0 && hasCredentialInput);

      if (shouldAutoTest) {
        try {
          const t = await api.testInstallation(inst.installation_id);
          if (t.ok) {
            feedback = `已连接「${displayName.trim()}」，发现 ${t.tool_count ?? t.tools.length} 项可用能力`;
            tone = "success";
          } else {
            feedback = `已添加「${displayName.trim()}」（测试未通过：${t.error || "请检查配置"}）`;
            tone = "error";
          }
        } catch {
          feedback = `已添加「${displayName.trim()}」（暂未连通，可在详情页重新测试）`;
          tone = "neutral";
        }
      } else if (effectiveAuthType === "oauth") {
        feedback = `已添加「${displayName.trim()}」，请打开详情完成 OAuth 授权`;
        tone = "neutral";
      }

      resolve({ feedback, tone, changed: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "添加服务失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={handleSubmit} className="min-w-0 space-y-4" data-testid="connector-connect-modal">
      <div className="flex items-start gap-3 pr-8">
        <BrandIconTile brandKey={brandKey} label={displayName || "MCP"} size="lg" />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h2 className="truncate text-base font-semibold text-foreground">
              {isExistingDef ? `安装 ${existingDefinition!.display_name}` : template ? `连接 ${template.display_name}` : "添加自定义连接器"}
            </h2>
            {template?.source_badge && <SourceBadge>{template.source_badge}</SourceBadge>}
          </div>
          <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">
            {template?.description || existingDefinition?.description || "通过标准 MCP 或 SMTP 协议扩展助手能力"}
          </p>
        </div>
      </div>

      {error && (
        <div role="alert" className="flex items-center gap-2 rounded-xl border border-destructive/25 bg-destructive/[0.08] px-3 py-2 text-xs text-destructive">
          <AlertCircle className="size-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {template?.requires_policy_note && (
        <div className="rounded-xl border border-amber-500/25 bg-amber-500/[0.08] px-3 py-2 text-xs text-amber-800 dark:text-amber-300">
          {template.requires_policy_note}
        </div>
      )}

      <div className="space-y-3 rounded-xl border border-black/[0.07] bg-card p-3.5 dark:border-white/[0.08] dark:bg-white/[0.04]">
        {!isExistingDef && !template && (
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-foreground">服务名称</label>
            <input
              required
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="例如：GitHub、内部工单系统"
              className="h-9 w-full rounded-lg border border-border bg-background px-3 text-xs outline-none focus:border-foreground/40"
            />
          </div>
        )}

        {!isExistingDef && (transport === "streamable_http" || transport === "http_api" || transport === "smtp") && endpointEditable && (
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-foreground">
              {template?.endpoint_label || (transport === "smtp" ? "SMTP 服务器" : transport === "http_api" ? "接口基准地址" : "服务地址")}
            </label>
            <input
              required
              value={endpointUrl}
              onChange={(e) => setEndpointUrl(e.target.value)}
              placeholder={
                template?.endpoint_placeholder ||
                (transport === "smtp"
                  ? "smtps://smtp.163.com:465"
                  : transport === "http_api"
                    ? "https://api.example.com/v1"
                    : "https://mcp.example.com/mcp")
              }
              className="h-9 w-full rounded-lg border border-border bg-background px-3 font-mono text-xs outline-none focus:border-foreground/40"
            />
          </div>
        )}

        {!isExistingDef && transport === "smtp" && !endpointEditable && endpointUrl && (
          <div className="flex items-center justify-between rounded-lg bg-muted/50 px-3 py-2 text-xs">
            <span className="text-muted-foreground">服务器</span>
            <span className="font-mono text-[11px] text-foreground">{endpointUrl}</span>
          </div>
        )}

        {!isExistingDef && transport === "stdio" && (
          <div className="space-y-1.5">
            <label className="text-xs font-medium text-foreground">可执行命令</label>
            <input
              required
              value={stdioCommand}
              onChange={(e) => setStdioCommand(e.target.value)}
              placeholder={template?.endpoint_placeholder || "例如：mcp-server-filesystem"}
              className="h-9 w-full rounded-lg border border-border bg-background px-3 font-mono text-xs outline-none focus:border-foreground/40"
            />
          </div>
        )}

        {transport === "smtp" ? (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-foreground">{template?.account_label || "发件邮箱"}</label>
              <input
                required
                type="email"
                value={accountLabel}
                onChange={(e) => setAccountLabel(e.target.value)}
                placeholder={template?.account_placeholder || "name@163.com"}
                className="h-9 w-full rounded-lg border border-border bg-background px-3 text-xs outline-none focus:border-foreground/40"
              />
            </div>
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-foreground">{template?.credential_label || "SMTP 授权码"}</label>
              <input
                required
                type="password"
                value={secretToken}
                onChange={(e) => setSecretToken(e.target.value)}
                placeholder={template?.credential_placeholder || "加密存入凭证保险库"}
                className="h-9 w-full rounded-lg border border-border bg-background px-3 text-xs outline-none focus:border-foreground/40"
              />
            </div>
          </div>
        ) : (
          <>
            {!isExistingDef && !template && (
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">用途说明（可选）</label>
                <input
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="帮助助手识别何时调用，例如：查询内部工单状态"
                  className="h-9 w-full rounded-lg border border-border bg-background px-3 text-xs outline-none focus:border-foreground/40"
                />
              </div>
            )}

            {transport !== "stdio" && (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {!isExistingDef && (
                  <div className="space-y-1.5">
                    <label className="block text-xs font-medium text-foreground">认证方式</label>
                    <SelectMenu
                      ariaLabel="认证方式"
                      value={authType}
                      onChange={(v) => setAuthType(v as ConnectorDefinitionItem["auth_type"])}
                      className="h-9 w-full rounded-lg border-border font-normal shadow-none dark:border-white/[0.12] dark:bg-background"
                      options={[
                        { value: "bearer", label: "Bearer Token" },
                        { value: "api_key", label: "API Key" },
                        { value: "basic", label: "Basic 账号密码" },
                        { value: "none", label: "无需认证" },
                        { value: "oauth", label: "OAuth 2.0 授权" },
                      ]}
                    />
                  </div>
                )}
                {authType !== "none" && authType !== "oauth" && (
                  <div className={cn("space-y-1.5", isExistingDef && "sm:col-span-2")}>
                    <label className="block text-xs font-medium text-foreground">
                      {template?.credential_label || (authType === "api_key" ? "API Key" : "访问令牌")}
                    </label>
                    <input
                      type="password"
                      value={secretToken}
                      onChange={(e) => setSecretToken(e.target.value)}
                      placeholder={template?.credential_placeholder || "留空可稍后授权连接"}
                      className="h-9 w-full rounded-lg border border-border bg-background px-3 text-xs outline-none focus:border-foreground/40"
                    />
                  </div>
                )}
              </div>
            )}

            {showOAuthFields && (
              <div className="grid grid-cols-1 gap-2.5 border-t border-border/60 pt-3 sm:grid-cols-2">
                <input
                  required
                  value={oauthAuthUrl}
                  onChange={(e) => setOauthAuthUrl(e.target.value)}
                  placeholder="Authorize URL (https://...)"
                  className="h-8 rounded-lg border border-border bg-background px-2.5 font-mono text-xs outline-none focus:border-foreground/40"
                />
                <input
                  required
                  value={oauthTokenUrl}
                  onChange={(e) => setOauthTokenUrl(e.target.value)}
                  placeholder="Token URL (https://...)"
                  className="h-8 rounded-lg border border-border bg-background px-2.5 font-mono text-xs outline-none focus:border-foreground/40"
                />
                <input
                  required
                  value={oauthClientId}
                  onChange={(e) => setOauthClientId(e.target.value)}
                  placeholder="Client ID"
                  className="h-8 rounded-lg border border-border bg-background px-2.5 text-xs outline-none focus:border-foreground/40"
                />
                <input
                  value={oauthScopes}
                  onChange={(e) => setOauthScopes(e.target.value)}
                  placeholder="Scopes（空格分隔，可选）"
                  className="h-8 rounded-lg border border-border bg-background px-2.5 text-xs outline-none focus:border-foreground/40"
                />
              </div>
            )}
          </>
        )}

        <button
          type="button"
          onClick={() => setShowAdvanced((v) => !v)}
          className="inline-flex items-center gap-1 pt-0.5 text-[11px] text-muted-foreground transition-colors hover:text-foreground"
        >
          <ChevronDown className={cn("size-3.5 transition-transform", showAdvanced && "rotate-180")} />
          高级连接设置
        </button>

        {showAdvanced && (
          <div className="grid grid-cols-1 gap-2.5 border-t border-border/60 pt-3 sm:grid-cols-2">
            {!lockedScope && (
              <div className="space-y-1">
                <label className="block text-[11px] text-muted-foreground">安装作用域</label>
                <SelectMenu
                  ariaLabel="作用域"
                  value={scope}
                  onChange={(v) => setScope(v as "personal" | "organization")}
                  className="h-8 w-full rounded-lg border-border font-normal shadow-none dark:border-white/[0.12] dark:bg-background"
                  options={[
                    { value: "personal", label: "仅本人" },
                    { value: "organization", label: "组织共享" },
                  ]}
                />
              </div>
            )}
            {!isExistingDef && (
              <div className="space-y-1">
                <label className="block text-[11px] text-muted-foreground">连接协议</label>
                <SelectMenu
                  ariaLabel="连接协议"
                  value={transport}
                  onChange={(v) => setTransport(v as ConnectorDefinitionItem["transport"])}
                  className="h-8 w-full rounded-lg border-border font-normal shadow-none dark:border-white/[0.12] dark:bg-background"
                  options={[
                    { value: "streamable_http", label: "远程 HTTP MCP" },
                    { value: "http_api", label: "HTTP / REST API" },
                    { value: "smtp", label: "邮箱 SMTP" },
                    { value: "stdio", label: "受控本地 Stdio" },
                  ]}
                />
              </div>
            )}
            {!isExistingDef && (
              <div className="space-y-1">
                <label className="text-[11px] text-muted-foreground">自定义标识</label>
                <input
                  value={slug}
                  onChange={(e) => setSlug(e.target.value)}
                  placeholder="留空自动生成"
                  className="h-8 w-full rounded-lg border border-border bg-background px-2.5 font-mono text-xs outline-none focus:border-foreground/40"
                />
              </div>
            )}
            {transport !== "smtp" && authType !== "none" && authType !== "oauth" && (
              <div className="space-y-1">
                <label className="text-[11px] text-muted-foreground">账户备注</label>
                <input
                  value={accountLabel}
                  onChange={(e) => setAccountLabel(e.target.value)}
                  placeholder={template?.account_placeholder || "如：alice@corp"}
                  className="h-8 w-full rounded-lg border border-border bg-background px-2.5 text-xs outline-none focus:border-foreground/40"
                />
              </div>
            )}
            {!isExistingDef && authType === "api_key" && transport !== "smtp" && (
              <div className="space-y-1">
                <label className="text-[11px] text-muted-foreground">API Key 请求头</label>
                <input
                  value={apiKeyHeader}
                  onChange={(e) => setApiKeyHeader(e.target.value)}
                  placeholder="X-API-Key"
                  className="h-8 w-full rounded-lg border border-border bg-background px-2.5 font-mono text-xs outline-none focus:border-foreground/40"
                />
              </div>
            )}
            {!isExistingDef && transport === "stdio" && (
              <div className="space-y-1 sm:col-span-2">
                <label className="text-[11px] text-muted-foreground">启动参数（空格分隔）</label>
                <input
                  value={stdioArgsText}
                  onChange={(e) => setStdioArgsText(e.target.value)}
                  placeholder="例如：--read-only /workspace"
                  className="h-8 w-full rounded-lg border border-border bg-background px-2.5 font-mono text-xs outline-none focus:border-foreground/40"
                />
              </div>
            )}
          </div>
        )}
      </div>

      <div className="flex items-center justify-end gap-2">
        <button
          type="button"
          onClick={dismiss}
          className="h-8 rounded-lg px-3 text-xs text-muted-foreground transition-colors hover:bg-black/[0.05] hover:text-foreground dark:hover:bg-white/[0.08]"
        >
          取消
        </button>
        <button
          type="submit"
          disabled={busy || (!isExistingDef && !displayName.trim())}
          className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-foreground px-3.5 text-xs font-medium text-background transition-opacity hover:opacity-90 disabled:opacity-50"
        >
          {busy && <Loader2 className="size-3.5 animate-spin" />}
          {isExistingDef ? "安装服务" : "保存并连接"}
        </button>
      </div>
    </form>
  );
}

export function ConnectorDetailModal({
  session,
  bundle: initialBundle,
  canManage,
  onChanged,
  resolve,
  dismiss,
}: {
  session: AuthSession;
  bundle: ConnectorBundleItem;
  canManage: boolean;
  onChanged: () => void | Promise<void>;
} & ModalComponentProps<void>) {
  const modal = useModalHost();
  const [bundle, setBundle] = useState<ConnectorBundleItem>(initialBundle);
  const [connecting, setConnecting] = useState(false);
  const [accountLabel, setAccountLabel] = useState(initialBundle.my_connection?.account_label ?? "");
  const [connectSecret, setConnectSecret] = useState("");
  const [testing, setTesting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: "success" | "error" | "neutral"; text: string } | null>(null);
  const [showGrants, setShowGrants] = useState(false);
  const [grantPrincipalId, setGrantPrincipalId] = useState("");
  const [grantMaxCalls, setGrantMaxCalls] = useState("12");

  const { installation: inst, definition: defn, my_connection: conn } = bundle;
  const status = deriveConnectorStatus(bundle);
  const brandKey = resolveConnectorBrandKey(defn.slug, defn.display_name, defn.transport);
  const host = endpointHost(defn.endpoint_url) ?? defn.stdio_command;

  const { data: grants = [], refetch: refetchGrants } = useQuery({
    queryKey: ["connector-grants", session.tenantId, inst.installation_id],
    queryFn: () => connectorsApi(session).listGrants(inst.installation_id),
    enabled: showGrants && canManage,
  });

  const refreshBundle = async () => {
    await onChanged();
    const list = await connectorsApi(session).listInstallations();
    const updated = list.find((b) => b.installation.installation_id === inst.installation_id);
    if (updated) setBundle(updated);
  };

  const handleToggleEnabled = async (next: boolean) => {
    setBusy(true);
    setNotice(null);
    try {
      await connectorsApi(session).updateInstallation(inst.installation_id, { enabled: next });
      await refreshBundle();
      setNotice({ tone: "neutral", text: next ? "已启用该连接器" : "已停用该连接器" });
    } catch (err) {
      setNotice({ tone: "error", text: err instanceof Error ? err.message : "状态更新失败" });
    } finally {
      setBusy(false);
    }
  };

  const handleTest = async () => {
    setTesting(true);
    setNotice(null);
    try {
      const res = await connectorsApi(session).testInstallation(inst.installation_id);
      await refreshBundle();
      setNotice(
        res.ok
          ? { tone: "success", text: `连接正常，可用 ${res.tool_count ?? res.tools.length} 项能力` }
          : { tone: "error", text: `连接异常：${res.error || "请检查认证与地址"}` },
      );
    } catch (err) {
      setNotice({ tone: "error", text: err instanceof Error ? err.message : "测试失败" });
    } finally {
      setTesting(false);
    }
  };

  const handleConnectPersonal = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!connectSecret.trim()) return;
    setBusy(true);
    setNotice(null);
    try {
      const payload: Record<string, string> =
        defn.transport === "smtp" || defn.auth_type === "basic"
          ? { username: accountLabel.trim(), password: connectSecret.trim() }
          : { [defn.auth_type === "api_key" ? "api_key" : "token"]: connectSecret.trim() };
      await connectorsApi(session).connectPersonal(inst.installation_id, {
        secret_payload: payload,
        account_label: accountLabel.trim() || "个人账户",
      });
      setConnecting(false);
      setConnectSecret("");
      await refreshBundle();
      setNotice({ tone: "success", text: "账户已连接并加密保存" });
    } catch (err) {
      setNotice({ tone: "error", text: err instanceof Error ? err.message : "连接失败" });
    } finally {
      setBusy(false);
    }
  };

  const handleStartOAuth = async () => {
    setBusy(true);
    setNotice(null);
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
      setNotice({ tone: "error", text: err instanceof Error ? err.message : "OAuth 授权启动失败" });
      setBusy(false);
    }
  };

  const handleDisconnect = async () => {
    if (!conn) return;
    const ok = await modal.confirm({
      title: `断开「${defn.display_name}」账户？`,
      description: "断开后将撤销当前个人授权连接，但保留连接器定义，随时可以重新连接。",
      action: "断开连接",
      destructive: true,
    });
    if (!ok) return;
    setBusy(true);
    setNotice(null);
    try {
      await connectorsApi(session).revokeConnection(conn.connection_id);
      await refreshBundle();
      setNotice({ tone: "neutral", text: "已断开账户连接" });
    } catch (err) {
      setNotice({ tone: "error", text: err instanceof Error ? err.message : "断开失败" });
    } finally {
      setBusy(false);
    }
  };

  const handleToolPolicy = async (toolName: string, policy: string) => {
    setBusy(true);
    setNotice(null);
    try {
      const nextPolicies = { ...(inst.tool_policies ?? {}), [toolName]: policy };
      await connectorsApi(session).updateInstallation(inst.installation_id, {
        tool_policies: nextPolicies,
      });
      await refreshBundle();
    } catch (err) {
      setNotice({ tone: "error", text: err instanceof Error ? err.message : "更新工具策略失败" });
    } finally {
      setBusy(false);
    }
  };

  const handleCreateGrant = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setNotice(null);
    try {
      await connectorsApi(session).createGrant({
        installation_id: inst.installation_id,
        principal_id: grantPrincipalId.trim() || null,
        max_calls_per_run: Math.max(1, Math.min(200, Number(grantMaxCalls) || 12)),
      });
      setGrantPrincipalId("");
      await refetchGrants();
      setNotice({ tone: "success", text: "已添加访问授权" });
    } catch (err) {
      setNotice({ tone: "error", text: err instanceof Error ? err.message : "添加授权失败" });
    } finally {
      setBusy(false);
    }
  };

  const handleRevokeGrant = async (grantId: string) => {
    setBusy(true);
    try {
      await connectorsApi(session).revokeGrant(grantId);
      await refetchGrants();
    } catch (err) {
      setNotice({ tone: "error", text: err instanceof Error ? err.message : "撤销授权失败" });
    } finally {
      setBusy(false);
    }
  };

  const handleRemove = async () => {
    const ok = await modal.confirm({
      title: `移除「${defn.display_name}」？`,
      description: "移除后助手将无法再调用该连接器提供的工具，相关授权也将停止生效。",
      action: "移除服务",
      destructive: true,
    });
    if (!ok) return;
    setBusy(true);
    try {
      await connectorsApi(session).revokeInstallation(inst.installation_id);
      await onChanged();
      resolve();
    } catch (err) {
      setNotice({ tone: "error", text: err instanceof Error ? err.message : "移除失败" });
      setBusy(false);
    }
  };

  const activeGrants = grants.filter((g) => g.enabled && !g.revoked_at);

  return (
    <div className="min-w-0 space-y-4" data-testid="connector-detail-modal">
      {/* Header */}
      <div className="flex items-start justify-between gap-3 pr-10">
        <div className="flex min-w-0 items-start gap-3">
          <BrandIconTile brandKey={brandKey} label={defn.display_name} dimmed={!inst.enabled} size="lg" />
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <h2 className="truncate text-base font-semibold text-foreground">{defn.display_name}</h2>
              <SourceBadge>{scopeLabel(inst.scope)}</SourceBadge>
              <SourceBadge>{transportLabel(defn.transport)}</SourceBadge>
            </div>
            <StatusDotLine tone={status.tone} label={status.label} muted={!inst.enabled} />
          </div>
        </div>
        {canManage && (
          <Switch
            aria-label={inst.enabled ? "停用连接器" : "启用连接器"}
            checked={inst.enabled}
            disabled={busy}
            onCheckedChange={(checked) => void handleToggleEnabled(checked)}
          />
        )}
      </div>

      {defn.description && (
        <p className="text-xs leading-relaxed text-muted-foreground">{defn.description}</p>
      )}

      {notice && (
        <div
          role={notice.tone === "error" ? "alert" : "status"}
          className={cn(
            "flex items-center gap-2 rounded-xl border px-3 py-2 text-xs",
            notice.tone === "success"
              ? "border-emerald-500/25 bg-emerald-500/[0.08] text-emerald-700 dark:text-emerald-300"
              : notice.tone === "error"
                ? "border-destructive/25 bg-destructive/[0.08] text-destructive"
                : "border-black/[0.08] bg-card text-foreground dark:border-white/[0.1] dark:bg-white/[0.04]",
          )}
        >
          {notice.tone === "success" ? (
            <CheckCircle2 className="size-3.5 shrink-0" />
          ) : notice.tone === "error" ? (
            <XCircle className="size-3.5 shrink-0" />
          ) : null}
          <span className="min-w-0 break-words">{notice.text}</span>
        </div>
      )}

      {/* Connection & Account */}
      <div className="space-y-3 rounded-xl border border-black/[0.07] bg-card p-3.5 dark:border-white/[0.08] dark:bg-white/[0.04]">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <div className="text-xs font-medium text-foreground">连接与认证</div>
            <div className="mt-0.5 truncate font-mono text-[11px] text-muted-foreground">
              {host || "未指定地址"}
              {inst.last_tested_at && ` · 上次检测 ${formatShortDate(inst.last_tested_at)}`}
            </div>
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-1.5">
            <button
              type="button"
              disabled={testing}
              onClick={() => void handleTest()}
              className="inline-flex h-7 items-center gap-1 rounded-lg border border-border bg-background px-2.5 text-xs font-medium transition-colors hover:bg-muted disabled:opacity-50"
            >
              {testing ? <Loader2 className="size-3 animate-spin" /> : <Play className="size-3" />}
              测试连接
            </button>
            {defn.auth_type === "oauth" && !status.connected && (
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleStartOAuth()}
                className="inline-flex h-7 items-center gap-1 rounded-lg bg-foreground px-2.5 text-xs font-medium text-background hover:opacity-90 disabled:opacity-50"
              >
                <Link2 className="size-3" />
                {conn ? "重新授权" : "OAuth 授权"}
              </button>
            )}
            {defn.transport === "http_session" && (
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  const domains = Array.isArray(defn.oauth_config?.allowed_domains)
                    ? (defn.oauth_config.allowed_domains as string[])
                    : conn?.scopes ?? [];
                  void modal
                    .open(HttpCredentialWizardModal, {
                      session,
                      mode: "refresh_browser" as const,
                      existingCredentialId: conn?.credential_id ?? null,
                      existingInstallationId: inst.installation_id,
                      defaultDomains: domains,
                      defaultEndpointUrl: defn.endpoint_url,
                    })
                    .then(async (res) => {
                      if (res?.changed) {
                        await refreshBundle();
                        setNotice({ tone: res.testedOk ? "success" : "neutral", text: res.message });
                      }
                    });
                }}
                className="inline-flex h-7 items-center gap-1 rounded-lg bg-foreground px-2.5 text-xs font-medium text-background hover:opacity-90 disabled:opacity-50"
              >
                <RefreshCw className="size-3" />
                刷新 Chrome 登录态
              </button>
            )}
            {defn.auth_type !== "none" && defn.auth_type !== "oauth" && defn.transport !== "http_session" && (
              <button
                type="button"
                onClick={() => setConnecting((v) => !v)}
                className="inline-flex h-7 items-center gap-1 rounded-lg border border-border bg-background px-2.5 text-xs font-medium transition-colors hover:bg-muted"
              >
                <Link2 className="size-3" />
                {status.connected ? "更新凭证" : "连接账户"}
              </button>
            )}
            {conn && conn.status === "active" && !conn.revoked_at && (
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleDisconnect()}
                className="inline-flex h-7 items-center gap-1 rounded-lg border border-border px-2.5 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50"
              >
                <Unplug className="size-3" />
                断开
              </button>
            )}
          </div>
        </div>

        {inst.last_test_status === "error" && inst.last_test_error && (
          <div className="rounded-lg bg-destructive/[0.06] px-2.5 py-1.5 text-[11px] text-destructive [overflow-wrap:anywhere]">
            {inst.last_test_error}
          </div>
        )}

        {(defn.transport === "http_session" || defn.transport === "http_api") && (
          <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
            <Globe className="size-3 shrink-0" />
            <span>允许域名：</span>
            {(
              (Array.isArray(defn.oauth_config?.allowed_domains)
                ? (defn.oauth_config.allowed_domains as string[])
                : conn?.scopes ?? [])
            ).length > 0 ? (
              (Array.isArray(defn.oauth_config?.allowed_domains)
                ? (defn.oauth_config.allowed_domains as string[])
                : conn?.scopes ?? []
              ).map((dom) => (
                <span key={dom} className="rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-foreground/85">
                  {dom}
                </span>
              ))
            ) : (
              <span>{host || "默认目标域"}</span>
            )}
          </div>
        )}

        {connecting && (
          <form onSubmit={handleConnectPersonal} className="grid grid-cols-1 gap-2 border-t border-border/60 pt-3 sm:grid-cols-[1fr_1.4fr_auto]">
            <input
              value={accountLabel}
              onChange={(e) => setAccountLabel(e.target.value)}
              placeholder={defn.transport === "smtp" ? "发件邮箱账号" : defn.auth_type === "basic" ? "用户名" : "账户备注"}
              className="h-8 rounded-lg border border-border bg-background px-2.5 text-xs outline-none focus:border-foreground/40"
            />
            <input
              required
              type="password"
              value={connectSecret}
              onChange={(e) => setConnectSecret(e.target.value)}
              placeholder={defn.transport === "smtp" ? "SMTP 授权码" : defn.auth_type === "basic" ? "密码" : "输入访问令牌 / API Key"}
              className="h-8 rounded-lg border border-border bg-background px-2.5 text-xs outline-none focus:border-foreground/40"
            />
            <button
              type="submit"
              disabled={busy || !connectSecret.trim()}
              className="h-8 rounded-lg bg-foreground px-3 text-xs font-medium text-background disabled:opacity-50"
            >
              确认
            </button>
          </form>
        )}
      </div>

      {/* Capabilities / Tools */}
      <div className="space-y-2.5 rounded-xl border border-black/[0.07] bg-card p-3.5 dark:border-white/[0.08] dark:bg-white/[0.04]">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-medium text-foreground">可用能力</span>
          <span className="text-[11px] tabular-nums text-muted-foreground">
            {inst.cached_tools.length} 项
          </span>
        </div>
        {inst.cached_tools.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border/80 py-4 text-center text-[11px] text-muted-foreground">
            尚未发现工具能力，点击「测试连接」自动拉取
          </div>
        ) : (
          <div className="max-h-48 divide-y divide-border/50 overflow-y-auto pr-1">
            {inst.cached_tools.map((tool) => {
              const policyVal = inst.tool_policies?.[tool.name] ?? inst.tool_policies?.[tool.remote_name] ?? "allow";
              return (
                <div key={tool.name} className="flex items-center justify-between gap-3 py-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate font-mono text-xs font-medium text-foreground">
                        {tool.remote_name}
                      </span>
                      {tool.mutating && <SourceBadge>写入</SourceBadge>}
                    </div>
                    {tool.description && (
                      <p className="mt-0.5 line-clamp-1 text-[11px] text-muted-foreground">
                        {tool.description}
                      </p>
                    )}
                  </div>
                  {canManage && (
                    <div className="w-24 shrink-0">
                      <SelectMenu
                        ariaLabel={`${tool.remote_name} 执行策略`}
                        value={policyVal}
                        onChange={(v) => void handleToolPolicy(tool.remote_name, v)}
                        options={[
                          { value: "allow", label: "允许" },
                          { value: "deny", label: "禁用" },
                        ]}
                      />
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Scope Grants (organization / project) */}
      {canManage && inst.scope !== "personal" && (
        <div className="rounded-xl border border-black/[0.07] bg-card p-3.5 dark:border-white/[0.08] dark:bg-white/[0.04]">
          <button
            type="button"
            onClick={() => setShowGrants((v) => !v)}
            className="flex w-full items-center justify-between gap-2 text-left text-xs font-medium text-foreground"
          >
            <span className="inline-flex items-center gap-1.5">
              <ShieldCheck className="size-3.5 text-muted-foreground" />
              成员与调用配额授权
            </span>
            <ChevronDown className={cn("size-3.5 text-muted-foreground transition-transform", showGrants && "rotate-180")} />
          </button>

          {showGrants && (
            <div className="mt-3 space-y-2.5 border-t border-border/60 pt-3">
              {activeGrants.length > 0 ? (
                <div className="divide-y divide-border/50">
                  {activeGrants.map((g) => (
                    <div key={g.grant_id} className="flex items-center justify-between gap-2 py-1.5 text-xs">
                      <span className="truncate font-mono text-[11px] text-muted-foreground">
                        {g.principal_id || "全部授权成员"} · {g.max_calls_per_run} 次/轮
                      </span>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleRevokeGrant(g.grant_id)}
                        className="text-[11px] text-destructive hover:underline"
                      >
                        撤销
                      </button>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-[11px] text-muted-foreground">暂未配置额外授权规则</p>
              )}
              <form onSubmit={handleCreateGrant} className="flex flex-wrap items-center gap-2">
                <input
                  value={grantPrincipalId}
                  onChange={(e) => setGrantPrincipalId(e.target.value)}
                  placeholder="成员 ID（留空代表默认）"
                  className="h-8 min-w-[140px] flex-1 rounded-lg border border-border bg-background px-2.5 text-xs outline-none focus:border-foreground/40"
                />
                <input
                  type="number"
                  min={1}
                  max={200}
                  value={grantMaxCalls}
                  onChange={(e) => setGrantMaxCalls(e.target.value)}
                  aria-label="单轮最大调用次数"
                  className="h-8 w-20 rounded-lg border border-border bg-background px-2 text-xs outline-none focus:border-foreground/40"
                />
                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex h-8 items-center gap-1 rounded-lg border border-border bg-background px-2.5 text-xs font-medium hover:bg-muted"
                >
                  <Plus className="size-3" />
                  授权
                </button>
              </form>
            </div>
          )}
        </div>
      )}

      {/* Footer */}
      <div className="flex items-center justify-between gap-2 pt-1">
        {canManage ? (
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleRemove()}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg px-2.5 text-xs text-destructive transition-colors hover:bg-destructive/10 disabled:opacity-50"
          >
            <Trash2 className="size-3.5" />
            移除服务
          </button>
        ) : (
          <span />
        )}
        <button
          type="button"
          onClick={dismiss}
          className="h-8 rounded-lg border border-border bg-card px-3.5 text-xs font-medium text-foreground transition-colors hover:bg-muted dark:bg-white/[0.06]"
        >
          完成
        </button>
      </div>
    </div>
  );
}
