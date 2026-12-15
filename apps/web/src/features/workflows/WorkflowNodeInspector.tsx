"use client";

import { AlertTriangle, GitMerge, Plus, Repeat, RotateCcw, Trash2, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { SelectMenu } from "@/components/ui/select-menu";
import { type WorkflowNodeRunItem } from "@/lib/api";
import { nodeTypeIcon } from "./WorkflowCard";
import { fieldClass, MappingFields, Section, smallButton } from "./WorkflowFields";
import {
  formatNodeMetricSummary,
  groupInputs,
  nodeLabels,
  NODE_ICON_TONES,
  type WorkflowGraph,
  buildWorkflowGraph,
  nodeNextSteps,
  removeEdge,
  type StepLocation,
  type WorkflowHoverFocus,
  type WorkflowVariable,
} from "./workflowGraph";
import { WorkflowNodeSettings, type NodeSettingsProps } from "./WorkflowNodeSettings";
import { LoopBackEdgeEditor } from "./WorkflowLoopEditor";
import { NodeExecutionDetailsSection } from "./WorkflowNodeExecution";

export { parseConditionExpression, serializeConditionRules, type ConditionRule } from "./workflowConditions";

const FAILURE_POLICY_OPTIONS: Array<{ value: "fail" | "skip" | "fallback"; label: string }> = [
  { value: "fail", label: "失败时中止流程" },
  { value: "skip", label: "跳过当前节点继续" },
  { value: "fallback", label: "使用兜底文本继续" },
];

export type WorkflowInspectorSectionTab = "basic" | "advanced" | "execution";

const INSPECTOR_TABS: Array<{ id: WorkflowInspectorSectionTab; label: string }> = [
  { id: "basic", label: "基础设置" },
  { id: "advanced", label: "高级设置" },
  { id: "execution", label: "执行详情" },
];

interface InspectorProps extends NodeSettingsProps {
  graph?: WorkflowGraph;
  selectedRunNode: WorkflowNodeRunItem | null;
  selectedRunId?: string | null;
  requestedSectionTab?: { tab: WorkflowInspectorSectionTab; seq: number } | null;
  onSelectNode: (nodeId: string) => void;
  onHoverFocus?: (focus: WorkflowHoverFocus | null) => void;
  onDeleteNode: (nodeId: string) => void;
  onOpenStepPicker: (loc: StepLocation) => void;
  onResumeFailed: (nodeId: string) => void;
  onDownloadFile: (fileId: string) => void;
}

export function WorkflowNodeInspector(props: InspectorProps) {
  const {
    session, dsl, graph: prepared, spec, readOnly, scopedVariables, incomingSources, nodeIssues,
    selectedRunNode, selectedRunId, requestedSectionTab, onUpdateNode, onCommitDsl,
    onSelectNode, onHoverFocus, onDeleteNode, onOpenStepPicker, onResumeFailed, onDownloadFile,
  } = props;
  const graph = useMemo(() => prepared ?? buildWorkflowGraph(dsl), [dsl, prepared]);
  const Icon = nodeTypeIcon(spec.type);
  const [sectionTab, setSectionTab] = useState<WorkflowInspectorSectionTab>(
    requestedSectionTab?.tab ?? "basic",
  );

  useEffect(() => {
    if (requestedSectionTab?.tab) {
      setSectionTab(requestedSectionTab.tab);
    }
  }, [requestedSectionTab?.tab, requestedSectionTab?.seq]);

  const errorIssues = nodeIssues.filter((i) => i.severity === "error");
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
    hasLoopEdges ||
      spec.temperature != null ||
      (spec.failure_policy && spec.failure_policy.on_error !== "fail") ||
      Object.keys(spec.state_updates ?? {}).length > 0 ||
      Object.keys(spec.input_mapping ?? {}).length > 0,
  );
  const executionDotClass = !hasExecutionRecord || !selectedRunNode
    ? null
    : selectedRunNode.status === "FAILED"
      ? "bg-rose-500"
      : selectedRunNode.status === "RUNNING"
        ? "bg-indigo-500 animate-pulse"
        : selectedRunNode.status === "WAITING_APPROVAL" || selectedRunNode.status === "WAITING_INPUT"
          ? "bg-amber-500"
          : selectedRunNode.status === "COMPLETED"
            ? "bg-emerald-500"
            : "bg-muted-foreground/60";

  return (
    <div className="space-y-4">
      {/* Dify-style Node Header */}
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
              <span>{nodeLabels[spec.type]}</span>
              <span className="opacity-40">·</span>
              <span className="font-mono text-[10px] opacity-75">{spec.id}</span>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            {selectedRunNode?.status === "FAILED" && (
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
              title="删除节点"
              disabled={readOnly}
              onClick={() => onDeleteNode(spec.id)}
              className="cursor-pointer rounded-lg p-1.5 text-muted-foreground hover:bg-destructive/10 hover:text-destructive disabled:cursor-not-allowed disabled:opacity-40"
            >
              <Trash2 className="size-3.5" />
            </button>
          </div>
        </div>

        {/* Unified 3-Tab Switcher for ALL Node Types: 基础设置 / 高级设置 / 执行详情 */}
        <div
          role="tablist"
          aria-label="节点配置分组"
          data-testid="workflow-inspector-tabs"
          className="grid grid-cols-3 gap-1 rounded-xl border border-border/65 bg-muted/40 p-1"
        >
          {INSPECTOR_TABS.map((tab) => {
            const active = sectionTab === tab.id;
            const dotClass =
              tab.id === "basic" && errorIssues.length > 0
                ? "bg-amber-500"
                : tab.id === "advanced" && hasAdvancedConfig
                  ? "bg-indigo-500"
                  : tab.id === "execution"
                    ? executionDotClass
                    : null;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                data-testid={`workflow-inspector-tab-${tab.id}`}
                onClick={() => setSectionTab(tab.id)}
                className={`inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-lg px-2 py-1.5 text-[11.5px] font-medium transition-colors ${
                  active
                    ? "bg-background text-foreground shadow-2xs ring-1 ring-border/70"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                <span>{tab.label}</span>
                {dotClass && <span className={`size-1.5 shrink-0 rounded-full ${dotClass}`} />}
              </button>
            );
          })}
        </div>
      </div>

      {sectionTab === "basic" && (
        <fieldset key={`${spec.id}-basic`} disabled={readOnly} className="min-w-0">
          <div className="space-y-4">

          {/* Concise validation summary (no large repeated warning cards) */}
          {errorIssues.length > 0 && (
            <div
              data-testid="workflow-node-issues-banner"
              role="alert"
              className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg bg-amber-500/10 px-2.5 py-2 text-[11px] text-amber-800 dark:text-amber-300"
            >
              <AlertTriangle className="size-3.5 shrink-0" />
              <span className="font-medium">还有 {errorIssues.length} 项必填配置待完善：</span>
              <span className="text-amber-900/85 dark:text-amber-200/85">
                {errorIssues.map((i) => i.fieldLabel || i.message).join("、")}
              </span>
            </div>
          )}

          {/* Convergence helper when >= 2 upstream branches merge into this node */}
          {incomingSources.length >= 2 && spec.type !== "merge" && (
            <div
              data-testid="workflow-convergence-panel"
              className="space-y-2 rounded-xl border border-border/75 bg-muted/35 p-2.5"
            >
              <div className="text-[11px] text-foreground/85">
                已汇合 {incomingSources.length} 条上游分支：
                <span className="font-medium">{incomingSources.map((s) => s.title || s.id).join("、")}</span>
              </div>
              <p className="text-[10.5px] leading-relaxed text-muted-foreground">
                可在下方直接插入任意汇入分支变量，或先按来源分组汇总。
              </p>
              <button
                type="button"
                onClick={() => {
                  const id = `merge_${Math.random().toString(36).slice(2, 6)}`;
                  const next = groupInputs(dsl, spec.id, id);
                  if (next !== dsl) {
                    onCommitDsl(next);
                    onSelectNode(id);
                  }
                }}
                className={`${smallButton} border border-border bg-background text-foreground`}
              >
                <GitMerge className="size-3.5" /> 按来源分组汇总
              </button>
            </div>
          )}

          {/* Input Variable References (click to jump, hover to highlight source path) */}
          {spec.type !== "input" && inputBindings.length > 0 && (
            <div data-testid="workflow-inspector-bindings" className="space-y-1.5 border-b border-border/50 pb-3">
              <div className="flex items-center justify-between text-[11px] font-medium text-muted-foreground">
                <span>引用的上游变量</span>
                <span className="text-[10px] font-normal">点击定位来源</span>
              </div>
              <div className="flex flex-wrap gap-1.5">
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
                    className={`inline-flex max-w-full items-center gap-1 rounded-md border border-border/75 bg-muted/45 px-2 py-1 text-[10.5px] transition-colors ${
                      b.sourceNodeId ? "cursor-pointer hover:border-indigo-500/50 hover:bg-muted" : "cursor-default"
                    }`}
                  >
                    {b.paramName && <span className="font-mono text-muted-foreground">{b.paramName} ←</span>}
                    <span className="truncate font-medium text-foreground">{b.displaySource}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          <WorkflowNodeSettings {...props} />

          <div className="border-t border-border/60 pt-3">
            <div className="mb-2 flex items-center justify-between text-[11px] font-medium text-muted-foreground">
              <span>输出变量</span>
              <span className="text-[10px] font-normal">
                {outputConsumers.length > 0 ? `${outputConsumers.length} 处下游引用` : "下游节点可引用"}
              </span>
            </div>
            <div className="space-y-1.5">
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
                    className="rounded-lg bg-muted/40 px-2.5 py-1.5 text-[11px] transition-colors hover:bg-muted/65"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="min-w-0 flex-1">
                        <span className="font-mono font-medium text-foreground">{item.name}</span>
                        <span className="ml-1.5 text-[10px] text-muted-foreground">{item.desc}</span>
                      </div>
                      <span className="shrink-0 rounded bg-background px-1.5 py-0.5 text-[10px] text-muted-foreground">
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
                            className="inline-flex cursor-pointer items-center gap-0.5 rounded bg-background px-1.5 py-0.5 text-[10px] text-foreground/85 hover:text-indigo-600 dark:hover:text-indigo-300"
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
          </div>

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
                          {group.isElse ? "ELSE" : gIdx === 0 ? "IF" : `ELIF ${gIdx}`}
                          {group.branchLabel !== "IF" &&
                          group.branchLabel !== "满足" &&
                          group.branchLabel !== "否则"
                            ? ` · ${group.branchLabel}`
                            : ""}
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
                {(spec.type === "llm" || spec.type === "tool" || spec.type === "code") && (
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
            onDownloadFile={onDownloadFile}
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
