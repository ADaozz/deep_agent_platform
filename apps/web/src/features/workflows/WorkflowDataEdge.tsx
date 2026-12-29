"use client";

import { BaseEdge, EdgeLabelRenderer, useStore, type Edge, type EdgeProps } from "@xyflow/react";
import { Plus, Repeat, X } from "lucide-react";
import { memo, useCallback, useContext, useEffect, useId, useRef, useState } from "react";
import { WORKFLOW_OVERVIEW_ZOOM_THRESHOLD, WorkflowHighlightContext } from "./WorkflowNodeCard";
import { branchLabels, type Branch, type WorkflowEdgePathRole } from "./workflowGraph";
import { type WorkflowEdgeKind } from "@/lib/api";
import {
  buildRoundedOrthogonalPath,
  EDGE_ROUTING_CONFIG,
  simplifyOrthogonalPoints,
  type RoutePoint,
} from "./routing/workflowEdgeRouter";
import { useEdgeRouteState } from "./routing/WorkflowEdgeRouteContext";

export interface FlowEdgeData extends Record<string, unknown> {
  edgeIndex: number;
  branch?: Branch;
  branchLabel?: string;
  edgeKind?: WorkflowEdgeKind;
  pathRole?: WorkflowEdgePathRole;
  maxIterations?: number;
  loopCondition?: string | null;
  loopLane?: number;
  loopCount?: number;
  flowState?: "idle" | "running" | "waiting" | "completed" | "failed" | "skipped" | "loop_back";
  highlighted?: boolean;
  dimmed?: boolean;
  readOnly?: boolean;
  onInsert?: (edgeIndex: number) => void;
  onRemove?: (edgeIndex: number) => void;
  onEditLoop?: (edgeIndex: number) => void;
}

/** Clean orthogonal rounded fallback used only on initial pre-measurement frame or isolated unit tests. */
function buildImmediateOrthogonalFallback(
  sourceX: number,
  sourceY: number,
  targetX: number,
  targetY: number,
  isLoopBack: boolean,
  loopLane: number,
): { svgPath: string; labelPoint: RoutePoint } {
  const stub = EDGE_ROUTING_CONFIG.portStub;
  let pts: RoutePoint[];
  if (isLoopBack) {
    const dropY = Math.max(sourceY, targetY) + 96 + loopLane * 24;
    pts = simplifyOrthogonalPoints([
      { x: sourceX, y: sourceY },
      { x: sourceX + stub, y: sourceY },
      { x: sourceX + stub, y: dropY },
      { x: targetX - stub, y: dropY },
      { x: targetX - stub, y: targetY },
      { x: targetX, y: targetY },
    ]);
  } else if (targetX - sourceX > stub * 2) {
    const midX = Math.round((sourceX + targetX) / 2);
    pts = simplifyOrthogonalPoints([
      { x: sourceX, y: sourceY },
      { x: midX, y: sourceY },
      { x: midX, y: targetY },
      { x: targetX, y: targetY },
    ]);
  } else {
    const dropY = Math.max(sourceY, targetY) + 64;
    pts = simplifyOrthogonalPoints([
      { x: sourceX, y: sourceY },
      { x: sourceX + stub, y: sourceY },
      { x: sourceX + stub, y: dropY },
      { x: targetX - stub, y: dropY },
      { x: targetX - stub, y: targetY },
      { x: targetX, y: targetY },
    ]);
  }
  const midIdx = Math.floor((pts.length - 1) / 2);
  const a = pts[midIdx];
  const b = pts[midIdx + 1] ?? a;
  return {
    svgPath: buildRoundedOrthogonalPath(pts, EDGE_ROUTING_CONFIG.cornerRadius),
    labelPoint: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 },
  };
}

/**
 * Snap first/last endpoints to live React Flow sourceX/sourceY/targetX/targetY if handleBounds
 * lags by > 1.5px during a rapid resize or zoom LOD flip.
 */
