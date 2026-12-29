import type {
  WorkflowDSL,
  WorkflowNodeRunItem,
  WorkflowRunItem,
  WorkflowRunStatus,
} from "@/lib/api";
import {
  isActiveWorkflowRunStatus,
  isWaitingWorkflowRunStatus,
  workflowStatusMeta,
} from "./workflowRunStatus";

/**
 * Pure domain state machine and live progress derivation for workflow execution tracking.
 * Zero React, React Query, or React Flow dependencies.
 */

export const WORKFLOW_ACTIVE_RUN_POLL_MS = 800;
export const WORKFLOW_ACTIVE_RUNS_LIST_POLL_MS = 2000;
export const WORKFLOW_IDLE_RUNS_LIST_POLL_MS = 4000;

export type RunSelectionMode = "follow-latest" | "pinned";

export interface RunTrackerState {
  mode: RunSelectionMode;
  pinnedRunId: string | null;
  starting: boolean;
  /** Preserved selection prior to an in-flight manual start so start_failure rolls back losslessly. */
  preStartSelection?: { mode: RunSelectionMode; pinnedRunId: string | null } | null;
  /**
   * Watermark of the latest observed active run ID.
   * Used to distinguish "still the same active run while user inspects history"
   * from "a brand-new active run has just started".
   */
  knownLatestActiveRunId: string | null;
  /** True after the initial runs snapshot (or a manual start) has seeded the watermark. */
  hasSyncedRuns: boolean;
}

export type RunTrackerAction =
  | { type: "sync_runs"; runs: readonly WorkflowRunItem[] }
  | { type: "start_request" }
  | { type: "start_success"; runId: string; isActive: boolean }
  | { type: "start_failure" }
  | { type: "pin_history"; runId: string; latestActiveRunId: string | null }
  | { type: "follow_latest"; latestActiveRunId: string | null }
  | { type: "external_select"; runId: string; latestActiveRunId: string | null };

export function createInitialRunTrackerState(initialRunId: string | null = null): RunTrackerState {
  return {
    mode: initialRunId ? "pinned" : "follow-latest",
    pinnedRunId: initialRunId,
    starting: false,
    knownLatestActiveRunId: null,
    hasSyncedRuns: false,
  };
}

export function findLatestActiveRun(runs: readonly WorkflowRunItem[]): WorkflowRunItem | null {
  return runs.find((run) => isActiveWorkflowRunStatus(run.status)) ?? null;
}

export function reduceRunTracker(state: RunTrackerState, action: RunTrackerAction): RunTrackerState {
  switch (action.type) {
    case "start_request":
      return {
        ...state,
        preStartSelection: { mode: state.mode, pinnedRunId: state.pinnedRunId },
        mode: "follow-latest",
        pinnedRunId: null,
        starting: true,
      };

    case "start_success":
      return {
        mode: "follow-latest",
        pinnedRunId: null,
        starting: false,
        preStartSelection: null,
        knownLatestActiveRunId: action.isActive ? action.runId : null,
        hasSyncedRuns: true,
      };

    case "start_failure":
      if (!state.starting) return state;
      return {
        ...state,
        mode: state.preStartSelection?.mode ?? state.mode,
        pinnedRunId: state.preStartSelection?.pinnedRunId ?? state.pinnedRunId,
        preStartSelection: null,
        starting: false,
      };

    case "pin_history":
      return {
        ...state,
        mode: "pinned",
        pinnedRunId: action.runId,
        starting: false,
        knownLatestActiveRunId: action.latestActiveRunId ?? state.knownLatestActiveRunId,
      };

    case "follow_latest":
      return {
        ...state,
        mode: "follow-latest",
        pinnedRunId: null,
        starting: false,
        knownLatestActiveRunId: action.latestActiveRunId,
        hasSyncedRuns: true,
      };

    case "external_select":
      return {
        ...state,
        mode: "pinned",
        pinnedRunId: action.runId,
        starting: false,
        knownLatestActiveRunId: action.latestActiveRunId ?? state.knownLatestActiveRunId,
      };

    case "sync_runs": {
      if (state.starting) return state;
      const latestActiveId = findLatestActiveRun(action.runs)?.workflow_run_id ?? null;

      // First snapshot seeds the active watermark without overriding an explicit initialRunId.
      if (!state.hasSyncedRuns) {
        return {
          ...state,
          knownLatestActiveRunId: latestActiveId,
          hasSyncedRuns: true,
        };
      }

      // A newly started active run always takes over the canvas, even if the user was viewing history.
      if (latestActiveId !== null && latestActiveId !== state.knownLatestActiveRunId) {
        return {
          ...state,
          mode: "follow-latest",
          pinnedRunId: null,
          knownLatestActiveRunId: latestActiveId,
        };
      }

      // Once the active run settles into a terminal state, reset the watermark so a later run or resume is detected.
      if (latestActiveId === null && state.knownLatestActiveRunId !== null) {
        return {
          ...state,
          knownLatestActiveRunId: null,
        };
      }

      return state;
    }
  }
}

