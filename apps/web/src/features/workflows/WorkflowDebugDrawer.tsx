"use client";

import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Loader2,
  Pencil,
  Play,
  RotateCcw,
  ShieldCheck,
  SlidersHorizontal,
  Square,
  X,
  XCircle,
} from "lucide-react";
import React, { useEffect, useMemo, useState } from "react";

import { SelectMenu } from "@/components/ui/select-menu";
import {
  type AuthSession,
  type WorkflowDSL,
  type WorkflowInputSpec,
  type WorkflowNodeRunItem,
  type WorkflowRunItem,
} from "@/lib/api";
import { parseFieldValue, serializeFieldValue, ValueField } from "./WorkflowInputs";
import { NodeExecutionDetailsSection } from "./WorkflowNodeExecution";
import { formatNodeMetricSummary, nodeDisplayLabel } from "./workflowGraph";
import { workflowQueries } from "./workflowQueries";
import {
  isActiveWorkflowRunStatus,
  isWaitingWorkflowRunStatus,
  workflowStatusMeta,
} from "./workflowRunStatus";

export interface RecentDebugInputPreset {
  id: string;
  savedAt: string;
  label: string;
  inputs: Record<string, unknown>;
}

function recentInputsStorageKey(tenantId: string, workflowId: string): string {
  return `dap.wfDebugInputs.${tenantId}.${workflowId}`;
}

function loadRecentDebugInputs(tenantId: string, workflowId: string): RecentDebugInputPreset[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(recentInputsStorageKey(tenantId, workflowId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.slice(0, 5).filter((item) => item && typeof item.inputs === "object");
  } catch {
    return [];
  }
}

function saveRecentDebugInputs(
  tenantId: string,
  workflowId: string,
  inputs: Record<string, unknown>,
): RecentDebugInputPreset[] {
  const entries = Object.entries(inputs).filter(([, v]) => v !== undefined && v !== null && v !== "");
  const summaryParts = entries.slice(0, 2).map(([k, v]) => {
    const text = typeof v === "object" ? JSON.stringify(v) : String(v);
    return `${k}: ${text.length > 18 ? `${text.slice(0, 18)}…` : text}`;
  });
  const label = summaryParts.join(" · ") || "空输入";
  const nextPreset: RecentDebugInputPreset = {
    id: `preset_${Date.now()}`,
    savedAt: new Date().toISOString(),
    label,
    inputs,
  };
  const existing = loadRecentDebugInputs(tenantId, workflowId).filter(
    (item) => JSON.stringify(item.inputs) !== JSON.stringify(inputs),
  );
  const merged = [nextPreset, ...existing].slice(0, 5);
  if (typeof window !== "undefined") {
    try {
      window.localStorage.setItem(recentInputsStorageKey(tenantId, workflowId), JSON.stringify(merged));
    } catch {
      // Ignore storage quota issues.
    }
  }
  return merged;
}

function buildInitialDraftStrings(
  fields: Record<string, WorkflowInputSpec>,
  values?: Record<string, unknown> | null,
): Record<string, string> {
  const next: Record<string, string> = {};
  for (const [key, spec] of Object.entries(fields)) {
    const val = values && Object.hasOwn(values, key) ? values[key] : spec.default;
    next[key] = serializeFieldValue(val);
  }
  return next;
}

function buildInitialJsonObject(
  fields: Record<string, WorkflowInputSpec>,
  draftStrings: Record<string, string>,
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [key, spec] of Object.entries(fields)) {
    const raw = draftStrings[key] ?? "";
    if (!raw.trim()) {
      if (spec.default !== undefined && spec.default !== null) {
        out[key] = spec.default;
      }
      continue;
    }
    try {
      const parsed = parseFieldValue(raw, spec);
      if (parsed !== undefined) out[key] = parsed;
    } catch {
      out[key] = raw;
    }
  }
  return out;
}

