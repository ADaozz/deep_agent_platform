"use client";

import { workflowQueries, useWorkflowCatalog } from "./workflowQueries";
import { useQuery } from "@tanstack/react-query";
import {
  Ban,
  Check,
  ChevronDown,
  ChevronRight,
  Database,
  File,
  FileCode2,
  FileSpreadsheet,
  FileText,
  Globe,
  HelpCircle,
  Paperclip,
  Plus,
  RefreshCw,
  ShieldAlert,
  SlidersHorizontal,
  Trash2,
  Wrench,
  X,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useModalHost } from "@/components/modal/ModalHost";
import { LibraryPickerModal } from "@/components/modal/Modals";
import { SelectMenu } from "@/components/ui/select-menu";
import {
  type AuthSession,
  type WorkflowDSL,
  type WorkflowNodeSpec,
  type WorkflowOutputFieldSpec,
  type WorkflowResponseFieldSpec,
} from "@/lib/api";
import { fieldClass, MappingFields, Section, smallButton, TemplateField, transparentFieldClass, useWorkflowReadOnly } from "./WorkflowFields";
import { WorkflowFieldBatchModal, type BatchOutputResult } from "./WorkflowFieldBatchModal";
import { WorkflowHttpRequestSettings } from "./WorkflowHttpRequestSettings";
import { EmitCommandsEditor, HumanReviewSettingsSection } from "./WorkflowHumanReviewSettings";
import { InputDefinitions } from "./WorkflowInputs";
import { PythonCodeEditor } from "./PythonCodeEditor";
import { SubworkflowSettingsSection } from "./WorkflowSubworkflowSettings";
import type { WorkflowVariable } from "./workflowGraph";
import type { LocalizedNodeIssue } from "./workflowValidation";
import { ConditionVisualEditor } from "./WorkflowConditionEditor";
import { VariablePickerTrigger } from "./WorkflowVariablePicker";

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

const EFFORT_OPTIONS: Array<{ value: NonNullable<WorkflowNodeSpec["reasoning_effort"]>; label: string }> = [
  { value: "default", label: "默认" },
  { value: "quick", label: "快速" },
  { value: "think", label: "思考" },
  { value: "deep", label: "深度" },
];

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
  const readOnly = useWorkflowReadOnly();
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
          {!readOnly && (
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
          )}
        </div>
      ))}
      {!readOnly && (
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
      )}
    </div>
  );
}

