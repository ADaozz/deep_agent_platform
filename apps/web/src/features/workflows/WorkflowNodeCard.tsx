"use client";

import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  Check,
  Loader2,
  Plus,
  ShieldCheck,
} from "lucide-react";
import React, { createContext, memo, useContext } from "react";

import type {
  WorkflowDSL,
  WorkflowNodeRunItem,
  WorkflowNodeSpec,
  WorkflowNodeType,
} from "@/lib/api";
import { nodeTypeIcon } from "./WorkflowCard";
import {
  conditionBranchesOf,
  formatConditionPreview,
  formatDurationMs,
  formatNodeMetricSummary,
  formatTokenCount,
  nodeInputBindings,
  nodeLabels,
  nodeOutputConsumers,
  nodeOutputFields,
  type StepLocation,
  type VariableBinding,
  type WorkflowHighlightSet,
  type WorkflowHoverFocus,
} from "./workflowGraph";
import type { LocalizedNodeIssue } from "./workflowValidation";

/** Decoupled hover-highlight context so hovering variables/branches never calls setRfNodes/setRfEdges. */
export const WorkflowHighlightContext = createContext<WorkflowHighlightSet | null>(null);

export const NODE_ICON_TONES: Record<WorkflowNodeType, string> = {
  input: "bg-sky-500 text-white",
  llm: "bg-indigo-500 text-white",
  code: "bg-cyan-600 text-white",
  knowledge: "bg-emerald-500 text-white",
  tool: "bg-blue-500 text-white",
  condition: "bg-violet-500 text-white",
  parallel: "bg-cyan-500 text-white",
  merge: "bg-purple-500 text-white",
  human_review: "bg-amber-500 text-white",
  output: "bg-teal-500 text-white",
};

export interface FlowNodeData extends Record<string, unknown> {
  spec: WorkflowNodeSpec;
  dsl: WorkflowDSL;
  nodeRun?: WorkflowNodeRunItem;
  runLabel?: string;
  issues?: LocalizedNodeIssue[];
  readOnly?: boolean;
  highlighted?: boolean;
  dimmed?: boolean;
  highlightedHandles?: string[];
  modelNameMap?: Record<string, string>;
  spaceNameMap?: Record<string, string>;
  onQuickAdd?: (location: StepLocation) => void;
  onFocusNode?: (nodeId: string) => void;
  onHoverFocus?: (focus: WorkflowHoverFocus | null) => void;
}

const OUTPUT_FORMAT_LABELS: Record<string, string> = {
  markdown: "Markdown",
  docx: "Word (.docx)",
  xlsx: "Excel (.xlsx)",
  json: "JSON",
  text: "纯文本",
};

function BindingRow({
  binding,
  consumerNodeId,
  onFocusNode,
  onHoverFocus,
}: {
  binding: VariableBinding;
  consumerNodeId: string;
  onFocusNode?: (nodeId: string) => void;
  onHoverFocus?: (focus: WorkflowHoverFocus | null) => void;
}) {
  const clickable = Boolean(binding.sourceNodeId && onFocusNode);
  return (
    <div
      data-testid={`wf-var-binding-${consumerNodeId}`}
      onMouseEnter={() =>
        onHoverFocus?.({
          kind: "var",
          path: binding.path,
          sourceNodeId: binding.sourceNodeId,
          consumerNodeId,
        })
      }
      onMouseLeave={() => onHoverFocus?.(null)}
      onClick={(e) => {
        if (!clickable || !binding.sourceNodeId) return;
        e.stopPropagation();
        onFocusNode?.(binding.sourceNodeId);
      }}
      title={clickable ? `点击定位到「${binding.sourceNodeTitle}」` : binding.path}
      className={`nodrag flex min-w-0 items-center justify-between gap-1.5 rounded-md bg-muted/55 px-2 py-1 text-[10.5px] transition-colors ${
        clickable ? "cursor-pointer hover:bg-muted" : ""
      }`}
    >
      {binding.paramName ? (
        <span className="shrink-0 truncate font-mono text-muted-foreground max-w-[74px]">{binding.paramName}</span>
      ) : (
        <span className="shrink-0 font-mono text-muted-foreground/75">{`{x}`}</span>
      )}
      <span className="flex min-w-0 items-center gap-1 truncate text-foreground/90">
        {binding.paramName && <span className="shrink-0 text-muted-foreground/60">←</span>}
        <span className="truncate font-medium">{binding.displaySource}</span>
      </span>
    </div>
  );
}

