"use client";

import { Crosshair, FileCode2, Settings2, X } from "lucide-react";
import React from "react";

import type { WorkflowDSL } from "@/lib/api";
import {
  parseInteractionNotifications,
  type WorkflowRuntimeInteraction,
} from "./runtimeInteraction";
import {
  RUNTIME_INTERACTION_RENDERERS,
  type RuntimeInteractionRendererContext,
  type RuntimeReviewFormState,
} from "./runtimeInteractionRenderers";

export interface WorkflowRuntimeInteractionPanelProps {
  interactions: WorkflowRuntimeInteraction[];
  activeInteraction: WorkflowRuntimeInteraction;
  activeDsl: WorkflowDSL | null;
  busy: string | null;
  canSaveRecoveryToDraft: boolean;
  saveRecoveryToDraft: boolean;
  onSaveRecoveryToDraftChange: (checked: boolean) => void;
  review: RuntimeReviewFormState;
  onSelectInteraction: (nodeId: string) => void;
  onClose: () => void;
  onLocateNode: (nodeId: string) => void;
  onInspectNodeExecution: (nodeId: string) => void;
  onInspectNodeConfig: (nodeId: string) => void;
  onDownloadFile: (fileId: string, filename?: string) => Promise<void> | void;
  onRecoverCredential: (
    nodeId: string,
    pending: Record<string, unknown>,
    openWizard: boolean,
  ) => Promise<void> | void;
  onResumeFailed: (nodeId?: string) => Promise<void> | void;
}

/**
 * Unified Runtime Interaction Panel rendered inside the right workbench pane (`activeTab === "interaction"`).
 *
 * 3-part Linear / Cursor workbench layout:
 * - Fixed Header: low-saturation status hairline tag, multi-blocker switcher, node title & context links, close button
 * - Independently Scrollable Body: delegated to `RUNTIME_INTERACTION_RENDERERS[kind].renderBody`
 * - Fixed Footer: delegated to `RUNTIME_INTERACTION_RENDERERS[kind].renderFooter`
 */
