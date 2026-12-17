import type { Edge, Node } from "@xyflow/react";
import ELK, { type ElkNode } from "elkjs/lib/elk.bundled.js";

import type { BranchItem, GraphMessage } from "@/lib/api";

export type GraphViewMode = "overview" | "detail";
export type GraphEdgeKind = "primary" | "stem" | "reference";

export interface BranchTreeEntry {
  branch: BranchItem;
  depth: number;
  parentBranchId: string | null;
  hasChildren: boolean;
  isLastSibling: boolean;
  /** Guides for ancestor columns (true = draw vertical continuation line). */
  ancestorContinuation: boolean[];
}

export interface GraphReferenceLink {
  sourceBranchId: string;
  sourceNodeId: string;
  targetNodeId: string;
  targetBranchId: string;
}

export interface ConversationDagAnalysis {
  messages: GraphMessage[];
  messageById: Map<string, GraphMessage>;
  branches: BranchItem[];
  branchById: Map<string, BranchItem>;
  currentBranchId: string;
  /** Authoritative terminal message node per branch, strictly derived from BranchItem.head_node_id (fallback fork_from_node_id only when null). */
  branchHeadNodeId: Map<string, string | null>;
  /** Reverse map: message node_id -> branches whose authoritative head is this node. */
  headBranchesByNodeId: Map<string, BranchItem[]>;
  primaryChildren: Map<string, string[]>;
  rootNodeIds: Set<string>;
  /** Message nodes on the current branch's lineage back to root. */
  activeNodeIds: Set<string>;
  /** Primary parent edge keys (`source->target`) on the current branch's lineage. */
  activePrimaryEdgeKeys: Set<string>;
  /** Message nodes where branches diverge (multiple children or fork_from_node_id target). */
  forkPoints: Map<string, BranchItem[]>;
  /** All branches whose lineage includes a given message node (in tree order). */
  passingBranchesByNodeId: Map<string, string[]>;
  /** Message count along each branch's own lineage (total) and owned directly by branch_id. */
  branchLineageCount: Map<string, number>;
  branchOwnCount: Map<string, number>;
  outgoingReferences: Map<string, GraphReferenceLink[]>;
  incomingReferences: Map<string, GraphReferenceLink[]>;
  referenceNodeIds: Set<string>;
}

export interface CollapsedSegmentInfo {
  id: string;
  anchorParentId: string | null;
  nextChildId: string | null;
  attachedBranchIds: string[];
  messageIds: string[];
  count: number;
  isActive: boolean;
  firstPreview: string;
  lastPreview: string;
  firstTime: string;
  lastTime: string;
  userCount: number;
  assistantCount: number;
  branchId: string;
}

export interface MessageGraphNodeData extends Record<string, unknown> {
  kind: "message";
  nodeId: string;
  branch: string;
  branchName: string;
  passingBranchIds: string[];
  role: GraphMessage["role"];
  roleLabel: string;
  preview: string;
  rawPreview: string;
  timeLabel: string;
  createdAt: string | null;
  isActivePath: boolean;
  isRoot: boolean;
  isForkPoint: boolean;
  forkedBranchIds: string[];
  isReferenceNode: boolean;
  referenceCount: number;
  incomingReferenceCount: number;
  headBranchIds: string[];
  isSearchMatch: boolean;
}

export interface SegmentGraphNodeData extends Record<string, unknown> {
  kind: "segment";
  segmentId: string;
  branch: string;
  count: number;
  messageIds: string[];
  isActivePath: boolean;
  firstPreview: string;
  lastPreview: string;
  firstTime: string;
  lastTime: string;
  userCount: number;
  assistantCount: number;
  isSearchMatch: boolean;
}

export interface EndpointGraphNodeData extends Record<string, unknown> {
  kind: "endpoint";
  branch: string;
  branchName: string;
  isDefault: boolean;
  isCurrent: boolean;
  archived: boolean;
  isWaiting: boolean;
  isRunning: boolean;
  headNodeId: string | null;
  forkFromNodeId: string | null;
  parentBranchId: string | null;
  totalMessages: number;
  ownMessages: number;
  latestPreview: string;
  latestTime: string;
  isSearchMatch: boolean;
}

