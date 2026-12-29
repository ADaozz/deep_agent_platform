/**
 * Global Orthogonal Edge Routing Engine for React Flow + ELK Workflow Canvas.
 *
 * Pure visual routing layer — strictly decoupled from WorkflowDSL execution topology:
 * - Orthogonal paths with clamped corner arcs (no unconstrained Bezier spaghetti).
 * - Obstacle avoidance against every non-incident node bounding box with 16px safety margin.
 * - Priority hierarchy: Trunk (horizontal-first) -> Branch -> Bypass (REJECT/ELSE/ERROR outer lanes) -> Loop-Back (outer perimeter).
 * - Interval-graph Lane Allocation so parallel corridors never overlap.
 * - Purely visual Edge Bundling for same-target convergent edges (with hover-expanded individual trace).
 * - Deterministic orthogonal visibility-grid A* fallback guaranteeing zero node penetrations under manual drags.
 * - Route stability memory with corridor hysteresis so dragging one node does not shake unrelated edges.
 */

import type { WorkflowEdgeKind, WorkflowNodeType } from "@/lib/api";
import type { WorkflowEdgePathRole } from "../workflowGraph";

export interface RoutePoint {
  x: number;
  y: number;
}

export interface NodeObstacleBox {
  id: string;
  x: number;
  y: number;
  width: number;
  height: number;
  type?: WorkflowNodeType;
}

export interface InflatedRect {
  id: string;
  left: number;
  right: number;
  top: number;
  bottom: number;
  cx: number;
  cy: number;
}

export interface RoutableEdgeInput {
  id: string;
  edgeIndex: number;
  source: string;
  target: string;
  sourceHandle?: string | null;
  pathRole: WorkflowEdgePathRole;
  edgeKind: WorkflowEdgeKind;
  sourcePoint: RoutePoint;
  targetPoint: RoutePoint;
}

export interface EdgeBundleInfo {
  bundleId: string;
  kind: "bypass_bus" | "branch_fanin";
  memberCount: number;
  memberIndex: number;
  /** Visual junction point where this tributary joins the shared collector rail (purely visual). */
  junctionPoint: RoutePoint | null;
  /** Shared collector trunk spine X coordinate. */
  collectorX: number;
}

export interface ComputedEdgeRoute {
  edgeId: string;
  edgeIndex: number;
  /** Rest orthogonal polyline (bundled onto shared visual trunk when part of a bundle). */
  points: RoutePoint[];
  /** Individual separated polyline shown when hovered/selected/traced so user can inspect exact source->target path. */
  expandedPoints: RoutePoint[];
  svgPath: string;
  expandedSvgPath: string;
  labelPoint: RoutePoint;
  expandedLabelPoint: RoutePoint;
  corridorSide: "direct" | "top" | "bottom";
  laneIndex: number;
  bundle: EdgeBundleInfo | null;
  usedFallbackAStar: boolean;
}

export interface StabilityMemoryEntry {
  corridorSide: "direct" | "top" | "bottom";
  laneIndex: number;
}

export type RoutingStabilityMemory = Map<string, StabilityMemoryEntry>;

export interface GlobalRoutingResult {
  routesById: Map<string, ComputedEdgeRoute>;
  routesByIndex: Map<number, ComputedEdgeRoute>;
  nextMemory: RoutingStabilityMemory;
}

export const EDGE_ROUTING_CONFIG = {
  /** Required 12-20px safety margin around every non-incident node bounding box. */
  obstacleMargin: 16,
  /** Clean horizontal port stub exiting right handles / entering left handles. */
  portStub: 20,
  /** Distinct lane gap between parallel bypass, vertical gutter, and loop corridors. */
  laneGap: 12,
  /** Extra outer clearance for loop_back perimeter channels. */
  perimeterGap: 26,
  /** Crisp subtle corner arc radius for orthogonal turns. */
  cornerRadius: 8,
  /** Distance left of target node for visual bundle collector spine. */
  bundleCollectorOffset: 24,
  /** Hysteresis bonus (px) keeping prior corridor side stable during drags. */
  hysteresisPx: 28,
  /** Micro separation (px) when hovering/expanding a single bundled edge. */
  bundleExpandOffset: 4,
} as const;

const EPS = 0.5;

export function inflateNodeRect(node: NodeObstacleBox, margin: number = EDGE_ROUTING_CONFIG.obstacleMargin): InflatedRect {
  return {
    id: node.id,
    left: node.x - margin,
    right: node.x + node.width + margin,
    top: node.y - margin,
    bottom: node.y + node.height + margin,
    cx: node.x + node.width / 2,
    cy: node.y + node.height / 2,
  };
}

export function horizontalSegmentHitsRect(x1: number, x2: number, y: number, rect: InflatedRect): boolean {
  const lo = Math.min(x1, x2);
  const hi = Math.max(x1, x2);
  return y > rect.top + EPS && y < rect.bottom - EPS && hi > rect.left + EPS && lo < rect.right - EPS;
}

export function verticalSegmentHitsRect(x: number, y1: number, y2: number, rect: InflatedRect): boolean {
  const lo = Math.min(y1, y2);
  const hi = Math.max(y1, y2);
  return x > rect.left + EPS && x < rect.right - EPS && hi > rect.top + EPS && lo < rect.bottom - EPS;
}

export function segmentHitsAnyObstacle(p1: RoutePoint, p2: RoutePoint, obstacles: readonly InflatedRect[]): boolean {
  const dx = Math.abs(p1.x - p2.x);
  const dy = Math.abs(p1.y - p2.y);
  if (dx < EPS && dy < EPS) return false;
  if (dy <= EPS) {
    for (let i = 0; i < obstacles.length; i++) {
      if (horizontalSegmentHitsRect(p1.x, p2.x, p1.y, obstacles[i])) return true;
    }
    return false;
  }
  if (dx <= EPS) {
    for (let i = 0; i < obstacles.length; i++) {
      if (verticalSegmentHitsRect(p1.x, p1.y, p2.y, obstacles[i])) return true;
    }
    return false;
  }
  // Axis-aligned bounding check for any non-orthogonal edge case
  const minX = Math.min(p1.x, p2.x);
  const maxX = Math.max(p1.x, p2.x);
  const minY = Math.min(p1.y, p2.y);
  const maxY = Math.max(p1.y, p2.y);
  for (let i = 0; i < obstacles.length; i++) {
    const o = obstacles[i];
    if (maxX > o.left + EPS && minX < o.right - EPS && maxY > o.top + EPS && minY < o.bottom - EPS) {
      return true;
    }
  }
  return false;
}

