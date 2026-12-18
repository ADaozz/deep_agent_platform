import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ModalHostProvider } from "@/components/modal/ModalHost";
import { WorkflowCanvasDrawer } from "@/features/workflows/WorkflowCanvasDrawer";
import {
  ACTIVE_WORKFLOW_RUN_STATUSES,
  TERMINAL_WORKFLOW_RUN_STATUSES,
  deriveEdgeFlowState,
  isActiveWorkflowRunStatus,
  isTerminalWorkflowRunStatus,
  isWaitingWorkflowRunStatus,
  workflowStatusMeta,
} from "@/features/workflows/workflowRunStatus";
import {
  WORKFLOW_ACTIVE_RUN_POLL_MS,
  createInitialRunTrackerState,
  deriveWorkflowRunProgress,
  reduceRunTracker,
  resolveRunDetailPollInterval,
  resolveTrackedRunId,
} from "@/features/workflows/workflowRunTracker";
import type {
  AuthSession,
  WorkflowDSL,
  WorkflowItem,
  WorkflowNodeRunItem,
  WorkflowRunItem,
  WorkflowRunStatus,
} from "@/lib/api";
import { ThemeProvider } from "@/lib/theme";

const SESSION: AuthSession = {
  token: "tok",
  principalId: "usr_1",
  email: "u@example.com",
  displayName: "Alice",
  tenantId: "ten_1",
  workspaceId: "ws_1",
};

const THREE_STEP_DSL: WorkflowDSL = {
  schema_version: "1.0",
  name: "日报汇总流水线",
  nodes: [
    { id: "start", type: "input", title: "输入参数", position: { x: 40, y: 120 } },
    { id: "summarize", type: "llm", title: "AI 总结", instruction: "总结输入", position: { x: 340, y: 120 } },
    { id: "deliver", type: "output", title: "输出文档", instruction: "输出", position: { x: 640, y: 120 } },
  ],
  edges: [
    { source: "start", target: "summarize" },
    { source: "summarize", target: "deliver" },
  ],
};

function makeNodeRun(
  runId: string,
  nodeId: string,
  nodeType: WorkflowNodeRunItem["node_type"],
  status: WorkflowRunStatus,
  attempt = 1,
): WorkflowNodeRunItem {
  return {
    node_run_id: `wfn_${runId}_${nodeId}`,
    workflow_run_id: runId,
    node_id: nodeId,
    node_type: nodeType,
    attempt,
    status,
    inputs: {},
    output_text: status === "COMPLETED" ? `${nodeId} done` : "",
    output_data: {},
    artifact_ids: [],
    agent_run_id: null,
    runtime_thread_id: null,
    pending_interaction: null,
    error_message: null,
    side_effect_committed: false,
    started_at: status === "PENDING" ? null : "2026-12-18T01:00:00Z",
    completed_at: status === "COMPLETED" ? "2026-12-18T01:00:05Z" : null,
  };
}

function makeRun(
  runId: string,
  status: WorkflowRunStatus,
  nodes?: WorkflowNodeRunItem[],
): WorkflowRunItem {
  return {
    workflow_run_id: runId,
    workflow_id: "wf_live_track_000001",
    version_id: "wfv_1",
    workspace_id: "ws_1",
    principal_id: "usr_1",
    trigger_type: "manual",
    schedule_id: null,
    status,
    inputs: {},
    outputs: {},
    error_message: null,
    started_at: status === "PENDING" ? null : "2026-12-18T01:00:00Z",
    completed_at: isTerminalWorkflowRunStatus(status) ? "2026-12-18T01:00:10Z" : null,
    created_at: "2026-12-18T01:00:00Z",
    updated_at: "2026-12-18T01:00:00Z",
    ...(nodes ? { nodes } : {}),
  };
}

