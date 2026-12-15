"use client";

import { Code2, Plus, SlidersHorizontal, X } from "lucide-react";
import { useMemo, useState } from "react";
import { SelectMenu } from "@/components/ui/select-menu";
import { type WorkflowConditionCase, type WorkflowNodeSpec } from "@/lib/api";
import { fieldClass, smallButton, TemplateField } from "./WorkflowFields";
import { type WorkflowVariable } from "./workflowGraph";
import { parseConditionExpression, serializeConditionRules, type ConditionOp, type ConditionRule } from "./workflowConditions";

const CONDITION_OPS: Array<{ value: ConditionOp; label: string; unary?: boolean; numeric?: boolean }> = [
  { value: "eq", label: "等于" },
  { value: "neq", label: "不等于" },
  { value: "contains", label: "包含" },
  { value: "not_contains", label: "不包含" },
  { value: "gt", label: "大于", numeric: true },
  { value: "gte", label: "大于等于", numeric: true },
  { value: "lt", label: "小于", numeric: true },
  { value: "lte", label: "小于等于", numeric: true },
  { value: "not_empty", label: "不为空", unary: true },
  { value: "is_empty", label: "为空", unary: true },
  { value: "is_true", label: "为真 (是)", unary: true },
  { value: "is_false", label: "为假 (否)", unary: true },
];