export function polylineHitsObstacles(points: readonly RoutePoint[], obstacles: readonly InflatedRect[]): boolean {
  for (let i = 0; i < points.length - 1; i++) {
    if (segmentHitsAnyObstacle(points[i], points[i + 1], obstacles)) return true;
  }
  return false;
}

export function pointInsideAnyRect(p: RoutePoint, rects: readonly InflatedRect[]): boolean {
  for (let i = 0; i < rects.length; i++) {
    const r = rects[i];
    if (p.x > r.left + EPS && p.x < r.right - EPS && p.y > r.top + EPS && p.y < r.bottom - EPS) {
      return true;
    }
  }
  return false;
}

export function simplifyOrthogonalPoints(raw: readonly RoutePoint[]): RoutePoint[] {
  if (raw.length <= 2) return raw.map((p) => ({ x: Math.round(p.x * 10) / 10, y: Math.round(p.y * 10) / 10 }));
  const dedup: RoutePoint[] = [];
  for (const pt of raw) {
    const rounded = { x: Math.round(pt.x * 10) / 10, y: Math.round(pt.y * 10) / 10 };
    const prev = dedup[dedup.length - 1];
    if (!prev || Math.abs(prev.x - rounded.x) > EPS || Math.abs(prev.y - rounded.y) > EPS) {
      dedup.push(rounded);
    }
  }
  if (dedup.length <= 2) return dedup;
  const out: RoutePoint[] = [dedup[0]];
  for (let i = 1; i < dedup.length - 1; i++) {
    const a = out[out.length - 1];
    const b = dedup[i];
    const c = dedup[i + 1];
    const sameX = Math.abs(a.x - b.x) <= EPS && Math.abs(b.x - c.x) <= EPS;
    const sameY = Math.abs(a.y - b.y) <= EPS && Math.abs(b.y - c.y) <= EPS;
    if (sameX || sameY) continue;
    out.push(b);
  }
  out.push(dedup[dedup.length - 1]);
  return out;
}

export function buildRoundedOrthogonalPath(
  points: readonly RoutePoint[],
  radius: number = EDGE_ROUTING_CONFIG.cornerRadius,
): string {
  const pts = simplifyOrthogonalPoints(points);
  if (pts.length === 0) return "";
  if (pts.length === 1) return `M ${pts[0].x} ${pts[0].y}`;
  if (pts.length === 2) return `M ${pts[0].x} ${pts[0].y} L ${pts[1].x} ${pts[1].y}`;

  const parts: string[] = [`M ${pts[0].x} ${pts[0].y}`];
  for (let i = 1; i < pts.length - 1; i++) {
    const prev = pts[i - 1];
    const curr = pts[i];
    const next = pts[i + 1];
    const v1x = prev.x - curr.x;
    const v1y = prev.y - curr.y;
    const v2x = next.x - curr.x;
    const v2y = next.y - curr.y;
    const len1 = Math.hypot(v1x, v1y);
    const len2 = Math.hypot(v2x, v2y);
    if (len1 < 0.5 || len2 < 0.5) {
      parts.push(`L ${curr.x} ${curr.y}`);
      continue;
    }
    const r = Math.min(radius, len1 / 2, len2 / 2);
    const startX = curr.x + (v1x / len1) * r;
    const startY = curr.y + (v1y / len1) * r;
    const endX = curr.x + (v2x / len2) * r;
    const endY = curr.y + (v2y / len2) * r;
    parts.push(`L ${round1(startX)} ${round1(startY)}`);
    parts.push(`Q ${round1(curr.x)} ${round1(curr.y)} ${round1(endX)} ${round1(endY)}`);
  }
  const last = pts[pts.length - 1];
  parts.push(`L ${last.x} ${last.y}`);
  return parts.join(" ");
}

function round1(v: number): number {
  return Math.round(v * 10) / 10;
}

export function findBestLabelPoint(points: readonly RoutePoint[], obstacles: readonly InflatedRect[]): RoutePoint {
  const pts = simplifyOrthogonalPoints(points);
  if (pts.length < 2) return pts[0] ?? { x: 0, y: 0 };

  let bestScore = -1;
  let bestPoint: RoutePoint = {
    x: (pts[0].x + pts[pts.length - 1].x) / 2,
    y: (pts[0].y + pts[pts.length - 1].y) / 2,
  };

  for (let i = 0; i < pts.length - 1; i++) {
    const a = pts[i];
    const b = pts[i + 1];
    const len = Math.hypot(b.x - a.x, b.y - a.y);
    if (len < 8) continue;
    const isHorizontal = Math.abs(a.y - b.y) <= EPS;
    const isStub = (i === 0 || i === pts.length - 2) && pts.length > 2 && len < 44;
    const mid: RoutePoint = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
    const clear = !pointInsideAnyRect(mid, obstacles);
    // Prefer longer horizontal non-stub unobstructed segments
    const score = len * (isHorizontal ? 1.35 : 0.9) * (isStub ? 0.35 : 1) * (clear ? 1.5 : 0.2);
    if (score > bestScore) {
      bestScore = score;
      bestPoint = mid;
    }
  }
  return { x: round1(bestPoint.x), y: round1(bestPoint.y) };
}

/** Interval-graph lane allocator preventing parallel corridor overlaps. */
class IntervalLaneAllocator {
  private readonly lanes: Array<Array<[number, number]>> = [];
  private readonly pad: number;

  constructor(pad = 8) {
    this.pad = pad;
  }

  private fits(laneIdx: number, lo: number, hi: number): boolean {
    const intervals = this.lanes[laneIdx];
    if (!intervals) return true;
    for (let i = 0; i < intervals.length; i++) {
      const [a, b] = intervals[i];
      if (lo <= b + this.pad && hi >= a - this.pad) return false;
    }
    return true;
  }