export function resolveTrackedRunId(
  state: RunTrackerState,
  runs: readonly WorkflowRunItem[],
): string | null {
  if (state.starting) return null;
  if (state.mode === "pinned" && state.pinnedRunId) {
    return state.pinnedRunId;
  }
  return findLatestActiveRun(runs)?.workflow_run_id ?? runs[0]?.workflow_run_id ?? null;
}

/**
 * High-frequency polling while the tracked run is active; zero polling once terminal.
 */
export function resolveRunDetailPollInterval(
  detailStatus: WorkflowRunStatus | null | undefined,
  summaryStatus: WorkflowRunStatus | null | undefined,
): number | false {
  const effectiveStatus = detailStatus ?? summaryStatus;
  return isActiveWorkflowRunStatus(effectiveStatus) ? WORKFLOW_ACTIVE_RUN_POLL_MS : false;
}

export function resolveRunsListPollInterval(
  hasActiveExecution: boolean,
  agentBusy: boolean,
  starting: boolean,
): number {
  return hasActiveExecution || agentBusy || starting
    ? WORKFLOW_ACTIVE_RUNS_LIST_POLL_MS
    : WORKFLOW_IDLE_RUNS_LIST_POLL_MS;
}

export function upsertRunInList(
  runs: readonly WorkflowRunItem[] | undefined,
  run: WorkflowRunItem,
  limit = 20,
): WorkflowRunItem[] {
  const existing = runs ?? [];
  const next = [run, ...existing.filter((item) => item.workflow_run_id !== run.workflow_run_id)];
  return next.slice(0, limit);
}

export interface WorkflowLiveFocusNode {
  nodeId: string;
  title: string;
  status: WorkflowRunStatus;
  attempt: number;
}

export interface WorkflowLiveProgressViewModel {
  kind: "starting" | "running" | "waiting" | "cancelling" | "background-active";
  runId: string | null;
  runShortLabel: string | null;
  status: WorkflowRunStatus | null;
  statusLabel: string;
  headline: string;
  completedCount: number;
  totalCount: number;
  percent: number;
  focusNodeIds: string[];
  focusNodes?: WorkflowLiveFocusNode[];
  startedAt?: string | null;
  loopProgress?: { current: number; max: number } | null;
  isViewingHistory: boolean;
}

export interface DeriveWorkflowRunProgressInput {
  starting: boolean;
  activeDsl: WorkflowDSL | null;
  runDetail: WorkflowRunItem | null | undefined;
  activeExecution: WorkflowRunItem | null;
  resolvedRunId: string | null;
}

function formatRunShortLabel(runId: string | null | undefined): string | null {
  return runId ? `#${runId.slice(-6)}` : null;
}

function formatNodeName(
  node: WorkflowNodeRunItem,
  titleMap: ReadonlyMap<string, string>,
  includeAttempt: boolean,
): string {
  const base = titleMap.get(node.node_id) || node.node_id;
  return includeAttempt && node.attempt > 1 ? `${base}（第 ${node.attempt} 轮）` : base;
}

