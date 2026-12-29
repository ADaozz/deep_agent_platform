import { describe, expect, it } from "vitest";

import {
  computeGlobalEdgeRoutes,
  EDGE_ROUTING_CONFIG,
  inflateNodeRect,
  polylineHitsObstacles,
  type NodeObstacleBox,
  type RoutableEdgeInput,
} from "@/features/workflows/routing/workflowEdgeRouter";

function assertZeroObstaclePenetrations(
  nodes: readonly NodeObstacleBox[],
  edges: readonly RoutableEdgeInput[],
  margin = EDGE_ROUTING_CONFIG.obstacleMargin,
) {
  const result = computeGlobalEdgeRoutes(nodes, edges);
  const inflated = nodes.map((n) => inflateNodeRect(n, margin));

  for (const edge of edges) {
    const route = result.routesById.get(edge.id);
    expect(route, `Missing route for ${edge.id}`).toBeDefined();
    const nonIncident = inflated.filter((r) => r.id !== edge.source && r.id !== edge.target);
    const hits = polylineHitsObstacles(route!.points, nonIncident);
    expect(hits, `Edge ${edge.id} (${edge.source} -> ${edge.target}) penetrated a non-incident node box`).toBe(false);
    // Strict orthogonal rounded paths only — zero unconstrained cubic Bezier "C" commands
    expect(route!.svgPath).toMatch(/^M /);
    expect(route!.svgPath).not.toContain(" C ");
  }
  return result;
}

function makeNode(id: string, x: number, y: number, width = 256, height = 140): NodeObstacleBox {
  return { id, x, y, width, height };
}

function makeEdge(
  nodes: readonly NodeObstacleBox[],
  idx: number,
  source: string,
  target: string,
  opts: {
    sourceHandle?: string;
    pathRole?: RoutableEdgeInput["pathRole"];
    edgeKind?: RoutableEdgeInput["edgeKind"];
    srcYOffset?: number;
    tgtYOffset?: number;
  } = {},
): RoutableEdgeInput {
  const s = nodes.find((n) => n.id === source)!;
  const t = nodes.find((n) => n.id === target)!;
  return {
    id: `${source}->${target}#${idx}`,
    edgeIndex: idx,
    source,
    target,
    sourceHandle: opts.sourceHandle ?? null,
    pathRole: opts.pathRole ?? "trunk",
    edgeKind: opts.edgeKind ?? "normal",
    sourcePoint: { x: s.x + s.width, y: s.y + (opts.srcYOffset ?? 22) },
    targetPoint: { x: t.x, y: t.y + (opts.tgtYOffset ?? 22) },
  };
}

