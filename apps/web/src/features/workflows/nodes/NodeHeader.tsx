"use client";

import {
  AlertCircle,
  AlertTriangle,
  Ban,
  Check,
  Clock,
  Loader2,
  PauseCircle,
  Shield,
  SkipForward,
  type LucideIcon,
} from "lucide-react";
import React from "react";

import type { WorkflowNodeRunItem } from "@/lib/api";
import { isWaitingWorkflowRunStatus } from "../workflowRunStatus";
import { WORKFLOW_NODE_TOKENS } from "./workflowNodeTokens";

export interface NodeHeaderProps {
  nodeId: string;
  Icon: LucideIcon;
  iconTokenClass: string;
  title: string;
  subtitle?: string | null;
  isOverview?: boolean;
  status?: WorkflowNodeRunItem["status"];
  isActiveRun?: boolean;
  isCredentialRecoveryWait?: boolean;
  elapsedLabel?: string | null;
  errorCount?: number;
  errorTooltip?: string;
  errorAriaLabel?: string;
  warningCount?: number;
  warningTooltip?: string;
  warningAriaLabel?: string;
  maskingRuleCount?: number;
}

/**
 * Zone 1 — Unified Node Header.
 * Single visual specification across all node types:
 * low-saturation type icon + crisp title + compact, orthogonal runtime/validation indicators.
 */