function OutputChipsRow({
  nodeId,
  fields,
  consumerMap,
  onFocusNode,
  onHoverFocus,
}: {
  nodeId: string;
  fields: Array<{ name: string; type: string }>;
  consumerMap: Map<string, Array<{ targetNodeId: string; targetNodeTitle: string }>>;
  onFocusNode?: (nodeId: string) => void;
  onHoverFocus?: (focus: WorkflowHoverFocus | null) => void;
}) {
  if (fields.length === 0) return null;
  const visible = fields.slice(0, 3);
  const overflow = fields.length - visible.length;
  return (
    <div className="flex flex-wrap items-center gap-1 pt-0.5">
      <span className="text-[10px] text-muted-foreground/80">输出</span>
      {visible.map((f) => {
        const consumers = consumerMap.get(f.name) ?? [];
        const hasConsumers = consumers.length > 0;
        const firstTarget = consumers[0];
        return (
          <button
            key={f.name}
            type="button"
            onMouseEnter={() => onHoverFocus?.({ kind: "output", sourceNodeId: nodeId, fieldName: f.name })}
            onMouseLeave={() => onHoverFocus?.(null)}
            onClick={(e) => {
              if (!firstTarget || !onFocusNode) return;
              e.stopPropagation();
              onFocusNode(firstTarget.targetNodeId);
            }}
            title={
              hasConsumers
                ? `被 ${consumers.map((c) => c.targetNodeTitle).join("、")} 引用（点击定位）`
                : `${f.name} (${f.type})`
            }
            className={`nodrag inline-flex max-w-[116px] items-center gap-1 rounded bg-muted/65 px-1.5 py-0.5 font-mono text-[10px] text-foreground/85 transition-colors ${
              hasConsumers ? "cursor-pointer hover:bg-indigo-500/12 hover:text-indigo-600 dark:hover:text-indigo-300" : "cursor-default"
            }`}
          >
            <span className="truncate">{f.name}</span>
            {hasConsumers && (
              <span className="shrink-0 font-sans text-[9px] text-muted-foreground">→{consumers.length}</span>
            )}
          </button>
        );
      })}
      {overflow > 0 && <span className="text-[10px] text-muted-foreground">+{overflow}</span>}
    </div>
  );
}

/**
 * Dify & Coze inspired calm, information-dense workflow node card:
 * - Recognizable colored icon + unified neutral surface & selected accent ring
 * - Type-specific body surfacing inputs, bindings, model/spaces/code keys, and neutral IF/ELIF/ELSE ports
 * - Compact real execution metrics footer (duration, tokens, hits, wait vs exec) strictly for executed nodes
 */
