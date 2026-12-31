"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  BookOpen,
  Clock,
  Code2,
  FileOutput,
  FileSearch,
  GitBranch,
  GitMerge,
  Globe,
  Layers,
  Loader2,
  Lock,
  Play,
  ShieldCheck,
  Sparkles,
  Upload,
  Webhook,
  Workflow,
  Wrench,
} from "lucide-react";
import React, { useEffect, useMemo, useRef, useState } from "react";

import {
  type AuthSession,
  type WorkflowNodeRunItem,
  type WorkflowNodeType,
  type WorkflowRunItem,
  type WorkflowRunStatus,
  workflowsApi,
} from "@/lib/api";
import { formatRelativeActivity } from "@/lib/navigation";
import { formatDurationMs } from "./workflowMetrics";
import { analyzeWorkflowTopology } from "./workflowMiniGraph";
import { WorkflowMiniTopology } from "./WorkflowMiniTopology";
import { workflowQueries } from "./workflowQueries";
import {
  isActiveWorkflowRunStatus,
  isWaitingWorkflowRunStatus,
  workflowStatusMeta,
} from "./workflowRunStatus";

export { workflowStatusMeta };

const WORKFLOW_ID_RE = /\bwf_[a-f0-9]{20}\b/g;

export function extractWorkflowIds(text: string): string[] {
  if (!text) return [];
  const matches = text.match(WORKFLOW_ID_RE);
  if (!matches) return [];
  return Array.from(new Set(matches)).slice(0, 3);
}

export function nodeTypeIcon(type: WorkflowNodeType) {
  switch (type) {
    case "file_parse":
      return FileSearch;
    case "llm":
      return Sparkles;
    case "code":
      return Code2;
    case "knowledge":
      return BookOpen;
    case "tool":
      return Wrench;
    case "http_request":
      return Globe;
    case "condition":
      return GitBranch;
    case "merge":
      return GitMerge;
    case "human_review":
      return ShieldCheck;
    case "subworkflow":
      return Workflow;
    case "timer":
      return Clock;
    case "for_each":
      return Layers;
    case "resource_lease":
      return Lock;
    case "output":
      return FileOutput;
    default:
      return Play;
  }
}

export function nodeSpecIcon(type: WorkflowNodeType, httpEntryKind?: "web_collect" | "api_request") {
  if (type === "http_request") {
    return httpEntryKind === "api_request" ? Webhook : Globe;
  }
  return nodeTypeIcon(type);
}

function statusDotClass(status: WorkflowRunStatus | null | undefined): string {
  switch (status) {
    case "RUNNING":
      return "bg-sky-500";
    case "COMPLETED":
      return "bg-emerald-500";
    case "WAITING_APPROVAL":
    case "WAITING_INPUT":
    case "CANCELLING":
      return "bg-amber-500";
    case "FAILED":
      return "bg-destructive";
    default:
      return "bg-muted-foreground/50";
  }
}

type CardNotice = {
  tone: "success" | "error" | "info";
  text: string;
};

/**
 * Layer 1 Conversation Workflow Card:
 * Calm, truthful inline workflow summary embedded directly in chat.
 * Renders real layered DAG topology (preserving branches, parallelism, and loops)
 * and real execution telemetry — full editing remains behind "查看画布".
 */
