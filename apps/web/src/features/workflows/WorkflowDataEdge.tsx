"use client";

import { BaseEdge, EdgeLabelRenderer, getBezierPath, type Edge, type EdgeProps } from "@xyflow/react";
import { Plus, Repeat, X } from "lucide-react";
import { useContext } from "react";
import { WorkflowHighlightContext } from "./WorkflowNodeCard";
import { branchLabels, type Branch } from "./workflowGraph";
import { type WorkflowEdgeKind } from "@/lib/api";

export interface FlowEdgeData extends Record<string, unknown> {
  edgeIndex: number;
  branch?: Branch;
  branchLabel?: string;
  edgeKind?: WorkflowEdgeKind;
  maxIterations?: number;
  loopCondition?: string | null;
  flowState?: "idle" | "running" | "waiting" | "completed" | "failed" | "skipped" | "loop_back";
  highlighted?: boolean;
  dimmed?: boolean;
  readOnly?: boolean;
  onInsert?: (edgeIndex: number) => void;
  onRemove?: (edgeIndex: number) => void;
  onEditLoop?: (edgeIndex: number) => void;
}

export function WorkflowDataEdge(props: EdgeProps<Edge<FlowEdgeData>>) {
  const edgeData = props.data;
  const highlightSet = useContext(WorkflowHighlightContext);
  const isLoopBack = edgeData?.edgeKind === "loop_back";
  const [bezierPath, bezierX, bezierY] = getBezierPath({
    sourceX: props.sourceX,
    sourceY: props.sourceY,
    sourcePosition: props.sourcePosition,
    targetX: props.targetX,
    targetY: props.targetY,
    targetPosition: props.targetPosition,
    curvature: 0.35,
  });

  // Render bounded loop_back edges as a clean arching curve below the nodes so it never collides with forward edges.
  const arcDepth = Math.max(96, Math.abs(props.sourceX - props.targetX) * 0.28);
  const controlY = Math.max(props.sourceY, props.targetY) + arcDepth;
  const edgePath = isLoopBack
    ? `M ${props.sourceX} ${props.sourceY} C ${props.sourceX + 40} ${controlY}, ${props.targetX - 40} ${controlY}, ${props.targetX} ${props.targetY}`
    : bezierPath;
  const labelX = isLoopBack ? (props.sourceX + props.targetX) / 2 : bezierX;
  const labelY = isLoopBack ? controlY - 22 : bezierY;

  const edgeHighlighted = Boolean(
    highlightSet && edgeData && highlightSet.edgeIndices.has(edgeData.edgeIndex),
  );
  const edgeDimmed = Boolean(
    highlightSet && edgeData && !highlightSet.edgeIndices.has(edgeData.edgeIndex),
  );
  const isHighlighted = Boolean(edgeHighlighted || props.selected);
  const flowState = edgeData?.flowState ?? (isLoopBack ? "loop_back" : "idle");
  const edgeStyle = {
    ...props.style,
    ...(isHighlighted ? { stroke: "#6366f1", strokeWidth: 2.25 } : {}),
    ...(edgeDimmed ? { opacity: 0.2 } : {}),
  };
  const showFlowOverlay = !edgeDimmed && flowState !== "skipped";
  const flowStroke = isHighlighted
    ? "#818cf8"
    : isLoopBack
      ? "#a78bfa"
      : flowState === "running"
        ? "#818cf8"
        : flowState === "completed"
          ? "#34d399"
          : flowState === "waiting"
            ? "#fbbf24"
            : flowState === "failed"
              ? "#f87171"
              : "var(--wf-edge-flow-idle)";
  const flowSpeedClass =
    flowState === "running" || isHighlighted
      ? "wf-edge-flow-fast"
      : flowState === "completed" || flowState === "waiting" || isLoopBack
        ? "wf-edge-flow-medium"
        : "wf-edge-flow-calm";
  // Condition CASE labels already live inside the aligned CASE rows on the card;
  // only show explicit edge pill for loop_back or when selected/hovered.
  const displayLabel = isLoopBack
    ? `循环 · 最多 ${edgeData?.maxIterations ?? 3} 次${edgeData?.loopCondition ? " · 条件" : ""}`
    : edgeData?.branchLabel
      ? edgeData.branchLabel
      : edgeData?.branch
        ? (branchLabels[edgeData.branch] ?? edgeData.branch)
        : props.label
          ? String(props.label)
          : null;

  return (
    <>
      <BaseEdge
        id={props.id}
        path={edgePath}
        style={edgeStyle}
        markerEnd={props.markerEnd}
        interactionWidth={22}
      />
      {showFlowOverlay && (
        <path
          d={edgePath}
          fill="none"
          data-testid={`wf-edge-flow-${edgeData?.edgeIndex ?? props.id}`}
          className={`wf-edge-flow-overlay ${flowSpeedClass}`}
          style={{
            stroke: flowStroke,
            strokeWidth: isHighlighted || flowState === "running" ? 2.5 : 2,
            pointerEvents: "none",
          }}
        />
      )}
      <EdgeLabelRenderer>
        <div
          style={{
            position: "absolute",
            transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
            pointerEvents: "all",
          }}
          className={`nodrag nopan group/edge -m-2 flex items-center gap-1 p-2 transition-opacity ${
            edgeDimmed ? "opacity-25" : "opacity-100"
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
                className="inline-flex cursor-pointer items-center gap-1 rounded-full border border-violet-500/45 bg-violet-50 px-2 py-0.5 text-[10px] font-medium text-violet-700 shadow-2xs transition-colors hover:border-violet-500 hover:bg-violet-100 dark:bg-violet-950/90 dark:text-violet-300 dark:hover:bg-violet-900/90"
              >
                <Repeat className="size-2.5" />
                {displayLabel}
              </button>
            ) : (
              <span
                className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium shadow-2xs ${
                  isHighlighted
                    ? "border-indigo-500/40 bg-background/95 text-indigo-600 dark:text-indigo-300"
                    : "border-border bg-background/95 text-muted-foreground"
                }`}
              >
                {displayLabel}
              </span>
            )
          )}
          {!edgeData?.readOnly && edgeData && (
            <div
              className={`flex items-center gap-0.5 transition-opacity ${
                props.selected ? "opacity-100" : "opacity-0 group-hover/edge:opacity-100"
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
                  className="flex size-5 cursor-pointer items-center justify-center rounded-full border border-border bg-background text-muted-foreground shadow-xs hover:border-indigo-500 hover:bg-indigo-500 hover:text-white"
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
                className="flex size-5 cursor-pointer items-center justify-center rounded-full border border-border bg-background text-muted-foreground shadow-xs hover:border-destructive hover:bg-destructive hover:text-white"
              >
                <X className="size-3" />
              </button>
            </div>
          )}
        </div>
      </EdgeLabelRenderer>
    </>
  );
}
