import { fireEvent, render, screen } from "@testing-library/react";
import React from "react";
import { describe, expect, it, vi } from "vitest";

import { ModalHostProvider } from "@/components/modal/ModalHost";
import type { AuthSession, WorkflowDSL, WorkflowNodeRunItem, WorkflowRunItem } from "@/lib/api";
import { LoginAgentShowcase } from "@/features/auth/LoginAgentShowcase";
import { WorkflowExecutionTrace } from "@/features/workflows/WorkflowExecutionTrace";
import { WorkflowMiniTopology } from "@/features/workflows/WorkflowMiniTopology";
import { NodeExecutionDetailsSection } from "@/features/workflows/WorkflowNodeExecution";
import { analyzeWorkflowTopology, computeMiniTopology } from "@/features/workflows/workflowMiniGraph";
import { deriveEdgeFlowState } from "@/features/workflows/workflowRunStatus";

const SESSION: AuthSession = {
  token: "tok_test",
  tenantId: "ten_1",
  workspaceId: "ws_1",
  principalId: "usr_1",
  email: "admin@example.com",
  displayName: "管理员",
  role: "org_owner",
};

const PARALLEL_COND_LOOP_DSL: WorkflowDSL = {
  schema_version: "2.0",
  name: "多分支质量门控",
  inputs: {},
  nodes: [
    { id: "n_in", type: "input", title: "输入" },
    { id: "n_a", type: "code", title: "渠道A分析" },
    { id: "n_b", type: "code", title: "渠道B分析" },
    {
      id: "n_cond",
      type: "condition",
      title: "质量门控",
      cases: [
        { id: "pass", label: "达标", expression: "True" },
        { id: "retry", label: "复检", expression: "False" },
      ],
    },
    { id: "n_review", type: "human_review", title: "人工复核" },
    { id: "n_out", type: "output", title: "生成报告" },
  ],
  edges: [
    { source: "n_in", target: "n_a", edge_kind: "normal" },
    { source: "n_in", target: "n_b", edge_kind: "normal" },
    { source: "n_a", target: "n_cond", edge_kind: "normal" },
    { source: "n_b", target: "n_cond", edge_kind: "normal" },
    { source: "n_cond", target: "n_out", edge_kind: "normal", condition_label: "pass" },
    { source: "n_cond", target: "n_review", edge_kind: "normal", condition_label: "retry" },
    { source: "n_review", target: "n_out", edge_kind: "normal" },
    { source: "n_review", target: "n_a", edge_kind: "loop_back", max_iterations: 3 },
  ],
};

function makeNodeRun(partial: Partial<WorkflowNodeRunItem> & Pick<WorkflowNodeRunItem, "node_run_id" | "node_id" | "node_type" | "status">): WorkflowNodeRunItem {
  return {
    workflow_run_id: "run_12345678",
    attempt: 1,
    inputs: {},
    output_text: "",
    output_data: {},
    artifact_ids: [],
    agent_run_id: null,
    runtime_thread_id: null,
    pending_interaction: null,
    error_message: null,
    side_effect_committed: false,
    started_at: null,
    completed_at: null,
    metrics: null,
    logs: [],
    ...partial,
  };
}

