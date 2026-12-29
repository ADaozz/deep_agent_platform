import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ModalHostProvider } from "@/components/modal/ModalHost";
import { WorkflowCanvasDrawer } from "@/features/workflows/WorkflowCanvasDrawer";
import {
  extractRuntimeInteractions,
  parseUpstreamPreviewEntries,
} from "@/features/workflows/runtimeInteraction";
import type {
  AuthSession,
  WorkflowDSL,
  WorkflowItem,
  WorkflowNodeRunItem,
  WorkflowRunItem,
} from "@/lib/api";
import { ThemeProvider } from "@/lib/theme";

const SESSION: AuthSession = {
  token: "tok",
  principalId: "usr_1",
  email: "admin@example.com",
  displayName: "Admin",
  tenantId: "ten_1",
  workspaceId: "ws_1",
};

const APPROVAL_DSL: WorkflowDSL = {
  schema_version: "1.0",
  name: "季度预算变更审批流",
  nodes: [
    { id: "start", type: "input", title: "提交变更申请", position: { x: 40, y: 120 } },
    { id: "calc_budget", type: "llm", title: "测算预算影响", position: { x: 340, y: 120 } },
    { id: "finance_review", type: "human_review", title: "财务负责人确认", position: { x: 640, y: 120 } },
    { id: "deliver", type: "output", title: "生成执行回执", position: { x: 940, y: 120 } },
  ],
  edges: [
    { source: "start", target: "calc_budget" },
    { source: "calc_budget", target: "finance_review" },
    { source: "finance_review", target: "deliver" },
  ],
};

function makeWorkflow(): WorkflowItem {
  return {
    workflow_id: "wf_runtime_inter_001",
    tenant_id: "ten_1",
    workspace_id: "ws_1",
    project_id: null,
    owner_principal_id: "usr_1",
    visibility: "personal",
    name: APPROVAL_DSL.name,
    description: "测试统一运行时交互面板",
    draft_dsl: APPROVAL_DSL,
    latest_version_num: 1,
    published_version_id: "wfv_1",
    source_conversation_id: null,
    source_branch_id: null,
    archived: false,
    created_at: "2026-12-28T00:00:00Z",
    updated_at: "2026-12-28T00:00:00Z",
    versions: [],
  };
}

function makeNodeRun(
  nodeId: string,
  nodeType: WorkflowNodeRunItem["node_type"],
  status: WorkflowNodeRunItem["status"],
  pendingInteraction: Record<string, unknown> | null = null,
  extra: Partial<WorkflowNodeRunItem> = {},
): WorkflowNodeRunItem {
  return {
    node_run_id: `wfn_${nodeId}`,
    workflow_run_id: "wfr_approval_1",
    node_id: nodeId,
    node_type: nodeType,
    attempt: 1,
    status,
    inputs: {},
    output_text: "",
    output_data: {},
    artifact_ids: [],
    agent_run_id: null,
    runtime_thread_id: null,
    pending_interaction: pendingInteraction,
    error_message: null,
    side_effect_committed: false,
    started_at: "2026-12-28T01:00:00Z",
    completed_at: status === "COMPLETED" ? "2026-12-28T01:00:05Z" : null,
    ...extra,
  };
}