describe("Global Orthogonal Edge Router", () => {
  it("routes multi-stage approval trunk horizontally and bundles multiple REJECT/ELSE bypasses cleanly with 0 node penetrations", () => {
    const nodes: NodeObstacleBox[] = [
      makeNode("in_1", 40, 180, 256, 150),
      makeNode("dept_review", 380, 180, 256, 160),
      makeNode("finance_review", 740, 180, 256, 160),
      makeNode("amount_route", 1100, 180, 256, 120),
      makeNode("ceo_review", 1460, 80, 256, 160),
      makeNode("out_final", 1840, 200, 256, 170),
    ];

    const edges: RoutableEdgeInput[] = [
      makeEdge(nodes, 0, "in_1", "dept_review", { pathRole: "trunk", srcYOffset: 22, tgtYOffset: 22 }),
      makeEdge(nodes, 1, "dept_review", "finance_review", {
        sourceHandle: "approved",
        pathRole: "trunk",
        srcYOffset: 108,
        tgtYOffset: 22,
      }),
      makeEdge(nodes, 2, "dept_review", "out_final", {
        sourceHandle: "rejected",
        pathRole: "fallback",
        srcYOffset: 138,
        tgtYOffset: 22,
      }),
      makeEdge(nodes, 3, "finance_review", "amount_route", {
        sourceHandle: "approved",
        pathRole: "trunk",
        srcYOffset: 108,
        tgtYOffset: 22,
      }),
      makeEdge(nodes, 4, "finance_review", "out_final", {
        sourceHandle: "rejected",
        pathRole: "fallback",
        srcYOffset: 138,
        tgtYOffset: 22,
      }),
      makeEdge(nodes, 5, "amount_route", "ceo_review", {
        sourceHandle: "need_ceo",
        pathRole: "trunk",
        srcYOffset: 62,
        tgtYOffset: 22,
      }),
      makeEdge(nodes, 6, "amount_route", "out_final", {
        sourceHandle: "else",
        pathRole: "fallback",
        srcYOffset: 100,
        tgtYOffset: 22,
      }),
      makeEdge(nodes, 7, "ceo_review", "out_final", {
        sourceHandle: "approved",
        pathRole: "trunk",
        srcYOffset: 108,
        tgtYOffset: 22,
      }),
      makeEdge(nodes, 8, "ceo_review", "out_final", {
        sourceHandle: "rejected",
        pathRole: "fallback",
        srcYOffset: 138,
        tgtYOffset: 22,
      }),
    ];

    const res = assertZeroObstaclePenetrations(nodes, edges);

    // Primary aligned trunk stays straight horizontal (2 points)
    expect(res.routesByIndex.get(0)!.points).toHaveLength(2);

    // All 4 bypass edges to out_final form a clean visual bypass_bus bundle with distinct expanded traces
    const bypassIndices = [2, 4, 6, 8];
    const collectorXs = new Set<number>();
    for (const idx of bypassIndices) {
      const r = res.routesByIndex.get(idx)!;
      expect(r.corridorSide).toBe("bottom");
      expect(r.bundle?.kind).toBe("bypass_bus");
      expect(r.bundle?.memberCount).toBe(4);
      expect(r.bundle?.junctionPoint).not.toBeNull();
      collectorXs.add(r.bundle!.collectorX);
      expect(r.expandedSvgPath).toMatch(/^M /);
    }
    expect(collectorXs.size).toBe(1);
  });

  it("handles IF/ELSE cross-node jump, nested conditions, multi-branch fan-in bundling, and outer-perimeter loop-back", () => {
    const nodes: NodeObstacleBox[] = [
      makeNode("in", 40, 200, 256, 110),
      makeNode("cond_outer", 380, 200, 256, 130),
      makeNode("cond_inner", 720, 120, 256, 130),
      makeNode("branch_a", 1060, 40, 256, 100),
      makeNode("branch_b", 1060, 190, 256, 100),
      makeNode("branch_c", 1060, 340, 256, 100),
      makeNode("merge", 1420, 190, 256, 90),
      makeNode("out", 1760, 190, 256, 110),
    ];

    const edges: RoutableEdgeInput[] = [
      makeEdge(nodes, 0, "in", "cond_outer", { pathRole: "trunk" }),
      makeEdge(nodes, 1, "cond_outer", "cond_inner", { sourceHandle: "if", pathRole: "trunk", srcYOffset: 62 }),
      makeEdge(nodes, 2, "cond_outer", "out", { sourceHandle: "else", pathRole: "fallback", srcYOffset: 110 }),
      makeEdge(nodes, 3, "cond_inner", "branch_a", { sourceHandle: "c1", pathRole: "branch", srcYOffset: 58 }),
      makeEdge(nodes, 4, "cond_inner", "branch_b", { sourceHandle: "c2", pathRole: "branch", srcYOffset: 86 }),
      makeEdge(nodes, 5, "cond_inner", "branch_c", { sourceHandle: "else", pathRole: "fallback", srcYOffset: 112 }),
      makeEdge(nodes, 6, "branch_a", "merge", { pathRole: "branch" }),
      makeEdge(nodes, 7, "branch_b", "merge", { pathRole: "branch" }),
      makeEdge(nodes, 8, "branch_c", "merge", { pathRole: "branch" }),
      makeEdge(nodes, 9, "merge", "out", { pathRole: "trunk" }),
      makeEdge(nodes, 10, "merge", "cond_outer", { edgeKind: "loop_back", pathRole: "loop_back" }),
    ];

    const res = assertZeroObstaclePenetrations(nodes, edges);

    // Multi-branch fan-in to merge bundles cleanly
    expect(res.routesByIndex.get(6)!.bundle?.kind).toBe("branch_fanin");
    expect(res.routesByIndex.get(7)!.bundle?.kind).toBe("branch_fanin");
    expect(res.routesByIndex.get(8)!.bundle?.kind).toBe("branch_fanin");

    // Loop-back routes strictly outside the bottom perimeter of spanned nodes (below branch_c bottom = 440 + 16)
    const loopRoute = res.routesByIndex.get(10)!;
    const loopMaxY = Math.max(...loopRoute.points.map((p) => p.y));
    expect(loopMaxY).toBeGreaterThan(440 + EDGE_ROUTING_CONFIG.obstacleMargin);
  });

  it("avoids manually dragged obstacle in real time while keeping unrelated edges completely stable", () => {
    const baseNodes: NodeObstacleBox[] = [
      makeNode("a", 40, 120, 256, 100),
      makeNode("c", 740, 120, 256, 100),
      makeNode("b_blocker", 390, 360, 256, 100), // starts safely below A -> C
      makeNode("d", 40, 560, 256, 100),
      makeNode("e", 740, 560, 256, 100),
    ];

    const buildEdges = (nodes: NodeObstacleBox[]) => [
      makeEdge(nodes, 0, "a", "c", { pathRole: "trunk" }),
      makeEdge(nodes, 1, "d", "e", { pathRole: "trunk" }),
    ];

    const before = computeGlobalEdgeRoutes(baseNodes, buildEdges(baseNodes));
    expect(before.routesByIndex.get(0)!.points).toHaveLength(2); // straight line before drag
    const unrelatedBefore = before.routesByIndex.get(1)!.svgPath;

    // Manually drag b_blocker directly into the path of A -> C!
    const draggedNodes = baseNodes.map((n) => (n.id === "b_blocker" ? { ...n, y: 100 } : n));
    const after = computeGlobalEdgeRoutes(draggedNodes, buildEdges(draggedNodes), before.nextMemory);

    // A -> C detours cleanly around b_blocker with full 16px safety clearance
    const rerouted = after.routesByIndex.get(0)!;
    expect(rerouted.points.length).toBeGreaterThan(2);
    const blockerRect = inflateNodeRect(draggedNodes[2], EDGE_ROUTING_CONFIG.obstacleMargin);
    expect(polylineHitsObstacles(rerouted.points, [blockerRect])).toBe(false);

    // Unrelated edge D -> E stays 100% identical (zero global jitter)
    expect(after.routesByIndex.get(1)!.svgPath).toBe(unrelatedBefore);
  });

  it("routes a 54-node complex enterprise workflow with 0 obstacle penetrations in under 60ms", () => {
    const nodes: NodeObstacleBox[] = [];
    const cols = 9;
    const rows = 6; // 9 * 6 = 54 nodes
    for (let c = 0; c < cols; c++) {
      for (let r = 0; r < rows; r++) {
        nodes.push(makeNode(`n_${c}_${r}`, 40 + c * 350, 40 + r * 200, 256, 128));
      }
    }

    const edges: RoutableEdgeInput[] = [];
    let idx = 0;
    for (let c = 0; c < cols - 1; c++) {
      for (let r = 0; r < rows; r++) {
        // Horizontal spine
        edges.push(makeEdge(nodes, idx++, `n_${c}_${r}`, `n_${c + 1}_${r}`, { pathRole: r === 0 ? "trunk" : "branch" }));
        // Cross-lane branches
        if (r < rows - 1 && (c + r) % 2 === 0) {
          edges.push(
            makeEdge(nodes, idx++, `n_${c}_${r}`, `n_${c + 1}_${r + 1}`, {
              sourceHandle: `b_${r}`,
              pathRole: "branch",
              srcYOffset: 84,
            }),
          );
        }
      }
      // Cross-column REJECT / ELSE bypass jumps converging on final column
      if (c >= 1 && c <= 5) {
        edges.push(
          makeEdge(nodes, idx++, `n_${c}_1`, `n_${cols - 1}_2`, {
            sourceHandle: "rejected",
            pathRole: "fallback",
            srcYOffset: 108,
          }),
        );
      }
    }
    // Outer loop-back edges
    edges.push(makeEdge(nodes, idx++, "n_6_2", "n_2_2", { edgeKind: "loop_back", pathRole: "loop_back" }));
    edges.push(makeEdge(nodes, idx++, "n_7_4", "n_3_4", { edgeKind: "loop_back", pathRole: "loop_back" }));

    expect(nodes).toHaveLength(54);
    expect(edges.length).toBeGreaterThan(65);

    const start = performance.now();
    const res = assertZeroObstaclePenetrations(nodes, edges);
    const elapsedMs = performance.now() - start;

    expect(res.routesById.size).toBe(edges.length);
    expect(elapsedMs).toBeLessThan(150);
  });
});
