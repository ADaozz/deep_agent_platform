"use client";

import React, { useMemo } from "react";

import type { WorkflowDSL, WorkflowNodeRunItem, WorkflowRunStatus } from "@/lib/api";
import { cn } from "@/lib/utils";
import { computeMiniTopology, type MiniGraphEdge, type MiniGraphNode } from "./workflowMiniGraph";

export interface WorkflowMiniTopologyProps {
  dsl: WorkflowDSL | null | undefined;
  nodeRunMap?: ReadonlyMap<string, WorkflowNodeRunItem>;
  variant?: "card" | "sparkline";
  className?: string;
  onSelectNode?: (nodeId: string) => void;
}

function nodeStatusColors(status?: WorkflowRunStatus): {
  stroke: string;
  dot: string;
  textOpacity: string;
} {
  switch (status) {
    case "RUNNING":
      return {
        stroke: "stroke-foreground/70",
        dot: "fill-sky-500",
        textOpacity: "opacity-100",
      };
    case "COMPLETED":
      return {
        stroke: "stroke-emerald-500/60 dark:stroke-emerald-400/50",
        dot: "fill-emerald-500",
        textOpacity: "opacity-100",
      };
    case "WAITING_APPROVAL":
    case "WAITING_INPUT":
      return {
        stroke: "stroke-amber-500/70 dark:stroke-amber-400/65",
        dot: "fill-amber-500",
        textOpacity: "opacity-100",
      };
    case "FAILED":
      return {
        stroke: "stroke-destructive/75",
        dot: "fill-destructive",
        textOpacity: "opacity-100",
      };
    case "SKIPPED":
      return {
        stroke: "stroke-border/60",
        dot: "fill-muted-foreground/35",
        textOpacity: "opacity-45",
      };
    default:
      return {
        stroke: "stroke-border",
        dot: "fill-muted-foreground/45",
        textOpacity: "opacity-100",
      };
  }
}

function edgeStrokeClass(edge: MiniGraphEdge): string {
  if (edge.isLoopBack) return "stroke-amber-600/70 dark:stroke-amber-400/65";
  switch (edge.flowState) {
    case "running":
      return "stroke-sky-500 dark:stroke-sky-400";
    case "completed":
      return "stroke-emerald-600/65 dark:stroke-emerald-400/60";
    case "waiting":
      return "stroke-amber-500/75";
    case "failed":
      return "stroke-destructive/75";
    case "skipped":
      return "stroke-muted-foreground/25";
    default:
      return "stroke-muted-foreground/35";
  }
}

function buildEdgePath(
  src: MiniGraphNode,
  tgt: MiniGraphNode,
  edge: MiniGraphEdge,
  nodeWidth: number,
  nodeHeight: number,
  maxBottomY: number,
): string {
  if (edge.isLoopBack) {
    const sx = src.x + nodeWidth * 0.5;
    const sy = src.y + nodeHeight;
    const tx = tgt.x + nodeWidth * 0.5;
    const ty = tgt.y + nodeHeight;
    const archY = maxBottomY + 14 + edge.loopLane * 10;
    return `M ${sx} ${sy} C ${sx} ${archY}, ${tx} ${archY}, ${tx} ${ty}`;
  }
  const sx = src.x + nodeWidth;
  const sy = src.y + nodeHeight / 2;
  const tx = tgt.x;
  const ty = tgt.y + nodeHeight / 2;
  const dx = Math.max(12, Math.abs(tx - sx) * 0.45);
  return `M ${sx} ${sy} C ${sx + dx} ${sy}, ${tx - dx} ${ty}, ${tx} ${ty}`;
}

/**
 * Compact, truthful DAG topology preview derived directly from WorkflowDSL.
 * Preserves parallel lanes, conditional branches, merges, and loop-back return arcs.
 * Zero decorative loops — static-first with low-interference flow ONLY on actively transferring edges.
 */
