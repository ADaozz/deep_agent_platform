"use client";

import { Code2, Plus, SlidersHorizontal, Trash2 } from "lucide-react";
import { useState } from "react";
import { SelectMenu } from "@/components/ui/select-menu";
import type { WorkflowConditionCase, WorkflowNodeSpec } from "@/lib/api";
import { iconButton, smallButton, TemplateField, useWorkflowReadOnly } from "./WorkflowFields";
import { VariablePickerTrigger } from "./WorkflowVariablePicker";
import type { WorkflowVariable } from "./workflowGraph";
import {
  CONDITION_MAX_LENGTH,
  numericCondition,
  parseConditionExpression,
  serializeConditionRules,
  type ConditionGroup,
  type ConditionOp,
  type ConditionRule,
} from "./workflowConditions";

const CONDITION_OPS: { value: ConditionOp; label: string; unary?: boolean; kinds?: string[] }[] = [
  { value: "eq", label: "等于", kinds: ["string", "number"] },
  { value: "neq", label: "不等于", kinds: ["string", "number"] },
  { value: "gt", label: "大于", kinds: ["number"] },
  { value: "gte", label: "大于等于", kinds: ["number"] },
  { value: "lt", label: "小于", kinds: ["number"] },
  { value: "lte", label: "小于等于", kinds: ["number"] },
  { value: "contains", label: "包含", kinds: ["string"] },
  { value: "not_contains", label: "不包含", kinds: ["string"] },
  { value: "is_true", label: "为真", unary: true, kinds: ["boolean"] },
  { value: "is_false", label: "为假", unary: true, kinds: ["boolean"] },
  { value: "not_empty", label: "不为空", unary: true },
  { value: "is_empty", label: "为空", unary: true },
  { value: "is_falsy", label: "假值或空", unary: true, kinds: [] },
];

function supports(op: (typeof CONDITION_OPS)[number], kind?: string) {
  return !op.kinds || (kind ? op.kinds.includes(kind) : op.kinds.length > 0);
}

function draftId() {
  return `draft_${Math.random().toString(36).slice(2)}`;
}

function newRule(): ConditionRule {
  return { id: draftId(), variable: "", op: "eq", value: "" };
}

function RuleRow({
  rule, index, variables, onChange, onDelete,
}: {
  rule: ConditionRule;
  index: string;
  variables: WorkflowVariable[];
  onChange: (rule: ConditionRule) => void;
  onDelete: () => void;
}) {
  const readOnly = useWorkflowReadOnly();
  const kind = variables.find((v) => v.path === rule.variable)?.kind;
  const operator = CONDITION_OPS.find((item) => item.value === rule.op)!;
  const numeric = numericCondition(rule);
  const label = `条件 ${index}`;
  const testIndex = index.split(".").map((part) => Number(part) - 1).join("-");
  const selectVariable = (variable: string) => {
    const nextKind = variables.find((v) => v.path === variable)?.kind;
    const op = supports(operator, nextKind) ? rule.op : CONDITION_OPS.find((item) => supports(item, nextKind))!.value;
    const literal = nextKind === "number" ? "number" : "text";
    onChange({ ...rule, variable, op, literal, value: nextKind === kind && op === rule.op ? rule.value : "" });
  };

  return (
    <div data-testid={`condition-rule-${testIndex}`} className="rounded-lg border border-border/75 bg-background focus-within:border-indigo-500/50">
      <div className="flex flex-wrap items-center gap-1.5 p-1.5">
        <div className="flex min-w-0 flex-[1_1_7rem]">
          {variables.length ? (
            <VariablePickerTrigger
              ariaLabel={`${label} 变量`}
              testId={`condition-rule-var-${testIndex}`}
              value={rule.variable}
              placeholder="选择变量"
              variables={variables}
              disabled={readOnly}
              onChange={selectVariable}
            />
          ) : (
            <input
              data-testid={`condition-rule-var-${testIndex}`}
              disabled={readOnly}
              aria-label={`${label} 变量`}
              placeholder="inputs.field"
              value={rule.variable}
              onChange={(e) => onChange({ ...rule, variable: e.target.value })}
              className="h-7 w-full min-w-0 rounded-md bg-muted/60 px-2 font-mono text-xs text-sky-700 outline-none dark:text-sky-400"
            />
          )}
        </div>
        <SelectMenu
          ariaLabel={`${label} 运算符`}
          disabled={readOnly}
          value={rule.op}
          onChange={(op) => onChange({ ...rule, op: op as ConditionOp, value: operator.unary ? "" : rule.value })}
          options={CONDITION_OPS.filter((item) => item === operator || supports(item, kind))}
          className="h-7 shrink-0 rounded-md border-transparent bg-transparent px-1 text-xs shadow-none"
        />
        {!readOnly && (
          <button type="button" aria-label={`删除${label}`} onClick={onDelete} className={iconButton + " hover:text-destructive"}>
            <Trash2 className="size-3.5" />
          </button>
        )}
      </div>
      {!operator.unary && (
        <input
          type={numeric ? "number" : "text"}
          step={numeric ? "any" : undefined}
          disabled={readOnly}
          aria-label={`${label} 比较值`}
          placeholder={numeric ? "输入数值" : "输入文本"}
          value={rule.value}
          onChange={(e) => onChange({ ...rule, value: e.target.value })}
          className="block w-full min-w-0 rounded-b-lg border-t border-border/60 bg-muted/20 px-2.5 py-2 text-xs outline-none"
        />
      )}
    </div>
  );
}