export type ConversationGraphNodeData =
  | MessageGraphNodeData
  | SegmentGraphNodeData
  | EndpointGraphNodeData;

export interface LineageEdgeData extends Record<string, unknown> {
  path: string;
  edgeKind: GraphEdgeKind;
  isActive: boolean;
  sourceBranchName?: string;
}

export interface LayoutGraphOptions {
  mode?: GraphViewMode;
  expandedSegmentIds?: ReadonlySet<string>;
  searchQuery?: string;
  collapseThreshold?: number;
  waitingBranchIds?: ReadonlySet<string>;
  runningBranchIds?: ReadonlySet<string>;
  theme?: "light" | "dark";
}

export interface LayoutGraphResult {
  nodes: Node<ConversationGraphNodeData>[];
  edges: Edge<LineageEdgeData>[];
  dag: ConversationDagAnalysis;
  segments: Map<string, CollapsedSegmentInfo>;
  matchingNodeIds: string[];
  totalCollapsedSegments: number;
}

export const DEFAULT_DETAIL_COLLAPSE_THRESHOLD = 5;

const ENDPOINT_PREFIX = "branch:";

export function endpointNodeId(branchId: string): string {
  return `${ENDPOINT_PREFIX}${branchId}`;
}

export function isEndpointNodeId(id: string): boolean {
  return id.startsWith(ENDPOINT_PREFIX);
}

export function branchDisplayName(branch?: Pick<BranchItem, "is_default" | "name"> | null): string {
  if (!branch) return "主干";
  return branch.is_default ? "主干" : branch.name;
}