function makeWorkflow(): WorkflowItem {
  return {
    workflow_id: "wf_live_track_000001",
    tenant_id: "ten_1",
    workspace_id: "ws_1",
    project_id: null,
    owner_principal_id: "usr_1",
    visibility: "personal",
    name: THREE_STEP_DSL.name,
    description: "测试工作流实时状态追踪",
    draft_dsl: THREE_STEP_DSL,
    latest_version_num: 1,
    published_version_id: "wfv_1",
    source_conversation_id: null,
    source_branch_id: null,
    archived: false,
    created_at: "2026-12-18T00:00:00Z",
    updated_at: "2026-12-18T00:00:00Z",
    versions: [
      {
        version_id: "wfv_1",
        workflow_id: "wf_live_track_000001",
        version_num: 1,
        dsl: THREE_STEP_DSL,
        dsl_hash: "hash_1",
        created_by: "usr_1",
        created_at: "2026-12-18T00:00:00Z",
      },
    ],
  };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("workflowRunStatus domain rules", () => {
  it("classifies active, waiting, and terminal statuses consistently", () => {
    for (const s of ACTIVE_WORKFLOW_RUN_STATUSES) {
      expect(isActiveWorkflowRunStatus(s)).toBe(true);
      expect(isTerminalWorkflowRunStatus(s)).toBe(false);
    }
    for (const s of TERMINAL_WORKFLOW_RUN_STATUSES) {
      expect(isActiveWorkflowRunStatus(s)).toBe(false);
      expect(isTerminalWorkflowRunStatus(s)).toBe(true);
    }
    expect(isWaitingWorkflowRunStatus("WAITING_APPROVAL")).toBe(true);
    expect(isWaitingWorkflowRunStatus("WAITING_INPUT")).toBe(true);
    expect(isWaitingWorkflowRunStatus("RUNNING")).toBe(false);
    expect(workflowStatusMeta("WAITING_APPROVAL").label).toBe("等待确认");
    expect(workflowStatusMeta("WAITING_INPUT").label).toBe("等待输入");
    expect(workflowStatusMeta("CANCELLING").label).toBe("取消中");
    expect(workflowStatusMeta("CANCELLED").label).toBe("已取消");
  });

  it("derives edge flow states uniformly including COMPLETED -> READY", () => {
    expect(deriveEdgeFlowState("COMPLETED", "RUNNING", false)).toBe("running");
    expect(deriveEdgeFlowState("COMPLETED", "READY", false)).toBe("running");
    expect(deriveEdgeFlowState("COMPLETED", "WAITING_INPUT", false)).toBe("waiting");
    expect(deriveEdgeFlowState("COMPLETED", "FAILED", false)).toBe("failed");
    expect(deriveEdgeFlowState("COMPLETED", "COMPLETED", false)).toBe("completed");
    expect(deriveEdgeFlowState("COMPLETED", "SKIPPED", false)).toBe("skipped");
    expect(deriveEdgeFlowState(undefined, undefined, false)).toBe("idle");
    expect(deriveEdgeFlowState("COMPLETED", "RUNNING", true)).toBe("loop_back");
  });
});

describe("workflowRunTracker pure state machine & progress derivation", () => {
  it("auto-switches to a newly started active run even when user pinned an older history run", () => {
    const oldRun = makeRun("wfr_old_000001", "COMPLETED");
    let state = createInitialRunTrackerState(null);
    state = reduceRunTracker(state, { type: "sync_runs", runs: [oldRun] });

    // User pins old run
    state = reduceRunTracker(state, {
      type: "pin_history",
      runId: oldRun.workflow_run_id,
      latestActiveRunId: null,
    });
    expect(resolveTrackedRunId(state, [oldRun])).toBe("wfr_old_000001");

    // External trigger starts a brand-new active run -> must auto-switch!
    const newActive = makeRun("wfr_new_000002", "RUNNING");
    state = reduceRunTracker(state, { type: "sync_runs", runs: [newActive, oldRun] });
    expect(state.mode).toBe("follow-latest");
    expect(resolveTrackedRunId(state, [newActive, oldRun])).toBe("wfr_new_000002");
  });

  it("preserves user history pin during the same active run until a newer run starts", () => {
    const active1 = makeRun("wfr_act_000001", "RUNNING");
    const old0 = makeRun("wfr_old_000000", "COMPLETED");

    let state = createInitialRunTrackerState(null);
    state = reduceRunTracker(state, { type: "sync_runs", runs: [active1, old0] });
    expect(resolveTrackedRunId(state, [active1, old0])).toBe("wfr_act_000001");

    // User deliberately switches to inspect history while active1 is running
    state = reduceRunTracker(state, {
      type: "pin_history",
      runId: old0.workflow_run_id,
      latestActiveRunId: active1.workflow_run_id,
    });
    expect(resolveTrackedRunId(state, [active1, old0])).toBe("wfr_old_000000");

    // Subsequent poll with the SAME active1 must NOT hijack the user back
    state = reduceRunTracker(state, { type: "sync_runs", runs: [active1, old0] });
    expect(state.mode).toBe("pinned");
    expect(resolveTrackedRunId(state, [active1, old0])).toBe("wfr_old_000000");

    // When active1 finishes and a NEW active2 starts, auto-switch takes effect
    const completed1 = makeRun("wfr_act_000001", "COMPLETED");
    state = reduceRunTracker(state, { type: "sync_runs", runs: [completed1, old0] });
    expect(resolveTrackedRunId(state, [completed1, old0])).toBe("wfr_old_000000");

    const active2 = makeRun("wfr_act_000002", "PENDING");
    state = reduceRunTracker(state, { type: "sync_runs", runs: [active2, completed1, old0] });
    expect(state.mode).toBe("follow-latest");
    expect(resolveTrackedRunId(state, [active2, completed1, old0])).toBe("wfr_act_000002");
  });

  it("clears tracked run immediately on start_request and rolls back losslessly on start_failure", () => {
    const oldRun = makeRun("wfr_old_000001", "COMPLETED");
    let state = createInitialRunTrackerState("wfr_old_000001");
    state = reduceRunTracker(state, { type: "sync_runs", runs: [oldRun] });

    // Start request clears old overlay immediately
    state = reduceRunTracker(state, { type: "start_request" });
    expect(state.starting).toBe(true);
    expect(resolveTrackedRunId(state, [oldRun])).toBeNull();

    // Failure restores prior pinned selection
    state = reduceRunTracker(state, { type: "start_failure" });
    expect(state.starting).toBe(false);
    expect(state.mode).toBe("pinned");
    expect(resolveTrackedRunId(state, [oldRun])).toBe("wfr_old_000001");

    // Success locks cleanly onto the new run
    state = reduceRunTracker(state, { type: "start_request" });
    state = reduceRunTracker(state, { type: "start_success", runId: "wfr_new_000003", isActive: true });
    expect(state.starting).toBe(false);
    expect(state.mode).toBe("follow-latest");
    expect(state.knownLatestActiveRunId).toBe("wfr_new_000003");
  });

  it("polls at 800ms for all active statuses (including waiting/cancelling) and 0 when terminal", () => {
    for (const st of ACTIVE_WORKFLOW_RUN_STATUSES) {
      expect(resolveRunDetailPollInterval(st, undefined)).toBe(WORKFLOW_ACTIVE_RUN_POLL_MS);
    }
    expect(resolveRunDetailPollInterval(undefined, "RUNNING")).toBe(WORKFLOW_ACTIVE_RUN_POLL_MS);
    for (const st of TERMINAL_WORKFLOW_RUN_STATUSES) {
      expect(resolveRunDetailPollInterval(st, st)).toBe(false);
    }
  });

  it("derives accurate live progress across starting, parallel, loop, skipped branches, waiting, and history", () => {
    // 1. Starting
    const startingVm = deriveWorkflowRunProgress({
      starting: true,
      activeDsl: THREE_STEP_DSL,
      runDetail: null,
      activeExecution: null,
      resolvedRunId: null,
    });
    expect(startingVm?.kind).toBe("starting");
    expect(startingVm?.headline).toBe("正在启动工作流…");
    expect(startingVm?.completedCount).toBe(0);
    expect(startingVm?.totalCount).toBe(3);

    // 2. Single running node on loop attempt 2
    const runningRun = makeRun("wfr_run_112233", "RUNNING", [
      makeNodeRun("wfr_run_112233", "start", "input", "COMPLETED"),
      makeNodeRun("wfr_run_112233", "summarize", "llm", "RUNNING", 2),
      makeNodeRun("wfr_run_112233", "deliver", "output", "PENDING"),
    ]);
    const runningVm = deriveWorkflowRunProgress({
      starting: false,
      activeDsl: THREE_STEP_DSL,
      runDetail: runningRun,
      activeExecution: runningRun,
      resolvedRunId: runningRun.workflow_run_id,
    });
    expect(runningVm?.headline).toBe("正在执行：AI 总结（第 2 轮）");
    expect(runningVm?.completedCount).toBe(1);
    expect(runningVm?.totalCount).toBe(3);
    expect(runningVm?.focusNodeIds).toEqual(["summarize"]);

    // 3. Parallel + skipped condition branch excluded from denominator
    const branchDsl: WorkflowDSL = {
      schema_version: "1.0",
      name: "条件并行",
      nodes: [
        { id: "n1", type: "input", title: "输入" },
        { id: "n2", type: "llm", title: "分支A" },
        { id: "n3", type: "knowledge", title: "分支B" },
        { id: "n4", type: "llm", title: "未命中分支" },
        { id: "n5", type: "output", title: "输出" },
      ],
      edges: [],
    };
    const parallelRun = makeRun("wfr_par_445566", "RUNNING", [
      makeNodeRun("wfr_par_445566", "n1", "input", "COMPLETED"),
      makeNodeRun("wfr_par_445566", "n2", "llm", "RUNNING"),
      makeNodeRun("wfr_par_445566", "n3", "knowledge", "RUNNING"),
      makeNodeRun("wfr_par_445566", "n4", "llm", "SKIPPED"),
      makeNodeRun("wfr_par_445566", "n5", "output", "PENDING"),
    ]);
    const parVm = deriveWorkflowRunProgress({
      starting: false,
      activeDsl: branchDsl,
      runDetail: parallelRun,
      activeExecution: parallelRun,
      resolvedRunId: parallelRun.workflow_run_id,
    });
    expect(parVm?.headline).toBe("正在并行执行：分支A、分支B");
    expect(parVm?.completedCount).toBe(1);
    expect(parVm?.totalCount).toBe(4); // 5 - 1 SKIPPED
    expect(parVm?.focusNodeIds).toEqual(["n2", "n3"]);

    // 4. Viewing history while background run is active
    const oldCompleted = makeRun("wfr_old_000001", "COMPLETED");
    const bgVm = deriveWorkflowRunProgress({
      starting: false,
      activeDsl: THREE_STEP_DSL,
      runDetail: oldCompleted,
      activeExecution: runningRun,
      resolvedRunId: oldCompleted.workflow_run_id,
    });
    expect(bgVm?.kind).toBe("background-active");
    expect(bgVm?.isViewingHistory).toBe(true);

    // 5. Completed run returns null (no banner)
    const doneVm = deriveWorkflowRunProgress({
      starting: false,
      activeDsl: THREE_STEP_DSL,
      runDetail: oldCompleted,
      activeExecution: null,
      resolvedRunId: oldCompleted.workflow_run_id,
    });
    expect(doneVm).toBeNull();
  });
});

describe("WorkflowCanvasDrawer live execution integration", () => {
  it("clears previous completed node overlay immediately on start, seeds new PENDING nodes, and shows live progress banner", async () => {
    const wf = makeWorkflow();
    const oldRun = makeRun("wfr_old_000001", "COMPLETED", [
      makeNodeRun("wfr_old_000001", "start", "input", "COMPLETED"),
      makeNodeRun("wfr_old_000001", "summarize", "llm", "COMPLETED"),
      makeNodeRun("wfr_old_000001", "deliver", "output", "COMPLETED"),
    ]);

    let runsList: WorkflowRunItem[] = [oldRun];
    const runDetails = new Map<string, WorkflowRunItem>([[oldRun.workflow_run_id, oldRun]]);

    let resolveStartPost!: (run: WorkflowRunItem) => void;
    const startPostPromise = new Promise<WorkflowRunItem>((resolve) => {
      resolveStartPost = resolve;
    });
    let resolveGetNewRun!: () => void;
    const getNewRunGate = new Promise<void>((resolve) => {
      resolveGetNewRun = resolve;
    });
    let getNewRunCalls = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith(`/workflows/${wf.workflow_id}`) && method === "GET") {
        return Response.json(wf);
      }
      if (url.includes(`/workflows/${wf.workflow_id}/runs`) && method === "GET") {
        return Response.json(runsList);
      }
      if (url.endsWith(`/workflows/${wf.workflow_id}/runs`) && method === "POST") {
        const created = await startPostPromise;
        runsList = [created, oldRun];
        runDetails.set(created.workflow_run_id, {
          ...created,
          status: "RUNNING",
          nodes: [
            makeNodeRun(created.workflow_run_id, "start", "input", "COMPLETED"),
            makeNodeRun(created.workflow_run_id, "summarize", "llm", "RUNNING"),
            makeNodeRun(created.workflow_run_id, "deliver", "output", "PENDING"),
          ],
        });
        return Response.json(created, { status: 201 });
      }
      if (url.includes("/workflow-runs/")) {
        const runId = url.split("/workflow-runs/")[1].split("?")[0];
        if (runId === "wfr_new_000002") {
          getNewRunCalls += 1;
          await getNewRunGate;
        }
        return Response.json(runDetails.get(runId) ?? oldRun);
      }
      return Response.json([]);
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <ThemeProvider>
          <ModalHostProvider>
            <WorkflowCanvasDrawer session={SESSION} workflowId={wf.workflow_id} onClose={vi.fn()} />
          </ModalHostProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    // Wait for previous completed run overlay to render on canvas
    await waitFor(() => {
      expect(screen.getByTestId("wf-node-status-summarize")).toHaveAttribute("data-status", "COMPLETED");
    });
    expect(screen.queryByTestId("workflow-live-progress-banner")).toBeNull();

    // Click "运行" -> while POST /runs is in flight, old COMPLETED overlay must vanish immediately!
    fireEvent.click(screen.getByRole("button", { name: "运行" }));

    await waitFor(() => {
      expect(screen.queryByTestId("wf-node-status-summarize")).toBeNull();
      expect(screen.getByTestId("workflow-live-progress-banner")).toHaveTextContent("正在启动工作流…");
    });

    // Resolve POST /runs with initial PENDING nodes -> must seed cache immediately BEFORE getRun finishes!
    const initialNewRun = makeRun("wfr_new_000002", "PENDING", [
      makeNodeRun("wfr_new_000002", "start", "input", "PENDING"),
      makeNodeRun("wfr_new_000002", "summarize", "llm", "PENDING"),
      makeNodeRun("wfr_new_000002", "deliver", "output", "PENDING"),
    ]);
    await act(async () => {
      resolveStartPost(initialNewRun);
    });

    await waitFor(() => {
      expect(screen.getByTestId("wf-node-status-summarize")).toHaveAttribute("data-status", "PENDING");
      expect(screen.getByTestId("workflow-live-progress-count")).toHaveTextContent("0/3");
    });

    // Release getRun -> live polling advances to RUNNING node -> banner updates headline & progress count
    await act(async () => {
      resolveGetNewRun();
    });

    await waitFor(
      () => {
        expect(screen.getByTestId("wf-node-status-summarize")).toHaveAttribute("data-status", "RUNNING");
        expect(screen.getByTestId("workflow-live-progress-headline")).toHaveTextContent("正在执行：AI 总结");
        expect(screen.getByTestId("workflow-live-progress-count")).toHaveTextContent("1/3");
      },
      { timeout: 3000 },
    );
    expect(getNewRunCalls).toBeGreaterThanOrEqual(1);

    // Clicking "定位当前节点" focuses without forcing the inspector drawer open
    fireEvent.click(screen.getByTestId("workflow-locate-active-node-btn"));
    expect(screen.queryByLabelText("工作流详情")).toBeNull();
  });

  it("auto-switches from pinned history when an external active run appears, and offers return button when pinning history during an active run", async () => {
    const wf = makeWorkflow();
    const old0 = makeRun("wfr_old_000000", "COMPLETED", [
      makeNodeRun("wfr_old_000000", "start", "input", "COMPLETED"),
      makeNodeRun("wfr_old_000000", "summarize", "llm", "COMPLETED"),
      makeNodeRun("wfr_old_000000", "deliver", "output", "COMPLETED"),
    ]);
    const old1 = makeRun("wfr_old_000001", "FAILED", [
      makeNodeRun("wfr_old_000001", "start", "input", "COMPLETED"),
      makeNodeRun("wfr_old_000001", "summarize", "llm", "FAILED"),
      makeNodeRun("wfr_old_000001", "deliver", "output", "PENDING"),
    ]);
    const ext2 = makeRun("wfr_ext_000002", "RUNNING", [
      makeNodeRun("wfr_ext_000002", "start", "input", "COMPLETED"),
      makeNodeRun("wfr_ext_000002", "summarize", "llm", "RUNNING"),
      makeNodeRun("wfr_ext_000002", "deliver", "output", "PENDING"),
    ]);

    let runsList: WorkflowRunItem[] = [old1, old0];
    const details = new Map<string, WorkflowRunItem>([
      [old0.workflow_run_id, old0],
      [old1.workflow_run_id, old1],
      [ext2.workflow_run_id, ext2],
    ]);

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith(`/workflows/${wf.workflow_id}`)) return Response.json(wf);
      if (url.includes(`/workflows/${wf.workflow_id}/runs`)) return Response.json(runsList);
      if (url.includes("/workflow-runs/")) {
        const runId = url.split("/workflow-runs/")[1].split("?")[0];
        return Response.json(details.get(runId) ?? old1);
      }
      return Response.json([]);
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <ThemeProvider>
          <ModalHostProvider>
            <WorkflowCanvasDrawer session={SESSION} workflowId={wf.workflow_id} embedded onClose={vi.fn()} />
          </ModalHostProvider>
        </ThemeProvider>
      </QueryClientProvider>,
    );

    // Wait for latest run old1 (FAILED) to load
    await waitFor(() => {
      expect(screen.getByTestId("wf-node-status-summarize")).toHaveAttribute("data-status", "FAILED");
    });

    // Open runs history panel and pin old0 (COMPLETED)
    fireEvent.click(screen.getByRole("button", { name: "运行历史" }));
    const historyItems = await screen.findAllByRole("button", { name: /手动运行/ });
    fireEvent.click(historyItems[1]);
    await waitFor(() => {
      expect(screen.getByTestId("wf-node-status-summarize")).toHaveAttribute("data-status", "COMPLETED");
    });

    // Now an external trigger starts ext2 -> refetch runs -> canvas must auto-switch to ext2!
    runsList = [ext2, old1, old0];
    await act(async () => {
      await qc.invalidateQueries({ queryKey: ["workflow-runs"] });
    });

    await waitFor(() => {
      expect(screen.getByTestId("wf-node-status-summarize")).toHaveAttribute("data-status", "RUNNING");
      expect(screen.getByTestId("workflow-live-progress-headline")).toHaveTextContent("正在执行：AI 总结");
    });

    // While ext2 is running, user clicks old0 in history -> stays pinned & offers "回到当前运行"
    const updatedHistoryItems = await screen.findAllByRole("button", { name: /手动运行/ });
    fireEvent.click(updatedHistoryItems[2]);

    await waitFor(() => {
      expect(screen.getByTestId("wf-node-status-summarize")).toHaveAttribute("data-status", "COMPLETED");
      expect(screen.getByTestId("workflow-follow-active-run-btn")).toBeInTheDocument();
    });

    // Clicking "回到当前运行" returns immediately to ext2
    fireEvent.click(screen.getByTestId("workflow-follow-active-run-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("wf-node-status-summarize")).toHaveAttribute("data-status", "RUNNING");
      expect(screen.getByTestId("workflow-live-progress-headline")).toHaveTextContent("正在执行：AI 总结");
    });
  });
});