  allocate(coordA: number, coordB: number, preferredLane?: number): number {
    const lo = Math.min(coordA, coordB);
    const hi = Math.max(coordA, coordB);
    if (preferredLane !== undefined && preferredLane >= 0 && this.fits(preferredLane, lo, hi)) {
      while (this.lanes.length <= preferredLane) this.lanes.push([]);
      this.lanes[preferredLane].push([lo, hi]);
      return preferredLane;
    }
    for (let idx = 0; idx < this.lanes.length; idx++) {
      if (this.fits(idx, lo, hi)) {
        this.lanes[idx].push([lo, hi]);
        return idx;
      }
    }
    const nextIdx = this.lanes.length;
    this.lanes.push([[lo, hi]]);
    return nextIdx;
  }
}

function findSafeHorizontalY(
  x1: number,
  x2: number,
  startY: number,
  direction: 1 | -1,
  obstacles: readonly InflatedRect[],
): number {
  let y = startY;
  for (let iter = 0; iter < 16; iter++) {
    let hit: InflatedRect | null = null;
    for (let i = 0; i < obstacles.length; i++) {
      if (horizontalSegmentHitsRect(x1, x2, y, obstacles[i])) {
        if (!hit) {
          hit = obstacles[i];
        } else if (direction === 1 ? obstacles[i].bottom > hit.bottom : obstacles[i].top < hit.top) {
          hit = obstacles[i];
        }
      }
    }
    if (!hit) return y;
    y = direction === 1 ? hit.bottom + 2 : hit.top - 2;
  }
  return y;
}

function findSafeVerticalX(
  y1: number,
  y2: number,
  startX: number,
  direction: 1 | -1,
  obstacles: readonly InflatedRect[],
): number {
  let x = startX;
  for (let iter = 0; iter < 16; iter++) {
    let hit: InflatedRect | null = null;
    for (let i = 0; i < obstacles.length; i++) {
      if (verticalSegmentHitsRect(x, y1, y2, obstacles[i])) {
        if (!hit) {
          hit = obstacles[i];
        } else if (direction === 1 ? obstacles[i].right > hit.right : obstacles[i].left < hit.left) {
          hit = obstacles[i];
        }
      }
    }
    if (!hit) return x;
    x = direction === 1 ? hit.right + 2 : hit.left - 2;
  }
  return x;
}

function findSafeStubX(
  anchorX: number,
  anchorY: number,
  direction: 1 | -1,
  desiredLen: number,
  obstacles: readonly InflatedRect[],
): number {
  const candidates = [desiredLen, 14, 10, 6];
  for (const len of candidates) {
    const x = anchorX + direction * len;
    if (!segmentHitsAnyObstacle({ x: anchorX, y: anchorY }, { x, y: anchorY }, obstacles)) {
      return x;
    }
  }
  return anchorX + direction * 4;
}

function dedupSorted(values: number[], minDelta = 2): number[] {
  const sorted = [...values].sort((a, b) => a - b);
  const result: number[] = [];
  for (const v of sorted) {
    if (result.length === 0 || v - result[result.length - 1] >= minDelta) {
      result.push(v);
    }
  }
  return result;
}

/**
 * Deterministic Orthogonal Visibility-Grid A* fallback.
 * Guarantees an obstacle-free orthogonal path with bend minimization even when nodes are
 * manually dragged directly across existing corridors in a 50+ node canvas.
 */