export function WorkflowCard({
  session,
  workflowId,
  onOpenCanvas,
  onWorkflowChanged,
}: {
  session: AuthSession;
  workflowId: string;
  onOpenCanvas: (workflowId: string, runId?: string | null) => void;
  onWorkflowChanged?: () => void;
}) {
  const queryClient = useQueryClient();
  const [busyAction, setBusyAction] = useState<"run" | "publish" | null>(null);
  const [notice, setNotice] = useState<CardNotice | null>(null);
  const [observedActiveRunId, setObservedActiveRunId] = useState<string | null>(null);

  const queries = workflowQueries(session, workflowId);

  const { data: workflow, isLoading, isError } = useQuery({
    ...queries.detail,
    staleTime: 10_000,
  });

  const { data: runs = [] } = useQuery({
    ...queries.runs(3),
    enabled: Boolean(workflow),
    staleTime: 5_000,
    refetchInterval: (q) => (isActiveWorkflowRunStatus(q.state.data?.[0]?.status) ? 2500 : false),
  });

  const { data: schedules = [] } = useQuery({
    ...queries.schedules,
    enabled: Boolean(workflow && !workflow.schedules),
    staleTime: 15_000,
  });

  const latestRun = runs[0];
  const latestRunIsActive = Boolean(latestRun && isActiveWorkflowRunStatus(latestRun.status));

  useEffect(() => {
    setObservedActiveRunId(null);
    setNotice(null);
    prevDetailStatusRef.current = undefined;
  }, [session.tenantId, session.principalId, workflowId]);

  useEffect(() => {
    if (latestRunIsActive && latestRun) {
      setObservedActiveRunId(latestRun.workflow_run_id);
    }
  }, [latestRunIsActive, latestRun]);

  const trackedRunId =
    latestRun && (latestRunIsActive || observedActiveRunId === latestRun.workflow_run_id)
      ? latestRun.workflow_run_id
      : null;

  const { data: activeRunDetail } = useQuery({
    ...(trackedRunId
      ? queries.runDetail(trackedRunId)
      : {
          queryKey: ["workflow-run-detail", session.tenantId, "idle", session.principalId] as const,
          queryFn: async () => null as WorkflowRunItem | null,
        }),
    enabled: Boolean(workflow && latestRun && latestRunIsActive),
    refetchInterval: (q) => {
      const status = q.state.data?.status ?? latestRun?.status;
      return isActiveWorkflowRunStatus(status) ? 1500 : false;
    },
    staleTime: 1_000,
  });

  const prevDetailStatusRef = useRef<WorkflowRunStatus | undefined>(undefined);
  useEffect(() => {
    const nextStatus = activeRunDetail?.status;
    if (
      prevDetailStatusRef.current &&
      isActiveWorkflowRunStatus(prevDetailStatusRef.current) &&
      nextStatus &&
      !isActiveWorkflowRunStatus(nextStatus)
    ) {
      void queryClient.invalidateQueries({ queryKey: ["workflow-runs", session.tenantId, workflowId] });
      void queryClient.invalidateQueries({ queryKey: ["workflows-list-all", session.tenantId] });
    }
    prevDetailStatusRef.current = nextStatus;
  }, [activeRunDetail?.status, queryClient, session.tenantId, workflowId]);

  const effectiveRun =
    activeRunDetail && latestRun && activeRunDetail.workflow_run_id === latestRun.workflow_run_id
      ? activeRunDetail
      : latestRun;

  const nodeRunMap = useMemo(() => {
    const runNodes = effectiveRun?.nodes;
    if (!runNodes || runNodes.length === 0) return undefined;
    const map = new Map<string, WorkflowNodeRunItem>();
    for (const nr of runNodes) {
      const existing = map.get(nr.node_id);
      if (!existing || nr.attempt >= existing.attempt) {
        map.set(nr.node_id, nr);
      }
    }
    return map;
  }, [effectiveRun?.nodes]);

  const topologySummary = useMemo(
    () => analyzeWorkflowTopology(workflow?.draft_dsl),
    [workflow?.draft_dsl],
  );

  const structureSummaryLine = useMemo(() => {
    if (topologySummary.nodeCount === 0) return null;
    const cues: string[] = [];
    if (topologySummary.hasParallel) cues.push("并行");
    if (topologySummary.conditionCount > 0) cues.push("条件分支");
    if (topologySummary.loopCount > 0) cues.push("循环");
    if (topologySummary.humanReviewCount > 0) cues.push("人工确认");
    if (topologySummary.subworkflowCount > 0) cues.push("子流程");
    if (cues.length === 0) return null;
    return `${topologySummary.nodeCount} 个节点 · ${cues.join(" · ")}`;
  }, [topologySummary]);

  if (isLoading) {
    return (
      <div className="flex items-center gap-2 rounded-xl border border-border/80 bg-card/80 px-4 py-3 text-xs text-muted-foreground">
        <Loader2 className="size-3.5 animate-spin" />
        正在加载流程卡片…
      </div>
    );
  }
  if (isError || !workflow) return null;

  const activeSchedule = (workflow.schedules ?? schedules).find((s) => s.status === "active");
  const statusInfo = effectiveRun ? workflowStatusMeta(effectiveRun.status) : null;
  const runIsActive = isActiveWorkflowRunStatus(effectiveRun?.status);

  const stepProgress = (() => {
    if (!nodeRunMap || nodeRunMap.size === 0) return null;
    let completed = 0;
    let skipped = 0;
    for (const nr of nodeRunMap.values()) {
      if (nr.status === "COMPLETED") completed += 1;
      else if (nr.status === "SKIPPED") skipped += 1;
    }
    const rawTotal = Math.max(topologySummary.nodeCount, nodeRunMap.size);
    const total = Math.max(1, rawTotal - skipped);
    return { completed: Math.min(total, completed), total };
  })();

  const runDuration = (() => {
    if (!effectiveRun?.started_at || !effectiveRun?.completed_at) return null;
    const start = Date.parse(effectiveRun.started_at);
    const end = Date.parse(effectiveRun.completed_at);
    if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return null;
    return formatDurationMs(end - start);
  })();

  const runRelativeTime = effectiveRun
    ? formatRelativeActivity(effectiveRun.completed_at ?? effectiveRun.started_at ?? effectiveRun.created_at)
    : "";

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["workflow", session.tenantId, workflowId] });
    void queryClient.invalidateQueries({ queryKey: ["workflow-runs", session.tenantId, workflowId] });
    void queryClient.invalidateQueries({ queryKey: ["workflows", session.tenantId] });
    void queryClient.invalidateQueries({ queryKey: ["workflows-list-all", session.tenantId] });
    void queryClient.invalidateQueries({ queryKey: ["attention"] });
    onWorkflowChanged?.();
  };

  const handlePublish = async () => {
    setBusyAction("publish");
    setNotice(null);
    try {
      const ver = await workflowsApi(session).publish(workflowId);
      setNotice({ tone: "success", text: `已发布 v${ver.version_num}` });
      refresh();
    } catch (err) {
      setNotice({ tone: "error", text: err instanceof Error ? err.message : "发布失败" });
    } finally {
      setBusyAction(null);
    }
  };

  const handleRun = async () => {
    const hasRequiredInputs = Object.values(workflow.draft_dsl?.inputs ?? {}).some((spec) =>
      Boolean(spec?.required),
    );
    if (hasRequiredInputs) {
      setNotice({ tone: "info", text: "该工作流需要填写输入参数，已在画布打开" });
      onOpenCanvas(workflowId, null);
      return;
    }

    setBusyAction("run");
    setNotice(null);
    try {
      const run = await workflowsApi(session).startRun(workflowId, {
        trigger_type: "manual",
        version_id: workflow.published_version_id,
      });
      if (isActiveWorkflowRunStatus(run.status)) {
        setObservedActiveRunId(run.workflow_run_id);
      }
      refresh();
      if (isWaitingWorkflowRunStatus(run.status)) {
        setNotice({ tone: "info", text: "流程暂停，等待人工确认" });
        onOpenCanvas(workflowId, run.workflow_run_id);
      } else if (run.status === "COMPLETED") {
        setNotice({ tone: "success", text: "运行完成" });
      } else if (run.status === "FAILED") {
        setNotice({ tone: "error", text: run.error_message || "运行未完成，可在画布查看详情" });
      } else {
        setNotice({ tone: "info", text: "已启动运行" });
      }
    } catch (err) {
      setNotice({ tone: "error", text: err instanceof Error ? err.message : "启动失败" });
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div
      data-testid={`workflow-card-${workflowId}`}
      className="max-w-full rounded-xl border border-border/80 bg-card/90 p-3.5 transition-colors duration-150 ease-out"
    >
      {/* Header: Title + Quiet Metadata | Live Telemetry */}
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <Workflow className="size-3.5 shrink-0 text-muted-foreground" aria-hidden="true" />
            <span className="truncate text-sm font-medium text-foreground">{workflow.name}</span>
            <span className="shrink-0 rounded border border-border/70 px-1.5 py-px font-mono text-[10.5px] tabular-nums text-muted-foreground">
              {workflow.latest_version_num > 0 ? `v${workflow.latest_version_num}` : "草稿"}
            </span>
            {workflow.archived && (
              <span className="shrink-0 text-[11px] text-muted-foreground">已归档</span>
            )}
            {activeSchedule && (
              <span className="inline-flex shrink-0 items-center gap-1 text-[11px] text-muted-foreground">
                <Clock className="size-3" aria-hidden="true" />
                <span>定时</span>
              </span>
            )}
          </div>
          {workflow.description && (
            <p className="mt-1 line-clamp-1 text-xs text-muted-foreground">{workflow.description}</p>
          )}
        </div>

        {effectiveRun && statusInfo && (
          <button
            type="button"
            onClick={() => onOpenCanvas(workflowId, effectiveRun.workflow_run_id)}
            className="inline-flex shrink-0 cursor-pointer items-center gap-1.5 rounded-md px-1.5 py-0.5 text-xs transition-colors duration-150 ease-out hover:bg-muted/80"
          >
            <span
              aria-hidden="true"
              className={`size-1.5 shrink-0 rounded-full ${statusDotClass(effectiveRun.status)}`}
            />
            <span className={`font-medium ${statusInfo.tone}`}>{statusInfo.label}</span>
            {stepProgress && (
              <>
                <span aria-hidden="true" className="text-muted-foreground/45">·</span>
                <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                  {stepProgress.completed}/{stepProgress.total}
                </span>
              </>
            )}
            {runDuration ? (
              <>
                <span aria-hidden="true" className="text-muted-foreground/45">·</span>
                <span className="font-mono text-[11px] tabular-nums text-muted-foreground">
                  {runDuration}
                </span>
              </>
            ) : runRelativeTime ? (
              <>
                <span aria-hidden="true" className="text-muted-foreground/45">·</span>
                <span className="text-[11px] tabular-nums text-muted-foreground">
                  {runRelativeTime}
                </span>
              </>
            ) : null}
          </button>
        )}
      </div>

      {/* Truthful Layered DAG Mini Topology */}
      {topologySummary.nodeCount > 0 && (
        <div className="mt-2.5 space-y-1">
          {structureSummaryLine && (
            <div className="text-[11px] tabular-nums text-muted-foreground">
              {structureSummaryLine}
            </div>
          )}
          <WorkflowMiniTopology
            dsl={workflow.draft_dsl}
            nodeRunMap={nodeRunMap}
            variant="card"
            onSelectNode={() => onOpenCanvas(workflowId, effectiveRun?.workflow_run_id)}
          />
        </div>
      )}

      {/* Compact single-line error telemetry when latest run failed */}
      {effectiveRun?.status === "FAILED" && effectiveRun.error_message && (
        <div
          role="alert"
          className="mt-2.5 flex items-center gap-1.5 rounded-md border border-destructive/25 bg-destructive/[0.04] px-2.5 py-1.5 text-[11px] text-destructive"
        >
          <AlertCircle className="size-3.5 shrink-0" aria-hidden="true" />
          <span className="truncate">{effectiveRun.error_message}</span>
        </div>
      )}

      {/* Clean Action Bar */}
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-border/60 pt-2.5">
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            disabled={workflow.archived || busyAction !== null || runIsActive}
            onClick={() => void handleRun()}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-border/80 bg-background px-2.5 py-1 text-xs font-medium text-foreground transition-colors duration-150 ease-out hover:bg-muted disabled:cursor-not-allowed disabled:opacity-45"
          >
            {busyAction === "run" ? (
              <Loader2 className="size-3.5 animate-spin" />
            ) : (
              <Play className="size-3" />
            )}
            运行
          </button>
          {workflow.latest_version_num === 0 && (
            <button
              type="button"
              disabled={workflow.archived || busyAction !== null}
              onClick={() => void handlePublish()}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-border/80 bg-background px-2.5 py-1 text-xs font-medium text-foreground transition-colors duration-150 ease-out hover:bg-muted disabled:cursor-not-allowed disabled:opacity-45"
            >
              {busyAction === "publish" ? (
                <Loader2 className="size-3.5 animate-spin" />
              ) : (
                <Upload className="size-3" />
              )}
              发布
            </button>
          )}
        </div>

        <div className="flex min-w-0 items-center gap-2">
          {notice && (
            <span
              className={`max-w-[220px] truncate text-[11px] ${
                notice.tone === "error"
                  ? "text-destructive"
                  : notice.tone === "success"
                    ? "text-emerald-600 dark:text-emerald-400"
                    : "text-muted-foreground"
              }`}
              title={notice.text}
            >
              {notice.text}
            </span>
          )}
          <button
            type="button"
            onClick={() => onOpenCanvas(workflowId, effectiveRun?.workflow_run_id)}
            className="shrink-0 cursor-pointer rounded-lg bg-neutral-900 px-2.5 py-1 text-xs font-medium text-white transition-colors duration-150 ease-out hover:bg-neutral-800 dark:bg-neutral-100 dark:text-neutral-900 dark:hover:bg-neutral-200"
          >
            查看画布
          </button>
        </div>
      </div>
    </div>
  );
}
