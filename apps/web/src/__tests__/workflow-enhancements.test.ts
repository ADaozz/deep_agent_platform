import { describe, expect, it } from "vitest";

import {
  addStep,
  buildWorkflowGraph,
  canDeleteNode,
  cloneNodeSpec,
  computeEdgePathRoles,
  computeHoverHighlight,
  connectSteps,
  nodeBranchPorts,
  nodeNextSteps,
  nodeOutputFields,
  variablesFor,
} from "@/features/workflows/workflowGraph";
import { buildWorkflowValidationSummary } from "@/features/workflows/workflowValidation";
import type { WorkflowDSL } from "@/lib/api";

const sampleDsl: WorkflowDSL = {
  name: "测试流程",
  inputs: { doc: { type: "file", required: true } },
  state_schema: { form_spec: { type: "json", reducer: "replace" } },
  nodes: [
    { id: "n_in", type: "input", title: "输入", position: { x: 40, y: 120 } },
    {
      id: "n_gate",
      type: "condition",
      title: "校验门禁",
      cases: [
        { id: "pass", label: "通过", expression: "state.form_spec != None" },
        { id: "fix", label: "修复", expression: "state.form_spec == None" },
      ],
      position: { x: 360, y: 120 },
    },
    {
      id: "n_compile",
      type: "code",
      title: "编译 HTML",
      code: "def main(inputs, nodes, state):\n    return {'html': state.get('form_spec')}\n",
      position: { x: 680, y: 60 },
    },
    {
      id: "n_fix",
      type: "llm",
      title: "定向修复",
      instruction: "修复 {{state.form_spec}}",
      position: { x: 680, y: 260 },
    },
    {
      id: "n_review",
      type: "human_review",
      title: "发布确认",
      review_prompt: "请审核 {{nodes.n_compile.html}}",
      notify_platform: true,
      notify_channels: [
        {
          id: "ch1",
          channel_type: "webhook",
          label: "钉钉通知",
          webhook_url: "https://oapi.dingtalk.com/robot/send?access_token=demo",
        },
      ],
      on_reject: "continue",
      position: { x: 1000, y: 60 },
    },
    { id: "n_out", type: "output", title: "最终输出", position: { x: 1320, y: 60 } },
  ],
  edges: [
    { source: "n_in", target: "n_gate" },
    { source: "n_gate", target: "n_compile", condition_label: "pass" },
    { source: "n_gate", target: "n_fix", condition_label: "fix" },
    { source: "n_compile", target: "n_review" },
    { source: "n_review", target: "n_out" },
  ],
};

describe("Unified Hover Highlight", () => {
  it("hovering a node focuses itself and direct upstream/downstream neighbors consistently", () => {
    const graph = buildWorkflowGraph(sampleDsl);
    const hl = computeHoverHighlight(sampleDsl, { kind: "node", nodeId: "n_compile" }, graph);
    expect(hl).not.toBeNull();
    expect(hl!.nodeIds.has("n_compile")).toBe(true);
    expect(hl!.nodeIds.has("n_gate")).toBe(true);
    expect(hl!.nodeIds.has("n_review")).toBe(true);
    expect(hl!.nodeIds.has("n_fix")).toBe(false);
    expect(hl!.edgeIndices.has(1)).toBe(true);
    expect(hl!.edgeIndices.has(3)).toBe(true);
  });

  it("hovering a state variable without a source node falls back to neighbor focus instead of isolating 1 node", () => {
    const graph = buildWorkflowGraph(sampleDsl);
    const hl = computeHoverHighlight(
      sampleDsl,
      { kind: "var", path: "state.form_spec", sourceNodeId: undefined, consumerNodeId: "n_compile" },
      graph,
    );
    expect(hl).not.toBeNull();
    expect(hl!.nodeIds.size).toBeGreaterThan(1);
    expect(hl!.nodeIds.has("n_gate")).toBe(true);
    expect(hl!.nodeIds.has("n_review")).toBe(true);
  });

  it("hovering an unconnected condition branch does not isolate 1 node", () => {
    const graph = buildWorkflowGraph(sampleDsl);
    const hl = computeHoverHighlight(
      sampleDsl,
      { kind: "branch", sourceNodeId: "n_gate", branchId: "else" },
      graph,
    );
    expect(hl).not.toBeNull();
    expect(hl!.handleKeys.has("n_gate:else")).toBe(true);
    expect(hl!.nodeIds.size).toBeGreaterThan(1);
  });

  it("isolated single node with no edges returns null (never dims)", () => {
    const solo: WorkflowDSL = { name: "单节点", nodes: [{ id: "only", type: "input" }], edges: [] };
    expect(computeHoverHighlight(solo, { kind: "node", nodeId: "only" })).toBeNull();
  });
});

