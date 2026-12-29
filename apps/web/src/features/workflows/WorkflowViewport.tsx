import { memo, useCallback, useEffect, useMemo, useRef } from "react";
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
  type Edge,
  type Node,
} from "@xyflow/react";
import type { WorkflowNodeRunItem, WorkflowNodeSpec, WorkflowRunStatus } from "@/lib/api";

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
 * - Coordinates `fit` (initial load / explicit auto-layout / mode or overlay inset change), `focus` (Adaptive Node Focus),
 *   and `manual` (user pan/zoom) so viewport controllers never compete or jitter.
 * - Honors topInset (e.g. live execution banner) & leftInset (floating AI panel) so auto-fitting never hides nodes.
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
  const previous = useRef({
    layoutKey: "",
    modeKey: "",
    leftInset: -1,
    rightInset: -1,
    topInset: -1,
    bottomInset: -1,
  });
  const lastFocusApplied = useRef<{
    nodeId: string;
    seq: number;
    width: number;
    height: number;
    leftInset: number;
    rightInset: number;
    topInset: number;
    bottomInset: number;
  } | null>(null);

  // 1. Whole-graph FitWorkflow (initial load, auto-layout, mode change, or fit-mode inset change)
  useEffect(() => {
    if (!ready || !width || !height) return;
    const last = previous.current;
    const layoutChanged = last.layoutKey !== layoutKey;
    const modeChanged = last.modeKey !== "" && last.modeKey !== modeKey;
    const leftInsetChanged = last.layoutKey !== "" && Math.abs(last.leftInset - leftInset) >= 2;
    const otherInsetsChanged =
      last.layoutKey !== "" &&
      (Math.abs(last.rightInset - rightInset) >= 2 ||
        Math.abs(last.topInset - topInset) >= 2 ||
        Math.abs(last.bottomInset - bottomInset) >= 2);
    const insetsChanged = leftInsetChanged || otherInsetsChanged;

    if (!layoutChanged && !modeChanged && !insetsChanged) return;

    // Never fight active node focus or manual user pan/zoom unless an explicit layout reset occurred.
    if (!layoutChanged && viewportMode !== "fit") {
      previous.current = { layoutKey, modeKey, leftInset, rightInset, topInset, bottomInset };
      return;
    }

    const isInitialFit = layoutChanged && last.layoutKey === "";

    const timer = window.setTimeout(() => {
      previous.current = { layoutKey, modeKey, leftInset, rightInset, topInset, bottomInset };
      const nodes = flow.getNodes();
      if (!nodes.length) return;
      const bounds = flow.getNodesBounds(nodes);
      const { x, y, zoom } = flow.getViewport();
      const left = bounds.x * zoom + x;
      const top = bounds.y * zoom + y;

      const maxHInset = Math.max(0, Math.floor(width - 160));
      const clampedLeft = Math.min(Math.max(0, leftInset), maxHInset);
      const clampedRight = Math.min(Math.max(0, rightInset), Math.max(0, maxHInset - clampedLeft));
      const maxVInset = Math.max(0, Math.floor(height - 120));
      const clampedTop = Math.min(Math.max(0, topInset), maxVInset);
      const clampedBottom = Math.min(Math.max(0, bottomInset), Math.max(0, maxVInset - clampedTop));

      const safeLeft = clampedLeft + 8;
      const safeRight = clampedRight + 8;
      const safeTop = clampedTop + 8;
      const safeBottom = clampedBottom + 8;

      const fits =
        left >= safeLeft &&
        top >= safeTop &&
        left + bounds.width * zoom <= width - safeRight &&
        top + bounds.height * zoom <= height - safeBottom;

      if (layoutChanged || leftInsetChanged || ((modeChanged || otherInsetsChanged) && (!fits || zoom < 0.5))) {
        const padLeft = Math.min(clampedLeft + 24, Math.max(24, Math.floor(width - 140)));
        const padRight = Math.min(clampedRight + 24, Math.max(24, Math.floor(width - padLeft - 120)));
        const padTop = Math.min(clampedTop + 12, Math.max(24, Math.floor(height - 120)));
        const padBottom = Math.min(clampedBottom + 14, Math.max(24, Math.floor(height - padTop - 96)));
        const duration = isInitialFit ? 0 : 220;
        onProgrammaticMove?.(duration);
        void flow.fitView({
          padding: {
            top: `${padTop}px`,
            bottom: `${padBottom}px`,
            left: `${padLeft}px`,
            right: `${padRight}px`,
          },
          maxZoom: 1.05,
          duration,
        });
      }
    }, 140);
    return () => window.clearTimeout(timer);
  }, [
    width,
    height,
    ready,
    flow,
    layoutKey,
    modeKey,
    leftInset,
    rightInset,
    topInset,
    bottomInset,
    viewportMode,
    onProgrammaticMove,
  ]);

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
      Math.abs(prev.rightInset - rightInset) < 2 &&
      Math.abs(prev.topInset - topInset) < 2 &&
      Math.abs(prev.bottomInset - bottomInset) < 2;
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
        topInset,
        bottomInset,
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

