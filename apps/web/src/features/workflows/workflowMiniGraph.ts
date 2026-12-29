import type {
  WorkflowDSL,
  WorkflowEdgeSpec,
  WorkflowNodeRunItem,
  WorkflowNodeSpec,
  WorkflowRunStatus,
} from "@/lib/api";
import { branchLabelFor, branchOf } from "./workflowTopology";
import { deriveEdgeFlowState, type WorkflowEdgeFlowState } from "./workflowRunStatus";

/**
 * Pure, synchronous layered DAG topology engine for compact previews (WorkflowCard & WorkflowsHomeView)
 * and Execution Trace wave grouping.
 *
 * Strictly preserves parallel fan-out/fan-in lanes, conditional branch routes, joins,
 * and loop-back return arcs — NEVER flattens branching graphs into linear lists.
 */

export interface WorkflowTopologySummary {
  nodeCount: number;
  edgeCount: number;
  layerCount: number;
  maxParallelWidth: number;
  hasParallel: boolean;
  parallelBranchCount: number;
  conditionCount: number;
  loopCount: number;
  humanReviewCount: number;
  subworkflowCount: number;
  joinCount: number;
}

export interface MiniGraphNode {
  id: string;
  spec: WorkflowNodeSpec;
  title: string;
  layer: number;
  lane: number;
  /** Normalized position in pixels for compact SVG rendering */
  x: number;
  y: number;
  status?: WorkflowRunStatus;
  attempt: number;
  durationMs?: number | null;
}

export interface MiniGraphEdge {
  index: number;
  edge: WorkflowEdgeSpec;
  source: string;
  target: string;
  isLoopBack: boolean;
  branchLabel?: string;
  flowState: WorkflowEdgeFlowState;
  loopLane: number;
}

export interface MiniGraphLayout {
  nodes: MiniGraphNode[];
  edges: MiniGraphEdge[];
  layers: MiniGraphNode[][];
  summary: WorkflowTopologySummary;
  width: number;
  height: number;
  nodeWidth: number;
  nodeHeight: number;
}

function isConditionBranchMatched(
  srcSpec: WorkflowNodeSpec | undefined,
  srcRun: WorkflowNodeRunItem | undefined,
  edge: WorkflowEdgeSpec,
): boolean | undefined {
  if (!srcSpec || srcSpec.type !== "condition" || !srcRun || srcRun.status !== "COMPLETED") {
    return undefined;
  }
  const edgeBranch = branchOf(edge.condition_label);
  if (!edgeBranch) return undefined;
  const rawMatched =
    (typeof srcRun.output_data?.branch === "string" && srcRun.output_data.branch) ||
    (typeof srcRun.output_data?.matched_case === "string" && srcRun.output_data.matched_case) ||
    (typeof srcRun.output_data?.matched === "boolean"
      ? srcRun.output_data.matched
        ? "true"
        : "false"
      : undefined);
  const matchedBranch = branchOf(rawMatched);
  if (!matchedBranch) return undefined;
  return matchedBranch === edgeBranch;
}