function snapPointsIfNeeded(
  points: readonly RoutePoint[],
  sourceX: number,
  sourceY: number,
  targetX: number,
  targetY: number,
): RoutePoint[] | null {
  if (points.length < 2) return null;
  const first = points[0];
  const last = points[points.length - 1];
  const srcDrift = Math.hypot(first.x - sourceX, first.y - sourceY);
  const tgtDrift = Math.hypot(last.x - targetX, last.y - targetY);
  if (srcDrift <= 2 && tgtDrift <= 2) return null;

  const next = points.map((p) => ({ ...p }));
  next[0] = { x: sourceX, y: sourceY };
  if (next.length >= 2 && Math.abs(points[0].y - points[1].y) <= 1) {
    next[1].y = sourceY;
  }
  const n = next.length;
  next[n - 1] = { x: targetX, y: targetY };
  if (n >= 2 && Math.abs(points[n - 1].y - points[n - 2].y) <= 1) {
    next[n - 2].y = targetY;
  }
  return simplifyOrthogonalPoints(next);
}

export const WorkflowDataEdge = memo(function WorkflowDataEdge(props: EdgeProps<Edge<FlowEdgeData>>) {
  const edgeData = props.data;
  const highlightSet = useContext(WorkflowHighlightContext);
  const isOverview = useStore((s) => (s.transform[2] || 1) < WORKFLOW_OVERVIEW_ZOOM_THRESHOLD);
  const rawUid = useId();
  const markerId = `wf-arrow-${rawUid.replace(/[^a-zA-Z0-9_-]/g, "")}`;

  const { route, setHovered: setStoreHovered, siblingInHoveredBundle } = useEdgeRouteState(
    props.id,
    edgeData?.edgeIndex,
  );

  const [hovered, setHovered] = useState(false);
  const leaveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const handleHoverEnter = useCallback(() => {
    if (leaveTimerRef.current) {
      clearTimeout(leaveTimerRef.current);
      leaveTimerRef.current = null;
    }
    setHovered(true);
    setStoreHovered(true);
  }, [setStoreHovered]);

  const handleHoverLeave = useCallback(() => {
    if (leaveTimerRef.current) clearTimeout(leaveTimerRef.current);
    leaveTimerRef.current = setTimeout(() => {
      leaveTimerRef.current = null;
      setHovered(false);
      setStoreHovered(false);
    }, 90);
  }, [setStoreHovered]);

  useEffect(
    () => () => {
      if (leaveTimerRef.current) clearTimeout(leaveTimerRef.current);
      setStoreHovered(false);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  const isLoopBack = edgeData?.edgeKind === "loop_back";
  const pathRole: WorkflowEdgePathRole = edgeData?.pathRole ?? (isLoopBack ? "loop_back" : "trunk");
  const isTrunk = pathRole === "trunk";
  const isFallback = pathRole === "fallback";
  const loopLane = edgeData?.loopLane ?? 0;

  const edgeHighlighted = Boolean(
    highlightSet && edgeData && highlightSet.edgeIndices.has(edgeData.edgeIndex),
  );
  const edgeDimmedByFocus = Boolean(
    highlightSet && edgeData && !highlightSet.edgeIndices.has(edgeData.edgeIndex),
  );
  const isHighlighted = Boolean(edgeHighlighted || props.selected || hovered);
  const flowState = edgeData?.flowState ?? (isLoopBack ? "loop_back" : "idle");
  const isActiveRuntimePath =
    flowState === "running" || flowState === "waiting" || flowState === "completed" || flowState === "failed";

  // Peel out the individual source->target path when hovered, selected, or actively traced
  const useExpandedPath = Boolean(route?.bundle && (isHighlighted || isActiveRuntimePath));
  const edgeDimmed = edgeDimmedByFocus || (!isHighlighted && !isActiveRuntimePath && siblingInHoveredBundle);

  let edgePath: string;
  let labelX: number;
  let labelY: number;

  if (route) {
    const activePts = useExpandedPath ? route.expandedPoints : route.points;
    const snapped = snapPointsIfNeeded(activePts, props.sourceX, props.sourceY, props.targetX, props.targetY);
    edgePath = snapped
      ? buildRoundedOrthogonalPath(snapped, EDGE_ROUTING_CONFIG.cornerRadius)
      : useExpandedPath
        ? route.expandedSvgPath
        : route.svgPath;
    const lp = useExpandedPath ? route.expandedLabelPoint : route.labelPoint;
    labelX = lp.x;
    labelY = lp.y;
  } else {
    const fallback = buildImmediateOrthogonalFallback(
      props.sourceX,
      props.sourceY,
      props.targetX,
      props.targetY,
      isLoopBack,
      loopLane,
    );
    edgePath = fallback.svgPath;
    labelX = fallback.labelPoint.x;
    labelY = fallback.labelPoint.y;
  }

  // Neutral gray edges at rest; semantic colors strictly for selection, hover, or runtime path tracing.
  const baseStroke =
    isHighlighted
      ? "var(--foreground)"
      : flowState === "running"
        ? "#0ea5e9"
        : flowState === "waiting"
          ? "#d97706"
          : flowState === "failed"
            ? "#ef4444"
            : flowState === "completed"
              ? "#10b981"
              : flowState === "skipped"
                ? "var(--wf-edge-fallback)"
                : isLoopBack
                  ? "var(--wf-edge-branch)"
                  : isTrunk
                    ? "var(--wf-edge-trunk)"
                    : isFallback
                      ? "var(--wf-edge-fallback)"
                      : "var(--wf-edge-branch)";

  const baseWidth = isOverview
    ? isHighlighted || flowState === "running"
      ? 2.6
      : isTrunk
        ? 2.1
        : 1.5
    : isHighlighted || flowState === "running"
      ? 2.1
      : isTrunk
        ? 1.65
        : isLoopBack
          ? 1.4
          : 1.35;

  const dashArray = isLoopBack
    ? "5 4"
    : flowState === "skipped"
      ? "3 4"
      : isFallback
        ? "4 4"
        : undefined;

  const edgeStyle = {
    ...props.style,
    stroke: baseStroke,
    strokeWidth: baseWidth,
    strokeDasharray: dashArray,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
    ...(edgeDimmed ? { opacity: 0.2 } : flowState === "skipped" ? { opacity: 0.45 } : {}),
  };

  // Strictly animate ONLY edges actively transferring data during RUNNING execution.
  const showFlowOverlay = !edgeDimmed && flowState === "running";

  // Subtle visual junction dot where a bundled tributary joins its shared collector rail (purely visual).
  const showJunctionDot = Boolean(
    route?.bundle?.junctionPoint &&
      !useExpandedPath &&
      !edgeDimmed &&
      !isOverview,
  );

  const maxIterations = edgeData?.maxIterations ?? 3;
  const loopCount = edgeData?.loopCount;
  const loopLabelBase =
    typeof loopCount === "number" && loopCount > 0
      ? `循环 ${loopCount}/${maxIterations} 轮`
      : `最多 ${maxIterations} 轮`;

  const displayLabel = isLoopBack
    ? `${loopLabelBase}${edgeData?.loopCondition ? " · 条件" : ""}`
    : edgeData?.branchLabel
      ? edgeData.branchLabel
      : edgeData?.branch
        ? (branchLabels[edgeData.branch] ?? edgeData.branch)
        : props.label
          ? String(props.label)
          : null;

  const showControls = Boolean(props.selected || hovered);

  return (
    <>
      <g
        data-routing-mode="orthogonal"
        data-bundled={route?.bundle ? "true" : "false"}
        data-bundle-id={route?.bundle?.bundleId ?? undefined}
        data-corridor={route?.corridorSide ?? "direct"}
        data-path-role={pathRole}
        data-zoom-lod={isOverview ? "overview" : "detail"}
        onMouseEnter={handleHoverEnter}
        onMouseLeave={handleHoverLeave}
      >
        <defs>
          <marker
            id={markerId}
            viewBox="0 0 10 8"
            refX={9.2}
            refY={4}
            markerWidth={isOverview ? 10 : 8.5}
            markerHeight={isOverview ? 8 : 7}
            orient="auto"
            markerUnits="userSpaceOnUse"
          >
            <path
              d="M 1 1.2 L 8.2 4 L 1 6.8 L 2.6 4 Z"
              fill={baseStroke}
              fillOpacity={edgeDimmed ? 0.2 : flowState === "skipped" ? 0.45 : 1}
            />
          </marker>
        </defs>
        <BaseEdge
          id={props.id}
          path={edgePath}
          style={edgeStyle}
          markerEnd={props.markerEnd ?? `url(#${markerId})`}
          interactionWidth={18}
        />
        {/* Transparent wide hit target for smooth hover selection and individual bundle trace */}
        <path
          d={edgePath}
          fill="none"
          stroke="transparent"
          strokeWidth={16}
          className="cursor-pointer"
          style={{ pointerEvents: "stroke" }}
        />
        {showJunctionDot && route?.bundle?.junctionPoint && (
          <circle
            data-testid={`wf-edge-junction-${edgeData?.edgeIndex ?? props.id}`}
            cx={route.bundle.junctionPoint.x}
            cy={route.bundle.junctionPoint.y}
            r={2.4}
            fill={baseStroke}
            pointerEvents="none"
          />
        )}
        {showFlowOverlay && (
          <path
            d={edgePath}
            fill="none"
            data-testid={`wf-edge-flow-${edgeData?.edgeIndex ?? props.id}`}
            className="wf-edge-flow-overlay wf-edge-flow-transfer"
            style={{
              stroke: "#38bdf8",
              strokeWidth: isOverview ? 2.8 : 2.1,
              pointerEvents: "none",
            }}
          />
        )}
      </g>
      <EdgeLabelRenderer>
        <div
          onMouseEnter={handleHoverEnter}
          onMouseLeave={handleHoverLeave}
          style={{
            position: "absolute",
            transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
            pointerEvents: "all",
          }}
          className={`nodrag nopan group/edge -m-2 flex items-center gap-1 p-2 transition-opacity duration-150 ease-out motion-reduce:transition-none ${
            edgeDimmed ? "opacity-20" : "opacity-100"
          }`}
        >
          {displayLabel && (isLoopBack || isHighlighted) && (
            isLoopBack ? (
              <button
                type="button"
                data-testid={`wf-loop-edge-pill-${edgeData?.edgeIndex ?? props.id}`}
                title={
                  edgeData?.loopCondition
                    ? `点击配置循环规则（当前条件：${edgeData.loopCondition}）`
                    : "点击设置循环条件、最大次数与停滞熔断"
                }
                onClick={(e) => {
                  e.stopPropagation();
                  if (edgeData) edgeData.onEditLoop?.(edgeData.edgeIndex);
                }}
                className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-border bg-background/95 px-2 py-0.5 text-[10px] font-medium tabular-nums text-muted-foreground shadow-2xs transition-colors duration-150 ease-out hover:border-foreground/40 hover:text-foreground motion-reduce:transition-none"
              >
                <Repeat className="size-2.5 shrink-0" />
                {displayLabel}
              </button>
            ) : (
              <span
                className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[10px] font-medium shadow-2xs ${
                  isHighlighted
                    ? "border-foreground/35 bg-background/95 text-foreground"
                    : "border-border bg-background/95 text-muted-foreground"
                }`}
              >
                {displayLabel}
                {route?.bundle && isHighlighted && (
                  <span className="font-mono text-[9px] text-muted-foreground">
                    · {route.bundle.memberIndex + 1}/{route.bundle.memberCount}
                  </span>
                )}
              </span>
            )
          )}
          {!edgeData?.readOnly && edgeData && (
            <div
              className={`flex items-center gap-0.5 transition-opacity duration-150 ease-out focus-within:opacity-100 motion-reduce:transition-none ${
                showControls ? "opacity-100" : "pointer-events-none opacity-0 group-hover/edge:pointer-events-auto group-hover/edge:opacity-100"
              }`}
            >
              {!isLoopBack && (
                <button
                  type="button"
                  title="在此连线上插入节点"
                  aria-label={`在连线 ${edgeData.edgeIndex + 1} 上插入节点`}
                  onClick={(e) => {
                    e.stopPropagation();
                    edgeData.onInsert?.(edgeData.edgeIndex);
                  }}
                  className="flex size-5 cursor-pointer items-center justify-center rounded-full border border-border bg-background text-muted-foreground shadow-xs transition-colors duration-150 ease-out hover:border-foreground hover:bg-foreground hover:text-background motion-reduce:transition-none"
                >
                  <Plus className="size-3" />
                </button>
              )}
              <button
                type="button"
                title="断开此连线"
                aria-label={`断开连线 ${edgeData.edgeIndex + 1}`}
                onClick={(e) => {
                  e.stopPropagation();
                  edgeData.onRemove?.(edgeData.edgeIndex);
                }}
                className="flex size-5 cursor-pointer items-center justify-center rounded-full border border-border bg-background text-muted-foreground shadow-xs transition-colors duration-150 ease-out hover:border-destructive hover:bg-destructive hover:text-white motion-reduce:transition-none"
              >
                <X className="size-3" />
              </button>
            </div>
          )}
        </div>
      </EdgeLabelRenderer>
    </>
  );
});