function minimapStatusDotColor(status: WorkflowRunStatus | undefined): string | null {
  switch (status) {
    case "RUNNING":
      return "#0ea5e9";
    case "COMPLETED":
      return "#10b981";
    case "FAILED":
      return "#ef4444";
    case "WAITING_APPROVAL":
    case "WAITING_INPUT":
      return "#f59e0b";
    case "CANCELLED":
    case "CANCELLING":
      return "#fb7185";
    default:
      return null;
  }
}

interface MinimapGraphProps {
  nodes: Node[];
  edges: Edge[];
  colors: Record<string, string>;
  nodeRunMap?: ReadonlyMap<string, WorkflowNodeRunItem>;
  scale: number;
  onFocusNode: (cx: number, cy: number) => void;
}

/**
 * Memoized static minimap graph layer: computes node rects, execution status dots, and edge paths
 * (including clean downward arches for loop_back edges). Never subscribes to useViewport().
 */
const MemoizedMinimapGraph = memo(function MemoizedMinimapGraph({
  nodes,
  edges,
  colors,
  nodeRunMap,
  scale,
  onFocusNode,
}: MinimapGraphProps) {
  const byId = useMemo(() => new Map(nodes.map((node) => [node.id, node])), [nodes]);

  const renderedEdges = useMemo(() => {
    return edges.map((edge) => {
      const source = byId.get(edge.source);
      const target = byId.get(edge.target);
      if (!source || !target) return null;
      const edgeMeta = edge.data as
        | { edgeKind?: string; pathRole?: string; loopLane?: number }
        | undefined;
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

      let path: string;
      if (isLoopBack) {
        const loopLane = typeof edgeMeta?.loopLane === "number" ? edgeMeta.loopLane : 0;
        const arcDepth = Math.max(96, Math.abs(sx - tx) * 0.28) + loopLane * 34;
        const controlY = Math.max(sy, ty) + arcDepth;
        path = `M ${sx} ${sy} C ${sx + 40} ${controlY}, ${tx - 40} ${controlY}, ${tx} ${ty}`;
      } else {
        [path] = getBezierPath({
          sourceX: sx,
          sourceY: sy,
          targetX: tx,
          targetY: ty,
          sourcePosition: Position.Right,
          targetPosition: Position.Left,
        });
      }

      return {
        id: edge.id,
        path,
        isLoopBack,
        isTrunk,
        isFallback,
      };
    });
  }, [byId, edges]);

  // Adaptive font size derived from actual minimap scale so labels stay legible on small & large graphs.
  const desiredScreenFontPx = 9.5;
  const rawFontSize = scale > 0 ? desiredScreenFontPx / scale : 34;

  return (
    <>
      {renderedEdges.map((item) => {
        if (!item) return null;
        return (
          <path
            key={item.id}
            d={item.path}
            fill="none"
            vectorEffect="non-scaling-stroke"
            stroke={
              item.isLoopBack
                ? "#d97706"
                : item.isTrunk
                  ? "var(--wf-edge-trunk)"
                  : "var(--wf-edge-branch)"
            }
            strokeWidth={item.isTrunk ? 2.2 : item.isLoopBack ? 1.7 : 1.5}
            strokeLinecap="round"
            strokeDasharray={item.isLoopBack ? "4 3" : item.isFallback ? "3 2.5" : undefined}
            opacity={item.isTrunk ? 0.96 : item.isLoopBack ? 0.92 : 0.85}
          />
        );
      })}
      {nodes.map((node) => {
        const spec = node.data.spec as WorkflowNodeSpec;
        const label = spec.title || spec.id;
        const color = colors[spec.type] ?? "#6366f1";
        const nw = node.measured?.width ?? 264;
        const nh = node.measured?.height ?? 108;
        const nodeRun =
          nodeRunMap?.get(node.id) ??
          (node.data as { nodeRun?: WorkflowNodeRunItem } | undefined)?.nodeRun;
        const statusDot = minimapStatusDotColor(nodeRun?.status);
        const isSkipped = nodeRun?.status === "SKIPPED";
        const screenNodeH = nh * scale;
        const showLabel = screenNodeH >= 12;
        const adaptiveFontSize = Math.round(Math.min(nh * 0.44, Math.max(24, rawFontSize)));
        const maxChars = adaptiveFontSize >= 42 ? 4 : 5;
        const dotRadius = Math.min(18, Math.max(12, nh * 0.14));

        return (
          <g
            key={node.id}
            opacity={isSkipped ? 0.5 : 1}
            transform={`translate(${node.position.x} ${node.position.y})`}
            onDoubleClick={() => onFocusNode(node.position.x + nw / 2, node.position.y + nh / 2)}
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
            {showLabel && (
              <text
                x={nw / 2 + 6}
                y={nh / 2}
                dominantBaseline="central"
                textAnchor="middle"
                fontSize={adaptiveFontSize}
                className="pointer-events-none select-none fill-foreground"
              >
                {label.length > maxChars ? `${label.slice(0, maxChars - 1)}…` : label}
              </text>
            )}
            {statusDot && (
              <circle
                data-testid={`workflow-minimap-status-${node.id}`}
                cx={nw - dotRadius - 8}
                cy={dotRadius + 8}
                r={dotRadius}
                fill={statusDot}
                strokeWidth={4}
                className="pointer-events-none stroke-background"
              />
            )}
          </g>
        );
      })}
    </>
  );
});

