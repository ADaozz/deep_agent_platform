"use client";

import { workflowQueries } from "./workflowQueries";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertCircle,
  BookOpen,
  Check,
  Clock,
  Code2,
  FileOutput,
  FileSearch,
  GitBranch,
  GitMerge,
  Loader2,
  Play,
  ShieldCheck,
  Sparkles,
  Split,
  Workflow,
  Wrench,
  ArrowRight,
  FlaskConical,
  Upload,
} from "lucide-react";
import React, { useState } from "react";

import {
  type AuthSession,
  type WorkflowNodeType,
  type WorkflowRunStatus,
  workflowsApi,
} from "@/lib/api";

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
    case "condition":
      return GitBranch;
    case "parallel":
      return Split;
    case "merge":
      return GitMerge;
    case "human_review":
      return ShieldCheck;
    case "subworkflow":
      return Workflow;
    case "output":
      return FileOutput;
    default:
      return Play;
  }
}

export function workflowStatusMeta(status: WorkflowRunStatus | undefined): {
  label: string;
  tone: string;
} {
  switch (status) {
    case "RUNNING":
      return { label: "执行中", tone: "text-indigo-600 dark:text-indigo-400" };
    case "READY":
    case "PENDING":
      return { label: "待执行", tone: "text-muted-foreground" };
    case "SKIPPED":
      return { label: "已跳过", tone: "text-muted-foreground" };
    case "WAITING_APPROVAL":
    case "WAITING_INPUT":
      return { label: "等待确认", tone: "text-amber-600 dark:text-amber-400" };
    case "COMPLETED":
      return { label: "已完成", tone: "text-emerald-600 dark:text-emerald-400" };
    case "FAILED":
      return { label: "执行失败", tone: "text-destructive" };
    case "CANCELLED":
    case "CANCELLING":
      return { label: "已取消", tone: "text-muted-foreground" };
    default:
      return { label: "就绪", tone: "text-muted-foreground" };
  }
}