export function WorkflowRuntimeInteractionPanel({
  interactions,
  activeInteraction,
  activeDsl,
  busy,
  canSaveRecoveryToDraft,
  saveRecoveryToDraft,
  onSaveRecoveryToDraftChange,
  review,
  onSelectInteraction,
  onClose,
  onLocateNode,
  onInspectNodeExecution,
  onInspectNodeConfig,
  onDownloadFile,
  onRecoverCredential,
  onResumeFailed,
}: WorkflowRuntimeInteractionPanelProps) {
  const renderer = RUNTIME_INTERACTION_RENDERERS[activeInteraction.kind];
  const StatusIcon = renderer.icon;
  const isWaiting = activeInteraction.severity === "waiting";
  const notifications = parseInteractionNotifications(activeInteraction.rawPending);

  const rendererCtx: RuntimeInteractionRendererContext = {
    interaction: activeInteraction,
    activeDsl,
    busy,
    canSaveRecoveryToDraft,
    saveRecoveryToDraft,
    onSaveRecoveryToDraftChange,
    review,
    onDownloadFile,
    onRecoverCredential,
    onResumeFailed,
    onInspectNodeExecution,
  };

  return (
    <div
      data-testid="workflow-runtime-interaction-panel"
      data-interaction-kind={activeInteraction.kind}
      data-interaction-node={activeInteraction.nodeId}
      className="flex h-full min-h-0 flex-col bg-card text-card-foreground"
    >
      {/* Fixed Top Header */}
      <div className="shrink-0 space-y-2.5 border-b border-border px-4 py-3">
        {/* Row 1: Runtime Context Indicator + Close */}
        <div className="flex items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <span
              data-testid="runtime-interaction-status-tag"
              className={`inline-flex shrink-0 items-center gap-1.5 rounded-md border bg-background px-2 py-0.5 text-[11px] font-medium ${
                isWaiting
                  ? "border-amber-500/40 text-amber-700 dark:text-amber-400"
                  : "border-destructive/40 text-destructive"
              }`}
            >
              <StatusIcon className="size-3 shrink-0" />
              <span>{activeInteraction.categoryLabel}</span>
            </span>
            <span className="truncate text-[11px] text-muted-foreground">运行时交互</span>
          </div>

          <button
            type="button"
            aria-label="关闭交互面板"
            title="关闭交互面板（可从顶部状态条或点击节点重新打开）"
            data-testid="runtime-interaction-close-btn"
            onClick={onClose}
            className="inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground"
          >
            <X className="size-3.5" />
          </button>
        </div>

        {/* Multi-blocker Switcher (when parallel branches pause simultaneously) */}
        {interactions.length > 1 && (
          <div
            data-testid="runtime-interaction-switcher"
            className="flex flex-wrap items-center gap-1 pt-0.5"
          >
            <span className="mr-1 font-mono text-[10.5px] tabular-nums text-muted-foreground">
              待处理 ({interactions.length})
            </span>
            {interactions.map((item) => {
              const selected = item.key === activeInteraction.key;
              const itemWaiting = item.severity === "waiting";
              return (
                <button
                  key={item.key}
                  type="button"
                  data-testid={`runtime-interaction-switch-${item.nodeId}`}
                  onClick={() => onSelectInteraction(item.nodeId)}
                  className={`inline-flex max-w-[160px] cursor-pointer items-center gap-1.5 rounded-md border px-2 py-0.5 text-[11px] transition-colors duration-150 ${
                    selected
                      ? itemWaiting
                        ? "border-amber-500/45 bg-background font-medium text-foreground"
                        : "border-destructive/45 bg-background font-medium text-foreground"
                      : "border-border/70 bg-transparent text-muted-foreground hover:bg-muted hover:text-foreground"
                  }`}
                >
                  <span
                    className={`size-1.5 shrink-0 rounded-full ${
                      itemWaiting ? "bg-amber-500" : "bg-destructive"
                    }`}
                  />
                  <span className="truncate">{item.nodeTitle}</span>
                </button>
              );
            })}
          </div>
        )}

        {/* 1. Node Name + Compact Meta + Context Switch Links */}
        <div data-testid="runtime-interaction-node-header" className="space-y-1.5">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0 flex-1">
              <h3
                data-testid="runtime-interaction-node-title"
                className="truncate text-[13.5px] font-semibold leading-snug text-foreground"
                title={activeInteraction.nodeTitle}
              >
                {activeInteraction.nodeTitle}
              </h3>
              <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                <span className="font-mono text-[10.5px]">{activeInteraction.nodeId}</span>
                {activeInteraction.attempt > 1 && (
                  <>
                    <span className="opacity-40">·</span>
                    <span className="font-mono text-[10.5px] tabular-nums">
                      第 {activeInteraction.attempt} 轮
                    </span>
                  </>
                )}
                {notifications.length > 0 && (
                  <>
                    <span className="opacity-40">·</span>
                    <span className="truncate text-[10.5px]">
                      {notifications
                        .map((n) =>
                          n.status === "failed" ? `通知失败：${n.label}` : `已通知：${n.label}`,
                        )
                        .join(" · ")}
                    </span>
                  </>
                )}
              </div>
            </div>

            <button
              type="button"
              title="在画布中定位该节点"
              aria-label="定位节点"
              data-testid="runtime-interaction-locate-btn"
              onClick={() => onLocateNode(activeInteraction.nodeId)}
              className="inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-md border border-border bg-background text-muted-foreground transition-colors duration-150 hover:bg-muted hover:text-foreground"
            >
              <Crosshair className="size-3" />
            </button>
          </div>

          <div className="flex items-center gap-3 pt-0.5 text-[11px]">
            <button
              type="button"
              data-testid="runtime-interaction-open-execution-btn"
              onClick={() => onInspectNodeExecution(activeInteraction.nodeId)}
              className="inline-flex cursor-pointer items-center gap-1 text-muted-foreground transition-colors duration-150 hover:text-foreground"
            >
              <FileCode2 className="size-3" />
              <span>执行详情</span>
            </button>
            <button
              type="button"
              data-testid="runtime-interaction-open-config-btn"
              onClick={() => onInspectNodeConfig(activeInteraction.nodeId)}
              className="inline-flex cursor-pointer items-center gap-1 text-muted-foreground transition-colors duration-150 hover:text-foreground"
            >
              <Settings2 className="size-3" />
              <span>节点配置</span>
            </button>
          </div>
        </div>
      </div>

      {/* Independently Scrollable Form / Context Body */}
      <div
        data-testid="runtime-interaction-body"
        className="min-h-0 flex-1 overflow-y-auto px-4 py-4 text-xs [overflow-wrap:anywhere]"
      >
        {renderer.renderBody(rendererCtx)}
      </div>

      {/* Fixed Bottom Action Footer */}
      <div
        data-testid="runtime-interaction-footer"
        className="shrink-0 border-t border-border bg-card px-4 py-3"
      >
        {renderer.renderFooter(rendererCtx)}
      </div>
    </div>
  );
}
