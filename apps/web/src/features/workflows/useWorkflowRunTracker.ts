import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useReducer, useRef } from "react";

import {
  type AuthSession,
  type WorkflowDSL,
  type WorkflowNodeRunItem,
  type WorkflowRunItem,
  type WorkflowRunStatus,
  workflowsApi,
} from "@/lib/api";
import { workflowQueries } from "./workflowQueries";
import { isActiveWorkflowRunStatus, isTerminalWorkflowRunStatus } from "./workflowRunStatus";
import {
  createInitialRunTrackerState,
  deriveWorkflowRunProgress,
  findLatestActiveRun,
  reduceRunTracker,
  resolveRunDetailPollInterval,
  resolveRunsListPollInterval,
  resolveTrackedRunId,
  upsertRunInList,
  type WorkflowLiveProgressViewModel,
} from "./workflowRunTracker";

export interface UseWorkflowRunTrackerParams {
  session: AuthSession;
  workflowId: string;
  initialRunId: string | null;
  activeDsl: WorkflowDSL | null;
  agentBusy: boolean;
  runsLimit?: number;
  enabled?: boolean;
  allowHistoryFallback?: boolean;
}

export interface WorkflowRunTrackerController {
  runs: WorkflowRunItem[];
  resolvedRunId: string | null;
  runDetail: WorkflowRunItem | null;
  activeExecution: WorkflowRunItem | null;
  starting: boolean;
  nodeRunMap: Map<string, WorkflowNodeRunItem>;
  effectiveRunStatus: WorkflowRunStatus | undefined;
  liveProgress: WorkflowLiveProgressViewModel | null;
  refetchRuns: () => Promise<unknown>;
  refetchRunDetail: () => Promise<unknown>;
  beginManualStart: () => void;
  commitStartedRun: (run: WorkflowRunItem) => void;
  abortManualStart: () => void;
  commitUpdatedRun: (run: WorkflowRunItem) => void;
  pinHistoryRun: (runId: string) => void;
  followActiveRun: () => void;
}

/**
 * Interface Adapter hook bridging the pure workflowRunTracker domain state machine
 * with React Query server cache and live 800ms execution polling.
 */