describe("Workflow mini topology & branch accuracy", () => {
  it("preserves parallel lanes, conditional forks, joins, and loop-back arcs without flattening", () => {
    const summary = analyzeWorkflowTopology(PARALLEL_COND_LOOP_DSL);
    expect(summary.nodeCount).toBe(6);
    expect(summary.hasParallel).toBe(true);
    expect(summary.parallelBranchCount).toBe(2);
    expect(summary.conditionCount).toBe(1);
    expect(summary.loopCount).toBe(1);
    expect(summary.humanReviewCount).toBe(1);
    expect(summary.joinCount).toBeGreaterThanOrEqual(2);

    const layout = computeMiniTopology(PARALLEL_COND_LOOP_DSL);
    const nodeA = layout.nodes.find((n) => n.id === "n_a")!;
    const nodeB = layout.nodes.find((n) => n.id === "n_b")!;
    expect(nodeA.layer).toBe(nodeB.layer);
    expect(nodeA.lane).not.toBe(nodeB.lane);
    expect(nodeA.y).not.toBe(nodeB.y);

    const loopEdge = layout.edges.find((e) => e.isLoopBack);
    expect(loopEdge).toBeDefined();
    expect(loopEdge?.source).toBe("n_review");
    expect(loopEdge?.target).toBe("n_a");
  });

  it("does not color untaken conditional branches as completed or running when joining a completed node", () => {
    expect(deriveEdgeFlowState("COMPLETED", "COMPLETED", false, { branchMatched: true })).toBe("completed");
    expect(deriveEdgeFlowState("COMPLETED", "COMPLETED", false, { branchMatched: false })).toBe("idle");
    expect(deriveEdgeFlowState("COMPLETED", "RUNNING", false, { branchMatched: false })).toBe("idle");
    expect(deriveEdgeFlowState("COMPLETED", "SKIPPED", false, { branchMatched: false })).toBe("skipped");
  });

  it("renders WorkflowMiniTopology card & sparkline cleanly with single text match for short titles", () => {
    const { rerender } = render(<WorkflowMiniTopology dsl={PARALLEL_COND_LOOP_DSL} variant="card" />);
    const container = screen.getByTestId("workflow-mini-topology");
    expect(container).toHaveAttribute("data-has-parallel", "true");
    expect(container).toHaveAttribute("data-has-condition", "true");
    expect(container).toHaveAttribute("data-has-loop", "true");
    expect(screen.getByText("渠道A分析")).toBeInTheDocument();
    expect(screen.getByText("渠道B分析")).toBeInTheDocument();

    rerender(<WorkflowMiniTopology dsl={PARALLEL_COND_LOOP_DSL} variant="sparkline" />);
    expect(screen.getByTestId("workflow-mini-sparkline")).toBeInTheDocument();
  });
});