export interface WorkflowDebugDrawerProps {
  session: AuthSession;
  workflowId: string;
  activeDsl: WorkflowDSL;
  draftFingerprint: string;
  debugSessionId: string | null;
  debugDraftFingerprint: string | null;
  debugRunDetail: WorkflowRunItem | null;
  singleNodeResult: WorkflowNodeRunItem | null;
  selectedNodeId: string | null;
  running: boolean;
  errorMessage: string | null;
  onSelectNode: (nodeId: string) => void;
  onEditNode: (nodeId: string) => void;
  onStartDebugRun: (opts: {
    inputs: Record<string, unknown>;
    approvalStrategy: "pause" | "auto_approve" | "auto_reject";
    mockSideEffects: boolean;
  }) => Promise<void>;
  onRunSingleNode: (nodeId: string, inputs: Record<string, unknown>) => Promise<void>;
  onSelectHistoryDebugRun: (runId: string) => Promise<void>;
  onRespondDebugReview: (nodeId: string, action: "approve" | "reject", comment: string) => Promise<void>;
  onCancelDebugRun: () => Promise<void>;
  onClearResult: () => void;
  onClose: () => void;
  onDownloadFile: (fileId: string, filename?: string) => void;
}

export function WorkflowDebugDrawer({
  session,
  workflowId,
  activeDsl,
  draftFingerprint,
  debugSessionId,
  debugDraftFingerprint,
  debugRunDetail,
  singleNodeResult,
  selectedNodeId,
  running,
  errorMessage,
  onSelectNode,
  onEditNode,
  onStartDebugRun,
  onRunSingleNode,
  onSelectHistoryDebugRun,
  onRespondDebugReview,
  onCancelDebugRun,
  onClearResult,
  onClose,
  onDownloadFile,
}: WorkflowDebugDrawerProps) {
  const inputFields = useMemo(() => activeDsl.inputs ?? {}, [activeDsl.inputs]);
  const inputEntries = useMemo(() => Object.entries(inputFields), [inputFields]);

  const [inputMode, setInputMode] = useState<"form" | "json">("form");
  const [draftStrings, setDraftStrings] = useState<Record<string, string>>(() =>
    buildInitialDraftStrings(inputFields),
  );
  const [jsonText, setJsonText] = useState<string>(() =>
    JSON.stringify(buildInitialJsonObject(inputFields, buildInitialDraftStrings(inputFields)), null, 2),
  );
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [jsonError, setJsonError] = useState<string | null>(null);
  const [recentPresets, setRecentPresets] = useState<RecentDebugInputPreset[]>(() =>
    loadRecentDebugInputs(session.tenantId, workflowId),
  );
  const [recentMenuOpen, setRecentMenuOpen] = useState(false);

  // Collapsible advanced settings (closed by default to keep cognitive load low)
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [approvalStrategy, setApprovalStrategy] = useState<"pause" | "auto_approve" | "auto_reject">("pause");
  const [mockSideEffects, setMockSideEffects] = useState(true);
  const [singleNodeTargetId, setSingleNodeTargetId] = useState<string>("");
  const [approvalComment, setApprovalComment] = useState("");
  const [reviewBusy, setReviewBusy] = useState(false);
  const [inputsCollapsed, setInputsCollapsed] = useState(false);

  // Lazily fetch recent DEBUG runs ONLY while this debug drawer is actually open
  const recentDebugRunsQuery = useQuery({
    ...workflowQueries(session, workflowId).runs({ environment: "debug", limit: 6 }),
    staleTime: 10_000,
    retry: false,
  });

  // Keep newly added fields populated with defaults without overwriting user entries
  useEffect(() => {
    setDraftStrings((prev) => {
      let changed = false;
      const next = { ...prev };
      for (const [key, spec] of Object.entries(inputFields)) {
        if (!Object.hasOwn(next, key)) {
          next[key] = serializeFieldValue(spec.default);
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [inputFields]);

  const isStale = Boolean(
    debugSessionId && debugDraftFingerprint && debugDraftFingerprint !== draftFingerprint,
  );
  const isRunActive = Boolean(debugRunDetail && isActiveWorkflowRunStatus(debugRunDetail.status));

  const switchInputMode = (nextMode: "form" | "json") => {
    if (nextMode === inputMode) return;
    setJsonError(null);
    setFieldErrors({});
    if (nextMode === "json") {
      const obj = buildInitialJsonObject(inputFields, draftStrings);
      setJsonText(JSON.stringify(obj, null, 2));
      setInputMode("json");
      return;
    }
    try {
      const parsed = jsonText.trim() ? JSON.parse(jsonText) : {};
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        setDraftStrings(buildInitialDraftStrings(inputFields, parsed as Record<string, unknown>));
      }
      setInputMode("form");
    } catch {
      setJsonError("JSON 格式有误，请修正后再切换回表单视图");
    }
  };

  const applyPresetInputs = (payload: Record<string, unknown>) => {
    setDraftStrings(buildInitialDraftStrings(inputFields, payload));
    setJsonText(JSON.stringify(payload, null, 2));
    setFieldErrors({});
    setJsonError(null);
    setRecentMenuOpen(false);
  };

  const collectValidatedInputs = (allowMissingRequired: boolean): Record<string, unknown> | null => {
    setFieldErrors({});
    setJsonError(null);
    if (inputMode === "json") {
      try {
        const parsed = jsonText.trim() ? JSON.parse(jsonText) : {};
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
          setJsonError("请输入合法的 JSON 对象");
          return null;
        }
        return parsed as Record<string, unknown>;
      } catch {
        setJsonError("JSON 格式有误，请检查引号和逗号");
        return null;
      }
    }
    const errors: Record<string, string> = {};
    const values: Record<string, unknown> = {};
    for (const [key, spec] of inputEntries) {
      const raw = draftStrings[key] ?? "";
      try {
        const val = raw.trim() ? parseFieldValue(raw, spec) : spec.default;
        if (val !== undefined && val !== null && !(typeof val === "string" && !val.trim())) {
          values[key] = val;
        } else if (spec.required && !allowMissingRequired) {
          errors[key] = "此项为必填";
        }
      } catch (err) {
        errors[key] = err instanceof Error ? err.message : "格式不正确";
      }
    }
    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors);
      return null;
    }
    return values;
  };

  const handleRunClick = async () => {
    const inputs = collectValidatedInputs(false);
    if (!inputs) return;
    setRecentPresets(saveRecentDebugInputs(session.tenantId, workflowId, inputs));
    setInputsCollapsed(true);
    await onStartDebugRun({ inputs, approvalStrategy, mockSideEffects });
  };

  const handleSingleNodeClick = async (targetNodeId: string) => {
    const inputs = collectValidatedInputs(true);
    if (!inputs) return;
    setRecentPresets(saveRecentDebugInputs(session.tenantId, workflowId, inputs));
    setInputsCollapsed(true);
    await onRunSingleNode(targetNodeId, inputs);
  };

  const nodeTitleMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const n of activeDsl.nodes) {
      map.set(n.id, n.title?.trim() || nodeDisplayLabel(n));
    }
    return map;
  }, [activeDsl.nodes]);

  // Determine the node run list ordered chronologically (started first, pending last in DSL order)
  const sessionNodeRuns = useMemo<WorkflowNodeRunItem[]>(() => {
    if (singleNodeResult) return [singleNodeResult];
    const dslOrder = new Map<string, number>();
    activeDsl.nodes.forEach((n, idx) => dslOrder.set(n.id, idx));
    return [...(debugRunDetail?.nodes ?? [])].sort((a, b) => {
      const aStarted = a.started_at ? Date.parse(a.started_at) : Number.POSITIVE_INFINITY;
      const bStarted = b.started_at ? Date.parse(b.started_at) : Number.POSITIVE_INFINITY;
      if (aStarted !== bStarted) return aStarted - bStarted;
      return (dslOrder.get(a.node_id) ?? 999) - (dslOrder.get(b.node_id) ?? 999);
    });
  }, [singleNodeResult, debugRunDetail?.nodes, activeDsl.nodes]);

  const waitingNodes = useMemo(
    () =>
      isStale
        ? []
        : (debugRunDetail?.nodes ?? []).filter((n) => isWaitingWorkflowRunStatus(n.status)),
    [debugRunDetail?.nodes, isStale],
  );

  const inspectedNodeRun = useMemo<WorkflowNodeRunItem | null>(() => {
    if (sessionNodeRuns.length === 0) return null;
    if (selectedNodeId) {
      const match = sessionNodeRuns.find((n) => n.node_id === selectedNodeId);
      if (match) return match;
    }
    return (
      sessionNodeRuns.find((n) => isWaitingWorkflowRunStatus(n.status) || n.status === "FAILED") ??
      sessionNodeRuns[sessionNodeRuns.length - 1] ??
      null
    );
  }, [sessionNodeRuns, selectedNodeId]);

  const hasResult = Boolean(debugSessionId && (debugRunDetail || singleNodeResult));
  const recentDebugRuns = recentDebugRunsQuery.data ?? [];

  const runnableNodes = useMemo(
    () => activeDsl.nodes.filter((n) => n.type !== "http_request"),
    [activeDsl.nodes],
  );

  return (
    <div
      data-testid="workflow-debug-drawer"
      className="flex h-full min-h-0 flex-col bg-background text-foreground"
    >
      {/* Drawer Header */}
      <div className="flex shrink-0 items-center justify-between gap-2 border-b border-border/60 px-4 py-3">
        <div className="flex min-w-0 items-center gap-2">
          <h2 className="text-sm font-semibold text-foreground">试运行</h2>
          <span className="rounded-md bg-amber-500/12 px-1.5 py-0.5 text-[11px] font-medium text-amber-600 dark:text-amber-300">
            调试环境
          </span>
        </div>
        <button
          type="button"
          aria-label="关闭试运行面板"
          data-testid="debug-drawer-close"
          onClick={onClose}
          className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          <X className="size-4" />
        </button>
      </div>

      {/* Scrollable Body */}
      <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3.5 space-y-4">
        {/* Stale Draft Banner */}
        {isStale && (
          <div
            data-testid="debug-stale-draft-banner"
            className="flex items-center justify-between gap-2 rounded-lg border border-amber-500/35 bg-amber-500/[0.07] px-3 py-2 text-xs text-amber-700 dark:text-amber-300"
          >
            <div className="flex min-w-0 items-center gap-1.5">
              <AlertTriangle className="size-3.5 shrink-0" />
              <span className="truncate">草稿已修改，旧结果已从画布清除</span>
            </div>
            <button
              type="button"
              disabled={running}
              onClick={() => void handleRunClick()}
              className="shrink-0 cursor-pointer rounded-md bg-amber-500/20 px-2 py-1 text-xs font-medium text-amber-800 hover:bg-amber-500/30 dark:text-amber-200"
            >
              重新运行
            </button>
          </div>
        )}

        {errorMessage && (
          <div
            role="alert"
            className="rounded-lg border border-destructive/35 bg-destructive/10 px-3 py-2 text-xs text-destructive"
          >
            {errorMessage}
          </div>
        )}

        {/* Section 1: Business Input Form (Auto-Generated) */}
        <div className="space-y-2.5">
          <div className="flex items-center justify-between gap-2">
            <button
              type="button"
              onClick={() => setInputsCollapsed((v) => !v)}
              className="inline-flex cursor-pointer items-center gap-1 text-[13px] font-medium text-foreground"
            >
              {inputsCollapsed ? (
                <ChevronRight className="size-3.5 text-muted-foreground" />
              ) : (
                <ChevronDown className="size-3.5 text-muted-foreground" />
              )}
              <span>测试输入</span>
              {inputEntries.length > 0 && (
                <span className="text-xs font-normal text-muted-foreground">({inputEntries.length})</span>
              )}
            </button>

            <div className="flex items-center gap-1.5">
              {/* Recent test data picker */}
              {(recentPresets.length > 0 || recentDebugRuns.length > 0) && (
                <div className="relative">
                  <button
                    type="button"
                    data-testid="debug-recent-inputs-btn"
                    onClick={() => setRecentMenuOpen((v) => !v)}
                    className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-md border border-border/80 px-2 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                  >
                    <Clock className="size-3" />
                    <span>近期数据</span>
                  </button>
                  {recentMenuOpen && (
                    <div
                      data-testid="debug-recent-inputs-menu"
                      className="absolute right-0 top-full z-30 mt-1 w-64 rounded-xl border border-border bg-popover p-1.5 shadow-lg"
                    >
                      {recentPresets.length > 0 && (
                        <>
                          <div className="px-2 py-1 text-[11px] font-medium text-muted-foreground">
                            复用测试输入
                          </div>
                          {recentPresets.map((preset) => (
                            <button
                              key={preset.id}
                              type="button"
                              onClick={() => applyPresetInputs(preset.inputs)}
                              className="flex w-full cursor-pointer flex-col rounded-lg px-2 py-1.5 text-left text-xs hover:bg-accent"
                            >
                              <span className="truncate font-medium text-foreground">{preset.label}</span>
                              <span className="text-[11px] text-muted-foreground">
                                {new Date(preset.savedAt).toLocaleTimeString()}
                              </span>
                            </button>
                          ))}
                        </>
                      )}
                      {recentDebugRuns.length > 0 && (
                        <>
                          <div className="mt-1 border-t border-border/60 px-2 pt-1.5 pb-1 text-[11px] font-medium text-muted-foreground">
                            近期调试记录
                          </div>
                          {recentDebugRuns.map((run) => {
                            const meta = workflowStatusMeta(run.status);
                            return (
                              <button
                                key={run.workflow_run_id}
                                type="button"
                                onClick={() => {
                                  setRecentMenuOpen(false);
                                  setInputsCollapsed(true);
                                  void onSelectHistoryDebugRun(run.workflow_run_id);
                                }}
                                className="flex w-full cursor-pointer items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-xs hover:bg-accent"
                              >
                                <span className="truncate text-foreground">
                                  {new Date(run.created_at).toLocaleTimeString()}
                                </span>
                                <span className="shrink-0 text-[11px] text-muted-foreground">{meta.label}</span>
                              </button>
                            );
                          })}
                        </>
                      )}
                    </div>
                  )}
                </div>
              )}

              {/* Form / JSON toggle */}
              <div className="inline-flex rounded-lg border border-border/80 bg-muted/30 p-0.5 text-xs">
                <button
                  type="button"
                  data-testid="debug-input-mode-form"
                  onClick={() => switchInputMode("form")}
                  className={`cursor-pointer rounded-md px-2 py-0.5 transition-colors ${
                    inputMode === "form"
                      ? "bg-background font-medium text-foreground shadow-2xs"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  表单
                </button>
                <button
                  type="button"
                  data-testid="debug-input-mode-json"
                  onClick={() => switchInputMode("json")}
                  className={`cursor-pointer rounded-md px-2 py-0.5 transition-colors ${
                    inputMode === "json"
                      ? "bg-background font-medium text-foreground shadow-2xs"
                      : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  JSON
                </button>
              </div>
            </div>
          </div>

          {!inputsCollapsed && (
            <div className="space-y-3">
              {inputMode === "form" ? (
                inputEntries.length === 0 ? (
                  <div className="rounded-lg border border-dashed border-border/80 px-3 py-4 text-center text-xs text-muted-foreground">
                    此流程暂无输入字段，可直接点击下方开始试运行
                  </div>
                ) : (
                  <div data-testid="debug-business-form" className="space-y-3">
                    {inputEntries.map(([key, spec]) => {
                      const humanLabel = spec.description?.trim() || key;
                      return (
                        <div key={key} className="space-y-1">
                          <div className="flex items-baseline justify-between gap-2">
                            <label className="text-[13px] font-medium text-foreground">
                              {humanLabel}
                              {spec.required && <span className="ml-0.5 text-destructive">*</span>}
                            </label>
                            {spec.description?.trim() && spec.description.trim() !== key && (
                              <span className="font-mono text-[11px] text-muted-foreground">{key}</span>
                            )}
                          </div>
                          <ValueField
                            session={session}
                            spec={spec}
                            label={humanLabel}
                            value={draftStrings[key] ?? ""}
                            onChange={(val) => {
                              setDraftStrings((prev) => ({ ...prev, [key]: val }));
                              if (fieldErrors[key]) {
                                setFieldErrors((prev) => {
                                  const next = { ...prev };
                                  delete next[key];
                                  return next;
                                });
                              }
                            }}
                          />
                          {fieldErrors[key] && (
                            <p role="alert" className="text-xs text-destructive">
                              {fieldErrors[key]}
                            </p>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )
              ) : (
                <div className="space-y-1.5">
                  <textarea
                    data-testid="debug-inputs-json"
                    value={jsonText}
                    onChange={(e) => {
                      setJsonText(e.target.value);
                      if (jsonError) setJsonError(null);
                    }}
                    rows={8}
                    spellCheck={false}
                    className="w-full rounded-lg border border-border bg-muted/20 p-2.5 font-mono text-xs leading-relaxed text-foreground outline-none focus:border-foreground/40"
                  />
                  {jsonError && (
                    <p role="alert" className="text-xs text-destructive">
                      {jsonError}
                    </p>
                  )}
                </div>
              )}

              {/* Collapsible Advanced Settings */}
              <div className="border-t border-border/50 pt-2.5">
                <button
                  type="button"
                  data-testid="debug-advanced-toggle"
                  onClick={() => setAdvancedOpen((v) => !v)}
                  className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground"
                >
                  <SlidersHorizontal className="size-3.5" />
                  <span>高级设置</span>
                  {advancedOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
                </button>
                {advancedOpen && (
                  <div
                    data-testid="debug-advanced-section"
                    className="mt-2.5 space-y-3 rounded-lg border border-border/70 bg-muted/15 p-3 text-xs"
                  >
                    <div className="space-y-1">
                      <label className="text-muted-foreground">人工审批策略</label>
                      <SelectMenu
                        ariaLabel="人工审批策略"
                        value={approvalStrategy}
                        onChange={(v) => setApprovalStrategy(v as "pause" | "auto_approve" | "auto_reject")}
                        options={[
                          { value: "pause", label: "暂停并手动模拟审批" },
                          { value: "auto_approve", label: "自动模拟通过" },
                          { value: "auto_reject", label: "自动模拟驳回" },
                        ]}
                        className="h-8 w-full text-xs"
                      />
                    </div>
                    <label className="flex cursor-pointer items-center gap-2 text-foreground/90">
                      <input
                        type="checkbox"
                        checked={mockSideEffects}
                        onChange={(e) => setMockSideEffects(e.target.checked)}
                      />
                      <span>模拟外部写入（不调用真实生产接口）</span>
                    </label>
                    <div className="space-y-1.5 border-t border-border/60 pt-2.5">
                      <label className="text-muted-foreground">单独运行指定节点（也可右键画布节点）</label>
                      <div className="flex items-center gap-1.5">
                        <div className="min-w-0 flex-1">
                          <SelectMenu
                            ariaLabel="选择单步运行节点"
                            value={singleNodeTargetId}
                            onChange={setSingleNodeTargetId}
                            options={[
                              { value: "", label: "选择节点…" },
                              ...runnableNodes.map((n) => ({
                                value: n.id,
                                label: n.title?.trim() || nodeDisplayLabel(n),
                              })),
                            ]}
                            className="h-8 w-full text-xs"
                          />
                        </div>
                        <button
                          type="button"
                          disabled={!singleNodeTargetId || running}
                          onClick={() => singleNodeTargetId && void handleSingleNodeClick(singleNodeTargetId)}
                          className="h-8 shrink-0 cursor-pointer rounded-lg border border-border px-2.5 text-xs font-medium hover:bg-muted disabled:opacity-45"
                        >
                          单步运行
                        </button>
                      </div>
                    </div>
                    <div className="flex items-center justify-between border-t border-border/60 pt-2 text-[11px] text-muted-foreground">
                      <span>草稿快照指纹</span>
                      <span className="font-mono">#{draftFingerprint}</span>
                    </div>
                  </div>
                )}
              </div>
            </div>
          )}
        </div>

        {/* Section 2: Interactive Debug Approval (when paused in DEBUG) */}
        {waitingNodes.length > 0 && (
          <div
            data-testid="debug-pending-approval-card"
            className="space-y-2.5 rounded-xl border border-amber-500/35 bg-amber-500/[0.05] p-3"
          >
            <div className="flex items-center gap-1.5 text-[13px] font-medium text-amber-700 dark:text-amber-300">
              <ShieldCheck className="size-4" />
              <span>等待模拟审批</span>
            </div>
            <input
              type="text"
              value={approvalComment}
              onChange={(e) => setApprovalComment(e.target.value)}
              placeholder="填写模拟审批意见（可选）"
              className="w-full rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs text-foreground outline-none focus:border-foreground/40"
            />
            <div className="space-y-2">
              {waitingNodes.map((wn) => {
                const title = nodeTitleMap.get(wn.node_id) ?? wn.node_id;
                return (
                  <div
                    key={wn.node_id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-border/70 bg-background px-2.5 py-2"
                  >
                    <span className="truncate text-[13px] font-medium text-foreground">{title}</span>
                    <div className="flex shrink-0 items-center gap-1.5">
                      <button
                        type="button"
                        disabled={reviewBusy}
                        onClick={async () => {
                          setReviewBusy(true);
                          try {
                            await onRespondDebugReview(wn.node_id, "reject", approvalComment);
                            setApprovalComment("");
                          } finally {
                            setReviewBusy(false);
                          }
                        }}
                        className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-destructive/40 px-2 py-1 text-xs font-medium text-destructive hover:bg-destructive/10 disabled:opacity-50"
                      >
                        <XCircle className="size-3.5" /> 驳回
                      </button>
                      <button
                        type="button"
                        disabled={reviewBusy}
                        onClick={async () => {
                          setReviewBusy(true);
                          try {
                            await onRespondDebugReview(wn.node_id, "approve", approvalComment);
                            setApprovalComment("");
                          } finally {
                            setReviewBusy(false);
                          }
                        }}
                        className="inline-flex cursor-pointer items-center gap-1 rounded-md bg-foreground px-2 py-1 text-xs font-medium text-background hover:opacity-90 disabled:opacity-50"
                      >
                        <CheckCircle2 className="size-3.5" /> 通过
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* Section 3: Execution Result & Node Inspection */}
        {hasResult && (
          <div data-testid="debug-execution-result" className="space-y-3 border-t border-border/60 pt-3.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="text-[13px] font-semibold text-foreground">
                  {singleNodeResult ? "单步执行结果" : "执行轨迹"}
                </span>
                {debugRunDetail && (
                  <span className="rounded-md bg-muted px-2 py-0.5 text-xs font-medium text-foreground">
                    {workflowStatusMeta(debugRunDetail.status).label}
                  </span>
                )}
              </div>
              {selectedNodeId && (
                <button
                  type="button"
                  data-testid="debug-edit-selected-node-btn"
                  onClick={() => onEditNode(selectedNodeId)}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-border px-2 py-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                  <Pencil className="size-3" />
                  <span>编辑此节点</span>
                </button>
              )}
            </div>

            {/* Step Selector Pills synced with React Flow canvas clicks */}
            {sessionNodeRuns.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {sessionNodeRuns.map((nr) => {
                  const active = inspectedNodeRun?.node_id === nr.node_id;
                  const meta = workflowStatusMeta(nr.status);
                  const dotColor =
                    nr.status === "COMPLETED"
                      ? "bg-emerald-500"
                      : nr.status === "FAILED"
                        ? "bg-rose-500"
                        : isWaitingWorkflowRunStatus(nr.status)
                          ? "bg-amber-500"
                          : nr.status === "RUNNING"
                            ? "bg-sky-500"
                            : "bg-muted-foreground/40";
                  return (
                    <button
                      key={`${nr.node_id}:${nr.attempt}`}
                      type="button"
                      data-testid={`debug-step-pill-${nr.node_id}`}
                      onClick={() => onSelectNode(nr.node_id)}
                      className={`inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs transition-colors ${
                        active
                          ? "border-foreground/40 bg-muted font-medium text-foreground"
                          : "border-border/70 bg-background text-muted-foreground hover:bg-muted/50 hover:text-foreground"
                      }`}
                    >
                      <span className={`size-1.5 rounded-full ${dotColor}`} />
                      <span className="max-w-[140px] truncate">{nodeTitleMap.get(nr.node_id) ?? nr.node_id}</span>
                      <span className="sr-only">{meta.label}</span>
                    </button>
                  );
                })}
              </div>
            )}

            {/* Selected Node Input / Output / Error / Masked Logs */}
            {inspectedNodeRun ? (
              <div data-testid="debug-node-detail" className="pt-1">
                <NodeExecutionDetailsSection
                  session={session}
                  selectedRunNode={inspectedNodeRun}
                  selectedRunId={debugRunDetail?.workflow_run_id ?? singleNodeResult?.workflow_run_id ?? null}
                  metricSummary={formatNodeMetricSummary(inspectedNodeRun)}
                  onDownloadFile={onDownloadFile}
                />
              </div>
            ) : (
              <div className="py-6 text-center text-xs text-muted-foreground">
                点击左侧画布中的任意节点查看本次执行的输入、输出与脱敏日志
              </div>
            )}
          </div>
        )}
      </div>

      {/* Sticky Footer Action Row: always reachable without scrolling past long forms */}
      <div className="flex shrink-0 items-center gap-2 border-t border-border/60 bg-background px-4 py-3">
        {isRunActive ? (
          <button
            type="button"
            onClick={() => void onCancelDebugRun()}
            className="inline-flex h-9 flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-lg border border-destructive/40 bg-destructive/10 px-3 text-[13px] font-medium text-destructive hover:bg-destructive/15"
          >
            <Square className="size-3.5" />
            <span>停止试运行</span>
          </button>
        ) : (
          <button
            type="button"
            data-testid="debug-start-run-btn"
            disabled={running}
            onClick={() => void handleRunClick()}
            className="inline-flex h-9 flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-lg bg-foreground px-3 text-[13px] font-medium text-background transition-opacity hover:opacity-90 disabled:opacity-50"
          >
            {running ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3.5" />}
            <span>{hasResult ? "重新试运行" : "开始试运行"}</span>
          </button>
        )}
        {hasResult && !isRunActive && (
          <button
            type="button"
            title="清除画布状态覆盖"
            onClick={onClearResult}
            className="inline-flex h-9 shrink-0 cursor-pointer items-center gap-1 rounded-lg border border-border px-2.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <RotateCcw className="size-3.5" />
            <span>清除</span>
          </button>
        )}
      </div>
    </div>
  );
}