/**
 * Isolated leaf viewport indicator: the ONLY minimap component subscribed to useViewport(),
 * keeping 60fps pan/zoom completely decoupled from the node/edge graph layer.
 */
function MinimapViewportIndicator({ width, height }: { width: number; height: number }) {
  const { x, y, zoom } = useViewport();
  const safeZoom = zoom || 1;
  return (
    <rect
      data-testid="workflow-minimap-viewport"
      x={-x / safeZoom}
      y={-y / safeZoom}
      width={width / safeZoom}
      height={height / safeZoom}
      rx={12}
      strokeWidth={1.75}
      vectorEffect="non-scaling-stroke"
      className="pointer-events-none fill-foreground/[0.08] stroke-foreground/45 dark:fill-foreground/[0.11] dark:stroke-foreground/50"
    />
  );
}

// Keep the graph readable even when most of the viewport is empty.
export function WorkflowOverview({
  colors,
  nodeRunMap,
  onUserInteract,
}: {
  colors: Record<string, string>;
  nodeRunMap?: ReadonlyMap<string, WorkflowNodeRunItem>;
  onUserInteract?: () => void;
}) {
  const flow = useReactFlow();
  const nodes = useNodes();
  const edges = useEdges();
  const width = useStore((state) => state.width);
  const height = useStore((state) => state.height);

  const bounds = useMemo(() => {
    const raw = flow.getNodesBounds(nodes);
    if (!raw.width || !raw.height) return raw;
    const byId = new Map(nodes.map((node) => [node.id, node]));
    let maxBottom = raw.y + raw.height;
    for (const edge of edges) {
      const edgeMeta = edge.data as { edgeKind?: string; loopLane?: number } | undefined;
      if (edgeMeta?.edgeKind !== "loop_back") continue;
      const source = byId.get(edge.source);
      const target = byId.get(edge.target);
      if (!source || !target) continue;
      const sw = source.measured?.width ?? 264;
      const sh = source.measured?.height ?? 108;
      const th = target.measured?.height ?? 108;
      const sx = source.position.x + sw;
      const sy = source.position.y + sh / 2;
      const tx = target.position.x;
      const ty = target.position.y + th / 2;
      const loopLane = typeof edgeMeta.loopLane === "number" ? edgeMeta.loopLane : 0;
      const arcDepth = Math.max(96, Math.abs(sx - tx) * 0.28) + loopLane * 34;
      const controlY = Math.max(sy, ty) + arcDepth;
      const archApexY = 0.125 * (sy + ty) + 0.75 * controlY + 12;
      if (archApexY > maxBottom) maxBottom = archApexY;
    }
    return {
      x: raw.x,
      y: raw.y,
      width: raw.width,
      height: Math.max(raw.height, maxBottom - raw.y),
    };
  }, [flow, nodes, edges]);

  const handleFocusNode = useCallback(
    (cx: number, cy: number) => {
      onUserInteract?.();
      void flow.setCenter(cx, cy, { zoom: 1, duration: 160 });
    },
    [flow, onUserInteract],
  );

  if (!bounds.width || !bounds.height) return null;

  const vbWidth = bounds.width + 60;
  const vbHeight = bounds.height + 60;
  const svgWidth = Math.min(310, Math.max(120, width * 0.65));
  const svgHeight = Math.min(164, Math.max(80, height * 0.28), Math.max(80, (svgWidth * vbHeight) / vbWidth));
  const scale = Math.min(svgWidth / vbWidth, svgHeight / vbHeight);

  const pan = (event: React.PointerEvent<SVGSVGElement>) => {
    const matrix = event.currentTarget.getScreenCTM();
    if (!matrix) return;
    onUserInteract?.();
    const point = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse());
    void flow.setCenter(point.x, point.y, { zoom: flow.getViewport().zoom });
  };

  return (
    <Panel
      position="bottom-right"
      className="react-flow__minimap !mr-16 select-none overflow-hidden rounded-xl border border-border !bg-card/95 shadow-sm"
    >
      <svg
        role="img"
        aria-label="工作流概览"
        className="block cursor-crosshair touch-none select-none"
        width={svgWidth}
        height={svgHeight}
        viewBox={`${bounds.x - 30} ${bounds.y - 30} ${vbWidth} ${vbHeight}`}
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
        <MemoizedMinimapGraph
          nodes={nodes}
          edges={edges}
          colors={colors}
          nodeRunMap={nodeRunMap}
          scale={scale}
          onFocusNode={handleFocusNode}
        />
        <MinimapViewportIndicator width={width} height={height} />
      </svg>
    </Panel>
  );
}