export const WorkflowMiniTopology = React.memo(function WorkflowMiniTopology({
  dsl,
  nodeRunMap,
  variant = "card",
  className,
  onSelectNode,
}: WorkflowMiniTopologyProps) {
  const isSparkline = variant === "sparkline";

  const layout = useMemo(
    () =>
      computeMiniTopology(
        dsl,
        nodeRunMap,
        isSparkline
          ? { nodeWidth: 10, nodeHeight: 7, colGap: 10, rowGap: 5, padX: 3, padY: 3 }
          : { nodeWidth: 108, nodeHeight: 28, colGap: 30, rowGap: 10, padX: 8, padY: 8 },
      ),
    [dsl, nodeRunMap, isSparkline],
  );

  const nodeById = useMemo(
    () => new Map(layout.nodes.map((n) => [n.id, n])),
    [layout.nodes],
  );

  const maxBottomY = useMemo(
    () =>
      layout.nodes.reduce(
        (max, n) => Math.max(max, n.y + layout.nodeHeight),
        layout.nodeHeight,
      ),
    [layout.nodes, layout.nodeHeight],
  );

  if (layout.nodes.length === 0) return null;

  if (isSparkline) {
    const viewW = Math.max(36, layout.width);
    const viewH = Math.max(16, layout.height);
    const renderW = Math.min(96, Math.max(38, Math.round(viewW * 0.95)));
    const renderH = Math.min(28, Math.max(16, Math.round((renderW / viewW) * viewH)));

    return (
      <span
        data-testid="workflow-mini-sparkline"
        className={cn(
          "inline-flex h-6 w-[78px] shrink-0 items-center justify-center rounded border border-border/60 bg-muted/30 px-1.5",
          className,
        )}
        title={`${layout.summary.nodeCount} 个节点 · ${layout.summary.layerCount} 层${
          layout.summary.hasParallel ? ` · 并行` : ""
        }${layout.summary.conditionCount > 0 ? ` · 条件分支` : ""}${
          layout.summary.loopCount > 0 ? ` · 循环` : ""
        }`}
      >
        <svg
          width={renderW}
          height={renderH}
          viewBox={`0 0 ${viewW} ${viewH}`}
          fill="none"
          aria-hidden="true"
          className="overflow-visible"
        >
          {layout.edges.map((edge) => {
            const src = nodeById.get(edge.source);
            const tgt = nodeById.get(edge.target);
            if (!src || !tgt) return null;
            const d = buildEdgePath(
              src,
              tgt,
              edge,
              layout.nodeWidth,
              layout.nodeHeight,
              maxBottomY,
            );
            return (
              <path
                key={`${edge.source}-${edge.target}-${edge.index}`}
                d={d}
                strokeWidth={1.15}
                strokeDasharray={edge.isLoopBack ? "2 2" : undefined}
                className={edgeStrokeClass(edge)}
              />
            );
          })}
          {layout.nodes.map((node) => {
            const colors = nodeStatusColors(node.status);
            return (
              <rect
                key={node.id}
                x={node.x}
                y={node.y}
                width={layout.nodeWidth}
                height={layout.nodeHeight}
                rx={2}
                className={cn(
                  "fill-background stroke-[1.15]",
                  colors.stroke,
                )}
              />
            );
          })}
        </svg>
      </span>
    );
  }

  return (
    <div
      data-testid="workflow-mini-topology"
      data-layers={layout.summary.layerCount}
      data-has-parallel={layout.summary.hasParallel ? "true" : "false"}
      data-has-condition={layout.summary.conditionCount > 0 ? "true" : "false"}
      data-has-loop={layout.summary.loopCount > 0 ? "true" : "false"}
      className={cn(
        "relative w-full overflow-x-auto rounded-lg border border-border/70 bg-muted/25 px-1 py-1",
        className,
      )}
    >
      <svg
        width={layout.width}
        height={layout.height}
        viewBox={`0 0 ${layout.width} ${layout.height}`}
        fill="none"
        role="img"
        aria-label={`工作流拓扑图：${layout.summary.nodeCount} 个节点，${layout.summary.layerCount} 个层级`}
        className="block max-w-none"
      >
        {/* Forward & loop-back connectors */}
        {layout.edges.map((edge) => {
          const src = nodeById.get(edge.source);
          const tgt = nodeById.get(edge.target);
          if (!src || !tgt) return null;
          const d = buildEdgePath(
            src,
            tgt,
            edge,
            layout.nodeWidth,
            layout.nodeHeight,
            maxBottomY,
          );
          const isTransferring = edge.flowState === "running";
          const midX = (src.x + layout.nodeWidth + tgt.x) / 2;
          const midY = edge.isLoopBack
            ? maxBottomY + 11 + edge.loopLane * 10
            : (src.y + tgt.y + layout.nodeHeight) / 2 - 4;
          return (
            <g key={`${edge.source}-${edge.target}-${edge.index}`}>
              <path
                d={d}
                strokeWidth={edge.isLoopBack ? 1.2 : 1.3}
                strokeDasharray={edge.isLoopBack ? "3 3" : edge.flowState === "skipped" ? "2.5 2.5" : undefined}
                strokeLinecap="round"
                className={edgeStrokeClass(edge)}
              />
              {isTransferring && (
                <path
                  d={d}
                  strokeWidth={1.6}
                  strokeLinecap="round"
                  className="wf-edge-flow-overlay wf-edge-flow-transfer stroke-sky-500 dark:stroke-sky-400"
                />
              )}
              {edge.branchLabel && !edge.isLoopBack && (
                <text
                  x={midX}
                  y={midY}
                  textAnchor="middle"
                  className="fill-muted-foreground text-[8.5px] font-medium select-none"
                >
                  {edge.branchLabel.length > 5 ? `${edge.branchLabel.slice(0, 5)}…` : edge.branchLabel}
                </text>
              )}
            </g>
          );
        })}

        {/* Compact topology nodes */}
        {layout.nodes.map((node) => {
          const colors = nodeStatusColors(node.status);
          const isTruncated = node.title.length > 9;
          const displayTitle = isTruncated ? `${node.title.slice(0, 9)}…` : node.title;
          return (
            <g
              key={node.id}
              transform={`translate(${node.x}, ${node.y})`}
              aria-label={`${node.title}${node.attempt > 1 ? ` (第 ${node.attempt} 轮)` : ""}`}
              onClick={onSelectNode ? () => onSelectNode(node.id) : undefined}
              className={cn(
                colors.textOpacity,
                onSelectNode && "cursor-pointer",
              )}
            >
              <rect
                width={layout.nodeWidth}
                height={layout.nodeHeight}
                rx={6}
                className={cn(
                  "fill-card transition-colors duration-150",
                  colors.stroke,
                )}
                strokeWidth={node.status === "RUNNING" ? 1.5 : 1}
              />
              <circle
                cx={10}
                cy={layout.nodeHeight / 2}
                r={2.75}
                className={colors.dot}
              />
              <text
                x={18}
                y={layout.nodeHeight / 2 + 3.5}
                className="fill-foreground text-[10.5px] font-medium select-none"
              >
                {displayTitle}
              </text>
              {node.attempt > 1 && (
                <text
                  x={layout.nodeWidth - 6}
                  y={layout.nodeHeight / 2 + 3}
                  textAnchor="end"
                  className="fill-muted-foreground font-mono text-[8.5px] select-none"
                >
                  ×{node.attempt}
                </text>
              )}
            </g>
          );
        })}
      </svg>

      {/* Accessible full titles ONLY for truncated labels (avoids duplicate text nodes for short titles) */}
      {layout.nodes.some((node) => node.title.length > 9) && (
        <ul className="sr-only">
          {layout.nodes
            .filter((node) => node.title.length > 9)
            .map((node) => (
              <li key={node.id}>{node.title}</li>
            ))}
        </ul>
      )}
    </div>
  );
});
