"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Check, Clock, Plug, Save, Shield } from "lucide-react";
import React, { useMemo, useState } from "react";

import { SelectMenu } from "@/components/ui/select-menu";
import {
  connectorsApi,
  type AuthSession,
  type WorkflowDSL,
  type WorkflowItem,
  workflowsApi,
} from "@/lib/api";
import { WorkflowSchedulePanel } from "./WorkflowSchedulePanel";
import { workflowQueries } from "./workflowQueries";

interface DetectedConnectorRequirement {
  /** Internal slot or connector key written into environment_configs.connector_bindings */
  bindingKey: string;
  /** Human-readable display label derived from the workflow node or capability */
  label: string;
  /** Optional node title / source context */
  context: string;
  /** Default physical connector ID directly configured on the node (if not a slot) */
  defaultPhysicalId?: string;
}

interface ConnectorChoice {
  id: string;
  name: string;
  scopeLabel: string;
}

const SCOPE_LABELS: Record<string, string> = {
  organization: "组织",
  project: "项目",
  personal: "个人",
};

const VISIBILITY_LABELS: Record<string, string> = {
  personal: "仅个人可见",
  project: "项目成员共享",
  tenant: "组织内共享",
};

function humanizeBindingKey(rawKey: string): string {
  const clean = rawKey.replace(/^(slot|env):/i, "").trim();
  const known: Record<string, string> = {
    oa_writeback: "OA 审批结果回写",
    oa_notify: "OA 审批通知",
    email: "邮件通知服务",
    webhook: "外部回调服务",
  };
  if (known[clean.toLowerCase()]) return known[clean.toLowerCase()];
  return clean
    .split(/[_\-.]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

function detectConnectorRequirements(
  dsl: WorkflowDSL | null | undefined,
  envConfigs: Record<string, Record<string, string>>,
  connectorNameMap: Map<string, string>,
): DetectedConnectorRequirement[] {
  const map = new Map<string, DetectedConnectorRequirement>();

  for (const node of dsl?.nodes ?? []) {
    if (node.type === "tool" && node.connector_id?.trim()) {
      const key = node.connector_id.trim();
      const isLogical = key.startsWith("slot:") || key.startsWith("env:");
      if (!map.has(key)) {
        map.set(key, {
          bindingKey: key,
          label: node.title?.trim() || node.tool_name?.trim() || humanizeBindingKey(key),
          context: node.tool_name ? `工具节点 · ${node.tool_name}` : "工具调用节点",
          defaultPhysicalId: isLogical ? undefined : key,
        });
      }
    }
    if (node.type === "human_review" && Array.isArray(node.notify_channels)) {
      for (const ch of node.notify_channels) {
        if (ch.channel_type !== "connector" || !ch.connector_id?.trim()) continue;
        const key = ch.connector_id.trim();
        const isLogical = key.startsWith("slot:") || key.startsWith("env:");
        if (!map.has(key)) {
          map.set(key, {
            bindingKey: key,
            label: ch.label?.trim() || `${node.title?.trim() || "人工审批"} · 通知渠道`,
            context: `审批通知 · ${node.title?.trim() || "人工确认"}`,
            defaultPhysicalId: isLogical ? undefined : key,
          });
        }
      }
    }
  }

  // Also include any already-configured binding keys so existing setups remain editable by name
  for (const env of ["prod", "test", "debug"] as const) {
    for (const key of Object.keys(envConfigs[env] ?? {})) {
      const clean = key.trim();
      if (!clean || map.has(clean)) continue;
      map.set(clean, {
        bindingKey: clean,
        label: connectorNameMap.get(clean) || humanizeBindingKey(clean),
        context: "外部服务连接",
      });
    }
  }

  return Array.from(map.values());
}

export function WorkflowSettingsTabView({
  session,
  workflow,
  activeDsl,
  onWorkflowChanged,
}: {
  session: AuthSession;
  workflow: WorkflowItem;
  activeDsl?: WorkflowDSL | null;
  onWorkflowChanged?: () => void;
}) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [envConfigs, setEnvConfigs] = useState<Record<"debug" | "test" | "prod", Record<string, string>>>(() => {
    const raw = (workflow.environment_configs ?? {}) as Record<string, Record<string, unknown>>;
    const readMap = (env: string) => {
      const bindings = (raw[env]?.connector_bindings ?? {}) as Record<string, string>;
      return { ...bindings };
    };
    return {
      debug: readMap("debug"),
      test: readMap("test"),
      prod: readMap("prod"),
    };
  });

  // Fetch all available connectors with human-readable display names
  const installationsQuery = useQuery({
    queryKey: ["connectors-installations", session.tenantId, session.principalId],
    queryFn: () => connectorsApi(session).listInstallations(),
    staleTime: 30_000,
    retry: false,
  });

  const toolsQuery = useQuery({
    ...workflowQueries(session, workflow.workflow_id).tools,
    retry: false,
  });

  const connectorChoices = useMemo<ConnectorChoice[]>(() => {
    const byId = new Map<string, ConnectorChoice>();
    for (const bundle of installationsQuery.data ?? []) {
      const id = bundle.installation.installation_id;
      if (!id || bundle.installation.revoked_at) continue;
      byId.set(id, {
        id,
        name: bundle.definition.display_name?.trim() || bundle.definition.slug || "未命名连接器",
        scopeLabel: SCOPE_LABELS[bundle.installation.scope] ?? bundle.installation.scope,
      });
    }
    for (const tool of toolsQuery.data ?? []) {
      if (!tool.connector_id || byId.has(tool.connector_id)) continue;
      byId.set(tool.connector_id, {
        id: tool.connector_id,
        name: tool.connector_name?.trim() || "可用连接器",
        scopeLabel: SCOPE_LABELS[tool.scope ?? ""] ?? "",
      });
    }
    return Array.from(byId.values());
  }, [installationsQuery.data, toolsQuery.data]);

  const connectorNameMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const c of connectorChoices) map.set(c.id, c.name);
    return map;
  }, [connectorChoices]);

  const requirements = useMemo(
    () => detectConnectorRequirements(activeDsl ?? workflow.draft_dsl, envConfigs, connectorNameMap),
    [activeDsl, workflow.draft_dsl, envConfigs, connectorNameMap],
  );

  const buildDropdownOptions = (currentVal: string, emptyLabel: string) => {
    const opts = [
      { value: "", label: emptyLabel },
      ...connectorChoices.map((c) => ({
        value: c.id,
        label: c.scopeLabel ? `${c.name}（${c.scopeLabel}）` : c.name,
      })),
    ];
    if (currentVal && !connectorChoices.some((c) => c.id === currentVal)) {
      opts.push({
        value: currentVal,
        label: `已绑定连接器（${humanizeBindingKey(currentVal)}）`,
      });
    }
    return opts;
  };

  const setBinding = (env: "test" | "prod", bindingKey: string, connectorId: string) => {
    setSavedNotice(null);
    setErrorMsg(null);
    setEnvConfigs((prev) => {
      const nextEnv = { ...(prev[env] ?? {}) };
      if (connectorId) {
        nextEnv[bindingKey] = connectorId;
      } else {
        delete nextEnv[bindingKey];
      }
      return { ...prev, [env]: nextEnv };
    });
  };

  const handleSaveEnvBindings = async () => {
    setBusy("env");
    setSavedNotice(null);
    setErrorMsg(null);
    try {
      await workflowsApi(session).updateEnvironmentConfigs(workflow.workflow_id, {
        debug: { connector_bindings: envConfigs.debug ?? {} },
        test: { connector_bindings: envConfigs.test ?? {} },
        prod: { connector_bindings: envConfigs.prod ?? {} },
      });
      setSavedNotice("环境连接器配置已保存");
      await queryClient.invalidateQueries({ queryKey: ["workflow", session.tenantId, workflow.workflow_id] });
      onWorkflowChanged?.();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "保存环境配置失败");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div data-testid="workflow-settings-tab" className="flex min-h-0 flex-1 flex-col overflow-y-auto p-5 text-xs">
      <div className="space-y-6">
        {savedNotice && (
          <div
            role="status"
            className="flex items-center gap-2 rounded-lg border border-emerald-500/35 bg-emerald-500/[0.07] px-3.5 py-2 text-xs text-emerald-700 dark:text-emerald-300"
          >
            <Check className="size-3.5 shrink-0" />
            <span>{savedNotice}</span>
          </div>
        )}
        {errorMsg && (
          <div role="alert" className="rounded-lg border border-destructive/35 bg-destructive/10 px-3.5 py-2 text-xs text-destructive">
            {errorMsg}
          </div>
        )}

        {/* Section 1: Auto-Detected Environment Connectors (No Internal IDs or Slot Names) */}
        <section data-testid="settings-env-connectors" className="space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-sm font-semibold text-foreground">
              <Plug className="size-4 text-muted-foreground" />
              <span>环境连接器</span>
            </div>
            {requirements.length > 0 && !workflow.archived && (
              <button
                type="button"
                data-testid="settings-save-connectors-btn"
                disabled={busy === "env"}
                onClick={() => void handleSaveEnvBindings()}
                className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-lg bg-foreground px-3 text-xs font-medium text-background hover:opacity-90 disabled:opacity-50"
              >
                <Save className="size-3.5" /> 保存配置
              </button>
            )}
          </div>

          {requirements.length === 0 ? (
            <div className="rounded-xl border border-dashed border-border/75 px-4 py-6 text-center text-xs text-muted-foreground">
              当前流程未引用外部连接器，添加工具或外部通知节点后可在此按环境分别选择连接器
            </div>
          ) : (
            <div className="divide-y divide-border/60 rounded-xl border border-border/75">
              {requirements.map((req) => {
                const testVal = envConfigs.test[req.bindingKey] ?? "";
                const prodVal = envConfigs.prod[req.bindingKey] ?? req.defaultPhysicalId ?? "";
                const missingTest = !testVal;
                const sameAsProd = Boolean(testVal && prodVal && testVal === prodVal);
                return (
                  <div
                    key={req.bindingKey}
                    data-testid={`connector-req-${req.bindingKey}`}
                    className="space-y-3 p-4"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <div className="text-[13.5px] font-medium text-foreground">{req.label}</div>
                        <div className="text-xs text-muted-foreground">{req.context}</div>
                      </div>
                      {missingTest ? (
                        <span className="inline-flex items-center gap-1 rounded-md bg-amber-500/12 px-2 py-0.5 text-xs font-medium text-amber-700 dark:text-amber-300">
                          <AlertTriangle className="size-3" /> 测试环境未配置（不回退生产）
                        </span>
                      ) : sameAsProd ? (
                        <span className="inline-flex items-center gap-1 rounded-md bg-amber-500/12 px-2 py-0.5 text-xs font-medium text-amber-700 dark:text-amber-300">
                          <AlertTriangle className="size-3" /> 测试与生产相同，建议区分
                        </span>
                      ) : null}
                    </div>

                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                      <div className="space-y-1">
                        <label className="text-xs text-muted-foreground">测试环境 (TEST)</label>
                        <SelectMenu
                          ariaLabel={`${req.label} 测试环境连接器`}
                          value={testVal}
                          disabled={workflow.archived}
                          onChange={(val) => setBinding("test", req.bindingKey, val)}
                          options={buildDropdownOptions(testVal, "未配置（测试时拒绝执行）")}
                          className="h-9 w-full text-xs"
                        />
                      </div>
                      <div className="space-y-1">
                        <label className="text-xs text-muted-foreground">生产环境 (PROD)</label>
                        <SelectMenu
                          ariaLabel={`${req.label} 生产环境连接器`}
                          value={prodVal}
                          disabled={workflow.archived}
                          onChange={(val) => setBinding("prod", req.bindingKey, val)}
                          options={buildDropdownOptions(prodVal, "选择生产连接器…")}
                          className="h-9 w-full text-xs"
                        />
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>

        {/* Section 2: Schedules */}
        <section className="space-y-3 border-t border-border/60 pt-5">
          <div className="flex items-center gap-2 text-sm font-semibold text-foreground">
            <Clock className="size-4 text-muted-foreground" />
            <span>定时运行</span>
          </div>
          <WorkflowSchedulePanel
            session={session}
            workflow={workflow}
            disabled={busy !== null || workflow.archived}
            onStatus={setSavedNotice}
            onBusy={setBusy}
          />
        </section>

        {/* Section 3: Access Scope Summary */}
        <section className="space-y-2 border-t border-border/60 pt-5">
          <div className="flex items-center gap-2 text-sm font-semibold text-foreground">
            <Shield className="size-4 text-muted-foreground" />
            <span>权限范围</span>
          </div>
          <div className="flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
            <span>
              可见范围：<strong className="font-medium text-foreground">{VISIBILITY_LABELS[workflow.visibility] ?? workflow.visibility}</strong>
            </span>
            {workflow.project_name && (
              <span>
                所属项目：<strong className="font-medium text-foreground">{workflow.project_name}</strong>
              </span>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