export function useWorkflowRunTracker({
  session,
  workflowId,
  initialRunId,
  activeDsl,
  agentBusy,
  runsLimit = 20,
  enabled = true,
  allowHistoryFallback = true,
}: UseWorkflowRunTrackerParams): WorkflowRunTrackerController {
  const queryClient = useQueryClient();
  const [state, dispatch] = useReducer(
    reduceRunTracker,
    initialRunId,
    createInitialRunTrackerState,
  );
  const queries = useMemo(() => workflowQueries(session, workflowId), [session, workflowId]);

  const {
    data: runs = [],
    isFetched: runsFetched,
    refetch: refetchRuns,
  } = useQuery({
    ...queries.runs(runsLimit),
    enabled,
    refetchInterval: (q) => {
      if (!enabled) return false;
      const list = (q.state.data as WorkflowRunItem[] | undefined) ?? [];
      return resolveRunsListPollInterval(Boolean(findLatestActiveRun(list)), agentBusy, state.starting);
    },
  });

  useEffect(() => {
    if (!enabled || !runsFetched) return;
    dispatch({ type: "sync_runs", runs });
  }, [enabled, runsFetched, runs]);

  const latestActiveFromList = useMemo(() => (enabled ? findLatestActiveRun(runs) : null), [enabled, runs]);

  const prevInitialRunIdRef = useRef<string | null>(initialRunId);
  useEffect(() => {
    if (!enabled) return;
    if (initialRunId && initialRunId !== prevInitialRunIdRef.current) {
      dispatch({
        type: "external_select",
        runId: initialRunId,
        latestActiveRunId: latestActiveFromList?.workflow_run_id ?? null,
      });
    }
    prevInitialRunIdRef.current = initialRunId;
  }, [enabled, initialRunId, latestActiveFromList?.workflow_run_id]);

  const resolvedRunId = useMemo(() => {
    if (!enabled) return null;
    if (!allowHistoryFallback && state.mode === "follow-latest" && !state.starting) {
      return latestActiveFromList?.workflow_run_id ?? null;
    }
    return resolveTrackedRunId(state, runs);
  }, [enabled, allowHistoryFallback, state, runs, latestActiveFromList]);

  const trackedRunSummary = useMemo(
    () => (resolvedRunId ? (runs.find((r) => r.workflow_run_id === resolvedRunId) ?? null) : null),
    [resolvedRunId, runs],
  );

  const {
    data: rawRunDetail,
    refetch: refetchRunDetail,
  } = useQuery({
    queryKey: queries.runDetail(resolvedRunId ?? "__none__").queryKey,
    queryFn: ({ signal }) => workflowsApi(session).getRun(resolvedRunId!, signal),
    enabled: enabled && Boolean(resolvedRunId) && !state.starting,
    refetchInterval: (q) =>
      enabled ? resolveRunDetailPollInterval(q.state.data?.status, trackedRunSummary?.status) : false,
  });

  const runDetail =
    !state.starting && rawRunDetail && rawRunDetail.workflow_run_id === resolvedRunId
      ? rawRunDetail
      : null;

  // Reconcile the active execution summary with the higher-frequency 800ms runDetail so
  // header badges and run-button gating reflect PENDING -> RUNNING -> COMPLETED instantaneously.
  const activeExecution = useMemo(() => {
    if (!latestActiveFromList) return null;
    if (runDetail && runDetail.workflow_run_id === latestActiveFromList.workflow_run_id) {
      return isActiveWorkflowRunStatus(runDetail.status) ? runDetail : null;
    }
    return latestActiveFromList;
  }, [latestActiveFromList, runDetail]);

  // Immediately reconcile runs list & attention center when a tracked active run finishes.
  const prevDetailStatusRef = useRef<{ runId: string; status: WorkflowRunStatus } | null>(null);
  useEffect(() => {
    if (!runDetail) return;
    const prev = prevDetailStatusRef.current;
    if (
      prev &&
      prev.runId === runDetail.workflow_run_id &&
      isActiveWorkflowRunStatus(prev.status) &&
      isTerminalWorkflowRunStatus(runDetail.status)
    ) {
      void refetchRuns();
      void queryClient.invalidateQueries({ queryKey: ["attention"] });
      void queryClient.invalidateQueries({ queryKey: ["workflows", session.tenantId] });
    }
    prevDetailStatusRef.current = { runId: runDetail.workflow_run_id, status: runDetail.status };
  }, [runDetail, refetchRuns, queryClient, session.tenantId]);

  const nodeRunMap = useMemo(() => {
    const map = new Map<string, WorkflowNodeRunItem>();
    if (state.starting || !runDetail) return map;
    for (const nr of runDetail.nodes ?? []) {
      map.set(nr.node_id, nr);
    }
    return map;
  }, [state.starting, runDetail]);

  const effectiveRunStatus: WorkflowRunStatus | undefined = state.starting
    ? "PENDING"
    : (runDetail?.status ?? trackedRunSummary?.status);

  const liveProgress = useMemo(
    () =>
      deriveWorkflowRunProgress({
        starting: state.starting,
        activeDsl,
        runDetail,
        activeExecution,
        resolvedRunId,
      }),
    [state.starting, activeDsl, runDetail, activeExecution, resolvedRunId],
  );

  const beginManualStart = useCallback(() => {
    dispatch({ type: "start_request" });
  }, []);

  const commitStartedRun = useCallback(
    (run: WorkflowRunItem) => {
      queryClient.setQueryData(queries.runDetail(run.workflow_run_id).queryKey, run);
      queryClient.setQueryData<WorkflowRunItem[]>(queries.runs(runsLimit).queryKey, (prev) =>
        upsertRunInList(prev, run, runsLimit),
      );
      dispatch({
        type: "start_success",
        runId: run.workflow_run_id,
        isActive: isActiveWorkflowRunStatus(run.status),
      });
    },
    [queryClient, queries, runsLimit],
  );

  const abortManualStart = useCallback(() => {
    dispatch({ type: "start_failure" });
  }, []);

  const commitUpdatedRun = useCallback(
    (run: WorkflowRunItem) => {
      queryClient.setQueryData(queries.runDetail(run.workflow_run_id).queryKey, run);
      queryClient.setQueryData<WorkflowRunItem[]>(queries.runs(runsLimit).queryKey, (prev) =>
        upsertRunInList(prev, run, runsLimit),
      );
    },
    [queryClient, queries, runsLimit],
  );

  const pinHistoryRun = useCallback(
    (runId: string) => {
      const latestActiveId = activeExecution?.workflow_run_id ?? null;
      if (latestActiveId && runId === latestActiveId) {
        dispatch({ type: "follow_latest", latestActiveRunId: latestActiveId });
        return;
      }
      dispatch({ type: "pin_history", runId, latestActiveRunId: latestActiveId });
    },
    [activeExecution?.workflow_run_id],
  );

  const followActiveRun = useCallback(() => {
    dispatch({
      type: "follow_latest",
      latestActiveRunId: activeExecution?.workflow_run_id ?? null,
    });
  }, [activeExecution?.workflow_run_id]);

  return {
    runs,
    resolvedRunId,
    runDetail,
    activeExecution,
    starting: state.starting,
    nodeRunMap,
    effectiveRunStatus,
    liveProgress,
    refetchRuns,
    refetchRunDetail,
    beginManualStart,
    commitStartedRun,
    abortManualStart,
    commitUpdatedRun,
    pinHistoryRun,
    followActiveRun,
  };
}
