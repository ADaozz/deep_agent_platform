import { describe, expect, it } from "vitest";
import type { WorkflowDSL } from "@/lib/api";
import { buildWorkflowValidationSummary } from "@/features/workflows/workflowValidation";
import {
  addStep,
  availableTypes,
  branchOf,
  canConnect,
  conditionBranchesOf,
  connectSteps,
  groupInputs,
  removeEdge,
  variablesFor,
} from "@/features/workflows/workflowGraph";

export const plan: WorkflowDSL = {
  name: "业务周报",
  inputs: { period: { type: "string" }, score: { type: "number" } },
  nodes: [
    { id: "start", type: "input" },
    { id: "a", type: "llm", title: "分析", instruction: "分析" },
    { id: "out", type: "output" },
  ],
  edges: [
    { source: "start", target: "a" },
    { source: "a", target: "out" },
  ],
};

describe("manual workflow graph operations", () => {
  it("rejects stale branch links and case IDs that dispatch to the same path", () => {
    const dsl: WorkflowDSL = {
      ...plan,
      nodes: [plan.nodes[0], { id: "a", type: "condition", cases: [
        { id: "A", expression: "True" }, { id: "a", expression: "False" },
      ] }, plan.nodes[2]],
      edges: [plan.edges[0], { source: "a", target: "out", condition_label: "true" }],
    };
    const issues = buildWorkflowValidationSummary(dsl, [], true).byNode.get("a") ?? [];
    expect(issues.map(i => i.code)).toEqual(expect.arrayContaining(["unknown_condition_branch", "duplicate_condition_case"]));
  });

  it("fans out and joins directly, without synthetic nodes or overlapping cards", () => {
    expect(availableTypes(plan)).toContain("llm");
    expect(availableTypes(plan)).toContain("code");
    expect(availableTypes(plan)).not.toContain("parallel");
    expect(availableTypes(plan)).toContain("merge");
    expect(availableTypes(plan)).toContain("timer");
    expect(availableTypes(plan)).toContain("for_each");
    expect(availableTypes(plan)).toContain("resource_lease");
    expect(availableTypes(plan)).not.toContain("input");
    const fork = addStep(plan, { type: "knowledge", id: "b", source: "start" });
    const join = connectSteps(fork, "b", "out");
    expect(join.nodes.map((n) => n.type)).toEqual(["input", "llm", "output", "knowledge"]);
    expect(join.edges).toContainEqual({ source: "start", target: "b" });
    expect(join.nodes.find((n) => n.id === "b")!.position?.y).not.toBe(120);
    expect(join.edges.filter((e) => e.target === "out")).toHaveLength(2);
    expect(canConnect(join, "b", "out")).toBe(false);
    expect(canConnect(join, "out", "a")).toBe(false);
    expect(canConnect(join, "out", "start")).toBe(false);
    expect(canConnect(join, "a", "a")).toBe(false);
    expect(variablesFor(join, "b").map((v) => v.path)).not.toContain("nodes.a.output");
    expect(variablesFor(join, "out").map((v) => v.path)).toEqual(
      expect.arrayContaining(["inputs.period", "nodes.a.output", "nodes.b.count"]),
    );
    const grouped = groupInputs(join, "out", "group");
    expect(grouped.edges.filter((e) => e.target === "group").map((e) => e.source)).toEqual(["a", "b"]);
    expect(grouped.edges.filter((e) => e.target === "out")).toEqual([{ source: "group", target: "out" }]);
    expect(plan.nodes).toHaveLength(3);
  });

  it("inserts a node on one conditional edge preserving its label, id and opposite path", () => {
    const dsl: WorkflowDSL = {
      ...plan,
      nodes: [...plan.nodes, { id: "if", type: "condition", expression: "true" }],
      edges: [
        { source: "start", target: "if" },
        { id: "e", source: "if", target: "a", condition_label: "yes" },
        { source: "if", target: "out", condition_label: "false" },
      ],
    };
    const inserted = addStep(dsl, { type: "human_review", id: "review", edgeIndex: 1 });
    expect(inserted.edges).toContainEqual({ ...dsl.edges[1], target: "review" });
    expect(inserted.edges).toContainEqual({ source: "review", target: "a", condition_label: "approved" });
    expect(inserted.edges).toContainEqual(dsl.edges[2]);
    expect(branchOf("yes")).toBe("true");
    expect(branchOf(null)).toBeUndefined();
    const both = connectSteps(dsl, "if", "a", "false");
    expect(both.edges).toHaveLength(4);
    expect(removeEdge(both, 1).edges).toContainEqual({ source: "if", target: "a", condition_label: "false" });
  });

  it("supports LangGraph loop_back edges to ancestors, shared state, LLM JSON schema fields, and multi-way conditions", () => {
    const dsl: WorkflowDSL = {
      name: "生成校验修复闭环",
      inputs: { topic: { type: "string" } },
      state_schema: {
        draft: { type: "string", reducer: "replace", description: "当前草稿" },
        errors: { type: "list", reducer: "append", description: "校验错误" },
      },
      nodes: [
        { id: "start", type: "input" },
        {
          id: "gen",
          type: "llm",
          title: "生成",
          instruction: "生成草稿",
          response_format: "json_schema",
          output_schema: {
            content: { type: "string", description: "正文" },
            score: { type: "number", description: "评分" },
          },
        },
        { id: "check", type: "code", title: "校验", code: "def main(inputs, nodes, state):\n    return {'passed': True}" },
        {
          id: "gate",
          type: "condition",
          title: "路由",
          cases: [
            { id: "pass", label: "通过", expression: "nodes.check.output.passed == True" },
            { id: "fix", label: "自动修复", expression: "loop.iteration < 3" },
          ],
        },
        { id: "repair", type: "llm", title: "修复", instruction: "修复草稿" },
        { id: "out", type: "output" },
      ],
      edges: [
        { source: "start", target: "gen" },
        { source: "gen", target: "check" },
        { source: "check", target: "gate" },
        { source: "gate", target: "out", condition_label: "pass" },
        { source: "gate", target: "repair", condition_label: "fix" },
      ],
    };

    // Multi-way condition branches include cases + else
    expect(conditionBranchesOf(dsl.nodes[3]).map((b) => b.id)).toEqual(["pass", "fix", "else"]);

    // loop_back allowed only to forward ancestors (not input, not non-ancestors)
    expect(canConnect(dsl, "repair", "check", undefined, "loop_back")).toBe(true);
    expect(canConnect(dsl, "repair", "gen", undefined, "loop_back")).toBe(true);
    expect(canConnect(dsl, "repair", "start", undefined, "loop_back")).toBe(false);
    expect(canConnect(dsl, "repair", "out", undefined, "loop_back")).toBe(false);
    // Normal edge cannot create a cycle
    expect(canConnect(dsl, "repair", "check", undefined, "normal")).toBe(false);

    const looped = connectSteps(dsl, "repair", "check", undefined, {
      edge_kind: "loop_back",
      max_iterations: 4,
      stagnation_key: "nodes.check.output.error_sig",
    });
    expect(looped.edges.at(-1)).toEqual({
      source: "repair",
      target: "check",
      edge_kind: "loop_back",
      max_iterations: 4,
      stagnation_key: "nodes.check.output.error_sig",
    });

    // variablesFor exposes state.*, loop.iteration, and LLM json_schema fields
    const repairVars = variablesFor(looped, "repair").map((v) => v.path);
    expect(repairVars).toEqual(
      expect.arrayContaining([
        "inputs.topic",
        "state.draft",
        "state.errors",
        "loop.iteration",
        "nodes.gen.output",
        "nodes.gen.content",
        "nodes.gen.score",
        "nodes.gate.branch",
      ]),
    );
  });

});
