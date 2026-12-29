import type { WorkflowDSL, WorkflowEdgeKind, WorkflowEdgeSpec, WorkflowNodeSpec } from "@/lib/api";

export type Branch = string;
export const branchLabels: Record<string, string> = {
  true: "满足",
  false: "否则",
  else: "否则",
  approved: "通过",
  rejected: "驳回",
};

export function branchOf(label?: string | null): Branch | undefined {
  if (label == null) return undefined;
  const clean = label.trim();
  if (!clean) return undefined;
  const lower = clean.toLowerCase();
  if (["true", "yes", "1", "match"].includes(lower)) return "true";
  if (["false", "no", "0"].includes(lower)) return "false";
  if (lower === "else") return "else";
  if (["approved", "approve", "pass"].includes(lower)) return "approved";
  if (["rejected", "reject"].includes(lower)) return "rejected";
  return clean;
}

export interface ConditionBranchPort {
  id: string;
  label: string;
  isElse: boolean;
}

export const HUMAN_REVIEW_BRANCHES: ConditionBranchPort[] = [
  { id: "approved", label: "通过", isElse: false },
  { id: "rejected", label: "驳回", isElse: true },
];

export function conditionBranchesOf(node: WorkflowNodeSpec): ConditionBranchPort[] {
  if (node.cases && node.cases.length > 0) {
    return [
      ...node.cases.map((c, idx) => ({
        id: c.id,
        label: c.label?.trim() || (idx === 0 ? "IF" : `ELIF ${idx}`),
        isElse: false,
      })),
      { id: "else", label: "否则", isElse: true },
    ];
  }
  return [
    { id: "true", label: "满足", isElse: false },
    { id: "false", label: "否则", isElse: true },
  ];
}

export function nodeBranchPorts(node: WorkflowNodeSpec): ConditionBranchPort[] {
  if (node.type === "condition") return conditionBranchesOf(node);
  if (node.type === "human_review") return HUMAN_REVIEW_BRANCHES;
  return [];
}

export function branchLabelFor(node: WorkflowNodeSpec | undefined, rawLabel?: string | null): string | undefined {
  const b = branchOf(rawLabel);
  if (!b) return undefined;
  if (node?.type === "condition" && node.cases?.length) {
    const matched = node.cases.find((c) => c.id === b);
    if (matched) return matched.label?.trim() || matched.id;
    if (b === "else" || b === "false") return "否则";
  }
  return branchLabels[b] ?? b;
}


type IndexedEdge = { edge: WorkflowEdgeSpec; idx: number };
type Adjacent = Map<string, IndexedEdge[]>;

export function appendTo<K, V>(map: Map<K, V[]>, key: K, value: V) {
  const list = map.get(key);
  if (list) list.push(value);
  else map.set(key, [value]);
}

export function buildTopology(dsl: WorkflowDSL) {
  const byId = new Map(dsl.nodes.map(node => [node.id, node]));
  const incoming: Adjacent = new Map();
  const outgoing: Adjacent = new Map();
  const inputs = dsl.nodes.filter(node => node.type === "input");
  dsl.edges.forEach((edge, idx) => {
    const indexed = { edge, idx };
    appendTo(incoming, edge.target, indexed);
    appendTo(outgoing, edge.source, indexed);
  });
  return { byId, inputs, incoming, outgoing };
}

export type WorkflowTopology = ReturnType<typeof buildTopology>;

/** Structural queries always exclude explicit loop backs. Visit each edge at most once. */
export function reachable(adjacency: Adjacent, roots: Iterable<string>, direction: "source" | "target") {
  const found = new Set(roots);
  for (const id of found) {
    for (const { edge } of adjacency.get(id) ?? []) {
      if (edge.edge_kind !== "loop_back") found.add(edge[direction]);
    }
  }
  return found;
}

export function upstreamIds(dsl: WorkflowDSL, id: string, graph = buildTopology(dsl)) {
  const result = reachable(graph.incoming, [id], "source");
  result.delete(id);
  return result;
}

export function incomingNodes(graph: WorkflowTopology, id: string, includeLoops = false) {
  const sources: WorkflowNodeSpec[] = [];
  for (const { edge } of graph.incoming.get(id) ?? []) {
    if (!includeLoops && edge.edge_kind === "loop_back") continue;
    const source = graph.byId.get(edge.source);
    if (source) sources.push(source);
  }
  return sources;
}

export function canConnect(
  dsl: WorkflowDSL,
  source: string,
  target: string,
  branch?: Branch,
  edgeKind: WorkflowEdgeKind = "normal",
  graph = buildTopology(dsl),
) {
  const from = graph.byId.get(source);
  const to = graph.byId.get(target);
  if (!from || !to || source === target || to.type === "input") return false;
  const isAncestor = upstreamIds(dsl, source, graph).has(target);
  if (isAncestor !== (edgeKind === "loop_back")) return false;
  if (from.type === "condition") {
    if (!branch) return false;
  } else if (from.type === "human_review") {
    if (branch && branch !== "approved" && branch !== "rejected") return false;
  } else if (branch) {
    return false;
  }
  return !dsl.edges.some(
    (e) =>
      e.source === source &&
      e.target === target &&
      (e.edge_kind ?? "normal") === edgeKind &&
      (!branch || !e.condition_label || branchOf(e.condition_label) === branch),
  );
}

export interface NextStepTarget {
  edgeIndex: number;
  node: WorkflowNodeSpec;
  edgeKind: WorkflowEdgeKind;
  maxIterations?: number;
}

export interface NextStepBranchGroup {
  branchId?: string;
  branchLabel?: string;
  isElse?: boolean;
  targets: NextStepTarget[];
}

export function nodeNextSteps(dsl: WorkflowDSL, spec: WorkflowNodeSpec, graph = buildTopology(dsl)): NextStepBranchGroup[] {
  const ports = nodeBranchPorts(spec);
  const groups: NextStepBranchGroup[] = ports.length
    ? ports.map(({ id, label, isElse }) => ({ branchId: id, branchLabel: label, isElse, targets: [] }))
    : [{ targets: [] }];
  const byBranch = new Map(groups.map(group => [group.branchId, group]));
  for (const { edge, idx } of graph.outgoing.get(spec.id) ?? []) {
    const node = graph.byId.get(edge.target);
    if (!node) continue;
    const branch = ports.length ? branchOf(edge.condition_label) ?? ports[0].id : undefined;
    byBranch.get(branch)?.targets.push({
      node, edgeIndex: idx, edgeKind: edge.edge_kind ?? "normal", maxIterations: edge.max_iterations,
    });
  }
  return groups;
}
