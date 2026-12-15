import type { WorkflowDSL } from "@/lib/api";
import { buildWorkflowGraph, type WorkflowGraph } from "./workflowBindings";
import { branchOf, conditionBranchesOf, reachable } from "./workflowTopology";

export type WorkflowHoverFocus =
  | { kind: "var"; path: string; sourceNodeId?: string; consumerNodeId: string }
  | { kind: "output"; sourceNodeId: string; fieldName: string }
  | { kind: "branch"; sourceNodeId: string; branchId: string };

export interface WorkflowHighlightSet {
  nodeIds: Set<string>;
  edgeIndices: Set<number>;
  handleKeys: Set<string>;
}

/**
 * Compute exact nodes, handles, and edges related to a hovered variable or condition branch.
 * Keeps execution edges visually distinct from variable data-flow without adding extra wires.
 */
export function computeHoverHighlight(
  dsl: WorkflowDSL, focus: WorkflowHoverFocus | null, prepared?: WorkflowGraph,
): WorkflowHighlightSet | null {
  if (!focus) return null;
  const graph = prepared ?? buildWorkflowGraph(dsl);
  const highlight: WorkflowHighlightSet = { nodeIds: new Set(), edgeIndices: new Set(), handleKeys: new Set() };
  const { nodeIds, edgeIndices, handleKeys } = highlight;
  const source = focus.sourceNodeId;
  if (focus.kind === "var") nodeIds.add(focus.consumerNodeId);
  if (!source) return highlight;
  nodeIds.add(source);
  if (focus.kind === "branch") {
    handleKeys.add(`${source}:${focus.branchId}`);
    const node = graph.byId.get(source);
    const fallback = node ? conditionBranchesOf(node)[0]?.id ?? "true" : "true";
    for (const { edge, idx } of graph.outgoing.get(source) ?? []) {
      if ((branchOf(edge.condition_label) ?? fallback) !== focus.branchId) continue;
      edgeIndices.add(idx);
      nodeIds.add(edge.target);
    }
    return highlight;
  }

  // The intersection of one forward traversal and a multi-source reverse
  // traversal is the union of all paths, even across joins and fan-out.
  const targets: string[] = [];
  if (focus.kind === "var") targets.push(focus.consumerNodeId);
  else {
    const root = focus.fieldName.split(".", 1)[0];
    const candidates = focus.fieldName === root
      ? graph.byField.get(source)?.get(root)
      : graph.consumers.get(source)?.filter(c =>
          c.fieldName === focus.fieldName || c.fieldName.startsWith(focus.fieldName + "."));
    for (const consumer of candidates ?? []) {
      targets.push(consumer.targetNodeId);
      nodeIds.add(consumer.targetNodeId);
    }
  }
  if (!targets.length) return highlight;
  const forward = reachable(graph.outgoing, [source], "target");
  const backward = reachable(graph.incoming, targets, "source");
  dsl.edges.forEach((edge, index) => {
    if (edge.edge_kind !== "loop_back" && forward.has(edge.source) && backward.has(edge.target)) edgeIndices.add(index);
  });
  return highlight;
}
