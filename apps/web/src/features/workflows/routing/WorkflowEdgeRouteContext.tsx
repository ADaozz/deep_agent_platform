"use client";

import { Position, useStore, useStoreApi, type Edge, type InternalNode } from "@xyflow/react";
import React, { createContext, useContext, useEffect, useLayoutEffect, useRef, useSyncExternalStore } from "react";

import type { WorkflowDSL } from "@/lib/api";
import { WORKFLOW_OVERVIEW_ZOOM_THRESHOLD } from "../WorkflowNodeCard";
import type { FlowEdgeData } from "../WorkflowDataEdge";
import { estimateNodeHeight } from "../workflowLayout";
import { WORKFLOW_NODE_TOKENS } from "../nodes/workflowNodeTokens";
import {
  computeGlobalEdgeRoutes,
  type ComputedEdgeRoute,
  type NodeObstacleBox,
  type RoutableEdgeInput,
  type RoutePoint,
  type RoutingStabilityMemory,
} from "./workflowEdgeRouter";

interface RouteStoreSnapshot {
  routesById: Map<string, ComputedEdgeRoute>;
  routesByIndex: Map<number, ComputedEdgeRoute>;
  hoveredEdgeId: string | null;
  hoveredBundleId: string | null;
  version: number;
}

class WorkflowEdgeRouteStore {
  private snapshot: RouteStoreSnapshot = {
    routesById: new Map(),
    routesByIndex: new Map(),
    hoveredEdgeId: null,
    hoveredBundleId: null,
    version: 0,
  };
  private listeners = new Set<() => void>();
  public memory: RoutingStabilityMemory = new Map();

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  getSnapshot = () => this.snapshot;

  setRoutes(
    routesById: Map<string, ComputedEdgeRoute>,
    routesByIndex: Map<number, ComputedEdgeRoute>,
    nextMemory: RoutingStabilityMemory,
  ) {
    this.memory = nextMemory;
    this.snapshot = {
      ...this.snapshot,
      routesById,
      routesByIndex,
      version: this.snapshot.version + 1,
    };
    for (const listener of this.listeners) listener();
  }

  setHovered(edgeId: string | null, bundleId: string | null) {
    if (this.snapshot.hoveredEdgeId === edgeId && this.snapshot.hoveredBundleId === bundleId) {
      return;
    }
    this.snapshot = {
      ...this.snapshot,
      hoveredEdgeId: edgeId,
      hoveredBundleId: bundleId,
    };
    for (const listener of this.listeners) listener();
  }
}

const WorkflowEdgeRouteContext = createContext<WorkflowEdgeRouteStore | null>(null);

export function WorkflowEdgeRouteProvider({ children }: { children: React.ReactNode }) {
  const storeRef = useRef<WorkflowEdgeRouteStore | null>(null);
  if (!storeRef.current) {
    storeRef.current = new WorkflowEdgeRouteStore();
  }
  return (
    <WorkflowEdgeRouteContext.Provider value={storeRef.current}>
      {children}
    </WorkflowEdgeRouteContext.Provider>
  );
}

function resolveHandlePoint(
  node: InternalNode,
  kind: "source" | "target",
  handleId: string | null | undefined,
  fallbackBox: NodeObstacleBox,
): RoutePoint {
  const boundsList =
    kind === "source" ? node.internals.handleBounds?.source : node.internals.handleBounds?.target;
  const matched = boundsList
    ? (!handleId ? boundsList[0] : boundsList.find((h) => h.id === handleId)) ?? boundsList[0] ?? null
    : null;
  const posAbs = node.internals.positionAbsolute;

  if (matched) {
    const x = posAbs.x + matched.x;
    const y = posAbs.y + matched.y;
    const pos = matched.position ?? (kind === "source" ? Position.Right : Position.Left);
    if (pos === Position.Right) return { x: x + matched.width, y: y + matched.height / 2 };
    if (pos === Position.Left) return { x, y: y + matched.height / 2 };
    if (pos === Position.Top) return { x: x + matched.width / 2, y };
    return { x: x + matched.width / 2, y: y + matched.height };
  }

  // Deterministic fallback before first ResizeObserver / handle measurement settles
  if (kind === "source") {
    return { x: fallbackBox.x + fallbackBox.width, y: fallbackBox.y + 22 };
  }
  return { x: fallbackBox.x, y: fallbackBox.y + 22 };
}

const useIsomorphicLayoutEffect = typeof window !== "undefined" ? useLayoutEffect : useEffect;

/**
 * Mounted inside <ReactFlow>. Subscribes to a compact geometric signature of all live node
 * positions, measured dimensions, dynamic handleBounds, edge list, and zoom LOD transitions.
 * Pan/zoom within the same LOD produces an identical signature (0 recomputations), while every
 * drag frame, port change, or resize updates orthogonal routes synchronously before paint.
 */
