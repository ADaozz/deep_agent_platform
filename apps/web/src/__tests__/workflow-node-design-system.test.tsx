import { ReactFlowProvider } from "@xyflow/react";
import { render, screen } from "@testing-library/react";
import React from "react";
import { describe, expect, it } from "vitest";

import { WorkflowNodeCard, type FlowNodeData } from "@/features/workflows/WorkflowNodeCard";
import { buildWorkflowGraph } from "@/features/workflows/workflowGraph";
import { estimateNodeHeight } from "@/features/workflows/workflowLayout";
import { resolveNodeRuntimeChrome } from "@/features/workflows/nodes/workflowNodeTokens";
import type { WorkflowDSL, WorkflowNodeRunItem, WorkflowNodeSpec } from "@/lib/api";

function makeNodeRun(
  nodeId: string,
  nodeType: WorkflowNodeSpec["type"],
  status: WorkflowNodeRunItem["status"],
  extra: Partial<WorkflowNodeRunItem> = {},
): WorkflowNodeRunItem {
  return {
    node_run_id: `wfn_${nodeId}`,
    workflow_run_id: "wfr_demo",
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
    pending_interaction: null,
    error_message: null,
    side_effect_committed: false,
    started_at: "2026-12-29T00:00:00Z",
    completed_at: status === "COMPLETED" || status === "FAILED" ? "2026-12-29T00:00:01Z" : null,
    ...extra,
  };
}

function renderCard(
  dsl: WorkflowDSL,
  spec: WorkflowNodeSpec,
  opts: Partial<FlowNodeData> & { selected?: boolean } = {},
) {
  const graph = buildWorkflowGraph(dsl);
  const { selected = false, ...rest } = opts;
  return render(
    <ReactFlowProvider>
      <WorkflowNodeCard
        id={spec.id}
        type="workflowNode"
        selected={selected}
        dragging={false}
        draggable={false}
        selectable
        deletable={false}
        zIndex={0}
        isConnectable
        positionAbsoluteX={0}
        positionAbsoluteY={0}
        data={{
          spec,
          dsl,
          graph,
          ...rest,
        }}
      />
    </ReactFlowProvider>,
  );
}

describe("Unified Workflow Node Design System", () => {
  it("keeps the seven runtime borders independent of the node type accent", () => {
    const cases: Array<[Parameters<typeof resolveNodeRuntimeChrome>[0], string]> = [
      [{}, "default"],
      [{ selected: true }, "selected"],
      [{ status: "RUNNING" }, "running"],
      [{ status: "WAITING_APPROVAL" }, "waiting"],
      [{ status: "COMPLETED" }, "completed"],
      [{ status: "FAILED" }, "failed"],
      [{ hasConfigErrors: true }, "unconfigured"],
    ];
    for (const [input, expectedState] of cases) {
      const chrome = resolveNodeRuntimeChrome(input);
      expect(chrome.state).toBe(expectedState);
      expect(chrome.containerClass).not.toMatch(/border-t-/);
      expect(chrome.containerClass).not.toMatch(/ring-/);
    }
  });

  it.each([
    ["input", "default"],
    ["condition", "selected"],
    ["human_review", "running"],
  ] as const)("keeps one 3px icon-colored accent on %s nodes in the %s state", (type, state) => {
    const spec: WorkflowNodeSpec = { id: "step", type };
    renderCard({ name: "采购审批", nodes: [spec], edges: [] }, spec, {
      selected: state === "selected",
      onQuickAdd: () => {},
      nodeRun: state === "running" ? makeNodeRun(spec.id, type, "RUNNING") : undefined,
    });

    const card = screen.getByTestId("wf-node-step");
    expect(card).toHaveAttribute("data-visual-state", state);
    const accents = card.querySelectorAll("[data-node-accent]");
    expect(accents).toHaveLength(1);
    expect(accents[0]).toHaveAttribute("aria-hidden", "true");
    expect(accents[0]).toHaveClass("absolute", "pointer-events-none", "before:h-[3px]", "before:bg-current");
    expect(accents[0].parentElement).toBe(card.querySelector("svg:not(button svg)")?.parentElement);
  });

  it("hides truncated approval prompt templates on human_review canvas cards and shows only approver, rules, ports & status", () => {
    const reviewSpec: WorkflowNodeSpec = {
      id: "dept_review",
      type: "human_review",
      title: "一级审批 · 部门主管",
      review_prompt: "请核实 {{inputs.department}} 提交的 {{inputs.title}}（单号 {{inputs.order_id}}）",
      reviewer_principal_ids: ["usr_alice"],
      require_reason_on_reject: true,
    };
    const dsl: WorkflowDSL = {
      name: "审批流",
      nodes: [
        { id: "in_1", type: "input", title: "输入" },
        reviewSpec,
        { id: "out_1", type: "output", title: "输出" },
      ],
      edges: [
        { source: "in_1", target: "dept_review" },
        { source: "dept_review", target: "out_1", condition_label: "approved" },
      ],
    };

    renderCard(dsl, reviewSpec, {
      memberNameMap: { usr_alice: "林敏" },
      nodeRun: makeNodeRun("dept_review", "human_review", "WAITING_APPROVAL"),
      runStatus: "WAITING_APPROVAL",
    });

    const card = screen.getByTestId("wf-node-dept_review");
    expect(card).toHaveAttribute("data-visual-state", "waiting");
    expect(card).toHaveTextContent("林敏");
    expect(card).toHaveTextContent("驳回必填原因");
    expect(card).toHaveTextContent("通过");
    expect(card).toHaveTextContent("驳回");
    expect(card).toHaveTextContent("待审批");
    expect(card).not.toHaveTextContent("{{inputs.department}}");
    expect(card).not.toHaveTextContent("请核实");
  });

  it("renders dynamic condition branch heights, right-aligned ELSE, and local inline errors for unconfigured branches", () => {
    const cond2: WorkflowNodeSpec = {
      id: "cond_unconfigured",
      type: "condition",
      title: "金额路由",
      cases: [{ id: "c1", label: "大额单据", expression: "" }],
    };
    const cond4: WorkflowNodeSpec = {
      id: "cond_many",
      type: "condition",
      title: "多级路由",
      cases: [
        { id: "c1", label: "超大额", expression: "inputs.amount >= 100000" },
        { id: "c2", label: "大额", expression: "inputs.amount >= 50000" },
        { id: "c3", label: "常规", expression: "inputs.amount >= 10000" },
      ],
    };
    const dsl: WorkflowDSL = { name: "条件测试", nodes: [cond2, cond4], edges: [] };

    expect(estimateNodeHeight(dsl, cond4)).toBeGreaterThan(estimateNodeHeight(dsl, cond2));

    renderCard(dsl, cond2, {
      issues: [{ code: "unsafe_condition", severity: "error", nodeId: "cond_unconfigured", message: "条件未填写" }],
    });

    const card = screen.getByTestId("wf-node-cond_unconfigured");
    expect(card).toHaveAttribute("data-visual-state", "unconfigured");
    expect(card.querySelector('[data-zone="configuration"]')).toBeNull();
    expect(screen.getByTestId("wf-cond-case-cond_unconfigured-c1-error")).toHaveTextContent("未配置条件");
    expect(screen.getByTestId("wf-cond-case-cond_unconfigured-else")).toHaveTextContent("ELSE");
    expect(screen.getByTestId("wf-cond-case-cond_unconfigured-else")).not.toHaveTextContent("其余");
  });
});
