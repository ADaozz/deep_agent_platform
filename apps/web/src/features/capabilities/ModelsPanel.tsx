"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, ChevronDown, Cpu, Loader2, Play, Plus, Trash2, XCircle } from "lucide-react";
import React, { useState } from "react";

import { SelectMenu } from "@/components/ui/select-menu";
import type { PanelScopeContext } from "@/features/capabilities/SkillsPanel";
import { type AuthSession, credentialsApi, modelConfigsApi } from "@/lib/api";

function autoModelId(displayName: string, modelName: string): string {
  const base = (modelName || displayName)
    .toLowerCase()
    .replace(/[^a-z0-9._-]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48);
  return `custom/${base || `model-${Date.now().toString(36)}`}`;
}

export function ModelsPanel({
  session,
  scopeContext,
}: {
  session: AuthSession | null;
  scopeContext?: PanelScopeContext;
}) {
  const queryClient = useQueryClient();
  const [creating, setCreating] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [scope, setScope] = useState<"personal" | "project" | "organization">(
    scopeContext?.scopeType ?? "personal",
  );
  const [modelId, setModelId] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [modelName, setModelName] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiFormat, setApiFormat] = useState<"chat_completions" | "responses">("chat_completions");
  const [credentialId, setCredentialId] = useState("");
  const [inlineApiKey, setInlineApiKey] = useState("");
  const [contextWindow, setContextWindow] = useState("128000");
  const [isDefault, setIsDefault] = useState(false);
  const [busy, setBusy] = useState(false);
  const [testingId, setTestingId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const effectiveScope: "personal" | "project" | "organization" = scopeContext?.scopeType ?? scope;
  const effectiveProjectId = scopeContext?.scopeType === "project" ? (scopeContext.projectId ?? null) : null;
  const canManage = scopeContext?.canManage ?? true;

  const { data: rawConfigs = [], isLoading, refetch } = useQuery({
    queryKey: ["model-configs", session?.tenantId, effectiveProjectId ?? "none"],
    queryFn: () => modelConfigsApi(session!).list(effectiveProjectId ?? undefined),
    enabled: !!session,
  });

  const configs = scopeContext
    ? rawConfigs.filter((c) => {
        if (scopeContext.scopeType === "project") {
          return c.scope === "project" && c.project_id === effectiveProjectId;
        }
        return c.scope === scopeContext.scopeType;
      })
    : rawConfigs;

  const { data: creds = [] } = useQuery({
    queryKey: ["credentials", session?.tenantId],
    queryFn: () => credentialsApi(session!).list(),
    enabled: !!session,
  });

  if (!session) return <div className="py-6 text-center text-xs text-muted-foreground">请先登录</div>;

  const activeCreds = creds.filter((c) => !c.is_revoked);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setFeedback(null);
    try {
      const resolvedModelId = modelId.trim() || autoModelId(displayName.trim(), modelName.trim());
      let boundCredId: string | null = credentialId || null;
      if (!boundCredId && inlineApiKey.trim()) {
        const createdCred = await credentialsApi(session).create({
          name: `模型密钥 · ${displayName.trim() || modelName.trim()}`,
          credential_type: "api_key",
          scope: effectiveScope,
          project_id: effectiveProjectId,
          secret_payload: { api_key: inlineApiKey.trim() },
        });
        boundCredId = createdCred.credential_id;
        await queryClient.invalidateQueries({ queryKey: ["credentials"] });
      }
      await modelConfigsApi(session).create({
        scope: effectiveScope,
        project_id: effectiveProjectId,
        model_id: resolvedModelId,
        display_name: displayName.trim() || modelName.trim(),
        model_name: modelName.trim(),
        base_url: baseUrl.trim(),
        api_format: apiFormat,
        credential_id: boundCredId,
        context_window: Number(contextWindow) || 128000,
        is_default: isDefault,
      });
      setCreating(false);
      setShowAdvanced(false);
      setModelId("");
      setDisplayName("");
      setModelName("");
      setBaseUrl("");
      setCredentialId("");
      setInlineApiKey("");
      setIsDefault(false);
      await refetch();
      await queryClient.invalidateQueries({ queryKey: ["models"] });
      setFeedback("已添加模型服务");
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "添加失败");
    } finally {
      setBusy(false);
    }
  };

  const handleTest = async (configId: string) => {
    setTestingId(configId);
    setFeedback(null);
    try {
      const res = await modelConfigsApi(session).test(configId);
      await refetch();
      setFeedback(res.ok ? `连通正常（${res.latency_ms ?? 0} ms）` : `连通失败：${res.error || "请检查配置"}`);
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "测试失败");
    } finally {
      setTestingId(null);
    }
  };

  const handleDelete = async (configId: string) => {
    setFeedback(null);
    try {
      await modelConfigsApi(session).remove(configId);
      await refetch();
      await queryClient.invalidateQueries({ queryKey: ["models"] });
    } catch (err) {
      setFeedback(err instanceof Error ? err.message : "删除失败");
    }
  };

  return (
    <div className="space-y-3" data-testid="models-panel">
      <div className="flex items-center justify-between gap-2">
        <div className="text-xs text-muted-foreground">添加自定义模型服务，密钥自动加密托管</div>
        {canManage && (
          <button
            type="button"
            onClick={() => setCreating((v) => !v)}
            className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-foreground px-2.5 py-1.5 text-xs font-medium text-background transition-opacity hover:opacity-90"
          >
            <Plus className="size-3.5" />
            {creating ? "取消" : "添加模型"}
          </button>
        )}
      </div>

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
              placeholder="模型名称（如 DeepSeek V3）"
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
            <input
              required
              value={modelName}
              onChange={(e) => setModelName(e.target.value)}
              placeholder="接口模型名（如 deepseek-chat）"
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
            <input
              required
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              placeholder="服务地址（如 https://api.openai.com/v1）"
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
            />
            <input
              type="password"
              value={inlineApiKey}
              onChange={(e) => setInlineApiKey(e.target.value)}
              placeholder="API Key（加密存储，不展示明文）"
              disabled={!!credentialId}
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring disabled:opacity-50"
            />
          </div>

          <button
            type="button"
            onClick={() => setShowAdvanced((v) => !v)}
            className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
          >
            <ChevronDown className={`size-3 transition-transform ${showAdvanced ? "rotate-180" : ""}`} />
            高级参数
          </button>

          {showAdvanced && (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {!scopeContext && (
                <SelectMenu
                  ariaLabel="作用域"
                  value={scope}
                  onChange={(v) => setScope(v as "personal" | "organization")}
                  options={[
                    { value: "personal", label: "仅本人使用" },
                    { value: "organization", label: "组织共享" },
                  ]}
                />
              )}
              <SelectMenu
                ariaLabel="绑定已有凭证"
                value={credentialId}
                onChange={setCredentialId}
                options={[
                  { value: "", label: "使用上方录入的密钥" },
                  ...activeCreds.map((c) => ({ value: c.credential_id, label: c.name })),
                ]}
              />
              <SelectMenu
                ariaLabel="接口协议"
                value={apiFormat}
                onChange={(v) => setApiFormat(v as "chat_completions" | "responses")}
                options={[
                  { value: "chat_completions", label: "Chat Completions" },
                  { value: "responses", label: "Responses API" },
                ]}
              />
              <input
                type="number"
                min={0}
                value={contextWindow}
                onChange={(e) => setContextWindow(e.target.value)}
                placeholder="上下文长度（默认 128000）"
                className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring"
              />
              <input
                value={modelId}
                onChange={(e) => setModelId(e.target.value)}
                placeholder="自定义标识（留空自动生成）"
                className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:ring-1 focus:ring-ring sm:col-span-2"
              />
            </div>
          )}

          <div className="flex items-center justify-between pt-1">
            <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-muted-foreground">
              <input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} />
              设为默认模型
            </label>
            <button
              type="submit"
              disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-lg bg-foreground px-3 py-1.5 text-xs font-medium text-background disabled:opacity-50"
            >
              {busy && <Loader2 className="size-3.5 animate-spin" />}
              保存
            </button>
          </div>
        </form>
      )}

      {isLoading ? (
        <div className="py-6 text-center text-xs text-muted-foreground">加载中...</div>
      ) : configs.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border py-6 text-center text-xs text-muted-foreground">
          暂无自定义模型（当前使用系统默认模型）
        </div>
      ) : (
        <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
          {configs.map((cfg) => (
            <div
              key={cfg.config_id}
              className="flex items-center justify-between gap-3 rounded-xl border border-border/80 px-3 py-2.5"
            >
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <Cpu className="size-3.5 shrink-0 text-muted-foreground" />
                  <span className="truncate text-sm font-medium">{cfg.display_name}</span>
                  <span className="rounded-md bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                    {cfg.scope === "organization" ? "组织" : cfg.scope === "project" ? "项目" : "个人"}
                  </span>
                  {cfg.is_default && (
                    <span className="rounded-md bg-foreground/10 px-1.5 py-0.5 text-[10px] font-medium">默认</span>
                  )}
                  {cfg.last_test_status === "ok" && <CheckCircle2 className="size-3.5 text-emerald-500" />}
                  {cfg.last_test_status === "error" && <XCircle className="size-3.5 text-destructive" />}
                </div>
                <div className="mt-0.5 truncate text-[11px] text-muted-foreground">{cfg.model_name}</div>
              </div>
              <div className="flex shrink-0 items-center gap-1">
                <button
                  type="button"
                  disabled={testingId === cfg.config_id}
                  onClick={() => void handleTest(cfg.config_id)}
                  className="inline-flex items-center gap-1 rounded-lg border border-border px-2 py-1 text-xs hover:bg-muted disabled:opacity-50"
                >
                  {testingId === cfg.config_id ? <Loader2 className="size-3 animate-spin" /> : <Play className="size-3" />}
                  测试
                </button>
                {canManage && (
                  <button
                    type="button"
                    aria-label={`删除 ${cfg.display_name}`}
                    onClick={() => void handleDelete(cfg.config_id)}
                    className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-destructive"
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