function GroupEditor({
  group, variables, index = "", onChange, onDelete,
}: {
  group: ConditionGroup;
  variables: WorkflowVariable[];
  index?: string;
  onChange: (group: ConditionGroup) => void;
  onDelete?: () => void;
}) {
  const readOnly = useWorkflowReadOnly();
  const { combinator, rules } = group;
  const update = (next: ConditionGroup["rules"]) => {
    if (!next.length && onDelete) onDelete();
    else onChange({ ...group, rules: next });
  };
  const addGroup = () => update([...rules, {
    id: draftId(),
    combinator: combinator === "and" ? "or" : "and",
    rules: [newRule()],
  }]);

  return (
    <div
      role="group"
      aria-label={index ? `条件组 ${index}` : "分支条件"}
      className={index ? "min-w-0 space-y-2 rounded-r-lg border-l-2 border-indigo-500/35 bg-muted/30 p-2" : "min-w-0 space-y-2"}
    >
      {(index || rules.length > 1) && (
        <div className="flex flex-wrap items-center gap-1">
          {index && <span className="mr-1 text-xs font-medium text-muted-foreground">条件组</span>}
          <div className="inline-flex rounded-lg bg-muted p-0.5">
            {(["and", "or"] as const).map((value) => (
              <button
                key={value}
                type="button"
                aria-pressed={value === combinator}
                disabled={readOnly}
                onClick={() => onChange({ ...group, combinator: value })}
                className={`rounded-md px-2 py-1 text-xs ${value === combinator ? "bg-background font-medium text-foreground shadow-sm" : "text-muted-foreground"}`}
              >
                {value === "and" ? "全部满足" : "任一满足"}
              </button>
            ))}
          </div>
          {onDelete && !readOnly && (
            <button type="button" aria-label={`删除条件组 ${index}`} onClick={onDelete} className={iconButton + " ml-auto hover:text-destructive"}>
              <Trash2 className="size-3.5" />
            </button>
          )}
        </div>
      )}
      {rules.map((item, i) => {
        const props = {
          index: index ? `${index}.${i + 1}` : String(i + 1),
          variables,
          onChange: (next: ConditionGroup | ConditionRule) => update(rules.map((child) => child === item ? next : child)),
          onDelete: () => update(rules.filter((child) => child !== item)),
        };
        return "rules" in item
          ? <GroupEditor key={item.id} group={item} {...props} />
          : <RuleRow key={item.id} rule={item} {...props} />;
      })}
      {!readOnly && (
        <div className="flex flex-wrap items-center gap-x-1">
          <button type="button" onClick={() => update([...rules, newRule()])} className={smallButton}>
            <Plus className="size-3.5" />添加条件
          </button>
          <button type="button" onClick={addGroup} className={smallButton}>
            <Plus className="size-3.5" />添加条件组
          </button>
        </div>
      )}
    </div>
  );
}

