import { describe, expect, it } from "vitest";
import type { WorkflowDSL } from "@/lib/api";
import { computeHoverHighlight, nodeNextSteps, nodeOutputConsumers, upstreamIds } from "@/features/workflows/workflowGraph";
import { buildWorkflowValidationSummary } from "@/features/workflows/workflowValidation";

const flow: WorkflowDSL = {
  name: "调研",
  inputs: { topic: { type: "string" } },
  nodes: [
    { id: "start", type: "input" },
    { id: "a", type: "llm", instruction: "{{ inputs.topic }}" },
    { id: "b", type: "llm", instruction: "{{inputs.topic}}" },
    { id: "c", type: "tool", tool_name: "search", tool_args: {
      body: { data: ["{{ nodes.a.output }}", "{{ nodes.a.output }}", "{{nodes.missing.output}}"] },
      extra: "{{nodes.a.output}}",
    }, state_updates: { last: "{{nodes.c.output}}" } },
    { id: "out", type: "output", instruction: "{{nodes.a.output.text}}" },
  ],
  edges: [
    { source: "start", target: "a" }, { source: "start", target: "b" },
    { source: "a", target: "c" }, { source: "b", target: "c" },
    { source: "c", target: "out" }, { source: "out", target: "a", edge_kind: "loop_back", max_iterations: 2 },
  ],
};

describe("workflow graph projections", () => {
  it("checks nested tool arguments, permits self state updates and reports duplicate cases", () => {
    const validation = buildWorkflowValidationSummary(flow, [], true);
    expect(validation.byNode.get("c")?.map(issue => issue.code)).toEqual(["unknown_node_ref"]);
    expect(validation.errorCount).toBe(1);
    const branch = { id: "ok", expression: "True" };
    const dsl: WorkflowDSL = { ...flow, nodes: [...flow.nodes, { id: "cond", type: "condition", cases: [branch, branch] }] };
    expect(buildWorkflowValidationSummary(dsl, [], true).byNode.get("cond")).toContainEqual(
      expect.objectContaining({ code: "duplicate_condition_case" }),
    );
  });

  it("unions paths from one output to all consumers without adding unrelated branches or loop backs", () => {
    expect(nodeOutputConsumers(flow, "a").map(c => [c.fieldName, c.targetNodeId, c.paramName])).toEqual([
      ["output", "c", "body"], ["output.text", "out", "输出内容"],
    ]);
    const highlight = computeHoverHighlight(flow, { kind: "output", sourceNodeId: "a", fieldName: "output" });
    expect(highlight?.nodeIds).toEqual(new Set(["a", "c", "out"]));
    expect(highlight?.edgeIndices).toEqual(new Set([2, 4]));
    expect(upstreamIds(flow, "a")).toEqual(new Set(["start"]));
    expect(nodeNextSteps(flow, flow.nodes[4])[0].targets[0]).toMatchObject({ edgeIndex: 5, edgeKind: "loop_back" });
    expect(computeHoverHighlight(flow, null)).toBeNull();
  });

  it("does not miss a local cycle or a duplicated id while the server validation is stale", () => {
    const dsl = {
      ...flow, nodes: [...flow.nodes, flow.nodes[2]],
      edges: [...flow.edges, {source: "c", target: "b"}],
    };
    const result = buildWorkflowValidationSummary(dsl, [], true);
    expect(result.globalIssues.map(i => i.code)).toContain("graph_cycle");
    expect(result.byNode.get("b")).toContainEqual(expect.objectContaining({ code: "duplicate_node_id" }));
    expect(upstreamIds(dsl, "b").has("b")).toBe(false);
  });
});

it("does not reuse references or highlights after an edit or undo", async () => {
  const { buildWorkflowGraph } = await import("@/features/workflows/workflowGraph");
  const before = buildWorkflowGraph(flow);
  const edited = { ...flow, nodes: flow.nodes.map(node => node.id === "out" ? { ...node, instruction: "{{nodes.b.output}}" } : node) };
  const after = buildWorkflowGraph(edited);
  const focus = { kind: "output", sourceNodeId: "a", fieldName: "output" } as const;
  expect(computeHoverHighlight(edited, focus, after)?.nodeIds.has("out")).toBe(false);
  expect(computeHoverHighlight(flow, focus, before)?.nodeIds.has("out")).toBe(true);
  expect(before.outputs.get("start")?.map(f => f.name)).toEqual(["topic"]);
});

it("carries rounded seconds into the next minute", async () => {
  const { formatDurationMs } = await import("@/features/workflows/workflowGraph");
  expect(formatDurationMs(119_990)).toBe("2m");
  expect(formatDurationMs(59_999)).toBe("1m");
  expect(formatDurationMs(-1)).toBeNull();
});
