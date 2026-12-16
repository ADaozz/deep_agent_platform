import type { WorkflowDSL } from "@/lib/api";
import { buildWorkflowGraph, type WorkflowGraph } from "./workflowBindings";
import { branchOf, conditionBranchesOf, reachable } from "./workflowTopology";

export type WorkflowHoverFocus =
  | { kind: "node"; nodeId: string }
  | { kind: "var"; path: string; sourceNodeId?: string; consumerNodeId: string }
  | { kind: "output"; sourceNodeId: string; fieldName: string }
  | { kind: "branch"; sourceNodeId: string; branchId: string };

export interface WorkflowHighlightSet {
  nodeIds: Set<string>;
  edgeIndices: Set<number>;
  handleKeys: Set<string>;
}

function directNeighborHighlight(
  graph: WorkflowGraph,
  nodeId: string,
  extraHandles?: string[],
): WorkflowHighlightSet | null {
  if (!graph.byId.has(nodeId)) return null;
  const nodeIds = new Set<string>([nodeId]);
  const edgeIndices = new Set<number>();
  const handleKeys = new Set<string>(extraHandles ?? []);
  for (const { edge, idx } of graph.incoming.get(nodeId) ?? []) {
    edgeIndices.add(idx);
    nodeIds.add(edge.source);
  }
  for (const { edge, idx } of graph.outgoing.get(nodeId) ?? []) {
    edgeIndices.add(idx);
    nodeIds.add(edge.target);
  }
  // Never dim the entire canvas for an isolated single node with no connections.
  if (edgeIndices.size === 0 && nodeIds.size <= 1) return null;
  return { nodeIds, edgeIndices, handleKeys };
}

/**
 * Unified hover-highlight calculation across nodes, variable bindings, output fields, and condition branches.
 * Invariants:
 * 1. Hovering any node consistently focuses that node + its directly connected upstream/downstream neighbors & edges.
 * 2. Hovering a connected variable binding, output field, or condition branch focuses the exact connected path.
 * 3. Hovering a state variable, unreferenced output, or unconnected branch never isolates a single node while hiding
 *    its neighbors — it smoothly falls back to the node's unified neighbor focus (or null if disconnected).
 */
export function computeHoverHighlight(
  dsl: WorkflowDSL,
  focus: WorkflowHoverFocus | null,
  prepared?: WorkflowGraph,
): WorkflowHighlightSet | null {
  if (!focus) return null;
  const graph = prepared ?? buildWorkflowGraph(dsl);

  if (focus.kind === "node") {
    return directNeighborHighlight(graph, focus.nodeId);
  }

  if (focus.kind === "var") {
    const source = focus.sourceNodeId;
    if (!source || !graph.byId.has(source)) {
      return directNeighborHighlight(graph, focus.consumerNodeId);
    }
    const highlight: WorkflowHighlightSet = {
      nodeIds: new Set([source, focus.consumerNodeId]),
      edgeIndices: new Set(),
      handleKeys: new Set(),
    };
    const forward = reachable(graph.outgoing, [source], "target");
    const backward = reachable(graph.incoming, [focus.consumerNodeId], "source");
    dsl.edges.forEach((edge, index) => {
      if (edge.edge_kind !== "loop_back" && forward.has(edge.source) && backward.has(edge.target)) {
        highlight.edgeIndices.add(index);
        highlight.nodeIds.add(edge.source);
        highlight.nodeIds.add(edge.target);
      }
    });
    return highlight;
  }

  if (focus.kind === "branch") {
    const source = focus.sourceNodeId;
    const handleKey = `${source}:${focus.branchId}`;
    const highlight: WorkflowHighlightSet = {
      nodeIds: new Set([source]),
      edgeIndices: new Set(),
      handleKeys: new Set([handleKey]),
    };
    const node = graph.byId.get(source);
    const fallback = node ? conditionBranchesOf(node)[0]?.id ?? "true" : "true";
    for (const { edge, idx } of graph.outgoing.get(source) ?? []) {
      if ((branchOf(edge.condition_label) ?? fallback) !== focus.branchId) continue;
      highlight.edgeIndices.add(idx);
      highlight.nodeIds.add(edge.target);
    }
    if (highlight.edgeIndices.size === 0) {
      return directNeighborHighlight(graph, source, [handleKey]);
    }
    return highlight;
  }

  // focus.kind === "output"
  const source = focus.sourceNodeId;
  const root = focus.fieldName.split(".", 1)[0];
  const candidates =
    focus.fieldName === root
      ? graph.byField.get(source)?.get(root)
      : graph.consumers
          .get(source)
          ?.filter((c) => c.fieldName === focus.fieldName || c.fieldName.startsWith(focus.fieldName + "."));
  const targets = (candidates ?? []).map((c) => c.targetNodeId);
  if (!targets.length) {
    return directNeighborHighlight(graph, source);
  }
  const highlight: WorkflowHighlightSet = {
    nodeIds: new Set([source, ...targets]),
    edgeIndices: new Set(),
    handleKeys: new Set(),
  };
  const forward = reachable(graph.outgoing, [source], "target");
  const backward = reachable(graph.incoming, targets, "source");
  dsl.edges.forEach((edge, index) => {
    if (edge.edge_kind !== "loop_back" && forward.has(edge.source) && backward.has(edge.target)) {
      highlight.edgeIndices.add(index);
      highlight.nodeIds.add(edge.source);
      highlight.nodeIds.add(edge.target);
    }
  });
  return highlight;
}
