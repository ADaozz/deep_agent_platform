"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ExternalLink,
  Globe,
  KeyRound,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Webhook,
} from "lucide-react";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useModalHost } from "@/components/modal/ModalHost";
import { SelectMenu } from "@/components/ui/select-menu";
import { BrandIconTile } from "@/features/capabilities/ExtensionChrome";
import { HttpCredentialWizardModal } from "@/features/capabilities/HttpCredentialWizardModal";
import {
  type AuthSession,
  type HttpEntryKind,
  type HttpParseMode,
  type HttpPreflightResult,
  type HttpScenarioPresetItem,
  type WorkflowNodeSpec,
  connectorsApi,
} from "@/lib/api";
import { cn } from "@/lib/utils";
import { MappingFields, Section, TemplateField } from "./WorkflowFields";
import type { WorkflowVariable } from "./workflowGraph";

const HTTP_METHOD_OPTIONS = [
  { value: "GET", label: "GET" },
  { value: "POST", label: "POST" },
  { value: "PUT", label: "PUT" },
  { value: "PATCH", label: "PATCH" },
  { value: "DELETE", label: "DELETE" },
  { value: "HEAD", label: "HEAD" },
];

const HTTP_PARSE_OPTIONS: Array<{ value: HttpParseMode; label: string }> = [
  { value: "auto", label: "自动识别（JSON / 网页正文）" },
  { value: "json", label: "JSON 结构化数据" },
  { value: "html_text", label: "网页正文与标题提取" },
  { value: "raw", label: "保留原始响应文本" },
];

const HTTP_BODY_TYPE_OPTIONS = [
  { value: "none", label: "无请求体" },
  { value: "json", label: "JSON (application/json)" },
  { value: "text", label: "纯文本" },
  { value: "form", label: "表单 (x-www-form-urlencoded)" },
];