function makeWaitingRun(): WorkflowRunItem {
  return {
    workflow_run_id: "wfr_approval_1",
    workflow_id: "wf_runtime_inter_001",
    version_id: "wfv_1",
    workspace_id: "ws_1",
    principal_id: "usr_1",
    trigger_type: "manual",
    schedule_id: null,
    status: "WAITING_INPUT",
    inputs: {},
    outputs: {},
    error_message: null,
    started_at: "2026-12-28T01:00:00Z",
    completed_at: null,
    created_at: "2026-12-28T01:00:00Z",
    updated_at: "2026-12-28T01:00:05Z",
    nodes: [
      makeNodeRun("start", "input", "COMPLETED"),
      makeNodeRun("calc_budget", "llm", "COMPLETED"),
      makeNodeRun("finance_review", "human_review", "WAITING_INPUT", {
        kind: "human_input",
        title: "财务负责人确认",
        prompt: "请核对平台研发部 Q4 预算增补测算结果（¥128,000），确认是否批准执行。",
        upstream_preview: {
          calc_budget: JSON.stringify({
            department: "平台研发部",
            delta_amount_cny: 128000,
          }),
        },
        fields: [
          {
            key: "approval_code",
            label: "审批单号",
            required: true,
            placeholder: "例如：FIN-2026-Q4-018",
          },
        ],
        allow_skip: false,
        allow_response_attachments: true,
        require_reason_on_reject: true,
        on_reject: "cancel",
        notifications: [{ label: "平台待办提醒", status: "sent" }],
      }),
      makeNodeRun("deliver", "output", "PENDING"),
    ],
  };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("extractRuntimeInteractions domain rules", () => {
  it("extracts ordered waiting and error_recovery interactions with proper autoOpen policy", () => {
    const waitingRun = makeWaitingRun();
    const items = extractRuntimeInteractions(waitingRun, APPROVAL_DSL);
    expect(items).toHaveLength(1);
    expect(items[0].kind).toBe("human_input");
    expect(items[0].severity).toBe("waiting");
    expect(items[0].autoOpen).toBe(true);
    expect(items[0].actionLabel).toBe("处理审批");
    expect(items[0].nodeTitle).toBe("财务负责人确认");

    // Upstream preview parses JSON object into structured KV pairs using DSL node title
    const preview = parseUpstreamPreviewEntries(items[0].rawPending.upstream_preview, APPROVAL_DSL);
    expect(preview).toHaveLength(1);
    expect(preview[0].label).toBe("测算预算影响");
    expect(preview[0].kv).toEqual([
      ["department", "平台研发部"],
      ["delta_amount_cny", "128000"],
    ]);

    // FAILED run produces error_recovery with autoOpen = false
    const failedRun: WorkflowRunItem = {
      ...waitingRun,
      workflow_run_id: "wfr_failed_1",
      status: "FAILED",
      error_message: "上游接口超时",
      nodes: [
        makeNodeRun("start", "input", "COMPLETED"),
        makeNodeRun("calc_budget", "llm", "FAILED", null, { error_message: "上游接口超时" }),
      ],
    };
    const failedItems = extractRuntimeInteractions(failedRun, APPROVAL_DSL);
    expect(failedItems).toHaveLength(1);
    expect(failedItems[0].kind).toBe("error_recovery");
    expect(failedItems[0].severity).toBe("error");
    expect(failedItems[0].autoOpen).toBe(false);
    expect(failedItems[0].actionLabel).toBe("处理异常");
  });

  it("extracts multiple concurrent waiting nodes (approval + credential_recovery) in DSL order", () => {
    const multiDsl: WorkflowDSL = {
      schema_version: "1.0",
      name: "多阻塞并行流",
      nodes: [
        { id: "n_http", type: "http_request", title: "抓取竞品" },
        { id: "n_review", type: "human_review", title: "人工审批" },
      ],
      edges: [],
    };
    const multiRun: WorkflowRunItem = {
      ...makeWaitingRun(),
      nodes: [
        makeNodeRun("n_review", "human_review", "WAITING_APPROVAL", {
          kind: "approval",
          title: "人工审批",
        }),
        makeNodeRun("n_http", "http_request", "WAITING_INPUT", {
          kind: "credential_recovery",
          title: "抓取竞品",
          message: "Chrome 登录态已过期",
          connector_id: "conn_1",
          transport: "http_session",
        }),
      ],
    };
    const extracted = extractRuntimeInteractions(multiRun, multiDsl);
    expect(extracted.map((x) => [x.nodeId, x.kind])).toEqual([
      ["n_http", "credential_recovery"],
      ["n_review", "approval"],
    ]);
  });
});

describe("WorkflowCanvasDrawer unified runtime interaction panel integration", () => {
  it("auto-opens right runtime interaction panel without legacy top banners, enforces validation, supports dismiss/reopen, and submits review", async () => {
    const wf = makeWorkflow();
    let currentRun: WorkflowRunItem = makeWaitingRun();
    const respondPayloads: Array<Record<string, unknown>> = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith(`/workflows/${wf.workflow_id}`) && method === "GET") {
        return Response.json(wf);
      }
      if (url.includes(`/workflows/${wf.workflow_id}/runs`) && method === "GET") {
        return Response.json([currentRun]);
      }
      if (url.includes(`/workflow-runs/${currentRun.workflow_run_id}/nodes/finance_review/respond`) && method === "POST") {
        const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
        respondPayloads.push(body);
        currentRun = {
          ...currentRun,
          status: "COMPLETED",
          completed_at: "2026-12-28T01:02:00Z",
          nodes: (currentRun.nodes ?? []).map((n) =>
            n.node_id === "finance_review" || n.node_id === "deliver"
              ? { ...n, status: "COMPLETED", pending_interaction: null }
              : n,
          ),
        };
        return Response.json(currentRun);
      }
      if (url.includes("/workflow-runs/")) {
        return Response.json(currentRun);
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

    // 1. Auto-opens unified right Runtime Interaction Panel with single 38px top bar and zero legacy banners
    const panel = await screen.findByTestId("workflow-runtime-interaction-panel");
    expect(panel).toHaveAttribute("data-interaction-kind", "human_input");
    expect(screen.queryByTestId("workflow-human-review-banner")).toBeNull();
    expect(screen.getAllByTestId("workflow-live-progress-banner")).toHaveLength(1);
    expect(screen.getByTestId("runtime-interaction-node-title")).toHaveTextContent("财务负责人确认");
    expect(screen.getByTestId("runtime-interaction-prompt")).toHaveTextContent("¥128,000");
    expect(screen.getByTestId("runtime-interaction-upstream")).toHaveTextContent("平台研发部");
    expect(screen.getByTestId("runtime-interaction-footer")).toBeInTheDocument();

    // 2. Closing the panel keeps it dismissed even after query invalidation/polling
    fireEvent.click(screen.getByTestId("runtime-interaction-close-btn"));
    expect(screen.queryByTestId("workflow-runtime-interaction-panel")).toBeNull();

    await act(async () => {
      await qc.invalidateQueries({ queryKey: ["workflow-run-detail"] });
    });
    expect(screen.queryByTestId("workflow-runtime-interaction-panel")).toBeNull();

    // 3. Re-opening from the single 38px top status bar button restores the panel
    const toggleBtn = screen.getByTestId("workflow-runtime-interaction-toggle-btn");
    expect(toggleBtn).toHaveTextContent("处理审批");
    fireEvent.click(toggleBtn);
    expect(await screen.findByTestId("workflow-runtime-interaction-panel")).toBeInTheDocument();

    // 4. Switching to 节点配置 shows return-to-interaction cue and cleanly switches back
    fireEvent.click(screen.getByTestId("runtime-interaction-open-config-btn"));
    const returnCue = await screen.findByTestId("workflow-inspector-return-interaction-cue");
    expect(returnCue).toHaveTextContent("返回交互面板");
    fireEvent.click(screen.getByRole("button", { name: /返回交互面板/ }));
    expect(await screen.findByTestId("workflow-runtime-interaction-panel")).toBeInTheDocument();

    // 5. Required field validation blocks Approve when empty
    fireEvent.click(screen.getByTestId("runtime-interaction-approve-btn"));
    expect(await screen.findByTestId("runtime-interaction-error")).toHaveTextContent("审批单号");
    expect(respondPayloads).toHaveLength(0);

    // 6. Reject reason validation blocks Reject when require_reason_on_reject is true and comment is empty
    fireEvent.click(screen.getByTestId("runtime-interaction-reject-btn"));
    expect(await screen.findByTestId("runtime-interaction-error")).toHaveTextContent("拒绝审核原因");
    expect(respondPayloads).toHaveLength(0);

    // 7. Filling required field and approving sends payload and closes interaction panel once completed
    fireEvent.change(screen.getByLabelText(/审批单号/), { target: { value: "FIN-2026-Q4-018" } });
    fireEvent.change(screen.getByLabelText(/审批意见/), { target: { value: "核对无误，同意增补" } });
    fireEvent.click(screen.getByTestId("runtime-interaction-approve-btn"));

    await waitFor(() => {
      expect(respondPayloads).toHaveLength(1);
    });
    expect(respondPayloads[0]).toMatchObject({
      approved: true,
      action: "approve",
      comment: "核对无误，同意增补",
      values: { approval_code: "FIN-2026-Q4-018" },
    });

    await waitFor(() => {
      expect(screen.queryByTestId("workflow-runtime-interaction-panel")).toBeNull();
    });
  });

  it("does NOT auto-open panel for terminal FAILED runs, but opens error_recovery panel when user clicks top bar", async () => {
    const wf = makeWorkflow();
    const failedRun: WorkflowRunItem = {
      ...makeWaitingRun(),
      workflow_run_id: "wfr_failed_ui_1",
      status: "FAILED",
      error_message: "结算接口返回 502",
      nodes: [
        makeNodeRun("start", "input", "COMPLETED"),
        makeNodeRun("calc_budget", "llm", "FAILED", null, {
          error_message: "结算接口返回 502",
          logs: [{ ts: "2026-12-28T01:00:02Z", level: "error", message: "HTTP 502 Bad Gateway" }],
        }),
      ],
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith(`/workflows/${wf.workflow_id}`)) return Response.json(wf);
      if (url.includes(`/workflows/${wf.workflow_id}/runs`)) return Response.json([failedRun]);
      if (url.includes("/workflow-runs/")) return Response.json(failedRun);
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

    const failedBar = await screen.findByTestId("workflow-failed-status-bar");
    expect(failedBar).toHaveTextContent("结算接口返回 502");
    expect(screen.queryByTestId("workflow-runtime-interaction-panel")).toBeNull();

    // Clicking "处理异常" opens the unified runtime interaction panel in error_recovery mode
    fireEvent.click(screen.getByTestId("workflow-runtime-interaction-toggle-btn"));
    const panel = await screen.findByTestId("workflow-runtime-interaction-panel");
    expect(panel).toHaveAttribute("data-interaction-kind", "error_recovery");
    expect(screen.getByTestId("runtime-interaction-error-summary")).toHaveTextContent("结算接口返回 502");
  });
});