function ConditionCaseRow({
  keyword, caseTag, expression, variables, error, onChangeExpression, onRemoveCase,
}: {
  keyword: "IF" | "ELIF";
  caseTag: string;
  expression: string;
  variables: WorkflowVariable[];
  error?: string;
  onChangeExpression: (expr: string) => void;
  onRemoveCase?: () => void;
}) {
  const readOnly = useWorkflowReadOnly();
  const initialDraft = () => ({ source: expression, group: parseConditionExpression(expression), issue: "" });
  const [draft, setDraft] = useState(initialDraft);
  if (draft.source !== expression) setDraft(initialDraft());
  const { group, issue } = draft;
  const parsed = group ?? parseConditionExpression(expression);
  const update = (next: ConditionGroup) => {
    if (readOnly) return;
    const value = serializeConditionRules(next.rules, next.combinator);
    const issue = !value && next.rules.length ? "请补全变量和比较值，修改未应用"
      : [...value].length > CONDITION_MAX_LENGTH ? `表达式超过 ${CONDITION_MAX_LENGTH} 字，修改未应用` : "";
    const source = issue ? expression : value;
    setDraft({ source, group: next, issue });
    if (source !== expression) onChangeExpression(source);
  };

  return (
    <div className="min-w-0 space-y-2 border-b border-border/60 py-3 first:pt-1">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="font-semibold">{keyword}</span>
        <span className="mr-auto truncate text-muted-foreground">{caseTag}</span>
        {!readOnly && (
          <>
            <button
              type="button"
              disabled={!parsed || Boolean(issue)}
              title={group ? "切换到表达式模式" : "切换回可视化条件"}
              onClick={() => setDraft({ ...draft, group: group ? null : parsed })}
              className={smallButton}
            >
              {group ? <Code2 className="size-3.5" /> : <SlidersHorizontal className="size-3.5" />}
              {group ? "表达式" : "可视化"}
            </button>
            {onRemoveCase && (
              <button type="button" aria-label={`移除 ${caseTag}`} onClick={onRemoveCase} className={iconButton + " hover:text-destructive"}>
                <Trash2 className="size-3.5" />
              </button>
            )}
          </>
        )}
      </div>
      {group ? (
        <GroupEditor group={group} variables={variables} onChange={update} />
      ) : (
        <TemplateField
          label="条件表达式"
          expression
          rows={3}
          maxLength={CONDITION_MAX_LENGTH}
          value={expression}
          onChange={(source) => {
            setDraft({ source, group: null, issue: "" });
            onChangeExpression(source);
          }}
          variables={variables}
          placeholder="inputs.amount >= 50000"
        />
      )}
      {issue ? (
        <div className="flex flex-wrap items-center gap-1 text-xs text-destructive">
          <span role="alert">{issue}</span>
          <button type="button" className={smallButton} onClick={() => setDraft(initialDraft())}>
            撤销修改
          </button>
        </div>
      ) : error && <p role="alert" className="text-xs text-destructive">{error}</p>}
    </div>
  );
}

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
  const isMultiWay = Boolean(spec.cases?.length);
  const cases: WorkflowConditionCase[] = spec.cases?.length
    ? spec.cases
    : [{ id: "case_1", label: "CASE 1", expression: spec.expression ?? "" }];

  const handleAddElifBranch = () => {
    let number = cases.length + 1;
    while (cases.some((item) => item.id === `case_${number}`)) number++;
    onUpdateNode({
      cases: [...cases, { id: `case_${number}`, label: `CASE ${number}`, expression: "" }],
    });
  };

  return (
    <div data-testid="workflow-condition-builder" key={`${spec.id}-${readOnly}`}>
      {cases.map((item, index) => (
        <ConditionCaseRow
          key={item.id}
          keyword={index === 0 ? "IF" : "ELIF"}
          caseTag={item.label || `CASE ${index + 1}`}
          expression={item.expression}
          variables={variables}
          error={!isMultiWay || !item.expression.trim() ? error : undefined}
          onChangeExpression={(expression) => onUpdateNode(
            isMultiWay
              ? { cases: cases.map((c) => c === item ? { ...c, expression } : c) }
              : { expression },
          )}
          onRemoveCase={cases.length > 1
            ? () => onUpdateNode({ cases: cases.filter((c) => c !== item) })
            : undefined}
        />
      ))}
      {!readOnly && cases.length < 12 && (
        <div className="py-3">
          <button
            type="button"
            data-testid="workflow-add-elif-btn"
            onClick={handleAddElifBranch}
            className="flex h-9 w-full items-center justify-center gap-1.5 rounded-lg bg-muted/60 text-xs font-medium transition-colors hover:bg-muted"
          >
            <Plus className="size-3.5" />
            添加分支 ELIF
          </button>
        </div>
      )}
      <div className="border-t border-border/60 pt-3 pb-1 text-xs font-semibold">ELSE · 否则</div>
    </div>
  );
}