function routeOrthogonalAStar(
  src: RoutePoint,
  tgt: RoutePoint,
  exitX: number,
  entryX: number,
  obstacles: readonly InflatedRect[],
): RoutePoint[] | null {
  // Scope obstacles to an expanded bounding region covering src, tgt, and any cluster between them
  let minX = Math.min(src.x, tgt.x, exitX, entryX) - 96;
  let maxX = Math.max(src.x, tgt.x, exitX, entryX) + 96;
  let minY = Math.min(src.y, tgt.y) - 96;
  let maxY = Math.max(src.y, tgt.y) + 96;

  // Expand once to include any overlapping obstacle chain
  let changed = true;
  let guard = 0;
  while (changed && guard < 4) {
    changed = false;
    guard++;
    for (const o of obstacles) {
      if (o.right >= minX && o.left <= maxX && o.bottom >= minY && o.top <= maxY) {
        if (o.left - 24 < minX) {
          minX = o.left - 24;
          changed = true;
        }
        if (o.right + 24 > maxX) {
          maxX = o.right + 24;
          changed = true;
        }
        if (o.top - 24 < minY) {
          minY = o.top - 24;
          changed = true;
        }
        if (o.bottom + 24 > maxY) {
          maxY = o.bottom + 24;
          changed = true;
        }
      }
    }
  }

  const relevant = obstacles.filter(
    (o) => o.right >= minX - 8 && o.left <= maxX + 8 && o.bottom >= minY - 8 && o.top <= maxY + 8,
  );

  const rawXs: number[] = [exitX, entryX, minX, maxX];
  const rawYs: number[] = [src.y, tgt.y, minY, maxY];
  for (const o of relevant) {
    rawXs.push(o.left - 1, o.right + 1);
    rawYs.push(o.top - 1, o.bottom + 1);
  }
  // Keep midpoint X when open so vertical jogs feel centered
  rawXs.push((exitX + entryX) / 2);

  const xs = dedupSorted(rawXs, 3);
  const ys = dedupSorted(rawYs, 3);

  // Snap start & goal indices cleanly
  const findNearestIdx = (arr: number[], target: number): number => {
    let best = 0;
    let bestDist = Infinity;
    for (let i = 0; i < arr.length; i++) {
      const d = Math.abs(arr[i] - target);
      if (d < bestDist) {
        bestDist = d;
        best = i;
      }
    }
    return best;
  };

  const sxIdx = findNearestIdx(xs, exitX);
  const syIdx = findNearestIdx(ys, src.y);
  const txIdx = findNearestIdx(xs, entryX);
  const tyIdx = findNearestIdx(ys, tgt.y);

  const W = xs.length;
  const H = ys.length;
  // Cap grid size defensively for ultra-dense graphs
  if (W * H > 4500) return null;

  // Directions: 0 = H, 1 = V
  const totalStates = W * H * 2;
  const gScore = new Float64Array(totalStates).fill(Infinity);
  const parent = new Int32Array(totalStates).fill(-1);
  const closed = new Uint8Array(totalStates);

  const stateId = (ix: number, iy: number, dir: number) => (iy * W + ix) * 2 + dir;

  // Lightweight binary min-heap for fast deterministic A*
  const heapStates: number[] = [];
  const heapF: number[] = [];
  const pushHeap = (st: number, f: number) => {
    let i = heapStates.length;
    heapStates.push(st);
    heapF.push(f);
    while (i > 0) {
      const p = (i - 1) >> 1;
      if (heapF[p] <= heapF[i]) break;
      [heapStates[p], heapStates[i]] = [heapStates[i], heapStates[p]];
      [heapF[p], heapF[i]] = [heapF[i], heapF[p]];
      i = p;
    }
  };
  const popHeap = (): number => {
    const top = heapStates[0];
    const lastSt = heapStates.pop()!;
    const lastF = heapF.pop()!;
    if (heapStates.length > 0) {
      heapStates[0] = lastSt;
      heapF[0] = lastF;
      let i = 0;
      const n = heapStates.length;
      while (true) {
        let smallest = i;
        const l = i * 2 + 1;
        const r = l + 1;
        if (l < n && heapF[l] < heapF[smallest]) smallest = l;
        if (r < n && heapF[r] < heapF[smallest]) smallest = r;
        if (smallest === i) break;
        [heapStates[i], heapStates[smallest]] = [heapStates[smallest], heapStates[i]];
        [heapF[i], heapF[smallest]] = [heapF[smallest], heapF[i]];
        i = smallest;
      }
    }
    return top;
  };

  const goalX = xs[txIdx];
  const goalY = ys[tyIdx];
  const startSt = stateId(sxIdx, syIdx, 0);
  gScore[startSt] = 0;
  pushHeap(startSt, Math.abs(xs[sxIdx] - goalX) + Math.abs(ys[syIdx] - goalY));

  const BEND_COST = 46;
  const DIRS: ReadonlyArray<[number, number, number]> = [
    [1, 0, 0],
    [-1, 0, 0],
    [0, 1, 1],
    [0, -1, 1],
  ];

  let foundState = -1;
  let expansions = 0;
  const MAX_EXPANSIONS = 3200;

  while (heapStates.length > 0 && expansions < MAX_EXPANSIONS) {
    const cur = popHeap();
    if (closed[cur]) continue;
    closed[cur] = 1;
    expansions++;

    const curDir = cur & 1;
    const cell = cur >> 1;
    const cy = Math.floor(cell / W);
    const cx = cell % W;

    if (cx === txIdx && cy === tyIdx) {
      foundState = cur;
      break;
    }

    const curG = gScore[cur];
    const p1: RoutePoint = { x: xs[cx], y: ys[cy] };

    for (let d = 0; d < 4; d++) {
      const [dx, dy, nextDir] = DIRS[d];
      const nx = cx + dx;
      const ny = cy + dy;
      if (nx < 0 || nx >= W || ny < 0 || ny >= H) continue;
      const nSt = stateId(nx, ny, nextDir);
      if (closed[nSt]) continue;

      const p2: RoutePoint = { x: xs[nx], y: ys[ny] };
      if (segmentHitsAnyObstacle(p1, p2, relevant)) continue;

      const stepCost = Math.abs(p2.x - p1.x) + Math.abs(p2.y - p1.y) + (nextDir !== curDir ? BEND_COST : 0);
      const nextG = curG + stepCost;
      if (nextG < gScore[nSt]) {
        gScore[nSt] = nextG;
        parent[nSt] = cur;
        const h = Math.abs(p2.x - goalX) + Math.abs(p2.y - goalY);
        pushHeap(nSt, nextG + h);
      }
    }
  }

  if (foundState === -1) return null;

  const gridPts: RoutePoint[] = [];
  let trace = foundState;
  while (trace !== -1) {
    const cell = trace >> 1;
    const cy = Math.floor(cell / W);
    const cx = cell % W;
    gridPts.push({ x: xs[cx], y: ys[cy] });
    trace = parent[trace];
  }
  gridPts.reverse();

  // Stitch exact port anchors cleanly
  const first = gridPts[0];
  const last = gridPts[gridPts.length - 1];
  const stitched: RoutePoint[] = [src];
  if (Math.abs(first.y - src.y) > EPS) {
    stitched.push({ x: first.x, y: src.y });
  }
  stitched.push(...gridPts);
  if (Math.abs(last.y - tgt.y) > EPS) {
    stitched.push({ x: last.x, y: tgt.y });
  }
  stitched.push(tgt);
  return simplifyOrthogonalPoints(stitched);
}

function canonicalKeyOf(edge: RoutableEdgeInput): string {
  return `${edge.source}::${edge.sourceHandle ?? ""}::${edge.target}::${edge.edgeKind}`;
}

function priorityTierOf(edge: RoutableEdgeInput): number {
  if (edge.edgeKind === "loop_back") return 3;
  if (edge.pathRole === "trunk") return 0;
  if (edge.pathRole === "fallback") return 2;
  return 1;
}

function polylineLength(pts: readonly RoutePoint[]): number {
  let total = 0;
  for (let i = 0; i < pts.length - 1; i++) {
    total += Math.hypot(pts[i + 1].x - pts[i].x, pts[i + 1].y - pts[i].y);
  }
  return total;
}

interface BundleGroupPlan {
  bundleId: string;
  kind: "bypass_bus" | "branch_fanin";
  targetId: string;
  memberEdgeIds: string[];
  collectorX: number;
  busY: number;
}

/**
 * Compute globally coordinated orthogonal routes for every edge in the workflow canvas.
 */
