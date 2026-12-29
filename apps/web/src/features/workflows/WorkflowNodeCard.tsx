"use client";

import { useStore, type Node, type NodeProps } from "@xyflow/react";
import { AlertCircle, ArrowRight, UserCheck } from "lucide-react";
import React, { createContext, memo, useContext, useEffect, useState } from "react";

import type {
  WorkflowDSL,
  WorkflowNodeRunItem,
  WorkflowNodeSpec,
  WorkflowRunItem,
} from "@/lib/api";
import { nodeSpecIcon } from "./WorkflowCard";
import { isActiveWorkflowRunStatus, isWaitingWorkflowRunStatus } from "./workflowRunStatus";
import {
  conditionBranchesOf,
  formatConditionPreview,
  formatDurationMs,
  formatNodeMetricSummary,
  formatTokenCount,
  HUMAN_REVIEW_BRANCHES,
  incomingNodes,
  nodeDisplayLabel,
  nodeLabels,
  type StepLocation,
  type VariableBinding,
  type WorkflowGraph,
  type WorkflowHighlightSet,
  type WorkflowHoverFocus,
} from "./workflowGraph";
import type { LocalizedNodeIssue } from "./workflowValidation";
import { BaseWorkflowNode } from "./nodes/BaseWorkflowNode";
import { NodeHeader } from "./nodes/NodeHeader";
import { NodePortRow } from "./nodes/NodePortRow";
import { NodeStatusFooter } from "./nodes/NodeStatusFooter";
import { nodeIconTokenFor, resolveNodeRuntimeChrome } from "./nodes/workflowNodeTokens";

/** Zoom threshold below which nodes & edges switch to high-contrast overview LOD. */
export const WORKFLOW_OVERVIEW_ZOOM_THRESHOLD = 0.62;

/** Decoupled hover-highlight context so hovering variables/branches never calls setRfNodes/setRfEdges. */
export const WorkflowHighlightContext = createContext<WorkflowHighlightSet | null>(null);

const EMPTY_CONSUMER_MAP = new Map<string, Array<{ targetNodeId: string; targetNodeTitle: string }>>();
const EMPTY_HANDLE_SET = new Set<string>();

export interface FlowNodeData extends Record<string, unknown> {
  spec: WorkflowNodeSpec;
  dsl: WorkflowDSL;
  graph: WorkflowGraph;
  nodeRun?: WorkflowNodeRunItem;
  runStatus?: WorkflowRunItem["status"];
  runLabel?: string;
  issues?: LocalizedNodeIssue[];
  readOnly?: boolean;
  highlighted?: boolean;
  dimmed?: boolean;
  highlightedHandles?: string[];
  modelNameMap?: Record<string, string>;
  spaceNameMap?: Record<string, string>;
  memberNameMap?: Record<string, string>;
  onQuickAdd?: (location: StepLocation) => void;
  onFocusNode?: (nodeId: string) => void;
  onHoverFocus?: (focus: WorkflowHoverFocus | null) => void;
}

const OUTPUT_FORMAT_LABELS: Record<string, string> = {
  html: "HTML",
  markdown: "Markdown",
  docx: "Word",
  xlsx: "Excel",
  pptx: "PPT",
  json: "JSON",
  text: "纯文本",
};

const HTTP_SCENARIO_SHORT_LABELS: Record<string, string> = {
  xiaohongshu: "小红书",
  x_twitter: "X",
  douyin: "抖音",
  web_traffic: "网站流量",
  ecommerce: "电商行情",
  maps_reviews: "地图点评",
  custom_web: "自定义网页",
  github_public: "GitHub",
  custom_api: "HTTP API",
};

const PARSE_MODE_LABELS: Record<string, string> = {
  auto: "自动识别",
  table: "表格数据",
  template: "模板结构",
  text: "纯文本",
};

function formatLiveElapsed(ms: number): string {
  const totalSec = Math.max(0, Math.floor(ms / 1000));
  if (totalSec < 60) return `${totalSec}s`;
  const mins = Math.floor(totalSec / 60);
  const sec = totalSec % 60;
  if (mins < 60) return `${mins}m${String(sec).padStart(2, "0")}s`;
  const hours = Math.floor(mins / 60);
  const remMins = mins % 60;
  if (hours < 24) return `${hours}h${String(remMins).padStart(2, "0")}m`;
  const days = Math.floor(hours / 24);
  return `${days}d${hours % 24}h`;
}

/**
 * Ticks strictly once per second ONLY while the node is actively RUNNING with a valid started_at timestamp.
 * Immediately cleans up on unmount or status change.
 */
