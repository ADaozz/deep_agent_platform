"use client";

import {
  AlertCircle,
  Ban,
  Crosshair,
  KeyRound,
  Loader2,
  PauseCircle,
  Radio,
  Repeat,
  RotateCcw,
  ShieldCheck,
} from "lucide-react";
import React, { useEffect, useRef, useState } from "react";

import type { WorkflowRuntimeInteraction } from "./runtimeInteraction";
import type { WorkflowLiveProgressViewModel } from "./workflowRunTracker";

export interface WorkflowFailedRunSummary {
  nodeId?: string | null;
  title: string;
  message: string;
  runShortLabel?: string | null;
}

interface WorkflowLiveExecutionBannerProps {
  progress: WorkflowLiveProgressViewModel | null;
  /** Shown in the same unified 38px top bar when the selected run ended in FAILED state (no active progress). */
  failedSummary?: WorkflowFailedRunSummary | null;
  /** Kept optional for caller compatibility; docked status bar spans full top width cleanly. */
  leftInset?: number;
  rightInset?: number;
  onLocateNode: (nodeId: string) => void;
  onFollowActiveRun: () => void;
  onCancelRun?: () => void;
  cancelling?: boolean;
  onRetryFailed?: (nodeId?: string) => void;
  retrying?: boolean;
  /** Unified active runtime interaction (approval, human_input, credential_recovery, error_recovery, etc.). */
  activeInteraction?: WorkflowRuntimeInteraction | null;
  interactionCount?: number;
  interactionPanelOpen?: boolean;
  onToggleInteractionPanel?: () => void;
}