describe("Canvas Clone, Delete Guards, Loop Condition & Subworkflow", () => {
  it("clones a non-input node with unique id, offset position, and deep-copied config", () => {
    const source = sampleDsl.nodes.find((n) => n.id === "n_review")!;
    const res = cloneNodeSpec(sampleDsl, source, { x: 48, y: 48 });
    expect(res).not.toBeNull();
    const cloned = res!.dsl.nodes.find((n) => n.id === res!.clonedId)!;
    expect(cloned.id).not.toBe(source.id);
    expect(cloned.title).toContain("(副本)");
    expect(cloned.notify_channels).toHaveLength(1);
    // Deep clone isolation
    cloned.notify_channels![0].label = "已修改";
    expect(source.notify_channels![0].label).toBe("钉钉通知");
    // Input node cannot be cloned when input already exists
    expect(cloneNodeSpec(sampleDsl, sampleDsl.nodes[0])).toBeNull();
    expect(canDeleteNode(sampleDsl, "n_in")).toBe(false);
    expect(canDeleteNode(sampleDsl, "n_review")).toBe(true);
  });

  it("connects loop_back edges with loop_condition preserved", () => {
    const withLoop = connectSteps(sampleDsl, "n_fix", "n_gate", undefined, {
      edge_kind: "loop_back",
      max_iterations: 4,
      loop_condition: "state.form_spec == None",
      stagnation_key: "nodes.n_fix.output",
    });
    const loopEdge = withLoop.edges.find((e) => e.edge_kind === "loop_back");
    expect(loopEdge).toBeDefined();
    expect(loopEdge?.max_iterations).toBe(4);
    expect(loopEdge?.loop_condition).toBe("state.form_spec == None");
  });

  it("exposes enhanced human_review outputs (decision, reason, attachment_ids) and subworkflow node schema", () => {
    const vars = variablesFor(sampleDsl, "n_out");
    const paths = vars.map((v) => v.path);
    expect(paths).toContain("nodes.n_review.decision");
    expect(paths).toContain("nodes.n_review.reason");
    expect(paths).toContain("nodes.n_review.attachment_ids");

    const withSub = addStep(sampleDsl, { type: "subworkflow", id: "n_sub", source: "n_in" });
    const subNode = withSub.nodes.find((n) => n.id === "n_sub")!;
    expect(nodeOutputFields(withSub, subNode).map((f) => f.name)).toEqual(
      expect.arrayContaining(["output", "outputs", "sub_run_id", "artifact_ids"]),
    );
    const val = buildWorkflowValidationSummary(withSub, undefined, true);
    expect(val.byNode.get("n_sub")?.some((i) => i.code === "missing_subworkflow")).toBe(true);
  });

  it("exposes dual approved/rejected ports, fallback edge roles, and auto approval.* variables", () => {
    const reviewNode = sampleDsl.nodes.find((n) => n.id === "n_review")!;
    expect(nodeBranchPorts(reviewNode).map((p) => p.id)).toEqual(["approved", "rejected"]);

    const dualDsl: WorkflowDSL = {
      ...sampleDsl,
      edges: [
        ...sampleDsl.edges.filter((e) => e.source !== "n_review"),
        { source: "n_review", target: "n_out", condition_label: "approved" },
        { source: "n_review", target: "n_fix", condition_label: "rejected" },
      ],
    };
    const graph = buildWorkflowGraph(dualDsl);
    const nextSteps = nodeNextSteps(dualDsl, reviewNode, graph);
    expect(nextSteps.map((g) => g.branchId)).toEqual(["approved", "rejected"]);
    expect(nextSteps[0].targets.map((t) => t.node.id)).toEqual(["n_out"]);
    expect(nextSteps[1].targets.map((t) => t.node.id)).toEqual(["n_fix"]);

    const roles = computeEdgePathRoles(dualDsl, graph);
    const rejectEdgeIdx = dualDsl.edges.findIndex((e) => e.condition_label === "rejected");
    expect(roles.get(rejectEdgeIdx)).toBe("fallback");

    const outVars = variablesFor(dualDsl, "n_out", graph).map((v) => v.path);
    expect(outVars).toEqual(
      expect.arrayContaining([
        "approval.final_decision",
        "approval.approved",
        "approval.approval_level",
        "approval.audit_trail",
        "approval.summary",
      ]),
    );
  });
});
