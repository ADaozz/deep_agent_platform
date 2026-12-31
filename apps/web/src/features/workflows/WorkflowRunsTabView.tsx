"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  FileWarning,
  GitBranch,
  Loader2,
  RefreshCw,
  RotateCcw,
  Search,
  ShieldCheck,
  Square,
  X,
  XCircle,
} from "lucide-react";
import React, { useMemo, useState } from "react";

import { SelectMenu } from "@/components/ui/select-menu";
import {
  type AuthSession,
  type WorkflowApprovalTaskItem,
  type WorkflowItem,
  type WorkflowNodeRunItem,
  type WorkflowRunItem,
  type WorkflowRunListFilters,
  type WorkflowRunStatus,
  workflowsApi,
} from "@/lib/api";
import { WorkflowMiniTopology } from "./WorkflowMiniTopology";
import { NodeExecutionDetailsSection } from "./WorkflowNodeExecution";
import { formatNodeMetricSummary, nodeDisplayLabel } from "./workflowGraph";
import { workflowQueries } from "./workflowQueries";
import {
  isActiveWorkflowRunStatus,
  isWaitingWorkflowRunStatus,
  workflowStatusMeta,
} from "./workflowRunStatus";

type RunScopeFilter = "prod" | "non_prod" | "all";
type RunChannelFilter = "all" | "internal" | "external_api";

function isExternalApiRun(run: Pick<WorkflowRunItem, "trigger_type" | "execution_channel"> | null | undefined): boolean {
  if (!run) return false;
  return run.execution_channel === "external_api" || run.trigger_type === "api";
}

function runScope(run: WorkflowRunItem | null): RunScopeFilter {
  return run?.environment === "test" || run?.environment === "debug" || run?.trigger_type === "test"
    ? "non_prod" : "prod";
}

function RunStatus({ run }: { run: WorkflowRunItem }) {
  const outcome = run.status === "COMPLETED" && isExternalApiRun(run) ? run.outputs?.business_outcome : null;
  const label = outcome === "rejected" ? "已驳回" : outcome === "approved" ? "已批准" : workflowStatusMeta(run.status).label;
  return (
    <>
      <span className={`size-1.5 rounded-full ${outcome === "rejected" ? "bg-destructive" : statusDotColor(run.status)}`} />
      <span>{label}</span>
    </>
  );
}

