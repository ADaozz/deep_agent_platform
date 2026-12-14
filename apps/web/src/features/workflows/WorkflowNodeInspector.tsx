"use client";

import { useQuery } from "@tanstack/react-query";
import {
  AlertTriangle,
  Check,
  Code2,
  Copy,
  Database,
  Download,
  Eye,
  File,
  FileCode2,
  FileSpreadsheet,
  FileText,
  GitMerge,
  Globe,
  Plus,
  Repeat,
  RotateCcw,
  ShieldAlert,
  SlidersHorizontal,
  Terminal,
  Trash2,
  Wrench,
  X,
} from "lucide-react";
import React, { useEffect, useMemo, useState } from "react";

import { useModalHost, type ModalComponentProps } from "@/components/modal/ModalHost";
import { LibraryPickerModal } from "@/components/modal/Modals";
import { SelectMenu } from "@/components/ui/select-menu";
import {
  fetchModels,
  knowledgeApi,
  workflowsApi,
  type AuthSession,
  type WorkflowConditionCase,
  type WorkflowDSL,
  type WorkflowEdgeSpec,
  type WorkflowNodeRunItem,
  type WorkflowNodeSpec,
  type WorkflowNodeType,
  type WorkflowOutputFieldSpec,
} from "@/lib/api";
import { nodeTypeIcon, workflowStatusMeta } from "./WorkflowCard";
import {
  conditionPath,
  fieldClass,
  MappingFields,
  Section,
  smallButton,
  TemplateField,
} from "./WorkflowFields";
import { InputDefinitions, reviewFields, reviewInputs } from "./WorkflowInputs";
import { PythonCodeEditor } from "./PythonCodeEditor";
import {
  branchOf,
  conditionBranchesOf,
  connectSteps,
  directBranches,
  formatDurationMs,
  formatNodeMetricSummary,
  formatTokenCount,
  groupInputs,
  nodeInputBindings,
  nodeLabels,
  nodeNextSteps,
  nodeOutputConsumers,
  nodeOutputFields,
  removeEdge,
  upstreamIds,
  type StepLocation,
  type WorkflowHoverFocus,
  type WorkflowVariable,
} from "./workflowGraph";
import type { LocalizedNodeIssue } from "./workflowValidation";

// ---------------------------------------------------------------------------
// Dify-style visual condition rule builder (round-trips safe Python AST expr)
// ---------------------------------------------------------------------------

type ConditionOp =
  | "eq"
  | "neq"
  | "contains"
  | "not_contains"
  | "gt"
  | "gte"
  | "lt"
  | "lte"
  | "not_empty"
  | "is_empty"
  | "is_true"
  | "is_false";

export interface ConditionRule {
  id: string;
  variable: string;
  op: ConditionOp;
  value: string;
}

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

const UNARY_OPS = new Set<ConditionOp>(["not_empty", "is_empty", "is_true", "is_false"]);
const NUMERIC_OPS = new Set<ConditionOp>(["gt", "gte", "lt", "lte"]);

function formatLiteral(raw: string, numeric = false): string {
  const trimmed = raw.trim();
  if (numeric || (trimmed !== "" && /^-?\d+(\.\d+)?$/.test(trimmed))) {
    return trimmed === "" ? "0" : trimmed;
  }
  if (trimmed === "true" || trimmed === "True") return "True";
  if (trimmed === "false" || trimmed === "False") return "False";
  return JSON.stringify(raw);
}

