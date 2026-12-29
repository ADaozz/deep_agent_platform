import { conditionBranchesOf } from "./workflowGraph";
import { WORKFLOW_NODE_TOKENS } from "./nodes/workflowNodeTokens";
import { type WorkflowDSL, type WorkflowNodeSpec } from "@/lib/api";

/**
 * Dynamic node height estimator synchronized with the 4-zone BaseWorkflowNode geometry.
 * Ensures ELK layered layouts produce balanced vertical spacing across 20–50 node graphs.
 */
export function estimateNodeHeight(dsl: WorkflowDSL, spec: WorkflowNodeSpec): number {
  const headerH = 44;
  if (spec.type === "condition") {
    const branches = conditionBranchesOf(spec);
    const branchH = branches.reduce((acc, port) => {
      if (port.isElse) return acc + 30;
      return acc + 46;
    }, 0);
    return headerH + branchH + 4;
  }
  if (spec.type === "human_review") {
    const hasRules =
      (spec.notify_channels?.length ?? 0) > 0 ||
      (spec.review_attachment_sources?.length ?? 0) > 0 ||
      (spec.review_fields?.length ?? 0) > 0 ||
      Boolean(spec.require_reason_on_reject) ||
      Boolean(spec.allow_skip);
    // Header (44) + Approver/Rules config (36–58) + 2 Port rows (64)
    return headerH + (hasRules ? 58 : 38) + 64;
  }
  if (spec.type === "input") {
    const count = Math.min(4, Object.keys(dsl.inputs ?? {}).length);
    return headerH + 34 + Math.max(1, count) * 26;
  }
  if (spec.type === "output") {
    const count = Math.min(4, Object.keys(spec.output_fields ?? {}).length);
    return count > 0 ? headerH + 38 + count * 26 + 12 : headerH + 54;
  }
  if (spec.type === "merge" || spec.type === "parallel") {
    return headerH + 36;
  }
  if (spec.type === "llm" || spec.type === "knowledge" || spec.type === "code" || spec.type === "http_request") {
    return headerH + 86;
  }
  if (spec.type === "file_parse" || spec.type === "subworkflow" || spec.type === "tool") {
    return headerH + 74;
  }
  return headerH + 64;
}

let cachedElkInstance: InstanceType<typeof import("elkjs/lib/elk.bundled.js").default> | null = null;

async function getElk() {
  if (!cachedElkInstance) {
    const { default: ELK } = await import("elkjs/lib/elk.bundled.js");
    cachedElkInstance = new ELK();
  }
  return cachedElkInstance;
}

export async function runElkLayout(
  dsl: WorkflowDSL,
  measured?: Map<string, { width: number; height: number }>,
): Promise<Map<string, { x: number; y: number }>> {
  const elk = await getElk();
  const forwardEdges = dsl.edges
    .map((e, i) => ({ e, i }))
    .filter(({ e }) => e.edge_kind !== "loop_back");
  const graph = await elk.layout({
    id: "workflow-root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "RIGHT",
      "elk.spacing.nodeNode": "40",
      "elk.spacing.edgeNode": "26",
      "elk.layered.spacing.nodeNodeBetweenLayers": "84",
      "elk.layered.considerModelOrder.strategy": "NODES_AND_EDGES",
    },
    children: dsl.nodes.map((n) => {
      const m = measured?.get(n.id);
      return {
        id: n.id,
        width: m?.width || WORKFLOW_NODE_TOKENS.widthPx,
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
