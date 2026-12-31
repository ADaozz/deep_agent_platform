"use client";

import { BaseEdge, EdgeLabelRenderer, getBezierPath, useStore, type Edge, type EdgeProps } from "@xyflow/react";
import { Plus, Repeat, X } from "lucide-react";
import { memo, useCallback, useContext, useEffect, useId, useRef, useState } from "react";
import { WORKFLOW_OVERVIEW_ZOOM_THRESHOLD, WorkflowHighlightContext } from "./WorkflowNodeCard";
import { branchLabels, type Branch, type WorkflowEdgePathRole } from "./workflowGraph";
import { type WorkflowEdgeKind } from "@/lib/api";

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

/** Smooth cubic Bezier loop-back arch curving gracefully below source and target nodes. */
function buildLoopBezierPath(
  sourceX: number,
  sourceY: number,
  targetX: number,
  targetY: number,
  loopLane: number,
): { edgePath: string; labelX: number; labelY: number } {
  const dropY = Math.max(sourceY, targetY) + 104 + loopLane * 28;
  const spanX = Math.max(72, Math.abs(sourceX - targetX) * 0.25);
  const midX = (sourceX + targetX) / 2;
  const edgePath =
    `M ${sourceX} ${sourceY} ` +
    `C ${sourceX + spanX} ${sourceY}, ${sourceX + spanX} ${dropY}, ${midX} ${dropY} ` +
    `C ${targetX - spanX} ${dropY}, ${targetX - spanX} ${targetY}, ${targetX} ${targetY}`;
  return { edgePath, labelX: midX, labelY: dropY };
}

export const WorkflowDataEdge = memo(function WorkflowDataEdge(props: EdgeProps<Edge<FlowEdgeData>>) {
  const edgeData = props.data;
  const highlightSet = useContext(WorkflowHighlightContext);
  const isOverview = useStore((s) => (s.transform[2] || 1) < WORKFLOW_OVERVIEW_ZOOM_THRESHOLD);
  const rawUid = useId();
  const markerId = `wf-arrow-${rawUid.replace(/[^a-zA-Z0-9_-]/g, "")}`;

  const [hovered, setHovered] = useState(false);
  const leaveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const handleHoverEnter = useCallback(() => {
    if (leaveTimerRef.current) {
      clearTimeout(leaveTimerRef.current);
      leaveTimerRef.current = null;
    }
    setHovered(true);
  }, []);

  const handleHoverLeave = useCallback(() => {
    if (leaveTimerRef.current) clearTimeout(leaveTimerRef.current);
    leaveTimerRef.current = setTimeout(() => {
      leaveTimerRef.current = null;
      setHovered(false);
    }, 90);
  }, []);

  useEffect(
    () => () => {
      if (leaveTimerRef.current) clearTimeout(leaveTimerRef.current);
    },
    [],
  );

  const isLoopBack = edgeData?.edgeKind === "loop_back";
  const pathRole: WorkflowEdgePathRole = edgeData?.pathRole ?? (isLoopBack ? "loop_back" : "trunk");
  const loopLane = edgeData?.loopLane ?? 0;

  const edgeHighlighted = Boolean(
    highlightSet && edgeData && highlightSet.edgeIndices.has(edgeData.edgeIndex),
  );
  const edgeDimmed = Boolean(
    highlightSet && edgeData && !highlightSet.edgeIndices.has(edgeData.edgeIndex),
  );
  const isHighlighted = Boolean(edgeHighlighted || props.selected || hovered);
  const flowState = edgeData?.flowState ?? (isLoopBack ? "loop_back" : "idle");

  // Smooth Dify-style Bezier curves for all forward & branch edges; smooth underside arch for loop-back.
  let edgePath: string;
  let labelX: number;
  let labelY: number;

  if (isLoopBack) {
    const loop = buildLoopBezierPath(props.sourceX, props.sourceY, props.targetX, props.targetY, loopLane);
    edgePath = loop.edgePath;
    labelX = loop.labelX;
    labelY = loop.labelY;
  } else {
    const [bezierPath, bezierLabelX, bezierLabelY] = getBezierPath({
      sourceX: props.sourceX,
      sourceY: props.sourceY,
      sourcePosition: props.sourcePosition,
      targetX: props.targetX,
      targetY: props.targetY,
      targetPosition: props.targetPosition,
      curvature: 0.28,
    });
    edgePath = bezierPath;
    labelX = bezierLabelX;
    labelY = bezierLabelY;
  }

  // Neutral gray edges at rest; semantic colors for hover, selection, or active runtime tracing.
  const baseStroke = isHighlighted
    ? "#155EEF"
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
              : "var(--wf-edge-trunk)";

  const baseWidth = isOverview
    ? isHighlighted || flowState === "running"
      ? 2.6
      : 2.0
    : isHighlighted || flowState === "running"
      ? 2.2
      : 1.75;

  // Solid lines for ALL normal and branch edges (no dashed lines on branches/else/reject).
  const dashArray = isLoopBack ? "5 4" : undefined;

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
        data-testid={`wf-edge-${edgeData?.edgeIndex ?? props.id}`}
        data-routing-mode="bezier"
        data-path-role={pathRole}
        data-highlighted={isHighlighted ? "true" : "false"}
        data-dimmed={edgeDimmed ? "true" : "false"}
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
            markerWidth={isOverview ? 9.5 : 8}
            markerHeight={isOverview ? 7.5 : 6.5}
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
        <path
          d={edgePath}
          fill="none"
          stroke="transparent"
          strokeWidth={16}
          className="cursor-pointer"
          style={{ pointerEvents: "stroke" }}
        />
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
          {displayLabel && (isLoopBack || isHighlighted) &&
            (isLoopBack ? (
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
              </span>
            ))}
          {!edgeData?.readOnly && edgeData && (
            <div
              className={`flex items-center gap-0.5 transition-opacity duration-150 ease-out focus-within:opacity-100 motion-reduce:transition-none ${
                showControls
                  ? "opacity-100"
                  : "pointer-events-none opacity-0 group-hover/edge:pointer-events-auto group-hover/edge:opacity-100"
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
                  className="flex size-5 cursor-pointer items-center justify-center rounded-full border border-border bg-background text-muted-foreground shadow-xs transition-colors duration-150 ease-out hover:border-[#155EEF] hover:bg-[#155EEF] hover:text-white motion-reduce:transition-none"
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