export function NodeHeader({
  nodeId,
  Icon,
  iconTokenClass,
  title,
  subtitle,
  isOverview = false,
  status,
  isActiveRun = false,
  isCredentialRecoveryWait = false,
  elapsedLabel,
  errorCount = 0,
  errorTooltip,
  errorAriaLabel,
  warningCount = 0,
  warningTooltip,
  warningAriaLabel,
  maskingRuleCount = 0,
}: NodeHeaderProps) {
  const isWaiting = isWaitingWorkflowRunStatus(status);
  const iconBox = isOverview ? WORKFLOW_NODE_TOKENS.overviewIconBoxClass : WORKFLOW_NODE_TOKENS.iconBoxClass;
  const typeIcon = (
    <div className={`flex shrink-0 items-center justify-center ${iconBox} ${iconTokenClass}`}>
      {/* Inherit the icon color. Only the accent clips to the inside of the card's 1px border. */}
      <span
        data-node-accent=""
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 overflow-clip rounded-t-[calc(--theme(--radius-xl)-1px)] before:block before:h-[3px] before:bg-current"
      />
      <Icon className={isOverview ? WORKFLOW_NODE_TOKENS.overviewIconSizeClass : WORKFLOW_NODE_TOKENS.iconSizeClass} />
    </div>
  );

  const renderIndicators = () => (
    <div className="flex shrink-0 items-center gap-1">
      {errorCount > 0 ? (
        <span
          data-testid={`wf-node-issue-${nodeId}`}
          data-severity="error"
          title={errorTooltip}
          aria-label={errorAriaLabel}
          className="inline-flex size-5 items-center justify-center rounded-md text-destructive"
        >
          <AlertCircle className="size-3.5" />
        </span>
      ) : warningCount > 0 ? (
        <span
          data-testid={`wf-node-warning-${nodeId}`}
          data-severity="warning"
          title={warningTooltip}
          aria-label={warningAriaLabel}
          className="inline-flex size-5 items-center justify-center rounded-md text-amber-600 dark:text-amber-400"
        >
          <AlertTriangle className="size-3.5" />
        </span>
      ) : null}

      {maskingRuleCount > 0 && (
        <span
          data-testid={`wf-node-masking-badge-${nodeId}`}
          title={`已启用节点级数据脱敏（${maskingRuleCount} 条规则）`}
          className="inline-flex size-5 items-center justify-center rounded-md text-muted-foreground"
        >
          <Shield className="size-3" />
        </span>
      )}

      {status === "RUNNING" ? (
        <span
          data-testid={`wf-node-status-${nodeId}`}
          data-status={status}
          className="inline-flex items-center gap-1 rounded-md border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-medium text-sky-700 dark:text-sky-300"
        >
          <Loader2 className="size-2.5 shrink-0 animate-spin motion-reduce:animate-none" />
          <span>运行中</span>
          {elapsedLabel && <span className="font-mono tabular-nums opacity-85">{elapsedLabel}</span>}
        </span>
      ) : isWaiting ? (
        <span
          data-testid={`wf-node-status-${nodeId}`}
          data-status={status}
          className="inline-flex items-center gap-1 rounded-md border border-amber-500/35 px-1.5 py-0.5 text-[10px] font-medium text-amber-700 dark:text-amber-400"
        >
          <PauseCircle className="size-2.5 shrink-0" />
          <span>{isCredentialRecoveryWait ? "待修复凭证" : status === "WAITING_INPUT" ? "待输入" : "待审批"}</span>
        </span>
      ) : status === "FAILED" ? (
        <span
          data-testid={`wf-node-status-${nodeId}`}
          data-status={status}
          className="inline-flex items-center gap-1 rounded-md border border-destructive/35 bg-destructive/8 px-1.5 py-0.5 text-[10px] font-medium text-destructive"
        >
          <AlertCircle className="size-2.5 shrink-0" />
          <span>失败</span>
        </span>
      ) : status === "COMPLETED" ? (
        <span
          data-testid={`wf-node-status-${nodeId}`}
          data-status={status}
          title="已完成"
          className="inline-flex size-5 items-center justify-center rounded-md text-emerald-600 dark:text-emerald-400"
        >
          <Check className="size-3.5 stroke-[2.25]" aria-label="已完成" />
        </span>
      ) : status === "SKIPPED" ? (
        <span
          data-testid={`wf-node-status-${nodeId}`}
          data-status={status}
          className="inline-flex items-center gap-0.5 rounded-md bg-muted/70 px-1.5 py-0.5 text-[10px] text-muted-foreground"
        >
          <SkipForward className="size-2.5" />
          <span>已跳过</span>
        </span>
      ) : status === "CANCELLED" || status === "CANCELLING" ? (
        <span
          data-testid={`wf-node-status-${nodeId}`}
          data-status={status}
          className="inline-flex items-center gap-0.5 rounded-md bg-muted/70 px-1.5 py-0.5 text-[10px] text-muted-foreground"
        >
          <Ban className="size-2.5" />
          <span>{status === "CANCELLING" ? "取消中" : "已取消"}</span>
        </span>
      ) : (status === "PENDING" || status === "READY") && isActiveRun ? (
        <span
          data-testid={`wf-node-status-${nodeId}`}
          data-status={status}
          title="等待上游节点执行"
          className="inline-flex items-center gap-0.5 rounded-md px-1 py-0.5 text-[10px] text-muted-foreground"
        >
          <Clock className="size-2.5" />
          <span>待执行</span>
        </span>
      ) : null}
    </div>
  );

  if (isOverview) {
    return (
      <div className={WORKFLOW_NODE_TOKENS.overviewHeaderPaddingClass}>
        <div className="flex items-start gap-2.5">
          {typeIcon}
          <div className="min-w-0 flex-1">
            <div className={`line-clamp-2 ${WORKFLOW_NODE_TOKENS.overviewTitleClass}`}>{title}</div>
            <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
              {subtitle && <span className="truncate">{subtitle}</span>}
              {renderIndicators()}
            </div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className={`flex items-center gap-2 ${WORKFLOW_NODE_TOKENS.headerPaddingClass}`}>
      {typeIcon}
      <div className="min-w-0 flex-1">
        <div className={`truncate ${WORKFLOW_NODE_TOKENS.titleClass}`} title={title}>
          {title}
        </div>
      </div>
      {renderIndicators()}
    </div>
  );
}