export function analyzeWorkflowTopology(dsl: WorkflowDSL | null | undefined): WorkflowTopologySummary {
  const nodes = dsl?.nodes ?? [];
  const edges = dsl?.edges ?? [];
  if (nodes.length === 0) {
    return {
      nodeCount: 0,
      edgeCount: 0,
      layerCount: 0,
      maxParallelWidth: 0,
      hasParallel: false,
      parallelBranchCount: 0,
      conditionCount: 0,
      loopCount: 0,
      humanReviewCount: 0,
      subworkflowCount: 0,
      joinCount: 0,
    };
  }

  const byId = new Map(nodes.map((n) => [n.id, n]));
  const forwardOut = new Map<string, WorkflowEdgeSpec[]>();
  const forwardIn = new Map<string, WorkflowEdgeSpec[]>();
  let loopCount = 0;

  for (const edge of edges) {
    if (!byId.has(edge.source) || !byId.has(edge.target)) continue;
    if (edge.edge_kind === "loop_back") {
      loopCount += 1;
      continue;
    }
    const outList = forwardOut.get(edge.source) ?? [];
    outList.push(edge);
    forwardOut.set(edge.source, outList);

    const inList = forwardIn.get(edge.target) ?? [];
    inList.push(edge);
    forwardIn.set(edge.target, inList);
  }

  // Compute topological layers (longest-path from roots) excluding loop_back edges
  const indeg = new Map<string, number>();
  for (const n of nodes) {
    indeg.set(n.id, (forwardIn.get(n.id) ?? []).length);
  }
  const layerOf = new Map<string, number>();
  const queue: string[] = [];
  for (const n of nodes) {
    if ((indeg.get(n.id) ?? 0) === 0) {
      queue.push(n.id);
      layerOf.set(n.id, 0);
    }
  }
  const visited = new Set<string>();
  while (queue.length > 0) {
    const cur = queue.shift()!;
    visited.add(cur);
    const curLayer = layerOf.get(cur) ?? 0;
    for (const edge of forwardOut.get(cur) ?? []) {
      const nextLayer = Math.max(layerOf.get(edge.target) ?? 0, curLayer + 1);
      layerOf.set(edge.target, nextLayer);
      const rem = (indeg.get(edge.target) ?? 1) - 1;
      indeg.set(edge.target, rem);
      if (rem === 0) queue.push(edge.target);
    }
  }
  // Safety fallback for malformed cyclic normal edges
  const maxVisitedLayer = Math.max(0, ...Array.from(layerOf.values()));
  for (const n of nodes) {
    if (!visited.has(n.id)) {
      layerOf.set(n.id, maxVisitedLayer + 1);
    }
  }

  const layerWidths = new Map<number, number>();
  for (const n of nodes) {
    const l = layerOf.get(n.id) ?? 0;
    layerWidths.set(l, (layerWidths.get(l) ?? 0) + 1);
  }

  let parallelBranchCount = 0;
  for (const [srcId, outList] of forwardOut.entries()) {
    const src = byId.get(srcId);
    if (src && src.type !== "condition" && outList.length > 1) {
      parallelBranchCount = Math.max(parallelBranchCount, outList.length);
    }
  }

  const joinCount = Array.from(forwardIn.values()).filter((list) => list.length > 1).length;
  const conditionCount = nodes.filter((n) => n.type === "condition").length;
  const humanReviewCount = nodes.filter((n) => n.type === "human_review").length;
  const subworkflowCount = nodes.filter((n) => n.type === "subworkflow").length;
  const maxParallelWidth = Math.max(0, ...Array.from(layerWidths.values()));

  return {
    nodeCount: nodes.length,
    edgeCount: edges.length,
    layerCount: layerWidths.size,
    maxParallelWidth,
    hasParallel:
      parallelBranchCount > 1 ||
      nodes.some((n) => n.type === "parallel") ||
      (maxParallelWidth > 1 && conditionCount === 0),
    parallelBranchCount,
    conditionCount,
    loopCount,
    humanReviewCount,
    subworkflowCount,
    joinCount,
  };
}

export interface MiniGraphGeometryOptions {
  nodeWidth?: number;
  nodeHeight?: number;
  colGap?: number;
  rowGap?: number;
  padX?: number;
  padY?: number;
}

