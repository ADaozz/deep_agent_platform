"use client";

import { Handle, Position } from "@xyflow/react";
import { AlertCircle, Plus } from "lucide-react";
import React from "react";

import { WORKFLOW_NODE_TOKENS } from "./workflowNodeTokens";

export interface NodePortRowProps {
  /** Stable React Flow source handle id (e.g. case id, "else", "approved", "rejected"). */
  handleId: string;
  testId?: string;
  /** Left-side descriptive label; omitted when rightAlignOnly (e.g. ELSE row). */
  label?: string | null;
  /** Right-side crisp monospace tag (e.g. IF, ELIF 1, ELSE, PASS, REJECT). */
  tag?: string | null;
  /** Optional concise single-line detail underneath (e.g. formatted condition expression). */
  detail?: string | null;
  detailTitle?: string;
  /** Local inline error text (e.g. "未配置条件") rendered directly inside this port row. */
  errorText?: string | null;
  /** Align tag strictly to the right with no left label (used for ELSE). */
  rightAlignOnly?: boolean;
  /** Subtle neutral tone differentiation for fallback / else / reject rows. */
  muted?: boolean;
  /** Apply bottom corner rounding when this row is the visual bottom of the card. */
  roundedBottom?: boolean;
  isOverview?: boolean;
  active?: boolean;
  selected?: boolean;
  readOnly?: boolean;
  quickAddTitle?: string;
  quickAddAriaLabel?: string;
  onQuickAdd?: () => void;
  onMouseEnter?: () => void;
  onMouseLeave?: () => void;
}

/**
 * Unified output branch port row.
 * Spans the full inner width of BaseWorkflowNode so the React Flow source Handle
 * sits mathematically centered both vertically on the row and horizontally on the
 * card's right 1px border (no fragile per-node pixel offsets).
 */
export function NodePortRow({
  handleId,
  testId,
  label,
  tag,
  detail,
  detailTitle,
  errorText,
  rightAlignOnly = false,
  muted = false,
  roundedBottom = false,
  isOverview = false,
  active = false,
  selected = false,
  readOnly = false,
  quickAddTitle,
  quickAddAriaLabel,
  onQuickAdd,
  onMouseEnter,
  onMouseLeave,
}: NodePortRowProps) {
  const handleSizeClass = isOverview
    ? WORKFLOW_NODE_TOKENS.portSizeOverviewClass
    : WORKFLOW_NODE_TOKENS.portSizeDetailClass;

  return (
    <div
      data-testid={testId}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
      className={`relative w-full px-3 transition-colors duration-150 ease-out motion-reduce:transition-none ${
        isOverview ? "py-1.5" : "py-1.5"
      } ${muted ? "bg-[var(--wf-node-surface-subtle)]" : ""} ${
        active ? "bg-muted/70" : "hover:bg-muted/40"
      } ${roundedBottom ? "rounded-b-[11px]" : ""}`}
    >
      <div
        className={`flex w-full items-center gap-2 ${
          rightAlignOnly ? "justify-end" : "justify-between"
        }`}
      >
        {!rightAlignOnly && label && (
          <span
            className={`truncate ${
              isOverview ? "text-[11.5px] font-medium text-foreground/90" : "text-[11px] text-foreground/85"
            }`}
          >
            {label}
          </span>
        )}
        {tag && (
          <span
            className={`shrink-0 font-mono font-semibold ${
              isOverview
                ? "text-[10.5px] text-muted-foreground"
                : "text-[10px] tracking-wide text-muted-foreground"
            }`}
          >
            {tag}
          </span>
        )}
      </div>

      {!isOverview && errorText ? (
        <div
          data-testid={testId ? `${testId}-error` : undefined}
          className="mt-0.5 flex items-center gap-1 text-[10px] text-destructive"
        >
          <AlertCircle className="size-2.5 shrink-0" />
          <span className="truncate">{errorText}</span>
        </div>
      ) : !isOverview && detail ? (
        <div
          title={detailTitle || detail}
          className="mt-0.5 truncate font-mono text-[10px] text-muted-foreground"
        >
          {detail}
        </div>
      ) : null}

      {/* Vertically centered on this row & horizontally centered on the card's right border */}
      <Handle
        id={handleId}
        type="source"
        position={Position.Right}
        className={`!-right-[0.5px] !top-1/2 ${handleSizeClass} !border-[1.5px] !border-[var(--wf-node-bg)] transition-colors duration-150 ease-out hover:!bg-foreground motion-reduce:transition-none ${
          active || selected
            ? "!bg-foreground"
            : errorText
              ? "!bg-destructive/80"
              : "!bg-muted-foreground/70"
        }`}
      />

      {!readOnly && !isOverview && onQuickAdd && (
        <div className="nodrag nopan absolute left-full top-1/2 z-10 flex -translate-y-1/2 items-center py-1 pl-2 pr-1">
          <button
            type="button"
            title={quickAddTitle}
            aria-label={quickAddAriaLabel}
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
    </div>
  );
}