function formatShortTime(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function formatDurationMs(start?: string | null, end?: string | null, explicitMs?: number | null): string {
  let ms = typeof explicitMs === "number" && Number.isFinite(explicitMs) ? explicitMs : null;
  if (ms === null && start) {
    const s = Date.parse(start);
    const e = end ? Date.parse(end) : Date.now();
    if (Number.isFinite(s) && Number.isFinite(e) && e >= s) ms = e - s;
  }
  if (ms === null) return "";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  const sec = ms / 1000;
  if (sec < 60) return `${sec.toFixed(1)}s`;
  const min = Math.floor(sec / 60);
  const rem = Math.round(sec % 60);
  return `${min}m ${rem}s`;
}

function statusDotColor(status: string): string {
  if (status === "COMPLETED") return "bg-emerald-500";
  if (status === "FAILED") return "bg-rose-500";
  if (status === "RUNNING") return "bg-sky-500";
  if (isWaitingWorkflowRunStatus(status as WorkflowRunStatus)) return "bg-amber-500";
  return "bg-muted-foreground/40";
}

function extractRunBusinessTitle(run: WorkflowRunItem, fallbackName: string): string {
  if (run.business_key?.trim()) return run.business_key.trim();
  const inp = run.inputs;
  if (inp && typeof inp === "object") {
    for (const k of ["title", "order_id", "subject", "name", "topic"]) {
      const val = inp[k];
      if (typeof val === "string" && val.trim()) return val.trim();
    }
  }
  return fallbackName;
}

function decisionLabel(decision?: string | null, status?: string | null): string {
  const val = (decision || status || "").toLowerCase();
  if (val === "approve" || val === "approved") return "已批准";
  if (val === "reject" || val === "rejected") return "已驳回";
  if (val === "skip" || val === "skipped") return "已跳过";
  if (val === "pending") return "待处理";
  if (val === "cancelled") return "已取消";
  return decision || status || "";
}

interface UnifiedTimelineEntry {
  key: string;
  nodeId: string;
  title: string;
  status: WorkflowRunStatus;
  nodeRun: WorkflowNodeRunItem | null;
  approvals: WorkflowApprovalTaskItem[];
  startedAt: string | null;
  completedAt: string | null;
  durationLabel: string;
  summaryText: string | null;
}

export function WorkflowRunsTabView({
  session,
  workflow,
  selectedRunId,
  selectedNodeId,
  onSelectRun,
  onSelectNode,
}: {
  session: AuthSession;
  workflow: WorkflowItem;
  selectedRunId: string | null;
  selectedNodeId: string | null;
  onSelectRun: (runId: string | null) => void;
  onSelectNode: (nodeId: string | null) => void;
}) {
  const queryClient = useQueryClient();
  const [chosenScope, setScopeFilter] = useState<RunScopeFilter | null>(null);
  const [channelFilter, setChannelFilter] = useState<RunChannelFilter>("all");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [businessKeyQuery, setBusinessKeyQuery] = useState<string>("");
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [approvalComment, setApprovalComment] = useState<string>("");
  const [techInfoOpen, setTechInfoOpen] = useState(false);
  const [topologyModalOpen, setTopologyModalOpen] = useState(false);
  const [expandedStepKey, setExpandedStepKey] = useState<string | null>(null);

  const filters = useMemo<WorkflowRunListFilters>(
    () => ({
      limit: 60,
      channel: channelFilter === "all" ? undefined : channelFilter,
      status: statusFilter === "all" ? undefined : statusFilter,
      business_key: businessKeyQuery.trim() || undefined,
    }),
    [channelFilter, statusFilter, businessKeyQuery],
  );

  const runsQuery = useQuery({
    ...workflowQueries(session, workflow.workflow_id).runs(filters),
    refetchInterval: 6000,
  });

  // Load run detail ONLY when a run is explicitly selected (never auto-switches to a newer run)
  const runDetailQuery = useQuery({
    ...workflowQueries(session, workflow.workflow_id).runDetail(selectedRunId ?? "__none__"),
    enabled: Boolean(selectedRunId),
    refetchInterval: (q) => {
      const st = q.state.data?.status;
      return st && isActiveWorkflowRunStatus(st) ? 2500 : false;
    },
  });

  const versions = workflow.versions ?? [];
  const runDetail = selectedRunId && runDetailQuery.data?.workflow_run_id === selectedRunId
    && runDetailQuery.data.workflow_id === workflow.workflow_id ? runDetailQuery.data : null;
  const scopeFilter = chosenScope ?? runScope(runDetail);
  // OA decisions arrive outside this page. Discard the previous revision's pending tasks.
  const approvalsQuery = useQuery({
    ...workflowQueries(session, workflow.workflow_id).runApprovals(selectedRunId ?? "__none__", runDetail?.revision),
    enabled: Boolean(runDetail),
    gcTime: 0,
    retry: false,
  });

  const runs = useMemo(() => {
    const raw = [...(runsQuery.data ?? [])];
    if (runDetail) {
      const index = raw.findIndex(r => r.workflow_run_id === selectedRunId);
      if (index < 0) raw.unshift(runDetail);
      else if ((runDetail.revision ?? 0) > (raw[index].revision ?? 0)) raw[index] = runDetail;
    }
    const q = businessKeyQuery.trim().toLowerCase();
    return raw.filter((r) => {
      const ext = isExternalApiRun(r);
      if (channelFilter === "external_api" && !ext) return false;
      if (channelFilter === "internal" && ext) return false;
      if (scopeFilter !== "all" && scopeFilter !== runScope(r)) return false;
      if (statusFilter !== "all" && r.status !== statusFilter) return false;
      if (
        q &&
        !(r.business_key || "").toLowerCase().includes(q) &&
        !r.workflow_run_id.toLowerCase().includes(q) &&
        !workflow.name.toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [runsQuery.data, runDetail, selectedRunId, channelFilter, scopeFilter, statusFilter, businessKeyQuery, workflow.name]);

  const hasValidSnapshot = Boolean(
    runDetail?.dsl_snapshot &&
      Array.isArray(runDetail.dsl_snapshot.nodes) &&
      runDetail.dsl_snapshot.nodes.length > 0 &&
      runDetail.snapshot_available !== false,
  );

  const nodeTitleMap = useMemo(() => {
    const map = new Map<string, string>();
    for (const n of workflow.draft_dsl?.nodes ?? []) {
      map.set(n.id, n.title?.trim() || nodeDisplayLabel(n));
    }
    for (const n of runDetail?.dsl_snapshot?.nodes ?? []) {
      map.set(n.id, n.title?.trim() || nodeDisplayLabel(n));
    }
    return map;
  }, [workflow.draft_dsl?.nodes, runDetail?.dsl_snapshot?.nodes]);

  const runNodeMap = useMemo(() => {
    const map = new Map<string, WorkflowNodeRunItem>();
    for (const nr of runDetail?.nodes ?? []) map.set(nr.node_id, nr);
    return map;
  }, [runDetail?.nodes]);

  // Merge node execution trace + approval trail into ONE chronological unified timeline
  const unifiedTimeline = useMemo<UnifiedTimelineEntry[]>(() => {
    if (!runDetail) return [];
    const approvalsByNode = new Map<string, WorkflowApprovalTaskItem[]>();
    for (const task of approvalsQuery.data ?? []) {
      const list = approvalsByNode.get(task.node_id) ?? [];
      list.push(task);
      approvalsByNode.set(task.node_id, list);
    }

    const dslOrder = new Map<string, number>();
    (runDetail.dsl_snapshot?.nodes ?? workflow.draft_dsl?.nodes ?? []).forEach((n, idx) => {
      dslOrder.set(n.id, idx);
    });

    const entries: UnifiedTimelineEntry[] = [];
    const seenNodes = new Set<string>();
    const sortedNodes = [...(runDetail.nodes ?? [])].sort((a, b) => {
      const aStarted = a.started_at ? Date.parse(a.started_at) : Number.POSITIVE_INFINITY;
      const bStarted = b.started_at ? Date.parse(b.started_at) : Number.POSITIVE_INFINITY;
      if (aStarted !== bStarted) return aStarted - bStarted;
      return (dslOrder.get(a.node_id) ?? 999) - (dslOrder.get(b.node_id) ?? 999);
    });

    for (const nr of sortedNodes) {
      seenNodes.add(nr.node_id);
      const nodeApprovals = approvalsByNode.get(nr.node_id) ?? [];
      const latestApproval = nodeApprovals[nodeApprovals.length - 1] ?? null;
      const title =
        nodeTitleMap.get(nr.node_id) ||
        latestApproval?.title?.trim() ||
        nr.node_id;

      let summaryText: string | null = null;
      if (nr.error_message) {
        summaryText = nr.error_message;
      } else if (latestApproval) {
        const who = latestApproval.decided_by_label?.trim();
        const dec = decisionLabel(latestApproval.decision, latestApproval.status);
        const note = latestApproval.comment?.trim();
        summaryText = [who, dec, note ? `「${note}」` : ""].filter(Boolean).join(" · ");
      } else if (nr.output_text?.trim()) {
        const single = nr.output_text.trim().replace(/\s+/g, " ");
        summaryText = single.length > 72 ? `${single.slice(0, 72)}…` : single;
      }

      const explicitMs =
        nr.metrics && typeof nr.metrics.duration_ms === "number" ? nr.metrics.duration_ms : null;

      entries.push({
        key: `${nr.node_id}:${nr.attempt}`,
        nodeId: nr.node_id,
        title,
        status: nr.status,
        nodeRun: nr,
        approvals: nodeApprovals,
        startedAt: nr.started_at,
        completedAt: nr.completed_at,
        durationLabel: formatDurationMs(nr.started_at, nr.completed_at, explicitMs),
        summaryText,
      });
    }

    // Include any approval task whose node isn't present in runDetail.nodes (edge case)
    for (const [nodeId, tasks] of approvalsByNode.entries()) {
      if (seenNodes.has(nodeId)) continue;
      const latest = tasks[tasks.length - 1];
      if (!latest) continue;
      entries.push({
        key: `approval:${nodeId}`,
        nodeId,
        title: nodeTitleMap.get(nodeId) || latest.title || nodeId,
        status: latest.status === "pending" ? "WAITING_APPROVAL" : "COMPLETED",
        nodeRun: null,
        approvals: tasks,
        startedAt: latest.created_at ?? null,
        completedAt: latest.decided_at ?? null,
        durationLabel: formatDurationMs(latest.created_at, latest.decided_at),
        summaryText: [
          latest.decided_by_label,
          decisionLabel(latest.decision, latest.status),
          latest.comment ? `「${latest.comment}」` : "",
        ]
          .filter(Boolean)
          .join(" · "),
      });
    }

    return entries;
  }, [runDetail, approvalsQuery.data, nodeTitleMap]);

  const effectiveExpandedKey = useMemo(() => {
    if (expandedStepKey) return expandedStepKey;
    if (selectedNodeId) {
      const match = unifiedTimeline.find((item) => item.nodeId === selectedNodeId);
      if (match) return match.key;
    }
    return null;
  }, [expandedStepKey, selectedNodeId, unifiedTimeline]);

  const waitingNodes = useMemo(
    () => (runDetail?.nodes ?? []).filter((n) => isWaitingWorkflowRunStatus(n.status)),
    [runDetail?.nodes],
  );

  const handleTaskDecision = async (nodeId: string, action: "approve" | "reject", taskId?: string | null) => {
    if (!runDetail) return;
    setBusyAction(`${nodeId}:${action}`);
    setActionError(null);
    try {
      const updated = taskId
        ? await workflowsApi(session).completeTask(taskId, {
            action,
            expected_revision: runDetail.revision,
            comment: approvalComment.trim() || undefined,
          })
        : await workflowsApi(session).respondReview(runDetail.workflow_run_id, nodeId, {
            approved: action === "approve",
            action,
            expected_revision: runDetail.revision,
            comment: approvalComment.trim() || undefined,
          });
      setApprovalComment("");
      queryClient.setQueryData(
        workflowQueries(session, workflow.workflow_id).runDetail(updated.workflow_run_id).queryKey,
        updated,
      );
      void runsQuery.refetch();
      void queryClient.invalidateQueries({ queryKey: ["attention"] });
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "提交审批失败");
    } finally {
      setBusyAction(null);
    }
  };

  const handleCancelOrRetry = async (kind: "cancel" | "retry", runId: string) => {
    setBusyAction(kind);
    setActionError(null);
    try {
      const updated =
        kind === "cancel"
          ? await workflowsApi(session).cancelRun(runId)
          : await workflowsApi(session).resumeRun(runId, {});
      queryClient.setQueryData(
        workflowQueries(session, workflow.workflow_id).runDetail(updated.workflow_run_id).queryKey,
        updated,
      );
      void runsQuery.refetch();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "操作失败");
    } finally {
      setBusyAction(null);
    }
  };

  const downloadFile = async (fileId: string, filename?: string) => {
    const res = await fetch(`/api/v1/files/${fileId}/content`, {
      headers: { Authorization: `Bearer ${session.token}`, "X-Tenant-Id": session.tenantId },
    });
    if (!res.ok) return;
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename?.trim() || fileId;
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 15_000);
  };

  const detailVersion = runDetail?.version_id
    ? versions.find((v) => v.version_id === runDetail.version_id) ?? null
    : null;
  const detailEnv = runDetail
    ? runDetail.environment ?? (runDetail.trigger_type === "test" ? "debug" : "legacy")
    : null;

  return (
    <div data-testid="workflow-runs-tab" className="flex min-h-0 flex-1 flex-col overflow-hidden bg-background">
      {/* Compact Filter Bar */}
      <div className="flex shrink-0 flex-wrap items-center gap-2.5 border-b border-border/60 px-4 py-2.5 text-xs">
        {/* Channel Isolation Switcher (Internal vs External API) */}
        <div
          role="group"
          aria-label="调用渠道筛选"
          className="inline-flex rounded-lg border border-border/80 bg-muted/30 p-0.5 text-xs"
        >
          {(
            [
              ["all", "全部渠道"],
              ["internal", "平台内"],
              ["external_api", "外部 API"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              data-testid={`runs-channel-${id}`}
              onClick={() => setChannelFilter(id)}
              className={`cursor-pointer rounded-md px-2.5 py-1 transition-colors ${
                channelFilter === id
                  ? "bg-background font-medium text-foreground shadow-2xs"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        {/* Default Production Scope Switcher */}
        <div
          role="group"
          aria-label="运行记录范围"
          className="inline-flex rounded-lg border border-border/80 bg-muted/30 p-0.5 text-xs"
        >
          {(
            [
              ["prod", "正式运行"],
              ["non_prod", "测试与调试"],
              ["all", "全部"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              data-testid={`runs-scope-${id}`}
              aria-pressed={scopeFilter === id}
              onClick={() => setScopeFilter(id)}
              className={`cursor-pointer rounded-md px-2.5 py-1 transition-colors ${
                scopeFilter === id
                  ? "bg-background font-medium text-foreground shadow-2xs"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="relative min-w-[180px] flex-1 sm:max-w-[260px]">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground" />
          <input
            type="search"
            data-testid="runs-business-key-filter"
            value={businessKeyQuery}
            onChange={(e) => setBusinessKeyQuery(e.target.value)}
            placeholder="搜索业务单号或名称…"
            className="h-8 w-full rounded-lg border border-border bg-background pr-2.5 pl-8 text-xs text-foreground outline-none focus:border-foreground/40"
          />
        </div>

        <div className="w-28">
          <SelectMenu
            ariaLabel="按状态筛选"
            value={statusFilter}
            onChange={setStatusFilter}
            options={[
              { value: "all", label: "全部状态" },
              { value: "RUNNING", label: "运行中" },
              { value: "WAITING_APPROVAL", label: "等待审批" },
              { value: "COMPLETED", label: "已完成" },
              { value: "FAILED", label: "执行失败" },
              { value: "CANCELLED", label: "已取消" },
            ]}
            className="h-8 w-full text-xs"
          />
        </div>

        <button
          type="button"
          onClick={() => {
            void runsQuery.refetch();
            if (selectedRunId) {
              void runDetailQuery.refetch();
              void approvalsQuery.refetch();
            }
          }}
          className="ml-auto inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-lg border border-border px-2.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          <RefreshCw className="size-3.5" />
          <span>刷新</span>
        </button>
      </div>

      {/* Main Split View: Left Run List + Right Instance Detail */}
      <div className="grid min-h-0 flex-1 grid-cols-1 divide-y divide-border/60 overflow-hidden lg:grid-cols-[320px_1fr] lg:divide-x lg:divide-y-0">
        {/* Left: Scannable Business Run List */}
        <div data-testid="runs-list-pane" className="min-h-0 overflow-y-auto p-2.5">
          {runsQuery.isLoading ? (
            <div className="flex items-center justify-center gap-2 py-12 text-xs text-muted-foreground">
              <Loader2 className="size-3.5 animate-spin" />
              <span>加载运行记录…</span>
            </div>
          ) : runs.length === 0 ? (
            <div className="px-4 py-12 text-center text-xs text-muted-foreground">
              {scopeFilter === "prod" ? "暂无正式运行记录，可切换到「测试与调试」查看试运行" : "暂无符合条件的运行记录"}
            </div>
          ) : (
            <div className="space-y-1">
              {runs.map((run) => {
                const selected = selectedRunId === run.workflow_run_id;
                const env = run.environment ?? (run.trigger_type === "test" ? "debug" : "legacy");
                const ver = versions.find((v) => v.version_id === run.version_id);
                const displayTitle = extractRunBusinessTitle(run, workflow.name);
                return (
                  <button
                    key={run.workflow_run_id}
                    type="button"
                    data-testid={`runs-row-${run.workflow_run_id}`}
                    aria-current={selected || undefined}
                    onClick={() => {
                      setExpandedStepKey(null);
                      setTechInfoOpen(false);
                      onSelectRun(run.workflow_run_id);
                    }}
                    className={`flex w-full cursor-pointer flex-col gap-1 rounded-xl px-3 py-2.5 text-left transition-colors ${
                      selected
                        ? "bg-muted/80 text-foreground"
                        : "text-foreground/90 hover:bg-muted/40"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-[13px] font-medium text-foreground">
                        {displayTitle}
                      </span>
                      <span className="inline-flex shrink-0 items-center gap-1.5 text-xs text-muted-foreground">
                        <RunStatus run={run} />
                      </span>
                    </div>
                    <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
                      <span className="flex min-w-0 items-center gap-1.5 truncate">
                        <span className="tabular-nums">{formatShortTime(run.created_at)}</span>
                        {ver && <span className="font-mono">v{ver.version_num}</span>}
                        {isExternalApiRun(run) && (
                          <span className="rounded bg-blue-500/12 px-1 py-0.25 font-mono text-[10px] font-medium text-blue-600 dark:text-blue-300">
                            API
                          </span>
                        )}
                        {env === "test" && (
                          <span className="rounded bg-sky-500/12 px-1 py-0.25 text-[10.5px] font-medium text-sky-600 dark:text-sky-300">
                            测试
                          </span>
                        )}
                        {env === "debug" && (
                          <span className="rounded bg-amber-500/12 px-1 py-0.25 text-[10.5px] font-medium text-amber-600 dark:text-amber-300">
                            调试
                          </span>
                        )}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* Right: Clean Single-Timeline Run Detail */}
        <div data-testid="runs-detail-pane" className="min-h-0 overflow-y-auto px-6 py-5">
          {!selectedRunId ? (
            <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
              从左侧选择一条运行记录查看执行过程与审批结果
            </div>
          ) : runDetailQuery.isLoading || !runDetail ? (
            <div className="flex items-center justify-center gap-2 py-16 text-sm text-muted-foreground">
              <Loader2 className="size-4 animate-spin" />
              <span>正在加载运行详情…</span>
            </div>
          ) : (
            <div className="mx-auto max-w-3xl space-y-5">
              {/* Header: Business Title, Single Status, Primary Actions */}
              <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border/60 pb-4">
                <div className="min-w-0 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2.5">
                    <h2 className="truncate text-base font-semibold text-foreground">
                      {extractRunBusinessTitle(runDetail, workflow.name)}
                    </h2>
                    <span className="inline-flex items-center gap-1.5 rounded-full bg-muted px-2.5 py-0.5 text-xs font-medium text-foreground">
                      <RunStatus run={runDetail} />
                    </span>
                    <span
                      data-testid="runs-detail-channel-badge"
                      className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${
                        isExternalApiRun(runDetail)
                          ? "bg-blue-500/12 text-blue-600 dark:text-blue-300"
                          : "bg-muted text-muted-foreground"
                      }`}
                    >
                      {isExternalApiRun(runDetail) ? "外部 API" : "平台内运行"}
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    {extractRunBusinessTitle(runDetail, workflow.name) !== workflow.name && (
                      <span>{workflow.name}</span>
                    )}
                    {detailEnv === "test" && <span>测试环境</span>}
                    {detailEnv === "debug" && <span>调试环境</span>}
                    <span className="tabular-nums">{new Date(runDetail.created_at).toLocaleString()}</span>
                    {detailVersion && <span className="font-mono">v{detailVersion.version_num}</span>}
                    {formatDurationMs(runDetail.started_at ?? runDetail.created_at, runDetail.completed_at) && (
                      <span className="tabular-nums">
                        耗时 {formatDurationMs(runDetail.started_at ?? runDetail.created_at, runDetail.completed_at)}
                      </span>
                    )}
                  </div>
                </div>

                <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    data-testid="runs-view-topology-btn"
                    onClick={() => setTopologyModalOpen(true)}
                    className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-lg border border-border px-2.5 text-xs font-medium text-foreground hover:bg-muted"
                  >
                    <GitBranch className="size-3.5 text-muted-foreground" />
                    <span>查看流程图</span>
                  </button>
                  {!isExternalApiRun(runDetail) && isActiveWorkflowRunStatus(runDetail.status) && (
                    <button
                      type="button"
                      disabled={busyAction !== null}
                      onClick={() => void handleCancelOrRetry("cancel", runDetail.workflow_run_id)}
                      className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg border border-destructive/40 px-2.5 text-xs font-medium text-destructive hover:bg-destructive/10 disabled:opacity-50"
                    >
                      <Square className="size-3" /> 取消
                    </button>
                  )}
                  {!isExternalApiRun(runDetail) && runDetail.status === "FAILED" && (
                    <button
                      type="button"
                      disabled={busyAction !== null}
                      onClick={() => void handleCancelOrRetry("retry", runDetail.workflow_run_id)}
                      className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg border border-border px-2.5 text-xs font-medium text-foreground hover:bg-muted disabled:opacity-50"
                    >
                      <RotateCcw className="size-3.5" /> 重试
                    </button>
                  )}
                  <button
                    type="button"
                    data-testid="runs-tech-info-toggle"
                    onClick={() => setTechInfoOpen((v) => !v)}
                    className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg px-2 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
                  >
                    <span>技术信息</span>
                    {techInfoOpen ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
                  </button>
                </div>
              </div>

              {/* Collapsible Technical Metadata (hidden by default) */}
              {techInfoOpen && (
                <dl
                  data-testid="runs-tech-info-panel"
                  className="grid grid-cols-2 gap-x-4 gap-y-2 rounded-xl border border-border/60 bg-muted/20 px-4 py-3 text-xs sm:grid-cols-3"
                >
                  <div>
                    <dt className="text-muted-foreground">实例 ID</dt>
                    <dd className="mt-0.5 truncate font-mono text-foreground">{runDetail.workflow_run_id}</dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground">运行环境</dt>
                    <dd className="mt-0.5 font-mono uppercase text-foreground">{detailEnv}</dd>
                  </div>
                  <div>
                    <dt className="text-muted-foreground">执行状态</dt>
                    <dd className="mt-0.5">{workflowStatusMeta(runDetail.status).label}</dd>
                  </div>
                  {typeof runDetail.revision === "number" && (
                    <div>
                      <dt className="text-muted-foreground">Revision</dt>
                      <dd className="mt-0.5 font-mono tabular-nums text-foreground">{runDetail.revision}</dd>
                    </div>
                  )}
                  {runDetail.version_id && (
                    <div>
                      <dt className="text-muted-foreground">版本 ID</dt>
                      <dd className="mt-0.5 truncate font-mono text-foreground">{runDetail.version_id}</dd>
                    </div>
                  )}
                  {runDetail.deployment_id && (
                    <div>
                      <dt className="text-muted-foreground">部署 ID</dt>
                      <dd className="mt-0.5 truncate font-mono text-foreground">{runDetail.deployment_id}</dd>
                    </div>
                  )}
                  {runDetail.application_id && (
                    <div>
                      <dt className="text-muted-foreground">应用 ID</dt>
                      <dd className="mt-0.5 truncate font-mono text-foreground">{runDetail.application_id}</dd>
                    </div>
                  )}
                </dl>
              )}

              {actionError && (
                <div role="alert" className="rounded-lg border border-destructive/35 bg-destructive/10 px-3.5 py-2.5 text-xs text-destructive">
                  {actionError}
                </div>
              )}

              {/* Current Pending Approval Action (rendered ONCE when waiting; strictly read-only for external_api runs) */}
              {waitingNodes.length > 0 && isExternalApiRun(runDetail) && (
                <div
                  data-testid="runs-external-readonly-card"
                  className="space-y-2.5 rounded-xl border border-blue-500/30 bg-blue-500/[0.04] p-4"
                >
                  <div className="flex items-center justify-between gap-2 text-[13px] font-semibold text-blue-700 dark:text-blue-300">
                    <span className="inline-flex items-center gap-2">
                      <ShieldCheck className="size-4" />
                      <span>请在接入的业务系统中审批</span>
                    </span>
                    <span className="font-mono text-[11px] font-normal text-muted-foreground">
                      平台只读
                    </span>
                  </div>
                  <div className="space-y-1.5">
                    {waitingNodes.map((wn) => {
                      const title = nodeTitleMap.get(wn.node_id) ?? wn.node_id;
                      const pi = (wn.pending_interaction ?? {}) as Record<string, unknown>;
                      const modeLabel = pi.approval_mode === "all" ? "会签" : "或签";
                      const policy = pi.assignee_policy as { type?: string; code?: string; label?: string } | null | undefined;
                      const policyLabel = policy
                        ? `${policy.label || policy.code || policy.type}`
                        : "由接入系统按本地规则路由";
                      return (
                        <div
                          key={wn.node_id}
                          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border/70 bg-background px-3 py-2 text-xs"
                        >
                          <div className="min-w-0">
                            <div className="font-medium text-foreground">
                              {typeof pi.status_text === "string" && pi.status_text.trim()
                                ? pi.status_text.trim()
                                : title}
                            </div>
                            <div className="mt-0.5 text-[11px] text-muted-foreground">
                              策略：{policyLabel} · 模式：{modeLabel}
                            </div>
                          </div>
                          {typeof pi.task_id === "string" && (
                            <span className="font-mono text-[10.5px] text-muted-foreground">
                              {pi.task_id}
                            </span>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {waitingNodes.length > 0 && !isExternalApiRun(runDetail) && (
                <div
                  data-testid="runs-pending-approval-card"
                  className="space-y-3 rounded-xl border border-amber-500/35 bg-amber-500/[0.04] p-4"
                >
                  <div className="flex items-center gap-2 text-[13px] font-semibold text-amber-700 dark:text-amber-300">
                    <ShieldCheck className="size-4" />
                    <span>待你审批</span>
                  </div>
                  <input
                    type="text"
                    value={approvalComment}
                    onChange={(e) => setApprovalComment(e.target.value)}
                    placeholder="填写审批意见（可选）"
                    className="w-full rounded-lg border border-border bg-background px-3 py-2 text-[13px] text-foreground outline-none focus:border-foreground/40"
                  />
                  <div className="space-y-2">
                    {waitingNodes.map((wn) => {
                      const step = (runDetail.current_steps ?? []).find((s) => s.node_id === wn.node_id);
                      const title = nodeTitleMap.get(wn.node_id) ?? wn.node_id;
                      return (
                        <div
                          key={wn.node_id}
                          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border/70 bg-background px-3.5 py-2.5"
                        >
                          <div className="min-w-0">
                            <div className="text-[13px] font-medium text-foreground">{title}</div>
                            {wn.pending_interaction &&
                              typeof wn.pending_interaction.review_prompt === "string" &&
                              wn.pending_interaction.review_prompt.trim() && (
                                <div className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">
                                  {wn.pending_interaction.review_prompt.trim()}
                                </div>
                              )}
                          </div>
                          <div className="flex shrink-0 items-center gap-2">
                            <button
                              type="button"
                              disabled={busyAction !== null}
                              onClick={() => void handleTaskDecision(wn.node_id, "reject", step?.task_id)}
                              className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg border border-destructive/40 px-3 text-xs font-medium text-destructive hover:bg-destructive/10 disabled:opacity-50"
                            >
                              <XCircle className="size-3.5" /> 驳回
                            </button>
                            <button
                              type="button"
                              disabled={busyAction !== null}
                              onClick={() => void handleTaskDecision(wn.node_id, "approve", step?.task_id)}
                              className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg bg-foreground px-3 text-xs font-medium text-background hover:opacity-90 disabled:opacity-50"
                            >
                              <CheckCircle2 className="size-3.5" /> 批准通过
                            </button>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Single Unified Execution Timeline (Nodes + Approvals Merged) */}
              <div data-testid="runs-unified-timeline" className="space-y-2">
                <h3 className="text-[13px] font-semibold text-foreground">执行时间线</h3>
                {unifiedTimeline.length === 0 ? (
                  <div className="py-8 text-center text-xs text-muted-foreground">暂无节点执行记录</div>
                ) : (
                  <div className="divide-y divide-border/60 rounded-xl border border-border/70 bg-background">
                    {unifiedTimeline.map((step) => {
                      const isExpanded = effectiveExpandedKey === step.key;
                      const meta = workflowStatusMeta(step.status);
                      return (
                        <div key={step.key} data-testid={`timeline-step-${step.nodeId}`}>
                          <button
                            type="button"
                            onClick={() => {
                              if (isExpanded) {
                                setExpandedStepKey("__closed__");
                                onSelectNode(null);
                              } else {
                                setExpandedStepKey(step.key);
                                onSelectNode(step.nodeId);
                              }
                            }}
                            className="flex w-full cursor-pointer items-start gap-3 px-4 py-3 text-left transition-colors hover:bg-muted/35"
                          >
                            <span className="mt-1.5 flex shrink-0 items-center justify-center">
                              {step.status === "FAILED" ? (
                                <AlertCircle className="size-3.5 text-rose-500" />
                              ) : step.status === "COMPLETED" ? (
                                <CheckCircle2 className="size-3.5 text-emerald-500" />
                              ) : isWaitingWorkflowRunStatus(step.status) ? (
                                <Clock className="size-3.5 text-amber-500" />
                              ) : (
                                <span className={`size-2.5 rounded-full ${statusDotColor(step.status)}`} />
                              )}
                            </span>

                            <div className="min-w-0 flex-1 space-y-0.5">
                              <div className="flex items-center gap-2">
                                <span className="truncate text-[13.5px] font-medium text-foreground">
                                  {step.title}
                                </span>
                                {step.approvals.length > 1 && (
                                  <span className="shrink-0 rounded bg-muted px-1.5 py-0.25 text-[11px] text-muted-foreground">
                                    {step.approvals.length} 轮审批
                                  </span>
                                )}
                              </div>
                              {step.summaryText && (
                                <p
                                  className={`truncate text-xs ${
                                    step.status === "FAILED" ? "text-rose-500" : "text-muted-foreground"
                                  }`}
                                >
                                  {step.summaryText}
                                </p>
                              )}
                            </div>

                            <div className="flex shrink-0 items-center gap-2.5 text-xs text-muted-foreground">
                              {step.durationLabel && (
                                <span className="font-mono tabular-nums">{step.durationLabel}</span>
                              )}
                              <span>{meta.label}</span>
                              {isExpanded ? (
                                <ChevronDown className="size-4" />
                              ) : (
                                <ChevronRight className="size-4" />
                              )}
                            </div>
                          </button>

                          {isExpanded && (
                            <div className="border-t border-border/50 bg-muted/15 px-4 py-3.5 space-y-3">
                              {step.approvals.length > 0 && (
                                <div className="space-y-1.5">
                                  <div className="text-xs font-medium text-muted-foreground">审批记录</div>
                                  {step.approvals.map((task, idx) => (
                                    <div
                                      key={task.task_id || `${task.node_id}:${idx}`}
                                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border/60 bg-background px-3 py-2 text-xs"
                                    >
                                      <div className="space-y-0.5">
                                        <div className="font-medium text-foreground">
                                          {task.decided_by_label || "待处理"} · {decisionLabel(task.decision, task.status)}
                                        </div>
                                        {task.comment && (
                                          <div className="text-muted-foreground">{task.comment}</div>
                                        )}
                                      </div>
                                      <div className="tabular-nums text-muted-foreground">
                                        {task.decided_at
                                          ? formatShortTime(task.decided_at)
                                          : formatShortTime(task.created_at)}
                                      </div>
                                    </div>
                                  ))}
                                </div>
                              )}
                              {step.nodeRun ? (
                                <NodeExecutionDetailsSection
                                  session={session}
                                  selectedRunNode={step.nodeRun}
                                  selectedRunId={runDetail.workflow_run_id}
                                  metricSummary={formatNodeMetricSummary(step.nodeRun)}
                                  onDownloadFile={(fileId, filename) => void downloadFile(fileId, filename)}
                                />
                              ) : (
                                <div className="text-xs text-muted-foreground">暂无该节点的详细输入输出记录</div>
                              )}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* On-Demand Read-Only Topology Modal */}
      {topologyModalOpen && runDetail && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="运行流程图"
          data-testid="runs-topology-modal"
          onClick={() => setTopologyModalOpen(false)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="flex max-h-[84vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-border bg-background shadow-2xl"
          >
            <div className="flex shrink-0 items-center justify-between border-b border-border/60 px-5 py-3.5">
              <div className="flex items-center gap-2">
                <GitBranch className="size-4 text-muted-foreground" />
                <h3 className="text-[15px] font-semibold text-foreground">
                  运行流程图 · {runDetail.business_key?.trim() || workflow.name}
                </h3>
              </div>
              <button
                type="button"
                aria-label="关闭流程图"
                data-testid="runs-topology-modal-close"
                onClick={() => setTopologyModalOpen(false)}
                className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                <X className="size-4" />
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-auto p-5">
              {hasValidSnapshot && runDetail.dsl_snapshot ? (
                <div data-testid="runs-readonly-snapshot" className="space-y-3">
                  <WorkflowMiniTopology
                    dsl={runDetail.dsl_snapshot}
                    nodeRunMap={runNodeMap}
                    onSelectNode={(nid) => {
                      const match = unifiedTimeline.find((item) => item.nodeId === nid);
                      if (match) setExpandedStepKey(match.key);
                      onSelectNode(nid);
                      setTopologyModalOpen(false);
                    }}
                  />
                </div>
              ) : (
                <div
                  data-testid="runs-degraded-record-view"
                  className="flex items-center gap-2.5 rounded-xl border border-amber-500/30 bg-amber-500/[0.06] px-4 py-3 text-xs text-amber-700 dark:text-amber-300"
                >
                  <FileWarning className="size-4 shrink-0" />
                  <span>该历史记录缺少流程图快照，当前仅展示执行时间线。</span>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
