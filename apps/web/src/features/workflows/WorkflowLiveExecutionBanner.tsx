"use client";

import { Ban, Crosshair, Loader2, PauseCircle, Radio } from "lucide-react";
import React, { useRef } from "react";

import type { WorkflowLiveProgressViewModel } from "./workflowRunTracker";

interface WorkflowLiveExecutionBannerProps {
  progress: WorkflowLiveProgressViewModel | null;
  leftInset?: number;
  rightInset?: number;
  onLocateNode: (nodeId: string) => void;
  onFollowActiveRun: () => void;
}

/**
 * Floating live-execution status pill anchored cleanly below the top canvas toolbar.
 * Pure presentation component driven entirely by WorkflowLiveProgressViewModel.
 */
export function WorkflowLiveExecutionBanner({
  progress,
  leftInset = 0,
  rightInset = 0,
  onLocateNode,
  onFollowActiveRun,
}: WorkflowLiveExecutionBannerProps) {
  const focusCursorRef = useRef(0);

  if (!progress) return null;

  const isWaiting = progress.kind === "waiting";
  const isCancelling = progress.kind === "cancelling";
  const isBackground = progress.kind === "background-active";

  const borderTone = isWaiting
    ? "border-amber-500/40"
    : isCancelling
      ? "border-border/85"
      : "border-indigo-500/35";

  const barTone = isWaiting ? "bg-amber-500" : "bg-indigo-500";

  const handleLocateClick = () => {
    const ids = progress.focusNodeIds;
    if (ids.length === 0) return;
    const idx = focusCursorRef.current % ids.length;
    focusCursorRef.current = (idx + 1) % ids.length;
    onLocateNode(ids[idx]);
  };

  return (
    <div
      data-testid="workflow-live-progress-wrapper"
      style={{
        left: `${Math.max(0, leftInset)}px`,
        right: `${Math.max(0, rightInset)}px`,
      }}
      className="pointer-events-none absolute top-[3.75rem] z-10 flex justify-center px-3 transition-[left,right] duration-200 ease-out"
    >
      <div
        role="status"
        aria-live="polite"
        data-testid="workflow-live-progress-banner"
        data-kind={progress.kind}
        data-wf-canvas-overlay="true"
        className={`pointer-events-auto flex max-w-full items-center gap-2.5 rounded-full border ${borderTone} bg-background/92 px-3 py-1.5 text-xs shadow-sm backdrop-blur-md`}
      >
        <span className="flex shrink-0 items-center">
          {isWaiting ? (
            <PauseCircle className="size-3.5 text-amber-500" />
          ) : isCancelling ? (
            <Ban className="size-3.5 text-amber-500" />
          ) : (
            <Loader2 className="size-3.5 animate-spin text-indigo-500" />
          )}
        </span>

        <div className="flex min-w-0 items-center gap-2">
          <span
            data-testid="workflow-live-progress-headline"
            title={progress.headline}
            className="max-w-[190px] truncate font-medium text-foreground sm:max-w-[280px]"
          >
            {progress.headline}
          </span>

          {!isBackground && (
            <>
              <span
                data-testid="workflow-live-progress-count"
                className="shrink-0 font-mono text-[11px] tabular-nums text-muted-foreground"
              >
                {progress.completedCount}/{progress.totalCount}
              </span>
              <div
                aria-hidden="true"
                className="hidden h-1.5 w-14 shrink-0 overflow-hidden rounded-full bg-muted sm:block"
              >
                <div
                  className={`h-full rounded-full transition-[width] duration-300 ease-out ${barTone}`}
                  style={{ width: `${progress.percent}%` }}
                />
              </div>
            </>
          )}

          {progress.runShortLabel && (
            <span className="hidden shrink-0 font-mono text-[10.5px] text-muted-foreground/80 md:inline">
              {progress.runShortLabel}
            </span>
          )}
        </div>

        {isBackground ? (
          <button
            type="button"
            data-testid="workflow-follow-active-run-btn"
            onClick={onFollowActiveRun}
            className="inline-flex shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-full bg-indigo-500/12 px-2.5 py-0.5 text-[11px] font-medium text-indigo-700 transition-colors hover:bg-indigo-500/20 dark:text-indigo-300"
          >
            <Radio className="size-3 shrink-0" />
            回到当前运行
          </button>
        ) : progress.focusNodeIds.length > 0 ? (
          <button
            type="button"
            data-testid="workflow-locate-active-node-btn"
            onClick={handleLocateClick}
            title={
              progress.focusNodeIds.length > 1
                ? `定位当前执行节点（共 ${progress.focusNodeIds.length} 个并行节点，再次点击循环切换）`
                : "在画布中居中定位当前执行节点"
            }
            className="inline-flex shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-full border border-border/80 bg-muted/50 px-2.5 py-0.5 text-[11px] font-medium text-foreground transition-colors hover:border-indigo-500/45 hover:bg-muted"
          >
            <Crosshair className="size-3 shrink-0 text-indigo-500" />
            定位当前节点
          </button>
        ) : null}
      </div>
    </div>
  );
}
