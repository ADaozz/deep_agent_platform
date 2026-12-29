"use client";

import { AlertCircle } from "lucide-react";
import React from "react";

import type { WorkflowNodeRunItem } from "@/lib/api";
import { WORKFLOW_NODE_TOKENS } from "./workflowNodeTokens";

export interface NodeStatusFooterProps {
  nodeId: string;
  nodeRun?: WorkflowNodeRunItem;
  statusDotClass: string;
  metricSummary?: string | null;
  metricDetailLines?: string[];
  activeStatusNote?: string | null;
  errorMessage?: string | null;
}

/**
 * Zone 4 — Unified Runtime Status Footer.
 * Strictly omitted for idle/un-run nodes so unexecuted cards never reserve dead vertical space.
 * Displays either concise failure reason, live metrics with hover breakdown, or active wait context.
 */
export function NodeStatusFooter({
  nodeId,
  nodeRun,
  statusDotClass,
  metricSummary,
  metricDetailLines = [],
  activeStatusNote,
  errorMessage,
}: NodeStatusFooterProps) {
  const showError = Boolean(nodeRun?.status === "FAILED" && errorMessage);
  const showMetrics = Boolean(metricSummary && nodeRun);
  const showActiveNote = Boolean(!showError && !showMetrics && activeStatusNote);

  if (!showError && !showMetrics && !showActiveNote) {
    return null;
  }

  return (
    <div className={`${WORKFLOW_NODE_TOKENS.dividerClass} ${WORKFLOW_NODE_TOKENS.subtleSurfaceClass} rounded-b-[11px]`}>
      {showMetrics && nodeRun && (
        <div
          data-testid={`wf-node-metrics-${nodeId}`}
          title={metricDetailLines.join("\n")}
          className="group/metrics relative flex items-center justify-between gap-2 px-3 py-1.5 text-[10.5px] text-muted-foreground"
        >
          <span className="flex min-w-0 items-center gap-1.5 truncate">
            <span className={`size-1.5 shrink-0 rounded-full ${statusDotClass}`} />
            <span className="truncate font-mono tabular-nums">{metricSummary}</span>
          </span>
          {nodeRun.attempt > 1 && (
            <span className="shrink-0 rounded bg-muted px-1 py-0.25 text-[9.5px] tabular-nums text-muted-foreground">
              第 {nodeRun.attempt} 轮
            </span>
          )}

          {metricDetailLines.length > 1 && (
            <div className="pointer-events-none absolute bottom-full left-2 z-30 mb-1.5 hidden w-56 rounded-lg border border-border bg-popover p-2.5 text-[10.5px] leading-relaxed text-popover-foreground shadow-md group-hover/metrics:block">
              {metricDetailLines.map((line, i) => (
                <div
                  key={i}
                  className={i === 0 ? "mb-1 font-medium text-foreground" : "tabular-nums text-muted-foreground"}
                >
                  {line}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {showActiveNote && (
        <div className="flex items-center gap-1.5 px-3 py-1.5 text-[10.5px] text-muted-foreground">
          <span className={`size-1.5 shrink-0 rounded-full ${statusDotClass}`} />
          <span className="truncate">{activeStatusNote}</span>
        </div>
      )}

      {showError && errorMessage && (
        <div
          data-testid={`wf-node-error-${nodeId}`}
          title={errorMessage}
          className={`flex items-center gap-1.5 px-3 py-1.5 text-[10.5px] text-destructive ${
            showMetrics ? "border-t border-destructive/20" : ""
          }`}
        >
          <AlertCircle className="size-3 shrink-0" />
          <span className="truncate">{errorMessage}</span>
        </div>
      )}
    </div>
  );
}
