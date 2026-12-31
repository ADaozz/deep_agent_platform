"use client";

import { Code2, Plus, SlidersHorizontal, Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { SelectMenu } from "@/components/ui/select-menu";
import { type WorkflowConditionCase, type WorkflowNodeSpec } from "@/lib/api";
import { TemplateField, useWorkflowReadOnly } from "./WorkflowFields";
import { VariablePickerTrigger } from "./WorkflowVariablePicker";
import { type WorkflowVariable } from "./workflowGraph";
import { parseConditionExpression, serializeConditionRules, type ConditionOp, type ConditionRule } from "./workflowConditions";

const CONDITION_OPS: Array<{ value: ConditionOp; label: string; unary?: boolean; numeric?: boolean }> = [
  { value: "contains", label: "包含" },
  { value: "not_contains", label: "不包含" },
  { value: "eq", label: "等于" },
  { value: "neq", label: "不等于" },
  { value: "gt", label: "大于", numeric: true },
  { value: "gte", label: "大于等于", numeric: true },
  { value: "lt", label: "小于", numeric: true },
  { value: "lte", label: "小于等于", numeric: true },
  { value: "not_empty", label: "不为空", unary: true },
  { value: "is_empty", label: "为空", unary: true },
  { value: "is_true", label: "为真", unary: true },
  { value: "is_false", label: "为假", unary: true },
];

function ConditionCaseRow({
  keyword,
  caseTag,
  expression,
  variables,
  error,
  canRemoveCase,
  onChangeExpression,
  onRemoveCase,
}: {
  keyword: "IF" | "ELIF";
  caseTag: string;
  expression: string;
  variables: WorkflowVariable[];
  error?: string;
  canRemoveCase: boolean;
  onChangeExpression: (expr: string) => void;
  onRemoveCase?: () => void;
}) {
  const readOnly = useWorkflowReadOnly();
  const parsed = useMemo(() => parseConditionExpression(expression), [expression]);
  const [expressionMode, setExpressionMode] = useState<boolean>(
    () => Boolean(expression.trim()) && parsed === null,
  );
  const [combinator, setCombinator] = useState<"and" | "or">(() => parsed?.combinator ?? "and");
  const [draftRules, setDraftRules] = useState<ConditionRule[]>(() => parsed?.rules ?? []);

  useEffect(() => {
    const nextParsed = parseConditionExpression(expression);
    if (nextParsed === null && expression.trim()) {
      setExpressionMode(true);
    } else if (nextParsed) {
      setCombinator(nextParsed.combinator);
      setDraftRules((prev) => {
        const serializedPrev = serializeConditionRules(prev, combinator);
        if (serializedPrev === expression.trim()) return prev;
        return nextParsed.rules;
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [expression]);

  const commitRules = (nextRules: ConditionRule[], nextComb: "and" | "or") => {
    setDraftRules(nextRules);
    setCombinator(nextComb);
    onChangeExpression(serializeConditionRules(nextRules, nextComb));
  };

  const handleAddRule = () => {
    setExpressionMode(false);
    commitRules(
      [
        ...draftRules,
        {
          id: `rule_${Date.now().toString(36)}_${draftRules.length}`,
          variable: variables[0]?.path ?? "",
          op: "contains",
          value: "",
        },
      ],
      combinator,
    );
  };

  return (
    <div className="grid grid-cols-[46px_minmax(0,1fr)] items-start gap-2 border-b border-border/60 py-3 first:pt-1">
      {/* Left: IF / ELIF + CASE1 / CASE2 */}
      <div className="pt-1 select-none">
        <div className="text-[12px] font-semibold tracking-tight text-foreground">{keyword}</div>
        <div className="mt-0.5 font-mono text-[10px] font-medium text-muted-foreground/80">
          {caseTag}
        </div>
      </div>

      {/* Right: condition rule cards + footer actions */}
      <div className="min-w-0 space-y-2">
        {expressionMode ? (
          <TemplateField
            label="条件表达式"
            expression
            rows={2}
            value={expression}
            onChange={onChangeExpression}
            variables={variables}
            placeholder="例如：inputs.amount > 50000"
            error={error}
          />
        ) : (
          draftRules.length > 0 && (
            <div className="space-y-2">
              {draftRules.map((rule, idx) => {
                const opMeta = CONDITION_OPS.find((o) => o.value === rule.op);
                const isUnary = opMeta?.unary;
                const isNumeric = opMeta?.numeric;
                return (
                  <div
                    key={rule.id}
                    data-testid={`condition-rule-${idx}`}
                    className="flex items-start gap-1.5"
                  >
                    <div className="min-w-0 flex-1 overflow-hidden rounded-xl border border-border/75 bg-muted/30 dark:bg-white/[0.04]">
                      {/* Row 1: Unified single Variable chip + Dify grouped picker | Operator dropdown */}
                      <div className="flex items-center gap-1.5 px-2 py-1.5">
                        <div className="flex min-w-0 flex-1 items-center">
                          {variables.length > 0 || rule.variable ? (
                            <VariablePickerTrigger
                              ariaLabel={`条件 ${idx + 1} 变量`}
                              testId={`condition-rule-var-${idx}`}
                              value={rule.variable}
                              placeholder="选择变量"
                              variables={variables}
                              disabled={readOnly}
                              onChange={(variable) =>
                                commitRules(
                                  draftRules.map((r) => (r.id === rule.id ? { ...r, variable } : r)),
                                  combinator,
                                )
                              }
                            />
                          ) : (
                            <div
                              data-testid={`condition-rule-var-${idx}`}
                              className="inline-flex h-7 max-w-full items-center gap-1.5 rounded-md border border-border/75 bg-muted/65 px-2 dark:border-white/[0.1] dark:bg-black/45"
                            >
                              <span
                                aria-hidden="true"
                                className="inline-flex size-4 shrink-0 items-center justify-center rounded border border-sky-500/45 bg-sky-500/10 font-mono text-[9.5px] font-semibold leading-none text-sky-500"
                              >
                                x
                              </span>
                              <input
                                type="text"
                                disabled={readOnly}
                                aria-label={`条件 ${idx + 1} 变量`}
                                placeholder="inputs.field"
                                value={rule.variable}
                                onChange={(e) =>
                                  commitRules(
                                    draftRules.map((r) =>
                                      r.id === rule.id ? { ...r, variable: e.target.value } : r,
                                    ),
                                    combinator,
                                  )
                                }
                                className="w-full min-w-[80px] bg-transparent font-mono text-[11.5px] text-sky-700 outline-none placeholder:text-muted-foreground/60 dark:text-sky-400"
                              />
                            </div>
                          )}
                        </div>

                        <span aria-hidden="true" className="h-3.5 w-px shrink-0 bg-border/80" />

                        <div className="w-[74px] shrink-0">
                          <SelectMenu
                            ariaLabel={`条件 ${idx + 1} 运算符`}
                            disabled={readOnly}
                            value={rule.op}
                            onChange={(op) =>
                              commitRules(
                                draftRules.map((r) =>
                                  r.id === rule.id ? { ...r, op: op as ConditionOp } : r,
                                ),
                                combinator,
                              )
                            }
                            options={CONDITION_OPS.map((o) => ({ value: o.value, label: o.label }))}
                            className="h-6 w-full border-transparent bg-transparent px-1 text-[11.5px] text-foreground shadow-none hover:bg-foreground/[0.05]"
                          />
                        </div>
                      </div>

                      {/* Row 2: Value input */}
                      {!isUnary && (
                        <div className="border-t border-border/55 bg-background/40 dark:bg-black/15">
                          <input
                            type={isNumeric ? "number" : "text"}
                            disabled={readOnly}
                            aria-label={`条件 ${idx + 1} 比较值`}
                            placeholder="输入值"
                            value={rule.value}
                            onChange={(e) =>
                              commitRules(
                                draftRules.map((r) =>
                                  r.id === rule.id ? { ...r, value: e.target.value } : r,
                                ),
                                combinator,
                              )
                            }
                            className="w-full bg-transparent px-2.5 py-2 text-xs text-foreground outline-none placeholder:text-muted-foreground/55"
                          />
                        </div>
                      )}
                    </div>

                    {!readOnly && (
                      <button
                        type="button"
                        aria-label={`删除条件 ${idx + 1}`}
                        title="删除此条件"
                        onClick={() =>
                          commitRules(
                            draftRules.filter((r) => r.id !== rule.id),
                            combinator,
                          )
                        }
                        className="mt-1.5 inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-muted-foreground/75 transition-colors hover:bg-muted hover:text-destructive"
                      >
                        <Trash2 className="size-3.5" />
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          )
        )}

        {/* Footer actions: [+ 添加条件] [AND/OR] [</>] ... [🗑 移除] */}
        {!readOnly && (
          <div className="flex items-center justify-between gap-2 pt-0.5">
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={handleAddRule}
                className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-lg bg-muted/70 px-2.5 text-[11px] font-medium text-foreground/90 transition-colors hover:bg-muted dark:bg-white/[0.08] dark:hover:bg-white/[0.12]"
              >
                <Plus className="size-3" />
                <span>添加条件</span>
              </button>
              {!expressionMode && draftRules.length >= 2 && (
                <button
                  type="button"
                  onClick={() => commitRules(draftRules, combinator === "and" ? "or" : "and")}
                  title="点击切换 AND / OR"
                  className="inline-flex h-7 cursor-pointer items-center rounded-lg border border-border/75 px-2 font-mono text-[10.5px] font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                >
                  {combinator.toUpperCase()}
                </button>
              )}
              <button
                type="button"
                title={expressionMode ? "切换回可视化条件" : "切换到表达式模式"}
                onClick={() => setExpressionMode((v) => !v)}
                className="inline-flex size-7 cursor-pointer items-center justify-center rounded-lg text-muted-foreground/75 transition-colors hover:bg-muted hover:text-foreground"
              >
                {expressionMode ? <SlidersHorizontal className="size-3.5" /> : <Code2 className="size-3.5" />}
              </button>
            </div>

            {canRemoveCase && onRemoveCase && (
              <button
                type="button"
                aria-label={`移除 ${caseTag}`}
                onClick={onRemoveCase}
                className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-lg px-2 text-[11px] text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive"
              >
                <Trash2 className="size-3" />
                <span>移除</span>
              </button>
            )}
          </div>
        )}

        {error && (
          <p role="alert" className="text-[11px] text-destructive">
            {error}
          </p>
        )}
      </div>
    </div>
  );
}

// Multi-way Condition Editor (IF / ELIF / ELSE) matching clean Dify layout
export function ConditionVisualEditor({
  spec,
  variables,
  error,
  onUpdateNode,
}: {
  spec: WorkflowNodeSpec;
  variables: WorkflowVariable[];
  error?: string;
  onUpdateNode: (patch: Partial<WorkflowNodeSpec>) => void;
}) {
  const readOnly = useWorkflowReadOnly();
  const isMultiWay = Boolean(spec.cases && spec.cases.length > 0);
  const cases: WorkflowConditionCase[] = spec.cases ?? [];

  const handleAddElifBranch = () => {
    if (!isMultiWay) {
      onUpdateNode({
        cases: [
          { id: "case_1", label: "CASE 1", expression: spec.expression ?? "" },
          { id: "case_2", label: "CASE 2", expression: "" },
        ],
      });
      return;
    }
    const nextIdx = cases.length + 1;
    let id = `case_${nextIdx}`;
    while (cases.some((c) => c.id === id)) id = `case_${Math.random().toString(36).slice(2, 6)}`;
    onUpdateNode({
      cases: [...cases, { id, label: `CASE ${nextIdx}`, expression: "" }],
    });
  };

  return (
    <div data-testid="workflow-condition-builder">
      {isMultiWay ? (
        <div>
          {cases.map((c, idx) => (
            <ConditionCaseRow
              key={c.id}
              keyword={idx === 0 ? "IF" : "ELIF"}
              caseTag={`CASE${idx + 1}`}
              expression={c.expression}
              variables={variables}
              error={!c.expression.trim() ? error : undefined}
              canRemoveCase={cases.length > 1}
              onChangeExpression={(expression) =>
                onUpdateNode({
                  cases: cases.map((item) => (item.id === c.id ? { ...item, expression } : item)),
                })
              }
              onRemoveCase={() => onUpdateNode({ cases: cases.filter((item) => item.id !== c.id) })}
            />
          ))}
        </div>
      ) : (
        <ConditionCaseRow
          keyword="IF"
          caseTag="CASE1"
          expression={spec.expression ?? ""}
          variables={variables}
          error={error}
          canRemoveCase={Boolean((spec.expression ?? "").trim())}
          onChangeExpression={(expression) => onUpdateNode({ expression })}
          onRemoveCase={() => onUpdateNode({ expression: "" })}
        />
      )}

      {/* Full-width + ELIF button */}
      {!readOnly && (
        <div className="py-3">
          <button
            type="button"
            data-testid="workflow-add-elif-btn"
            onClick={handleAddElifBranch}
            className="flex h-9 w-full cursor-pointer items-center justify-center gap-1.5 rounded-lg bg-muted/60 text-xs font-medium text-foreground/90 transition-colors hover:bg-muted dark:bg-white/[0.07] dark:hover:bg-white/[0.11]"
          >
            <Plus className="size-3.5" />
            <span>ELIF</span>
          </button>
        </div>
      )}

      {/* ELSE section */}
      <div className="border-t border-border/60 pt-3 pb-1">
        <div className="text-xs font-semibold text-foreground">ELSE</div>
      </div>
    </div>
  );
}
