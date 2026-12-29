"use client";

import { Handle, Position } from "@xyflow/react";
import { Plus } from "lucide-react";
import React from "react";

import { WORKFLOW_NODE_TOKENS, type NodeRuntimeChrome } from "./workflowNodeTokens";

export interface BaseWorkflowNodeProps {
  nodeId: string;
  nodeTitle: string;
  chrome: NodeRuntimeChrome;
  selected?: boolean;
  highlighted?: boolean;
  dimmed?: boolean;
  isOverview?: boolean;
  isDisconnected?: boolean;
  /** Whether to render the left incoming target Handle (false for input nodes). */
  hasTargetHandle?: boolean;
  /** Whether to render the single default right source Handle (false for output & branched nodes). */
  hasDefaultSourceHandle?: boolean;
  readOnly?: boolean;
  onQuickAdd?: () => void;
  onMouseEnter?: () => void;
  onMouseLeave?: () => void;
  /** Zone 1: NodeHeader (always rendered). */
  header: React.ReactNode;
  /** Zone 2: Configuration summary (rendered only when non-null). */
  configuration?: React.ReactNode;
  /** Zone 3: Outputs / branch port rows (rendered only when non-null). */
  outputs?: React.ReactNode;
  /** Full-bleed outputs mode (true for NodePortRow stacks so ports sit flush on the right border). */
  fullBleedOutputs?: boolean;
  /** Zone 4: Runtime Status footer (rendered only when non-null). */
  runtimeStatus?: React.ReactNode;
}

/**
 * Unified 4-zone workflow node container (Header / Configuration / Outputs / Runtime Status).
 * - Zero top color bars, zero double borders, zero glows, zero forced empty zones.
 * - Neutral base chrome with strictly orthogonal runtime state borders.
 * - Consistent container width, radius, hairline dividers, and port geometry across all node types.
 */
export function BaseWorkflowNode({
  nodeId,
  nodeTitle,
  chrome,
  selected = false,
  highlighted = false,
  dimmed = false,
  isOverview = false,
  isDisconnected = false,
  hasTargetHandle = true,
  hasDefaultSourceHandle = true,
  readOnly = false,
  onQuickAdd,
  onMouseEnter,
  onMouseLeave,
  header,
  configuration,
  outputs,
  fullBleedOutputs = false,
  runtimeStatus,
}: BaseWorkflowNodeProps) {
  const handleSizeClass = isOverview
    ? WORKFLOW_NODE_TOKENS.portSizeOverviewClass
    : WORKFLOW_NODE_TOKENS.portSizeDetailClass;
  const handleTopClass = isOverview
    ? WORKFLOW_NODE_TOKENS.headerHandleTopOverviewClass
    : WORKFLOW_NODE_TOKENS.headerHandleTopDetailClass;

  const hasConfig = configuration !== null && configuration !== undefined && configuration !== false;
  const hasOutputs = outputs !== null && outputs !== undefined && outputs !== false;
  const hasRuntime = runtimeStatus !== null && runtimeStatus !== undefined && runtimeStatus !== false;

  return (
    <div
      data-testid={`wf-node-${nodeId}`}
      data-visual-state={chrome.state}
      data-highlighted={highlighted ? "true" : "false"}
      data-dimmed={dimmed ? "true" : "false"}
      data-zoom-lod={isOverview ? "overview" : "detail"}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
      className={`group/wfnode relative ${WORKFLOW_NODE_TOKENS.widthClass} cursor-pointer ${WORKFLOW_NODE_TOKENS.radiusClass} border bg-[var(--wf-node-bg)] text-card-foreground transition-[border-color,box-shadow,opacity] duration-150 ease-out motion-reduce:transition-none ${
        isOverview
          ? "shadow-[var(--wf-node-shadow-overview)]"
          : "shadow-[var(--wf-node-shadow)]"
      } ${chrome.containerClass} ${chrome.opacityClass}`}
    >
      {/* Target Handle (vertically aligned to Header center, centered on left 1px border) */}
      {hasTargetHandle && (
        <Handle
          type="target"
          position={Position.Left}
          className={`!-left-[0.5px] ${handleTopClass} ${handleSizeClass} !border-[1.5px] !border-[var(--wf-node-bg)] transition-colors duration-150 ease-out hover:!bg-foreground motion-reduce:transition-none ${
            isDisconnected
              ? "!bg-amber-500"
              : selected || highlighted
                ? "!bg-foreground"
                : "!bg-muted-foreground/70"
          }`}
        />
      )}

      {/* Default Source Handle (single-exit non-output nodes, aligned to Header center) */}
      {hasDefaultSourceHandle && (
        <>
          <Handle
            type="source"
            position={Position.Right}
            className={`!-right-[0.5px] ${handleTopClass} ${handleSizeClass} !border-[1.5px] !border-[var(--wf-node-bg)] transition-colors duration-150 ease-out hover:!bg-foreground motion-reduce:transition-none ${
              selected || highlighted ? "!bg-foreground" : "!bg-muted-foreground/70"
            }`}
          />
          {!readOnly && onQuickAdd && !isOverview && (
            <div
              className="nodrag nopan absolute left-full top-[22px] z-10 flex -translate-y-1/2 items-center py-2 pl-2 pr-1"
            >
              <button
                type="button"
                title="添加下游节点"
                aria-label={`在 ${nodeTitle} 后添加节点`}
                onClick={(e) => {
                  e.stopPropagation();
                  onQuickAdd();
                }}
                className="flex size-4.5 cursor-pointer items-center justify-center rounded-full border border-border bg-background text-muted-foreground opacity-0 transition-[opacity,border-color,background-color,color] duration-150 ease-out hover:border-foreground hover:bg-foreground hover:text-background focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-foreground/50 group-hover/wfnode:opacity-100 motion-reduce:transition-none"
              >
                <Plus className="size-2.5" />
              </button>
            </div>
          )}
        </>
      )}

      {/* Zone 1: Header */}
      {header}

      {/* Zone 2: Configuration (only rendered when non-empty) */}
      {hasConfig && (
        <div
          data-zone="configuration"
          className={`${WORKFLOW_NODE_TOKENS.dividerClass} space-y-1.5 px-3 py-2 ${WORKFLOW_NODE_TOKENS.rowTextClass}`}
        >
          {configuration}
        </div>
      )}

      {/* Zone 3: Outputs / Branch Ports (only rendered when non-empty) */}
      {hasOutputs && (
        <div
          data-zone="outputs"
          className={`${WORKFLOW_NODE_TOKENS.dividerClass} ${
            fullBleedOutputs
              ? "divide-y divide-border/45 overflow-visible"
              : `space-y-1.5 px-3 py-2 ${WORKFLOW_NODE_TOKENS.rowTextClass}`
          } ${!hasRuntime ? "overflow-visible rounded-b-[11px]" : ""}`}
        >
          {outputs}
        </div>
      )}

      {/* Zone 4: Runtime Status (only rendered when active/executed/failed) */}
      {hasRuntime && runtimeStatus}
    </div>
  );
}