function ConditionRuleGroupEditor({
  badge,
  title,
  expression,
  variables,
  error,
  onChangeExpression,
  onTitleChange,
  onDeleteCase,
}: {
  badge: string;
  title: string;
  expression: string;
  variables: WorkflowVariable[];
  error?: string;
  onChangeExpression: (expr: string) => void;
  onTitleChange?: (nextLabel: string) => void;
  onDeleteCase?: () => void;
}) {
  const initialParsed = useMemo(() => parseConditionExpression(expression), [expression]);
  const [expressionMode, setExpressionMode] = useState<boolean>(() => Boolean(expression.trim()) && initialParsed === null);
  const [combinator, setCombinator] = useState<"and" | "or">(() => initialParsed?.combinator ?? "and");
  const [draftRules, setDraftRules] = useState<ConditionRule[]>(() =>
    initialParsed?.rules.length
      ? initialParsed.rules
      : [{ id: "rule_init", variable: variables[0]?.path ?? "", op: "not_empty", value: "" }],
  );

  const commitRules = (nextRules: ConditionRule[], nextComb: "and" | "or") => {
    setDraftRules(nextRules);
    setCombinator(nextComb);
    onChangeExpression(serializeConditionRules(nextRules, nextComb));
  };

  const variableOptions = useMemo(() => {
    const base = variables.map((v) => ({
      value: v.path,
      label: `${v.group} / ${v.label}`,
    }));
    for (const r of draftRules) {
      if (r.variable && !base.some((o) => o.value === r.variable)) {
        base.push({ value: r.variable, label: r.variable });
      }
    }
    return base;
  }, [variables, draftRules]);

  return (
    <div className="rounded-xl border border-border/80 bg-muted/25 p-2.5">
      <div className="mb-2 flex items-center justify-between gap-1.5">
        <div className="flex min-w-0 flex-1 items-center gap-1.5">
          <span className="shrink-0 rounded-md bg-muted px-1.5 py-0.5 font-mono text-[10px] font-semibold text-foreground/85">
            {badge}
          </span>
          {onTitleChange ? (
            <input
              type="text"
              aria-label={`${badge} 分支名称`}
              value={title}
              onChange={(e) => onTitleChange(e.target.value)}
              className="min-w-0 flex-1 rounded bg-transparent px-1 py-0.5 text-xs font-medium text-foreground outline-none hover:bg-background/60 focus:bg-background"
            />
          ) : (
            <span className="text-xs font-medium text-foreground">
              {title} <span className="text-destructive">*</span>
            </span>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {!expressionMode && draftRules.length >= 2 && (
            <button
              type="button"
              onClick={() => commitRules(draftRules, combinator === "and" ? "or" : "and")}
              className="rounded-md border border-border bg-background px-1.5 py-0.5 text-[10px] font-medium text-indigo-600 hover:bg-muted dark:text-indigo-400"
              title="点击切换全部满足 / 满足任意一条"
            >
              {combinator === "and" ? "且 (AND)" : "或 (OR)"}
            </button>
          )}
          <button
            type="button"
            onClick={() => setExpressionMode((v) => !v)}
            className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            {expressionMode ? <SlidersHorizontal className="size-3" /> : <Code2 className="size-3" />}
            {expressionMode ? "可视化" : "表达式"}
          </button>
          {onDeleteCase && (
            <button
              type="button"
              aria-label={`删除分支 ${title}`}
              onClick={onDeleteCase}
              className="rounded-md p-0.5 text-muted-foreground hover:bg-muted hover:text-destructive"
            >
              <X className="size-3" />
            </button>
          )}
        </div>
      </div>

      {expressionMode ? (
        <TemplateField
          label="条件表达式"
          expression
          rows={2}
          value={expression}
          onChange={onChangeExpression}
          variables={variables}
          placeholder="例如：nodes.validate.valid == True"
          error={error}
        />
      ) : (
        <div className="space-y-2">
          {draftRules.map((rule, idx) => {
            const op = CONDITION_OPS.find(option => option.value === rule.op);
            const isUnary = op?.unary;
            const isNumeric = op?.numeric;
            return (
              <div
                key={rule.id}
                data-testid={`condition-rule-${idx}`}
                className="space-y-1.5 rounded-lg border border-border/70 bg-background p-2"
              >
                <div className="flex items-center gap-1.5">
                  <div className="min-w-0 flex-1">
                    {variableOptions.length > 0 ? (
                      <SelectMenu
                        ariaLabel={`条件 ${idx + 1} 变量`}
                        value={rule.variable}
                        placeholder="选择上游或状态变量…"
                        onChange={(variable) =>
                          commitRules(
                            draftRules.map((r) => (r.id === rule.id ? { ...r, variable } : r)),
                            combinator,
                          )
                        }
                        options={variableOptions}
                        className="h-7 w-full text-[11px]"
                      />
                    ) : (
                      <input
                        type="text"
                        aria-label={`条件 ${idx + 1} 变量`}
                        placeholder="输入变量路径（如 inputs.score）"
                        value={rule.variable}
                        onChange={(e) =>
                          commitRules(
                            draftRules.map((r) => (r.id === rule.id ? { ...r, variable: e.target.value } : r)),
                            combinator,
                          )
                        }
                        className={`${fieldClass} py-1 text-[11px]`}
                      />
                    )}
                  </div>
                  {draftRules.length > 1 && (
                    <button
                      type="button"
                      aria-label={`删除条件 ${idx + 1}`}
                      onClick={() =>
                        commitRules(
                          draftRules.filter((r) => r.id !== rule.id),
                          combinator,
                        )
                      }
                      className="rounded-md p-1 text-muted-foreground hover:bg-muted hover:text-destructive"
                    >
                      <X className="size-3" />
                    </button>
                  )}
                </div>
                <div className="flex items-center gap-1.5">
                  <div className={isUnary ? "w-full" : "w-[44%] shrink-0"}>
                    <SelectMenu
                      ariaLabel={`条件 ${idx + 1} 运算符`}
                      value={rule.op}
                      onChange={(op) =>
                        commitRules(
                          draftRules.map((r) => (r.id === rule.id ? { ...r, op: op as ConditionOp } : r)),
                          combinator,
                        )
                      }
                      options={CONDITION_OPS.map((o) => ({ value: o.value, label: o.label }))}
                      className="h-7 w-full text-[11px]"
                    />
                  </div>
                  {!isUnary && (
                    <input
                      type={isNumeric ? "number" : "text"}
                      aria-label={`条件 ${idx + 1} 比较值`}
                      placeholder={isNumeric ? "输入数值…" : "输入比较值…"}
                      value={rule.value}
                      onChange={(e) =>
                        commitRules(
                          draftRules.map((r) => (r.id === rule.id ? { ...r, value: e.target.value } : r)),
                          combinator,
                        )
                      }
                      className={`${fieldClass} h-7 py-1 text-[11px]`}
                    />
                  )}
                </div>
              </div>
            );
          })}
          <button
            type="button"
            onClick={() =>
              commitRules(
                [
                  ...draftRules,
                  {
                    id: `rule_${Date.now().toString(36)}`,
                    variable: variables[0]?.path ?? "",
                    op: "eq",
                    value: "",
                  },
                ],
                combinator,
              )
            }
            className={`${smallButton} w-full border border-dashed border-border bg-background/60 py-1 text-[11px]`}
          >
            <Plus className="size-3" /> 添加条件
          </button>
          {error && (
            <p role="alert" className="text-[11px] text-destructive">
              {error}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

// Multi-way Condition Editor (IF / ELIF / ELSE)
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
  const isMultiWay = Boolean(spec.cases && spec.cases.length > 0);
  const cases: WorkflowConditionCase[] = spec.cases ?? [];
  const handleAddElifBranch = () => {
    if (!isMultiWay) {
      onUpdateNode({
        cases: [
          { id: "case_1", label: "分支 1", expression: spec.expression ?? "" },
          { id: "case_2", label: "分支 2", expression: "" },
        ],
      });
      return;
    }
    const nextIdx = cases.length + 1;
    let id = `case_${nextIdx}`;
    while (cases.some((c) => c.id === id)) id = `case_${Math.random().toString(36).slice(2, 6)}`;
    onUpdateNode({
      cases: [...cases, { id, label: `分支 ${nextIdx}`, expression: "" }],
    });
  };

  return (
    <div className="space-y-3" data-testid="workflow-condition-builder">
      {isMultiWay ? (
        <div className="space-y-2.5">
          {cases.map((c, idx) => (
            <ConditionRuleGroupEditor
              key={c.id}
              badge={idx === 0 ? "IF" : `ELIF ${idx}`}
              title={c.label || c.id}
              expression={c.expression}
              variables={variables}
              error={!c.expression.trim() ? error : undefined}
              onTitleChange={(label) =>
                onUpdateNode({
                  cases: cases.map((item) => (item.id === c.id ? { ...item, label } : item)),
                })
              }
              onChangeExpression={(expression) =>
                onUpdateNode({
                  cases: cases.map((item) => (item.id === c.id ? { ...item, expression } : item)),
                })
              }
              onDeleteCase={
                cases.length > 1
                  ? () => onUpdateNode({ cases: cases.filter((item) => item.id !== c.id) })
                  : undefined
              }
            />
          ))}
        </div>
      ) : (
        <ConditionRuleGroupEditor
          badge="IF"
          title="满足条件"
          expression={spec.expression ?? ""}
          variables={variables}
          error={error}
          onChangeExpression={(expression) => onUpdateNode({ expression })}
        />
      )}

      <button
        type="button"
        onClick={handleAddElifBranch}
        className={`${smallButton} w-full border border-dashed border-border bg-muted/30 py-1.5 text-[11px] text-foreground/85 hover:bg-muted`}
      >
        <Plus className="size-3.5" /> 添加 ELIF 多路分支
      </button>
    </div>
  );
}