function OutputNodeBusinessSettings({
  dsl,
  spec,
  scopedVariables,
  onUpdateNode,
}: {
  dsl: WorkflowDSL;
  spec: WorkflowNodeSpec;
  scopedVariables: WorkflowVariable[];
  onUpdateNode: (patch: Partial<WorkflowNodeSpec>) => void;
}) {
  const readOnly = useWorkflowReadOnly();
  const modal = useModalHost();
  const [showArtifactSection, setShowArtifactSection] = useState(
    Boolean(spec.artifact_type && spec.artifact_type !== "text"),
  );

  const contract = spec.output_contract ?? { format: "json", xml_root: "response", carry_files: false, file_transfer_mode: "file_id" };
  const fields = spec.output_fields ?? {};
  const entries = Object.entries(fields);
  const fmtUpper = (contract.format ?? "json").toUpperCase();
  const hasApprovalNodes = dsl.nodes.some((n) => n.type === "human_review");

  const applyApprovalPreset = () => {
    const preset: Record<string, WorkflowResponseFieldSpec> = {
      ...(dsl.inputs?.order_id
        ? {
            order_id: {
              type: "string",
              description: "业务单号",
              required: true,
              value_template: "{{inputs.order_id}}",
            },
          }
        : {}),
      final_decision: {
        type: "string",
        description: "最终审批结论（APPROVED / REJECTED）",
        required: true,
        value_template: "{{approval.final_decision}}",
      },
      approved: {
        type: "boolean",
        description: "是否全部审批通过",
        required: true,
        value_template: "{{approval.approved}}",
      },
      approval_level: {
        type: "string",
        description: "完成的审批层级",
        required: true,
        value_template: "{{approval.approval_level}}",
      },
      rejected_reason: {
        type: "string",
        description: "驳回原因（如有）",
        required: false,
        value_template: "{{approval.rejected_reason}}",
      },
      audit_trail: {
        type: "array",
        description: "完整多级审批轨迹记录",
        required: true,
        value_template: "{{approval.audit_trail}}",
      },
      summary: {
        type: "string",
        description: "审批结论摘要",
        required: true,
        value_template: "{{approval.summary}}",
      },
    };
    onUpdateNode({
      output_fields: { ...fields, ...preset },
      output_contract: spec.output_contract ?? contract,
    });
  };

  const openBatch = async () => {
    const res = (await modal.open(
      WorkflowFieldBatchModal,
      {
        mode: "output" as const,
        initialOutputFields: fields,
        initialOutputContract: contract,
        initialOutputFileSources: spec.output_file_sources ?? [],
        variables: scopedVariables,
      },
      { wide: true },
    )) as BatchOutputResult | null;
    if (!res) return;
    onUpdateNode({
      output_fields: res.outputFields,
      output_contract: res.outputContract,
      output_file_sources: res.outputFileSources,
    });
  };

  return (
    <div className="space-y-4">
      <div className="space-y-2.5" data-testid="output-business-contract-section">
        <Section
          title="响应体协议与输出字段"
          actions={
            readOnly ? undefined : (
              <div className="flex items-center gap-1">
                {hasApprovalNodes && (
                  <button
                    type="button"
                    data-testid="output-apply-approval-preset-btn"
                    onClick={applyApprovalPreset}
                    title="自动填入审批结论、审批层级与完整审批记录字段（免写代码）"
                    className={`${smallButton} border border-border/80 bg-muted/40 text-foreground`}
                  >
                    套用审批出参
                  </button>
                )}
                <button
                  type="button"
                  data-testid="output-batch-config-btn"
                  onClick={() => void openBatch()}
                  className={`${smallButton} border border-border bg-background text-foreground`}
                >
                  <SlidersHorizontal className="size-3" />
                  批量配置
                </button>
              </div>
            )
          }
        >
          <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-border/70 bg-muted/25 px-2.5 py-1.5 text-[11px]">
            <span className="rounded border border-border/80 bg-background px-1.5 py-0.5 font-mono text-[10px] font-medium text-foreground">
              {fmtUpper}
              {fmtUpper === "XML" ? ` <${contract.xml_root || "response"}>` : ""}
            </span>
            <span className="inline-flex items-center gap-1 text-muted-foreground">
              <Paperclip className="size-3" />
              {contract.carry_files ? `携带文件 (${contract.file_transfer_mode ?? "file_id"})` : "不携带文件"}
            </span>
            <span className="ml-auto font-mono text-[10px] tabular-nums text-muted-foreground">
              {entries.length} 个字段
            </span>
          </div>

          {entries.length === 0 ? (
            readOnly ? (
              <div className="rounded-lg border border-dashed border-border/75 px-2.5 py-2.5 text-center text-[11px] text-muted-foreground">
                未配置结构化输出字段
              </div>
            ) : (
              <button
                type="button"
                onClick={() => void openBatch()}
                className="w-full cursor-pointer rounded-lg border border-dashed border-border/80 px-2.5 py-2.5 text-center text-[11px] text-muted-foreground transition-colors hover:bg-muted/40 hover:text-foreground"
              >
                点击批量配置业务输出字段并映射上游变量，支持 JSON / XML 响应体
              </button>
            )
          ) : (
            <div className="space-y-1">
              {entries.map(([name, fspec]) => (
                <div
                  key={name}
                  className="flex items-center justify-between gap-2 rounded-lg border border-border/70 bg-background px-2.5 py-1.5"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate font-mono text-[11px] font-medium text-foreground">{name}</span>
                      {fspec.required !== false && <span className="text-[10px] text-destructive">*</span>}
                      <span className="shrink-0 rounded bg-muted px-1 py-0.25 text-[10px] text-muted-foreground">
                        {fspec.type ?? "string"}
                      </span>
                    </div>
                    <div className="mt-0.5 truncate font-mono text-[10px] text-muted-foreground">
                      {fspec.value_template || fspec.description || "自动匹配同名上游字段"}
                    </div>
                  </div>
                  {!readOnly && (
                    <button
                      type="button"
                      aria-label={`删除输出字段 ${name}`}
                      onClick={() => {
                        const next = { ...fields };
                        delete next[name];
                        onUpdateNode({ output_fields: next });
                      }}
                      className="rounded p-1 text-muted-foreground hover:bg-muted hover:text-destructive"
                    >
                      <X className="size-3" />
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </Section>
      </div>

      {entries.length === 0 && (
        <TemplateField
          label="任务说明"
          rows={3}
          value={spec.instruction ?? ""}
          onChange={(instruction) => onUpdateNode({ instruction })}
          variables={scopedVariables}
          placeholder="可选：结合 {{nodes.a.output}} 生成汇总文本；配置了结构化输出字段时留空即自动序列化"
        />
      )}

      {/* External API Terminal Status Text & Return-Intent Commands */}
      <div className="space-y-3 rounded-xl border border-border/70 p-2.5">
        <div className="space-y-1">
          <div className="text-[11px] font-medium text-foreground">对外终态文案 (status_text，可选)</div>
          <input
            type="text"
            aria-label="输出对外终态文案"
            disabled={readOnly}
            readOnly={readOnly}
            placeholder={readOnly ? "未配置" : "例如：审批已通过 / 采购单已驳回"}
            value={spec.status_text ?? ""}
            onChange={(e) => {
              if (!readOnly) onUpdateNode({ status_text: e.target.value });
            }}
            className={`${transparentFieldClass} h-8 text-xs`}
          />
        </div>
        <EmitCommandsEditor
          commands={spec.emit_commands ?? []}
          onChange={(emit_commands) => onUpdateNode({ emit_commands })}
        />
      </div>

      {/* Collapsible Optional Artifact Export & Text Body Template */}
      <div className="rounded-xl border border-border/70 bg-muted/15">
        <button
          type="button"
          onClick={() => setShowArtifactSection((v) => !v)}
          className="flex w-full cursor-pointer items-center justify-between gap-2 px-2.5 py-2 text-left text-[11px] font-medium text-foreground/85 hover:text-foreground"
        >
          <span className="inline-flex items-center gap-1.5">
            {showArtifactSection ? <ChevronDown className="size-3.5 text-muted-foreground" /> : <ChevronRight className="size-3.5 text-muted-foreground" />}
            {entries.length > 0 ? "正文模板与成果文件（可选）" : "文档成果文件导出（可选）"}
          </span>
          <span className="font-mono text-[10px] text-muted-foreground">
            {spec.artifact_type ? spec.artifact_type.toUpperCase() : "未启用"}
          </span>
        </button>

        {showArtifactSection && (
          <div className="space-y-3 border-t border-border/60 p-2.5">
            {entries.length > 0 && (
              <TemplateField
                label="任务说明"
                rows={3}
                value={spec.instruction ?? ""}
                onChange={(instruction) => onUpdateNode({ instruction })}
                variables={scopedVariables}
                placeholder="留空即按上方结构化字段自动序列化为 JSON / XML"
              />
            )}
            <Section title="输出形态">
              <div className="grid grid-cols-2 gap-1.5">
                {OUTPUT_FORMATS.map(({ value, label, ext, Icon: FormatIcon }) => {
                  const active = (spec.artifact_type ?? "") === value;
                  return (
                    <button
                      key={value}
                      type="button"
                      disabled={readOnly}
                      onClick={() => {
                        if (!readOnly) onUpdateNode({ artifact_type: active ? null : value });
                      }}
                      className={`flex items-center gap-2 rounded-xl border px-2.5 py-1.5 text-left transition-colors disabled:cursor-default disabled:opacity-70 ${
                        active
                          ? "border-foreground/50 bg-foreground/[0.06] text-foreground"
                          : "border-border/70 bg-background text-muted-foreground enabled:cursor-pointer enabled:hover:bg-muted enabled:hover:text-foreground"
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

            <Section title="输出文件名">
              <input
                type="text"
                disabled={readOnly}
                readOnly={readOnly}
                className={fieldClass}
                placeholder={readOnly ? "未配置" : "例如：审批回执.docx"}
                value={spec.artifact_filename ?? ""}
                onChange={(e) => {
                  if (!readOnly) onUpdateNode({ artifact_filename: e.target.value || null });
                }}
              />
            </Section>
          </div>
        )}
      </div>
    </div>
  );
}

const CODE_OUTPUT_TYPES: Array<{ value: NonNullable<WorkflowOutputFieldSpec["type"]>; label: string }> = [
  { value: "string", label: "String" },
  { value: "number", label: "Number" },
  { value: "boolean", label: "Boolean" },
  { value: "array", label: "Array" },
  { value: "object", label: "Object" },
];

const CODE_EXCEPTION_OPTIONS: Array<{ value: "fail" | "fallback" | "skip"; label: string }> = [
  { value: "fail", label: "无" },
  { value: "fallback", label: "默认值" },
  { value: "skip", label: "异常跳过" },
];

function DraftKeyInput({
  value,
  disabled,
  ariaLabel,
  placeholder,
  pattern,
  existingKeys,
  onCommit,
  className,
}: {
  value: string;
  disabled?: boolean;
  ariaLabel: string;
  placeholder: string;
  pattern: RegExp;
  existingKeys: Set<string>;
  onCommit: (nextKey: string) => void;
  className: string;
}) {
  const [draft, setDraft] = useState(value);
  useEffect(() => {
    setDraft(value);
  }, [value]);

  const tryCommit = (raw: string, restoreIfInvalid: boolean) => {
    const clean = raw.replace(pattern, "");
    if (clean && (clean === value || !existingKeys.has(clean))) {
      if (clean !== value) onCommit(clean);
      setDraft(clean);
      return;
    }
    if (restoreIfInvalid) setDraft(value);
  };

  return (
    <input
      type="text"
      disabled={disabled}
      aria-label={ariaLabel}
      value={draft}
      placeholder={placeholder}
      onChange={(e) => {
        const nextRaw = e.target.value.replace(pattern, "");
        setDraft(nextRaw);
        if (nextRaw && nextRaw !== value && !existingKeys.has(nextRaw)) {
          onCommit(nextRaw);
        }
      }}
      onBlur={() => tryCommit(draft, true)}
      onKeyDown={(e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          tryCommit(draft, true);
          e.currentTarget.blur();
        }
      }}
      className={className}
    />
  );
}

function CodeNodeSettingsSection({
  spec,
  scopedVariables,
  readOnly,
  codeError,
  onUpdateNode,
}: {
  spec: WorkflowNodeSpec;
  scopedVariables: WorkflowVariable[];
  readOnly: boolean;
  codeError?: string;
  onUpdateNode: (patch: Partial<WorkflowNodeSpec>) => void;
}) {
  const inputEntries = Object.entries(spec.input_mapping ?? {});
  const outputEntries = Object.entries(spec.output_schema ?? {});
  const retryEnabled = (spec.retry_policy?.max_attempts ?? 1) > 1;
  const exceptionMode = spec.failure_policy?.on_error ?? "fail";

  const commitInputEntries = (next: Array<[string, string]>) => {
    const obj: Record<string, string> = {};
    for (const [k, v] of next) {
      if (k) obj[k] = v;
    }
    onUpdateNode({ input_mapping: obj });
  };

  const handleAddInputVar = () => {
    let idx = inputEntries.length + 1;
    let name = `arg${idx}`;
    const existing = new Set(inputEntries.map(([k]) => k));
    while (existing.has(name)) {
      idx += 1;
      name = `arg${idx}`;
    }
    commitInputEntries([...inputEntries, [name, ""]]);
  };

  const handleSyncSignature = () => {
    const argNames = inputEntries.map(([k]) => k.replace(/[^a-zA-Z0-9_]/g, "_")).filter(Boolean);
    const sigArgs = argNames.length > 0 ? argNames.join(", ") : "inputs, nodes, state";
    const cur = spec.code ?? "";
    if (!cur.trim()) {
      const outKeys = outputEntries.map(([k]) => k).filter(Boolean);
      const returnBody =
        outKeys.length > 0
          ? outKeys.map((k) => `        "${k}": "",`).join("\n")
          : `        "result": "",`;
      onUpdateNode({
        code: `def main(${sigArgs}):\n    return {\n${returnBody}\n    }\n`,
      });
      return;
    }
    const updated = cur.replace(/def\s+main\s*\([^)]*\)\s*:/, `def main(${sigArgs}):`);
    if (updated !== cur) onUpdateNode({ code: updated });
  };

  const commitOutputEntries = (next: Array<[string, WorkflowOutputFieldSpec]>) => {
    const obj: Record<string, WorkflowOutputFieldSpec> = {};
    for (const [k, v] of next) {
      if (k) obj[k] = v;
    }
    onUpdateNode({ output_schema: obj });
  };

  const handleAddOutputVar = () => {
    const existing = new Set(outputEntries.map(([k]) => k));
    let name = existing.has("result") ? `result_${outputEntries.length + 1}` : "result";
    let n = outputEntries.length + 1;
    while (existing.has(name)) {
      n += 1;
      name = `result_${n}`;
    }
    commitOutputEntries([...outputEntries, [name, { type: "string", description: "", required: true }]]);
  };

  return (
    <div className="space-y-4" data-testid="code-node-settings">
      {/* 1. 输入变量 */}
      <div className="space-y-2" data-testid="code-input-vars-section">
        <div className="flex items-center justify-between gap-2">
          <h4 className="text-xs font-semibold text-foreground">输入变量</h4>
          {!readOnly && (
            <div className="flex items-center gap-1">
              <button
                type="button"
                title="将输入变量同步到 def main(...) 参数签名"
                aria-label="同步入参到代码签名"
                data-testid="code-sync-args-btn"
                onClick={handleSyncSignature}
                className="inline-flex size-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                <RefreshCw className="size-3.5" />
              </button>
              <button
                type="button"
                title="添加输入变量"
                aria-label="添加输入变量"
                data-testid="code-add-input-btn"
                onClick={handleAddInputVar}
                className="inline-flex size-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                <Plus className="size-3.5" />
              </button>
            </div>
          )}
        </div>

        {inputEntries.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border/75 bg-muted/15 px-2.5 py-2 text-[11px] text-muted-foreground">
            点击右上角 + 添加代码入参，或在代码中直接读取 inputs / nodes / state
          </div>
        ) : (
          <div className="space-y-1.5">
            {inputEntries.map(([varName, varTemplate], idx) => (
              <div
                key={`in-${idx}`}
                data-testid={`code-input-row-${idx}`}
                className="flex items-center gap-1.5"
              >
                <DraftKeyInput
                  disabled={readOnly}
                  ariaLabel={`输入变量名 ${idx + 1}`}
                  value={varName}
                  placeholder="arg1"
                  pattern={/[^a-zA-Z0-9_]/g}
                  existingKeys={new Set(inputEntries.filter((_, i) => i !== idx).map(([k]) => k))}
                  onCommit={(nextKey) => {
                    const next = inputEntries.map((entry, i) =>
                      i === idx ? ([nextKey, entry[1]] as [string, string]) : entry,
                    );
                    commitInputEntries(next);
                  }}
                  className="h-7 w-[92px] shrink-0 rounded-md border border-border/70 bg-muted/35 px-2 font-mono text-xs text-foreground outline-none transition-colors focus:border-[#155EEF]/60 dark:border-white/[0.08] dark:bg-white/[0.05]"
                />
                <div className="min-w-0 flex-1">
                  <VariablePickerTrigger
                    ariaLabel={`输入变量值 ${idx + 1}`}
                    testId={`code-input-var-${idx}`}
                    value={varTemplate}
                    variables={scopedVariables}
                    placeholder="设置变量值"
                    disabled={readOnly}
                    fullWidth
                    onChange={(path) => {
                      const next = inputEntries.map((entry, i) =>
                        i === idx ? ([entry[0], `{{${path}}}`] as [string, string]) : entry,
                      );
                      commitInputEntries(next);
                    }}
                  />
                </div>
                {!readOnly && (
                  <button
                    type="button"
                    aria-label={`删除输入变量 ${varName}`}
                    onClick={() => commitInputEntries(inputEntries.filter((_, i) => i !== idx))}
                    className="inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-muted-foreground/75 transition-colors hover:bg-muted hover:text-destructive"
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 2. Python3 Code Editor */}
      <div className="space-y-1.5 border-t border-border/60 pt-3.5">
        <PythonCodeEditor
          value={spec.code ?? ""}
          onChange={(code) => onUpdateNode({ code })}
          disabled={readOnly}
          hasError={Boolean(codeError)}
          placeholder={`def main(arg1: str, arg2: str):\n    return {\n        "result": arg1 + arg2,\n    }`}
        />
        {codeError && (
          <p role="alert" className="text-[11px] text-destructive">
            {codeError}
          </p>
        )}
      </div>

      {/* 3. 输出变量 * */}
      <div className="space-y-2 border-t border-border/60 pt-3.5" data-testid="code-output-vars-section">
        <div className="flex items-center justify-between gap-2">
          <h4 className="flex items-center gap-1 text-xs font-semibold text-foreground">
            <span>输出变量</span>
            <span className="text-destructive" aria-hidden="true">*</span>
          </h4>
          {!readOnly && (
            <button
              type="button"
              title="添加输出变量"
              aria-label="添加输出变量"
              data-testid="code-add-output-btn"
              onClick={handleAddOutputVar}
              className="inline-flex size-6 cursor-pointer items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              <Plus className="size-3.5" />
            </button>
          )}
        </div>

        {outputEntries.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border/75 bg-muted/15 px-2.5 py-2 text-[11px] text-muted-foreground">
            点击 + 声明返回字典中的输出字段（如 result），便于下游节点直接引用
          </div>
        ) : (
          <div className="space-y-1.5">
            {outputEntries.map(([fieldName, fspec], idx) => (
              <div
                key={`out-${idx}`}
                data-testid={`code-output-row-${idx}`}
                className="flex items-center gap-1.5"
              >
                <DraftKeyInput
                  disabled={readOnly}
                  ariaLabel={`输出变量名 ${idx + 1}`}
                  value={fieldName}
                  placeholder="result"
                  pattern={/[^a-zA-Z0-9_-]/g}
                  existingKeys={new Set(outputEntries.filter((_, i) => i !== idx).map(([k]) => k))}
                  onCommit={(nextKey) => {
                    const next = outputEntries.map((entry, i) =>
                      i === idx ? ([nextKey, entry[1]] as [string, WorkflowOutputFieldSpec]) : entry,
                    );
                    commitOutputEntries(next);
                  }}
                  className="h-7 min-w-0 flex-1 rounded-md border border-border/70 bg-muted/35 px-2 font-mono text-xs text-foreground outline-none transition-colors focus:border-[#155EEF]/60 dark:border-white/[0.08] dark:bg-white/[0.05]"
                />
                <div className="w-[104px] shrink-0">
                  <SelectMenu
                    ariaLabel={`输出变量类型 ${idx + 1}`}
                    testId={`code-output-type-${idx}`}
                    disabled={readOnly}
                    value={fspec.type ?? "string"}
                    onChange={(nextType) => {
                      const next = outputEntries.map((entry, i) =>
                        i === idx
                          ? ([
                              entry[0],
                              {
                                ...entry[1],
                                type: nextType as NonNullable<WorkflowOutputFieldSpec["type"]>,
                              },
                            ] as [string, WorkflowOutputFieldSpec])
                          : entry,
                      );
                      commitOutputEntries(next);
                    }}
                    options={CODE_OUTPUT_TYPES}
                    className="h-7 w-full rounded-md border border-border/70 bg-muted/35 px-2 text-xs shadow-none dark:border-white/[0.08] dark:bg-white/[0.05]"
                  />
                </div>
                {!readOnly && (
                  <button
                    type="button"
                    aria-label={`删除输出变量 ${fieldName}`}
                    onClick={() => commitOutputEntries(outputEntries.filter((_, i) => i !== idx))}
                    className="inline-flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-md text-muted-foreground/75 transition-colors hover:bg-muted hover:text-destructive"
                  >
                    <Trash2 className="size-3.5" />
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 4. 失败时重试 */}
      <div className="space-y-2 border-t border-border/60 pt-3.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-semibold text-foreground">失败时重试</span>
          <button
            type="button"
            role="switch"
            aria-checked={retryEnabled}
            aria-label="失败时重试"
            data-testid="code-retry-switch"
            disabled={readOnly}
            onClick={() =>
              onUpdateNode({
                retry_policy: {
                  max_attempts: retryEnabled ? 1 : 3,
                  backoff_seconds: spec.retry_policy?.backoff_seconds ?? 5,
                  retry_on_side_effect: spec.retry_policy?.retry_on_side_effect ?? false,
                },
              })
            }
            className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer items-center rounded-full transition-colors disabled:opacity-50 ${
              retryEnabled ? "bg-[#155EEF]" : "bg-muted-foreground/30 dark:bg-white/[0.16]"
            }`}
          >
            <span
              className={`inline-block size-3.5 rounded-full bg-white shadow-xs transition-transform ${
                retryEnabled ? "translate-x-[18px]" : "translate-x-[3px]"
              }`}
            />
          </button>
        </div>
        {retryEnabled && (
          <div className="grid grid-cols-2 gap-2 pt-0.5 text-[11px]">
            <label className="space-y-1">
              <span className="text-muted-foreground">最大尝试次数</span>
              <input
                type="number"
                min={2}
                max={5}
                disabled={readOnly}
                value={spec.retry_policy?.max_attempts ?? 3}
                onChange={(e) =>
                  onUpdateNode({
                    retry_policy: {
                      ...spec.retry_policy,
                      max_attempts: Math.max(2, Math.min(5, Number(e.target.value) || 2)),
                    },
                  })
                }
                className={`${fieldClass} h-7 py-1`}
              />
            </label>
            <label className="space-y-1">
              <span className="text-muted-foreground">重试间隔（秒）</span>
              <input
                type="number"
                min={1}
                max={300}
                disabled={readOnly}
                value={spec.retry_policy?.backoff_seconds ?? 5}
                onChange={(e) =>
                  onUpdateNode({
                    retry_policy: {
                      ...spec.retry_policy,
                      max_attempts: spec.retry_policy?.max_attempts ?? 3,
                      backoff_seconds: Math.max(1, Math.min(300, Number(e.target.value) || 5)),
                    },
                  })
                }
                className={`${fieldClass} h-7 py-1`}
              />
            </label>
          </div>
        )}
      </div>

      {/* 5. 异常处理 */}
      <div className="space-y-2 border-t border-border/60 pt-3.5">
        <div className="flex items-center justify-between gap-2">
          <span
            className="inline-flex items-center gap-1 text-xs font-semibold text-foreground"
            title="节点执行异常时的处理策略：无（中断流程）、默认值（使用兜底输出继续）、异常跳过"
          >
            <span>异常处理</span>
            <HelpCircle className="size-3.5 text-muted-foreground/75" />
          </span>
          <div className="w-[96px] shrink-0">
            <SelectMenu
              ariaLabel="代码节点异常处理"
              testId="code-exception-select"
              disabled={readOnly}
              value={exceptionMode}
              onChange={(val) =>
                onUpdateNode({
                  failure_policy: {
                    on_error: val as "fail" | "skip" | "fallback",
                    fallback_value: spec.failure_policy?.fallback_value,
                  },
                })
              }
              options={CODE_EXCEPTION_OPTIONS}
              className="h-7 w-full rounded-md border border-border/70 bg-muted/35 px-2 text-xs shadow-none dark:border-white/[0.08] dark:bg-white/[0.06]"
            />
          </div>
        </div>
        {exceptionMode === "fallback" && (
          <input
            type="text"
            disabled={readOnly}
            aria-label="异常默认返回值"
            placeholder="异常时的兜底返回值…"
            value={
              typeof spec.failure_policy?.fallback_value === "string"
                ? spec.failure_policy.fallback_value
                : spec.failure_policy?.fallback_value != null
                  ? JSON.stringify(spec.failure_policy.fallback_value)
                  : ""
            }
            onChange={(e) =>
              onUpdateNode({
                failure_policy: { on_error: "fallback", fallback_value: e.target.value },
              })
            }
            className={`${fieldClass} h-7 py-1 text-xs`}
          />
        )}
      </div>
    </div>
  );
}

export interface NodeSettingsProps {
  session: AuthSession;
  workflowId: string;
  workflowVisibility?: "personal" | "project" | "tenant";
  workflowProjectId?: string | null;
  dsl: WorkflowDSL;
  spec: WorkflowNodeSpec;
  readOnly: boolean;
  scopedVariables: WorkflowVariable[];
  incomingSources: WorkflowNodeSpec[];
  nodeIssues: LocalizedNodeIssue[];
  onUpdateNode: (patch: Partial<WorkflowNodeSpec>) => void;
  onCommitDsl: (next: WorkflowDSL) => void;
  onCloseDetails: () => void;
}

export function WorkflowNodeSettings({
  session, workflowId, workflowVisibility, workflowProjectId, dsl, spec, readOnly, scopedVariables, incomingSources,
  nodeIssues, onUpdateNode, onCommitDsl, onCloseDetails,
}: NodeSettingsProps) {
  const modal = useModalHost();
  const [customToolInput, setCustomToolInput] = useState(false);
  const { models = [], knowledgeSpaces = [] } = useWorkflowCatalog(
    session, spec.type === "llm", spec.type === "knowledge",
  );
  const { data: workflowTools = [] } = useQuery({
    ...workflowQueries(session, workflowId).tools,
    enabled: spec.type === "tool" || spec.type === "human_review",
  });


  const issueByField = useMemo(() => {
    const map = new Map<string, string>();
    for (const issue of nodeIssues) {
      if (issue.field && issue.severity === "error" && !map.has(issue.field)) {
        map.set(issue.field, issue.message);
      }
    }
    return map;
  }, [nodeIssues]);

  const selectedSpaceIds = useMemo(() => new Set(spec.knowledge_space_ids ?? []), [spec.knowledge_space_ids]);

  const selectedToolObj = useMemo(
    () =>
      workflowTools.find(
        (t) => t.name === spec.tool_name && (!spec.connector_id || t.connector_id === spec.connector_id),
      ) ?? null,
    [workflowTools, spec.tool_name, spec.connector_id],
  );

  return (
    <>
      {spec.type === "input" && (
        <div className="space-y-3">
          <InputDefinitions
            session={session}
            fields={dsl.inputs ?? {}}
            inputContract={dsl.input_contract}
            onChange={(inputs) => onCommitDsl({ ...dsl, inputs })}
            onBatchChange={(inputs, input_contract) =>
              onCommitDsl({ ...dsl, inputs, input_contract })
            }
          />
        </div>
      )}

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

      {spec.type === "code" && (
        <CodeNodeSettingsSection
          spec={spec}
          scopedVariables={scopedVariables}
          readOnly={readOnly}
          codeError={issueByField.get("code")}
          onUpdateNode={onUpdateNode}
        />
      )}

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

      {spec.type === "http_request" && (
        <div className="space-y-3" data-testid="http-node-disabled-notice">
          <div className="flex items-start gap-2 rounded-xl border border-border/80 bg-muted/40 p-2.5 text-[11px] leading-relaxed text-muted-foreground">
            <Ban className="mt-0.5 size-3.5 shrink-0 text-foreground/70" />
            <div>
              <div className="font-medium text-foreground">该节点类型已禁用</div>
              <p className="mt-0.5">
                数据接口请求与网页采集节点当前已停用，含此节点的工作流将无法发布或运行，请先从画布中移除此节点。
              </p>
            </div>
          </div>
          <div className="pointer-events-none opacity-50">
            <WorkflowHttpRequestSettings
              session={session}
              spec={spec}
              workflowVisibility={workflowVisibility}
              workflowProjectId={workflowProjectId}
              scopedVariables={scopedVariables}
              urlError={issueByField.get("http_url")}
              headersError={issueByField.get("http_headers")}
              onUpdateNode={onUpdateNode}
            />
          </div>
        </div>
      )}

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

      {spec.type === "condition" && (
        <ConditionVisualEditor
          spec={spec}
          variables={scopedVariables}
          error={issueByField.get("expression")}
          onUpdateNode={onUpdateNode}
        />
      )}

      {spec.type === "human_review" && (
        <HumanReviewSettingsSection
          session={session}
          dsl={dsl}
          spec={spec}
          scopedVariables={scopedVariables}
          workflowTools={workflowTools}
          notifyError={issueByField.get("notify_channels")}
          onUpdateNode={onUpdateNode}
          onCommitDsl={onCommitDsl}
        />
      )}

      {spec.type === "subworkflow" && (
        <SubworkflowSettingsSection
          session={session}
          currentWorkflowId={workflowId}
          spec={spec}
          scopedVariables={scopedVariables}
          error={issueByField.get("subworkflow_id")}
          onUpdateNode={onUpdateNode}
        />
      )}

      {spec.type === "output" && (
        <OutputNodeBusinessSettings
          dsl={dsl}
          spec={spec}
          scopedVariables={scopedVariables}
          onUpdateNode={onUpdateNode}
        />
      )}

      {spec.type === "merge" && (
        <div className="space-y-3" data-testid="merge-node-settings">
          <Section title="汇合模式">
            <SelectMenu
              ariaLabel="汇合模式"
              testId="merge-join-mode-select"
              disabled={readOnly}
              value={spec.merge_join_mode ?? "all"}
              onChange={(v) => onUpdateNode({ merge_join_mode: v as "all" | "any" | "quorum" })}
              options={[
                { value: "all", label: "全部完成 (ALL · 会签)" },
                { value: "any", label: "任一完成 (ANY · 或签)" },
                { value: "quorum", label: "达到法定数量 (QUORUM · N 选 K)" },
              ]}
              className="h-8 w-full text-xs"
            />
          </Section>

          {spec.merge_join_mode === "quorum" && (
            <Section title="最少完成分支数 (K)">
              <input
                type="number"
                disabled={readOnly}
                min={1}
                max={Math.max(1, incomingSources.length || 32)}
                value={spec.merge_quorum ?? 2}
                onChange={(e) => onUpdateNode({ merge_quorum: Math.max(1, Number(e.target.value) || 1) })}
                className={`${fieldClass} h-8 font-mono text-xs`}
              />
            </Section>
          )}

          {(spec.merge_join_mode === "any" || spec.merge_join_mode === "quorum") && (
            <label className="flex items-center justify-between gap-2 rounded-xl border border-border/70 px-2.5 py-2 text-[11px]">
              <span className="text-foreground/85">满足汇合条件后自动取消其余等待分支与待办</span>
              <input
                type="checkbox"
                disabled={readOnly}
                checked={spec.merge_cancel_remaining !== false}
                onChange={(e) => onUpdateNode({ merge_cancel_remaining: e.target.checked })}
                className="accent-indigo-600"
              />
            </label>
          )}

          <div className="rounded-xl border border-border/70 bg-muted/30 p-2.5 text-[11px] leading-relaxed text-muted-foreground">
            上游共连接 {incomingSources.length} 条分支。
            {incomingSources.length > 0 && (
              <div className="mt-1 font-medium text-foreground">
                上游分支：{incomingSources.map((s) => s.title || s.id).join("、")}
              </div>
            )}
          </div>
        </div>
      )}

      {spec.type === "timer" && (
        <div className="space-y-3" data-testid="timer-node-settings">
          <Section title="定时模式">
            <SelectMenu
              ariaLabel="定时模式"
              disabled={readOnly}
              value={spec.timer_mode ?? "duration"}
              onChange={(v) => onUpdateNode({ timer_mode: v as "duration" | "until" })}
              options={[
                { value: "duration", label: "相对延时（秒）" },
                { value: "until", label: "指定时刻（ISO-8601 / 模板变量）" },
              ]}
              className="h-8 w-full text-xs"
            />
          </Section>
          {(spec.timer_mode ?? "duration") === "duration" ? (
            <Section title="延时秒数">
              <input
                type="number"
                disabled={readOnly}
                min={1}
                max={31536000}
                value={spec.timer_delay_seconds ?? 3600}
                onChange={(e) => onUpdateNode({ timer_delay_seconds: Math.max(1, Number(e.target.value) || 60) })}
                className={`${fieldClass} h-8 font-mono text-xs`}
              />
            </Section>
          ) : (
            <TemplateField
              label="目标触发时刻"
              rows={1}
              value={spec.timer_until ?? ""}
              onChange={(timer_until) => onUpdateNode({ timer_until })}
              variables={scopedVariables}
              placeholder="例如：2026-12-31T10:00:00+08:00 或 {{inputs.expire_at}}"
            />
          )}
        </div>
      )}

      {spec.type === "for_each" && (
        <div className="space-y-3" data-testid="foreach-node-settings">
          <TemplateField
            label="待拆项列表来源"
            rows={1}
            value={spec.items_source ?? ""}
            onChange={(items_source) => onUpdateNode({ items_source })}
            variables={scopedVariables}
            placeholder="例如：{{inputs.ips}}（支持数组或逗号/换行分隔）"
          />
          <div className="grid grid-cols-2 gap-2">
            <Section title="单项变量名">
              <input
                type="text"
                disabled={readOnly}
                value={spec.item_var ?? "item"}
                onChange={(e) => onUpdateNode({ item_var: e.target.value.replace(/[^a-zA-Z0-9_]/g, "") || "item" })}
                className={`${fieldClass} h-8 font-mono text-xs`}
              />
            </Section>
            <Section title="单项失败策略">
              <SelectMenu
                ariaLabel="单项失败策略"
                disabled={readOnly}
                value={spec.for_each_on_error ?? "continue"}
                onChange={(v) => onUpdateNode({ for_each_on_error: v as "continue" | "fail_fast" })}
                options={[
                  { value: "continue", label: "继续执行（逐项报告）" },
                  { value: "fail_fast", label: "遇错即停" },
                ]}
                className="h-8 w-full text-xs"
              />
            </Section>
          </div>
          <Section title="处理方式">
            <SelectMenu
              ariaLabel="批量处理方式"
              disabled={readOnly}
              value={spec.for_each_mode ?? "code"}
              onChange={(v) => onUpdateNode({ for_each_mode: v as "code" | "tool" | "subworkflow" })}
              options={[
                { value: "code", label: "Python 沙箱脚本" },
                { value: "tool", label: "连接器工具" },
                { value: "subworkflow", label: "子工作流" },
              ]}
              className="h-8 w-full text-xs"
            />
          </Section>
          {(spec.for_each_mode ?? "code") === "code" && (
            <PythonCodeEditor
              value={spec.code ?? ""}
              onChange={(code) => onUpdateNode({ code })}
              disabled={readOnly}
              placeholder={'def main(item, index):\n    return {"item": item, "ok": True}\n'}
            />
          )}
        </div>
      )}

      {spec.type === "resource_lease" && (
        <div className="space-y-3" data-testid="resource-lease-node-settings">
          <div className="grid grid-cols-2 gap-2">
            <Section title="租约动作">
              <SelectMenu
                ariaLabel="租约动作"
                testId="lease-action-select"
                disabled={readOnly}
                value={spec.lease_action ?? "claim"}
                onChange={(v) => onUpdateNode({ lease_action: v as "claim" | "release" | "query" })}
                options={[
                  { value: "claim", label: "申请 / 续期租约" },
                  { value: "release", label: "释放租约" },
                  { value: "query", label: "查询资源状态" },
                ]}
                className="h-8 w-full text-xs"
              />
            </Section>
            <Section title="资源类型">
              <input
                type="text"
                disabled={readOnly}
                aria-label="资源类型"
                value={spec.lease_resource_type ?? "firewall_ip"}
                onChange={(e) => onUpdateNode({ lease_resource_type: e.target.value })}
                placeholder="如 firewall_ip / iam_grant"
                className={`${fieldClass} h-8 font-mono text-xs`}
              />
            </Section>
          </div>
          <TemplateField
            label="资源键列表来源"
            rows={1}
            value={spec.lease_keys_source ?? ""}
            onChange={(lease_keys_source) => onUpdateNode({ lease_keys_source })}
            variables={scopedVariables}
            placeholder="例如：{{inputs.ips}}"
          />
          {(spec.lease_action ?? "claim") === "claim" && (
            <>
              <div className="grid grid-cols-2 gap-2">
                <Section title="期望状态">
                  <input
                    type="text"
                    disabled={readOnly}
                    value={spec.lease_desired_state ?? "blocked"}
                    onChange={(e) => onUpdateNode({ lease_desired_state: e.target.value })}
                    placeholder="blocked / granted"
                    className={`${fieldClass} h-8 font-mono text-xs`}
                  />
                </Section>
                <Section title="状态合并策略">
                  <SelectMenu
                    ariaLabel="状态合并策略"
                    disabled={readOnly}
                    value={spec.lease_merge_policy ?? "presence_union"}
                    onChange={(v) =>
                      onUpdateNode({
                        lease_merge_policy: v as "presence_union" | "highest_priority" | "numeric_sum",
                      })
                    }
                    options={[
                      { value: "presence_union", label: "存在即生效（并集）" },
                      { value: "highest_priority", label: "最高优先级生效" },
                      { value: "numeric_sum", label: "额度累加求和" },
                    ]}
                    className="h-8 w-full text-xs"
                  />
                </Section>
              </div>
              <div className="grid grid-cols-2 gap-2">
                <Section title="默认有效期（秒）">
                  <input
                    type="number"
                    disabled={readOnly}
                    min={1}
                    max={31536000}
                    value={spec.lease_ttl_seconds ?? 86400}
                    onChange={(e) =>
                      onUpdateNode({ lease_ttl_seconds: Math.max(1, Number(e.target.value) || 86400) })
                    }
                    className={`${fieldClass} h-8 font-mono text-xs`}
                  />
                </Section>
                <Section title="外部收敛模式">
                  <SelectMenu
                    ariaLabel="外部收敛模式"
                    disabled={readOnly}
                    value={spec.lease_reconcile_mode ?? "hybrid"}
                    onChange={(v) => onUpdateNode({ lease_reconcile_mode: v as "connector" | "pull_ack" | "hybrid" })}
                    options={[
                      { value: "hybrid", label: "混合（连接器 + 拉取回执）" },
                      { value: "pull_ack", label: "仅拉取回执（内网安全设备）" },
                      { value: "connector", label: "仅连接器主动收敛" },
                    ]}
                    className="h-8 w-full text-xs"
                  />
                </Section>
              </div>
              <TemplateField
                label="动态有效期模板（可选）"
                rows={1}
                value={spec.lease_ttl_template ?? ""}
                onChange={(lease_ttl_template) => onUpdateNode({ lease_ttl_template })}
                variables={scopedVariables}
                placeholder="例如：{{inputs.ttl_seconds}}（留空使用默认秒数）"
              />
            </>
          )}
        </div>
      )}

    </>
  );
}
