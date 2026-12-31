"use client";

import {
  AlertTriangle,
  ArrowLeft,
  ArrowUpRight,
  ChevronDown,
  ChevronRight,
  Loader2,
  Play,
  Plus,
  Repeat,
  RotateCcw,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { SelectMenu } from "@/components/ui/select-menu";
import { type WorkflowNodeRunItem } from "@/lib/api";
import { nodeSpecIcon, nodeTypeIcon } from "./WorkflowCard";
import { fieldClass, MappingFields, Section, WorkflowReadOnlyContext } from "./WorkflowFields";
import {
  buildWorkflowGraph,
  canDeleteNode,
  formatNodeMetricSummary,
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
  onRunSingleNode?: () => void;
  runningSingleNode?: boolean;
  canRunSingleNode?: boolean;
  showBackToDebug?: boolean;
  onBackToDebug?: () => void;
  onRecoverCredential?: (nodeId: string, pending: Record<string, unknown>, openWizard?: boolean) => void;
  onDownloadFile: (fileId: string, filename?: string) => void;
  onOpenSubworkflowRun?: (subWorkflowId: string, subRunId: string) => void;
  /** Kept for compatibility; inspector always exposes Settings + Last Run tabs. */
  hideExecutionTab?: boolean;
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
    onCloseDetails,
    onDeleteNode,
    onOpenStepPicker,
    onResumeFailed,
    onRetryRun,
    onRunSingleNode,
    runningSingleNode = false,
    canRunSingleNode = false,
    showBackToDebug = false,
    onBackToDebug,
    onRecoverCredential,
    onDownloadFile,
    onOpenSubworkflowRun,
  } = props;

  const graph = useMemo(() => prepared ?? buildWorkflowGraph(dsl), [dsl, prepared]);
  const Icon = nodeSpecIcon(spec.type, spec.http_entry_kind);

  const [activeTab, setActiveTab] = useState<"basic" | "execution">(() =>
    requestedSectionTab?.tab === "execution" ? "execution" : "basic",
  );
  const [advancedExpanded, setAdvancedExpanded] = useState(
    () => requestedSectionTab?.tab === "advanced",
  );

  useEffect(() => {
    setAdvancedExpanded(false);
  }, [spec.id]);

  useEffect(() => {
    if (!requestedSectionTab?.tab) return;
    if (requestedSectionTab.tab === "execution") {
      setActiveTab("execution");
    } else {
      setActiveTab("basic");
      if (requestedSectionTab.tab === "advanced") {
        setAdvancedExpanded(true);
      }
    }
  }, [requestedSectionTab?.tab, requestedSectionTab?.seq]);

  const handleTabChange = (next: "basic" | "execution") => {
    setActiveTab(next);
    onSectionTabChange?.(next);
  };

  const errorIssues = nodeIssues.filter((i) => i.severity === "error");
  const warningIssues = nodeIssues.filter((i) => i.severity === "warning");
  const deletable = canDeleteNode(dsl, spec.id);
  const outputs = graph.outputs.get(spec.id) ?? [];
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
  const supportsMasking = !["http_request", "merge", "condition"].includes(spec.type);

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

  const isMultiBranchNextStep =
    spec.type === "condition" || spec.type === "human_review" || nextStepGroups.length > 1;

  return (
    <WorkflowReadOnlyContext.Provider value={readOnly}>
    <div
      className="flex min-h-0 flex-1 flex-col overflow-hidden"
      data-testid="workflow-node-inspector"
      data-readonly={readOnly ? "true" : "false"}
    >
      {/* Unified Clean Top Header + Description + Two Underline Tabs */}
      <div className="shrink-0 border-b border-border/65 px-4 pt-3.5">
        {showBackToDebug && onBackToDebug && (
          <button
            type="button"
            data-testid="inspector-back-to-debug-btn"
            onClick={onBackToDebug}
            className="mb-2 inline-flex cursor-pointer items-center gap-1 rounded-md border border-amber-500/35 bg-amber-500/10 px-2 py-0.5 text-[11px] font-medium text-amber-700 hover:bg-amber-500/20 dark:text-amber-300"
          >
            <ArrowLeft className="size-3" />
            <span>返回试运行</span>
          </button>
        )}

        {/* Row 1: [Icon] [Inline Title] ... [▶] [🗑] | [✕] */}
        <div className="flex items-center gap-2">
          <div
            className={`flex size-7 shrink-0 items-center justify-center rounded-lg shadow-2xs ${NODE_ICON_TONES[spec.type]}`}
          >
            <Icon className="size-4" />
          </div>
          {readOnly ? (
            <div className="flex min-w-0 flex-1 items-center gap-2 px-1 py-0.5">
              <span className="truncate text-[15px] font-semibold text-foreground">
                {spec.title?.trim() || nodeLabels[spec.type]}
              </span>
              <span
                data-testid="workflow-inspector-readonly-badge"
                className="shrink-0 rounded border border-indigo-500/30 bg-indigo-500/10 px-1.5 py-0.5 text-[10px] font-medium text-indigo-600 dark:text-indigo-300"
              >
                只读
              </span>
            </div>
          ) : (
            <input
              type="text"
              aria-label="节点名称"
              disabled={readOnly}
              value={spec.title ?? ""}
              placeholder={nodeLabels[spec.type]}
              onChange={(e) => onUpdateNode({ title: e.target.value })}
              className="min-w-0 flex-1 rounded-md border border-transparent bg-transparent px-1 py-0.5 text-[15px] font-semibold text-foreground outline-none transition-colors hover:border-border/70 hover:bg-muted/40 focus:border-[#155EEF]/70 focus:bg-background disabled:opacity-75"
            />
          )}

          <div className="flex shrink-0 items-center gap-0.5">
            {!readOnly && onRunSingleNode && canRunSingleNode && (
              <button
                type="button"
                data-testid="workflow-inspector-run-node-btn"
                aria-label="运行此节点"
                title="单独运行此节点"
                disabled={runningSingleNode}
                onClick={onRunSingleNode}
                className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50"
              >
                {runningSingleNode ? (
                  <Loader2 className="size-3.5 animate-spin" />
                ) : (
                  <Play className="size-3.5" />
                )}
              </button>
            )}
            {selectedRunNode?.status === "FAILED" && activeTab !== "execution" && (
              <button
                type="button"
                title="重试该节点"
                onClick={() => onResumeFailed(spec.id)}
                className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-destructive hover:bg-destructive/10"
              >
                <RotateCcw className="size-3.5" />
              </button>
            )}
            {!readOnly && deletable && (
              <button
                type="button"
                aria-label="删除节点"
                title="删除节点"
                onClick={() => onDeleteNode(spec.id)}
                className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive"
              >
                <Trash2 className="size-3.5" />
              </button>
            )}
            {onCloseDetails && (
              <>
                <span aria-hidden="true" className="mx-1 h-4 w-px bg-border/80" />
                <button
                  type="button"
                  aria-label="关闭详情"
                  title="关闭面板"
                  onClick={onCloseDetails}
                  className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                >
                  <X className="size-4" />
                </button>
              </>
            )}
          </div>
        </div>

        {/* Row 2: Description */}
        <div className="mt-3">
          <div className="text-xs font-semibold text-foreground">描述</div>
          {readOnly ? (
            <div className="mt-1 py-0.5 text-xs text-muted-foreground">
              {spec.description?.trim() || "暂无描述"}
            </div>
          ) : (
            <input
              type="text"
              aria-label="节点描述"
              disabled={readOnly}
              value={spec.description ?? ""}
              placeholder="添加描述..."
              onChange={(e) => onUpdateNode({ description: e.target.value })}
              className="mt-1 w-full bg-transparent py-0.5 text-xs text-foreground/90 outline-none placeholder:text-muted-foreground/60 disabled:opacity-70"
            />
          )}
        </div>

        {/* Row 3: Two Underline Tabs (设置 | 上次运行) */}
        <div
          role="tablist"
          aria-label="节点面板标签"
          data-testid="workflow-inspector-tabs"
          className="mt-3 -mb-px flex items-center gap-5"
        >
          <button
            type="button"
            role="tab"
            data-testid="workflow-inspector-tab-basic"
            aria-selected={activeTab === "basic"}
            onClick={() => handleTabChange("basic")}
            className={`relative inline-flex cursor-pointer items-center gap-1.5 pb-2.5 text-[13px] transition-colors ${
              activeTab === "basic"
                ? "font-semibold text-foreground"
                : "font-medium text-muted-foreground hover:text-foreground"
            }`}
          >
            <span>设置</span>
            {errorIssues.length > 0 && (
              <span className="size-1.5 rounded-full bg-destructive" />
            )}
            {activeTab === "basic" && (
              <span
                aria-hidden="true"
                className="absolute right-0 bottom-0 left-0 h-[2px] rounded-full bg-[#155EEF]"
              />
            )}
          </button>

          <button
            type="button"
            role="tab"
            data-testid="workflow-inspector-tab-execution"
            aria-selected={activeTab === "execution"}
            onClick={() => handleTabChange("execution")}
            className={`relative inline-flex cursor-pointer items-center gap-1.5 pb-2.5 text-[13px] transition-colors ${
              activeTab === "execution"
                ? "font-semibold text-foreground"
                : "font-medium text-muted-foreground hover:text-foreground"
            }`}
          >
            <span>上次运行</span>
            {executionDotClass && (
              <span className={`size-1.5 rounded-full ${executionDotClass}`} />
            )}
            {activeTab === "execution" && (
              <span
                aria-hidden="true"
                className="absolute right-0 bottom-0 left-0 h-[2px] rounded-full bg-[#155EEF]"
              />
            )}
          </button>
        </div>

        {pendingInteraction && onOpenRuntimeInteraction && (
          <div
            data-testid="workflow-inspector-return-interaction-cue"
            className={`mt-2 mb-2.5 flex items-center justify-between gap-2 rounded-md border bg-card px-2.5 py-1.5 text-[11px] ${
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

      {/* Scrollable Body */}
      <div
        className={`min-h-0 flex-1 overflow-y-auto px-4 py-3.5 text-xs [overflow-wrap:anywhere] ${
          activeTab === "execution" && !(hasExecutionRecord && selectedRunNode) ? "flex flex-col" : ""
        }`}
      >
        {activeTab === "basic" && (
          <div key={`${spec.id}-basic`} className="min-w-0">
            <div className="space-y-4">
              {errorIssues.length > 0 && (
                <div
                  data-testid="workflow-node-issues-banner"
                  role="alert"
                  className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-destructive/30 bg-destructive/[0.06] px-2.5 py-2 text-[11px] text-destructive"
                >
                  <AlertTriangle className="size-3.5 shrink-0" />
                  <span className="font-medium">待完善：</span>
                  <span className="text-destructive/90">
                    {errorIssues.map((i) => i.fieldLabel || i.message).join("、")}
                  </span>
                </div>
              )}

              {warningIssues.length > 0 && (
                <div
                  data-testid="workflow-node-warnings-banner"
                  role="status"
                  className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg border border-amber-500/30 bg-amber-500/[0.06] px-2.5 py-2 text-[11px] text-amber-800 dark:text-amber-300"
                >
                  <AlertTriangle className="size-3.5 shrink-0" />
                  <span className="font-medium">建议检查：</span>
                  <span className="text-amber-900/85 dark:text-amber-200/85">
                    {warningIssues.map((i) => i.fieldLabel || i.message).join("、")}
                  </span>
                </div>
              )}

              {/* Primary Node Settings */}
              <WorkflowNodeSettings {...props} />

              {/* Collapsible Advanced Settings (keeps node strictly 2-tab while preserving every advanced capability) */}
              {spec.type !== "condition" && (
                <div className="border-t border-border/60 pt-2.5">
                  <button
                    type="button"
                    data-testid="workflow-inspector-advanced-toggle"
                    onClick={() => setAdvancedExpanded((v) => !v)}
                    className="flex w-full cursor-pointer items-center justify-between gap-2 py-1 text-left text-[11.5px] font-medium text-muted-foreground transition-colors hover:text-foreground"
                  >
                    <span className="inline-flex items-center gap-1.5">
                      {advancedExpanded ? (
                        <ChevronDown className="size-3.5" />
                      ) : (
                        <ChevronRight className="size-3.5" />
                      )}
                      <span>高级设置</span>
                      {hasAdvancedConfig && (
                        <span className="size-1.5 rounded-full bg-[#155EEF]" />
                      )}
                    </span>
                    {outputs.length > 0 && !advancedExpanded && (
                      <span className="font-mono text-[10px] text-muted-foreground/75">
                        {outputs.length} 项输出
                      </span>
                    )}
                  </button>

                  {advancedExpanded && (
                    <fieldset
                      disabled={readOnly}
                      className="mt-3 min-w-0 space-y-4"
                      data-testid="workflow-inspector-advanced-panel"
                    >
                      {supportsMasking && (
                        <WorkflowMaskingSection
                          nodeType={spec.type}
                          policy={spec.masking_policy}
                          candidateFields={maskingCandidateFields}
                          onChange={(masking_policy) => onUpdateNode({ masking_policy })}
                        />
                      )}
                      {spec.type !== "input" && (
                        <LoopBackEdgeEditor
                          dsl={dsl}
                          spec={spec}
                          variables={scopedVariables}
                          onCommitDsl={onCommitDsl}
                        />
                      )}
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
                                temperature:
                                  e.target.value === ""
                                    ? null
                                    : Math.max(0, Math.min(2, Number(e.target.value))),
                              })
                            }
                            className={fieldClass}
                          />
                        </Section>
                      )}
                      {(spec.type === "llm" ||
                        spec.type === "tool" ||
                        spec.type === "http_request" ||
                        spec.type === "subworkflow") && (
                        <Section title="异常失败策略">
                          <SelectMenu
                            ariaLabel="异常失败策略"
                            disabled={readOnly}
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
                                  failure_policy: {
                                    on_error: "fallback",
                                    fallback_value: e.target.value,
                                  },
                                })
                              }
                              className={fieldClass}
                            />
                          )}
                        </Section>
                      )}
                      {spec.type !== "input" && (
                        <MappingFields
                          title="写入共享状态"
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
                      )}
                      {(spec.type === "llm" ||
                        spec.type === "code" ||
                        spec.type === "output" ||
                        spec.type === "merge") && (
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
                      {outputs.length > 0 && (
                        <div className="space-y-1.5" data-testid="workflow-inspector-outputs">
                          <div className="text-[11px] font-medium text-muted-foreground">
                            输出变量 ({outputs.length})
                          </div>
                          {outputs.map((item) => (
                            <div
                              key={item.name}
                              onMouseEnter={() =>
                                onHoverFocus?.({
                                  kind: "output",
                                  sourceNodeId: spec.id,
                                  fieldName: item.name,
                                })
                              }
                              onMouseLeave={() => onHoverFocus?.(null)}
                              className="flex items-center justify-between gap-2 rounded-lg border border-border/65 bg-muted/25 px-2.5 py-1.5 text-[11px]"
                            >
                              <span className="truncate font-mono font-medium text-foreground">
                                {item.name}
                              </span>
                              <span className="shrink-0 font-mono text-[10px] text-muted-foreground">
                                {item.type}
                              </span>
                            </div>
                          ))}
                        </div>
                      )}
                    </fieldset>
                  )}
                </div>
              )}

              {/* Bottom Visual Next Step Tree (matching reference screenshots) */}
              {spec.type !== "output" && (
                <div
                  data-testid="workflow-next-step-section"
                  className="border-t border-border/60 pt-3.5"
                >
                  <div className="text-xs font-semibold text-foreground">下一步</div>
                  <p className="mt-0.5 mb-3 text-[11px] text-muted-foreground">
                    {readOnly ? "下游节点连线关系" : "添加此工作流程中的下一个节点"}
                  </p>

                  <div className="flex items-start">
                    {/* Left source node icon box + horizontal stem aligned strictly at y = 22px */}
                    <div className="flex shrink-0 items-start">
                      <div className="relative mt-1 flex size-9 items-center justify-center rounded-xl border border-border/80 bg-muted/25 shadow-2xs dark:bg-white/[0.03]">
                        <span
                          className={`flex size-6 items-center justify-center rounded-md ${NODE_ICON_TONES[spec.type]}`}
                        >
                          <Icon className="size-3.5" />
                        </span>
                        <span
                          aria-hidden="true"
                          className="absolute top-[14px] -right-[3px] size-1.5 rounded-full bg-muted-foreground/45"
                        />
                      </div>
                      <span aria-hidden="true" className="mt-[22px] h-px w-3 shrink-0 bg-border/90" />
                    </div>

                    {/* Right branches / target cards with exact tree elbows (no top/bottom overflow) */}
                    <div className="min-w-0 flex-1">
                      {isMultiBranchNextStep ? (
                        nextStepGroups.map((group, gIdx) => {
                          const isFirst = gIdx === 0;
                          const isLast = gIdx === nextStepGroups.length - 1;
                          const branchTitle =
                            spec.type === "human_review"
                              ? group.branchLabel || (gIdx === 0 ? "通过" : "驳回")
                              : group.isElse
                                ? "ELSE"
                                : `CASE ${gIdx + 1}`;
                          return (
                            <div
                              key={group.branchId ?? `branch-${gIdx}`}
                              onMouseEnter={() =>
                                group.branchId
                                  ? onHoverFocus?.({
                                      kind: "branch",
                                      sourceNodeId: spec.id,
                                      branchId: group.branchId,
                                    })
                                  : undefined
                              }
                              onMouseLeave={() =>
                                group.branchId ? onHoverFocus?.(null) : undefined
                              }
                              className={`relative pl-4 ${isLast ? "" : "pb-2.5"}`}
                            >
                              {/* Exact per-branch connector geometry anchored at y = 22px */}
                              {isFirst ? (
                                <>
                                  <span
                                    aria-hidden="true"
                                    className="pointer-events-none absolute top-[22px] left-0 h-px w-4 bg-border/90"
                                  />
                                  {!isLast && (
                                    <span
                                      aria-hidden="true"
                                      className="pointer-events-none absolute top-[22px] bottom-0 left-0 w-px bg-border/90"
                                    />
                                  )}
                                </>
                              ) : (
                                <>
                                  {!isLast && (
                                    <span
                                      aria-hidden="true"
                                      className="pointer-events-none absolute top-0 bottom-0 left-0 w-px bg-border/90"
                                    />
                                  )}
                                  <span
                                    aria-hidden="true"
                                    className="pointer-events-none absolute top-0 left-0 h-[23px] w-4 rounded-bl-lg border-b border-l border-border/90"
                                  />
                                </>
                              )}

                              <div className="relative rounded-xl border border-border/75 bg-muted/20 p-2 dark:bg-white/[0.025]">
                                <span
                                  aria-hidden="true"
                                  className="pointer-events-none absolute top-[18px] -left-[3px] size-1.5 rounded-full bg-muted-foreground/45"
                                />
                                <div className="mb-1.5 font-mono text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                                  {branchTitle}
                                </div>
                                <div className="space-y-1.5">
                                  {group.targets.map((t) => {
                                    const TargetIcon = nodeTypeIcon(t.node.type);
                                    return (
                                      <div
                                        key={`${t.edgeIndex}-${t.node.id}`}
                                        className="group/next flex items-center gap-1 rounded-lg border border-border/75 bg-background/80 pr-1 transition-colors hover:border-border dark:bg-white/[0.04]"
                                      >
                                        <button
                                          type="button"
                                          onClick={() => onSelectNode(t.node.id)}
                                          className="flex min-w-0 flex-1 cursor-pointer items-center justify-between gap-2 px-2 py-1.5 text-left text-[11.5px]"
                                        >
                                          <span className="flex min-w-0 items-center gap-2">
                                            <span
                                              className={`flex size-5 shrink-0 items-center justify-center rounded-md ${NODE_ICON_TONES[t.node.type]}`}
                                            >
                                              <TargetIcon className="size-3" />
                                            </span>
                                            <span className="truncate font-medium text-foreground">
                                              {t.node.title || t.node.id}
                                            </span>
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
                                            className="flex size-5 shrink-0 cursor-pointer items-center justify-center rounded text-muted-foreground/70 opacity-0 transition-opacity hover:bg-destructive/12 hover:text-destructive group-hover/next:opacity-100"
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
                                          group.branchId
                                            ? { source: spec.id, branch: group.branchId }
                                            : { source: spec.id },
                                        )
                                      }
                                      className="flex w-full cursor-pointer items-center gap-2 rounded-lg border border-dashed border-border/80 px-2.5 py-2 text-[11.5px] text-muted-foreground transition-colors hover:border-foreground/30 hover:bg-muted/40 hover:text-foreground"
                                    >
                                      <span className="inline-flex size-5 items-center justify-center rounded-md bg-muted/70 text-muted-foreground">
                                        <Plus className="size-3" />
                                      </span>
                                      <span>
                                        {group.targets.length > 0 ? "添加并行节点" : "选择下一个节点"}
                                      </span>
                                    </button>
                                  )}
                                </div>
                              </div>
                            </div>
                          );
                        })
                      ) : (
                        <div className="relative pl-2">
                          <span
                            aria-hidden="true"
                            className="pointer-events-none absolute top-[22px] left-0 h-px w-2 bg-border/90"
                          />
                          <div className="relative space-y-2">
                            <span
                              aria-hidden="true"
                              className="pointer-events-none absolute top-[19px] -left-[3px] z-10 size-1.5 rounded-full bg-muted-foreground/45"
                            />
                            {(nextStepGroups[0]?.targets ?? []).map((t) => {
                              const TargetIcon = nodeTypeIcon(t.node.type);
                              return (
                                <div
                                  key={`${t.edgeIndex}-${t.node.id}`}
                                  className="group/next flex items-center gap-1 rounded-xl border border-border/80 bg-muted/25 pr-1.5 transition-colors hover:border-border dark:bg-white/[0.04]"
                                >
                                  <button
                                    type="button"
                                    onClick={() => onSelectNode(t.node.id)}
                                    className="flex min-w-0 flex-1 cursor-pointer items-center justify-between gap-2 px-2.5 py-2.5 text-left text-xs"
                                  >
                                    <span className="flex min-w-0 items-center gap-2">
                                      <span
                                        className={`flex size-5 shrink-0 items-center justify-center rounded-md ${NODE_ICON_TONES[t.node.type]}`}
                                      >
                                        <TargetIcon className="size-3" />
                                      </span>
                                      <span className="truncate font-medium text-foreground">
                                        {t.node.title || t.node.id}
                                      </span>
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
                                      className="flex size-5 shrink-0 cursor-pointer items-center justify-center rounded text-muted-foreground/70 opacity-0 transition-opacity hover:bg-destructive/12 hover:text-destructive group-hover/next:opacity-100"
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
                                onClick={() => onOpenStepPicker({ source: spec.id })}
                                className="flex w-full cursor-pointer items-center gap-2 rounded-xl border border-dashed border-border/80 px-2.5 py-2.5 text-xs text-muted-foreground transition-colors hover:border-foreground/30 hover:bg-muted/40 hover:text-foreground"
                              >
                                <span className="inline-flex size-5 items-center justify-center rounded-md bg-muted/70 text-muted-foreground">
                                  <Plus className="size-3" />
                                </span>
                                <span>
                                  {(nextStepGroups[0]?.targets.length ?? 0) > 0
                                    ? "添加并行节点"
                                    : "选择下一个节点"}
                                </span>
                              </button>
                            )}
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              )}
            </div>
          </div>
        )}

        {activeTab === "execution" &&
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
              className="flex min-h-[320px] flex-1 flex-col items-center justify-center px-4 py-12 text-center"
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.75"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
                className="size-8 text-muted-foreground/55"
              >
                <path d="M20.4 11.2A8.5 8.5 0 1 0 12.8 20.4" />
                <path d="M12 7.5v4.5l2.6 1.5" />
                <path d="M15.8 14.8l5 2.9-5 2.9v-5.8z" />
              </svg>
              <p className="mt-3 text-xs text-muted-foreground">上次运行的结果将显示在这里</p>
              {onRunSingleNode && canRunSingleNode && (
                <button
                  type="button"
                  data-testid="inspector-last-run-trigger-btn"
                  disabled={runningSingleNode}
                  onClick={onRunSingleNode}
                  className="mt-3 inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-lg border border-border/75 bg-muted/45 px-3 text-xs font-medium text-foreground/90 transition-colors hover:bg-muted disabled:opacity-50 dark:border-white/[0.08] dark:bg-white/[0.07] dark:hover:bg-white/[0.12]"
                >
                  {runningSingleNode ? (
                    <Loader2 className="size-3.5 animate-spin" />
                  ) : (
                    <Play className="size-3" />
                  )}
                  <span>运行此节点</span>
                </button>
              )}
            </div>
          ))}
      </div>
    </div>
    </WorkflowReadOnlyContext.Provider>
  );
}