export function stripPreviewMarkdown(raw: string): string {
  if (!raw) return "";
  return raw
    .replace(/```[\s\S]*?```/g, " [代码] ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/(\*\*|__)(.*?)\1/g, "$2")
    .replace(/(^|\s)(\*|_)(?!\s)(.*?)(?<!\s)\2(?=\s|$|[，。！？.,;:!?])/g, "$1$3")
    .replace(/^\s{0,3}#{1,6}\s+/gm, "")
    .replace(/^\s*[-*+]\s+/gm, "")
    .replace(/\s+/g, " ")
    .trim();
}

export function formatGraphTime(iso?: string | null, now = new Date()): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  const sameDay =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate();
  if (sameDay) {
    return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }
  return `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function roleDisplayLabel(role: GraphMessage["role"]): string {
  if (role === "user") return "你";
  if (role === "assistant") return "Agent";
  return "跨分支引用";
}

/** Build deterministic trunk-first parent->child tree without dropping orphaned branches. */
export function buildBranchTree(branches: readonly BranchItem[]): BranchTreeEntry[] {
  const byId = new Map(branches.map((b) => [b.branch_id, b]));
  const childrenMap = new Map<string | null, BranchItem[]>();

  const pushChild = (parentId: string | null, branch: BranchItem) => {
    let list = childrenMap.get(parentId);
    if (!list) {
      list = [];
      childrenMap.set(parentId, list);
    }
    list.push(branch);
  };

  for (const branch of branches) {
    const validParent =
      branch.parent_branch_id && branch.parent_branch_id !== branch.branch_id && byId.has(branch.parent_branch_id)
        ? branch.parent_branch_id
        : null;
    pushChild(validParent, branch);
  }

  for (const list of childrenMap.values()) {
    list.sort((a, b) => {
      if (a.is_default !== b.is_default) return a.is_default ? -1 : 1;
      if (a.archived !== b.archived) return a.archived ? 1 : -1;
      return 0;
    });
  }

  const out: BranchTreeEntry[] = [];
  const visited = new Set<string>();

  function walk(parentId: string | null, depth: number, ancestorContinuation: boolean[]) {
    const siblings = childrenMap.get(parentId) ?? [];
    siblings.forEach((branch, index) => {
      if (visited.has(branch.branch_id)) return;
      visited.add(branch.branch_id);
      const isLastSibling = index === siblings.length - 1;
      const kids = childrenMap.get(branch.branch_id) ?? [];
      out.push({
        branch,
        depth,
        parentBranchId: parentId,
        hasChildren: kids.length > 0,
        isLastSibling,
        ancestorContinuation,
      });
      if (kids.length > 0) {
        walk(branch.branch_id, depth + 1, [...ancestorContinuation, !isLastSibling]);
      }
    });
  }

  walk(null, 0, []);

  // Guard against any parent cycle by appending remaining unvisited branches at root level.
  for (const branch of branches) {
    if (!visited.has(branch.branch_id)) {
      visited.add(branch.branch_id);
      out.push({
        branch,
        depth: 0,
        parentBranchId: null,
        hasChildren: false,
        isLastSibling: true,
        ancestorContinuation: [],
      });
    }
  }

  return out;
}

/**
 * Analyze the true immutable conversation DAG while preserving:
 * 1. Shared ancestry uniqueness (every node_id appears at most once).
 * 2. BranchItem.head_node_id as the authoritative terminal node of every branch.
 * 3. Distinct primary parent edges vs cross-branch reference edges.
 */
export function analyzeConversationDag(
  rawMessages: readonly GraphMessage[],
  branches: readonly BranchItem[],
  currentBranchId: string,
): ConversationDagAnalysis {
  const messageById = new Map<string, GraphMessage>();
  const messages: GraphMessage[] = [];
  for (const m of rawMessages) {
    if (messageById.has(m.node_id)) continue;
    messageById.set(m.node_id, m);
    messages.push(m);
  }

  const branchById = new Map(branches.map((b) => [b.branch_id, b]));
  const primaryChildren = new Map<string, string[]>();
  const rootNodeIds = new Set<string>();
  const branchOwnCount = new Map<string, number>();

  for (const b of branches) {
    branchOwnCount.set(b.branch_id, 0);
  }

  for (const m of messages) {
    branchOwnCount.set(m.branch_id, (branchOwnCount.get(m.branch_id) ?? 0) + 1);
    if (m.parent_node_id && messageById.has(m.parent_node_id)) {
      let kids = primaryChildren.get(m.parent_node_id);
      if (!kids) {
        kids = [];
        primaryChildren.set(m.parent_node_id, kids);
      }
      kids.push(m.node_id);
    } else {
      rootNodeIds.add(m.node_id);
    }
  }

  // Strictly honor BranchItem.head_node_id as authoritative; fall back to fork_from_node_id ONLY when null/empty.
  const branchHeadNodeId = new Map<string, string | null>();
  const headBranchesByNodeId = new Map<string, BranchItem[]>();

  for (const branch of branches) {
    const candidate =
      branch.head_node_id && messageById.has(branch.head_node_id)
        ? branch.head_node_id
        : !branch.head_node_id && branch.fork_from_node_id && messageById.has(branch.fork_from_node_id)
          ? branch.fork_from_node_id
          : null;
    branchHeadNodeId.set(branch.branch_id, candidate);
    if (candidate) {
      let list = headBranchesByNodeId.get(candidate);
      if (!list) {
        list = [];
        headBranchesByNodeId.set(candidate, list);
      }
      list.push(branch);
    }
  }

  // Walk each branch's authoritative lineage back to root.
  const passingBranchesByNodeId = new Map<string, string[]>();
  const branchLineageCount = new Map<string, number>();
  const treeOrderedBranches = buildBranchTree(branches).map((e) => e.branch);

  for (const branch of treeOrderedBranches) {
    let cursor = branchHeadNodeId.get(branch.branch_id) ?? null;
    const seen = new Set<string>();
    let count = 0;
    while (cursor && !seen.has(cursor)) {
      seen.add(cursor);
      count += 1;
      let list = passingBranchesByNodeId.get(cursor);
      if (!list) {
        list = [];
        passingBranchesByNodeId.set(cursor, list);
      }
      list.push(branch.branch_id);
      const msg = messageById.get(cursor);
      cursor = msg?.parent_node_id && messageById.has(msg.parent_node_id) ? msg.parent_node_id : null;
    }
    branchLineageCount.set(branch.branch_id, count);
  }

  // Active current branch lineage highlight.
  const activeNodeIds = new Set<string>();
  const activePrimaryEdgeKeys = new Set<string>();
  let activeCursor = branchHeadNodeId.get(currentBranchId) ?? null;
  while (activeCursor && !activeNodeIds.has(activeCursor)) {
    activeNodeIds.add(activeCursor);
    const msg = messageById.get(activeCursor);
    const parent = msg?.parent_node_id && messageById.has(msg.parent_node_id) ? msg.parent_node_id : null;
    if (parent) {
      activePrimaryEdgeKeys.add(`${parent}->${activeCursor}`);
    }
    activeCursor = parent;
  }

  // Fork points: nodes referenced by branch.fork_from_node_id OR having > 1 primary child.
  const forkPoints = new Map<string, BranchItem[]>();
  for (const branch of treeOrderedBranches) {
    if (branch.fork_from_node_id && messageById.has(branch.fork_from_node_id)) {
      let list = forkPoints.get(branch.fork_from_node_id);
      if (!list) {
        list = [];
        forkPoints.set(branch.fork_from_node_id, list);
      }
      list.push(branch);
    }
  }
  for (const [nodeId, kids] of primaryChildren) {
    if (kids.length > 1 && !forkPoints.has(nodeId)) {
      const derived: BranchItem[] = [];
      const seenBranches = new Set<string>();
      for (const kidId of kids) {
        const kidMsg = messageById.get(kidId);
        if (kidMsg && !seenBranches.has(kidMsg.branch_id)) {
          const br = branchById.get(kidMsg.branch_id);
          if (br) {
            seenBranches.add(br.branch_id);
            derived.push(br);
          }
        }
      }
      forkPoints.set(nodeId, derived);
    }
  }

  // Cross-branch reference links (strictly distinct from primary parent edges).
  const outgoingReferences = new Map<string, GraphReferenceLink[]>();
  const incomingReferences = new Map<string, GraphReferenceLink[]>();
  const referenceNodeIds = new Set<string>();

  for (const m of messages) {
    const entries = Object.entries(m.references ?? {});
    if (entries.length === 0) continue;
    const seenSources = new Set<string>();
    const outLinks: GraphReferenceLink[] = [];
    for (const [sourceBranchId, sourceNodeId] of entries) {
      if (!sourceNodeId || !messageById.has(sourceNodeId)) continue;
      if (seenSources.has(sourceNodeId)) continue;
      seenSources.add(sourceNodeId);
      const link: GraphReferenceLink = {
        sourceBranchId,
        sourceNodeId,
        targetNodeId: m.node_id,
        targetBranchId: m.branch_id,
      };
      outLinks.push(link);
      referenceNodeIds.add(sourceNodeId);
      referenceNodeIds.add(m.node_id);
      let inc = incomingReferences.get(sourceNodeId);
      if (!inc) {
        inc = [];
        incomingReferences.set(sourceNodeId, inc);
      }
      inc.push(link);
    }
    if (outLinks.length > 0) {
      outgoingReferences.set(m.node_id, outLinks);
    }
  }

  return {
    messages,
    messageById,
    branches: [...branches],
    branchById,
    currentBranchId,
    branchHeadNodeId,
    headBranchesByNodeId,
    primaryChildren,
    rootNodeIds,
    activeNodeIds,
    activePrimaryEdgeKeys,
    forkPoints,
    passingBranchesByNodeId,
    branchLineageCount,
    branchOwnCount,
    outgoingReferences,
    incomingReferences,
    referenceNodeIds,
  };
}

export function buildRoundedElkPath(points: ReadonlyArray<{ x: number; y: number }>, radius = 6): string {
  if (points.length === 0) return "";
  if (points.length <= 2) {
    return `M${points.map((p) => `${p.x},${p.y}`).join(" L")}`;
  }
  const cmds: string[] = [`M${points[0].x},${points[0].y}`];
  for (let i = 1; i < points.length - 1; i += 1) {
    const prev = points[i - 1];
    const curr = points[i];
    const next = points[i + 1];
    const d1x = curr.x - prev.x;
    const d1y = curr.y - prev.y;
    const d2x = next.x - curr.x;
    const d2y = next.y - curr.y;
    const len1 = Math.hypot(d1x, d1y);
    const len2 = Math.hypot(d2x, d2y);
    if (len1 < 1 || len2 < 1) {
      cmds.push(`L${curr.x},${curr.y}`);
      continue;
    }
    const r = Math.min(radius, len1 / 2, len2 / 2);
    const p1x = curr.x - (d1x / len1) * r;
    const p1y = curr.y - (d1y / len1) * r;
    const p2x = curr.x + (d2x / len2) * r;
    const p2y = curr.y + (d2y / len2) * r;
    cmds.push(`L${p1x},${p1y}`, `Q${curr.x},${curr.y} ${p2x},${p2y}`);
  }
  const last = points[points.length - 1];
  cmds.push(`L${last.x},${last.y}`);
  return cmds.join(" ");
}

function resolveNodeDimensions(data: ConversationGraphNodeData): { width: number; height: number } {
  if (data.kind === "segment") return { width: 196, height: 42 };
  if (data.kind === "endpoint") return { width: 238, height: 70 };
  if (data.isForkPoint || data.isReferenceNode) return { width: 244, height: 82 };
  return { width: 228, height: 66 };
}

/**
 * Project the immutable DAG into either:
 * - `overview` mode: structural evolution map (roots, fork points, references, branch endpoints, folded linear spans).
 * - `detail` mode: message-level graph with automatic segment folding for long interior linear runs.
 */
export async function layoutConversationGraph(
  messages: readonly GraphMessage[],
  branches: readonly BranchItem[],
  currentBranchId: string,
  options: LayoutGraphOptions = {},
): Promise<LayoutGraphResult> {
  const mode: GraphViewMode = options.mode ?? "detail";
  const expandedSegmentIds = options.expandedSegmentIds ?? new Set<string>();
  const collapseThreshold = options.collapseThreshold ?? DEFAULT_DETAIL_COLLAPSE_THRESHOLD;
  const waitingBranchIds = options.waitingBranchIds ?? new Set<string>();
  const runningBranchIds = options.runningBranchIds ?? new Set<string>();
  const isDark = (options.theme ?? "dark") === "dark";
  const query = (options.searchQuery ?? "").trim().toLowerCase();

  const dag = analyzeConversationDag(messages, branches, currentBranchId);

  // Match messages & branches against search query.
  const matchingMessageIds = new Set<string>();
  const matchingBranchIds = new Set<string>();
  if (query) {
    for (const m of dag.messages) {
      const clean = stripPreviewMarkdown(m.preview).toLowerCase();
      const role = roleDisplayLabel(m.role).toLowerCase();
      if (clean.includes(query) || m.preview.toLowerCase().includes(query) || role.includes(query)) {
        matchingMessageIds.add(m.node_id);
      }
    }
    for (const b of dag.branches) {
      if (branchDisplayName(b).toLowerCase().includes(query)) {
        matchingBranchIds.add(b.branch_id);
      }
    }
  }

  // Determine which message nodes MUST stay visible (cannot be folded).
  const fixedVisibleIds = new Set<string>();
  for (const id of dag.rootNodeIds) fixedVisibleIds.add(id);
  for (const id of dag.forkPoints.keys()) fixedVisibleIds.add(id);
  for (const id of dag.referenceNodeIds) fixedVisibleIds.add(id);
  for (const id of matchingMessageIds) fixedVisibleIds.add(id);

  for (const [headId] of dag.headBranchesByNodeId) {
    const hasContinuingChild = (dag.primaryChildren.get(headId)?.length ?? 0) > 0;
    // In detail mode every branch head is visible; in overview mode an interior head with children stays visible.
    if (mode === "detail" || hasContinuingChild) {
      fixedVisibleIds.add(headId);
    }
  }

  // Identify maximal contiguous chains of collapsible linear messages.
  const isCollapsible = (nodeId: string): boolean => {
    if (fixedVisibleIds.has(nodeId)) return false;
    const msg = dag.messageById.get(nodeId);
    if (!msg?.parent_node_id || !dag.messageById.has(msg.parent_node_id)) return false;
    const children = dag.primaryChildren.get(nodeId) ?? [];
    if (children.length > 1) return false;
    return true;
  };

  const foldedNodeToSegment = new Map<string, string>();
  const segments = new Map<string, CollapsedSegmentInfo>();
  const visitedInChain = new Set<string>();

  for (const m of dag.messages) {
    const id = m.node_id;
    if (visitedInChain.has(id) || !isCollapsible(id)) continue;
    // Only begin a chain where parent is NOT collapsible.
    if (m.parent_node_id && isCollapsible(m.parent_node_id)) continue;

    const chain: string[] = [];
    let cursor: string | null = id;
    while (cursor && !visitedInChain.has(cursor) && isCollapsible(cursor)) {
      visitedInChain.add(cursor);
      chain.push(cursor);
      const kids: string[] = dag.primaryChildren.get(cursor) ?? [];
      cursor = kids.length === 1 ? kids[0] : null;
    }

    let foldSlice: string[] = [];
    if (mode === "overview") {
      if (chain.length >= 1) foldSlice = chain;
    } else if (chain.length > collapseThreshold) {
      // Keep 1 leading + 2 trailing messages around landmarks in detail mode.
      foldSlice = chain.slice(1, chain.length - 2);
    }

    if (foldSlice.length === 0) continue;

    const firstId = foldSlice[0];
    const lastId = foldSlice[foldSlice.length - 1];
    const segmentId = `seg:${firstId}:${lastId}`;

    // Never collapse if explicitly expanded by user OR if a search match lies inside.
    if (expandedSegmentIds.has(segmentId) || foldSlice.some((nid) => matchingMessageIds.has(nid))) {
      continue;
    }

    const firstMsg = dag.messageById.get(firstId)!;
    const lastMsg = dag.messageById.get(lastId)!;
    const nextKids = dag.primaryChildren.get(lastId) ?? [];
    const nextChildId = nextKids.length === 1 ? nextKids[0] : null;
    const attachedBranchIds = (dag.headBranchesByNodeId.get(lastId) ?? []).map((b) => b.branch_id);

    let userCount = 0;
    let assistantCount = 0;
    for (const nid of foldSlice) {
      const role = dag.messageById.get(nid)?.role;
      if (role === "user") userCount += 1;
      else if (role === "assistant") assistantCount += 1;
    }

    const segInfo: CollapsedSegmentInfo = {
      id: segmentId,
      anchorParentId: firstMsg.parent_node_id,
      nextChildId,
      attachedBranchIds,
      messageIds: foldSlice,
      count: foldSlice.length,
      isActive: foldSlice.some((nid) => dag.activeNodeIds.has(nid)),
      firstPreview: stripPreviewMarkdown(firstMsg.preview),
      lastPreview: stripPreviewMarkdown(lastMsg.preview),
      firstTime: formatGraphTime(firstMsg.created_at),
      lastTime: formatGraphTime(lastMsg.created_at),
      userCount,
      assistantCount,
      branchId: lastMsg.branch_id,
    };

    segments.set(segmentId, segInfo);
    for (const nid of foldSlice) {
      foldedNodeToSegment.set(nid, segmentId);
    }
  }

  // Build projected visual nodes & edges.
  const itemDataById = new Map<string, ConversationGraphNodeData>();
  const edges: Edge<LineageEdgeData>[] = [];
  const edgeKeys = new Set<string>();

  const activeStroke = isDark ? "#a78bfa" : "#7c3aed";
  const inactiveStroke = isDark ? "#52525b" : "#94a3b8";
  const referenceStroke = isDark ? "#818cf8" : "#6366f1";

  const pushEdge = (
    source: string,
    target: string,
    edgeKind: GraphEdgeKind,
    isActive: boolean,
    sourceBranchName?: string,
  ) => {
    if (source === target) return;
    const key = `${source}->${target}:${edgeKind}`;
    if (edgeKeys.has(key)) return;
    edgeKeys.add(key);

    const style =
      edgeKind === "reference"
        ? { stroke: referenceStroke, strokeDasharray: "5 4", strokeWidth: 1.75 }
        : isActive
          ? { stroke: activeStroke, strokeWidth: 2.25 }
          : { stroke: inactiveStroke, strokeWidth: 1.5, opacity: 0.55 };

    edges.push({
      id: `${source}/${target}${edgeKind === "reference" ? "/ref" : edgeKind === "stem" ? "/stem" : ""}`,
      source,
      target,
      type: "lineage",
      style,
      data: {
        path: "",
        edgeKind,
        isActive,
        sourceBranchName,
      },
    });
  };

  // 1. Visible message nodes.
  for (const m of dag.messages) {
    if (foldedNodeToSegment.has(m.node_id)) continue;
    const owningBranch = dag.branchById.get(m.branch_id);
    const outRefs = dag.outgoingReferences.get(m.node_id) ?? [];
    const inRefs = dag.incomingReferences.get(m.node_id) ?? [];
    const forkedBranches = dag.forkPoints.get(m.node_id) ?? [];
    const headBranches = dag.headBranchesByNodeId.get(m.node_id) ?? [];

    itemDataById.set(m.node_id, {
      kind: "message",
      nodeId: m.node_id,
      branch: m.branch_id,
      branchName: branchDisplayName(owningBranch),
      passingBranchIds: dag.passingBranchesByNodeId.get(m.node_id) ?? [m.branch_id],
      role: m.role,
      roleLabel: roleDisplayLabel(m.role),
      preview: stripPreviewMarkdown(m.preview) || (m.role === "system" ? "跨分支引用节点" : "空消息"),
      rawPreview: m.preview,
      timeLabel: formatGraphTime(m.created_at),
      createdAt: m.created_at ?? null,
      isActivePath: dag.activeNodeIds.has(m.node_id),
      isRoot: dag.rootNodeIds.has(m.node_id),
      isForkPoint: dag.forkPoints.has(m.node_id),
      forkedBranchIds: forkedBranches.map((b) => b.branch_id),
      isReferenceNode: outRefs.length > 0 || m.role === "system",
      referenceCount: outRefs.length,
      incomingReferenceCount: inRefs.length,
      headBranchIds: headBranches.map((b) => b.branch_id),
      isSearchMatch: matchingMessageIds.has(m.node_id),
    });

    // Primary parent edge (remap parent to segment if parent was folded).
    if (m.parent_node_id && dag.messageById.has(m.parent_node_id)) {
      const effectiveParent = foldedNodeToSegment.get(m.parent_node_id) ?? m.parent_node_id;
      const isActive =
        dag.activePrimaryEdgeKeys.has(`${m.parent_node_id}->${m.node_id}`) ||
        (dag.activeNodeIds.has(m.node_id) && dag.activeNodeIds.has(m.parent_node_id));
      pushEdge(effectiveParent, m.node_id, "primary", isActive);
    }

    // Cross-branch reference edges (both ends are hard landmarks, never folded).
    for (const ref of outRefs) {
      const srcBranch = dag.branchById.get(ref.sourceBranchId);
      pushEdge(ref.sourceNodeId, m.node_id, "reference", false, branchDisplayName(srcBranch));
    }
  }

  // 2. Collapsed segment pill nodes.
  for (const seg of segments.values()) {
    itemDataById.set(seg.id, {
      kind: "segment",
      segmentId: seg.id,
      branch: seg.branchId,
      count: seg.count,
      messageIds: seg.messageIds,
      isActivePath: seg.isActive,
      firstPreview: seg.firstPreview,
      lastPreview: seg.lastPreview,
      firstTime: seg.firstTime,
      lastTime: seg.lastTime,
      userCount: seg.userCount,
      assistantCount: seg.assistantCount,
      isSearchMatch: false,
    });
    if (seg.anchorParentId && dag.messageById.has(seg.anchorParentId)) {
      const effectiveParent = foldedNodeToSegment.get(seg.anchorParentId) ?? seg.anchorParentId;
      pushEdge(effectiveParent, seg.id, "primary", seg.isActive);
    }
  }

  // 3. Authoritative branch endpoint nodes anchored to BranchItem.head_node_id.
  const orderedBranches = buildBranchTree(dag.branches).map((e) => e.branch);
  for (const branch of orderedBranches) {
    const epId = endpointNodeId(branch.branch_id);
    const headId = dag.branchHeadNodeId.get(branch.branch_id) ?? null;
    const headMsg = headId ? dag.messageById.get(headId) : undefined;
    const isCurrent = branch.branch_id === currentBranchId;

    itemDataById.set(epId, {
      kind: "endpoint",
      branch: branch.branch_id,
      branchName: branchDisplayName(branch),
      isDefault: branch.is_default,
      isCurrent,
      archived: branch.archived,
      isWaiting: waitingBranchIds.has(branch.branch_id),
      isRunning: runningBranchIds.has(branch.branch_id),
      headNodeId: headId,
      forkFromNodeId: branch.fork_from_node_id,
      parentBranchId: branch.parent_branch_id,
      totalMessages: dag.branchLineageCount.get(branch.branch_id) ?? 0,
      ownMessages: dag.branchOwnCount.get(branch.branch_id) ?? 0,
      latestPreview: headMsg ? stripPreviewMarkdown(headMsg.preview) : "暂无消息",
      latestTime: formatGraphTime(headMsg?.created_at),
      isSearchMatch: matchingBranchIds.has(branch.branch_id),
    });

    if (headId) {
      const effectiveHead = foldedNodeToSegment.get(headId) ?? headId;
      pushEdge(effectiveHead, epId, "stem", isCurrent);
    }
  }

  const orderedEntries = Array.from(itemDataById.entries());
  if (orderedEntries.length === 0) {
    return {
      nodes: [],
      edges: [],
      dag,
      segments,
      matchingNodeIds: [],
      totalCollapsedSegments: 0,
    };
  }

  const elkChildren = orderedEntries.map(([id, data]) => {
    const { width, height } = resolveNodeDimensions(data);
    return { id, width, height };
  });

  const validEdges = edges.filter((e) => itemDataById.has(e.source) && itemDataById.has(e.target));

  const graph: ElkNode = await new ELK().layout({
    id: "root",
    layoutOptions: {
      "elk.algorithm": "layered",
      "elk.direction": "DOWN",
      "elk.edgeRouting": "ORTHOGONAL",
      "elk.layered.spacing.nodeNodeBetweenLayers": mode === "overview" ? "52" : "44",
      "elk.spacing.nodeNode": mode === "overview" ? "44" : "34",
      "elk.layered.nodePlacement.strategy": "NETWORK_SIMPLEX",
    },
    children: elkChildren,
    edges: validEdges.map((edge) => ({ id: edge.id, sources: [edge.source], targets: [edge.target] })),
  });

  const routes = new Map(graph.edges?.map((edge) => [edge.id, edge.sections?.[0]]));
  for (const edge of validEdges) {
    const route = routes.get(edge.id);
    if (!route) continue;
    const points = [route.startPoint, ...(route.bendPoints ?? []), route.endPoint];
    edge.data = {
      ...edge.data!,
      path: buildRoundedElkPath(points, 6),
    };
  }

  const positions = new Map(graph.children?.map((node) => [node.id, { x: node.x ?? 0, y: node.y ?? 0 }]));
  const matchingNodeIds: string[] = [];

  const nodes: Node<ConversationGraphNodeData>[] = orderedEntries.map(([id, data]) => {
    const { width, height } = resolveNodeDimensions(data);
    if (data.isSearchMatch) matchingNodeIds.push(id);
    const ariaLabel =
      data.kind === "endpoint"
        ? `${data.isCurrent ? "当前分支" : data.archived ? "已归档分支" : "分支"} ${data.branchName}`
        : data.kind === "segment"
          ? `已折叠 ${data.count} 条消息`
          : `${data.roleLabel} ${data.preview}`;
    return {
      id,
      type: data.kind,
      position: positions.get(id) ?? { x: 0, y: 0 },
      width,
      height,
      ariaLabel,
      data,
    };
  });

  return {
    nodes,
    edges: validEdges,
    dag,
    segments,
    matchingNodeIds,
    totalCollapsedSegments: segments.size,
  };
}
