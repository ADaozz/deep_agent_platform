import { useEffect, useRef } from "react";
import {
  getBezierPath,
  Panel,
  useViewport,
  useNodes,
  useEdges,
  Position,
  useNodesInitialized,
  useReactFlow,
  useStore,
} from "@xyflow/react";
import type { WorkflowNodeSpec } from "@/lib/api";

export const ADAPTIVE_FOCUS_MAX_ZOOM = 1.2;
export const ADAPTIVE_FOCUS_MIN_ZOOM = 0.4;
export const ADAPTIVE_FOCUS_DURATION_MS = 240;

export type ViewportControlMode = "fit" | "focus" | "manual";

export interface CanvasInsets {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

export interface EffectiveCanvasRect {
  left: number;
  top: number;
  width: number;
  height: number;
  centerX: number;
  centerY: number;
}

export interface NodeFlowBounds {
  x: number;
  y: number;
  width: number;
  height: number;
}

/**
 * Compute the unobstructed visible rectangle inside the React Flow container
 * after accounting for floating left AI panel, overlapping right inspector, top toolbar, and bottom controls.
 */
export function computeEffectiveCanvasRect(
  containerWidth: number,
  containerHeight: number,
  insets: Partial<CanvasInsets> = {},
): EffectiveCanvasRect {
  const safeW = Math.max(160, containerWidth);
  const safeH = Math.max(120, containerHeight);
  const maxHorizontalInset = Math.max(0, safeW - 160);
  const left = Math.min(Math.max(0, insets.left ?? 0), maxHorizontalInset);
  const right = Math.min(Math.max(0, insets.right ?? 0), Math.max(0, maxHorizontalInset - left));
  const maxVerticalInset = Math.max(0, safeH - 120);
  const top = Math.min(Math.max(0, insets.top ?? 58), maxVerticalInset);
  const bottom = Math.min(Math.max(0, insets.bottom ?? 40), Math.max(0, maxVerticalInset - top));
  const width = Math.max(160, safeW - left - right);
  const height = Math.max(120, safeH - top - bottom);
  return {
    left,
    top,
    width,
    height,
    centerX: left + width / 2,
    centerY: top + height / 2,
  };
}

/**
 * Calculate a smooth, context-preserving viewport `{ x, y, zoom }` that:
 * - Centers the selected node inside the actual unobstructed visible canvas rect (NOT raw container center).
 * - Scales zoom adaptively based on node rendered dimensions + surrounding context for adjacent nodes & edges.
 * - Caps automatic zoom at `maxZoom` (default 1.2 = 120%) without restricting manual user zooming.
 */
export function computeAdaptiveNodeFocusViewport(
  nodeRect: NodeFlowBounds,
  containerWidth: number,
  containerHeight: number,
  insets: Partial<CanvasInsets> = {},
  options: { maxZoom?: number; minZoom?: number } = {},
): { x: number; y: number; zoom: number; effective: EffectiveCanvasRect } {
  const maxZoom = options.maxZoom ?? ADAPTIVE_FOCUS_MAX_ZOOM;
  const minZoom = options.minZoom ?? ADAPTIVE_FOCUS_MIN_ZOOM;
  const effective = computeEffectiveCanvasRect(containerWidth, containerHeight, insets);

  const padX = Math.min(48, Math.max(16, effective.width * 0.055));
  const padY = Math.min(44, Math.max(16, effective.height * 0.06));
  const usableW = Math.max(120, effective.width - padX * 2);
  const usableH = Math.max(96, effective.height - padY * 2);

  const nw = Math.max(120, nodeRect.width);
  const nh = Math.max(64, nodeRect.height);

  // Keep focused node text crisp (~0.95x in tighter bands between AI panel and inspector)
  // while gently expanding surrounding context when more horizontal space is available.
  const spaciousness = Math.min(1, Math.max(0, (effective.width - 420) / 480));
  const contextFactorW = 1.52 + spaciousness * 0.85;
  const contextFactorH = 1.52 + spaciousness * 0.45;
  const contextSpanW = Math.max(nw * contextFactorW, nw + 130);
  const contextSpanH = Math.max(nh * contextFactorH, nh + 100);

  const fitNodeZoom = Math.min(usableW / nw, usableH / nh);
  const contextZoom = Math.min(usableW / contextSpanW, usableH / contextSpanH);
  const targetZoom = Math.min(fitNodeZoom, contextZoom);
  const zoom = Math.round(Math.min(maxZoom, Math.max(minZoom, targetZoom)) * 1000) / 1000;

  const nodeCenterX = nodeRect.x + nw / 2;
  const nodeCenterY = nodeRect.y + nh / 2;
  const x = Math.round(effective.centerX - nodeCenterX * zoom);
  const y = Math.round(effective.centerY - nodeCenterY * zoom);

  return { x, y, zoom, effective };
}

/**
 * Unified workflow viewport coordinator:
 * - Coordinates `fit` (initial load / explicit auto-layout / mode change), `focus` (Adaptive Node Focus),
 *   and `manual` (user pan/zoom) so viewport controllers never compete or jitter.
 * - Coalesces rapid container resize / panel toggle events into a single smooth 240ms transition.
 */
export function FitWorkflow({
  layoutKey,
  modeKey = "",
  leftInset = 0,
  rightInset = 0,
  topInset = 58,
  bottomInset = 40,
  viewportMode = "fit",
  focusedNodeId = null,
  focusSeq = 0,
  onProgrammaticMove,
}: {
  layoutKey: string;
  modeKey?: string;
  leftInset?: number;
  rightInset?: number;
  topInset?: number;
  bottomInset?: number;
  viewportMode?: ViewportControlMode;
  focusedNodeId?: string | null;
  focusSeq?: number;
  onProgrammaticMove?: (durationMs: number) => void;
}) {
  const flow = useReactFlow();
  const ready = useNodesInitialized();
  const width = useStore((state) => state.width);
  const height = useStore((state) => state.height);
  const previous = useRef({ layoutKey: "", modeKey: "" });
  const lastFocusApplied = useRef<{
    nodeId: string;
    seq: number;
    width: number;
    height: number;
    leftInset: number;
    rightInset: number;
  } | null>(null);

  // 1. Whole-graph FitWorkflow (initial load, auto-layout, or explicit fit-mode resize)
  useEffect(() => {
    if (!ready || !width || !height) return;
    const last = previous.current;
    const layoutChanged = last.layoutKey !== layoutKey;
    const modeChanged = last.modeKey !== "" && last.modeKey !== modeKey;
    if (!layoutChanged && !modeChanged) return;

    // Never fight active node focus or manual user pan/zoom unless an explicit layout reset occurred.
    if (!layoutChanged && viewportMode !== "fit") {
      previous.current = { layoutKey, modeKey };
      return;
    }

    const timer = window.setTimeout(() => {
      previous.current = { layoutKey, modeKey };
      const nodes = flow.getNodes();
      if (!nodes.length) return;
      const bounds = flow.getNodesBounds(nodes);
      const { x, y, zoom } = flow.getViewport();
      const left = bounds.x * zoom + x;
      const top = bounds.y * zoom + y;
      const maxInset = Math.max(0, Math.floor(width - 160));
      const clampedLeft = Math.min(Math.max(0, leftInset), maxInset);
      const clampedRight = Math.min(Math.max(0, rightInset), Math.max(0, maxInset - clampedLeft));
      const safeLeft = clampedLeft + 8;
      const safeRight = clampedRight + 8;
      const fits =
        left >= safeLeft &&
        top >= 50 &&
        left + bounds.width * zoom <= width - safeRight &&
        top + bounds.height * zoom <= height - 40;
      if (layoutChanged || (modeChanged && (!fits || zoom < 0.5))) {
        const padLeft = Math.min(clampedLeft + 24, Math.max(24, Math.floor(width - 140)));
        const padRight = Math.min(clampedRight + 24, Math.max(24, Math.floor(width - padLeft - 120)));
        const duration = layoutChanged && last.layoutKey === "" ? 0 : 220;
        onProgrammaticMove?.(duration);
        void flow.fitView({
          padding: { top: "60px", bottom: "54px", left: `${padLeft}px`, right: `${padRight}px` },
          maxZoom: 1.05,
          duration,
        });
      }
    }, 140);
    return () => window.clearTimeout(timer);
  }, [width, height, ready, flow, layoutKey, modeKey, leftInset, rightInset, viewportMode, onProgrammaticMove]);

  // 2. Adaptive Node Focus: smoothly pan & zoom selected node into the effective visible canvas area
  useEffect(() => {
    if (!ready || !width || !height) return;
    if (viewportMode !== "focus" || !focusedNodeId) {
      lastFocusApplied.current = null;
      return;
    }

    const prev = lastFocusApplied.current;
    const isSameSelectionAndGeometry =
      prev &&
      prev.nodeId === focusedNodeId &&
      prev.seq === focusSeq &&
      Math.abs(prev.width - width) < 2 &&
      Math.abs(prev.height - height) < 2 &&
      Math.abs(prev.leftInset - leftInset) < 2 &&
      Math.abs(prev.rightInset - rightInset) < 2;
    if (isSameSelectionAndGeometry) return;

    // Coalesce rapid layout transitions (e.g., node click opening right inspector, panel toggle, window resize)
    // into a single smooth animation without frame-by-frame jitter.
    const delayMs = prev && prev.nodeId === focusedNodeId && prev.seq === focusSeq ? 85 : 48;
    const timer = window.setTimeout(() => {
      const liveNode = flow.getNode(focusedNodeId);
      if (!liveNode) return;
      const nodeW = liveNode.measured?.width ?? 264;
      const nodeH = liveNode.measured?.height ?? 136;
      const target = computeAdaptiveNodeFocusViewport(
        { x: liveNode.position.x, y: liveNode.position.y, width: nodeW, height: nodeH },
        width,
        height,
        { left: leftInset, right: rightInset, top: topInset, bottom: bottomInset },
      );

      lastFocusApplied.current = {
        nodeId: focusedNodeId,
        seq: focusSeq,
        width,
        height,
        leftInset,
        rightInset,
      };

      const cur = flow.getViewport();
      if (
        Math.abs(cur.x - target.x) < 1.5 &&
        Math.abs(cur.y - target.y) < 1.5 &&
        Math.abs(cur.zoom - target.zoom) < 0.005
      ) {
        return;
      }

      onProgrammaticMove?.(ADAPTIVE_FOCUS_DURATION_MS);
      void flow.setViewport(
        { x: target.x, y: target.y, zoom: target.zoom },
        { duration: ADAPTIVE_FOCUS_DURATION_MS },
      );
    }, delayMs);

    return () => window.clearTimeout(timer);
  }, [
    ready,
    width,
    height,
    flow,
    viewportMode,
    focusedNodeId,
    focusSeq,
    leftInset,
    rightInset,
    topInset,
    bottomInset,
    onProgrammaticMove,
  ]);

  return null;
}

// Keep the graph readable even when most of the viewport is empty.
export function WorkflowOverview({
  colors,
  onUserInteract,
}: {
  colors: Record<string, string>;
  onUserInteract?: () => void;
}) {
  const flow = useReactFlow();
  const nodes = useNodes();
  const edges = useEdges();
  const { x, y, zoom } = useViewport();
  const width = useStore((state) => state.width);
  const height = useStore((state) => state.height);
  const bounds = flow.getNodesBounds(nodes);
  if (!bounds.width || !bounds.height) return null;
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const pan = (event: React.PointerEvent<SVGSVGElement>) => {
    const matrix = event.currentTarget.getScreenCTM();
    if (!matrix) return;
    onUserInteract?.();
    const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
    void flow.setCenter(point.x, point.y, { zoom });
  };
  return (
    <Panel
      position="bottom-right"
      className="react-flow__minimap select-none overflow-hidden rounded-xl border border-border !bg-background/95 shadow-sm"
    >
      <svg
        role="img"
        aria-label="工作流概览"
        className="block touch-none select-none cursor-crosshair"
        width={Math.min(310, width * 0.65)}
        height={Math.min(164, height * 0.28, Math.max(80, (310 * bounds.height) / bounds.width))}
        viewBox={`${bounds.x - 30} ${bounds.y - 30} ${bounds.width + 60} ${bounds.height + 60}`}
        onPointerDown={(event) => {
          event.preventDefault();
          event.currentTarget.setPointerCapture(event.pointerId);
          pan(event);
        }}
        onPointerMove={(event) => {
          if (event.currentTarget.hasPointerCapture(event.pointerId)) {
            event.preventDefault();
            pan(event);
          }
        }}
      >
        {edges.map((edge) => {
          const source = byId.get(edge.source);
          const target = byId.get(edge.target);
          if (!source || !target) return null;
          const edgeMeta = edge.data as { edgeKind?: string; pathRole?: string } | undefined;
          const isLoopBack = edgeMeta?.edgeKind === "loop_back";
          const pathRole = edgeMeta?.pathRole ?? (isLoopBack ? "loop_back" : "trunk");
          const isTrunk = pathRole === "trunk";
          const isFallback = pathRole === "fallback";
          const sw = source.measured?.width ?? 264;
          const sh = source.measured?.height ?? 108;
          const th = target.measured?.height ?? 108;
          const sx = source.position.x + sw;
          const sy = source.position.y + sh / 2;
          const tx = target.position.x;
          const ty = target.position.y + th / 2;
          const [path] = getBezierPath({
            sourceX: sx,
            sourceY: sy,
            targetX: tx,
            targetY: ty,
            sourcePosition: Position.Right,
            targetPosition: Position.Left,
          });
          return (
            <path
              key={edge.id}
              d={path}
              fill="none"
              vectorEffect="non-scaling-stroke"
              stroke={
                isLoopBack
                  ? "#8b5cf6"
                  : isTrunk
                    ? "var(--wf-edge-trunk)"
                    : "var(--wf-edge-branch)"
              }
              strokeWidth={isTrunk ? 2.2 : isLoopBack ? 1.7 : 1.5}
              strokeLinecap="round"
              strokeDasharray={isLoopBack ? "4 3" : isFallback ? "3 2.5" : undefined}
              opacity={isTrunk ? 0.96 : isLoopBack ? 0.92 : 0.85}
            />
          );
        })}
        {nodes.map((node) => {
          const spec = node.data.spec as WorkflowNodeSpec;
          const label = spec.title || spec.id;
          const color = colors[spec.type] ?? "#6366f1";
          const nw = node.measured?.width ?? 264;
          const nh = node.measured?.height ?? 108;
          return (
            <g
              key={node.id}
              transform={`translate(${node.position.x} ${node.position.y})`}
              onDoubleClick={() => {
                onUserInteract?.();
                void flow.setCenter(node.position.x + nw / 2, node.position.y + nh / 2, { zoom: 1, duration: 160 });
              }}
            >
              <title>{label}</title>
              <rect
                width={nw}
                height={nh}
                rx={16}
                className="fill-background"
                stroke={color}
                strokeWidth={node.selected ? 12 : 6}
              />
              <rect x={6} y={8} width={14} height={Math.max(24, nh - 16)} rx={6} fill={color} />
              <text
                x={nw / 2 + 6}
                y={nh / 2}
                dominantBaseline="central"
                textAnchor="middle"
                fontSize={34}
                className="pointer-events-none select-none fill-foreground"
              >
                {label.length > 5 ? label.slice(0, 4) + "…" : label}
              </text>
            </g>
          );
        })}
        <rect
          data-testid="workflow-minimap-viewport"
          x={-x / zoom}
          y={-y / zoom}
          width={width / zoom}
          height={height / zoom}
          rx={12}
          strokeWidth={1.75}
          vectorEffect="non-scaling-stroke"
          className="pointer-events-none fill-indigo-500/20 stroke-indigo-500/80 dark:fill-indigo-400/25 dark:stroke-indigo-400/85"
        />
      </svg>
    </Panel>
  );
}