export function computeMiniTopology(
  dsl: WorkflowDSL | null | undefined,
  nodeRunMap?: ReadonlyMap<string, WorkflowNodeRunItem>,
  options?: MiniGraphGeometryOptions,
): MiniGraphLayout {
  const nodeWidth = options?.nodeWidth ?? 112;
  const nodeHeight = options?.nodeHeight ?? 30;
  const colGap = options?.colGap ?? 36;
  const rowGap = options?.rowGap ?? 14;
  const padX = options?.padX ?? 12;
  const padY = options?.padY ?? 12;

  const summary = analyzeWorkflowTopology(dsl);
  const nodes = dsl?.nodes ?? [];
  const edges = dsl?.edges ?? [];
  if (nodes.length === 0) {
    return {
      nodes: [],
      edges: [],
      layers: [],
      summary,
      width: 0,
      height: 0,
      nodeWidth,
      nodeHeight,
    };
  }

  const byId = new Map(nodes.map((n) => [n.id, n]));
  const originalOrder = new Map(nodes.map((n, i) => [n.id, i]));
  const forwardOut = new Map<string, WorkflowEdgeSpec[]>();
  const forwardIn = new Map<string, WorkflowEdgeSpec[]>();
  const loopEdges: Array<{ edge: WorkflowEdgeSpec; index: number }> = [];

  edges.forEach((edge, index) => {
    if (!byId.has(edge.source) || !byId.has(edge.target)) return;
    if (edge.edge_kind === "loop_back") {
      loopEdges.push({ edge, index });
      return;
    }
    const outList = forwardOut.get(edge.source) ?? [];
    outList.push(edge);
    forwardOut.set(edge.source, outList);

    const inList = forwardIn.get(edge.target) ?? [];
    inList.push(edge);
    forwardIn.set(edge.target, inList);
  });

  // Topological longest-path layering (ignoring loop_back)
  const indeg = new Map<string, number>();
  for (const n of nodes) indeg.set(n.id, (forwardIn.get(n.id) ?? []).length);
  const layerOf = new Map<string, number>();
  const queue: string[] = [];
  for (const n of nodes) {
    if ((indeg.get(n.id) ?? 0) === 0) {
      queue.push(n.id);
      layerOf.set(n.id, 0);
    }
  }
  const visited = new Set<string>();
  while (queue.length > 0) {
    const cur = queue.shift()!;
    visited.add(cur);
    const curLayer = layerOf.get(cur) ?? 0;
    for (const edge of forwardOut.get(cur) ?? []) {
      layerOf.set(edge.target, Math.max(layerOf.get(edge.target) ?? 0, curLayer + 1));
      const rem = (indeg.get(edge.target) ?? 1) - 1;
      indeg.set(edge.target, rem);
      if (rem === 0) queue.push(edge.target);
    }
  }
  const fallbackLayer = Math.max(0, ...Array.from(layerOf.values())) + 1;
  for (const n of nodes) {
    if (!visited.has(n.id)) layerOf.set(n.id, fallbackLayer);
  }

  // Group nodes into layers and minimize crossings via parent barycenter ordering
  const maxLayer = Math.max(0, ...Array.from(layerOf.values()));
  const rawLayers: WorkflowNodeSpec[][] = Array.from({ length: maxLayer + 1 }, () => []);
  for (const n of nodes) {
    rawLayers[layerOf.get(n.id) ?? 0].push(n);
  }

  const laneIndex = new Map<string, number>();
  rawLayers.forEach((layerNodes, lIdx) => {
    if (lIdx === 0) {
      layerNodes.sort((a, b) => {
        if (a.type === "input" && b.type !== "input") return -1;
        if (b.type === "input" && a.type !== "input") return 1;
        return (originalOrder.get(a.id) ?? 0) - (originalOrder.get(b.id) ?? 0);
      });
    } else {
      layerNodes.sort((a, b) => {
        const bary = (id: string) => {
          const parents = forwardIn.get(id) ?? [];
          if (parents.length === 0) return originalOrder.get(id) ?? 0;
          const sum = parents.reduce((acc, e) => acc + (laneIndex.get(e.source) ?? 0), 0);
          return sum / parents.length;
        };
        const diff = bary(a.id) - bary(b.id);
        if (Math.abs(diff) > 0.001) return diff;
        return (originalOrder.get(a.id) ?? 0) - (originalOrder.get(b.id) ?? 0);
      });
    }
    layerNodes.forEach((n, idx) => laneIndex.set(n.id, idx));
  });

  const maxRows = Math.max(1, ...rawLayers.map((l) => l.length));
  const contentHeight = maxRows * nodeHeight + (maxRows - 1) * rowGap;
  const loopExtraHeight = loopEdges.length > 0 ? 18 + Math.min(3, loopEdges.length) * 10 : 0;

  const laidOutNodes: MiniGraphNode[] = [];
  const laidOutLayers: MiniGraphNode[][] = [];

  rawLayers.forEach((layerNodes, layerIdx) => {
    const layerHeight = layerNodes.length * nodeHeight + Math.max(0, layerNodes.length - 1) * rowGap;
    const offsetY = padY + (contentHeight - layerHeight) / 2;
    const x = padX + layerIdx * (nodeWidth + colGap);
    const items: MiniGraphNode[] = layerNodes.map((spec, lane) => {
      const nr = nodeRunMap?.get(spec.id);
      const item: MiniGraphNode = {
        id: spec.id,
        spec,
        title: spec.title?.trim() || spec.id,
        layer: layerIdx,
        lane,
        x,
        y: offsetY + lane * (nodeHeight + rowGap),
        status: nr?.status,
        attempt: nr?.attempt ?? 0,
        durationMs: nr?.metrics?.duration_ms ?? null,
      };
      laidOutNodes.push(item);
      return item;
    });
    laidOutLayers.push(items);
  });

  let loopLaneCursor = 0;
  const laidOutEdges: MiniGraphEdge[] = [];
  edges.forEach((edge, index) => {
    if (!byId.has(edge.source) || !byId.has(edge.target)) return;
    const isLoopBack = edge.edge_kind === "loop_back";
    const srcSpec = byId.get(edge.source);
    const srcRun = nodeRunMap?.get(edge.source);
    const tgtRun = nodeRunMap?.get(edge.target);
    const branchMatched = isConditionBranchMatched(srcSpec, srcRun, edge);
    const flowState = deriveEdgeFlowState(srcRun?.status, tgtRun?.status, isLoopBack, {
      branchMatched,
    });
    laidOutEdges.push({
      index,
      edge,
      source: edge.source,
      target: edge.target,
      isLoopBack,
      branchLabel: branchLabelFor(srcSpec, edge.condition_label),
      flowState,
      loopLane: isLoopBack ? loopLaneCursor++ : 0,
    });
  });

  const width = padX * 2 + rawLayers.length * nodeWidth + Math.max(0, rawLayers.length - 1) * colGap;
  const height = padY * 2 + contentHeight + loopExtraHeight;

  return {
    nodes: laidOutNodes,
    edges: laidOutEdges,
    layers: laidOutLayers,
    summary,
    width,
    height,
    nodeWidth,
    nodeHeight,
  };
}