function formatNodeGroup(
  nodes: readonly WorkflowNodeRunItem[],
  titleMap: ReadonlyMap<string, string>,
  includeAttempt = false,
): string {
  if (nodes.length === 0) return "";
  if (nodes.length === 1) return formatNodeName(nodes[0], titleMap, includeAttempt);
  if (nodes.length === 2) {
    return `${formatNodeName(nodes[0], titleMap, includeAttempt)}、${formatNodeName(nodes[1], titleMap, includeAttempt)}`;
  }
  return `${formatNodeName(nodes[0], titleMap, includeAttempt)} 等 ${nodes.length} 个节点`;
}

export function deriveWorkflowRunProgress({
  starting,
  activeDsl,
  runDetail,
  activeExecution,
  resolvedRunId,
}: DeriveWorkflowRunProgressInput): WorkflowLiveProgressViewModel | null {
  const dslNodes = activeDsl?.nodes ?? [];
  const dslOrder = new Map<string, number>();
  const titleMap = new Map<string, string>();
  dslNodes.forEach((n, idx) => {
    dslOrder.set(n.id, idx);
    titleMap.set(n.id, n.title?.trim() || n.id);
  });

  if (starting) {
    const firstNodeId = dslNodes[0]?.id;
    return {
      kind: "starting",
      runId: null,
      runShortLabel: null,
      status: "PENDING",
      statusLabel: "启动中",
      headline: "正在启动工作流…",
      completedCount: 0,
      totalCount: Math.max(1, dslNodes.length),
      percent: 0,
      focusNodeIds: firstNodeId ? [firstNodeId] : [],
      isViewingHistory: false,
    };
  }

  // User pinned an older run while a newer execution is actively running in the background.
  if (activeExecution && resolvedRunId && resolvedRunId !== activeExecution.workflow_run_id) {
    const shortLabel = formatRunShortLabel(activeExecution.workflow_run_id);
    const meta = workflowStatusMeta(activeExecution.status);
    return {
      kind: "background-active",
      runId: activeExecution.workflow_run_id,
      runShortLabel: shortLabel,
      status: activeExecution.status,
      statusLabel: meta.label,
      headline: `后台运行中（${meta.label}）`,
      completedCount: 0,
      totalCount: Math.max(1, dslNodes.length),
      percent: 0,
      focusNodeIds: [],
      isViewingHistory: true,
    };
  }

  const effectiveRun =
    runDetail && (!resolvedRunId || runDetail.workflow_run_id === resolvedRunId)
      ? runDetail
      : activeExecution && activeExecution.workflow_run_id === resolvedRunId
        ? activeExecution
        : null;

  if (!effectiveRun || !isActiveWorkflowRunStatus(effectiveRun.status)) {
    return null;
  }

  const orderedNodes = [...(effectiveRun.nodes ?? [])].sort((a, b) => {
    const ia = dslOrder.get(a.node_id) ?? Number.MAX_SAFE_INTEGER;
    const ib = dslOrder.get(b.node_id) ?? Number.MAX_SAFE_INTEGER;
    return ia - ib;
  });

  const runningNodes = orderedNodes.filter((n) => n.status === "RUNNING");
  const waitingNodes = orderedNodes.filter((n) => isWaitingWorkflowRunStatus(n.status));
  const readyNodes = orderedNodes.filter((n) => n.status === "READY");
  const pendingNodes = orderedNodes.filter((n) => n.status === "PENDING");
  const completedCountRaw = orderedNodes.filter((n) => n.status === "COMPLETED").length;
  const skippedCount = orderedNodes.filter((n) => n.status === "SKIPPED").length;

  const rawTotal = Math.max(dslNodes.length, orderedNodes.length);
  const totalCount = Math.max(1, rawTotal - skippedCount);
  const completedCount = Math.min(totalCount, completedCountRaw);
  const percent = Math.round((completedCount / totalCount) * 100);

  const kind: WorkflowLiveProgressViewModel["kind"] =
    effectiveRun.status === "CANCELLING"
      ? "cancelling"
      : waitingNodes.length > 0 || isWaitingWorkflowRunStatus(effectiveRun.status)
        ? "waiting"
        : "running";

  let headline: string;
  if (kind === "cancelling") {
    headline =
      runningNodes.length > 0
        ? `正在取消：${formatNodeGroup(runningNodes, titleMap)}`
        : "正在取消工作流…";
  } else if (runningNodes.length > 0) {
    headline =
      runningNodes.length > 1
        ? `正在并行执行：${formatNodeGroup(runningNodes, titleMap, true)}`
        : `正在执行：${formatNodeName(runningNodes[0], titleMap, true)}`;
  } else if (waitingNodes.length > 0) {
    const waitVerb = waitingNodes.some((n) => n.status === "WAITING_INPUT") ? "等待输入" : "等待确认";
    headline = `${waitVerb}：${formatNodeGroup(waitingNodes, titleMap)}`;
  } else if (readyNodes.length > 0) {
    headline = `即将执行：${formatNodeGroup(readyNodes, titleMap)}`;
  } else {
    headline = "正在调度执行…";
  }

  const focusNodeIds =
    runningNodes.length > 0
      ? runningNodes.map((n) => n.node_id)
      : waitingNodes.length > 0
        ? waitingNodes.map((n) => n.node_id)
        : readyNodes.length > 0
          ? readyNodes.map((n) => n.node_id)
          : pendingNodes.length > 0
            ? [pendingNodes[0].node_id]
            : dslNodes[0]?.id
              ? [dslNodes[0].id]
              : [];

  const focusNodes: WorkflowLiveFocusNode[] = focusNodeIds.map((nodeId) => {
    const nr = orderedNodes.find((n) => n.node_id === nodeId);
    return {
      nodeId,
      title: titleMap.get(nodeId) || nodeId,
      status: nr?.status ?? "PENDING",
      attempt: nr?.attempt ?? 0,
    };
  });

  // Derive active loop iteration progress strictly from real backend outputs._loop_counts & DSL max_iterations
  let loopProgress: { current: number; max: number } | null = null;
  const rawLoopCounts = effectiveRun.outputs?._loop_counts;
  if (rawLoopCounts && typeof rawLoopCounts === "object") {
    const loopEntries = Object.entries(rawLoopCounts as Record<string, unknown>);
    for (const [edgeKey, rawCount] of loopEntries) {
      const count = typeof rawCount === "number" ? rawCount : Number(rawCount);
      if (!Number.isFinite(count) || count <= 0) continue;
      const matchedEdge = (activeDsl?.edges ?? []).find(
        (e) => e.edge_kind === "loop_back" && `${e.source}->${e.target}` === edgeKey,
      );
      const maxIter = matchedEdge?.max_iterations ?? 3;
      if (!loopProgress || count > loopProgress.current) {
        loopProgress = { current: count + 1, max: maxIter + 1 };
      }
    }
  }
  if (!loopProgress) {
    const maxAttempt = orderedNodes.reduce((m, n) => Math.max(m, n.attempt ?? 0), 0);
    if (maxAttempt > 1) {
      const loopEdge = (activeDsl?.edges ?? []).find((e) => e.edge_kind === "loop_back");
      if (loopEdge) {
        loopProgress = { current: maxAttempt, max: (loopEdge.max_iterations ?? 3) + 1 };
      }
    }
  }

  return {
    kind,
    runId: effectiveRun.workflow_run_id,
    runShortLabel: formatRunShortLabel(effectiveRun.workflow_run_id),
    status: effectiveRun.status,
    statusLabel: workflowStatusMeta(effectiveRun.status).label,
    headline,
    completedCount,
    totalCount,
    percent,
    focusNodeIds,
    focusNodes,
    startedAt: effectiveRun.started_at ?? effectiveRun.created_at ?? null,
    loopProgress,
    isViewingHistory: false,
  };
}