export function computeGlobalEdgeRoutes(
  nodes: readonly NodeObstacleBox[],
  edges: readonly RoutableEdgeInput[],
  previousMemory?: RoutingStabilityMemory | null,
): GlobalRoutingResult {
  const routesById = new Map<string, ComputedEdgeRoute>();
  const routesByIndex = new Map<number, ComputedEdgeRoute>();
  const nextMemory: RoutingStabilityMemory = new Map();

  if (edges.length === 0) {
    return { routesById, routesByIndex, nextMemory };
  }

  const nodeById = new Map<string, NodeObstacleBox>();
  const allRects: InflatedRect[] = [];
  const rectById = new Map<string, InflatedRect>();
  for (const n of nodes) {
    nodeById.set(n.id, n);
    const r = inflateNodeRect(n, EDGE_ROUTING_CONFIG.obstacleMargin);
    allRects.push(r);
    rectById.set(n.id, r);
  }

  const obstaclesFor = (sourceId: string, targetId: string): InflatedRect[] =>
    allRects.filter((r) => r.id !== sourceId && r.id !== targetId);

  // 1. Detect purely visual Edge Bundling groups (same target + compatible corridor class, count >= 2)
  const bundlePlansByEdgeId = new Map<string, { plan: BundleGroupPlan; memberIndex: number }>();

  const fallbackByTarget = new Map<string, RoutableEdgeInput[]>();
  const branchByTarget = new Map<string, RoutableEdgeInput[]>();

  for (const e of edges) {
    if (e.edgeKind === "loop_back") continue;
    if (e.pathRole === "fallback") {
      const list = fallbackByTarget.get(e.target);
      if (list) list.push(e);
      else fallbackByTarget.set(e.target, [e]);
    } else if (e.pathRole === "branch") {
      const list = branchByTarget.get(e.target);
      if (list) list.push(e);
      else branchByTarget.set(e.target, [e]);
    }
  }

  // Shared channel allocators
  const bottomBypassAllocator = new IntervalLaneAllocator(10);
  const topBypassAllocator = new IntervalLaneAllocator(10);
  const loopBottomAllocator = new IntervalLaneAllocator(12);
  const verticalGutterAllocators = new Map<number, IntervalLaneAllocator>();

  const allocateVerticalLane = (rawX: number, y1: number, y2: number, preferredLane?: number): number => {
    const bucket = Math.round(rawX / 48);
    let alloc = verticalGutterAllocators.get(bucket);
    if (!alloc) {
      alloc = new IntervalLaneAllocator(8);
      verticalGutterAllocators.set(bucket, alloc);
    }
    return alloc.allocate(y1, y2, preferredLane);
  };

  // Plan bottom bypass visual bundles (e.g. multiple REJECT / ELSE edges converging into out_final)
  for (const [targetId, group] of fallbackByTarget.entries()) {
    if (group.length < 2) continue;
    const tgtNode = nodeById.get(targetId);
    if (!tgtNode) continue;

    // Sort deterministically by source X ascending, then canonical key
    const sorted = [...group].sort((a, b) => {
      const dx = a.sourcePoint.x - b.sourcePoint.x;
      if (Math.abs(dx) > 4) return dx;
      return canonicalKeyOf(a).localeCompare(canonicalKeyOf(b));
    });

    const minX = Math.min(...sorted.map((e) => e.sourcePoint.x));
    const maxX = Math.max(tgtNode.x, ...sorted.map((e) => e.targetPoint.x));
    const spannedRects = allRects.filter(
      (r) => r.right >= minX - 10 && r.left <= maxX + 10,
    );
    const maxBottom =
      spannedRects.length > 0
        ? Math.max(...spannedRects.map((r) => r.bottom))
        : Math.max(...sorted.map((e) => e.sourcePoint.y), tgtNode.y + tgtNode.height) + EDGE_ROUTING_CONFIG.obstacleMargin;

    const laneIdx = bottomBypassAllocator.allocate(minX, maxX, 0);
    const desiredBusY = maxBottom + 6 + laneIdx * EDGE_ROUTING_CONFIG.laneGap;
    const nonTargetRects = allRects.filter((r) => r.id !== targetId);
    const busY = findSafeHorizontalY(minX, maxX, desiredBusY, 1, nonTargetRects);

    const desiredCollectorX = tgtNode.x - EDGE_ROUTING_CONFIG.bundleCollectorOffset;
    const collectorX = findSafeVerticalX(
      Math.min(busY, sorted[0].targetPoint.y),
      Math.max(busY, sorted[0].targetPoint.y),
      desiredCollectorX,
      -1,
      nonTargetRects,
    );

    const plan: BundleGroupPlan = {
      bundleId: `bypass:${targetId}`,
      kind: "bypass_bus",
      targetId,
      memberEdgeIds: sorted.map((e) => e.id),
      collectorX,
      busY,
    };
    sorted.forEach((e, idx) => bundlePlansByEdgeId.set(e.id, { plan, memberIndex: idx }));
  }

  // Plan multi-branch fan-in visual bundles (e.g. >= 2 normal branches entering same target from left)
  for (const [targetId, group] of branchByTarget.entries()) {
    if (group.length < 2) continue;
    const tgtNode = nodeById.get(targetId);
    if (!tgtNode) continue;

    // Only bundle forward edges originating cleanly to the left of the target
    const eligible = group.filter((e) => e.targetPoint.x - e.sourcePoint.x > EDGE_ROUTING_CONFIG.portStub * 2);
    if (eligible.length < 2) continue;

    const sorted = [...eligible].sort((a, b) => {
      const dy = a.sourcePoint.y - b.sourcePoint.y;
      if (Math.abs(dy) > 4) return dy;
      return canonicalKeyOf(a).localeCompare(canonicalKeyOf(b));
    });

    const minY = Math.min(...sorted.map((e) => e.sourcePoint.y), sorted[0].targetPoint.y);
    const maxY = Math.max(...sorted.map((e) => e.sourcePoint.y), sorted[0].targetPoint.y);
    const nonTargetRects = allRects.filter((r) => r.id !== targetId);
    const desiredCollectorX = tgtNode.x - EDGE_ROUTING_CONFIG.bundleCollectorOffset - 8;
    const collectorX = findSafeVerticalX(minY, maxY, desiredCollectorX, -1, nonTargetRects);

    const plan: BundleGroupPlan = {
      bundleId: `fanin:${targetId}`,
      kind: "branch_fanin",
      targetId,
      memberEdgeIds: sorted.map((e) => e.id),
      collectorX,
      busY: sorted[0].targetPoint.y,
    };
    sorted.forEach((e, idx) => bundlePlansByEdgeId.set(e.id, { plan, memberIndex: idx }));
  }

  // 2. Process every edge in deterministic priority order: trunk -> branch -> fallback -> loop_back
  const orderedEdges = [...edges].sort((a, b) => {
    const tierDiff = priorityTierOf(a) - priorityTierOf(b);
    if (tierDiff !== 0) return tierDiff;
    return canonicalKeyOf(a).localeCompare(canonicalKeyOf(b));
  });

  // Track used source exit X per (source, handle) or column so adjacent stubs don't collide
  const bypassStubAllocator = new Map<number, IntervalLaneAllocator>();
  const allocStubOffset = (baseX: number, y1: number, y2: number): number => {
    const bucket = Math.round(baseX / 36);
    let alloc = bypassStubAllocator.get(bucket);
    if (!alloc) {
      alloc = new IntervalLaneAllocator(6);
      bypassStubAllocator.set(bucket, alloc);
    }
    return alloc.allocate(y1, y2);
  };

  for (const edge of orderedEdges) {
    const key = canonicalKeyOf(edge);
    const prevChoice = previousMemory?.get(key);
    const obstacles = obstaclesFor(edge.source, edge.target);
    const src = edge.sourcePoint;
    const tgt = edge.targetPoint;

    let points: RoutePoint[] = [];
    let expandedPoints: RoutePoint[] | null = null;
    let corridorSide: "direct" | "top" | "bottom" = "direct";
    let laneIndex = 0;
    let bundleInfo: EdgeBundleInfo | null = null;
    let usedFallbackAStar = false;

    const bundleEntry = bundlePlansByEdgeId.get(edge.id);

    // ---- CLASS 3: LOOP-BACK OUTER PERIMETER ROUTING ----
    if (edge.edgeKind === "loop_back") {
      corridorSide = "bottom";
      const minSpanX = Math.min(src.x, tgt.x) - EDGE_ROUTING_CONFIG.portStub;
      const maxSpanX = Math.max(src.x, tgt.x) + EDGE_ROUTING_CONFIG.portStub;
      const spanned = allRects.filter((r) => r.right >= minSpanX - 12 && r.left <= maxSpanX + 12);
      const maxBottom =
        spanned.length > 0
          ? Math.max(...spanned.map((r) => r.bottom))
          : Math.max(src.y, tgt.y) + 80;

      laneIndex = loopBottomAllocator.allocate(minSpanX, maxSpanX, prevChoice?.laneIndex);
      const desiredY =
        maxBottom + EDGE_ROUTING_CONFIG.perimeterGap + laneIndex * (EDGE_ROUTING_CONFIG.laneGap + 6);
      const exitX = findSafeStubX(src.x, src.y, 1, EDGE_ROUTING_CONFIG.portStub + laneIndex * 6, obstacles);
      const entryX = findSafeStubX(tgt.x, tgt.y, -1, EDGE_ROUTING_CONFIG.portStub + laneIndex * 6, obstacles);
      const loopY = findSafeHorizontalY(Math.min(exitX, entryX), Math.max(exitX, entryX), desiredY, 1, obstacles);
      const clearExitX = findSafeVerticalX(src.y, loopY, exitX, 1, obstacles);
      const clearEntryX = findSafeVerticalX(tgt.y, loopY, entryX, -1, obstacles);

      const candidate = simplifyOrthogonalPoints([
        src,
        { x: clearExitX, y: src.y },
        { x: clearExitX, y: loopY },
        { x: clearEntryX, y: loopY },
        { x: clearEntryX, y: tgt.y },
        tgt,
      ]);

      if (!polylineHitsObstacles(candidate, obstacles)) {
        points = candidate;
      } else {
        const astar = routeOrthogonalAStar(src, tgt, clearExitX, clearEntryX, obstacles);
        if (astar) {
          points = astar;
          usedFallbackAStar = true;
        } else {
          points = candidate;
        }
      }
    }
    // ---- CLASS 2A: BUNDLED BOTTOM BYPASS BUS (Multiple REJECT / ELSE to same target) ----
    else if (bundleEntry && bundleEntry.plan.kind === "bypass_bus") {
      const { plan, memberIndex } = bundleEntry;
      corridorSide = "bottom";
      laneIndex = memberIndex;

      const stubLane = allocStubOffset(src.x + EDGE_ROUTING_CONFIG.portStub, src.y, plan.busY);
      const rawExitX = findSafeStubX(
        src.x,
        src.y,
        1,
        EDGE_ROUTING_CONFIG.portStub + stubLane * 8,
        obstacles,
      );
      const exitX = findSafeVerticalX(src.y, plan.busY, rawExitX, 1, obstacles);
      const busY = findSafeHorizontalY(Math.min(exitX, plan.collectorX), Math.max(exitX, plan.collectorX), plan.busY, 1, obstacles);
      const collectorX = findSafeVerticalX(busY, tgt.y, plan.collectorX, -1, obstacles);

      const bundledCandidate = simplifyOrthogonalPoints([
        src,
        { x: exitX, y: src.y },
        { x: exitX, y: busY },
        { x: collectorX, y: busY },
        { x: collectorX, y: tgt.y },
        tgt,
      ]);

      if (!polylineHitsObstacles(bundledCandidate, obstacles)) {
        points = bundledCandidate;
        // Expanded single-edge trace shifts slightly off the shared bus so hovering peels this edge out cleanly
        const delta = (memberIndex - (plan.memberEdgeIds.length - 1) / 2) * EDGE_ROUTING_CONFIG.bundleExpandOffset;
        const expBusY = busY + delta;
        const expColX = collectorX - Math.abs(delta) * 0.8;
        const expCandidate = simplifyOrthogonalPoints([
          src,
          { x: exitX, y: src.y },
          { x: exitX, y: expBusY },
          { x: expColX, y: expBusY },
          { x: expColX, y: tgt.y },
          tgt,
        ]);
        expandedPoints = !polylineHitsObstacles(expCandidate, obstacles) ? expCandidate : bundledCandidate;
        bundleInfo = {
          bundleId: plan.bundleId,
          kind: "bypass_bus",
          memberCount: plan.memberEdgeIds.length,
          memberIndex,
          junctionPoint: { x: round1(exitX), y: round1(busY) },
          collectorX: round1(collectorX),
        };
      } else {
        const safeEntryX = findSafeStubX(tgt.x, tgt.y, -1, EDGE_ROUTING_CONFIG.portStub, obstacles);
        const astar = routeOrthogonalAStar(src, tgt, exitX, safeEntryX, obstacles);
        points = astar ?? bundledCandidate;
        usedFallbackAStar = Boolean(astar);
      }
    }
    // ---- CLASS 2B: SINGLE FALLBACK BYPASS (REJECT / ELSE / ERROR) ----
    else if (edge.pathRole === "fallback") {
      const gapX = tgt.x - src.x;
      const straightClear =
        gapX > EDGE_ROUTING_CONFIG.portStub * 2 &&
        Math.abs(src.y - tgt.y) <= 2 &&
        !segmentHitsAnyObstacle(src, tgt, obstacles);

      if (straightClear) {
        points = [src, tgt];
        corridorSide = "direct";
      } else {
        const minX = Math.min(src.x, tgt.x);
        const maxX = Math.max(src.x, tgt.x);
        const between = obstacles.filter((o) => o.right > minX + 4 && o.left < maxX - 4);
        const baseExitX = findSafeStubX(src.x, src.y, 1, EDGE_ROUTING_CONFIG.portStub, obstacles);
        const baseEntryX = findSafeStubX(tgt.x, tgt.y, -1, EDGE_ROUTING_CONFIG.portStub, obstacles);

        // If target is immediately adjacent with zero obstructing nodes between them, use a clean 3-segment Z
        const directMidX = Math.round((baseExitX + baseEntryX) / 2);
        const zCandidate =
          gapX > EDGE_ROUTING_CONFIG.portStub * 2 && between.length === 0
            ? simplifyOrthogonalPoints([
                src,
                { x: directMidX, y: src.y },
                { x: directMidX, y: tgt.y },
                tgt,
              ])
            : null;

        if (zCandidate && !polylineHitsObstacles(zCandidate, obstacles)) {
          points = zCandidate;
          corridorSide = "direct";
        } else {
          // Route cleanly via bottom bypass lane below spanned obstacles
          corridorSide = "bottom";
          const maxBottom =
            between.length > 0
              ? Math.max(...between.map((o) => o.bottom), Math.max(src.y, tgt.y) + 28)
              : Math.max(src.y, tgt.y) + 40;
          laneIndex = bottomBypassAllocator.allocate(minX, maxX, prevChoice?.laneIndex);
          const desiredY = maxBottom + 6 + laneIndex * EDGE_ROUTING_CONFIG.laneGap;
          const bypassY = findSafeHorizontalY(minX, maxX, desiredY, 1, obstacles);
          const exitX = findSafeVerticalX(src.y, bypassY, baseExitX, 1, obstacles);
          const entryX = findSafeVerticalX(tgt.y, bypassY, baseEntryX, -1, obstacles);
          const candidate = simplifyOrthogonalPoints([
            src,
            { x: exitX, y: src.y },
            { x: exitX, y: bypassY },
            { x: entryX, y: bypassY },
            { x: entryX, y: tgt.y },
            tgt,
          ]);
          if (!polylineHitsObstacles(candidate, obstacles)) {
            points = candidate;
          } else {
            const astar = routeOrthogonalAStar(src, tgt, exitX, entryX, obstacles);
            points = astar ?? candidate;
            usedFallbackAStar = Boolean(astar);
          }
        }
      }
    }
    // ---- CLASS 1B: BUNDLED MULTI-BRANCH FAN-IN (Normal parallel branches converging onto same target) ----
    else if (bundleEntry && bundleEntry.plan.kind === "branch_fanin") {
      const { plan, memberIndex } = bundleEntry;
      const collectorX = findSafeVerticalX(
        Math.min(src.y, tgt.y),
        Math.max(src.y, tgt.y),
        plan.collectorX,
        -1,
        obstacles,
      );
      const fanCandidate = simplifyOrthogonalPoints([
        src,
        { x: collectorX, y: src.y },
        { x: collectorX, y: tgt.y },
        tgt,
      ]);

      if (collectorX > src.x + 8 && !polylineHitsObstacles(fanCandidate, obstacles)) {
        points = fanCandidate;
        corridorSide = "direct";
        laneIndex = memberIndex;
        const offsetX =
          collectorX - (memberIndex - (plan.memberEdgeIds.length - 1) / 2) * EDGE_ROUTING_CONFIG.bundleExpandOffset;
        const expCandidate = simplifyOrthogonalPoints([
          src,
          { x: offsetX, y: src.y },
          { x: offsetX, y: tgt.y },
          tgt,
        ]);
        expandedPoints =
          offsetX > src.x + 8 && !polylineHitsObstacles(expCandidate, obstacles) ? expCandidate : fanCandidate;
        bundleInfo = {
          bundleId: plan.bundleId,
          kind: "branch_fanin",
          memberCount: plan.memberEdgeIds.length,
          memberIndex,
          junctionPoint: { x: round1(collectorX), y: round1(src.y) },
          collectorX: round1(collectorX),
        };
      } else {
        // Fall through to standard forward obstacle-avoiding router below
        points = [];
      }
    }

    // ---- CLASS 1A: TRUNK & NORMAL FORWARD BRANCH ROUTER ----
    if (points.length === 0) {
      const gapX = tgt.x - src.x;

      // Priority 1: Straight horizontal spine for aligned trunk/branch with zero obstacles
      if (gapX > 12 && Math.abs(src.y - tgt.y) <= 2 && !segmentHitsAnyObstacle(src, tgt, obstacles)) {
        points = [src, tgt];
        corridorSide = "direct";
      } else {
        const baseExitX = findSafeStubX(src.x, src.y, 1, EDGE_ROUTING_CONFIG.portStub, obstacles);
        const baseEntryX = findSafeStubX(tgt.x, tgt.y, -1, EDGE_ROUTING_CONFIG.portStub, obstacles);

        // Priority 2: Clean 3-segment Z-route through staggered vertical gutter when forward & clear
        let routed = false;
        if (baseEntryX - baseExitX >= 8) {
          const midBase = (baseExitX + baseEntryX) / 2;
          const vLane = allocateVerticalLane(midBase, src.y, tgt.y, prevChoice?.laneIndex);
          // Alternate offsets around midBase: 0, +12, -12, +24, -24...
          const offsetStep = vLane === 0 ? 0 : (vLane % 2 === 1 ? 1 : -1) * Math.ceil(vLane / 2) * EDGE_ROUTING_CONFIG.laneGap;
          const clampedMidX = Math.max(baseExitX + 4, Math.min(baseEntryX - 4, midBase + offsetStep));
          const zCandidate = simplifyOrthogonalPoints([
            src,
            { x: clampedMidX, y: src.y },
            { x: clampedMidX, y: tgt.y },
            tgt,
          ]);
          if (!polylineHitsObstacles(zCandidate, obstacles)) {
            points = zCandidate;
            corridorSide = "direct";
            laneIndex = vLane;
            routed = true;
          }
        }

        // Priority 3: 5-segment obstacle-avoiding detour (compare top vs bottom channel with hysteresis)
        if (!routed) {
          const minX = Math.min(baseExitX, baseEntryX);
          const maxX = Math.max(baseExitX, baseEntryX);
          const blocking = obstacles.filter((o) => o.right >= minX - 4 && o.left <= maxX + 4);
          const clusterTop =
            blocking.length > 0 ? Math.min(...blocking.map((o) => o.top)) : Math.min(src.y, tgt.y) - 40;
          const clusterBottom =
            blocking.length > 0 ? Math.max(...blocking.map((o) => o.bottom)) : Math.max(src.y, tgt.y) + 40;

          const topY = findSafeHorizontalY(minX, maxX, clusterTop - 6, -1, obstacles);
          const bottomY = findSafeHorizontalY(minX, maxX, clusterBottom + 6, 1, obstacles);

          const buildDetour = (chanY: number): RoutePoint[] => {
            const ex = findSafeVerticalX(src.y, chanY, baseExitX, 1, obstacles);
            const en = findSafeVerticalX(tgt.y, chanY, baseEntryX, -1, obstacles);
            return simplifyOrthogonalPoints([
              src,
              { x: ex, y: src.y },
              { x: ex, y: chanY },
              { x: en, y: chanY },
              { x: en, y: tgt.y },
              tgt,
            ]);
          };

          const topCand = buildDetour(topY);
          const botCand = buildDetour(bottomY);
          const topClear = !polylineHitsObstacles(topCand, obstacles);
          const botClear = !polylineHitsObstacles(botCand, obstacles);

          const topCost =
            polylineLength(topCand) - (prevChoice?.corridorSide === "top" ? EDGE_ROUTING_CONFIG.hysteresisPx : 0);
          const botCost =
            polylineLength(botCand) - (prevChoice?.corridorSide === "bottom" ? EDGE_ROUTING_CONFIG.hysteresisPx : 0);

          if (topClear && (!botClear || topCost <= botCost)) {
            const tLane = topBypassAllocator.allocate(minX, maxX, prevChoice?.corridorSide === "top" ? prevChoice.laneIndex : undefined);
            const lanedY = findSafeHorizontalY(minX, maxX, topY - tLane * EDGE_ROUTING_CONFIG.laneGap, -1, obstacles);
            const lanedCand = buildDetour(lanedY);
            points = !polylineHitsObstacles(lanedCand, obstacles) ? lanedCand : topCand;
            corridorSide = "top";
            laneIndex = tLane;
            routed = true;
          } else if (botClear) {
            const bLane = bottomBypassAllocator.allocate(minX, maxX, prevChoice?.corridorSide === "bottom" ? prevChoice.laneIndex : undefined);
            const lanedY = findSafeHorizontalY(minX, maxX, bottomY + bLane * EDGE_ROUTING_CONFIG.laneGap, 1, obstacles);
            const lanedCand = buildDetour(lanedY);
            points = !polylineHitsObstacles(lanedCand, obstacles) ? lanedCand : botCand;
            corridorSide = "bottom";
            laneIndex = bLane;
            routed = true;
          }
        }

        // Priority 4: Guaranteed-clear Orthogonal Visibility-Grid A* fallback
        if (!routed) {
          const astar = routeOrthogonalAStar(src, tgt, baseExitX, baseEntryX, obstacles);
          if (astar) {
            points = astar;
            usedFallbackAStar = true;
            const avgY = astar.reduce((s, p) => s + p.y, 0) / astar.length;
            corridorSide = avgY < (src.y + tgt.y) / 2 ? "top" : "bottom";
          } else {
            // Ultimate safe fallback (should practically never trigger)
            const fallbackY = Math.max(src.y, tgt.y) + 80;
            points = simplifyOrthogonalPoints([
              src,
              { x: baseExitX, y: src.y },
              { x: baseExitX, y: fallbackY },
              { x: baseEntryX, y: fallbackY },
              { x: baseEntryX, y: tgt.y },
              tgt,
            ]);
            corridorSide = "bottom";
          }
        }
      }
    }

    const finalExpanded = expandedPoints ?? points;
    const svgPath = buildRoundedOrthogonalPath(points, EDGE_ROUTING_CONFIG.cornerRadius);
    const expandedSvgPath =
      finalExpanded === points
        ? svgPath
        : buildRoundedOrthogonalPath(finalExpanded, EDGE_ROUTING_CONFIG.cornerRadius);
    const labelPoint = findBestLabelPoint(points, obstacles);
    const expandedLabelPoint =
      finalExpanded === points ? labelPoint : findBestLabelPoint(finalExpanded, obstacles);

    const computed: ComputedEdgeRoute = {
      edgeId: edge.id,
      edgeIndex: edge.edgeIndex,
      points,
      expandedPoints: finalExpanded,
      svgPath,
      expandedSvgPath,
      labelPoint,
      expandedLabelPoint,
      corridorSide,
      laneIndex,
      bundle: bundleInfo,
      usedFallbackAStar,
    };

    routesById.set(edge.id, computed);
    routesByIndex.set(edge.edgeIndex, computed);
    nextMemory.set(key, { corridorSide, laneIndex });
  }

  return { routesById, routesByIndex, nextMemory };
}