export const WorkflowNodeCard = memo(function WorkflowNodeCard({ data, selected }: NodeProps<Node<FlowNodeData>>) {
  const {
    spec,
    dsl,
    nodeRun,
    runLabel,
    issues,
    readOnly,
    modelNameMap,
    spaceNameMap,
    onQuickAdd,
    onFocusNode,
    onHoverFocus,
  } = data;

  const highlightSet = useContext(WorkflowHighlightContext);
  const highlighted = Boolean(highlightSet && highlightSet.nodeIds.has(spec.id));
  const dimmed = Boolean(highlightSet && !highlightSet.nodeIds.has(spec.id));
  const status = nodeRun?.status;
  const Icon = nodeTypeIcon(spec.type);
  const isCondition = spec.type === "condition";
  const isInput = spec.type === "input";
  const isOutput = spec.type === "output";
  const conditionPorts = isCondition ? conditionBranchesOf(spec) : [];
  const errorIssues = (issues ?? []).filter((i) => i.severity === "error");
  const issueTooltip = errorIssues
    .map((i) => `${i.fieldLabel ? `${i.fieldLabel}：` : ""}${i.message}`)
    .join("\n");

  const bindings = nodeInputBindings(dsl, spec);
  const outputFields = nodeOutputFields(dsl, spec);
  const consumers = nodeOutputConsumers(dsl, spec.id);
  const consumerMap = new Map<string, Array<{ targetNodeId: string; targetNodeTitle: string }>>();
  for (const c of consumers) {
    const key = c.fieldName.split(".")[0];
    const list = consumerMap.get(key) ?? [];
    if (!list.some((x) => x.targetNodeId === c.targetNodeId)) {
      list.push({ targetNodeId: c.targetNodeId, targetNodeTitle: c.targetNodeTitle });
    }
    consumerMap.set(key, list);
  }

  const metricSummary = formatNodeMetricSummary(nodeRun);
  const metrics = nodeRun?.metrics;
  const highlightedHandleSet = highlightSet?.handleKeys ?? new Set<string>();

  const borderClass =
    status === "RUNNING"
      ? "border-indigo-500 ring-1 ring-indigo-500/35"
      : status === "FAILED"
        ? "border-destructive/80 ring-1 ring-destructive/20"
        : selected
          ? "border-indigo-500 ring-1 ring-indigo-500/35"
          : highlighted
            ? "border-indigo-500/80 ring-1 ring-indigo-500/25"
            : status === "WAITING_APPROVAL" || status === "WAITING_INPUT"
              ? "border-amber-500/70"
              : "border-border/85 hover:border-foreground/25";

  const statusDotClass =
    status === "COMPLETED"
      ? "bg-emerald-500"
      : status === "RUNNING"
        ? "animate-pulse bg-indigo-500"
        : status === "WAITING_APPROVAL" || status === "WAITING_INPUT"
          ? "bg-amber-500"
          : status === "FAILED"
            ? "bg-destructive"
            : "bg-muted-foreground/50";

  // Build hover breakdown tooltip for the execution metrics footer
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
  }

  const incomingSources =
    spec.type === "merge" || spec.type === "parallel"
      ? dsl.edges
          .filter((e) => e.target === spec.id && e.edge_kind !== "loop_back")
          .map((e) => dsl.nodes.find((n) => n.id === e.source))
          .filter((n): n is WorkflowNodeSpec => Boolean(n))
      : [];

  return (
    <div
      data-testid={`wf-node-${spec.id}`}
      data-highlighted={highlighted ? "true" : "false"}
      data-dimmed={dimmed ? "true" : "false"}
      className={`group/wfnode relative w-[264px] rounded-2xl border bg-card text-card-foreground shadow-[0_1px_2px_rgba(0,0,0,0.04)] transition-[border-color,box-shadow,opacity] duration-150 dark:bg-[#252629] ${borderClass} ${
        dimmed ? "opacity-35" : status === "SKIPPED" ? "opacity-55" : ""
      }`}
    >
      {/* Left incoming handle (all non-input nodes) */}
      {!isInput && (
        <Handle
          type="target"
          position={Position.Left}
          className="!-left-[6px] !top-[26px] !size-2.5 !border-2 !border-card !bg-muted-foreground/65 transition-all hover:!scale-125 hover:!bg-indigo-500 dark:!border-[#252629]"
        />
      )}

      {/* Default right outgoing handle (all non-condition nodes) */}
      {!isCondition && (
        <>
          <Handle
            type="source"
            position={Position.Right}
            className={`!-right-[6px] !top-[26px] !size-2.5 !border-2 !border-card transition-all hover:!scale-125 hover:!bg-indigo-500 dark:!border-[#252629] ${
              selected || highlighted ? "!bg-indigo-500" : "!bg-muted-foreground/65"
            }`}
          />
          {!readOnly && onQuickAdd && !isOutput && (
            <button
              type="button"
              title="添加下游分支步骤"
              aria-label={`在 ${spec.title || spec.id} 后添加步骤`}
              onClick={(e) => {
                e.stopPropagation();
                onQuickAdd({ source: spec.id });
              }}
              className="nodrag nopan absolute -right-7 top-[26px] flex size-5 -translate-y-1/2 cursor-pointer items-center justify-center rounded-full border border-border bg-background text-muted-foreground opacity-0 shadow-xs transition-opacity hover:border-indigo-500 hover:bg-indigo-500 hover:text-white group-hover/wfnode:opacity-100"
            >
              <Plus className="size-3" />
            </button>
          )}
        </>
      )}

      {/* Zone A: Unified Node Header */}
      <div className="flex items-center gap-2.5 px-3 py-2.5">
        <div
          className={`flex size-7 shrink-0 items-center justify-center rounded-lg shadow-2xs ${NODE_ICON_TONES[spec.type]}`}
        >
          <Icon className="size-3.5" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="truncate text-[13px] font-semibold leading-tight text-foreground">
            {spec.title || nodeLabels[spec.type]}
          </div>
          {spec.title && spec.title !== nodeLabels[spec.type] && isInput && outputFields.length === 0 && (
            <div className="truncate text-[10.5px] text-muted-foreground">{nodeLabels[spec.type]}</div>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {errorIssues.length > 0 && (
            <span
              data-testid={`wf-node-issue-${spec.id}`}
              title={issueTooltip}
              aria-label={`待完善配置：${errorIssues.map((i) => i.fieldLabel || i.message).join("、")}`}
              className="inline-flex size-5 items-center justify-center rounded-full bg-amber-500/14 text-amber-600 dark:text-amber-400"
            >
              <AlertTriangle className="size-3.5" />
            </span>
          )}
          {status === "RUNNING" ? (
            <Loader2 className="size-3.5 animate-spin text-indigo-500" aria-label="执行中" />
          ) : status === "COMPLETED" ? (
            <Check className="size-3.5 text-emerald-600 dark:text-emerald-400" aria-label="已完成" />
          ) : status === "WAITING_APPROVAL" || status === "WAITING_INPUT" ? (
            <ShieldCheck className="size-3.5 text-amber-500" aria-label="等待确认" />
          ) : status === "FAILED" ? (
            <AlertCircle className="size-3.5 text-destructive" aria-label="执行失败" />
          ) : null}
        </div>
      </div>

      {/* Zone B: Type-Specific Structured Body */}
      <div className="space-y-1.5 px-3 pb-2.5 text-[11px]">
        {/* INPUT NODE */}
        {spec.type === "input" && (
          <>
            {outputFields.length === 0 ? (
              <div className="rounded-md bg-muted/45 px-2 py-1 text-[10.5px] text-muted-foreground">
                暂无输入参数（点击配置）
              </div>
            ) : (
              <>
                {outputFields.slice(0, 4).map((field) => {
                  const usedBy = consumerMap.get(field.name) ?? [];
                  return (
                    <div
                      key={field.name}
                      onMouseEnter={() =>
                        onHoverFocus?.({ kind: "output", sourceNodeId: spec.id, fieldName: field.name })
                      }
                      onMouseLeave={() => onHoverFocus?.(null)}
                      onClick={(e) => {
                        if (!usedBy[0] || !onFocusNode) return;
                        e.stopPropagation();
                        onFocusNode(usedBy[0].targetNodeId);
                      }}
                      title={
                        usedBy.length
                          ? `被 ${usedBy.map((u) => u.targetNodeTitle).join("、")} 引用`
                          : `${field.name} (${field.type})`
                      }
                      className={`nodrag flex items-center justify-between gap-2 rounded-md bg-muted/55 px-2 py-1 text-[10.5px] transition-colors ${
                        usedBy.length ? "cursor-pointer hover:bg-muted" : ""
                      }`}
                    >
                      <span className="flex min-w-0 items-center gap-1 truncate font-mono text-foreground">
                        <span className="text-muted-foreground/75">{`{x}`}</span>
                        <span className="truncate">{field.name}</span>
                      </span>
                      <span className="flex shrink-0 items-center gap-1.5 text-[10px] text-muted-foreground">
                        {field.required && <span className="font-medium text-foreground/70">必填</span>}
                        <span>{field.type}</span>
                      </span>
                    </div>
                  );
                })}
                {outputFields.length > 4 && (
                  <div className="px-1 text-[10px] text-muted-foreground">+{outputFields.length - 4} 个输入变量</div>
                )}
              </>
            )}
          </>
        )}

        {/* LLM NODE */}
        {spec.type === "llm" && (
          <>
            <div className="flex items-center justify-between gap-1.5 rounded-md bg-muted/55 px-2 py-1 text-[10.5px]">
              <span className="truncate font-medium text-foreground/90">
                {(spec.model_id && modelNameMap?.[spec.model_id]) ||
                  (spec.model_id && spec.model_id !== "default" ? spec.model_id : "默认模型")}
              </span>
              <span className="flex shrink-0 items-center gap-1 text-[10px] text-muted-foreground">
                {spec.response_format === "json_schema" ? "JSON" : "TEXT"}
              </span>
            </div>
            {bindings.slice(0, 2).map((b, i) => (
              <BindingRow
                key={`${b.path}-${i}`}
                binding={b}
                consumerNodeId={spec.id}
                onFocusNode={onFocusNode}
                onHoverFocus={onHoverFocus}
              />
            ))}
            {bindings.length > 2 && (
              <div className="px-1 text-[10px] text-muted-foreground">+{bindings.length - 2} 个变量引用</div>
            )}
            <OutputChipsRow
              nodeId={spec.id}
              fields={outputFields}
              consumerMap={consumerMap}
              onFocusNode={onFocusNode}
              onHoverFocus={onHoverFocus}
            />
          </>
        )}

        {/* CONDITION NODE (Neutral IF / ELIF / ELSE with pixel-aligned per-row source handles) */}
        {spec.type === "condition" && (
          <div className="space-y-1.5">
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
                port.label &&
                port.label !== "满足" &&
                port.label !== "IF" &&
                !port.label.startsWith("ELIF");
              const exprPreview = port.isElse ? null : formatConditionPreview(dsl, caseSpec?.expression);
              const handleActive = highlightedHandleSet.has(`${spec.id}:${port.id}`);

              return (
                <div
                  key={port.id}
                  data-testid={`wf-cond-case-${spec.id}-${port.id}`}
                  onMouseEnter={() => onHoverFocus?.({ kind: "branch", sourceNodeId: spec.id, branchId: port.id })}
                  onMouseLeave={() => onHoverFocus?.(null)}
                  className={`relative rounded-lg px-2 py-1.5 transition-colors ${
                    port.isElse
                      ? "flex items-center justify-between bg-muted/35"
                      : "space-y-1 bg-muted/55"
                  } ${handleActive ? "ring-1 ring-indigo-500/45" : ""}`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-[10px] text-muted-foreground">
                      {port.isElse ? "其余情况" : hasCustomLabel ? port.label : `CASE ${idx + 1}`}
                    </span>
                    <span className="shrink-0 font-mono text-[10.5px] font-semibold text-foreground/85">
                      {logicTag}
                    </span>
                  </div>
                  {!port.isElse && exprPreview && (
                    <div
                      title={caseSpec?.expression || exprPreview}
                      className="truncate font-mono text-[10px] text-foreground/80"
                    >
                      {exprPreview}
                    </div>
                  )}

                  {/* Right-aligned source Handle pinned directly to this CASE row */}
                  <Handle
                    id={port.id}
                    type="source"
                    position={Position.Right}
                    className={`!-right-[18px] !top-1/2 !size-2.5 !border-2 !border-card transition-all hover:!scale-125 hover:!bg-indigo-500 dark:!border-[#252629] ${
                      handleActive || selected ? "!bg-indigo-500" : "!bg-muted-foreground/65"
                    }`}
                  />
                  {!readOnly && onQuickAdd && (
                    <button
                      type="button"
                      title={`在「${port.label}」分支添加步骤`}
                      aria-label={`在 ${spec.title || spec.id} ${port.label}分支添加步骤`}
                      onClick={(e) => {
                        e.stopPropagation();
                        onQuickAdd({ source: spec.id, branch: port.id });
                      }}
                      className="nodrag nopan absolute -right-[38px] top-1/2 flex size-5 -translate-y-1/2 cursor-pointer items-center justify-center rounded-full border border-border bg-background text-muted-foreground opacity-0 shadow-xs transition-opacity hover:border-indigo-500 hover:bg-indigo-500 hover:text-white group-hover/wfnode:opacity-100"
                    >
                      <Plus className="size-3" />
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {/* KNOWLEDGE NODE */}
        {spec.type === "knowledge" && (
          <>
            <div className="flex items-center justify-between gap-1.5 rounded-md bg-muted/55 px-2 py-1 text-[10.5px]">
              <span className="truncate font-medium text-foreground/90">
                {(spec.knowledge_space_ids ?? []).length > 0
                  ? (spec.knowledge_space_ids ?? [])
                      .slice(0, 2)
                      .map((id) => spaceNameMap?.[id] || (id === "base" ? "默认知识库" : id))
                      .join("、")
                  : "全部可见知识库"}
              </span>
              {(spec.knowledge_space_ids ?? []).length > 2 && (
                <span className="shrink-0 text-[10px] text-muted-foreground">
                  +{(spec.knowledge_space_ids ?? []).length - 2}
                </span>
              )}
            </div>
            {bindings.length > 0 ? (
              bindings.slice(0, 2).map((b, i) => (
                <BindingRow
                  key={`${b.path}-${i}`}
                  binding={b}
                  consumerNodeId={spec.id}
                  onFocusNode={onFocusNode}
                  onHoverFocus={onHoverFocus}
                />
              ))
            ) : spec.query ? (
              <div className="truncate rounded-md bg-muted/45 px-2 py-1 text-[10.5px] text-muted-foreground">
                query: {spec.query}
              </div>
            ) : null}
            <OutputChipsRow
              nodeId={spec.id}
              fields={outputFields.slice(0, 2)}
              consumerMap={consumerMap}
              onFocusNode={onFocusNode}
              onHoverFocus={onHoverFocus}
            />
          </>
        )}

        {/* TOOL NODE */}
        {spec.type === "tool" && (
          <>
            <div className="flex items-center justify-between gap-1.5 rounded-md bg-muted/55 px-2 py-1 text-[10.5px]">
              <span className="truncate font-mono font-medium text-foreground/90">
                {spec.tool_name || "未选择工具"}
              </span>
              {spec.has_side_effect && (
                <span className="shrink-0 text-[9.5px] text-muted-foreground">写操作</span>
              )}
            </div>
            {bindings.slice(0, 2).map((b, i) => (
              <BindingRow
                key={`${b.path}-${i}`}
                binding={b}
                consumerNodeId={spec.id}
                onFocusNode={onFocusNode}
                onHoverFocus={onHoverFocus}
              />
            ))}
            <OutputChipsRow
              nodeId={spec.id}
              fields={outputFields.slice(0, 1)}
              consumerMap={consumerMap}
              onFocusNode={onFocusNode}
              onHoverFocus={onHoverFocus}
            />
          </>
        )}

        {/* CODE NODE */}
        {spec.type === "code" && (
          <>
            <div className="flex items-center justify-between gap-1.5 rounded-md bg-muted/55 px-2 py-1 text-[10.5px]">
              <span className="font-mono font-medium text-foreground/90">Python</span>
              <span className="text-[10px] text-muted-foreground">
                {bindings.length > 0 ? `${bindings.length} 项输入` : "沙箱执行"}
              </span>
            </div>
            {bindings.slice(0, 2).map((b, i) => (
              <BindingRow
                key={`${b.path}-${i}`}
                binding={b}
                consumerNodeId={spec.id}
                onFocusNode={onFocusNode}
                onHoverFocus={onHoverFocus}
              />
            ))}
            <OutputChipsRow
              nodeId={spec.id}
              fields={outputFields}
              consumerMap={consumerMap}
              onFocusNode={onFocusNode}
              onHoverFocus={onHoverFocus}
            />
          </>
        )}

        {/* HUMAN REVIEW NODE */}
        {spec.type === "human_review" && (
          <>
            <div className="line-clamp-2 rounded-md bg-muted/55 px-2 py-1 text-[10.5px] leading-snug text-foreground/85">
              {spec.review_prompt || "等待人工审批确认"}
            </div>
            {bindings.slice(0, 1).map((b, i) => (
              <BindingRow
                key={`${b.path}-${i}`}
                binding={b}
                consumerNodeId={spec.id}
                onFocusNode={onFocusNode}
                onHoverFocus={onHoverFocus}
              />
            ))}
            <div className="flex flex-wrap items-center gap-1.5 pt-0.5 text-[10px] text-muted-foreground">
              {(spec.review_fields?.length ?? 0) > 0 && <span>{spec.review_fields!.length} 项表单</span>}
              {spec.allow_skip && <span>可跳过</span>}
              <OutputChipsRow
                nodeId={spec.id}
                fields={outputFields.slice(0, 2)}
                consumerMap={consumerMap}
                onFocusNode={onFocusNode}
                onHoverFocus={onHoverFocus}
              />
            </div>
          </>
        )}

        {/* OUTPUT NODE */}
        {spec.type === "output" && (
          <>
            <div className="flex items-center justify-between gap-1.5 rounded-md bg-muted/55 px-2 py-1 text-[10.5px]">
              <span className="truncate font-medium text-foreground/90">
                {OUTPUT_FORMAT_LABELS[spec.artifact_type ?? "markdown"] ?? spec.artifact_type ?? "Markdown"}
              </span>
              {spec.artifact_filename && (
                <span className="truncate max-w-[120px] font-mono text-[10px] text-muted-foreground">
                  {spec.artifact_filename}
                </span>
              )}
            </div>
            {bindings.length > 0 ? (
              <>
                {bindings.slice(0, 3).map((b, i) => (
                  <BindingRow
                    key={`${b.path}-${i}`}
                    binding={b}
                    consumerNodeId={spec.id}
                    onFocusNode={onFocusNode}
                    onHoverFocus={onHoverFocus}
                  />
                ))}
                {bindings.length > 3 && (
                  <div className="px-1 text-[10px] text-muted-foreground">+{bindings.length - 3} 个来源变量</div>
                )}
              </>
            ) : (
              <div className="flex items-center gap-1 px-1 text-[10px] text-muted-foreground">
                <ArrowRight className="size-3 shrink-0" />
                <span className="truncate">汇总直接上游节点输出</span>
              </div>
            )}
          </>
        )}

        {/* MERGE / PARALLEL NODE */}
        {(spec.type === "merge" || spec.type === "parallel") && (
          <div className="rounded-md bg-muted/55 px-2 py-1 text-[10.5px] text-muted-foreground">
            {incomingSources.length > 0
              ? `汇总 ${incomingSources.length} 条分支：${incomingSources.map((s) => s.title || s.id).join("、")}`
              : nodeLabels[spec.type]}
          </div>
        )}
      </div>

      {/* Zone C: Compact Real Execution Metrics Footer (strictly hidden for un-run nodes) */}
      {metricSummary && nodeRun && (
        <div
          data-testid={`wf-node-metrics-${spec.id}`}
          title={metricDetailLines.join("\n")}
          className="group/metrics relative flex items-center justify-between gap-2 border-t border-border/55 px-3 py-1.5 text-[10.5px] text-muted-foreground"
        >
          <span className="flex min-w-0 items-center gap-1.5 truncate">
            <span className={`size-1.5 shrink-0 rounded-full ${statusDotClass}`} />
            <span className="truncate tabular-nums">{metricSummary}</span>
          </span>
          {nodeRun.attempt > 1 && (
            <span className="shrink-0 rounded bg-muted px-1 py-0.25 text-[9.5px] tabular-nums text-muted-foreground">
              第 {nodeRun.attempt} 轮
            </span>
          )}

          {/* Hover breakdown popover (zero visual clutter at rest) */}
          {metricDetailLines.length > 1 && (
            <div className="pointer-events-none absolute bottom-full left-2 z-30 mb-1.5 hidden w-56 rounded-xl border border-border bg-popover p-2.5 text-[10.5px] leading-relaxed text-popover-foreground shadow-md group-hover/metrics:block">
              {metricDetailLines.map((line, i) => (
                <div key={i} className={i === 0 ? "mb-1 font-medium text-foreground" : "tabular-nums text-muted-foreground"}>
                  {line}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
});