function formatHudElapsed(ms: number): string {
  const totalSec = Math.max(0, Math.floor(ms / 1000));
  const hours = Math.floor(totalSec / 3600);
  const mins = Math.floor((totalSec % 3600) / 60);
  const sec = totalSec % 60;
  if (hours > 0) {
    return `${hours}:${String(mins).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
  }
  return `${mins}:${String(sec).padStart(2, "0")}`;
}

function useLiveRunElapsedMs(active: boolean, startedAt: string | null | undefined): number | null {
  const startMs = active && startedAt ? Date.parse(startedAt) : Number.NaN;
  const validStart = Number.isFinite(startMs);
  const [now, setNow] = useState<number>(() => Date.now());

  useEffect(() => {
    if (!active || !validStart) return;
    const id = window.setInterval(() => {
      setNow(Date.now());
    }, 1000);
    return () => window.clearInterval(id);
  }, [active, validStart, startMs]);

  if (!active || !validStart) return null;
  return Math.max(0, now - startMs);
}

/**
 * Single unified 38px compact execution status bar docked cleanly at the top of the workflow workspace.
 * Replaces the former floating canvas HUD and all former full-width top approval / credential / failure banners
 * so there is zero duplicated status display and zero canvas clutter.
 *
 * Waiting & error states are communicated strictly through low-saturation text, icon, and 1px hairline border
 * on neutral `bg-card` — zero yellow/red background washes.
 */
export function WorkflowLiveExecutionBanner({
  progress,
  failedSummary = null,
  onLocateNode,
  onFollowActiveRun,
  onCancelRun,
  cancelling = false,
  onRetryFailed,
  retrying = false,
  activeInteraction = null,
  interactionCount = 0,
  interactionPanelOpen = false,
  onToggleInteractionPanel,
}: WorkflowLiveExecutionBannerProps) {
  const focusCursorRef = useRef(0);
  const focusIdsKey = progress?.focusNodeIds.join("|") ?? "";

  useEffect(() => {
    focusCursorRef.current = 0;
  }, [focusIdsKey]);

  const isBackground = progress?.kind === "background-active";
  const elapsedMs = useLiveRunElapsedMs(Boolean(progress && !isBackground), progress?.startedAt);
  const elapsedLabel = elapsedMs !== null ? formatHudElapsed(elapsedMs) : null;

  // Terminal FAILED run summary inside the exact same 38px docked status bar (zero red fill).
  if (!progress) {
    if (!failedSummary) return null;
    const hasFailedInteraction = Boolean(
      activeInteraction && activeInteraction.kind === "error_recovery" && onToggleInteractionPanel,
    );
    return (
      <div data-testid="workflow-failed-status-wrapper" className="shrink-0">
        <div
          role="status"
          aria-live="polite"
          data-testid="workflow-failed-status-bar"
          data-kind="failed"
          data-wf-canvas-overlay="true"
          className="flex h-[38px] items-center justify-between gap-3 border-b border-destructive/35 bg-card px-4 text-xs text-card-foreground"
        >
          <div className="flex min-w-0 flex-1 items-center gap-2.5">
            <AlertCircle className="size-3.5 shrink-0 text-destructive" aria-hidden="true" />
            <span className="shrink-0 font-medium text-destructive">执行失败</span>
            <span className="shrink-0 font-medium text-foreground">{failedSummary.title}</span>
            <span
              className="min-w-0 truncate text-muted-foreground"
              title={failedSummary.message}
            >
              {failedSummary.message}
            </span>
            {failedSummary.runShortLabel && (
              <span className="hidden shrink-0 font-mono text-[10.5px] tabular-nums text-muted-foreground/75 lg:inline">
                {failedSummary.runShortLabel}
              </span>
            )}
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            {failedSummary.nodeId && (
              <button
                type="button"
                onClick={() => onLocateNode(failedSummary.nodeId!)}
                className="inline-flex h-6 shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-md border border-border bg-background px-2 text-[11px] font-medium text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground"
              >
                <Crosshair className="size-3 shrink-0" />
                定位节点
              </button>
            )}
            {hasFailedInteraction && activeInteraction && (
              <button
                type="button"
                data-testid="workflow-runtime-interaction-toggle-btn"
                onClick={onToggleInteractionPanel}
                className={`inline-flex h-6 shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-md border px-2.5 text-[11px] font-medium transition-colors duration-150 ${
                  interactionPanelOpen
                    ? "border-border bg-background text-muted-foreground hover:bg-muted hover:text-foreground"
                    : "border-destructive/45 bg-background text-destructive hover:bg-muted"
                }`}
              >
                {interactionPanelOpen ? activeInteraction.collapseLabel : activeInteraction.actionLabel}
              </button>
            )}
            {onRetryFailed && (
              <button
                type="button"
                data-testid="workflow-failed-retry-btn"
                disabled={retrying}
                onClick={() => onRetryFailed(failedSummary.nodeId ?? undefined)}
                className="inline-flex h-6 shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-md border border-border bg-background px-2.5 text-[11px] font-medium text-foreground transition-colors duration-150 hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50"
              >
                {retrying ? (
                  <Loader2 className="size-3 animate-spin motion-reduce:animate-none" />
                ) : (
                  <RotateCcw className="size-3" />
                )}
                重试
              </button>
            )}
          </div>
        </div>
      </div>
    );
  }

  const isWaiting = progress.kind === "waiting";
  const isCancelling = progress.kind === "cancelling";
  const hasWaitingInteraction = Boolean(
    activeInteraction && activeInteraction.severity === "waiting" && onToggleInteractionPanel,
  );
  const canCancel = Boolean(
    onCancelRun &&
      (progress.kind === "running" || progress.kind === "waiting" || progress.kind === "starting"),
  );
  const parallelFocusNodes =
    !isBackground && !hasWaitingInteraction && progress.focusNodes && progress.focusNodes.length > 1
      ? progress.focusNodes
      : [];
  const visibleBranchChips = parallelFocusNodes.slice(0, 3);
  const overflowBranchCount = Math.max(0, parallelFocusNodes.length - visibleBranchChips.length);

  const barTone = isWaiting
    ? "bg-amber-500/80"
    : isCancelling
      ? "bg-muted-foreground/60"
      : "bg-sky-500";

  const handleLocateClick = () => {
    const ids = progress.focusNodeIds;
    if (ids.length === 0) return;
    const idx = focusCursorRef.current % ids.length;
    focusCursorRef.current = (idx + 1) % ids.length;
    onLocateNode(ids[idx]);
  };

  return (
    <div data-testid="workflow-live-progress-wrapper" className="shrink-0">
      <div
        role="status"
        aria-live="polite"
        data-testid="workflow-live-progress-banner"
        data-kind={progress.kind}
        data-wf-canvas-overlay="true"
        className={`flex h-[38px] items-center justify-between gap-3 border-b bg-card px-4 text-xs text-card-foreground ${
          isWaiting ? "border-amber-500/35" : "border-border"
        }`}
      >
        {/* Left: Single unified status indicator + headline + progress + telemetry */}
        <div className="flex min-w-0 flex-1 items-center gap-2.5">
          <span className="flex shrink-0 items-center" aria-hidden="true">
            {isWaiting ? (
              activeInteraction?.kind === "credential_recovery" ? (
                <KeyRound className="size-3.5 text-amber-600/90 dark:text-amber-400/90" />
              ) : activeInteraction?.kind === "approval" ||
                activeInteraction?.kind === "human_input" ? (
                <ShieldCheck className="size-3.5 text-amber-600/90 dark:text-amber-400/90" />
              ) : (
                <PauseCircle className="size-3.5 text-amber-600/90 dark:text-amber-400/90" />
              )
            ) : isCancelling ? (
              <Ban className="size-3.5 text-muted-foreground" />
            ) : (
              <Loader2 className="size-3.5 animate-spin text-sky-500 motion-reduce:animate-none" />
            )}
          </span>

          <span
            data-testid="workflow-live-progress-headline"
            title={progress.headline}
            className={`min-w-0 truncate font-medium ${
              isWaiting ? "text-amber-700 dark:text-amber-400" : "text-foreground"
            }`}
          >
            {progress.headline}
          </span>

          {hasWaitingInteraction && interactionCount > 1 && (
            <span
              data-testid="workflow-live-interaction-count"
              className="shrink-0 rounded-md border border-amber-500/35 px-1.5 py-0.25 font-mono text-[10px] tabular-nums text-amber-700 dark:text-amber-400"
            >
              {interactionCount} 项待处理
            </span>
          )}

          {!isBackground && progress.loopProgress && (
            <span
              data-testid="workflow-live-progress-loop"
              className="inline-flex shrink-0 items-center gap-1 rounded-md border border-border px-1.5 py-0.25 font-mono text-[10.5px] tabular-nums text-muted-foreground"
            >
              <Repeat className="size-2.5 shrink-0 text-amber-600/85 dark:text-amber-400/85" />
              第 {progress.loopProgress.current}/{progress.loopProgress.max} 轮
            </span>
          )}

          {!isBackground && (
            <div className="flex shrink-0 items-center gap-2">
              <span
                data-testid="workflow-live-progress-count"
                className="font-mono text-[11px] tabular-nums text-muted-foreground"
              >
                {progress.completedCount}/{progress.totalCount}
              </span>
              <div
                aria-hidden="true"
                className="hidden h-[3px] w-14 overflow-hidden rounded-full bg-muted sm:block"
              >
                <div
                  className={`h-full rounded-full transition-[width] duration-[180ms] ease-out motion-reduce:transition-none ${barTone}`}
                  style={{ width: `${Math.min(100, Math.max(0, progress.percent))}%` }}
                />
              </div>
            </div>
          )}

          {elapsedLabel && (
            <span
              data-testid="workflow-live-progress-elapsed"
              className="hidden shrink-0 font-mono text-[11px] tabular-nums text-muted-foreground md:inline"
            >
              {elapsedLabel}
            </span>
          )}

          {progress.runShortLabel && (
            <span className="hidden shrink-0 font-mono text-[10.5px] tabular-nums text-muted-foreground/75 lg:inline">
              {progress.runShortLabel}
            </span>
          )}

          {/* Inline parallel branch jump chips on desktop when multiple nodes execute concurrently */}
          {visibleBranchChips.length > 0 && (
            <div
              data-testid="workflow-live-branch-chips"
              className="hidden min-w-0 items-center gap-1 border-l border-border/70 pl-2.5 xl:flex"
            >
              {visibleBranchChips.map((node) => {
                const dotTone =
                  node.status === "RUNNING"
                    ? "bg-sky-500"
                    : node.status === "WAITING_APPROVAL" || node.status === "WAITING_INPUT"
                      ? "bg-amber-500"
                      : "bg-muted-foreground/60";
                return (
                  <button
                    key={node.nodeId}
                    type="button"
                    data-testid={`workflow-live-branch-chip-${node.nodeId}`}
                    onClick={() => onLocateNode(node.nodeId)}
                    title={`定位到并行节点：${node.title}`}
                    className="inline-flex max-w-[120px] cursor-pointer items-center gap-1 rounded-md border border-border/75 bg-background px-1.5 py-0.5 text-[10.5px] text-foreground/90 transition-colors duration-150 hover:bg-muted"
                  >
                    <span className={`size-1.5 shrink-0 rounded-full ${dotTone}`} />
                    <span className="truncate">{node.title}</span>
                  </button>
                );
              })}
              {overflowBranchCount > 0 && (
                <button
                  type="button"
                  onClick={handleLocateClick}
                  className="inline-flex cursor-pointer items-center rounded-md border border-border/70 px-1.5 py-0.5 font-mono text-[10px] tabular-nums text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                  +{overflowBranchCount}
                </button>
              )}
            </div>
          )}
        </div>

        {/* Right: Concise contextual actions */}
        <div className="flex shrink-0 items-center gap-1.5">
          {isBackground ? (
            <button
              type="button"
              data-testid="workflow-follow-active-run-btn"
              onClick={onFollowActiveRun}
              className="inline-flex h-6 shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-md border border-border bg-background px-2 text-[11px] font-medium text-foreground transition-colors duration-150 hover:bg-muted"
            >
              <Radio className="size-3 shrink-0 text-sky-500" />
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
              className="inline-flex h-6 shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-md border border-border bg-background px-2 text-[11px] font-medium text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground"
            >
              <Crosshair className="size-3 shrink-0" />
              定位当前节点
            </button>
          ) : null}

          {hasWaitingInteraction && activeInteraction && (
            <button
              type="button"
              data-testid="workflow-runtime-interaction-toggle-btn"
              onClick={onToggleInteractionPanel}
              className={`inline-flex h-6 shrink-0 cursor-pointer items-center gap-1 whitespace-nowrap rounded-md border px-2.5 text-[11px] font-medium transition-colors duration-150 ${
                interactionPanelOpen
                  ? "border-border bg-background text-muted-foreground hover:bg-muted hover:text-foreground"
                  : "border-amber-500/45 bg-background text-amber-700 hover:bg-muted dark:text-amber-400"
              }`}
            >
              {interactionPanelOpen ? activeInteraction.collapseLabel : activeInteraction.actionLabel}
            </button>
          )}

          {canCancel && (
            <button
              type="button"
              data-testid="workflow-cancel-active-run-btn"
              disabled={cancelling}
              onClick={onCancelRun}
              className="inline-flex h-6 shrink-0 cursor-pointer items-center whitespace-nowrap rounded-md px-2 text-[11px] font-medium text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-destructive disabled:cursor-not-allowed disabled:opacity-50"
            >
              {cancelling ? "取消中…" : "取消"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