export function WorkflowHttpRequestSettings({
  session,
  spec,
  workflowVisibility = "personal",
  workflowProjectId = null,
  scopedVariables,
  urlError,
  headersError,
  onUpdateNode,
}: {
  session: AuthSession;
  spec: WorkflowNodeSpec;
  workflowVisibility?: "personal" | "project" | "tenant";
  workflowProjectId?: string | null;
  scopedVariables: WorkflowVariable[];
  urlError?: string;
  headersError?: string;
  onUpdateNode: (patch: Partial<WorkflowNodeSpec>) => void;
}) {
  const modal = useModalHost();
  const queryClient = useQueryClient();
  const [preflight, setPreflight] = useState<HttpPreflightResult | null>(null);
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState<string | null>(null);
  const [showAdvanced, setShowAdvanced] = useState(false);

  const entryKind: HttpEntryKind = spec.http_entry_kind ?? "api_request";
  const authMode = spec.http_auth_mode ?? "connector";
  const method = spec.http_method ?? "GET";
  const forbidPersonal = workflowVisibility !== "personal";

  const { data: allScenarios = [] } = useQuery({
    queryKey: ["http-scenarios", session.tenantId],
    queryFn: () => connectorsApi(session).httpScenarios(),
    staleTime: 300_000,
  });

  const visibleScenarios = useMemo(
    () => allScenarios.filter((s) => s.entry_group === entryKind),
    [allScenarios, entryKind],
  );

  const activeScenario = useMemo(
    () => allScenarios.find((s) => s.scenario_id === spec.http_scenario) ?? null,
    [allScenarios, spec.http_scenario],
  );

  const runPreflight = useCallback(
    async (opts?: {
      scenarioId?: string | null;
      targetUrl?: string | null;
      connectorId?: string | null;
      liveTest?: boolean;
      autoSelect?: boolean;
    }) => {
      setChecking(true);
      setCheckError(null);
      try {
        const res = await connectorsApi(session).httpPreflight({
          scenario_id: opts?.scenarioId !== undefined ? opts.scenarioId : (spec.http_scenario ?? null),
          target_url: opts?.targetUrl !== undefined ? opts.targetUrl : (spec.http_url ?? null),
          connector_id: opts?.connectorId !== undefined ? opts.connectorId : (spec.connector_id ?? null),
          workflow_visibility: workflowVisibility,
          project_id: workflowProjectId,
          run_live_test: opts?.liveTest ?? true,
        });
        setPreflight(res);
        // Auto-bind a newly discovered eligible connector if the node has no connector selected yet.
        if (
          (opts?.autoSelect ?? true) &&
          !(opts?.connectorId ?? spec.connector_id) &&
          res.selected_connector &&
          res.selected_connector.scope_allowed &&
          authMode === "connector"
        ) {
          onUpdateNode({ connector_id: res.selected_connector.installation_id });
        }
      } catch (err) {
        setCheckError(err instanceof Error ? err.message : "凭证预检失败");
      } finally {
        setChecking(false);
      }
    },
    [session, spec.http_scenario, spec.http_url, spec.connector_id, workflowVisibility, workflowProjectId, authMode, onUpdateNode],
  );

  // Run automatic detection & connectivity check once per node/scenario/connector selection.
  const lastAutoKeyRef = useRef<string>("");
  useEffect(() => {
    const key = `${spec.id}::${spec.http_scenario ?? ""}::${spec.connector_id ?? ""}::${workflowVisibility}`;
    if (lastAutoKeyRef.current === key) return;
    lastAutoKeyRef.current = key;
    void runPreflight({ liveTest: true, autoSelect: true });
  }, [spec.id, spec.http_scenario, spec.connector_id, workflowVisibility, runPreflight]);

  const handleSelectScenario = (preset: HttpScenarioPresetItem) => {
    const prevPreset = activeScenario;
    const shouldReplaceUrl =
      !spec.http_url?.trim() ||
      (prevPreset && spec.http_url.trim() === prevPreset.default_url_template) ||
      spec.http_url.trim() === "https://www.xiaohongshu.com/explore" ||
      spec.http_url.trim() === "https://api.github.com/repos/octocat/Hello-World";

    const nextAuthMode = preset.recommended_auth_mode === "none" ? "none" : "connector";
    const nextUrl = shouldReplaceUrl ? preset.default_url_template : (spec.http_url ?? preset.default_url_template);

    onUpdateNode({
      http_entry_kind: preset.entry_group,
      http_scenario: preset.scenario_id,
      http_auth_mode: nextAuthMode,
      http_method: (preset.default_method as WorkflowNodeSpec["http_method"]) || "GET",
      http_url: nextUrl,
      http_parse_mode: preset.default_parse_mode,
      http_expected_domains: preset.default_domains,
      connector_id: nextAuthMode === "none" ? null : null,
    });
    lastAutoKeyRef.current = `${spec.id}::${preset.scenario_id}::::${workflowVisibility}`;
    void runPreflight({
      scenarioId: preset.scenario_id,
      targetUrl: nextUrl,
      connectorId: null,
      liveTest: true,
      autoSelect: nextAuthMode === "connector",
    });
  };

  const handleOpenCredentialWizard = async (wizardMode: "auto" | "refresh_browser" | "create_browser" | "create_http_api") => {
    const selected = preflight?.selected_connector;
    const domains =
      selected?.allowed_domains?.length
        ? selected.allowed_domains
        : preflight?.target_domains?.length
          ? preflight.target_domains
          : activeScenario?.default_domains ?? [];

    const wizardScope: "personal" | "project" | "organization" =
      workflowVisibility === "tenant" ? "organization" : workflowVisibility;
    const res = await modal.open(HttpCredentialWizardModal, {
      session,
      mode: wizardMode,
      scenarioId: activeScenario?.scenario_id ?? spec.http_scenario ?? null,
      scenarioName: activeScenario?.display_name ?? null,
      defaultDomains: domains,
      defaultEndpointUrl: spec.http_url || activeScenario?.default_url_template || null,
      defaultProbeUrl: activeScenario?.default_probe_url || selected?.probe_url || null,
      defaultApiKeyHeader: activeScenario?.default_api_key_header || "X-API-Key",
      loginUrl: activeScenario?.login_url || preflight?.login_url || null,
      existingCredentialId: wizardMode === "refresh_browser" ? (selected?.credential_id ?? null) : null,
      existingInstallationId: wizardMode === "refresh_browser" ? (selected?.installation_id ?? null) : null,
      scope: wizardScope,
      projectId: workflowProjectId,
      forbidPersonal,
    });

    if (res?.changed) {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["connectors"] }),
        queryClient.invalidateQueries({ queryKey: ["credentials"] }),
      ]);
      const nextCid = res.installationId ?? spec.connector_id ?? null;
      if (nextCid) {
        onUpdateNode({ http_auth_mode: "connector", connector_id: nextCid });
        lastAutoKeyRef.current = `${spec.id}::${spec.http_scenario ?? ""}::${nextCid}::${workflowVisibility}`;
      }
      void runPreflight({ connectorId: nextCid, liveTest: true, autoSelect: false });
    }
  };

  const statusTone =
    preflight?.status === "ready"
      ? "emerald"
      : preflight?.status === "public_ready"
        ? "sky"
        : preflight?.status === "session_expired" ||
            preflight?.status === "missing_connector" ||
            preflight?.status === "missing_credential"
          ? "amber"
          : "rose";

  const selectedCand = preflight?.selected_connector ?? null;
  const candidates = preflight?.candidates ?? [];

  return (
    <div className="space-y-4" data-testid="workflow-http-settings">
      {/* Entry Group Switch */}
      <div className="grid grid-cols-2 gap-1.5 rounded-xl bg-muted/50 p-1">
        {(
          [
            { id: "web_collect", label: "网页与社媒采集", Icon: Globe },
            { id: "api_request", label: "数据接口请求", Icon: Webhook },
          ] as const
        ).map(({ id, label, Icon }) => {
          const active = entryKind === id;
          return (
            <button
              key={id}
              type="button"
              onClick={() => {
                if (active) return;
                const firstPreset = allScenarios.find((s) => s.entry_group === id);
                if (firstPreset) handleSelectScenario(firstPreset);
                else onUpdateNode({ http_entry_kind: id });
              }}
              className={cn(
                "inline-flex h-7 items-center justify-center gap-1.5 rounded-lg text-[11px] font-medium transition-colors",
                active ? "bg-background text-foreground shadow-2xs" : "text-muted-foreground hover:text-foreground",
              )}
            >
              <Icon className="size-3.5" />
              {label}
            </button>
          );
        })}
      </div>

      {/* Scenario Cards */}
      <Section title="选择采集 / 接口场景">
        <div className="grid grid-cols-2 gap-1.5">
          {visibleScenarios.map((preset) => {
            const active = spec.http_scenario === preset.scenario_id;
            return (
              <button
                key={preset.scenario_id}
                type="button"
                data-testid={`http-scenario-${preset.scenario_id}`}
                onClick={() => handleSelectScenario(preset)}
                className={cn(
                  "flex items-center gap-2 rounded-xl border px-2 py-1.5 text-left transition-colors",
                  active
                    ? "border-sky-500/60 bg-sky-500/[0.08] text-foreground"
                    : "border-border/70 bg-background text-muted-foreground hover:bg-muted/60 hover:text-foreground",
                )}
              >
                <BrandIconTile brandKey={preset.brand_key} label={preset.display_name} size="md" />
                <div className="min-w-0 flex-1">
                  <div className="truncate text-[11.5px] font-medium text-foreground">{preset.display_name}</div>
                  <div className="truncate text-[10px] text-muted-foreground">
                    {preset.recommended_auth_mode === "none"
                      ? "免凭证可用"
                      : preset.recommended_auth_mode === "browser_session"
                        ? "Chrome 登录态"
                        : "API 凭证"}
                  </div>
                </div>
              </button>
            );
          })}
        </div>
      </Section>

      {/* Credential Detection & Live Connectivity Preflight */}
      <Section
        title="凭证状态与连通性检测"
        actions={
          <button
            type="button"
            disabled={checking}
            onClick={() => void runPreflight({ liveTest: true, autoSelect: false })}
            data-testid="http-preflight-test-btn"
            className="inline-flex items-center gap-1 rounded-md border border-border bg-background px-2 py-0.5 text-[10.5px] font-medium text-foreground hover:bg-muted disabled:opacity-50"
          >
            {checking ? <Loader2 className="size-3 animate-spin" /> : <Play className="size-3" />}
            测试连接
          </button>
        }
      >
        <div className="grid grid-cols-2 gap-1.5 pb-1">
          <button
            type="button"
            onClick={() => {
              onUpdateNode({ http_auth_mode: "connector" });
              void runPreflight({ liveTest: true, autoSelect: true });
            }}
            className={cn(
              "rounded-lg border px-2 py-1 text-[11px] font-medium transition-colors",
              authMode === "connector"
                ? "border-sky-500/60 bg-sky-500/10 text-sky-700 dark:text-sky-300"
                : "border-border/70 bg-background text-muted-foreground hover:bg-muted",
            )}
          >
            使用连接器凭证
          </button>
          <button
            type="button"
            onClick={() => onUpdateNode({ http_auth_mode: "none", connector_id: null })}
            className={cn(
              "rounded-lg border px-2 py-1 text-[11px] font-medium transition-colors",
              authMode === "none"
                ? "border-sky-500/60 bg-sky-500/10 text-sky-700 dark:text-sky-300"
                : "border-border/70 bg-background text-muted-foreground hover:bg-muted",
            )}
          >
            免认证公开访问
          </button>
        </div>

        {authMode === "connector" && (
          <div className="space-y-2">
            {/* Connector Picker */}
            <div className="flex items-center gap-1.5">
              <div className="min-w-0 flex-1">
                <SelectMenu
                  ariaLabel="选择凭证连接器"
                  value={spec.connector_id ?? ""}
                  placeholder={candidates.length > 0 ? "自动或选择已有连接器…" : "暂无匹配连接器，请点击右侧添加"}
                  onChange={(cid) => {
                    onUpdateNode({ connector_id: cid || null });
                    if (cid) {
                      lastAutoKeyRef.current = `${spec.id}::${spec.http_scenario ?? ""}::${cid}::${workflowVisibility}`;
                      void runPreflight({ connectorId: cid, liveTest: true, autoSelect: false });
                    }
                  }}
                  options={candidates.map((c) => ({
                    value: c.installation_id,
                    label: `${c.transport === "http_session" ? "[Chrome] " : `[${c.scope === "organization" ? "组织" : c.scope === "project" ? "项目" : "个人"}] `}${c.display_name}${c.connection_status === "expired" ? "（已过期）" : ""}`,
                  }))}
                  className="h-8 w-full text-xs"
                />
              </div>
              <button
                type="button"
                onClick={() =>
                  void handleOpenCredentialWizard(
                    !forbidPersonal && activeScenario?.recommended_auth_mode === "browser_session"
                      ? "create_browser"
                      : "create_http_api",
                  )
                }
                data-testid="http-add-credential-btn"
                className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg border border-border bg-background px-2 text-[11px] font-medium text-foreground hover:bg-muted"
              >
                <Plus className="size-3" />
                新增
              </button>
            </div>

            {/* Live Preflight Status Card */}
            {checkError ? (
              <div className="flex items-start gap-2 rounded-xl border border-destructive/25 bg-destructive/[0.08] p-2.5 text-[11px] text-destructive">
                <AlertCircle className="mt-0.5 size-3.5 shrink-0" />
                <span>{checkError}</span>
              </div>
            ) : checking && !preflight ? (
              <div className="flex items-center gap-2 rounded-xl border border-border/70 bg-muted/30 p-2.5 text-[11px] text-muted-foreground">
                <Loader2 className="size-3.5 animate-spin" />
                <span>正在检测已有凭证并校验连通性…</span>
              </div>
            ) : preflight ? (
              <div
                data-testid="http-preflight-status-card"
                data-status={preflight.status}
                className={cn(
                  "space-y-2 rounded-xl border p-2.5 text-[11px]",
                  statusTone === "emerald"
                    ? "border-emerald-500/30 bg-emerald-500/[0.07] text-emerald-800 dark:text-emerald-300"
                    : statusTone === "sky"
                      ? "border-sky-500/30 bg-sky-500/[0.07] text-sky-800 dark:text-sky-300"
                      : statusTone === "amber"
                        ? "border-amber-500/35 bg-amber-500/[0.08] text-amber-900 dark:text-amber-300"
                        : "border-destructive/30 bg-destructive/[0.08] text-destructive",
                )}
              >
                <div className="flex items-start gap-2">
                  {statusTone === "emerald" ? (
                    <CheckCircle2 className="mt-0.5 size-3.5 shrink-0" />
                  ) : statusTone === "sky" ? (
                    <ShieldCheck className="mt-0.5 size-3.5 shrink-0" />
                  ) : (
                    <AlertCircle className="mt-0.5 size-3.5 shrink-0" />
                  )}
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="font-medium leading-snug">{preflight.message}</div>
                    {selectedCand?.browser_meta && (
                      <div className="text-[10.5px] opacity-85">
                        已托管 {selectedCand.browser_meta.cookie_count} 条 Cookie · 域名{" "}
                        {selectedCand.browser_meta.allowed_domains.join(", ")}
                      </div>
                    )}
                    {preflight.warnings.map((w, idx) => (
                      <div key={idx} className="rounded-md bg-background/60 px-2 py-1 text-[10.5px] text-foreground/85">
                        {w}
                      </div>
                    ))}
                  </div>
                </div>

                {/* Actionable Next Step Buttons */}
                {preflight.recommended_action !== "none" && (
                  <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                    {(preflight.login_url || activeScenario?.login_url) &&
                      (preflight.recommended_action === "refresh_chrome_session" ||
                        (preflight.recommended_action === "add_credential" &&
                          activeScenario?.recommended_auth_mode === "browser_session")) && (
                        <a
                          href={preflight.login_url || activeScenario?.login_url || "#"}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex h-7 items-center gap-1 rounded-lg border border-current/25 bg-background/80 px-2 text-[11px] font-medium text-foreground hover:bg-background"
                        >
                          前往站点登录
                          <ExternalLink className="size-3" />
                        </a>
                      )}

                    {preflight.recommended_action === "refresh_chrome_session" ? (
                      <button
                        type="button"
                        onClick={() => void handleOpenCredentialWizard("refresh_browser")}
                        className="inline-flex h-7 items-center gap-1 rounded-lg bg-foreground px-2.5 text-[11px] font-medium text-background hover:opacity-90"
                      >
                        <RefreshCw className="size-3" />
                        刷新 Chrome 登录态
                      </button>
                    ) : preflight.recommended_action === "add_credential" ||
                      preflight.recommended_action === "reconnect_credential" ? (
                      <button
                        type="button"
                        onClick={() =>
                          void handleOpenCredentialWizard(
                            !forbidPersonal && activeScenario?.recommended_auth_mode === "browser_session"
                              ? "create_browser"
                              : "create_http_api",
                          )
                        }
                        className="inline-flex h-7 items-center gap-1 rounded-lg bg-foreground px-2.5 text-[11px] font-medium text-background hover:opacity-90"
                      >
                        <KeyRound className="size-3" />
                        {!forbidPersonal && activeScenario?.recommended_auth_mode === "browser_session"
                          ? "同步 Chrome 登录态"
                          : "添加 / 更新凭证"}
                      </button>
                    ) : null}
                  </div>
                )}
              </div>
            ) : null}
          </div>
        )}

        {authMode === "none" && (
          <div className="flex items-center justify-between gap-2 rounded-xl border border-border/70 bg-muted/25 px-2.5 py-2 text-[11px] text-muted-foreground">
            <span>将以公开免认证方式发起请求；若目标接口限流或需要权限，可随时切回连接器凭证。</span>
            <button
              type="button"
              onClick={() => void handleOpenCredentialWizard("create_http_api")}
              className="shrink-0 font-medium text-foreground hover:underline"
            >
              添加令牌
            </button>
          </div>
        )}
      </Section>

      {/* Request Target URL & Method */}
      <div className="space-y-2.5">
        <div className="grid grid-cols-[96px_1fr] items-end gap-2">
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">请求方法</label>
            <SelectMenu
              ariaLabel="HTTP 方法"
              value={method}
              onChange={(v) =>
                onUpdateNode({
                  http_method: v as WorkflowNodeSpec["http_method"],
                  has_side_effect: ["POST", "PUT", "PATCH", "DELETE"].includes(v),
                })
              }
              options={HTTP_METHOD_OPTIONS}
              className="h-8 w-full font-mono text-xs"
            />
          </div>
          <div className="space-y-1">
            <label className="text-[11px] font-medium text-muted-foreground">结果解析方式</label>
            <SelectMenu
              ariaLabel="响应解析方式"
              value={spec.http_parse_mode ?? "auto"}
              onChange={(v) => onUpdateNode({ http_parse_mode: v as HttpParseMode })}
              options={HTTP_PARSE_OPTIONS}
              className="h-8 w-full text-xs"
            />
          </div>
        </div>

        <TemplateField
          label="目标网址 / 接口地址"
          required
          rows={2}
          value={spec.http_url ?? ""}
          onChange={(http_url) => onUpdateNode({ http_url })}
          variables={scopedVariables}
          placeholder={activeScenario?.default_url_template || "https://api.example.com/v1/items"}
          error={urlError}
        />

        {activeScenario?.spa_warning_hint && (
          <p className="rounded-lg bg-muted/40 px-2.5 py-1.5 text-[10.5px] leading-relaxed text-muted-foreground">
            {activeScenario.spa_warning_hint}
          </p>
        )}
      </div>

      {/* Collapsible Advanced HTTP Parameters */}
      <div className="rounded-xl border border-border/70 bg-muted/15 px-3 py-2">
        <button
          type="button"
          onClick={() => setShowAdvanced((v) => !v)}
          className="flex w-full items-center justify-between text-[11px] font-medium text-foreground"
        >
          <span>高级请求参数（Query / 请求头 / Body）</span>
          <ChevronDown className={cn("size-3.5 text-muted-foreground transition-transform", showAdvanced && "rotate-180")} />
        </button>

        {showAdvanced && (
          <div className="mt-3 space-y-3 border-t border-border/60 pt-3">
            <MappingFields
              title="URL 查询参数（Query Params）"
              values={spec.http_query_params ?? {}}
              variables={scopedVariables}
              onChange={(http_query_params) => onUpdateNode({ http_query_params })}
            />

            <div className="space-y-1">
              <MappingFields
                title="自定义请求头（仅限非敏感字段，严禁填写 Cookie / Authorization）"
                values={spec.http_headers ?? {}}
                variables={scopedVariables}
                stringsOnly
                onChange={(next) =>
                  onUpdateNode({
                    http_headers: Object.fromEntries(Object.entries(next).map(([k, v]) => [k, String(v ?? "")])),
                  })
                }
              />
              {headersError && <p className="text-[11px] text-destructive">{headersError}</p>}
            </div>

            {method !== "GET" && method !== "HEAD" && (
              <div className="space-y-2">
                <div className="space-y-1">
                  <label className="text-[11px] font-medium text-muted-foreground">请求体类型</label>
                  <SelectMenu
                    ariaLabel="请求体类型"
                    value={spec.http_body_type ?? "none"}
                    onChange={(v) =>
                      onUpdateNode({ http_body_type: v as NonNullable<WorkflowNodeSpec["http_body_type"]> })
                    }
                    options={HTTP_BODY_TYPE_OPTIONS}
                    className="h-8 w-full text-xs"
                  />
                </div>
                {(spec.http_body_type ?? "none") !== "none" && (
                  <TemplateField
                    label="请求体内容"
                    rows={3}
                    value={
                      typeof spec.http_body === "string"
                        ? spec.http_body
                        : spec.http_body != null
                          ? JSON.stringify(spec.http_body, null, 2)
                          : ""
                    }
                    onChange={(val) => onUpdateNode({ http_body: val })}
                    variables={scopedVariables}
                    placeholder={spec.http_body_type === "json" ? '{"keyword": "{{inputs.query}}"}' : "请求正文"}
                  />
                )}
              </div>
            )}

            <label className="flex cursor-pointer items-center justify-between gap-2 rounded-lg border border-border/70 bg-background px-2.5 py-2 text-[11px]">
              <span className="flex items-center gap-1.5 text-foreground/85">
                <ShieldAlert className="size-3.5 text-amber-500" />
                标记为写操作（试运行自动拦截，禁止盲目重试）
              </span>
              <input
                type="checkbox"
                checked={Boolean(spec.has_side_effect)}
                onChange={(e) => onUpdateNode({ has_side_effect: e.target.checked })}
                className="accent-indigo-600"
              />
            </label>
          </div>
        )}
      </div>
    </div>
  );
}
