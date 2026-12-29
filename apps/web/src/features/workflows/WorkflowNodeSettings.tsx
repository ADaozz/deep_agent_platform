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
  Paperclip,
  Plus,
  ShieldAlert,
  SlidersHorizontal,
  Wrench,
  X,
} from "lucide-react";
import { useMemo, useState } from "react";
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
import { fieldClass, MappingFields, Section, smallButton, TemplateField } from "./WorkflowFields";
import { WorkflowFieldBatchModal, type BatchOutputResult } from "./WorkflowFieldBatchModal";
import { WorkflowHttpRequestSettings } from "./WorkflowHttpRequestSettings";
import { HumanReviewSettingsSection } from "./WorkflowHumanReviewSettings";
import { InputDefinitions } from "./WorkflowInputs";
import { PythonCodeEditor } from "./PythonCodeEditor";
import { SubworkflowSettingsSection } from "./WorkflowSubworkflowSettings";
import { directBranches, type WorkflowVariable } from "./workflowGraph";
import type { LocalizedNodeIssue } from "./workflowValidation";
import { ConditionVisualEditor } from "./WorkflowConditionEditor";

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
            <button
              type="button"
              onClick={() => void openBatch()}
              className="w-full cursor-pointer rounded-lg border border-dashed border-border/80 px-2.5 py-2.5 text-center text-[11px] text-muted-foreground transition-colors hover:bg-muted/40 hover:text-foreground"
            >
              点击批量配置业务输出字段并映射上游变量，支持 JSON / XML 响应体
            </button>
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
                      onClick={() => onUpdateNode({ artifact_type: active ? null : value })}
                      className={`flex cursor-pointer items-center gap-2 rounded-xl border px-2.5 py-1.5 text-left transition-colors ${
                        active
                          ? "border-foreground/50 bg-foreground/[0.06] text-foreground"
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

            <Section title="输出文件名">
              <input
                type="text"
                className={fieldClass}
                placeholder="例如：审批回执.docx"
                value={spec.artifact_filename ?? ""}
                onChange={(e) => onUpdateNode({ artifact_filename: e.target.value || null })}
              />
            </Section>
          </div>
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
          spec={spec}
          scopedVariables={scopedVariables}
          workflowTools={workflowTools}
          notifyError={issueByField.get("notify_channels")}
          onUpdateNode={onUpdateNode}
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
    </>
  );
}
