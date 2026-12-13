"use client";

import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, Link2, Loader2, Play, Plug, Plus, Trash2, Unplug, XCircle } from "lucide-react";
import React, { useState } from "react";

import { SelectMenu } from "@/components/ui/select-menu";
import {
  type AuthSession,
  type ConnectorBundleItem,
  type ConnectorDefinitionItem,
  type ConnectorInstallationItem,
  connectorsApi,
} from "@/lib/api";

export function ConnectorsPanel({ session }: { session: AuthSession | null }) {
  const [creating, setCreating] = useState(false);
  const [scope, setScope] = useState<"personal" | "organization">("personal");
  const [slug, setSlug] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [description, setDescription] = useState("");
  const [transport, setTransport] = useState<ConnectorDefinitionItem["transport"]>("streamable_http");
  const [endpointUrl, setEndpointUrl] = useState("");
  const [stdioCommand, setStdioCommand] = useState("");
  const [authType, setAuthType] = useState<ConnectorDefinitionItem["auth_type"]>("bearer");
  const [authMode, setAuthMode] = useState<ConnectorInstallationItem["auth_mode"]>("personal_secret");
  const [initialToken, setInitialToken] = useState("");
  const [connectingId, setConnectingId] = useState<string | null>(null);
  const [connectToken, setConnectToken] = useState("");
  const [accountLabel, setAccountLabel] = useState("");
  const [testingId, setTestingId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);

  const { data: bundles = [], isLoading, refetch } = useQuery({
    queryKey: ["connectors", session?.tenantId],
    queryFn: () => connectorsApi(session!).listInstallations(),
    enabled: !!session,
  });

  if (!session) return <div className="py-6 text-center text-xs text-muted-foreground">请先登录</div>;

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setFeedback(null);
    try {
      const def = await connectorsApi(session).createDefinition({
        scope,
        slug: slug.trim(),
        display_name: displayName.trim(),
        description: description.trim(),
        transport,
        endpoint_url: transport === "streamable_http" ? endpointUrl.trim() : null,
        stdio_command: transport === "stdio" ? stdioCommand.trim() : null,
        auth_type: authType,
      });
      const effectiveMode: ConnectorInstallationItem["auth_mode"] =
        authType === "none" ? "none" : scope === "organization" ? "member_personal" : authMode;
      const inst = await connectorsApi(session).createInstallation({
        definition_id: def.definition_id,
        scope,
        auth_mode: effectiveMode,
      });
      if (initialToken.trim() && authType !== "none") {
        const keyField = authType === "api_key" ? "api_key" : "token";
        await connectorsApi(session).connectPersonal(inst.installation_id, {
          secret_payload: { [keyField]: initialToken.trim() },
          account_label: "个人账户",
        });
      }
      setCreating(false);
      setSlug("");
      setDisplayName("");
      setDescription("");
      setEndpointUrl("");
      setStdioCommand("");
      setInitialToken("");
      await refetch();
      setFeedback("已创建连接器（将在任务需要时由 Agent 动态按需加载）");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "创建失败");
    } finally {
      setBusy(false);
    }
  };

  const handleConnect = async (bundle: ConnectorBundleItem) => {
    if (!connectToken.trim()) return;
    setBusy(true);
    setFeedback(null);
    try {
      const keyField = bundle.definition.auth_type === "api_key" ? "api_key" : "token";
      await connectorsApi(session).connectPersonal(bundle.installation.installation_id, {
        secret_payload: { [keyField]: connectToken.trim() },
        account_label: accountLabel.trim() || "个人账户",
      });
      setConnectingId(null);
      setConnectToken("");
      setAccountLabel("");
      await refetch();
      setFeedback("个人账户已连接");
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
        res.ok ? `连接正常，已发现 ${res.tool_count ?? res.tools.length} 个工具` : `测试失败：${res.error || "连接异常"}`,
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
      setFeedback("已撤销个人连接");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "撤销失败");
    }
  };

  const handleRevokeInstall = async (installationId: string) => {
    setFeedback(null);
    try {
      await connectorsApi(session).revokeInstallation(installationId);
      await refetch();
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "撤销失败");
    }
  };

  return (
    <div className="space-y-3" data-testid="connectors-panel">
      <div className="flex items-center justify-between gap-2">
        <div className="text-xs text-muted-foreground">通用 MCP 连接器，默认不注入工具，按任务动态发现加载</div>
        <button
          type="button"
          onClick={() => setCreating((v) => !v)}
          className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-foreground px-2.5 py-1.5 text-xs font-medium text-background"
        >
          <Plus className="size-3.5" />
          {creating ? "取消" : "新增连接器"}
        </button>
      </div>

      {feedback && (
        <div className="rounded-lg border border-border bg-muted/60 px-3 py-1.5 text-xs text-foreground">
          {feedback}
        </div>
      )}

      {creating && (
        <form onSubmit={handleCreate} className="space-y-2.5 rounded-xl border border-border bg-muted/20 p-3">
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <input
              required
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              placeholder="连接器名称（如 GitHub MCP）"
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
            <input
              required
              value={slug}
              onChange={(e) => setSlug(e.target.value)}
              placeholder="标识 Slug（字母开头，如 github）"
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
          </div>
          <input
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="能力说明（用于 Agent 按需发现，如：查询工单与仓库 Issue）"
            className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
          />
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <SelectMenu
              ariaLabel="作用域"
              value={scope}
              onChange={(v) => setScope(v as "personal" | "organization")}
              options={[
                { value: "personal", label: "个人" },
                { value: "organization", label: "组织安装" },
              ]}
            />
            <SelectMenu
              ariaLabel="传输协议"
              value={transport}
              onChange={(v) => setTransport(v as ConnectorDefinitionItem["transport"])}
              options={[
                { value: "streamable_http", label: "Streamable HTTP" },
                { value: "stdio", label: "受控 Stdio" },
              ]}
            />
            <SelectMenu
              ariaLabel="认证方式"
              value={authType}
              onChange={(v) => setAuthType(v as ConnectorDefinitionItem["auth_type"])}
              options={[
                { value: "none", label: "无认证" },
                { value: "bearer", label: "Bearer Token" },
                { value: "api_key", label: "API Key" },
                { value: "oauth", label: "OAuth 2.0" },
              ]}
            />
          </div>
          {transport === "streamable_http" ? (
            <input
              required
              value={endpointUrl}
              onChange={(e) => setEndpointUrl(e.target.value)}
              placeholder="MCP Server URL（如 https://mcp.example.com/mcp）"
              className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
          ) : (
            <input
              required
              value={stdioCommand}
              onChange={(e) => setStdioCommand(e.target.value)}
              placeholder="可执行命令（仅隔离 Worker 沙箱执行）"
              className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
          )}
          {authType !== "none" && authType !== "oauth" && (
            <div className="flex items-center gap-2">
              <input
                type="password"
                value={initialToken}
                onChange={(e) => setInitialToken(e.target.value)}
                placeholder="个人 Token / API Key（可选，存入 OpenBao）"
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
          {(authType === "none" || authType === "oauth") && (
            <div className="flex justify-end">
              <button
                type="submit"
                disabled={busy}
                className="inline-flex items-center gap-1 rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-50"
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
      ) : bundles.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border py-6 text-center text-xs text-muted-foreground">
          暂无已安装连接器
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
                        {inst.scope === "organization" ? "组织" : "个人"}
                      </span>
                      <span className="rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                        {defn.transport === "stdio" ? "stdio" : "HTTP"}
                      </span>
                      {connected && (
                        <span className="rounded-md bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-600 dark:text-emerald-400">
                          已连接{conn.account_label ? ` · ${conn.account_label}` : ""}
                        </span>
                      )}
                      {inst.last_test_status === "ok" && <CheckCircle2 className="size-3.5 text-emerald-500" />}
                      {inst.last_test_status === "error" && <XCircle className="size-3.5 text-destructive" />}
                    </div>
                    <div className="mt-0.5 truncate text-[11px] text-muted-foreground">
                      {defn.slug} · {defn.endpoint_url || defn.stdio_command}
                      {inst.cached_tools.length > 0 && ` · ${inst.cached_tools.length} 个工具`}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
                    {defn.auth_type !== "none" && !connected && (
                      <button
                        type="button"
                        onClick={() => setConnectingId(connectingId === inst.installation_id ? null : inst.installation_id)}
                        className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs hover:bg-muted"
                      >
                        <Link2 className="size-3" />
                        授权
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
                    <button
                      type="button"
                      aria-label={`撤销 ${defn.display_name}`}
                      onClick={() => void handleRevokeInstall(inst.installation_id)}
                      className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-destructive"
                    >
                      <Trash2 className="size-3.5" />
                    </button>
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
                        {t.mutating ? " · 需审批" : ""}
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
                      placeholder="账户标识（如 alice@corp）"
                      className="w-36 rounded-lg border border-border bg-background px-2 py-1 text-xs outline-none focus:ring-1 focus:ring-ring"
                    />
                    <input
                      type="password"
                      value={connectToken}
                      onChange={(e) => setConnectToken(e.target.value)}
                      placeholder="输入个人 Token / API Key"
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