export function WorkflowEdgeRouteSync({ dsl }: { dsl: WorkflowDSL | null }) {
  const store = useContext(WorkflowEdgeRouteContext);
  const rfStoreApi = useStoreApi();
  const rfEdges = useStore((s) => s.edges as Edge<FlowEdgeData>[]);
  const geometrySignature = useStore((s) => {
    const overviewFlag = (s.transform[2] || 1) < WORKFLOW_OVERVIEW_ZOOM_THRESHOLD ? 1 : 0;
    let sig = `${overviewFlag}:${s.edges.length}`;
    for (const [id, n] of s.nodeLookup) {
      const p = n.internals.positionAbsolute;
      const w = Math.round(n.measured?.width ?? 0);
      const h = Math.round(n.measured?.height ?? 0);
      const srcH = n.internals.handleBounds?.source;
      const tgtH = n.internals.handleBounds?.target;
      let hSig = "";
      if (srcH) {
        for (let i = 0; i < srcH.length; i++) {
          hSig += `${srcH[i].id ?? ""}@${Math.round(srcH[i].y)},`;
        }
      }
      if (tgtH && tgtH.length > 0) {
        hSig += `T@${Math.round(tgtH[0].y)}`;
      }
      sig += `|${id}:${Math.round(p.x)},${Math.round(p.y)},${w}x${h}[${hSig}]`;
    }
    return sig;
  });

  useIsomorphicLayoutEffect(() => {
    if (!store || !dsl) return;
    if (rfEdges.length === 0) {
      store.setRoutes(new Map(), new Map(), new Map());
      return;
    }

    const nodeLookup = rfStoreApi.getState().nodeLookup;
    const specById = new Map(dsl.nodes.map((n) => [n.id, n]));
    const obstacles: NodeObstacleBox[] = [];
    const boxById = new Map<string, NodeObstacleBox>();

    for (const [id, internal] of nodeLookup.entries()) {
      const spec = specById.get(id);
      const pos = internal.internals.positionAbsolute;
      const width = internal.measured?.width || WORKFLOW_NODE_TOKENS.widthPx;
      const height =
        internal.measured?.height || (spec ? estimateNodeHeight(dsl, spec) : 112);
      const box: NodeObstacleBox = {
        id,
        x: pos.x,
        y: pos.y,
        width,
        height,
        type: spec?.type,
      };
      obstacles.push(box);
      boxById.set(id, box);
    }

    const routable: RoutableEdgeInput[] = [];
    for (let i = 0; i < rfEdges.length; i++) {
      const e = rfEdges[i];
      const srcInternal = nodeLookup.get(e.source);
      const tgtInternal = nodeLookup.get(e.target);
      const srcBox = boxById.get(e.source);
      const tgtBox = boxById.get(e.target);
      if (!srcInternal || !tgtInternal || !srcBox || !tgtBox) continue;

      const sourcePoint = resolveHandlePoint(srcInternal, "source", e.sourceHandle, srcBox);
      const targetPoint = resolveHandlePoint(tgtInternal, "target", e.targetHandle, tgtBox);
      const edgeKind = e.data?.edgeKind ?? "normal";
      const pathRole = e.data?.pathRole ?? (edgeKind === "loop_back" ? "loop_back" : "trunk");

      routable.push({
        id: e.id,
        edgeIndex: typeof e.data?.edgeIndex === "number" ? e.data.edgeIndex : i,
        source: e.source,
        target: e.target,
        sourceHandle: e.sourceHandle ?? null,
        pathRole,
        edgeKind,
        sourcePoint,
        targetPoint,
      });
    }

    const result = computeGlobalEdgeRoutes(obstacles, routable, store.memory);
    store.setRoutes(result.routesById, result.routesByIndex, result.nextMemory);
  }, [store, dsl, rfStoreApi, rfEdges, geometrySignature]);

  return null;
}

const EMPTY_SNAPSHOT: RouteStoreSnapshot = {
  routesById: new Map(),
  routesByIndex: new Map(),
  hoveredEdgeId: null,
  hoveredBundleId: null,
  version: 0,
};

export function useEdgeRouteState(edgeId: string, edgeIndex?: number) {
  const store = useContext(WorkflowEdgeRouteContext);
  const snapshot = useSyncExternalStore(
    store ? store.subscribe : () => () => {},
    store ? store.getSnapshot : () => EMPTY_SNAPSHOT,
    () => EMPTY_SNAPSHOT,
  );
  const route =
    snapshot.routesById.get(edgeId) ??
    (typeof edgeIndex === "number" ? snapshot.routesByIndex.get(edgeIndex) : undefined) ??
    null;

  const setHovered = (hovered: boolean) => {
    if (!store) return;
    if (hovered) {
      store.setHovered(edgeId, route?.bundle?.bundleId ?? null);
    } else if (store.getSnapshot().hoveredEdgeId === edgeId) {
      store.setHovered(null, null);
    }
  };

  const bundleId = route?.bundle?.bundleId ?? null;
  const siblingInHoveredBundle = Boolean(
    bundleId && snapshot.hoveredBundleId === bundleId && snapshot.hoveredEdgeId && snapshot.hoveredEdgeId !== edgeId,
  );

  return { route, setHovered, siblingInHoveredBundle };
}
