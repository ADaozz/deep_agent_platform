import type { WorkflowRunStatus } from "@/lib/api";

/**
 * Single Source of Truth for workflow execution status classification,
 * user-facing Chinese labels/tones, and canvas edge flow derivation.
 *
 * Pure domain module: zero React, DOM, or transport dependencies.
 */

export const ACTIVE_WORKFLOW_RUN_STATUSES: ReadonlySet<WorkflowRunStatus> = new Set([
  "PENDING",
  "READY",
  "RUNNING",
  "WAITING_APPROVAL",
  "WAITING_INPUT",
  "CANCELLING",
]);

export const WAITING_WORKFLOW_RUN_STATUSES: ReadonlySet<WorkflowRunStatus> = new Set([
  "WAITING_APPROVAL",
  "WAITING_INPUT",
]);

export const TERMINAL_WORKFLOW_RUN_STATUSES: ReadonlySet<WorkflowRunStatus> = new Set([
  "COMPLETED",
  "FAILED",
  "CANCELLED",
]);

export function isActiveWorkflowRunStatus(status: WorkflowRunStatus | null | undefined): boolean {
  return Boolean(status && ACTIVE_WORKFLOW_RUN_STATUSES.has(status));
}

export function isWaitingWorkflowRunStatus(status: WorkflowRunStatus | null | undefined): boolean {
  return Boolean(status && WAITING_WORKFLOW_RUN_STATUSES.has(status));
}

export function isTerminalWorkflowRunStatus(status: WorkflowRunStatus | null | undefined): boolean {
  return Boolean(status && TERMINAL_WORKFLOW_RUN_STATUSES.has(status));
}

export interface WorkflowStatusMeta {
  label: string;
  tone: string;
}

export function workflowStatusMeta(status: WorkflowRunStatus | null | undefined): WorkflowStatusMeta {
  switch (status) {
    case "RUNNING":
      return { label: "执行中", tone: "text-indigo-600 dark:text-indigo-400" };
    case "READY":
    case "PENDING":
      return { label: "待执行", tone: "text-muted-foreground" };
    case "SKIPPED":
      return { label: "已跳过", tone: "text-muted-foreground" };
    case "WAITING_APPROVAL":
      return { label: "等待确认", tone: "text-amber-600 dark:text-amber-400" };
    case "WAITING_INPUT":
      return { label: "等待输入", tone: "text-amber-600 dark:text-amber-400" };
    case "COMPLETED":
      return { label: "已完成", tone: "text-emerald-600 dark:text-emerald-400" };
    case "FAILED":
      return { label: "执行失败", tone: "text-destructive" };
    case "CANCELLING":
      return { label: "取消中", tone: "text-amber-600 dark:text-amber-400" };
    case "CANCELLED":
      return { label: "已取消", tone: "text-muted-foreground" };
    default:
      return { label: "就绪", tone: "text-muted-foreground" };
  }
}

export type WorkflowEdgeFlowState =
  | "idle"
  | "running"
  | "waiting"
  | "completed"
  | "failed"
  | "skipped"
  | "loop_back";

export interface DeriveEdgeFlowOptions {
  /** For outgoing edges from a completed `condition` node: true if matched, false if untaken. */
  branchMatched?: boolean;
  /** For `loop_back` edges: true when a loop iteration has actively fired. */
  loopActive?: boolean;
}

export function deriveEdgeFlowState(
  srcStatus: WorkflowRunStatus | undefined,
  tgtStatus: WorkflowRunStatus | undefined,
  isLoopBack: boolean,
  options?: DeriveEdgeFlowOptions,
): WorkflowEdgeFlowState {
  if (isLoopBack) return "loop_back";
  if (options?.branchMatched === false) {
    return tgtStatus === "SKIPPED" ? "skipped" : "idle";
  }
  if (srcStatus === "COMPLETED" && (tgtStatus === "RUNNING" || tgtStatus === "READY")) {
    return "running";
  }
  if (srcStatus === "COMPLETED" && isWaitingWorkflowRunStatus(tgtStatus)) {
    return "waiting";
  }
  if (srcStatus === "COMPLETED" && tgtStatus === "FAILED") {
    return "failed";
  }
  if (srcStatus === "COMPLETED" && tgtStatus === "COMPLETED") {
    return "completed";
  }
  if (tgtStatus === "SKIPPED") {
    return "skipped";
  }
  return "idle";
}