/**
 * Layer 1 Conversation Workflow Card:
 * Minimal, calm inline summary shown directly inside chat when the Agent creates or edits a workflow.
 * Zero raw JSON, zero internal metrics — full graph & tuning remain behind "查看画布".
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
  const [busyAction, setBusyAction] = useState<"test" | "run" | "publish" | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const { data: workflow, isLoading, isError } = useQuery({
    ...workflowQueries(session, workflowId).detail,
    staleTime: 10_000,
  });

  const { data: runs = [] } = useQuery({
    ...workflowQueries(session, workflowId).runs(3),
    enabled: Boolean(workflow),
    staleTime: 5_000,
  });

  const { data: schedules = [] } = useQuery({
    ...workflowQueries(session, workflowId).schedules,
    enabled: Boolean(workflow && !workflow.schedules),
    staleTime: 15_000,
  });

  if (isLoading) {
    return (
      <div className="flex items-center gap-2 rounded-2xl border border-border bg-background/80 px-4 py-3 text-xs text-muted-foreground">
        <Loader2 className="size-3.5 animate-spin" />
        正在加载流程卡片…
      </div>
    );
  }
  if (isError || !workflow) return null;

  const rawNodes = workflow.draft_dsl?.nodes ?? [];
  const rawEdges = workflow.draft_dsl?.edges ?? [];
  const nodes = (() => {
    if (rawNodes.length <= 1 || rawEdges.length === 0) return rawNodes;
    const byId = new Map(rawNodes.map((n) => [n.id, n]));
    const indeg = new Map(rawNodes.map((n) => [n.id, 0]));
    const adj = new Map<string, string[]>(rawNodes.map((n) => [n.id, []]));
    for (const e of rawEdges) {
      if (byId.has(e.source) && byId.has(e.target)) {
        adj.get(e.source)!.push(e.target);
        indeg.set(e.target, (indeg.get(e.target) ?? 0) + 1);
      }
    }
    const queue = rawNodes.filter((n) => (indeg.get(n.id) ?? 0) === 0).map((n) => n.id);
    const ordered: typeof rawNodes = [];
    const seen = new Set<string>();
    while (queue.length > 0) {
      const id = queue.shift()!;
      if (seen.has(id)) continue;
      seen.add(id);
      const spec = byId.get(id);
      if (spec) ordered.push(spec);
      for (const nxt of adj.get(id) ?? []) {
        const deg = (indeg.get(nxt) ?? 1) - 1;
        indeg.set(nxt, deg);
        if (deg === 0) queue.push(nxt);
      }
    }
    for (const n of rawNodes) {
      if (!seen.has(n.id)) ordered.push(n);
    }
    return ordered;
  })();
  const visibleNodes = nodes.slice(0, 5);
  const overflowCount = Math.max(0, nodes.length - visibleNodes.length);
  const latestRun = runs[0];
  const activeSchedule = (workflow.schedules ?? schedules).find((s) => s.status === "active");
  const statusInfo = latestRun ? workflowStatusMeta(latestRun.status) : null;

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["workflow", session.tenantId, workflowId] });
    void queryClient.invalidateQueries({ queryKey: ["workflow-runs", session.tenantId, workflowId] });
    void queryClient.invalidateQueries({ queryKey: ["workflows", session.tenantId] });
    void queryClient.invalidateQueries({ queryKey: ["attention"] });
    onWorkflowChanged?.();
  };

  const handlePublish = async () => {
    setBusyAction("publish");
    setNotice(null);
    try {
      const ver = await workflowsApi(session).publish(workflowId);
      setNotice(`已保存 v${ver.version_num}`);
      refresh();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "发布失败");
    } finally {
      setBusyAction(null);
    }
  };

  const handleRun = async (triggerType: "test" | "manual") => {
    setBusyAction(triggerType === "test" ? "test" : "run");
    setNotice(null);
    try {
      const run = await workflowsApi(session).startRun(workflowId, {
        trigger_type: triggerType,
        version_id: triggerType === "manual" ? workflow.published_version_id : null,
      });
      refresh();
      if (run.status === "WAITING_APPROVAL" || run.status === "WAITING_INPUT") {
        setNotice("流程暂停，等待人工确认");
        onOpenCanvas(workflowId, run.workflow_run_id);
      } else if (run.status === "COMPLETED") {
        setNotice(triggerType === "test" ? "试运行通过" : "运行完成");
      } else if (run.status === "FAILED") {
        setNotice("运行未完成，可在画布查看详情");
      } else {
        setNotice("已启动运行");
      }
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "启动失败");
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div
      data-testid={`workflow-card-${workflowId}`}
      className="max-w-full rounded-2xl border border-border/80 bg-background/90 p-4 shadow-xs transition-colors"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <Workflow className="size-4 shrink-0 text-indigo-600 dark:text-indigo-400" />
            <span className="truncate text-sm font-medium text-foreground">{workflow.name}</span>
            <span className="rounded-full bg-muted px-2 py-0.5 text-[11px] text-muted-foreground">
              {workflow.latest_version_num > 0 ? `v${workflow.latest_version_num}` : "草稿"}
            </span>
            {activeSchedule && (
              <span className="inline-flex items-center gap-1 rounded-full bg-indigo-500/10 px-2 py-0.5 text-[11px] text-indigo-600 dark:text-indigo-400">
                <Clock className="size-3" />
                定时运行
              </span>
            )}
          </div>
          {workflow.description && (
            <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">{workflow.description}</p>
          )}
        </div>

        {statusInfo && (
          <button
            type="button"
            onClick={() => onOpenCanvas(workflowId, latestRun?.workflow_run_id)}
            className={`inline-flex shrink-0 items-center gap-1 rounded-full bg-muted/70 px-2.5 py-1 text-[11px] font-medium hover:bg-muted ${statusInfo.tone}`}
          >
            {latestRun?.status === "RUNNING" ? (
              <Loader2 className="size-3 animate-spin" />
            ) : latestRun?.status === "COMPLETED" ? (
              <Check className="size-3" />
            ) : latestRun?.status === "FAILED" ? (
              <AlertCircle className="size-3" />
            ) : null}
            {statusInfo.label}
          </button>
        )}
      </div>

      {/* Concise step list */}
      {visibleNodes.length > 0 && (
        <div className="mt-3 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
          {visibleNodes.map((node, idx) => {
            const Icon = nodeTypeIcon(node.type);
            return (
              <React.Fragment key={node.id}>
                <span className="inline-flex max-w-[160px] items-center gap-1 rounded-lg border border-border/70 bg-muted/40 px-2 py-1 text-[11px] text-foreground/90">
                  <Icon className="size-3 shrink-0 text-muted-foreground" />
                  <span className="truncate">{node.title || node.id}</span>
                </span>
                {idx < visibleNodes.length - 1 && (
                  <ArrowRight className="size-3 shrink-0 text-muted-foreground/60" />
                )}
              </React.Fragment>
            );
          })}
          {overflowCount > 0 && (
            <span className="rounded-lg bg-muted/50 px-2 py-1 text-[11px] text-muted-foreground">
              +{overflowCount} 步
            </span>
          )}
        </div>
      )}

      {/* Calm action row */}
      <div className="mt-3.5 flex flex-wrap items-center justify-between gap-2 border-t border-border/60 pt-3">
        <div className="flex flex-wrap items-center gap-1.5">
          <button
            type="button"
            disabled={busyAction !== null}
            onClick={() => void handleRun("test")}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-muted disabled:opacity-50"
          >
            {busyAction === "test" ? <Loader2 className="size-3.5 animate-spin" /> : <FlaskConical className="size-3.5" />}
            试运行
          </button>
          <button
            type="button"
            disabled={busyAction !== null}
            onClick={() => void handleRun("manual")}
            className="inline-flex items-center gap-1.5 rounded-lg bg-neutral-900 px-2.5 py-1.5 text-xs font-medium text-white transition-colors hover:bg-neutral-800 disabled:opacity-50 dark:bg-neutral-100 dark:text-neutral-900 dark:hover:bg-neutral-200"
          >
            {busyAction === "run" ? <Loader2 className="size-3.5 animate-spin" /> : <Play className="size-3.5" />}
            运行
          </button>
          {workflow.latest_version_num === 0 && (
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() => void handlePublish()}
              className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-muted disabled:opacity-50"
            >
              {busyAction === "publish" ? <Loader2 className="size-3.5 animate-spin" /> : <Upload className="size-3.5" />}
              保存发布
            </button>
          )}
        </div>

        <div className="flex items-center gap-2">
          {notice && <span className="text-[11px] text-muted-foreground">{notice}</span>}
          <button
            type="button"
            onClick={() => onOpenCanvas(workflowId, latestRun?.workflow_run_id)}
            className="rounded-lg px-2.5 py-1.5 text-xs font-medium text-indigo-600 transition-colors hover:bg-indigo-500/10 dark:text-indigo-400"
          >
            查看画布
          </button>
        </div>
      </div>
    </div>
  );
}
