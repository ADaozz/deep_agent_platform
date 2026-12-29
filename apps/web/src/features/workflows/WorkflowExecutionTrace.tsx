"use client";

import {
  AlertCircle,
  Ban,
  ChevronRight,
  GitBranch,
  History,
  Layers,
  RotateCcw,
  Terminal,
} from "lucide-react";
import React, { useMemo, useState } from "react";

import {
  AnimatedDisclosure,
  AnimatedSegmentedTabs,
  type SegmentedTabItem,
} from "@/components/ui/motion/animated-disclosure";
import type {
  WorkflowDSL,
  WorkflowNodeRunItem,
  WorkflowNodeSpec,
  WorkflowRunItem,
  WorkflowRunStatus,
} from "@/lib/api";
import { cn } from "@/lib/utils";
import { branchLabelFor, branchOf, formatDurationMs, formatTokenCount } from "./workflowGraph";
import { computeMiniTopology } from "./workflowMiniGraph";
import {
  isActiveWorkflowRunStatus,
  isWaitingWorkflowRunStatus,
  workflowStatusMeta,
} from "./workflowRunStatus";

export interface WorkflowExecutionTraceProps {
  runs: readonly WorkflowRunItem[];
  selectedRunId: string | null;
  activeRunId: string | null;
  runDetail: WorkflowRunItem | null | undefined;
  activeDsl: WorkflowDSL | null;
  onSelectRun: (runId: string) => void;
  onSelectNode: (nodeId: string, openExecutionTab?: boolean) => void;
  onRetryRun?: (runId: string) => void;
  onCancelRun?: (runId: string) => void;
  retrying?: boolean;
  cancelling?: boolean;
}

type RunFilter = "all" | "active" | "failed" | "completed";

const RUN_FILTER_ITEMS: readonly SegmentedTabItem<RunFilter>[] = [
  { id: "all", label: "全部" },
  { id: "active", label: "进行中" },
  { id: "failed", label: "失败" },
  { id: "completed", label: "已完成" },
];

function parseTimestampMs(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const ms = Date.parse(iso);
  return Number.isFinite(ms) ? ms : null;
}

function formatRunTriggerLabel(triggerType: WorkflowRunItem["trigger_type"]): string {
  if (triggerType === "test") return "试运行";
  if (triggerType === "schedule") return "定时运行";
  return "手动运行";
}

function formatShortDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function formatLogClock(iso: string | null | undefined): string {
  if (!iso) return "--:--:--";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "--:--:--";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function statusDotClass(status: WorkflowRunStatus | null | undefined): string {
  switch (status) {
    case "COMPLETED":
      return "bg-emerald-500";
    case "RUNNING":
      return "bg-sky-500";
    case "WAITING_APPROVAL":
    case "WAITING_INPUT":
    case "CANCELLING":
      return "bg-amber-500";
    case "FAILED":
      return "bg-destructive";
    case "SKIPPED":
      return "bg-muted-foreground/35";
    case "CANCELLED":
      return "bg-muted-foreground/50";
    default:
      return "bg-muted-foreground/45";
  }
}

function waterfallBarClass(status: WorkflowRunStatus | null | undefined): string {
  switch (status) {
    case "COMPLETED":
      return "bg-emerald-500/75 dark:bg-emerald-400/70";
    case "RUNNING":
      return "bg-sky-500/80 dark:bg-sky-400/75";
    case "WAITING_APPROVAL":
    case "WAITING_INPUT":
      return "bg-amber-500/75";
    case "FAILED":
      return "bg-destructive/80";
    case "SKIPPED":
    case "CANCELLED":
      return "bg-muted-foreground/35";
    default:
      return "bg-muted-foreground/45";
  }
}

function computeRunDurationMs(run: WorkflowRunItem, detailNodes?: readonly WorkflowNodeRunItem[]): number | null {
  const start = parseTimestampMs(run.started_at);
  const end = parseTimestampMs(run.completed_at);
  if (start !== null && end !== null && end >= start) {
    return end - start;
  }
  if (detailNodes && detailNodes.length > 0) {
    let sum = 0;
    let hasValue = false;
    for (const nr of detailNodes) {
      if (typeof nr.metrics?.duration_ms === "number" && Number.isFinite(nr.metrics.duration_ms) && nr.metrics.duration_ms >= 0) {
        sum += nr.metrics.duration_ms;
        hasValue = true;
      }
    }
    if (hasValue) return sum;
  }
  return null;
}

function extractConditionMatchedLabel(
  spec: WorkflowNodeSpec | undefined,
  nodeRun: WorkflowNodeRunItem | undefined,
): string | null {
  if (!nodeRun || nodeRun.status !== "COMPLETED") return null;
  if (spec?.type !== "condition" && nodeRun.node_type !== "condition") return null;
  const data = nodeRun.output_data ?? {};
  if (typeof data.matched_label === "string" && data.matched_label.trim()) {
    return data.matched_label.trim();
  }
  const rawBranch =
    (typeof data.branch === "string" && data.branch) ||
    (typeof data.matched_case === "string" && data.matched_case) ||
    (typeof data.matched === "boolean" ? (data.matched ? "true" : "false") : null);
  if (!rawBranch) return null;
  const normalized = branchOf(rawBranch);
  return branchLabelFor(spec, normalized ?? rawBranch) ?? rawBranch;
}

interface TraceWaveItem {
  nodeId: string;
  title: string;
  spec?: WorkflowNodeSpec;
  nodeRun?: WorkflowNodeRunItem;
}

interface TraceWave {
  index: number;
  items: TraceWaveItem[];
  kindLabel: string | null;
}

export function WorkflowExecutionTrace({
  runs,
  selectedRunId,
  activeRunId,
  runDetail,
  activeDsl,
  onSelectRun,
  onSelectNode,
  onRetryRun,
  onCancelRun,
  retrying = false,
  cancelling = false,
}: WorkflowExecutionTraceProps) {
  const [statusFilter, setStatusFilter] = useState<RunFilter>("all");
  const [expandedLogsByNode, setExpandedLogsByNode] = useState<Record<string, boolean>>({});

  const filteredRuns = useMemo(() => {
    if (runs.length <= 3 || statusFilter === "all") return runs;
    return runs.filter((r) => {
      if (statusFilter === "active") return isActiveWorkflowRunStatus(r.status);
      if (statusFilter === "failed") return r.status === "FAILED";
      if (statusFilter === "completed") return r.status === "COMPLETED";
      return true;
    });
  }, [runs, statusFilter]);

  const effectiveRunDetail = useMemo(() => {
    if (!runDetail) return null;
    if (selectedRunId && runDetail.workflow_run_id !== selectedRunId) return null;
    return runDetail;
  }, [runDetail, selectedRunId]);

  const snapshotDiffersFromActive = useMemo(() => {
    const snapNodes = effectiveRunDetail?.dsl_snapshot?.nodes;
    if (!snapNodes || snapNodes.length === 0) return false;
    const activeNodes = activeDsl?.nodes ?? [];
    if (snapNodes.length !== activeNodes.length) return true;
    const activeIds = new Set(activeNodes.map((n) => n.id));
    return snapNodes.some((n) => !activeIds.has(n.id));
  }, [effectiveRunDetail?.dsl_snapshot, activeDsl]);

  const effectiveDsl = useMemo(
    () => (effectiveRunDetail?.dsl_snapshot?.nodes?.length ? effectiveRunDetail.dsl_snapshot : activeDsl),
    [effectiveRunDetail?.dsl_snapshot, activeDsl],
  );

  const runNodeMap = useMemo(() => {
    const map = new Map<string, WorkflowNodeRunItem>();
    for (const nr of effectiveRunDetail?.nodes ?? []) {
      map.set(nr.node_id, nr);
    }
    return map;
  }, [effectiveRunDetail?.nodes]);

  const waves = useMemo<TraceWave[]>(() => {
    if (!effectiveRunDetail) return [];
    const dslNodes = effectiveDsl?.nodes ?? [];
    const seen = new Set<string>();
    const result: TraceWave[] = [];

    if (effectiveDsl && dslNodes.length > 0) {
      const topology = computeMiniTopology(effectiveDsl, runNodeMap);
      const specById = new Map(dslNodes.map((n) => [n.id, n]));
      const incomingParents = new Map<string, WorkflowNodeSpec[]>();
      for (const edge of effectiveDsl.edges ?? []) {
        if (edge.edge_kind === "loop_back") continue;
        const src = specById.get(edge.source);
        if (!src) continue;
        const list = incomingParents.get(edge.target) ?? [];
        list.push(src);
        incomingParents.set(edge.target, list);
      }

      topology.layers.forEach((layerNodes, layerIdx) => {
        const items: TraceWaveItem[] = layerNodes.map((miniNode) => {
          seen.add(miniNode.id);
          return {
            nodeId: miniNode.id,
            title: miniNode.title,
            spec: miniNode.spec,
            nodeRun: runNodeMap.get(miniNode.id),
          };
        });
        let kindLabel: string | null = null;
        if (items.length > 1) {
          const hasConditionParent = items.some((item) =>
            (incomingParents.get(item.nodeId) ?? []).some((p) => p.type === "condition"),
          );
          const hasSkippedSibling =
            items.some((item) => item.nodeRun?.status === "SKIPPED") &&
            items.some((item) => item.nodeRun && item.nodeRun.status !== "SKIPPED");
          kindLabel =
            hasConditionParent || hasSkippedSibling
              ? `波次 ${layerIdx + 1} · 分支路径`
              : `波次 ${layerIdx + 1} · 并行 ×${items.length}`;
        }
        result.push({ index: layerIdx, items, kindLabel });
      });
    }

    const extraNodes = (effectiveRunDetail.nodes ?? []).filter((nr) => !seen.has(nr.node_id));
    if (extraNodes.length > 0) {
      result.push({
        index: result.length,
        items: extraNodes.map((nr) => ({
          nodeId: nr.node_id,
          title: nr.node_id,
          nodeRun: nr,
        })),
        kindLabel: result.length > 0 ? "其他执行节点" : null,
      });
    }

    return result;
  }, [effectiveDsl, effectiveRunDetail, runNodeMap]);

  // Honest run-level KPIs (strictly derived from real backend payloads)
  const kpis = useMemo(() => {
    if (!effectiveRunDetail) return null;
    const nodes = effectiveRunDetail.nodes ?? [];
    const totalDurationMs = computeRunDurationMs(effectiveRunDetail, nodes);

    let totalTokens = 0;
    let cachedTokens = 0;
    let hasTokenMetric = false;
    const uniqueArtifacts = new Set<string>();

    for (const nr of nodes) {
      const usage = nr.metrics?.usage;
      if (usage && typeof usage.total_tokens === "number" && Number.isFinite(usage.total_tokens)) {
        totalTokens += usage.total_tokens;
        hasTokenMetric = true;
      }
      if (usage && typeof usage.cached_tokens === "number" && Number.isFinite(usage.cached_tokens) && usage.cached_tokens > 0) {
        cachedTokens += usage.cached_tokens;
      }
      for (const fid of nr.artifact_ids ?? []) {
        if (fid) uniqueArtifacts.add(fid);
      }
    }
    const outputArtifacts = effectiveRunDetail.outputs?.artifact_ids;
    if (Array.isArray(outputArtifacts)) {
      for (const fid of outputArtifacts) {
        if (typeof fid === "string" && fid) uniqueArtifacts.add(fid);
      }
    }

    const totalRaw = Math.max(effectiveDsl?.nodes.length ?? 0, nodes.length);
    const skippedCount = nodes.filter((n) => n.status === "SKIPPED").length;
    const nonSkippedTotal = Math.max(0, totalRaw - skippedCount);
    const completedCount = nodes.filter((n) => n.status === "COMPLETED").length;
    const failedCount = nodes.filter((n) => n.status === "FAILED").length;
    const waitingCount = nodes.filter((n) => isWaitingWorkflowRunStatus(n.status)).length;

    return {
      durationLabel: totalDurationMs !== null ? (formatDurationMs(totalDurationMs) ?? "—") : "—",
      tokenLabel: hasTokenMetric ? (formatTokenCount(totalTokens) ?? "0") : "—",
      cachedTokens,
      completedCount,
      nonSkippedTotal,
      failedCount,
      waitingCount,
      artifactCount: uniqueArtifacts.size,
    };
  }, [effectiveRunDetail, effectiveDsl]);

  // Honest waterfall timeline span: only active when real timestamps exist
  const timelineSpan = useMemo(() => {
    if (!effectiveRunDetail) return null;
    const runStartMs = parseTimestampMs(effectiveRunDetail.started_at);
    if (runStartMs === null) return null;
    let runEndMs = parseTimestampMs(effectiveRunDetail.completed_at);
    for (const nr of effectiveRunDetail.nodes ?? []) {
      const nStart = parseTimestampMs(nr.started_at);
      const nEnd = parseTimestampMs(nr.completed_at);
      if (nEnd !== null && (runEndMs === null || nEnd > runEndMs)) {
        runEndMs = nEnd;
      } else if (nStart !== null) {
        const dur =
          (typeof nr.metrics?.duration_ms === "number" && nr.metrics.duration_ms >= 0 ? nr.metrics.duration_ms : 0) +
          (typeof nr.metrics?.wait_duration_ms === "number" && nr.metrics.wait_duration_ms >= 0 ? nr.metrics.wait_duration_ms : 0);
        const candidateEnd = nStart + dur;
        if (runEndMs === null || candidateEnd > runEndMs) {
          runEndMs = candidateEnd;
        }
      }
    }
    if (runEndMs === null || runEndMs <= runStartMs) return null;
    return { startMs: runStartMs, spanMs: runEndMs - runStartMs };
  }, [effectiveRunDetail]);

  const toggleNodeLogs = (nodeKey: string) => {
    setExpandedLogsByNode((prev) => ({ ...prev, [nodeKey]: !prev[nodeKey] }));
  };

  const detailStatusMeta = effectiveRunDetail ? workflowStatusMeta(effectiveRunDetail.status) : null;
  const canCancelSelected = Boolean(
    effectiveRunDetail &&
      isActiveWorkflowRunStatus(effectiveRunDetail.status) &&
      effectiveRunDetail.status !== "CANCELLING" &&
      onCancelRun,
  );
  const canRetrySelected = Boolean(effectiveRunDetail && effectiveRunDetail.status === "FAILED" && onRetryRun);

  return (
    <div data-testid="workflow-execution-trace" className="space-y-3.5 text-xs">
      {/* Run Selector Header & Filter */}
      <div className="space-y-2">
        {runs.length > 3 && (
          <AnimatedSegmentedTabs
            items={RUN_FILTER_ITEMS}
            value={statusFilter}
            onValueChange={setStatusFilter}
            ariaLabel="运行状态筛选"
            testId="workflow-runs-filter"
            size="sm"
          />
        )}

        {runs.length === 0 ? (
          <p className="rounded-xl border border-dashed border-border/75 bg-muted/15 px-3 py-6 text-center text-[11.5px] text-muted-foreground">
            暂无执行历史，点击右上角运行。
          </p>
        ) : filteredRuns.length === 0 ? (
          <p className="rounded-xl border border-dashed border-border/75 bg-muted/15 px-3 py-4 text-center text-[11px] text-muted-foreground">
            当前筛选条件下暂无运行记录
          </p>
        ) : (
          <div className="max-h-48 space-y-1 overflow-y-auto pr-0.5">
            {filteredRuns.map((run) => {
              const st = workflowStatusMeta(run.status);
              const isSelected = selectedRunId === run.workflow_run_id;
              const isLive = activeRunId === run.workflow_run_id;
              const durMs = computeRunDurationMs(
                run,
                effectiveRunDetail?.workflow_run_id === run.workflow_run_id ? effectiveRunDetail.nodes : undefined,
              );
              const durLabel = durMs !== null ? formatDurationMs(durMs) : null;

              return (
                <button
                  key={run.workflow_run_id}
                  type="button"
                  onClick={() => onSelectRun(run.workflow_run_id)}
                  className={cn(
                    "w-full cursor-pointer rounded-lg border px-2.5 py-2 text-left transition-colors duration-150",
                    isSelected
                      ? "border-foreground/30 bg-muted/55"
                      : "border-border/70 bg-background hover:border-border hover:bg-muted/35",
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex min-w-0 items-center gap-1.5">
                      <span className={cn("size-1.5 shrink-0 rounded-full", statusDotClass(run.status))} />
                      <span className="truncate font-medium text-foreground">
                        {formatRunTriggerLabel(run.trigger_type)}
                      </span>
                      <span className="shrink-0 font-mono text-[10px] tabular-nums text-muted-foreground">
                        #{run.workflow_run_id.slice(-6)}
                      </span>
                      {isLive && (
                        <span className="shrink-0 rounded border border-border/80 bg-background px-1 py-0.25 text-[9.5px] font-medium text-foreground/80">
                          当前
                        </span>
                      )}
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      {durLabel && (
                        <span className="font-mono text-[10px] tabular-nums text-muted-foreground">
                          {durLabel}
                        </span>
                      )}
                      <span className={cn("text-[10.5px] font-medium", st.tone)}>{st.label}</span>
                    </div>
                  </div>
                  <div className="mt-1 flex items-center justify-between gap-2 text-[10px] text-muted-foreground">
                    <span className="font-mono tabular-nums">{formatShortDateTime(run.created_at)}</span>
                    {run.status === "FAILED" && run.error_message && (
                      <span className="min-w-0 truncate text-destructive/85" title={run.error_message}>
                        {run.error_message}
                      </span>
                    )}
                  </div>
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* Selected Run Summary & Topological Waterfall Trace */}
      {effectiveRunDetail && kpis && detailStatusMeta && (
        <div className="space-y-3 border-t border-border/65 pt-3">
          {/* Selected Run Header + Actions */}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex min-w-0 items-center gap-1.5">
              <span className={cn("size-2 shrink-0 rounded-full", statusDotClass(effectiveRunDetail.status))} />
              <span className="font-mono text-[11px] font-medium tabular-nums text-foreground">
                #{effectiveRunDetail.workflow_run_id.slice(-6)}
              </span>
              <span className={cn("text-[11px] font-medium", detailStatusMeta.tone)}>
                {detailStatusMeta.label}
              </span>
            </div>

            <div className="flex shrink-0 items-center gap-1.5">
              {canCancelSelected && (
                <button
                  type="button"
                  disabled={cancelling}
                  onClick={() => onCancelRun?.(effectiveRunDetail.workflow_run_id)}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-border px-2 py-0.5 text-[10.5px] font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50"
                >
                  <Ban className="size-3" />
                  {cancelling ? "取消中…" : "取消"}
                </button>
              )}
              {canRetrySelected && (
                <button
                  type="button"
                  disabled={retrying}
                  onClick={() => onRetryRun?.(effectiveRunDetail.workflow_run_id)}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-destructive/35 bg-destructive/[0.06] px-2 py-0.5 text-[10.5px] font-medium text-destructive transition-colors hover:bg-destructive/12 disabled:opacity-50"
                >
                  <RotateCcw className="size-3" />
                  {retrying ? "重试中…" : "重试"}
                </button>
              )}
            </div>
          </div>

          {/* 4-Cell Compact Tabular KPI Strip */}
          <div
            data-testid="workflow-trace-kpi-strip"
            className="grid grid-cols-4 divide-x divide-border/60 rounded-lg border border-border/70 bg-muted/20"
          >
            <div className="px-2 py-1.5">
              <div className="text-[9.5px] text-muted-foreground">总耗时</div>
              <div className="mt-0.5 truncate font-mono text-[11px] font-semibold tabular-nums text-foreground">
                {kpis.durationLabel}
              </div>
            </div>
            <div
              className="px-2 py-1.5"
              title={
                kpis.cachedTokens > 0
                  ? `含缓存 ${formatTokenCount(kpis.cachedTokens) ?? kpis.cachedTokens} tokens`
                  : undefined
              }
            >
              <div className="text-[9.5px] text-muted-foreground">总 Token</div>
              <div className="mt-0.5 truncate font-mono text-[11px] font-semibold tabular-nums text-foreground">
                {kpis.tokenLabel}
              </div>
            </div>
            <div
              className="px-2 py-1.5"
              title={
                kpis.failedCount > 0 || kpis.waitingCount > 0
                  ? `${kpis.completedCount}/${kpis.nonSkippedTotal} 完成${
                      kpis.failedCount > 0 ? ` · ${kpis.failedCount} 失败` : ""
                    }${kpis.waitingCount > 0 ? ` · ${kpis.waitingCount} 等待` : ""}`
                  : undefined
              }
            >
              <div className="text-[9.5px] text-muted-foreground">执行节点</div>
              <div className="mt-0.5 flex items-baseline gap-1 font-mono text-[11px] font-semibold tabular-nums text-foreground">
                <span>
                  {kpis.completedCount}/{kpis.nonSkippedTotal}
                </span>
                {kpis.failedCount > 0 && (
                  <span className="text-[9.5px] font-medium text-destructive">{kpis.failedCount} 失</span>
                )}
                {kpis.failedCount === 0 && kpis.waitingCount > 0 && (
                  <span className="text-[9.5px] font-medium text-amber-600 dark:text-amber-400">
                    {kpis.waitingCount} 等
                  </span>
                )}
              </div>
            </div>
            <div className="px-2 py-1.5">
              <div className="text-[9.5px] text-muted-foreground">产物</div>
              <div className="mt-0.5 font-mono text-[11px] font-semibold tabular-nums text-foreground">
                {kpis.artifactCount}
              </div>
            </div>
          </div>

          {/* Historical DSL Snapshot Notice */}
          {snapshotDiffersFromActive && (
            <div
              data-testid="workflow-trace-snapshot-notice"
              className="flex items-center gap-1.5 rounded-lg border border-border/65 bg-muted/25 px-2.5 py-1.5 text-[10.5px] text-muted-foreground"
            >
              <History className="size-3 shrink-0" />
              <span>当前显示该次运行的历史快照结构</span>
            </div>
          )}

          {/* Topological Wave + Honest Waterfall Trace */}
          {(effectiveRunDetail.nodes?.length ?? 0) > 0 && (
            <div className="space-y-2" data-testid="workflow-run-node-logs">
              <div className="flex items-center justify-between text-[10.5px] font-medium text-muted-foreground">
                <span>执行轨迹</span>
                <span className="font-mono text-[10px] tabular-nums">
                  {waves.length} 个阶段 · 点击节点查看详情
                </span>
              </div>

              <div className="space-y-2">
                {waves.map((wave) => (
                  <div
                    key={wave.index}
                    className={cn(
                      wave.kindLabel
                        ? "space-y-1 rounded-lg border border-border/60 bg-muted/15 p-1.5"
                        : "space-y-1",
                    )}
                  >
                    {wave.kindLabel && (
                      <div className="flex items-center gap-1 px-1 pb-0.5 text-[10px] font-medium text-muted-foreground">
                        {wave.kindLabel.includes("分支") ? (
                          <GitBranch className="size-3 shrink-0" />
                        ) : (
                          <Layers className="size-3 shrink-0" />
                        )}
                        <span>{wave.kindLabel}</span>
                      </div>
                    )}

                    {wave.items.map((item) => {
                      const nr = item.nodeRun;
                      const status = nr?.status;
                      const st = workflowStatusMeta(status);
                      const durLabel = formatDurationMs(nr?.metrics?.duration_ms);
                      const tokLabel = formatTokenCount(nr?.metrics?.usage?.total_tokens);
                      const matchedBranch = extractConditionMatchedLabel(item.spec, nr);
                      const logs = nr?.logs ?? [];
                      const isSkipped = status === "SKIPPED";
                      const isFailed = status === "FAILED";
                      const isActive = status === "RUNNING" || isWaitingWorkflowRunStatus(status);
                      const lastLog = logs.length > 0 ? logs[logs.length - 1] : null;
                      const nodeLogKey = nr?.node_run_id ?? `${effectiveRunDetail.workflow_run_id}:${item.nodeId}`;
                      const logsExpanded = Boolean(expandedLogsByNode[nodeLogKey]);

                      // Honest waterfall geometry — strictly requires valid run start & node start + end/duration
                      let barGeometry: {
                        leftPct: number;
                        widthPct: number;
                        waitSharePct: number;
                      } | null = null;

                      if (timelineSpan && nr) {
                        const nodeStartMs = parseTimestampMs(nr.started_at);
                        if (nodeStartMs !== null) {
                          const waitMs =
                            typeof nr.metrics?.wait_duration_ms === "number" && nr.metrics.wait_duration_ms > 0
                              ? nr.metrics.wait_duration_ms
                              : 0;
                          const execMs =
                            typeof nr.metrics?.duration_ms === "number" && nr.metrics.duration_ms >= 0
                              ? nr.metrics.duration_ms
                              : null;
                          const parsedEnd = parseTimestampMs(nr.completed_at);
                          const nodeEndMs =
                            parsedEnd !== null && parsedEnd >= nodeStartMs
                              ? parsedEnd
                              : execMs !== null
                                ? nodeStartMs + waitMs + execMs
                                : null;

                          if (nodeEndMs !== null && nodeEndMs >= nodeStartMs) {
                            const leftPct = Math.max(
                              0,
                              Math.min(98, ((nodeStartMs - timelineSpan.startMs) / timelineSpan.spanMs) * 100),
                            );
                            const rawWidth = ((nodeEndMs - nodeStartMs) / timelineSpan.spanMs) * 100;
                            const widthPct = Math.max(1.5, Math.min(100 - leftPct, rawWidth));
                            const isHumanWait =
                              (item.spec?.type === "human_review" || nr.node_type === "human_review") && waitMs > 0;
                            const waitSharePct = isHumanWait
                              ? Math.min(100, Math.round((waitMs / Math.max(1, waitMs + (execMs ?? 0))) * 100))
                              : 0;
                            barGeometry = { leftPct, widthPct, waitSharePct };
                          }
                        }
                      }

                      return (
                        <div
                          key={item.nodeId}
                          data-testid={`workflow-trace-node-${item.nodeId}`}
                          className={cn(
                            "rounded-lg border border-border/65 bg-background transition-colors hover:border-foreground/25",
                            isSkipped && "opacity-55",
                            isFailed && "border-destructive/35",
                          )}
                        >
                          <button
                            type="button"
                            onClick={() => onSelectNode(item.nodeId, true)}
                            className="w-full cursor-pointer px-2.5 py-2 text-left"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <div className="flex min-w-0 items-center gap-1.5">
                                <span
                                  className={cn("size-1.5 shrink-0 rounded-full", statusDotClass(status))}
                                />
                                <span className="truncate font-medium text-foreground">{item.title}</span>
                                {nr && nr.attempt > 1 && (
                                  <span className="shrink-0 rounded bg-muted px-1 py-0.25 font-mono text-[9.5px] tabular-nums text-muted-foreground">
                                    ×{nr.attempt}
                                  </span>
                                )}
                                {matchedBranch && (
                                  <span className="max-w-[96px] shrink-0 truncate rounded bg-muted/70 px-1.5 py-0.25 text-[9.5px] text-muted-foreground">
                                    → {matchedBranch}
                                  </span>
                                )}
                              </div>

                              <div className="flex shrink-0 items-center gap-2 font-mono text-[10px] tabular-nums">
                                {tokLabel && (
                                  <span className="text-muted-foreground">{tokLabel} tok</span>
                                )}
                                {durLabel ? (
                                  <span className="text-foreground/85">{durLabel}</span>
                                ) : (
                                  <span className={cn("font-sans text-[10px] font-medium", st.tone)}>
                                    {st.label}
                                  </span>
                                )}
                              </div>
                            </div>

                            {/* Honest Waterfall Bar — omitted completely if timestamps are absent */}
                            {barGeometry && (
                              <div
                                aria-hidden="true"
                                className="relative mt-1.5 h-1 w-full overflow-hidden rounded-full bg-muted/70"
                              >
                                <div
                                  className="absolute inset-y-0 flex overflow-hidden rounded-full"
                                  style={{
                                    left: `${barGeometry.leftPct}%`,
                                    width: `${barGeometry.widthPct}%`,
                                  }}
                                >
                                  {barGeometry.waitSharePct > 0 && (
                                    <span
                                      className="h-full bg-amber-500/45"
                                      style={{ width: `${barGeometry.waitSharePct}%` }}
                                    />
                                  )}
                                  {barGeometry.waitSharePct < 100 && (
                                    <span
                                      className={cn("h-full flex-1", waterfallBarClass(status))}
                                    />
                                  )}
                                </div>
                              </div>
                            )}

                            {/* Quiet 1-line inline cue for failed or active nodes */}
                            {isFailed && nr?.error_message && (
                              <div className="mt-1 flex items-center gap-1 truncate text-[10px] text-destructive">
                                <AlertCircle className="size-3 shrink-0" />
                                <span className="truncate">{nr.error_message}</span>
                              </div>
                            )}
                            {!isFailed && isActive && lastLog && (
                              <div className="mt-1 truncate font-mono text-[10px] text-muted-foreground">
                                {lastLog.message}
                              </div>
                            )}
                          </button>

                          {/* Expandable inline quick-log preview for failed / active nodes (or nodes with logs) */}
                          {(isFailed || isActive) && logs.length > 0 && (
                            <div className="border-t border-border/50 px-2.5 py-1">
                              <button
                                type="button"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  toggleNodeLogs(nodeLogKey);
                                }}
                                className="inline-flex cursor-pointer items-center gap-1 text-[10px] text-muted-foreground transition-colors hover:text-foreground"
                              >
                                <ChevronRight
                                  className={cn(
                                    "size-3 transition-transform duration-150",
                                    logsExpanded && "rotate-90",
                                  )}
                                />
                                <Terminal className="size-2.5" />
                                <span className="tabular-nums">快速日志 ({logs.length})</span>
                              </button>
                              <AnimatedDisclosure open={logsExpanded}>
                                <div className="mt-1.5 max-h-36 space-y-1 overflow-y-auto rounded-md border border-border/60 bg-muted/25 p-1.5 font-mono text-[10px] leading-relaxed">
                                  {logs.slice(-12).map((entry, idx) => (
                                    <div key={`${entry.ts}-${idx}`} className="flex items-start gap-1.5">
                                      <span className="shrink-0 tabular-nums text-muted-foreground/75">
                                        {formatLogClock(entry.ts)}
                                      </span>
                                      <span
                                        className={cn(
                                          "min-w-0 flex-1 break-words",
                                          entry.level === "error"
                                            ? "text-destructive"
                                            : entry.level === "warn"
                                              ? "text-amber-600 dark:text-amber-400"
                                              : entry.level === "success"
                                                ? "text-emerald-600 dark:text-emerald-400"
                                                : "text-foreground/85",
                                        )}
                                      >
                                        {entry.message}
                                      </span>
                                    </div>
                                  ))}
                                </div>
                              </AnimatedDisclosure>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