function unquoteString(raw: string): string {
  const s = raw.trim();
  if ((s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'"))) {
    try {
      return JSON.parse(s.startsWith("'") ? `"${s.slice(1, -1).replace(/"/g, '\\"')}"` : s);
    } catch {
      return s.slice(1, -1);
    }
  }
  return s;
}

export function serializeConditionRules(rules: ConditionRule[], combinator: "and" | "or"): string {
  const clauses = rules
    .filter((r) => r.variable.trim())
    .map((r) => {
      const path = conditionPath(r.variable.trim());
      switch (r.op) {
        case "is_true":
          return `${path} == True`;
        case "is_false":
          return `${path} == False`;
        case "is_empty":
          return `not ${path}`;
        case "not_empty":
          return `(${path} != None and ${path} != "")`;
        case "contains":
          return `${JSON.stringify(r.value)} in ${path}`;
        case "not_contains":
          return `${JSON.stringify(r.value)} not in ${path}`;
        case "eq":
          return `${path} == ${formatLiteral(r.value, false)}`;
        case "neq":
          return `${path} != ${formatLiteral(r.value, false)}`;
        case "gt":
          return `${path} > ${formatLiteral(r.value, true)}`;
        case "gte":
          return `${path} >= ${formatLiteral(r.value, true)}`;
        case "lt":
          return `${path} < ${formatLiteral(r.value, true)}`;
        case "lte":
          return `${path} <= ${formatLiteral(r.value, true)}`;
      }
    });
  return clauses.join(` ${combinator} `);
}

function splitTopLevel(expr: string, sep: " and " | " or "): string[] {
  const parts: string[] = [];
  let depth = 0;
  let quote: string | null = null;
  let start = 0;
  for (let i = 0; i < expr.length; i++) {
    const ch = expr[i];
    if (quote) {
      if (ch === "\\" && i + 1 < expr.length) {
        i++;
      } else if (ch === quote) {
        quote = null;
      }
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
      continue;
    }
    if (ch === "(" || ch === "[") depth++;
    else if (ch === ")" || ch === "]") depth = Math.max(0, depth - 1);
    else if (depth === 0 && expr.slice(i, i + sep.length) === sep) {
      parts.push(expr.slice(start, i).trim());
      start = i + sep.length;
      i += sep.length - 1;
    }
  }
  parts.push(expr.slice(start).trim());
  return parts;
}

const VAR_PATH_RE = String.raw`(?:inputs|nodes|state|loop)(?:\.[a-zA-Z0-9_-]+|\[(?:"[^"]+"|'[^']+')\])+`;

function normalizeVarPath(raw: string): string {
  return raw.replace(/\[(?:"([^"]+)"|'([^']+)')\]/g, (_, a, b) => `.${a ?? b}`);
}

function parseSingleClause(clause: string, index: number): ConditionRule | null {
  const c = clause.trim();
  const id = `rule_${index}`;

  const notEmptyMatch = c.match(
    new RegExp(`^\\((${VAR_PATH_RE})\\s*!=\\s*None\\s+and\\s+(${VAR_PATH_RE})\\s*!=\\s*(?:""|'')\\)$`),
  );
  if (notEmptyMatch && notEmptyMatch[1] === notEmptyMatch[2]) {
    return { id, variable: normalizeVarPath(notEmptyMatch[1]), op: "not_empty", value: "" };
  }
  const emptyMatch = c.match(new RegExp(`^not\\s+(${VAR_PATH_RE})$`));
  if (emptyMatch) {
    return { id, variable: normalizeVarPath(emptyMatch[1]), op: "is_empty", value: "" };
  }
  const containsMatch = c.match(
    new RegExp(`^((?:"(?:[^"\\\\]|\\\\.)*"|'(?:[^'\\\\]|\\\\.)*'))\\s+(not\\s+in|in)\\s+(${VAR_PATH_RE})$`),
  );
  if (containsMatch) {
    return {
      id,
      variable: normalizeVarPath(containsMatch[3]),
      op: containsMatch[2].startsWith("not") ? "not_contains" : "contains",
      value: unquoteString(containsMatch[1]),
    };
  }
  const cmpMatch = c.match(new RegExp(`^(${VAR_PATH_RE})\\s*(==|!=|>=|<=|>|<)\\s*(.+)$`));
  if (cmpMatch) {
    const variable = normalizeVarPath(cmpMatch[1]);
    const rawOp = cmpMatch[2];
    const rhs = cmpMatch[3].trim();
    if (rawOp === "==" && (rhs === "True" || rhs === "true")) {
      return { id, variable, op: "is_true", value: "" };
    }
    if (rawOp === "==" && (rhs === "False" || rhs === "false")) {
      return { id, variable, op: "is_false", value: "" };
    }
    const opMap: Record<string, ConditionOp> = {
      "==": "eq",
      "!=": "neq",
      ">": "gt",
      ">=": "gte",
      "<": "lt",
      "<=": "lte",
    };
    return { id, variable, op: opMap[rawOp], value: unquoteString(rhs) };
  }
  return null;
}

export function parseConditionExpression(
  expr: string,
): { combinator: "and" | "or"; rules: ConditionRule[] } | null {
  const clean = expr.trim();
  if (!clean) return { combinator: "and", rules: [] };

  const orParts = splitTopLevel(clean, " or ");
  if (orParts.length > 1) {
    const parsed = orParts.map((part, idx) => parseSingleClause(part, idx));
    if (parsed.every((p): p is ConditionRule => p !== null)) {
      return { combinator: "or", rules: parsed };
    }
    return null;
  }

  const andParts = splitTopLevel(clean, " and ");
  const parsed = andParts.map((part, idx) => parseSingleClause(part, idx));
  if (parsed.every((p): p is ConditionRule => p !== null)) {
    return { combinator: "and", rules: parsed };
  }
  return null;
}

// ---------------------------------------------------------------------------
// Single clause-group editor (reused by binary IF and every multi-way IF/ELIF)
// ---------------------------------------------------------------------------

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
            const isUnary = UNARY_OPS.has(rule.op);
            const isNumeric = NUMERIC_OPS.has(rule.op);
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

// ---------------------------------------------------------------------------
// Multi-way Condition Editor (IF / ELIF / ELSE)
// ---------------------------------------------------------------------------

function ConditionVisualEditor({
  spec,
  dsl,
  variables,
  error,
  onUpdateNode,
  onAddBranch,
}: {
  spec: WorkflowNodeSpec;
  dsl: WorkflowDSL;
  variables: WorkflowVariable[];
  error?: string;
  onUpdateNode: (patch: Partial<WorkflowNodeSpec>) => void;
  onAddBranch: (branch: string) => void;
}) {
  const isMultiWay = Boolean(spec.cases && spec.cases.length > 0);
  const cases: WorkflowConditionCase[] = spec.cases ?? [];
  const ports = useMemo(() => conditionBranchesOf(spec), [spec]);

  const branchTargets = useMemo(() => {
    const byId = new Map(dsl.nodes.map((n) => [n.id, n]));
    const map = new Map<string, string[]>();
    for (const e of dsl.edges) {
      if (e.source !== spec.id) continue;
      const b = branchOf(e.condition_label) ?? ports[0]?.id ?? "true";
      const list = map.get(b) ?? [];
      list.push(`${byId.get(e.target)?.title || e.target}${e.edge_kind === "loop_back" ? "（循环）" : ""}`);
      map.set(b, list);
    }
    return map;
  }, [dsl.edges, dsl.nodes, ports, spec.id]);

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

// ---------------------------------------------------------------------------
// Structured JSON Output Schema editor for LLM nodes
// ---------------------------------------------------------------------------

const OUTPUT_FIELD_TYPES: Array<{ value: NonNullable<WorkflowOutputFieldSpec["type"]>; label: string }> = [
  { value: "string", label: "文本" },
  { value: "number", label: "数字" },
  { value: "boolean", label: "布尔" },
  { value: "array", label: "列表" },
  { value: "object", label: "对象" },
];

function StructuredOutputSchemaEditor({
  schema,
  onChange,
}: {
  schema: Record<string, WorkflowOutputFieldSpec>;
  onChange: (next: Record<string, WorkflowOutputFieldSpec>) => void;
}) {
  const [newName, setNewName] = useState("");
  const [newType, setNewType] = useState<NonNullable<WorkflowOutputFieldSpec["type"]>>("string");
  const [newDesc, setNewDesc] = useState("");

  const addField = () => {
    const clean = newName.trim().replace(/[^a-zA-Z0-9_-]/g, "_");
    if (!clean || schema[clean]) return;
    onChange({
      ...schema,
      [clean]: { type: newType, description: newDesc.trim(), required: true },
    });
    setNewName("");
    setNewDesc("");
  };

  return (
    <div className="space-y-2 rounded-xl border border-border/80 bg-muted/20 p-2.5" data-testid="llm-output-schema-editor">
      {Object.entries(schema).map(([name, field]) => (
        <div
          key={name}
          className="flex items-center justify-between gap-2 rounded-lg border border-border/70 bg-background px-2.5 py-1.5 text-[11px]"
        >
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-1.5">
              <span className="font-mono font-medium text-foreground">{name}</span>
              <span className="rounded bg-muted px-1 text-[10px] text-muted-foreground">
                {OUTPUT_FIELD_TYPES.find((t) => t.value === field.type)?.label ?? "文本"}
              </span>
            </div>
            {field.description && <div className="truncate text-[10px] text-muted-foreground">{field.description}</div>}
          </div>
          <button
            type="button"
            aria-label={`删除输出字段 ${name}`}
            onClick={() => {
              const rest = { ...schema };
              delete rest[name];
              onChange(rest);
            }}
            className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-destructive"
          >
            <X className="size-3" />
          </button>
        </div>
      ))}
      <div className="space-y-1.5 pt-1">
        <div className="flex items-center gap-1.5">
          <input
            type="text"
            aria-label="新增输出字段名"
            placeholder="字段名（如 route / score）"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            className={`${fieldClass} h-7 flex-1 py-1 font-mono text-[11px]`}
          />
          <div className="w-20 shrink-0">
            <SelectMenu
              ariaLabel="输出字段类型"
              value={newType}
              onChange={(v) => setNewType(v as NonNullable<WorkflowOutputFieldSpec["type"]>)}
              options={OUTPUT_FIELD_TYPES}
              className="h-7 w-full text-[11px]"
            />
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          <input
            type="text"
            aria-label="新增输出字段说明"
            placeholder="字段含义说明（可选）"
            value={newDesc}
            onChange={(e) => setNewDesc(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                addField();
              }
            }}
            className={`${fieldClass} h-7 flex-1 py-1 text-[11px]`}
          />
          <button
            type="button"
            onClick={addField}
            disabled={!newName.trim()}
            className="inline-flex h-7 shrink-0 items-center gap-1 rounded-lg bg-foreground px-2.5 text-[11px] font-medium text-background disabled:opacity-40"
          >
            <Plus className="size-3" /> 添加
          </button>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Bounded Loop-Back Edge Editor (LangGraph cyclic repair with circuit-breaker)
// ---------------------------------------------------------------------------

function LoopBackEdgeEditor({
  dsl,
  spec,
  variables,
  onCommitDsl,
}: {
  dsl: WorkflowDSL;
  spec: WorkflowNodeSpec;
  variables: WorkflowVariable[];
  onCommitDsl: (next: WorkflowDSL) => void;
}) {
  const ancestors = useMemo(() => {
    const ids = upstreamIds(dsl, spec.id);
    return dsl.nodes.filter((n) => ids.has(n.id) && n.type !== "input");
  }, [dsl, spec.id]);

  const outgoingLoops = useMemo(
    () =>
      dsl.edges
        .map((edge, idx) => ({ edge, idx }))
        .filter(({ edge }) => edge.source === spec.id && edge.edge_kind === "loop_back"),
    [dsl.edges, spec.id],
  );

  const [targetId, setTargetId] = useState("");
  const [branchId, setBranchId] = useState(() => (spec.type === "condition" ? conditionBranchesOf(spec)[0]?.id ?? "true" : ""));
  const [maxIterations, setMaxIterations] = useState(3);
  const [stagnationKey, setStagnationKey] = useState("");

  if (ancestors.length === 0 && outgoingLoops.length === 0) return null;

  const updateEdgeAt = (idx: number, patch: Partial<WorkflowEdgeSpec>) => {
    onCommitDsl({
      ...dsl,
      edges: dsl.edges.map((e, i) => (i === idx ? { ...e, ...patch } : e)),
    });
  };

  return (
    <Section title={`循环回退${outgoingLoops.length ? ` (${outgoingLoops.length})` : ""}`}>
      {outgoingLoops.map(({ edge, idx }) => {
        const tgt = dsl.nodes.find((n) => n.id === edge.target);
        return (
          <div key={idx} className="space-y-2 rounded-xl border border-violet-500/30 bg-violet-500/[0.06] p-2.5 text-[11px]">
            <div className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 font-medium text-foreground">
                <Repeat className="size-3.5 text-violet-600 dark:text-violet-400" />
                回退至「{tgt?.title || edge.target}」
                {edge.condition_label ? `（${edge.condition_label}）` : ""}
              </span>
              <button
                type="button"
                aria-label="删除循环回退边"
                onClick={() => onCommitDsl(removeEdge(dsl, idx))}
                className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-destructive"
              >
                <X className="size-3" />
              </button>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <label className="space-y-1">
                <span className="text-[10px] text-muted-foreground">最大循环次数</span>
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={edge.max_iterations ?? 3}
                  onChange={(e) =>
                    updateEdgeAt(idx, { max_iterations: Math.max(1, Math.min(20, Number(e.target.value) || 1)) })
                  }
                  className={`${fieldClass} h-7 py-1 text-[11px]`}
                />
              </label>
              <label className="space-y-1">
                <span className="text-[10px] text-muted-foreground">停滞熔断指纹路径</span>
                <input
                  type="text"
                  placeholder="如 nodes.val.error_signature"
                  value={edge.stagnation_key ?? ""}
                  onChange={(e) => updateEdgeAt(idx, { stagnation_key: e.target.value.trim() || null })}
                  className={`${fieldClass} h-7 py-1 font-mono text-[10px]`}
                />
              </label>
            </div>
          </div>
        );
      })}

      {ancestors.length > 0 && (
        <div className="space-y-2 rounded-xl border border-dashed border-border/80 bg-muted/20 p-2.5">
          <div className="space-y-1">
            <span className="text-[10px] text-muted-foreground">回退目标（上游节点）</span>
            <SelectMenu
              ariaLabel="循环回退目标节点"
              value={targetId}
              placeholder="选择上游祖先节点…"
              onChange={setTargetId}
              options={ancestors.map((n) => ({ value: n.id, label: `${n.title || n.id} (${nodeLabels[n.type]})` }))}
              className="h-7 w-full text-[11px]"
            />
          </div>
          {spec.type === "condition" && (
            <div className="space-y-1">
              <span className="text-[10px] text-muted-foreground">触发分支</span>
              <SelectMenu
                ariaLabel="循环触发分支"
                value={branchId}
                onChange={setBranchId}
                options={conditionBranchesOf(spec).map((p) => ({ value: p.id, label: p.label }))}
                className="h-7 w-full text-[11px]"
              />
            </div>
          )}
          <div className="grid grid-cols-2 gap-1.5">
            <label className="space-y-1">
              <span className="text-[10px] text-muted-foreground">最多循环</span>
              <input
                type="number"
                min={1}
                max={20}
                value={maxIterations}
                onChange={(e) => setMaxIterations(Math.max(1, Math.min(20, Number(e.target.value) || 3)))}
                className={`${fieldClass} h-7 py-1 text-[11px]`}
              />
            </label>
            <div className="space-y-1">
              <span className="text-[10px] text-muted-foreground">停滞熔断变量（可选）</span>
              <SelectMenu
                ariaLabel="停滞熔断变量"
                value={stagnationKey}
                placeholder="不启用"
                onChange={setStagnationKey}
                options={[
                  { value: "", label: "不启用" },
                  ...variables.map((v) => ({ value: v.path, label: `${v.group} / ${v.label}` })),
                ]}
                className="h-7 w-full text-[11px]"
              />
            </div>
          </div>
          <button
            type="button"
            disabled={!targetId}
            onClick={() => {
              const next = connectSteps(dsl, spec.id, targetId, spec.type === "condition" ? branchId || "true" : undefined, {
                edge_kind: "loop_back",
                max_iterations: maxIterations,
                stagnation_key: stagnationKey || null,
              });
              if (next !== dsl) {
                onCommitDsl(next);
                setTargetId("");
                setStagnationKey("");
              }
            }}
            className={`${smallButton} w-full border border-violet-500/35 bg-background text-violet-700 hover:bg-violet-500/10 disabled:opacity-40 dark:text-violet-300`}
          >
            <Repeat className="size-3.5" /> 添加循环回退边
          </button>
        </div>
      )}
    </Section>
  );
}

// ---------------------------------------------------------------------------
// Output variable preview metadata (Dify signature "输出变量" section)
// ---------------------------------------------------------------------------

function outputVariablesFor(spec: WorkflowNodeSpec, dsl: WorkflowDSL): Array<{ name: string; type: string; desc: string }> {
  if (spec.type === "input") {
    const entries = Object.entries(dsl.inputs ?? {});
    if (entries.length === 0) {
      return [{ name: "inputs.*", type: "未配置", desc: "添加输入字段后，下游节点即可引用" }];
    }
    const typeLabels: Record<string, string> = {
      string: "文本",
      number: "数字",
      boolean: "布尔",
      file: "文件",
      date_range: "日期范围",
      json: "JSON",
    };
    return entries.map(([k, v]) => ({
      name: `inputs.${k}`,
      type: typeLabels[v.type ?? "string"] ?? "文本",
      desc: v.description || "工作流输入参数",
    }));
  }
  if (spec.type === "llm") {
    const base = [{ name: "output", type: "文本", desc: "模型生成的文本或 JSON 字符串" }];
    if (spec.response_format === "json_schema" && spec.output_schema) {
      for (const [fname, fspec] of Object.entries(spec.output_schema)) {
        base.push({
          name: fname,
          type: OUTPUT_FIELD_TYPES.find((t) => t.value === fspec.type)?.label ?? "文本",
          desc: fspec.description || "结构化输出字段",
        });
      }
    }
    base.push({ name: "data", type: "JSON", desc: "完整结构化数据" });
    return base;
  }
  if (spec.type === "file_parse") {
    return [
      { name: "text", type: "文本", desc: "解析后的文档或表格 Markdown 文本" },
      { name: "tables", type: "数组", desc: "解析出的所有表格（含 headers 与 rows）" },
      { name: "sheets", type: "数组", desc: "工作表及模板候选字段结构" },
      { name: "rows", type: "数组", desc: "主表结构化行数据" },
      { name: "row_count", type: "数字", desc: "解析数据总行数" },
    ];
  }
  if (spec.type === "code") {
    return [
      { name: "output", type: "文本", desc: "return 字典中的 output 字段或 JSON 串" },
      { name: "data", type: "JSON", desc: "main() 返回字典的全部字段（可直接按字段名引用）" },
    ];
  }
  if (spec.type === "knowledge") {
    return [
      { name: "output", type: "文本", desc: "命中的知识片段摘要" },
      { name: "count", type: "数字", desc: "命中的相关片段条数" },
      { name: "hits", type: "JSON", desc: "完整检索结果列表" },
    ];
  }
  if (spec.type === "tool") {
    return [
      { name: "result", type: "JSON", desc: "工具返回的原始结果" },
      { name: "output", type: "文本", desc: "工具输出文本" },
    ];
  }
  if (spec.type === "condition") {
    return [
      { name: "matched", type: "布尔", desc: "是否有条件分支命中" },
      { name: "branch", type: "文本", desc: "命中的分支标识（如 true / case_1 / else）" },
    ];
  }
  if (spec.type === "human_review") {
    const base = [
      { name: "approved", type: "布尔", desc: "审批是否通过" },
      { name: "action", type: "文本", desc: "submit / skip / reject" },
      { name: "comment", type: "文本", desc: "审批人填写的意见" },
    ];
    for (const f of spec.review_fields ?? []) {
      const key = String(f.key ?? f.name ?? f.id ?? "");
      if (key) base.push({ name: `values.${key}`, type: String(f.type ?? "文本"), desc: String(f.label ?? key) });
    }
    return base;
  }
  if (spec.type === "output") {
    return [
      { name: "output", type: "文本", desc: "最终输出的文本内容" },
      { name: "file_id", type: "文件 ID", desc: "生成的成果文件标识" },
    ];
  }
  if (spec.type === "merge") {
    return [
      { name: "output", type: "文本", desc: "按来源合并后的文本" },
      { name: "data", type: "JSON", desc: "按上游分支分组的结果字典" },
    ];
  }
  return [{ name: "output", type: "文本", desc: "节点输出结果" }];
}

const OUTPUT_FORMATS = [
  { value: "html", label: "HTML 表单/报告", ext: ".html", Icon: Globe },
  { value: "markdown", label: "Markdown", ext: ".md", Icon: FileText },
  { value: "docx", label: "Word 文档", ext: ".docx", Icon: FileText },
  { value: "xlsx", label: "Excel 表格", ext: ".xlsx", Icon: FileSpreadsheet },
  { value: "pptx", label: "PPT 演示", ext: ".pptx", Icon: FileText },
  { value: "json", label: "JSON 数据", ext: ".json", Icon: FileCode2 },
  { value: "text", label: "纯文本", ext: ".txt", Icon: FileText },
] as const;

const PARSE_MODE_OPTIONS: Array<{ value: NonNullable<WorkflowNodeSpec["parse_mode"]>; label: string }> = [
  { value: "auto", label: "自动识别（文档/表格/演示）" },
  { value: "table", label: "表格数据（Excel / CSV）" },
  { value: "template", label: "模板结构（含合并单元格与字段推断）" },
  { value: "text", label: "纯文本提取" },
];

function HtmlArtifactPreviewModal({
  title,
  html,
}: { title: string; html: string } & ModalComponentProps<void>) {
  return (
    <div className="flex h-[78vh] w-full flex-col gap-3">
      <div className="min-w-0 pr-8">
        <h3 className="truncate text-sm font-semibold text-foreground">{title}</h3>
      </div>
      <iframe
        title={title}
        sandbox="allow-scripts"
        srcDoc={html}
        className="min-h-0 flex-1 rounded-xl border border-border bg-white"
      />
    </div>
  );
}

const EFFORT_OPTIONS: Array<{ value: NonNullable<WorkflowNodeSpec["reasoning_effort"]>; label: string }> = [
  { value: "default", label: "默认" },
  { value: "quick", label: "快速" },
  { value: "think", label: "思考" },
  { value: "deep", label: "深度" },
];

const FAILURE_POLICY_OPTIONS: Array<{ value: "fail" | "skip" | "fallback"; label: string }> = [
  { value: "fail", label: "失败时中止流程" },
  { value: "skip", label: "跳过当前节点继续" },
  { value: "fallback", label: "使用兜底文本继续" },
];

const NODE_ICON_TONES: Record<WorkflowNodeType, string> = {
  input: "bg-sky-500 text-white",
  file_parse: "bg-orange-500 text-white",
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

// ---------------------------------------------------------------------------
// Main Dify-style Node Inspector
// ---------------------------------------------------------------------------

export type WorkflowInspectorSectionTab = "basic" | "advanced" | "execution";

const INSPECTOR_TABS: Array<{ id: WorkflowInspectorSectionTab; label: string }> = [
  { id: "basic", label: "基础设置" },
  { id: "advanced", label: "高级设置" },
  { id: "execution", label: "执行详情" },
];

export function WorkflowNodeInspector({
  session,
  workflowId,
  dsl,
  spec,
  readOnly,
  scopedVariables,
  incomingSources,
  nodeIssues,
  selectedRunNode,
  selectedRunId,
  requestedSectionTab,
  onUpdateNode,
  onCommitDsl,
  onSelectNode,
  onHoverFocus,
  onCloseDetails,
  onDeleteNode,
  onOpenStepPicker,
  onResumeFailed,
  onDownloadFile,
}: {
  session: AuthSession;
  workflowId: string;
  dsl: WorkflowDSL;
  spec: WorkflowNodeSpec;
  readOnly: boolean;
  scopedVariables: WorkflowVariable[];
  incomingSources: WorkflowNodeSpec[];
  nodeIssues: LocalizedNodeIssue[];
  selectedRunNode: WorkflowNodeRunItem | null;
  selectedRunId?: string | null;
  requestedSectionTab?: { tab: WorkflowInspectorSectionTab; seq: number } | null;
  onUpdateNode: (patch: Partial<WorkflowNodeSpec>) => void;
  onCommitDsl: (next: WorkflowDSL) => void;
  onSelectNode: (nodeId: string) => void;
  onHoverFocus?: (focus: WorkflowHoverFocus | null) => void;
  onCloseDetails: () => void;
  onDeleteNode: (nodeId: string) => void;
  onOpenStepPicker: (loc: StepLocation) => void;
  onResumeFailed: (nodeId: string) => void;
  onDownloadFile: (fileId: string) => void;
}) {
  const Icon = nodeTypeIcon(spec.type);
  const modal = useModalHost();
  const [customToolInput, setCustomToolInput] = useState(false);
  const [sectionTab, setSectionTab] = useState<WorkflowInspectorSectionTab>(
    requestedSectionTab?.tab ?? "basic",
  );

  useEffect(() => {
    if (requestedSectionTab?.tab) {
      setSectionTab(requestedSectionTab.tab);
    }
  }, [requestedSectionTab?.tab, requestedSectionTab?.seq]);

  const { data: models = [] } = useQuery({
    queryKey: ["workflow-inspector-models", session.tenantId],
    queryFn: () => fetchModels(session).catch(() => []),
    enabled: spec.type === "llm",
    staleTime: 60_000,
    retry: false,
  });

  const { data: knowledgeSpaces = [] } = useQuery({
    queryKey: ["workflow-inspector-spaces", session.tenantId],
    queryFn: () => knowledgeApi(session).spaces().catch(() => []),
    enabled: spec.type === "knowledge",
    staleTime: 60_000,
    retry: false,
  });

  const { data: workflowTools = [] } = useQuery({
    queryKey: ["workflow-inspector-tools", session.tenantId, workflowId],
    queryFn: () => workflowsApi(session).tools(workflowId).catch(() => []),
    enabled: spec.type === "tool",
    staleTime: 30_000,
    retry: false,
  });

  const simplifiedParallel = useMemo(
    () => (spec.type === "parallel" ? directBranches(dsl, spec.id) : null),
    [dsl, spec.id, spec.type],
  );

  const issueByField = useMemo(() => {
    const map = new Map<string, string>();
    for (const issue of nodeIssues) {
      if (issue.field && issue.severity === "error" && !map.has(issue.field)) {
        map.set(issue.field, issue.message);
      }
    }
    return map;
  }, [nodeIssues]);

  const errorIssues = nodeIssues.filter((i) => i.severity === "error");
  const outputs = useMemo(() => nodeOutputFields(dsl, spec), [dsl, spec]);
  const inputBindings = useMemo(() => nodeInputBindings(dsl, spec), [dsl, spec]);
  const outputConsumers = useMemo(() => nodeOutputConsumers(dsl, spec.id), [dsl, spec.id]);
  const nextStepGroups = useMemo(() => nodeNextSteps(dsl, spec), [dsl, spec]);
  const metricSummary = useMemo(() => formatNodeMetricSummary(selectedRunNode), [selectedRunNode]);
  const hasLoopEdges = useMemo(
    () => dsl.edges.some((e) => e.source === spec.id && e.edge_kind === "loop_back"),
    [dsl.edges, spec.id],
  );
  const selectedSpaceIds = useMemo(() => new Set(spec.knowledge_space_ids ?? []), [spec.knowledge_space_ids]);

  const selectedToolObj = useMemo(
    () =>
      workflowTools.find(
        (t) => t.name === spec.tool_name && (!spec.connector_id || t.connector_id === spec.connector_id),
      ) ?? null,
    [workflowTools, spec.tool_name, spec.connector_id],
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

          {/* ===================== INPUT NODE ===================== */}
          {spec.type === "input" && (
            <div className="space-y-3">
              <InputDefinitions
                session={session}
                fields={dsl.inputs ?? {}}
                onChange={(inputs) => onCommitDsl({ ...dsl, inputs })}
              />
            </div>
          )}

          {/* ===================== LLM NODE ===================== */}
          {spec.type === "llm" && (
            <div className="space-y-4">
              <Section title="模型与推理">
                <SelectMenu
                  ariaLabel="选择模型"
                  value={spec.model_id ?? "__default__"}
                  onChange={(val) => onUpdateNode({ model_id: val === "__default__" ? null : val })}
                  options={[
                    { value: "__default__", label: "跟随系统默认模型" },
                    ...models.map((m) => ({
                      value: m.model_id,
                      label: `${m.label}${m.provider ? ` (${m.provider})` : ""}`,
                    })),
                    ...(spec.model_id && !models.some((m) => m.model_id === spec.model_id)
                      ? [{ value: spec.model_id, label: spec.model_id }]
                      : []),
                  ]}
                  className="h-8 w-full text-xs"
                />
                <div className="grid grid-cols-4 gap-1 pt-1">
                  {EFFORT_OPTIONS.map((opt) => {
                    const active = (spec.reasoning_effort ?? "default") === opt.value;
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        onClick={() => onUpdateNode({ reasoning_effort: opt.value })}
                        className={`rounded-lg border px-2 py-1 text-[11px] transition-colors ${
                          active
                            ? "border-indigo-500/60 bg-indigo-500/10 font-medium text-indigo-700 dark:text-indigo-300"
                            : "border-border/70 bg-background text-muted-foreground hover:bg-muted hover:text-foreground"
                        }`}
                      >
                        {opt.label}
                      </button>
                    );
                  })}
                </div>
              </Section>

              <TemplateField
                label="系统提示词（SYSTEM，可选）"
                rows={2}
                value={spec.system_prompt ?? ""}
                onChange={(system_prompt) => onUpdateNode({ system_prompt })}
                variables={scopedVariables}
                placeholder="设定角色、规则与约束边界（可选）"
              />

              <TemplateField
                label="用户提示词"
                required
                rows={4}
                value={spec.instruction ?? ""}
                onChange={(instruction) => onUpdateNode({ instruction })}
                variables={scopedVariables}
                placeholder="例如：请根据 {{inputs.topic}} 输出结构化分析结论…"
                error={issueByField.get("instruction")}
              />

              <Section title="输出格式">
                <div className="grid grid-cols-2 gap-1.5">
                  {(
                    [
                      ["text", "纯文本 / Markdown"],
                      ["json_schema", "结构化 JSON"],
                    ] as const
                  ).map(([fmt, label]) => {
                    const active = (spec.response_format ?? "text") === fmt;
                    return (
                      <button
                        key={fmt}
                        type="button"
                        onClick={() => onUpdateNode({ response_format: fmt })}
                        className={`rounded-lg border px-2.5 py-1.5 text-[11px] font-medium transition-colors ${
                          active
                            ? "border-indigo-500/60 bg-indigo-500/10 text-indigo-700 dark:text-indigo-300"
                            : "border-border/70 bg-background text-muted-foreground hover:bg-muted hover:text-foreground"
                        }`}
                      >
                        {label}
                      </button>
                    );
                  })}
                </div>
                {spec.response_format === "json_schema" && (
                  <StructuredOutputSchemaEditor
                    schema={spec.output_schema ?? {}}
                    onChange={(output_schema) => onUpdateNode({ output_schema })}
                  />
                )}
              </Section>
            </div>
          )}

          {/* ===================== CODE (DETERMINISTIC PYTHON) NODE ===================== */}
          {spec.type === "code" && (
            <div className="space-y-4">
              <Section title="Python 代码" required error={issueByField.get("code")}>
                <PythonCodeEditor
                  value={spec.code ?? ""}
                  onChange={(code) => onUpdateNode({ code })}
                  disabled={readOnly}
                  hasError={Boolean(issueByField.get("code"))}
                />
              </Section>
            </div>
          )}

          {/* ===================== FILE PARSE NODE ===================== */}
          {spec.type === "file_parse" && (
            <div className="space-y-4">
              <TemplateField
                label="输入文件来源（file_id 或模板变量）"
                required={!(spec.file_ids?.length)}
                rows={2}
                value={spec.file_source ?? ""}
                onChange={(file_source) => onUpdateNode({ file_source })}
                variables={scopedVariables}
                placeholder="例如：{{inputs.template_file}}"
                error={issueByField.get("file_source")}
              />

              <Section title="解析模式">
                <SelectMenu
                  ariaLabel="文件解析模式"
                  value={spec.parse_mode ?? "auto"}
                  onChange={(v) =>
                    onUpdateNode({ parse_mode: v as NonNullable<WorkflowNodeSpec["parse_mode"]> })
                  }
                  options={PARSE_MODE_OPTIONS}
                  className="h-8 w-full text-xs"
                />
              </Section>

              <Section
                title="固定绑定资料库文件（可选）"
                actions={
                  <button
                    type="button"
                    className={smallButton}
                    onClick={async () => {
                      const picked = await modal.open(LibraryPickerModal, { session });
                      if (!picked?.length) return;
                      const merged = Array.from(new Set([...(spec.file_ids ?? []), ...picked.map((f) => f.file_id)]));
                      onUpdateNode({ file_ids: merged });
                    }}
                  >
                    <Plus className="size-3.5" /> 选择文件
                  </button>
                }
              >
                {(spec.file_ids ?? []).length === 0 ? (
                  <div className="rounded-xl border border-dashed border-border/80 px-2.5 py-2 text-[11px] text-muted-foreground">
                    未绑定固定文件，将解析上方变量传入的文件
                  </div>
                ) : (
                  <div className="space-y-1">
                    {(spec.file_ids ?? []).map((fid) => (
                      <div
                        key={fid}
                        className="flex items-center justify-between gap-2 rounded-lg border border-border/70 bg-background px-2.5 py-1.5 text-[11px]"
                      >
                        <span className="flex min-w-0 items-center gap-1.5 font-mono">
                          <File className="size-3 shrink-0 text-orange-500" />
                          <span className="truncate">{fid}</span>
                        </span>
                        <button
                          type="button"
                          aria-label={`移除文件 ${fid}`}
                          onClick={() =>
                            onUpdateNode({ file_ids: (spec.file_ids ?? []).filter((id) => id !== fid) })
                          }
                          className="rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-destructive"
                        >
                          <X className="size-3" />
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </Section>
            </div>
          )}

          {/* ===================== KNOWLEDGE NODE ===================== */}
          {spec.type === "knowledge" && (
            <div className="space-y-4">
              <TemplateField
                label="查询内容"
                required
                rows={3}
                value={spec.query ?? ""}
                onChange={(query) => onUpdateNode({ query })}
                variables={scopedVariables}
                placeholder="例如：{{inputs.question}}"
                error={issueByField.get("query")}
              />

              <Section
                title="检索范围（知识库）"
                hint={
                  selectedSpaceIds.size === 0
                    ? "未指定时默认检索当前工作区全部可用知识库"
                    : `已选 ${selectedSpaceIds.size} 个知识库`
                }
              >
                {knowledgeSpaces.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-border/80 px-2.5 py-2 text-[11px] text-muted-foreground">
                    将自动检索当前工作区资料库中的已索引文档
                  </div>
                ) : (
                  <div className="space-y-1">
                    {knowledgeSpaces.map((sp) => {
                      const checked = selectedSpaceIds.has(sp.space_id);
                      return (
                        <button
                          key={sp.space_id}
                          type="button"
                          onClick={() => {
                            const next = checked
                              ? (spec.knowledge_space_ids ?? []).filter((id) => id !== sp.space_id)
                              : [...(spec.knowledge_space_ids ?? []), sp.space_id];
                            onUpdateNode({ knowledge_space_ids: next });
                          }}
                          className={`flex w-full items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left text-xs transition-colors ${
                            checked
                              ? "border-emerald-500/50 bg-emerald-500/10 text-foreground"
                              : "border-border/70 bg-background text-muted-foreground hover:bg-muted hover:text-foreground"
                          }`}
                        >
                          <Database className="size-3.5 shrink-0 text-emerald-600 dark:text-emerald-400" />
                          <span className="min-w-0 flex-1 truncate">{sp.name}</span>
                          {checked && <Check className="size-3.5 shrink-0 text-emerald-600 dark:text-emerald-400" />}
                        </button>
                      );
                    })}
                  </div>
                )}
              </Section>
            </div>
          )}

          {/* ===================== TOOL NODE ===================== */}
          {spec.type === "tool" && (
            <div className="space-y-4">
              <Section
                title="调用工具"
                required
                error={issueByField.get("tool_name")}
                actions={
                  workflowTools.length > 0 ? (
                    <button
                      type="button"
                      onClick={() => setCustomToolInput((v) => !v)}
                      className="text-[11px] text-muted-foreground hover:text-foreground"
                    >
                      {customToolInput ? "从列表选择" : "手动填写"}
                    </button>
                  ) : undefined
                }
              >
                {workflowTools.length > 0 && !customToolInput ? (
                  <div className="space-y-2">
                    <SelectMenu
                      ariaLabel="选择工具"
                      value={spec.tool_name ?? ""}
                      placeholder="请选择要调用的工具…"
                      onChange={(toolName) => {
                        const matched = workflowTools.find((t) => t.name === toolName);
                        onUpdateNode({
                          tool_name: toolName || null,
                          connector_id: matched?.connector_id ?? null,
                          has_side_effect: matched?.mutating ?? false,
                        });
                      }}
                      options={workflowTools.map((t) => ({
                        value: t.name,
                        label: `${t.scope === "personal" ? "[个人] " : t.scope === "organization" ? "[组织] " : ""}${t.connector_name} · ${t.name}${t.mutating ? "（写操作）" : ""}`,
                      }))}
                      className="h-8 w-full text-xs"
                    />
                    {selectedToolObj && (
                      <div className="rounded-lg border border-border/70 bg-muted/30 px-2.5 py-2 text-[11px] text-muted-foreground">
                        <div className="flex items-center gap-1.5 font-medium text-foreground">
                          <Wrench className="size-3" />
                          <span>{selectedToolObj.name}</span>
                          {selectedToolObj.mutating && (
                            <span className="rounded bg-amber-500/15 px-1 py-0.5 text-[10px] text-amber-700 dark:text-amber-300">
                              外部写操作
                            </span>
                          )}
                        </div>
                        {selectedToolObj.description && (
                          <p className="mt-1 leading-relaxed">{selectedToolObj.description}</p>
                        )}
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="space-y-1.5">
                    <input
                      type="text"
                      aria-label="调用工具"
                      placeholder="输入已授权的工具名称…"
                      value={spec.tool_name ?? ""}
                      onChange={(e) => onUpdateNode({ tool_name: e.target.value || null })}
                      className={`${fieldClass} ${issueByField.get("tool_name") ? "border-destructive/75" : ""}`}
                    />
                    {workflowTools.length === 0 && (
                      <p className="text-[11px] text-muted-foreground">
                        当前空间暂无已启用的连接器工具，可在「设置 → 扩展能力 → 连接的服务」中安装后自动展示。
                      </p>
                    )}
                  </div>
                )}
              </Section>

              <MappingFields
                title="工具参数"
                values={spec.tool_args ?? {}}
                variables={scopedVariables}
                onChange={(tool_args) => onUpdateNode({ tool_args })}
              />

              <label className="flex cursor-pointer items-center justify-between gap-2 rounded-xl border border-border/70 px-2.5 py-2 text-[11px]">
                <span className="flex items-center gap-1.5 text-foreground/85">
                  <ShieldAlert className="size-3.5 text-amber-500" />
                  包含外部写操作（禁用自动重试）
                </span>
                <input
                  type="checkbox"
                  checked={Boolean(spec.has_side_effect)}
                  onChange={(e) => onUpdateNode({ has_side_effect: e.target.checked })}
                  className="accent-indigo-600"
                />
              </label>
            </div>
          )}

          {/* ===================== CONDITION (IF / ELIF / ELSE) NODE ===================== */}
          {spec.type === "condition" && (
            <ConditionVisualEditor
              spec={spec}
              dsl={dsl}
              variables={scopedVariables}
              error={issueByField.get("expression")}
              onUpdateNode={onUpdateNode}
              onAddBranch={(branch) => onOpenStepPicker({ source: spec.id, branch })}
            />
          )}

          {/* ===================== HUMAN REVIEW NODE ===================== */}
          {spec.type === "human_review" && (
            <div className="space-y-4">
              <TemplateField
                label="审批提示说明"
                rows={3}
                value={spec.review_prompt ?? ""}
                onChange={(review_prompt) => onUpdateNode({ review_prompt })}
                variables={scopedVariables}
                placeholder="例如：请确认以下方案细节：\n{{nodes.gen.output}}"
              />
              <label className="flex cursor-pointer items-center justify-between gap-2 rounded-xl border border-border/70 px-2.5 py-2 text-[11px]">
                <span className="text-foreground/85">允许用户跳过此节点继续后续流程</span>
                <input
                  type="checkbox"
                  checked={Boolean(spec.allow_skip)}
                  onChange={(e) => onUpdateNode({ allow_skip: e.target.checked })}
                  className="accent-indigo-600"
                />
              </label>
              <label className="flex cursor-pointer items-center justify-between gap-2 rounded-xl border border-border/70 px-2.5 py-2 text-[11px]">
                <span className="text-foreground/85">允许授权 Agent 代为审核</span>
                <input
                  type="checkbox"
                  checked={Boolean(spec.allow_agent_review)}
                  onChange={(e) => onUpdateNode({ allow_agent_review: e.target.checked })}
                  className="accent-indigo-600"
                />
              </label>
              <InputDefinitions
                review
                session={session}
                fields={reviewInputs(spec.review_fields)}
                onChange={(fields) =>
                  onUpdateNode({ review_fields: reviewFields(fields, spec.review_fields) })
                }
              />
            </div>
          )}

          {/* ===================== OUTPUT NODE ===================== */}
          {spec.type === "output" && (
            <div className="space-y-4">
              <Section title="输出形态">
                <div className="grid grid-cols-2 gap-1.5">
                  {OUTPUT_FORMATS.map(({ value, label, ext, Icon: FormatIcon }) => {
                    const active = (spec.artifact_type ?? "markdown") === value;
                    return (
                      <button
                        key={value}
                        type="button"
                        onClick={() => onUpdateNode({ artifact_type: value })}
                        className={`flex items-center gap-2 rounded-xl border px-2.5 py-2 text-left transition-colors ${
                          active
                            ? "border-indigo-500/60 bg-indigo-500/[0.07] text-foreground"
                            : "border-border/70 bg-background text-muted-foreground hover:bg-muted hover:text-foreground"
                        }`}
                      >
                        <FormatIcon className="size-3.5 shrink-0 text-muted-foreground" />
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-[11px] font-medium text-foreground">{label}</span>
                          <span className="block text-[10px] text-muted-foreground">{ext}</span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              </Section>

              <TemplateField
                label="任务说明"
                rows={4}
                value={spec.instruction ?? ""}
                onChange={(instruction) => onUpdateNode({ instruction })}
                variables={scopedVariables}
                placeholder="例如：结合 {{nodes.a.output}} 与 {{nodes.b.output}} 生成最终交付报告…"
              />

              <Section title="输出文件名">
                <input
                  type="text"
                  className={fieldClass}
                  placeholder={`例如：周报汇总.${(spec.artifact_type ?? "markdown") === "markdown" ? "md" : spec.artifact_type === "text" ? "txt" : spec.artifact_type}`}
                  value={spec.artifact_filename ?? ""}
                  onChange={(e) => onUpdateNode({ artifact_filename: e.target.value || null })}
                />
              </Section>
            </div>
          )}

          {/* ===================== MERGE / PARALLEL NODE ===================== */}
          {spec.type === "merge" && (
            <div className="rounded-xl border border-border/70 bg-muted/30 p-2.5 text-[11px] leading-relaxed text-muted-foreground">
              等待上游 {incomingSources.length} 条分支全部完成后，自动按来源分组整理输出，供下游节点统一引用。
              {incomingSources.length > 0 && (
                <div className="mt-1.5 font-medium text-foreground">
                  上游分支：{incomingSources.map((s) => s.title || s.id).join("、")}
                </div>
              )}
            </div>
          )}

          {simplifiedParallel && (
            <div className="space-y-1.5 rounded-xl border border-border/70 bg-muted/30 p-2.5">
              <div className="text-[11px] text-muted-foreground">
                当前旧版并行节点未被下游引用，可简化为直接并行分支。
              </div>
              <button
                type="button"
                onClick={() => {
                  onCommitDsl(simplifiedParallel);
                  onCloseDetails();
                }}
                className={`${smallButton} border border-border bg-background text-foreground`}
              >
                转为直接并行分支
              </button>
            </div>
          )}

          {/* ===================== OUTPUT VARIABLES & DOWNSTREAM CONSUMERS ===================== */}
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

          {/* ===================== DIFY SIGNATURE: NEXT NODES ===================== */}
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

      {/* ===================== TAB 2: ADVANCED SETTINGS ===================== */}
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

      {/* ===================== TAB 3: REAL EXECUTION DETAILS ===================== */}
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

function formatNodeLogTime(iso: string): string {
  if (!iso) return "--:--:--";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "--:--:--";
  const pad = (n: number, len = 2) => String(n).padStart(len, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`;
}

const LOG_LEVEL_DOT: Record<"info" | "success" | "warn" | "error", string> = {
  info: "bg-muted-foreground/60",
  success: "bg-emerald-500",
  warn: "bg-amber-500",
  error: "bg-rose-500",
};

function NodeExecutionDetailsSection({
  session,
  selectedRunNode,
  selectedRunId,
  metricSummary,
  onDownloadFile,
}: {
  session: AuthSession;
  selectedRunNode: WorkflowNodeRunItem;
  selectedRunId?: string | null;
  metricSummary: string | null;
  onDownloadFile: (fileId: string) => void;
}) {
  const modal = useModalHost();
  const [copiedLogs, setCopiedLogs] = useState(false);
  const [previewBusy, setPreviewBusy] = useState(false);
  const logs = selectedRunNode.logs ?? [];
  const artifactType = String(selectedRunNode.output_data?.artifact_type ?? "");
  const artifactFilename = String(selectedRunNode.output_data?.filename ?? "");
  const isHtmlArtifact =
    artifactType === "html" ||
    artifactFilename.toLowerCase().endsWith(".html") ||
    selectedRunNode.output_text.trim().slice(0, 200).toLowerCase().includes("<!doctype html");

  const handlePreviewHtml = async () => {
    setPreviewBusy(true);
    try {
      let htmlDoc = selectedRunNode.output_text || "";
      if (selectedRunNode.artifact_ids.length > 0) {
        const res = await fetch(`/api/v1/files/${selectedRunNode.artifact_ids[0]}/content`, {
          headers: { Authorization: `Bearer ${session.token}`, "X-Tenant-Id": session.tenantId },
        });
        if (res.ok) {
          htmlDoc = await res.text();
        }
      }
      if (!htmlDoc.trim()) return;
      void modal.open(
        HtmlArtifactPreviewModal,
        { title: artifactFilename || "HTML 可视化表单预览", html: htmlDoc },
        { wide: true },
      );
    } finally {
      setPreviewBusy(false);
    }
  };

  const handleCopyLogs = async () => {
    if (!logs.length || typeof navigator === "undefined" || !navigator.clipboard) return;
    const text = logs
      .map(
        (entry) =>
          `[${formatNodeLogTime(entry.ts)}] [${entry.level.toUpperCase()}] ${entry.message}${
            entry.detail ? `\n  ${entry.detail}` : ""
          }`,
      )
      .join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setCopiedLogs(true);
      window.setTimeout(() => setCopiedLogs(false), 1500);
    } catch {
      // Ignore clipboard permission failures.
    }
  };

  const statusMeta = workflowStatusMeta(selectedRunNode.status);

  const m = selectedRunNode.metrics;
  const hasDetailedMetrics = Boolean(
    m &&
      ((typeof m.wait_duration_ms === "number" && m.wait_duration_ms > 0) ||
        typeof m.result_count === "number" ||
        Boolean(m.model) ||
        Boolean(m.usage)),
  );

  return (
    <div data-testid="workflow-node-execution-details" className="space-y-3 text-[11px]">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border/65 bg-muted/25 px-3 py-2">
        <div className="flex items-center gap-2">
          <span className={`font-medium ${statusMeta.tone}`}>
            {statusMeta.label}
            {selectedRunNode.attempt > 1 ? ` · 第 ${selectedRunNode.attempt} 轮` : ""}
          </span>
          <span className="font-mono text-[10px] text-muted-foreground">
            {selectedRunId ? `Run #${selectedRunId.slice(-6)}` : `Attempt #${selectedRunNode.attempt}`}
          </span>
        </div>
        {metricSummary && <span className="tabular-nums text-[10.5px] text-foreground/90">{metricSummary}</span>}
      </div>

      {/* Extra telemetry grid only when detailed metrics beyond header duration exist */}
      {hasDetailedMetrics && m && (
        <div className="grid grid-cols-2 gap-1.5 rounded-lg bg-muted/40 p-2 text-[10.5px]">
          {typeof m.wait_duration_ms === "number" && m.wait_duration_ms > 0 && (
            <div>
              <div className="text-[10px] text-muted-foreground">人工等待</div>
              <div className="font-medium tabular-nums text-foreground">
                {formatDurationMs(m.wait_duration_ms)}
              </div>
            </div>
          )}
          {typeof m.result_count === "number" && (
            <div>
              <div className="text-[10px] text-muted-foreground">检索命中</div>
              <div className="font-medium tabular-nums text-foreground">
                {m.result_count} 条
              </div>
            </div>
          )}
          {m.model && (
            <div className="col-span-2">
              <div className="text-[10px] text-muted-foreground">实际模型</div>
              <div className="truncate font-mono text-foreground">{m.model}</div>
            </div>
          )}
          {m.usage && (
            <>
              {typeof m.usage.input_tokens === "number" && (
                <div>
                  <div className="text-[10px] text-muted-foreground">输入 Tokens</div>
                  <div className="font-medium tabular-nums text-foreground">
                    {formatTokenCount(m.usage.input_tokens)}
                  </div>
                </div>
              )}
              {typeof m.usage.output_tokens === "number" && (
                <div>
                  <div className="text-[10px] text-muted-foreground">输出 Tokens</div>
                  <div className="font-medium tabular-nums text-foreground">
                    {formatTokenCount(m.usage.output_tokens)}
                  </div>
                </div>
              )}
              {typeof m.usage.cached_tokens === "number" && m.usage.cached_tokens > 0 && (
                <div>
                  <div className="text-[10px] text-muted-foreground">缓存 Tokens</div>
                  <div className="font-medium tabular-nums text-foreground">
                    {formatTokenCount(m.usage.cached_tokens)}
                  </div>
                </div>
              )}
              {typeof m.usage.total_tokens === "number" && (
                <div>
                  <div className="text-[10px] text-muted-foreground">总 Tokens</div>
                  <div className="font-medium tabular-nums text-foreground">
                    {formatTokenCount(m.usage.total_tokens)}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      )}

          {/* Node Execution Logs */}
          <div className="space-y-1.5" data-testid="workflow-node-logs">
            <div className="flex items-center justify-between">
              <div className="inline-flex items-center gap-1 text-[10.5px] font-medium text-muted-foreground">
                <Terminal className="size-3" />
                <span>运行日志</span>
                {logs.length > 0 && (
                  <span className="rounded bg-muted px-1 text-[9.5px] tabular-nums text-muted-foreground">
                    {logs.length}
                  </span>
                )}
              </div>
              {logs.length > 0 && (
                <button
                  type="button"
                  onClick={() => void handleCopyLogs()}
                  aria-label="复制运行日志"
                  className="inline-flex cursor-pointer items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                >
                  {copiedLogs ? <Check className="size-3 text-emerald-500" /> : <Copy className="size-3" />}
                  <span>{copiedLogs ? "已复制" : "复制"}</span>
                </button>
              )}
            </div>
            {logs.length === 0 ? (
              <div className="rounded-lg border border-dashed border-border/60 px-2.5 py-2 text-[10.5px] text-muted-foreground">
                暂无运行日志
              </div>
            ) : (
              <div className="max-h-52 space-y-1.5 overflow-y-auto rounded-lg border border-border/60 bg-muted/25 p-2 font-mono text-[10.5px] leading-relaxed">
                {logs.map((entry, idx) => (
                  <div key={`${entry.ts}-${idx}`} className="flex items-start gap-1.5">
                    <span
                      className={`mt-1.5 size-1.5 shrink-0 rounded-full ${LOG_LEVEL_DOT[entry.level] ?? LOG_LEVEL_DOT.info}`}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-baseline gap-x-1.5">
                        <span className="shrink-0 text-[9.5px] tabular-nums text-muted-foreground/80">
                          {formatNodeLogTime(entry.ts)}
                        </span>
                        <span
                          className={
                            entry.level === "error"
                              ? "text-destructive"
                              : entry.level === "warn"
                                ? "text-amber-600 dark:text-amber-400"
                                : entry.level === "success"
                                  ? "text-emerald-600 dark:text-emerald-400"
                                  : "text-foreground/90"
                          }
                        >
                          {entry.message}
                        </span>
                      </div>
                      {entry.detail && (
                        <div className="mt-0.5 whitespace-pre-wrap break-all text-[10px] text-muted-foreground">
                          {entry.detail}
                        </div>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {(selectedRunNode.artifact_ids.length > 0 || isHtmlArtifact) && (
            <div className="flex flex-wrap items-center gap-3">
              {selectedRunNode.artifact_ids.length > 0 && (
                <button
                  type="button"
                  onClick={() => onDownloadFile(selectedRunNode.artifact_ids[0])}
                  className="inline-flex cursor-pointer items-center gap-1 text-indigo-600 hover:underline dark:text-indigo-400"
                >
                  <Download className="size-3" /> 下载成果文件
                </button>
              )}
              {isHtmlArtifact && (
                <button
                  type="button"
                  disabled={previewBusy}
                  onClick={() => void handlePreviewHtml()}
                  data-testid="workflow-preview-html-btn"
                  className="inline-flex cursor-pointer items-center gap-1 text-teal-600 hover:underline disabled:opacity-50 dark:text-teal-400"
                >
                  <Eye className="size-3" /> {previewBusy ? "加载预览…" : "预览 HTML"}
                </button>
              )}
            </div>
          )}

          {selectedRunNode.error_message && (
            <p className="rounded-lg bg-destructive/10 p-2 text-[11px] text-destructive">
              {selectedRunNode.error_message}
            </p>
          )}

          {selectedRunNode.output_text && (
            <div className="space-y-1">
              <div className="text-[10px] text-muted-foreground">输出摘要</div>
              <p className="max-h-48 overflow-y-auto whitespace-pre-wrap rounded-lg bg-muted/35 p-2.5 font-mono text-[10.5px] text-foreground/90">
                {selectedRunNode.output_text.slice(0, 800)}
              </p>
            </div>
          )}
    </div>
  );
}
