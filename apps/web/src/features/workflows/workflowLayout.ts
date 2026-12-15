import { conditionBranchesOf } from "./workflowGraph";
import { type WorkflowDSL, type WorkflowNodeSpec } from "@/lib/api";

function estimateNodeHeight(dsl: WorkflowDSL, spec: WorkflowNodeSpec): number {
  if (spec.type === "condition") {
    return 56 + conditionBranchesOf(spec).length * 46;
  }
  if (spec.type === "input") {
    const count = Math.min(4, Object.keys(dsl.inputs ?? {}).length);
    return 62 + Math.max(1, count) * 28;
  }
  if (spec.type === "llm" || spec.type === "knowledge" || spec.type === "output" || spec.type === "code") {
    return 144;
  }
  return 116;
}

export async function runElkLayout(
  dsl: WorkflowDSL,
  measured?: Map<string, { width: number; height: number }>,
): Promise<Map<string, { x: number; y: number }>> {
  const { default: ELK } = await import("elkjs/lib/elk.bundled.js");
  const elk = new ELK();
  const forwardEdges = dsl.edges
    .map((e, i) => ({ e, i }))
    .filter(({ e }) => e.edge_kind !== "loop_back");
  const graph = await elk.layout({
    id: "workflow-root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "RIGHT",
      "elk.spacing.nodeNode": "44",
      "elk.layered.spacing.nodeNodeBetweenLayers": "76",
    },
    children: dsl.nodes.map((n) => {
      const m = measured?.get(n.id);
      return {
        id: n.id,
        width: m?.width || 264,
        height: m?.height || estimateNodeHeight(dsl, n),
      };
    }),
    edges: forwardEdges.map(({ e, i }) => ({ id: `e_${i}`, sources: [e.source], targets: [e.target] })),
  });
  const map = new Map<string, { x: number; y: number }>();
  for (const child of graph.children ?? []) {
    map.set(child.id, { x: Math.round(child.x ?? 0), y: Math.round(child.y ?? 0) });
  }
  return map;
}
