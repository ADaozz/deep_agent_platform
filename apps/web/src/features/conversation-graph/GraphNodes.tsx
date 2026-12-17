"use client";

import {
  BaseEdge,
  Handle,
  Position,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import {
  Archive,
  ChevronDown,
  GitBranch,
  GitFork,
  Layers,
  Link2,
  Loader2,
  Sparkles,
} from "lucide-react";
import React, { createContext, memo, useContext } from "react";

import { cn } from "@/lib/utils";
import type {
  EndpointGraphNodeData,
  LineageEdgeData,
  MessageGraphNodeData,
  SegmentGraphNodeData,
} from "./graphModel";

export interface GraphInteractionContextValue {
  selectedNodeId: string | null;
  activeSearchMatchId: string | null;
  onExpandSegment: (segmentId: string) => void;
}

export const GraphInteractionContext = createContext<GraphInteractionContextValue>({
  selectedNodeId: null,
  activeSearchMatchId: null,
  onExpandSegment: () => {},
});

const INVISIBLE_HANDLE = "!pointer-events-none !size-1.5 !border-0 !bg-transparent !opacity-0";

export const MessageNodeCard = memo(function MessageNodeCard({
  id,
  data,
}: NodeProps<Node<MessageGraphNodeData>>) {
  const { selectedNodeId, activeSearchMatchId } = useContext(GraphInteractionContext);
  const isSelected = selectedNodeId === id;
  const isFocusedMatch = activeSearchMatchId === id;

  const roleDot =
    data.role === "user"
      ? "bg-sky-500/80 dark:bg-sky-400/85"
      : data.role === "assistant"
        ? "bg-emerald-500/80 dark:bg-emerald-400/85"
        : "bg-indigo-500/85 dark:bg-indigo-400/90";

  return (
    <div
      data-testid={`graph-node-${id}`}
      data-node-kind="message"
      data-active-path={data.isActivePath ? "true" : "false"}
      data-fork-point={data.isForkPoint ? "true" : "false"}
      data-reference-node={data.isReferenceNode ? "true" : "false"}
      className={cn(
        "group relative flex h-full w-full cursor-pointer flex-col justify-between overflow-hidden rounded-xl border px-3 py-2 text-left transition-[opacity,border-color,box-shadow,background-color] duration-150",
        data.isReferenceNode
          ? "border-dashed border-indigo-500/55 bg-indigo-500/[0.05] dark:border-indigo-400/55 dark:bg-indigo-400/[0.07]"
          : data.isForkPoint
            ? data.isActivePath
              ? "border-violet-500/60 bg-[var(--wf-node-bg)] dark:border-violet-400/60"
              : "border-foreground/22 bg-[var(--wf-node-bg)]"
            : data.isActivePath
              ? "border-violet-500/45 bg-[var(--wf-node-bg)] dark:border-violet-400/45"
              : "border-[var(--wf-node-border)] bg-[var(--wf-node-bg)]",
        !data.isActivePath && !isSelected && !data.isSearchMatch && "opacity-55 hover:opacity-95",
        isSelected && "opacity-100 ring-2 ring-violet-500/75 dark:ring-violet-400/80",
        !isSelected && data.isSearchMatch && "opacity-100 ring-2 ring-amber-500/70 dark:ring-amber-400/75",
        isFocusedMatch && "ring-2 ring-amber-500 dark:ring-amber-300",
      )}
      style={{ boxShadow: "var(--wf-node-shadow)" }}
    >
      {/* Active lineage left hairline indicator */}
      {data.isActivePath && (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-2 left-0 w-[2.5px] rounded-r-full bg-violet-500/85 dark:bg-violet-400/90"
        />
      )}

      <Handle type="target" position={Position.Top} className={INVISIBLE_HANDLE} isConnectable={false} />

      <div className="flex items-center justify-between gap-1.5">
        <div className="flex min-w-0 items-center gap-1.5">
          <span aria-hidden="true" className={cn("size-1.5 shrink-0 rounded-full", roleDot)} />
          <span className="truncate text-[11px] font-medium text-foreground/75">{data.roleLabel}</span>
          {data.isRoot && (
            <span className="shrink-0 rounded bg-foreground/[0.06] px-1 py-0.25 text-[9.5px] text-muted-foreground">
              起点
            </span>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {data.isForkPoint && (
            <span className="inline-flex items-center gap-0.5 rounded-full bg-violet-500/12 px-1.5 py-0.25 text-[9.5px] font-medium text-violet-700 dark:bg-violet-400/15 dark:text-violet-300">
              <GitFork className="size-2.5" />
              分叉{data.forkedBranchIds.length > 0 ? ` · ${data.forkedBranchIds.length}` : ""}
            </span>
          )}
          {data.isReferenceNode && (
            <span className="inline-flex items-center gap-0.5 rounded-full bg-indigo-500/12 px-1.5 py-0.25 text-[9.5px] font-medium text-indigo-700 dark:bg-indigo-400/15 dark:text-indigo-300">
              <Link2 className="size-2.5" />
              引用{data.referenceCount > 0 ? ` ${data.referenceCount}` : ""}
            </span>
          )}
          {data.timeLabel && (
            <span className="text-[10px] tabular-nums text-muted-foreground/75">{data.timeLabel}</span>
          )}
        </div>
      </div>

      <p className="mt-1 line-clamp-2 text-[12px] leading-[1.35] text-foreground/90 [overflow-wrap:anywhere]">
        {data.preview}
      </p>

      <Handle type="source" position={Position.Bottom} className={INVISIBLE_HANDLE} isConnectable={false} />
    </div>
  );
});

export const BranchEndpointNodeCard = memo(function BranchEndpointNodeCard({
  id,
  data,
}: NodeProps<Node<EndpointGraphNodeData>>) {
  const { selectedNodeId, activeSearchMatchId } = useContext(GraphInteractionContext);
  const isSelected = selectedNodeId === id;
  const isFocusedMatch = activeSearchMatchId === id;

  return (
    <div
      data-testid={`graph-endpoint-${data.branch}`}
      data-node-kind="endpoint"
      data-current-branch={data.isCurrent ? "true" : "false"}
      data-archived={data.archived ? "true" : "false"}
      className={cn(
        "group relative flex h-full w-full cursor-pointer flex-col justify-between overflow-hidden rounded-2xl border px-3.5 py-2.5 text-left transition-[opacity,border-color,box-shadow,background-color] duration-150",
        data.isCurrent
          ? "border-violet-500/70 bg-violet-500/[0.09] dark:border-violet-400/75 dark:bg-violet-400/[0.12]"
          : data.archived
            ? "border-[var(--wf-node-border)] bg-muted/50 opacity-60 hover:opacity-95"
            : "border-foreground/20 bg-[var(--wf-node-bg)] opacity-80 hover:opacity-100",
        isSelected && "opacity-100 ring-2 ring-violet-500/80 dark:ring-violet-400/85",
        !isSelected && data.isSearchMatch && "opacity-100 ring-2 ring-amber-500/75",
        isFocusedMatch && "ring-2 ring-amber-500 dark:ring-amber-300",
      )}
      style={{ boxShadow: "var(--wf-node-shadow)" }}
    >
      <Handle type="target" position={Position.Top} className={INVISIBLE_HANDLE} isConnectable={false} />

      <div className="flex items-center justify-between gap-1.5">
        <div className="flex min-w-0 items-center gap-1.5">
          <GitBranch
            className={cn(
              "size-3.5 shrink-0",
              data.isCurrent
                ? "text-violet-600 dark:text-violet-300"
                : data.archived
                  ? "text-muted-foreground/70"
                  : "text-foreground/70",
            )}
          />
          <span
            title={data.branchName}
            className={cn(
              "truncate text-[13px] font-semibold",
              data.isCurrent ? "text-foreground" : "text-foreground/90",
            )}
          >
            {data.branchName}
          </span>
        </div>

        {/* Lifecycle status badges — strictly separate from runtime status below */}
        <div className="flex shrink-0 items-center gap-1">
          {data.isCurrent && (
            <span className="inline-flex items-center gap-0.5 rounded-full bg-violet-500/18 px-1.5 py-0.25 text-[10px] font-medium text-violet-700 dark:bg-violet-400/20 dark:text-violet-200">
              <Sparkles className="size-2.5" />
              当前
            </span>
          )}
          {data.archived && (
            <span className="inline-flex items-center gap-0.5 rounded-full bg-foreground/[0.08] px-1.5 py-0.25 text-[10px] text-muted-foreground">
              <Archive className="size-2.5" />
              已归档
            </span>
          )}
        </div>
      </div>

      <div className="mt-1 flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
        <span className="min-w-0 truncate">
          {data.totalMessages > 0 ? `${data.totalMessages} 条消息` : "空分支"}
          {data.latestTime ? ` · ${data.latestTime}` : ""}
        </span>

        {/* Ephemeral runtime status kept visually distinct from branch lifecycle */}
        <div className="flex shrink-0 items-center gap-1.5">
          {data.isRunning && (
            <span className="inline-flex items-center gap-1 text-[10.5px] font-medium text-sky-600 dark:text-sky-400">
              <Loader2 className="size-2.5 animate-spin" />
              运行中
            </span>
          )}
          {data.isWaiting && (
            <span className="inline-flex items-center gap-1 text-[10.5px] font-medium text-amber-600 dark:text-amber-400">
              <span aria-hidden="true" className="size-1.5 rounded-full bg-amber-500" />
              待处理
            </span>
          )}
        </div>
      </div>
    </div>
  );
});

export const CollapsedSegmentNodeCard = memo(function CollapsedSegmentNodeCard({
  id,
  data,
}: NodeProps<Node<SegmentGraphNodeData>>) {
  const { selectedNodeId, onExpandSegment } = useContext(GraphInteractionContext);
  const isSelected = selectedNodeId === id;

  return (
    <div
      data-testid={`graph-segment-${data.segmentId}`}
      data-node-kind="segment"
      data-active-path={data.isActivePath ? "true" : "false"}
      className={cn(
        "flex h-full w-full cursor-pointer items-center justify-between gap-2 rounded-full border border-dashed px-3 text-left transition-[opacity,border-color,background-color] duration-150",
        data.isActivePath
          ? "border-violet-500/55 bg-violet-500/[0.07] text-foreground dark:border-violet-400/55 dark:bg-violet-400/[0.10]"
          : "border-border/90 bg-muted/65 text-muted-foreground opacity-75 hover:opacity-100",
        isSelected && "opacity-100 ring-2 ring-violet-500/75 dark:ring-violet-400/80",
      )}
    >
      <Handle type="target" position={Position.Top} className={INVISIBLE_HANDLE} isConnectable={false} />

      <span className="flex min-w-0 items-center gap-1.5 text-[11.5px] font-medium">
        <Layers className="size-3.5 shrink-0 opacity-75" />
        <span className="truncate">折叠 {data.count} 条消息</span>
      </span>

      <button
        type="button"
        aria-label={`展开 ${data.count} 条消息`}
        onClick={(e) => {
          e.stopPropagation();
          onExpandSegment(data.segmentId);
        }}
        className="inline-flex shrink-0 cursor-pointer items-center gap-0.5 rounded-full bg-background/85 px-2 py-0.5 text-[10.5px] font-medium text-foreground ring-1 ring-border/70 transition-colors hover:bg-background"
      >
        展开
        <ChevronDown className="size-3" />
      </button>

      <Handle type="source" position={Position.Bottom} className={INVISIBLE_HANDLE} isConnectable={false} />
    </div>
  );
});

export const LineageEdge = memo(function LineageEdge({
  id,
  data,
  style,
}: EdgeProps<Edge<LineageEdgeData>>) {
  const path = String(data?.path ?? "");
  const isRef = data?.edgeKind === "reference";
  return (
    <BaseEdge
      id={id}
      path={path}
      style={style}
      markerEnd={isRef ? "url(#conv-graph-ref-arrow)" : undefined}
    />
  );
});

export const graphNodeTypes = {
  message: MessageNodeCard,
  endpoint: BranchEndpointNodeCard,
  segment: CollapsedSegmentNodeCard,
};

export const graphEdgeTypes = {
  lineage: LineageEdge,
};
