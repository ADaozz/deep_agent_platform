"use client";

import { AlertTriangle, ArrowUpRight, ChevronDown, ChevronRight, Plus, Repeat, RotateCcw, ShieldCheck, Trash2, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import {
  AnimatedSegmentedTabs,
  type SegmentedTabItem,
} from "@/components/ui/motion/animated-disclosure";
import { SelectMenu } from "@/components/ui/select-menu";
import { type WorkflowNodeRunItem } from "@/lib/api";
import { nodeSpecIcon, nodeTypeIcon } from "./WorkflowCard";
import { fieldClass, MappingFields, Section } from "./WorkflowFields";
import {
  buildWorkflowGraph,
  canDeleteNode,
  formatNodeMetricSummary,
  nodeDisplayLabel,
  nodeLabels,
  NODE_ICON_TONES,
  nodeNextSteps,
  removeEdge,
  type StepLocation,
  type WorkflowGraph,
  type WorkflowHoverFocus,
  type WorkflowVariable,
} from "./workflowGraph";
import { WorkflowNodeSettings, type NodeSettingsProps } from "./WorkflowNodeSettings";
import { WorkflowMaskingSection } from "./WorkflowMaskingSection";
import { LoopBackEdgeEditor } from "./WorkflowLoopEditor";
import { NodeExecutionDetailsSection } from "./WorkflowNodeExecution";
import { isWaitingWorkflowRunStatus } from "./workflowRunStatus";
import type { WorkflowRuntimeInteraction } from "./runtimeInteraction";

export { parseConditionExpression, serializeConditionRules, type ConditionRule } from "./workflowConditions";

const FAILURE_POLICY_OPTIONS: Array<{ value: "fail" | "skip" | "fallback"; label: string }> = [
  { value: "fail", label: "失败时中止流程" },
  { value: "skip", label: "跳过当前节点继续" },
  { value: "fallback", label: "使用兜底文本继续" },
];

export type WorkflowInspectorSectionTab = "basic" | "advanced" | "execution";

interface InspectorProps extends NodeSettingsProps {
  graph?: WorkflowGraph;
  selectedRunNode: WorkflowNodeRunItem | null;
  selectedRunId?: string | null;
  pendingInteraction?: WorkflowRuntimeInteraction | null;
  onOpenRuntimeInteraction?: (nodeId: string) => void;
  requestedSectionTab?: { tab: WorkflowInspectorSectionTab; seq: number } | null;
  onSectionTabChange?: (tab: WorkflowInspectorSectionTab) => void;
  onSelectNode: (nodeId: string) => void;
  onHoverFocus?: (focus: WorkflowHoverFocus | null) => void;
  onDeleteNode: (nodeId: string) => void;
  onOpenStepPicker: (loc: StepLocation) => void;
  onResumeFailed: (nodeId: string) => void;
  onRetryRun?: (nodeId?: string) => void;
  onRecoverCredential?: (nodeId: string, pending: Record<string, unknown>, openWizard?: boolean) => void;
  onDownloadFile: (fileId: string, filename?: string) => void;
  onOpenSubworkflowRun?: (subWorkflowId: string, subRunId: string) => void;
}

export function WorkflowNodeInspector(props: InspectorProps) {
  const {
    session,
    dsl,
    graph: prepared,
    spec,
    readOnly,
    scopedVariables,
    nodeIssues,
    selectedRunNode,
    selectedRunId,
    pendingInteraction,
    onOpenRuntimeInteraction,
    requestedSectionTab,
    onSectionTabChange,
    onUpdateNode,
    onCommitDsl,
    onSelectNode,
    onHoverFocus,
    onDeleteNode,
    onOpenStepPicker,
    onResumeFailed,
    onRetryRun,
    onRecoverCredential,
    onDownloadFile,
    onOpenSubworkflowRun,
  } = props;
  const graph = useMemo(() => prepared ?? buildWorkflowGraph(dsl), [dsl, prepared]);
  const Icon = nodeSpecIcon(spec.type, spec.http_entry_kind);
  const [sectionTab, setSectionTab] = useState<WorkflowInspectorSectionTab>(
    requestedSectionTab?.tab ?? "basic",
  );
  const [bindingsExpanded, setBindingsExpanded] = useState(false);
  const [outputsExpanded, setOutputsExpanded] = useState(false);

  useEffect(() => {
    setBindingsExpanded(false);
    setOutputsExpanded(false);
  }, [spec.id]);

  useEffect(() => {
    if (requestedSectionTab?.tab) {
      setSectionTab(requestedSectionTab.tab);
    }
  }, [requestedSectionTab?.tab, requestedSectionTab?.seq]);

  const handleTabChange = (next: WorkflowInspectorSectionTab) => {
    setSectionTab(next);
    onSectionTabChange?.(next);
  };

  const errorIssues = nodeIssues.filter((i) => i.severity === "error");
  const warningIssues = nodeIssues.filter((i) => i.severity === "warning");
  const deletable = canDeleteNode(dsl, spec.id);
  const outputs = graph.outputs.get(spec.id) ?? [];
  const inputBindings = graph.bindings.get(spec.id) ?? [];
  const outputConsumers = graph.consumers.get(spec.id) ?? [];
  const nextStepGroups = useMemo(() => nodeNextSteps(dsl, spec, graph), [dsl, spec, graph]);
  const metricSummary = useMemo(() => formatNodeMetricSummary(selectedRunNode), [selectedRunNode]);
  const hasLoopEdges = useMemo(
    () => dsl.edges.some((e) => e.source === spec.id && e.edge_kind === "loop_back"),
    [dsl.edges, spec.id],
  );
  const stateWriteVariables = useMemo<WorkflowVariable[]>(
    () => [
      { path: "output", label: "当前节点输出文本", group: "当前节点", kind: "string" },
      ...(spec.type === "llm" && spec.response_format === "json_schema"
        ? Object.keys(spec.output_schema ?? {}).map((k) => ({
            path: k,
            label: k,
            group: "当前节点",
            kind: "string",
          }))
        : []),
      ...scopedVariables,
    ],
    [spec.type, spec.response_format, spec.output_schema, scopedVariables],
  );

  const hasExecutionRecord = Boolean(
    selectedRunNode &&
      (selectedRunNode.status !== "PENDING" ||
        selectedRunNode.attempt > 0 ||
        (selectedRunNode.logs?.length ?? 0) > 0),
  );
  const hasAdvancedConfig = Boolean(
    spec.masking_policy?.enabled ||
      hasLoopEdges ||
      spec.temperature != null ||
      (spec.failure_policy && spec.failure_policy.on_error !== "fail") ||
      Object.keys(spec.state_updates ?? {}).length > 0 ||
      Object.keys(spec.input_mapping ?? {}).length > 0,
  );
  const maskingCandidateFields = useMemo(
    () =>
      [
        ...Object.keys(dsl.inputs ?? {}),
        ...Object.keys(spec.output_fields ?? {}),
        ...Object.keys(spec.output_schema ?? {}),
      ].filter((v, idx, arr) => arr.indexOf(v) === idx),
    [dsl.inputs, spec.output_fields, spec.output_schema],
  );
  const supportsMasking = !["http_request", "parallel", "merge", "condition"].includes(spec.type);
  const executionDotClass = !hasExecutionRecord || !selectedRunNode
    ? null
    : selectedRunNode.status === "FAILED"
      ? "bg-destructive"
      : selectedRunNode.status === "RUNNING"
        ? "bg-sky-500"
        : isWaitingWorkflowRunStatus(selectedRunNode.status)
          ? "bg-amber-500"
          : selectedRunNode.status === "COMPLETED"
            ? "bg-emerald-500"
            : "bg-muted-foreground/60";

  const basicDotClass =
    errorIssues.length > 0
      ? "bg-destructive"
      : warningIssues.length > 0
        ? "bg-amber-500"
        : null;

  const inspectorTabItems = useMemo<SegmentedTabItem<WorkflowInspectorSectionTab>[]>(
    () => [
      {
        id: "basic",
        label: "基础设置",
        testId: "workflow-inspector-tab-basic",
        badge: basicDotClass ? (
          <span className={`size-1.5 shrink-0 rounded-full ${basicDotClass}`} />
        ) : undefined,
      },
      {
        id: "advanced",
        label: "高级设置",
        testId: "workflow-inspector-tab-advanced",
        badge: hasAdvancedConfig ? (
          <span className="size-1.5 shrink-0 rounded-full bg-foreground/55" />
        ) : undefined,
      },
      {
        id: "execution",
        label: "执行详情",
        testId: "workflow-inspector-tab-execution",
        badge: executionDotClass ? (
          <span className={`size-1.5 shrink-0 rounded-full ${executionDotClass}`} />
        ) : undefined,
      },
    ],
    [basicDotClass, hasAdvancedConfig, executionDotClass],
  );

  return (
    <div className="space-y-4">
      {/* Node Header */}
      <div className="space-y-3 border-b border-border/60 pb-3">
        <div className="flex items-start gap-2.5">
          <div
            className={`mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-xl shadow-2xs ${NODE_ICON_TONES[spec.type]}`}
          >
            <Icon className="size-4" />
          </div>
          <div className="min-w-0 flex-1">
            <input
              type="text"
              aria-label="节点名称"
              disabled={readOnly}
              value={spec.title ?? ""}
              placeholder={nodeLabels[spec.type]}
              onChange={(e) => onUpdateNode({ title: e.target.value })}
              className="w-full rounded-md border border-transparent bg-transparent px-1 py-0.5 text-[13.5px] font-semibold text-foreground outline-none transition-colors hover:border-border/70 hover:bg-muted/40 focus:border-indigo-500/70 focus:bg-background disabled:opacity-70"
            />
            <div className="flex items-center gap-1.5 px-1 text-[11px] text-muted-foreground">
              <span>{nodeDisplayLabel(spec)}</span>
              <span className="opacity-40">·</span>
              <span className="font-mono text-[10px] opacity-75">{spec.id}</span>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            {selectedRunNode?.status === "FAILED" && sectionTab !== "execution" && (
              <button
                type="button"
                title="重试该节点"
                onClick={() => onResumeFailed(spec.id)}
                className="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-destructive/10 px-2 py-1 text-[11px] text-destructive hover:bg-destructive/20"
              >
                <RotateCcw className="size-3" /> 重试
              </button>
            )}
            <button
              type="button"
              aria-label="删除节点"
              title={!deletable ? "输入节点为工作流起点，不可删除" : "删除节点"}
              disabled={readOnly || !deletable}
              onClick={() => onDeleteNode(spec.id)}
              className="cursor-pointer rounded-lg p-1.5 text-muted-foreground hover:bg-destructive/10 hover:text-destructive disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Trash2 className="size-3.5" />
            </button>
          </div>
        </div>

        {/* Unified 3-Tab Switcher with AnimatedSegmentedTabs (180ms ease-out, zero bounce) */}
        <AnimatedSegmentedTabs
          items={inspectorTabItems}
          value={sectionTab}
          onValueChange={handleTabChange}
          ariaLabel="节点配置分组"
          testId="workflow-inspector-tabs"
          size="sm"
        />

        {pendingInteraction && onOpenRuntimeInteraction && (
          <div
            data-testid="workflow-inspector-return-interaction-cue"
            className={`flex items-center justify-between gap-2 rounded-md border bg-card px-2.5 py-1.5 text-[11px] ${
              pendingInteraction.severity === "waiting"
                ? "border-amber-500/40"
                : "border-destructive/40"
            }`}
          >
            <span
              className={`inline-flex min-w-0 items-center gap-1.5 truncate font-medium ${
                pendingInteraction.severity === "waiting"
                  ? "text-amber-700 dark:text-amber-400"
                  : "text-destructive"
              }`}
            >
              <ShieldCheck className="size-3.5 shrink-0" />
              <span className="truncate">{pendingInteraction.categoryLabel}</span>
            </span>
            <button
              type="button"
              onClick={() => onOpenRuntimeInteraction(spec.id)}
              className="inline-flex shrink-0 cursor-pointer items-center gap-0.5 rounded-md border border-border bg-background px-2 py-0.5 text-[11px] font-medium text-foreground transition-colors duration-150 hover:bg-muted"
            >
              <span>返回交互面板</span>
              <ArrowUpRight className="size-3 text-muted-foreground" />
            </button>
          </div>
        )}
      </div>

      {sectionTab === "basic" && (
        <fieldset key={`${spec.id}-basic`} disabled={readOnly} className="min-w-0">
          <div className="space-y-4">
            {/* Error-level validation issues */}
            {errorIssues.length > 0 && (
              <div
                data-testid="workflow-node-issues-banner"
                role="alert"
                className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-destructive/30 bg-destructive/[0.06] px-2.5 py-2 text-[11px] text-destructive"
              >
                <AlertTriangle className="size-3.5 shrink-0" />
                <span className="font-medium">还有 {errorIssues.length} 项必填配置待完善：</span>
                <span className="text-destructive/90">
                  {errorIssues.map((i) => i.fieldLabel || i.message).join("、")}
                </span>
              </div>
            )}

            {/* Warning-level validation issues */}
            {warningIssues.length > 0 && (
              <div
                data-testid="workflow-node-warnings-banner"
                role="status"
                className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-amber-500/30 bg-amber-500/[0.06] px-2.5 py-2 text-[11px] text-amber-800 dark:text-amber-300"
              >
                <AlertTriangle className="size-3.5 shrink-0" />
                <span className="font-medium">{warningIssues.length} 项建议检查：</span>
                <span className="text-amber-900/85 dark:text-amber-200/85">
                  {warningIssues.map((i) => i.fieldLabel || i.message).join("、")}
                </span>
              </div>
            )}

            {/* Input Variable References (compact 1-line bar by default, expand on demand) */}
            {spec.type !== "input" && inputBindings.length > 0 && (
              <div
                data-testid="workflow-inspector-bindings"
                className="rounded-lg border border-border/65 bg-muted/20"
              >
                <button
                  type="button"
                  data-testid="workflow-inspector-bindings-toggle"
                  onClick={() => setBindingsExpanded((v) => !v)}
                  className="flex w-full cursor-pointer items-center justify-between gap-2 px-2.5 py-1.5 text-left text-[11px] text-muted-foreground transition-colors hover:text-foreground"
                >
                  <span className="flex min-w-0 items-center gap-1.5">
                    {bindingsExpanded ? (
                      <ChevronDown className="size-3 shrink-0" />
                    ) : (
                      <ChevronRight className="size-3 shrink-0" />
                    )}
                    <span className="shrink-0 font-medium text-foreground/85">上游引用</span>
                    {!bindingsExpanded && (
                      <span className="truncate font-mono text-[10px] text-muted-foreground">
                        {inputBindings
                          .slice(0, 2)
                          .map((b) => b.displaySource)
                          .join(" · ")}
                        {inputBindings.length > 2 ? ` +${inputBindings.length - 2}` : ""}
                      </span>
                    )}
                  </span>
                  <span className="shrink-0 font-mono text-[10px] tabular-nums text-muted-foreground">
                    {inputBindings.length}
                  </span>
                </button>
                {bindingsExpanded && (
                  <div className="flex flex-wrap gap-1.5 border-t border-border/50 px-2.5 py-2">
                    {inputBindings.map((b, idx) => (
                      <button
                        key={`${b.path}-${idx}`}
                        type="button"
                        onMouseEnter={() =>
                          onHoverFocus?.({
                            kind: "var",
                            path: b.path,
                            sourceNodeId: b.sourceNodeId,
                            consumerNodeId: spec.id,
                          })
                        }
                        onMouseLeave={() => onHoverFocus?.(null)}
                        onClick={() => {
                          if (b.sourceNodeId) onSelectNode(b.sourceNodeId);
                        }}
                        title={b.sourceNodeId ? `定位到「${b.sourceNodeTitle}」` : b.path}
                        className={`inline-flex max-w-full items-center gap-1.5 rounded-md border border-border/75 bg-background px-2 py-1 text-[10.5px] transition-colors ${
                          b.sourceNodeId ? "cursor-pointer hover:border-indigo-500/50 hover:bg-muted" : "cursor-default"
                        }`}
                      >
                        {b.paramName && <span className="font-mono text-muted-foreground">{b.paramName}</span>}
                        <span className="truncate font-medium text-foreground">{b.displaySource}</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}

            <WorkflowNodeSettings {...props} />

            {/* Output Variables (collapsed 1-line summary by default to keep Basic focused) */}
            {outputs.length > 0 && (
              <div
                data-testid="workflow-inspector-outputs"
                className="rounded-lg border border-border/65 bg-muted/20"
              >
                <button
                  type="button"
                  data-testid="workflow-inspector-outputs-toggle"
                  onClick={() => setOutputsExpanded((v) => !v)}
                  className="flex w-full cursor-pointer items-center justify-between gap-2 px-2.5 py-1.5 text-left text-[11px] text-muted-foreground transition-colors hover:text-foreground"
                >
                  <span className="flex min-w-0 items-center gap-1.5">
                    {outputsExpanded ? (
                      <ChevronDown className="size-3 shrink-0" />
                    ) : (
                      <ChevronRight className="size-3 shrink-0" />
                    )}
                    <span className="shrink-0 font-medium text-foreground/85">节点输出变量</span>
                    <span className="font-mono text-[10px] tabular-nums">({outputs.length})</span>
                  </span>
                  <span className="shrink-0 text-[10px] text-muted-foreground">
                    {outputConsumers.length > 0 ? `${outputConsumers.length} 处下游引用` : "展开查看"}
                  </span>
                </button>
                {outputsExpanded && (
                  <div className="space-y-1.5 border-t border-border/50 p-2">
                    {outputs.map((item) => {
                      const usedBy = outputConsumers.filter(
                        (c) => c.fieldName === item.name || c.fieldName.startsWith(`${item.name}.`),
                      );
                      return (
                        <div
                          key={item.name}
                          onMouseEnter={() =>
                            onHoverFocus?.({ kind: "output", sourceNodeId: spec.id, fieldName: item.name })
                          }
                          onMouseLeave={() => onHoverFocus?.(null)}
                          className="rounded-md bg-background/85 px-2.5 py-1.5 text-[11px] transition-colors hover:bg-muted/65"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <div className="min-w-0 flex-1">
                              <span className="font-mono font-medium text-foreground">{item.name}</span>
                              <span className="ml-1.5 text-[10px] text-muted-foreground">{item.desc}</span>
                            </div>
                            <span className="shrink-0 rounded bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">
                              {item.type}
                            </span>
                          </div>
                          {usedBy.length > 0 && (
                            <div className="mt-1 flex flex-wrap items-center gap-1">
                              <span className="text-[10px] text-muted-foreground">引用者：</span>
                              {usedBy.map((u) => (
                                <button
                                  key={`${u.targetNodeId}-${u.fieldName}`}
                                  type="button"
                                  onClick={() => onSelectNode(u.targetNodeId)}
                                  className="inline-flex cursor-pointer items-center gap-0.5 rounded bg-muted px-1.5 py-0.5 text-[10px] text-foreground/85 hover:text-indigo-600 dark:hover:text-indigo-300"
                                >
                                  {u.targetNodeTitle}
                                </button>
                              ))}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}

            {spec.type !== "output" && (
              <div data-testid="workflow-next-step-section" className="border-t border-border/60 pt-3">
                <div className="mb-2 flex items-center justify-between text-[11px] font-medium text-muted-foreground">
                  <span>下一步</span>
                  <span className="text-[10px] font-normal">执行依赖流向</span>
                </div>
                <div className="space-y-2">
                  {nextStepGroups.map((group, gIdx) => (
                    <div
                      key={group.branchId ?? `default-${gIdx}`}
                      onMouseEnter={() =>
                        group.branchId
                          ? onHoverFocus?.({ kind: "branch", sourceNodeId: spec.id, branchId: group.branchId })
                          : undefined
                      }
                      onMouseLeave={() => (group.branchId ? onHoverFocus?.(null) : undefined)}
                      className="space-y-1.5"
                    >
                      {group.branchLabel && (
                        <div className="flex items-center justify-between text-[10px] font-medium text-muted-foreground">
                          <span className="font-mono">
                            {spec.type === "human_review"
                              ? group.branchLabel
                              : `${group.isElse ? "ELSE" : gIdx === 0 ? "IF" : `ELIF ${gIdx}`}${
                                  group.branchLabel !== "IF" &&
                                  group.branchLabel !== "满足" &&
                                  group.branchLabel !== "否则"
                                    ? ` · ${group.branchLabel}`
                                    : ""
                                }`}
                          </span>
                        </div>
                      )}
                      {group.targets.map((t) => {
                        const TargetIcon = nodeTypeIcon(t.node.type);
                        return (
                          <div
                            key={`${t.edgeIndex}-${t.node.id}`}
                            className="group/next flex items-center gap-1 rounded-lg border border-border/75 bg-background pr-1 transition-colors hover:border-indigo-500/50 hover:bg-muted/40"
                          >
                            <button
                              type="button"
                              onClick={() => onSelectNode(t.node.id)}
                              className="flex min-w-0 flex-1 cursor-pointer items-center justify-between gap-2 px-2 py-1.5 text-left text-[11px]"
                            >
                              <span className="flex min-w-0 items-center gap-2">
                                <span
                                  className={`flex size-5 shrink-0 items-center justify-center rounded-md ${NODE_ICON_TONES[t.node.type]}`}
                                >
                                  <TargetIcon className="size-3" />
                                </span>
                                <span className="truncate font-medium text-foreground">{t.node.title || t.node.id}</span>
                              </span>
                              {t.edgeKind === "loop_back" && (
                                <span className="inline-flex shrink-0 items-center gap-0.5 rounded bg-violet-500/12 px-1.5 py-0.5 text-[9.5px] text-violet-700 dark:text-violet-300">
                                  <Repeat className="size-2.5" /> ≤{t.maxIterations ?? 3}次
                                </span>
                              )}
                            </button>
                            {!readOnly && (
                              <button
                                type="button"
                                title={`断开与「${t.node.title || t.node.id}」的连线`}
                                aria-label={`断开与 ${t.node.title || t.node.id} 的连线`}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  onCommitDsl(removeEdge(dsl, t.edgeIndex));
                                }}
                                className="flex size-5 shrink-0 cursor-pointer items-center justify-center rounded text-muted-foreground/70 opacity-0 transition-opacity hover:bg-destructive/12 hover:text-destructive focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-destructive/60 group-hover/next:opacity-100"
                              >
                                <X className="size-3" />
                              </button>
                            )}
                          </div>
                        );
                      })}
                      {!readOnly && (
                        <button
                          type="button"
                          onClick={() =>
                            onOpenStepPicker(
                              group.branchId ? { source: spec.id, branch: group.branchId } : { source: spec.id },
                            )
                          }
                          className="inline-flex w-full cursor-pointer items-center justify-center gap-1 rounded-lg border border-dashed border-border/80 py-1 text-[10.5px] text-muted-foreground transition-colors hover:border-foreground/30 hover:bg-muted/40 hover:text-foreground"
                        >
                          <Plus className="size-3" /> 添加节点
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </fieldset>
      )}

      {sectionTab === "advanced" && (
        <fieldset key={`${spec.id}-advanced`} disabled={readOnly} className="min-w-0">
          <div className="space-y-4" data-testid="workflow-inspector-advanced-panel">
            {spec.type === "input" ? (
              <div className="space-y-3">
                <WorkflowMaskingSection
                  nodeType={spec.type}
                  policy={spec.masking_policy}
                  candidateFields={maskingCandidateFields}
                  onChange={(masking_policy) => onUpdateNode({ masking_policy })}
                />
                <div className="rounded-xl border border-border/70 bg-muted/25 px-3 py-2.5 text-[11px] leading-relaxed text-muted-foreground">
                  输入节点作为工作流起点，不包含循环回退或异常失败重试策略。
                </div>
                <Section title="节点标识（只读）">
                  <div className="rounded-lg border border-border/70 bg-muted/30 px-2.5 py-1.5 font-mono text-[11px] text-foreground/85">
                    {spec.id}
                  </div>
                </Section>
              </div>
            ) : (
              <>
                {supportsMasking && (
                  <WorkflowMaskingSection
                    nodeType={spec.type}
                    policy={spec.masking_policy}
                    candidateFields={maskingCandidateFields}
                    onChange={(masking_policy) => onUpdateNode({ masking_policy })}
                  />
                )}
                <LoopBackEdgeEditor
                  dsl={dsl}
                  spec={spec}
                  variables={scopedVariables}
                  onCommitDsl={onCommitDsl}
                />
                {spec.type === "llm" && (
                  <Section title="采样温度（Temperature）">
                    <input
                      type="number"
                      min={0}
                      max={2}
                      step={0.1}
                      placeholder="默认"
                      value={spec.temperature ?? ""}
                      onChange={(e) =>
                        onUpdateNode({
                          temperature: e.target.value === "" ? null : Math.max(0, Math.min(2, Number(e.target.value))),
                        })
                      }
                      className={fieldClass}
                    />
                  </Section>
                )}
                {(spec.type === "llm" ||
                  spec.type === "tool" ||
                  spec.type === "http_request" ||
                  spec.type === "code" ||
                  spec.type === "subworkflow") && (
                  <Section title="异常失败策略">
                    <SelectMenu
                      ariaLabel="异常失败策略"
                      value={spec.failure_policy?.on_error ?? "fail"}
                      onChange={(val) =>
                        onUpdateNode({
                          failure_policy: {
                            on_error: val as "fail" | "skip" | "fallback",
                            fallback_value: spec.failure_policy?.fallback_value,
                          },
                        })
                      }
                      options={FAILURE_POLICY_OPTIONS}
                      className="h-8 w-full text-xs"
                    />
                    {spec.failure_policy?.on_error === "fallback" && (
                      <input
                        type="text"
                        placeholder="失败时返回的兜底内容…"
                        value={String(spec.failure_policy.fallback_value ?? "")}
                        onChange={(e) =>
                          onUpdateNode({
                            failure_policy: { on_error: "fallback", fallback_value: e.target.value },
                          })
                        }
                        className={fieldClass}
                      />
                    )}
                  </Section>
                )}
                <MappingFields
                  title="写入共享状态（State Updates）"
                  values={spec.state_updates ?? {}}
                  variables={stateWriteVariables}
                  stringsOnly
                  onChange={(nextUpdates) =>
                    onUpdateNode({
                      state_updates: Object.fromEntries(
                        Object.entries(nextUpdates).map(([k, v]) => [k, String(v ?? "")]),
                      ),
                    })
                  }
                />
                {(spec.type === "llm" || spec.type === "code" || spec.type === "output" || spec.type === "merge") && (
                  <MappingFields
                    title="输入变量映射"
                    values={spec.input_mapping ?? {}}
                    variables={scopedVariables}
                    stringsOnly
                    onChange={(nextMapping) =>
                      onUpdateNode({
                        input_mapping: Object.fromEntries(
                          Object.entries(nextMapping).map(([k, v]) => [k, String(v ?? "")]),
                        ),
                      })
                    }
                  />
                )}
              </>
            )}
          </div>
        </fieldset>
      )}

      {sectionTab === "execution" &&
        (hasExecutionRecord && selectedRunNode ? (
          <NodeExecutionDetailsSection
            session={session}
            selectedRunNode={selectedRunNode}
            selectedRunId={selectedRunId}
            metricSummary={metricSummary}
            onRecoverCredential={onRecoverCredential}
            onDownloadFile={onDownloadFile}
            onRetryNode={onRetryRun ? () => onRetryRun(spec.id) : () => onResumeFailed(spec.id)}
            onOpenSubworkflowRun={onOpenSubworkflowRun}
          />
        ) : (
          <div
            data-testid="workflow-node-execution-details"
            className="rounded-xl border border-dashed border-border/75 bg-muted/20 px-4 py-8 text-center text-[11.5px] leading-relaxed text-muted-foreground"
          >
            当前节点尚无运行记录。点击顶部「运行」后，可在此查看执行状态、耗时、运行日志与输出摘要。
          </div>
        ))}
    </div>
  );
}