describe("WorkflowExecutionTrace & NodeExecutionDetailsSection progressive disclosure", () => {
  const sampleNodes: WorkflowNodeRunItem[] = [
    makeNodeRun({
      node_run_id: "nr_1",
      node_id: "n_in",
      node_type: "input",
      status: "COMPLETED",
      started_at: "2026-12-28T03:00:00.000Z",
      completed_at: "2026-12-28T03:00:00.200Z",
      metrics: { duration_ms: 200 },
    }),
    makeNodeRun({
      node_run_id: "nr_2",
      node_id: "n_a",
      node_type: "code",
      status: "COMPLETED",
      attempt: 2,
      started_at: "2026-12-28T03:00:00.200Z",
      completed_at: "2026-12-28T03:00:01.400Z",
      inputs: { source_url: "https://example.com" },
      output_text: "A".repeat(900),
      output_data: { summary: "ok", _metrics: { hidden: true } },
      artifact_ids: ["file_art_1", "file_art_2"],
      metrics: {
        duration_ms: 1200,
        usage: { input_tokens: 400, output_tokens: 200, cached_tokens: 100, total_tokens: 600 },
        rounds: [
          { attempt: 1, metrics: { duration_ms: 500 } },
          { attempt: 2, metrics: { duration_ms: 1200 } },
        ],
      },
      logs: [
        { ts: "2026-12-28T03:00:00.300Z", level: "info", message: "开始处理渠道A" },
        { ts: "2026-12-28T03:00:01.300Z", level: "warn", message: "触发一次重试" },
      ],
    }),
    makeNodeRun({
      node_run_id: "nr_3",
      node_id: "n_b",
      node_type: "code",
      status: "COMPLETED",
      started_at: "2026-12-28T03:00:00.200Z",
      completed_at: "2026-12-28T03:00:01.000Z",
      metrics: { duration_ms: 800 },
    }),
  ];

  const sampleRun: WorkflowRunItem = {
    workflow_run_id: "run_12345678",
    workflow_id: "wf_1",
    version_id: null,
    workspace_id: "ws_1",
    principal_id: "usr_1",
    trigger_type: "manual",
    schedule_id: null,
    status: "COMPLETED",
    inputs: {},
    outputs: {},
    error_message: null,
    started_at: "2026-12-28T03:00:00.000Z",
    completed_at: "2026-12-28T03:00:02.000Z",
    created_at: "2026-12-28T03:00:00.000Z",
    updated_at: "2026-12-28T03:00:02.000Z",
    nodes: sampleNodes,
  };

  it("groups parallel waves and triggers node selection in WorkflowExecutionTrace", () => {
    const onSelectNode = vi.fn();
    render(
      <WorkflowExecutionTrace
        runs={[sampleRun]}
        selectedRunId="run_12345678"
        activeRunId={null}
        runDetail={sampleRun}
        activeDsl={PARALLEL_COND_LOOP_DSL}
        onSelectRun={vi.fn()}
        onSelectNode={onSelectNode}
      />,
    );

    expect(screen.getByText(/并行 ×2/)).toBeInTheDocument();
    expect(screen.getByText("渠道A分析")).toBeInTheDocument();
    expect(screen.getByText("渠道B分析")).toBeInTheDocument();

    fireEvent.click(screen.getByText("渠道A分析"));
    expect(onSelectNode).toHaveBeenCalledWith("n_a", true);
  });

  it("supports full untruncated output expansion, multi-round metrics, and all artifacts without forbidden copy", () => {
    const onDownloadFile = vi.fn();
    render(
      <ModalHostProvider>
        <NodeExecutionDetailsSection
          session={SESSION}
          selectedRunNode={sampleNodes[1]}
          selectedRunId="run_12345678"
          metricSummary="1.2s"
          onDownloadFile={onDownloadFile}
        />
      </ModalHostProvider>,
    );

    const details = screen.getByTestId("workflow-node-execution-details");
    expect(details.textContent).not.toContain("执行耗时");

    // Full output expansion beyond 800 chars
    const expandBtn = screen.getByRole("button", { name: /展开全文/ });
    fireEvent.click(expandBtn);
    expect(details.textContent).toContain("A".repeat(900));

    // All artifacts (not only index 0) are rendered & downloadable
    const downloadBtns = screen.getAllByRole("button", { name: /下载/ });
    expect(downloadBtns.length).toBeGreaterThanOrEqual(2);
    fireEvent.click(downloadBtns[1]);
    expect(onDownloadFile).toHaveBeenCalledWith("file_art_2", expect.any(String));

    // Multi-round history section exists
    expect(screen.getByText(/多轮记录/)).toBeInTheDocument();
  });
});

describe("LoginAgentShowcase", () => {
  it("renders static-first monochrome Agent Core architecture cleanly", () => {
    render(<LoginAgentShowcase />);
    expect(screen.getByText("Agent Core")).toBeInTheDocument();
    expect(screen.getByText("模型")).toBeInTheDocument();
    expect(screen.getByText("知识库")).toBeInTheDocument();
    expect(screen.getByText("工具")).toBeInTheDocument();
    expect(screen.getByText("工作流")).toBeInTheDocument();
  });

  it("keeps only the names on the nodes and shares the detail line across hover and focus", () => {
    render(<LoginAgentShowcase />);
    const nodes = screen.getAllByRole("button");
    expect(nodes.map((node) => node.textContent)).toEqual(["模型", "知识库", "工具", "工作流"]);

    const caption = screen.getByText("统一调度模型、知识、工具与工作流");
    fireEvent.focus(nodes[1]);
    expect(caption).toHaveTextContent("检索授权文档");
    fireEvent.mouseEnter(nodes[3]);
    expect(caption).toHaveTextContent("可复用的流程");
    fireEvent.mouseLeave(nodes[3]);
    expect(caption).toHaveTextContent("检索授权文档");
    fireEvent.blur(nodes[1]);
    expect(caption).toHaveTextContent("统一调度模型、知识、工具与工作流");
  });
});