function useLiveElapsedMs(active: boolean, startedAt: string | null | undefined): number | null {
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

function ConfigMetaRow({
  left,
  right,
  monoLeft = false,
}: {
  left: React.ReactNode;
  right?: React.ReactNode;
  monoLeft?: boolean;
}) {
  return (
    <div className="flex items-center justify-between gap-2 text-[11px]">
      <span className={`min-w-0 truncate text-foreground/90 ${monoLeft ? "font-mono" : "font-medium"}`}>
        {left}
      </span>
      {right !== undefined && right !== null && (
        <span className="shrink-0 font-mono text-[10px] text-muted-foreground">{right}</span>
      )}
    </div>
  );
}

function InlineConfigError({ text, testId }: { text: string; testId?: string }) {
  return (
    <div
      data-testid={testId}
      className="flex items-center gap-1.5 rounded-md border border-destructive/25 bg-destructive/5 px-2 py-1 text-[10.5px] text-destructive"
    >
      <AlertCircle className="size-3 shrink-0" />
      <span className="truncate">{text}</span>
    </div>
  );
}

function BindingRow({
  binding,
  consumerNodeId,
  index,
  onHoverFocus,
}: {
  binding: VariableBinding;
  consumerNodeId: string;
  index: number;
  onHoverFocus?: (focus: WorkflowHoverFocus | null) => void;
}) {
  return (
    <div
      data-testid={index === 0 ? `wf-var-binding-${consumerNodeId}` : `wf-var-binding-${consumerNodeId}-${index}`}
      onMouseEnter={() =>
        onHoverFocus?.({
          kind: "var",
          path: binding.path,
          sourceNodeId: binding.sourceNodeId,
          consumerNodeId,
        })
      }
      onMouseLeave={() => onHoverFocus?.({ kind: "node", nodeId: consumerNodeId })}
      title={binding.sourceNodeTitle ? `来源：${binding.sourceNodeTitle} (${binding.path})` : binding.path}
      className="flex min-w-0 items-center justify-between gap-2 rounded-md bg-muted/45 px-2 py-1 text-[10.5px] transition-colors duration-150 ease-out hover:bg-muted/75 motion-reduce:transition-none"
    >
      <span className="max-w-[78px] shrink-0 truncate font-mono text-[10px] text-muted-foreground">
        {binding.paramName || "{x}"}
      </span>
      <span className="min-w-0 truncate text-foreground/85">{binding.displaySource}</span>
    </div>
  );
}

function OutputChipsRow({
  nodeId,
  fields,
  consumerMap,
  onHoverFocus,
}: {
  nodeId: string;
  fields: Array<{ name: string; type: string }>;
  consumerMap: Map<string, Array<{ targetNodeId: string; targetNodeTitle: string }>>;
  onHoverFocus?: (focus: WorkflowHoverFocus | null) => void;
}) {
  if (fields.length === 0) return null;
  const visible = fields.slice(0, 3);
  const overflow = fields.length - visible.length;
  return (
    <div className="flex flex-wrap items-center gap-1">
      <span className="text-[10px] text-muted-foreground">输出</span>
      {visible.map((f) => {
        const consumers = consumerMap.get(f.name) ?? [];
        const hasConsumers = consumers.length > 0;
        return (
          <span
            key={f.name}
            onMouseEnter={() => onHoverFocus?.({ kind: "output", sourceNodeId: nodeId, fieldName: f.name })}
            onMouseLeave={() => onHoverFocus?.({ kind: "node", nodeId })}
            title={
              hasConsumers
                ? `被 ${consumers.map((c) => c.targetNodeTitle).join("、")} 引用`
                : `${f.name} (${f.type})`
            }
            className="inline-flex max-w-[112px] items-center gap-1 rounded bg-muted/60 px-1.5 py-0.5 font-mono text-[10px] text-foreground/85 transition-colors duration-150 ease-out hover:bg-muted motion-reduce:transition-none"
          >
            <span className="truncate">{f.name}</span>
            {hasConsumers && (
              <span className="shrink-0 font-sans text-[9px] text-muted-foreground">→{consumers.length}</span>
            )}
          </span>
        );
      })}
      {overflow > 0 && <span className="text-[10px] text-muted-foreground">+{overflow}</span>}
    </div>
  );
}

/**
 * Unified enterprise workflow node card built on BaseWorkflowNode + 4 conditional zones
 * (Header / Configuration / Outputs / Runtime Status).
 */
export const WorkflowNodeCard = memo(function WorkflowNodeCard({ data, selected }: NodeProps<Node<FlowNodeData>>) {
  const {
    spec,
    dsl,
    graph,
    nodeRun,
    runStatus,
    runLabel,
    issues,
    readOnly,
    modelNameMap,
    spaceNameMap,
    memberNameMap,
    onQuickAdd,
    onHoverFocus,
  } = data;

  const highlightSet = useContext(WorkflowHighlightContext);
  const isOverview = useStore((s) => (s.transform[2] || 1) < WORKFLOW_OVERVIEW_ZOOM_THRESHOLD);
  const highlighted = Boolean(highlightSet && highlightSet.nodeIds.has(spec.id));
  const dimmed = Boolean(highlightSet && !highlightSet.nodeIds.has(spec.id));
  const status = nodeRun?.status;
  const isRunning = status === "RUNNING";
  const elapsedMs = useLiveElapsedMs(isRunning, nodeRun?.started_at);
  const elapsedLabel = elapsedMs !== null ? formatLiveElapsed(elapsedMs) : null;

  const Icon = nodeSpecIcon(spec.type, spec.http_entry_kind);
  const iconTokenClass = nodeIconTokenFor(spec.type, spec.http_entry_kind);
  const nodeTitle = spec.title || nodeLabels[spec.type];

  const isCondition = spec.type === "condition";
  const isHumanReview = spec.type === "human_review";
  const isInput = spec.type === "input";
  const isOutput = spec.type === "output";
  const isBranched = isCondition || isHumanReview;

  const isCredentialRecoveryWait =
    status === "WAITING_INPUT" && nodeRun?.pending_interaction?.kind === "credential_recovery";
  const isActiveRun = isActiveWorkflowRunStatus(runStatus);
  const isWaitingStatus = isWaitingWorkflowRunStatus(status);

  const conditionPorts = isCondition ? conditionBranchesOf(spec) : [];
  const reviewPorts = isHumanReview ? HUMAN_REVIEW_BRANCHES : [];
  const approverLabels = isHumanReview
    ? (spec.reviewer_principal_ids ?? []).map((pid) => memberNameMap?.[pid] || pid)
    : [];

  const errorIssues = (issues ?? []).filter((i) => i.severity === "error");
  const warningIssues = (issues ?? []).filter((i) => i.severity === "warning");
  const errorTooltip = errorIssues
    .map((i) => `${i.fieldLabel ? `${i.fieldLabel}：` : ""}${i.message}`)
    .join("\n");
  const warningTooltip = warningIssues
    .map((i) => `${i.fieldLabel ? `${i.fieldLabel}：` : ""}${i.message}`)
    .join("\n");
  const isDisconnected = errorIssues.some((i) => i.code === "disconnected_node");

  const maskingRuleCount = spec.masking_policy?.enabled
    ? (spec.masking_policy.presets?.length ?? 0) +
      (spec.masking_policy.target_fields?.length ?? 0) +
      (spec.masking_policy.custom_patterns?.length ?? 0)
    : 0;

  const chrome = resolveNodeRuntimeChrome({
    status,
    selected,
    highlighted,
    dimmed,
    hasConfigErrors: errorIssues.length > 0,
    isDisconnected,
    isOverview,
  });

  const bindings = graph.bindings.get(spec.id) ?? [];
  const outputFields = graph.outputs.get(spec.id) ?? [];
  const consumerMap = graph.byField.get(spec.id) ?? EMPTY_CONSUMER_MAP;
  const highlightedHandleSet = highlightSet?.handleKeys ?? EMPTY_HANDLE_SET;

  const metricSummary = formatNodeMetricSummary(nodeRun);
  const metrics = nodeRun?.metrics;
  const metricDetailLines: string[] = [];
  if (nodeRun && metricSummary) {
    const head = [
      runLabel ? `运行 ${runLabel}` : null,
      nodeRun.attempt > 1 ? `第 ${nodeRun.attempt} 轮` : "第 1 轮",
    ]
      .filter(Boolean)
      .join(" · ");
    metricDetailLines.push(head);
    const durStr = formatDurationMs(metrics?.duration_ms);
    const waitStr = formatDurationMs(metrics?.wait_duration_ms);
    if (waitStr && (metrics?.wait_duration_ms ?? 0) > 0) metricDetailLines.push(`人工等待：${waitStr}`);
    if (durStr) metricDetailLines.push(`执行耗时：${durStr}`);
    if (metrics?.model) metricDetailLines.push(`模型：${metrics.model}`);
    if (metrics?.usage) {
      const u = metrics.usage;
      const parts: string[] = [];
      if (typeof u.input_tokens === "number") parts.push(`输入 ${formatTokenCount(u.input_tokens)}`);
      if (typeof u.output_tokens === "number") parts.push(`输出 ${formatTokenCount(u.output_tokens)}`);
      if (typeof u.cached_tokens === "number" && u.cached_tokens > 0) {
        parts.push(`缓存 ${formatTokenCount(u.cached_tokens)}`);
      }
      if (typeof u.total_tokens === "number") parts.push(`合计 ${formatTokenCount(u.total_tokens)}`);
      if (parts.length) metricDetailLines.push(`Tokens：${parts.join(" / ")}`);
    }
    if (typeof metrics?.result_count === "number") {
      metricDetailLines.push(`检索命中：${metrics.result_count} 条`);
    }
    if (typeof metrics?.http_status === "number" && metrics.http_status > 0) {
      metricDetailLines.push(`HTTP 状态码：${metrics.http_status}`);
    }
  }

  // Concise active wait/running note for Zone 4 when no finished metrics exist yet
  const activeStatusNote =
    status === "WAITING_APPROVAL"
      ? approverLabels.length > 0
        ? `等待 ${approverLabels.slice(0, 2).join("、")} 审批`
        : "等待人工审批"
      : status === "WAITING_INPUT"
        ? isCredentialRecoveryWait
          ? "等待修复连接器凭证"
          : "等待人工输入"
        : status === "RUNNING"
          ? elapsedLabel
            ? `正在执行 · ${elapsedLabel}`
            : "正在执行"
          : null;

  const hasRuntimeFooter =
    !isOverview &&
    Boolean(
      (nodeRun?.status === "FAILED" && nodeRun.error_message) ||
        (metricSummary && nodeRun) ||
        activeStatusNote,
    );

  // Zone 1: Unified Header
  const headerNode = (
    <NodeHeader
      nodeId={spec.id}
      Icon={Icon}
      iconTokenClass={iconTokenClass}
      title={nodeTitle}
      subtitle={nodeDisplayLabel(spec)}
      isOverview={isOverview}
      status={status}
      isActiveRun={isActiveRun}
      isCredentialRecoveryWait={isCredentialRecoveryWait}
      elapsedLabel={elapsedLabel}
      errorCount={errorIssues.length}
      errorTooltip={errorTooltip}
      errorAriaLabel={`待完善配置：${errorIssues.map((i) => i.fieldLabel || i.message).join("、")}`}
      warningCount={warningIssues.length}
      warningTooltip={warningTooltip}
      warningAriaLabel={`配置提醒：${warningIssues.map((i) => i.fieldLabel || i.message).join("、")}`}
      maskingRuleCount={maskingRuleCount}
    />
  );

  // Branch port rows (shared across both Overview LOD and Detail LOD for pixel-exact handle anchors)
  const renderConditionPorts = () => (
    <>
      {conditionPorts.map((port, idx) => {
        const caseSpec =
          spec.cases && spec.cases.length > 0
            ? spec.cases.find((c) => c.id === port.id)
            : idx === 0
              ? { id: "true", label: "IF", expression: spec.expression ?? "" }
              : null;
        const logicTag = port.isElse ? "ELSE" : idx === 0 ? "IF" : `ELIF ${idx}`;
        const hasCustomLabel =
          !port.isElse &&
          Boolean(port.label) &&
          port.label !== "满足" &&
          port.label !== "IF" &&
          !port.label.startsWith("ELIF");
        const missingExpr = !port.isElse && !caseSpec?.expression?.trim();
        const exprPreview =
          port.isElse || missingExpr ? null : formatConditionPreview(dsl, caseSpec?.expression, graph);
        const handleActive = highlightedHandleSet.has(`${spec.id}:${port.id}`);
        const isLast = idx === conditionPorts.length - 1;

        return (
          <NodePortRow
            key={port.id}
            handleId={port.id}
            testId={`wf-cond-case-${spec.id}-${port.id}`}
            label={port.isElse ? null : hasCustomLabel ? port.label : `CASE ${idx + 1}`}
            tag={logicTag}
            detail={exprPreview}
            detailTitle={caseSpec?.expression || exprPreview || undefined}
            errorText={missingExpr ? "未配置条件" : null}
            rightAlignOnly={port.isElse}
            muted={port.isElse}
            roundedBottom={isLast && !hasRuntimeFooter}
            isOverview={isOverview}
            active={handleActive}
            selected={selected}
            readOnly={readOnly}
            quickAddTitle={`在「${port.label}」分支添加节点`}
            quickAddAriaLabel={`在 ${nodeTitle} ${port.label}分支添加节点`}
            onQuickAdd={onQuickAdd ? () => onQuickAdd({ source: spec.id, branch: port.id }) : undefined}
            onMouseEnter={() => onHoverFocus?.({ kind: "branch", sourceNodeId: spec.id, branchId: port.id })}
            onMouseLeave={() => onHoverFocus?.({ kind: "node", nodeId: spec.id })}
          />
        );
      })}
    </>
  );

  const renderHumanReviewPorts = () => (
    <>
      {reviewPorts.map((port, idx) => {
        const isReject = port.id === "rejected";
        const handleActive = highlightedHandleSet.has(`${spec.id}:${port.id}`);
        const isLast = idx === reviewPorts.length - 1;
        return (
          <NodePortRow
            key={port.id}
            handleId={port.id}
            testId={`wf-review-branch-${spec.id}-${port.id}`}
            label={port.label}
            tag={isReject ? "REJECT" : "PASS"}
            muted={isReject}
            roundedBottom={isLast && !hasRuntimeFooter}
            isOverview={isOverview}
            active={handleActive}
            selected={selected}
            readOnly={readOnly}
            quickAddTitle={`在「${port.label}」出口添加节点`}
            quickAddAriaLabel={`在 ${nodeTitle} ${port.label}出口添加节点`}
            onQuickAdd={onQuickAdd ? () => onQuickAdd({ source: spec.id, branch: port.id }) : undefined}
            onMouseEnter={() => onHoverFocus?.({ kind: "branch", sourceNodeId: spec.id, branchId: port.id })}
            onMouseLeave={() => onHoverFocus?.({ kind: "node", nodeId: spec.id })}
          />
        );
      })}
    </>
  );

  // Overview LOD: compact header + branch ports (only for branched nodes)
  if (isOverview) {
    return (
      <BaseWorkflowNode
        nodeId={spec.id}
        nodeTitle={nodeTitle}
        chrome={chrome}
        selected={selected}
        highlighted={highlighted}
        dimmed={dimmed}
        isOverview
        isDisconnected={isDisconnected}
        hasTargetHandle={!isInput}
        hasDefaultSourceHandle={!isBranched && !isOutput}
        readOnly={readOnly}
        onMouseEnter={() => onHoverFocus?.({ kind: "node", nodeId: spec.id })}
        onMouseLeave={() => onHoverFocus?.(null)}
        header={headerNode}
        outputs={isCondition ? renderConditionPorts() : isHumanReview ? renderHumanReviewPorts() : null}
        fullBleedOutputs={isBranched}
      />
    );
  }

  // Detail LOD: Build Zone 2 (Configuration) and Zone 3 (Outputs) strictly on demand
  let configurationNode: React.ReactNode = null;
  let outputsNode: React.ReactNode = null;
  let fullBleedOutputs = false;

  const hasDownstreamConsumer = outputFields.some((f) => (consumerMap.get(f.name)?.length ?? 0) > 0);

  if (spec.type === "input") {
    const inputFmt = (dsl.input_contract?.format ?? "json").toUpperCase();
    const inputMeta =
      dsl.input_contract?.format === "xml"
        ? `${inputFmt} <${dsl.input_contract.xml_root || "request"}>`
        : inputFmt;
    configurationNode = (
      <>
        <ConfigMetaRow left={inputMeta} right={dsl.input_contract?.carry_files ? "携带文件" : "纯报文"} monoLeft />
        {outputFields.length === 0 ? (
          <div className="text-[10.5px] text-muted-foreground">点击配置运行时输入字段</div>
        ) : (
          <div className="space-y-1">
            {outputFields.slice(0, 4).map((f) => (
              <div
                key={f.name}
                onMouseEnter={() => onHoverFocus?.({ kind: "output", sourceNodeId: spec.id, fieldName: f.name })}
                onMouseLeave={() => onHoverFocus?.({ kind: "node", nodeId: spec.id })}
                className="flex items-center justify-between gap-2 rounded-md bg-muted/40 px-2 py-0.5 text-[10.5px]"
              >
                <span className="truncate font-mono text-foreground/90">{f.name}</span>
                <span className="shrink-0 font-mono text-[9.5px] text-muted-foreground">
                  {f.required ? "必填 · " : ""}
                  {f.type}
                </span>
              </div>
            ))}
            {outputFields.length > 4 && (
              <div className="px-0.5 text-[10px] text-muted-foreground">+{outputFields.length - 4} 个字段</div>
            )}
          </div>
        )}
      </>
    );
  } else if (spec.type === "human_review") {
    // Strictly show ONLY approver, compact rule summary (when present), and dual output ports —
    // never render truncated approval prompt template strings on the canvas card.
    const ruleSummaryParts: string[] = [];
    if (spec.require_reason_on_reject) ruleSummaryParts.push("驳回必填原因");
    if ((spec.review_attachment_sources?.length ?? 0) > 0) ruleSummaryParts.push("带附件审核");
    if ((spec.notify_channels?.length ?? 0) > 0) ruleSummaryParts.push(`${spec.notify_channels!.length} 项外部通知`);
    if ((spec.review_fields?.length ?? 0) > 0) ruleSummaryParts.push(`${spec.review_fields!.length} 项审核表单`);
    if (spec.allow_skip) ruleSummaryParts.push("允许跳过");

    const approverDisplay =
      approverLabels.length > 0
        ? approverLabels.length <= 2
          ? approverLabels.join("、")
          : `${approverLabels.slice(0, 2).join("、")} +${approverLabels.length - 2}`
        : "任意有权限成员";

    configurationNode = (
      <>
        <div className="flex items-center gap-1.5 text-[11px] text-foreground/90">
          <UserCheck className="size-3 shrink-0 text-muted-foreground" />
          <span className="truncate font-medium" title={approverLabels.join("、") || "任意有权限成员"}>
            {approverDisplay}
          </span>
        </div>
        {ruleSummaryParts.length > 0 && (
          <div className="truncate text-[10px] text-muted-foreground" title={ruleSummaryParts.join(" · ")}>
            {ruleSummaryParts.slice(0, 3).join(" · ")}
          </div>
        )}
      </>
    );
    outputsNode = renderHumanReviewPorts();
    fullBleedOutputs = true;
  } else if (spec.type === "condition") {
    // Dynamic height driven strictly by actual branch rows; local inline error on empty branches.
    outputsNode = renderConditionPorts();
    fullBleedOutputs = true;
  } else if (spec.type === "llm") {
    const modelLabel =
      (spec.model_id && modelNameMap?.[spec.model_id]) ||
      (spec.model_id && spec.model_id !== "default" ? spec.model_id : "默认模型");
    const missingInstruction = !spec.instruction?.trim();
    configurationNode = (
      <>
        <ConfigMetaRow left={modelLabel} right={spec.response_format === "json_schema" ? "JSON" : "TEXT"} />
        {missingInstruction && <InlineConfigError text="未配置提示词" testId={`wf-inline-error-${spec.id}`} />}
        {bindings.slice(0, 2).map((b, i) => (
          <BindingRow key={`${b.path}-${i}`} binding={b} consumerNodeId={spec.id} index={i} onHoverFocus={onHoverFocus} />
        ))}
        {bindings.length > 2 && (
          <div className="text-[10px] text-muted-foreground">+{bindings.length - 2} 个变量引用</div>
        )}
      </>
    );
    if (spec.response_format === "json_schema" || hasDownstreamConsumer) {
      outputsNode = (
        <OutputChipsRow nodeId={spec.id} fields={outputFields} consumerMap={consumerMap} onHoverFocus={onHoverFocus} />
      );
    }
  } else if (spec.type === "code") {
    const missingCode = !spec.code?.trim() || !/\bdef\s+main\s*\(/.test(spec.code);
    configurationNode = (
      <>
        <ConfigMetaRow left="Python" right={bindings.length > 0 ? `${bindings.length} 项输入` : "沙箱执行"} monoLeft />
        {missingCode && <InlineConfigError text="未配置 def main() 代码" testId={`wf-inline-error-${spec.id}`} />}
        {bindings.slice(0, 2).map((b, i) => (
          <BindingRow key={`${b.path}-${i}`} binding={b} consumerNodeId={spec.id} index={i} onHoverFocus={onHoverFocus} />
        ))}
      </>
    );
    if (outputFields.length > 0 && (outputFields[0]?.name !== "output" || hasDownstreamConsumer)) {
      outputsNode = (
        <OutputChipsRow nodeId={spec.id} fields={outputFields} consumerMap={consumerMap} onHoverFocus={onHoverFocus} />
      );
    }
  } else if (spec.type === "knowledge") {
    const spaceLabel =
      (spec.knowledge_space_ids ?? []).length > 0
        ? (spec.knowledge_space_ids ?? [])
            .slice(0, 2)
            .map((id) => spaceNameMap?.[id] || (id === "base" ? "默认知识库" : id))
            .join("、")
        : "全部可见知识库";
    const missingQuery = !spec.query?.trim() && !spec.instruction?.trim();
    configurationNode = (
      <>
        <ConfigMetaRow
          left={spaceLabel}
          right={(spec.knowledge_space_ids?.length ?? 0) > 2 ? `+${spec.knowledge_space_ids!.length - 2}` : undefined}
        />
        {missingQuery ? (
          <InlineConfigError text="未配置查询内容" testId={`wf-inline-error-${spec.id}`} />
        ) : bindings.length > 0 ? (
          bindings
            .slice(0, 2)
            .map((b, i) => (
              <BindingRow
                key={`${b.path}-${i}`}
                binding={b}
                consumerNodeId={spec.id}
                index={i}
                onHoverFocus={onHoverFocus}
              />
            ))
        ) : spec.query ? (
          <div className="truncate font-mono text-[10px] text-muted-foreground">{spec.query}</div>
        ) : null}
      </>
    );
    if (hasDownstreamConsumer) {
      outputsNode = (
        <OutputChipsRow
          nodeId={spec.id}
          fields={outputFields.slice(0, 2)}
          consumerMap={consumerMap}
          onHoverFocus={onHoverFocus}
        />
      );
    }
  } else if (spec.type === "file_parse") {
    const missingSource = !spec.file_source?.trim() && !(spec.file_ids?.length ?? 0);
    configurationNode = (
      <>
        <ConfigMetaRow
          left={PARSE_MODE_LABELS[spec.parse_mode ?? "auto"] ?? "自动识别"}
          right={(spec.file_ids?.length ?? 0) > 0 ? `${spec.file_ids!.length} 个固定文件` : undefined}
        />
        {missingSource ? (
          <InlineConfigError text="未配置来源文件" testId={`wf-inline-error-${spec.id}`} />
        ) : bindings.length > 0 ? (
          bindings
            .slice(0, 2)
            .map((b, i) => (
              <BindingRow
                key={`${b.path}-${i}`}
                binding={b}
                consumerNodeId={spec.id}
                index={i}
                onHoverFocus={onHoverFocus}
              />
            ))
        ) : spec.file_source ? (
          <div className="truncate font-mono text-[10px] text-muted-foreground">{spec.file_source}</div>
        ) : null}
      </>
    );
    if (hasDownstreamConsumer) {
      outputsNode = (
        <OutputChipsRow
          nodeId={spec.id}
          fields={outputFields.slice(0, 3)}
          consumerMap={consumerMap}
          onHoverFocus={onHoverFocus}
        />
      );
    }
  } else if (spec.type === "tool") {
    const missingTool = !spec.tool_name?.trim();
    configurationNode = (
      <>
        {missingTool ? (
          <InlineConfigError text="未选择工具" testId={`wf-inline-error-${spec.id}`} />
        ) : (
          <ConfigMetaRow left={spec.tool_name!} right={spec.has_side_effect ? "写操作" : undefined} monoLeft />
        )}
        {bindings.slice(0, 2).map((b, i) => (
          <BindingRow key={`${b.path}-${i}`} binding={b} consumerNodeId={spec.id} index={i} onHoverFocus={onHoverFocus} />
        ))}
      </>
    );
    if (hasDownstreamConsumer) {
      outputsNode = (
        <OutputChipsRow
          nodeId={spec.id}
          fields={outputFields.slice(0, 2)}
          consumerMap={consumerMap}
          onHoverFocus={onHoverFocus}
        />
      );
    }
  } else if (spec.type === "subworkflow") {
    const missingSub = !spec.subworkflow_id?.trim();
    configurationNode = (
      <>
        {missingSub ? (
          <InlineConfigError text="未选择目标子工作流" testId={`wf-inline-error-${spec.id}`} />
        ) : (
          <ConfigMetaRow left={spec.subworkflow_name || spec.subworkflow_id!} right="子流程" />
        )}
        {bindings.slice(0, 2).map((b, i) => (
          <BindingRow key={`${b.path}-${i}`} binding={b} consumerNodeId={spec.id} index={i} onHoverFocus={onHoverFocus} />
        ))}
      </>
    );
    if (hasDownstreamConsumer) {
      outputsNode = (
        <OutputChipsRow
          nodeId={spec.id}
          fields={outputFields.slice(0, 2)}
          consumerMap={consumerMap}
          onHoverFocus={onHoverFocus}
        />
      );
    }
  } else if (spec.type === "http_request") {
    const scenarioLabel =
      (spec.http_scenario && HTTP_SCENARIO_SHORT_LABELS[spec.http_scenario]) || nodeDisplayLabel(spec);
    configurationNode = (
      <>
        <ConfigMetaRow left={`${spec.http_method || "GET"} · ${scenarioLabel}`} right="已禁用" monoLeft />
        {spec.http_url && (
          <div title={spec.http_url} className="truncate font-mono text-[10px] text-muted-foreground">
            {spec.http_url}
          </div>
        )}
      </>
    );
  } else if (spec.type === "output") {
    const outEntries = Object.entries(spec.output_fields ?? {});
    const outFmt = (spec.output_contract?.format ?? "json").toUpperCase();
    const outHead =
      spec.output_contract?.format === "xml"
        ? `${outFmt} <${spec.output_contract.xml_root || "response"}>`
        : outEntries.length > 0
          ? `${outFmt} · ${outEntries.length} 字段`
          : `${outFmt} · ${OUTPUT_FORMAT_LABELS[spec.artifact_type ?? "markdown"] ?? spec.artifact_type ?? "文本"}`;
    configurationNode = (
      <ConfigMetaRow
        left={outHead}
        right={spec.output_contract?.carry_files ? "含文件" : spec.artifact_filename || "响应体"}
        monoLeft
      />
    );
    if (outEntries.length > 0) {
      outputsNode = (
        <div className="space-y-1">
          {outEntries.slice(0, 4).map(([fname, fspec]) => (
            <div
              key={fname}
              className="flex items-center justify-between gap-2 rounded-md bg-muted/40 px-2 py-0.5 text-[10.5px]"
            >
              <span className="truncate font-mono text-foreground/90">{fname}</span>
              <span className="max-w-[110px] truncate font-mono text-[9.5px] text-muted-foreground">
                {fspec.type || "string"}
              </span>
            </div>
          ))}
          {outEntries.length > 4 && (
            <div className="px-0.5 text-[10px] text-muted-foreground">+{outEntries.length - 4} 个输出字段</div>
          )}
        </div>
      );
    } else if (bindings.length > 0) {
      outputsNode = (
        <div className="space-y-1">
          {bindings.slice(0, 3).map((b, i) => (
            <BindingRow
              key={`${b.path}-${i}`}
              binding={b}
              consumerNodeId={spec.id}
              index={i}
              onHoverFocus={onHoverFocus}
            />
          ))}
          {bindings.length > 3 && (
            <div className="text-[10px] text-muted-foreground">+{bindings.length - 3} 个来源变量</div>
          )}
        </div>
      );
    } else {
      outputsNode = (
        <div className="flex items-center gap-1 text-[10.5px] text-muted-foreground">
          <ArrowRight className="size-3 shrink-0" />
          <span className="truncate">汇总直接上游节点输出</span>
        </div>
      );
    }
  } else if (spec.type === "merge") {
    const incomingSources = incomingNodes(graph, spec.id);
    if (incomingSources.length > 0) {
      configurationNode = (
        <div className="truncate text-[10.5px] text-muted-foreground">
          汇总 {incomingSources.length} 条分支：{incomingSources.map((s) => s.title || s.id).join("、")}
        </div>
      );
    }
  } else if (spec.type === "parallel") {
    const outgoingTargets = (graph.outgoing.get(spec.id) ?? [])
      .filter(({ edge }) => edge.edge_kind !== "loop_back")
      .map(({ edge }) => graph.byId.get(edge.target))
      .filter((n): n is WorkflowNodeSpec => Boolean(n));
    if (outgoingTargets.length > 0) {
      configurationNode = (
        <div className="truncate text-[10.5px] text-muted-foreground">
          并行 {outgoingTargets.length} 条分支：{outgoingTargets.map((t) => t.title || t.id).join("、")}
        </div>
      );
    }
  }

  const runtimeFooterNode = hasRuntimeFooter ? (
    <NodeStatusFooter
      nodeId={spec.id}
      nodeRun={nodeRun}
      statusDotClass={chrome.statusDotClass}
      metricSummary={metricSummary}
      metricDetailLines={metricDetailLines}
      activeStatusNote={activeStatusNote}
      errorMessage={nodeRun?.error_message}
    />
  ) : null;

  return (
    <BaseWorkflowNode
      nodeId={spec.id}
      nodeTitle={nodeTitle}
      chrome={chrome}
      selected={selected}
      highlighted={highlighted}
      dimmed={dimmed}
      isDisconnected={isDisconnected}
      hasTargetHandle={!isInput}
      hasDefaultSourceHandle={!isBranched && !isOutput}
      readOnly={readOnly}
      onQuickAdd={onQuickAdd ? () => onQuickAdd({ source: spec.id }) : undefined}
      onMouseEnter={() => onHoverFocus?.({ kind: "node", nodeId: spec.id })}
      onMouseLeave={() => onHoverFocus?.(null)}
      header={headerNode}
      configuration={configurationNode}
      outputs={outputsNode}
      fullBleedOutputs={fullBleedOutputs}
      runtimeStatus={runtimeFooterNode}
    />
  );
});
