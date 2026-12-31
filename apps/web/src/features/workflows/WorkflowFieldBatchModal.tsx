"use client";

import { ArrowDown, ArrowUp, Code2, Paperclip, Plus, Trash2, Variable } from "lucide-react";
import React, { useMemo, useState } from "react";
import type { ModalComponentProps } from "@/components/modal/ModalHost";
import { SelectMenu } from "@/components/ui/select-menu";
import type {
  WorkflowFileTransferMode,
  WorkflowInputSpec,
  WorkflowIOContract,
  WorkflowResponseFieldSpec,
  WorkflowWireFormat,
} from "@/lib/api";
import type { WorkflowVariable } from "./workflowGraph";
import { transparentFieldClass } from "./WorkflowFields";

const KEY_RE = /^[a-zA-Z_][a-zA-Z0-9_-]{0,63}$/;
const XML_ROOT_RE = /^[a-zA-Z_][a-zA-Z0-9_.-]{0,63}$/;

type InputFieldType = NonNullable<WorkflowInputSpec["type"]>;
type OutputFieldType = NonNullable<WorkflowResponseFieldSpec["type"]>;

const INPUT_TYPE_OPTIONS: Array<{ value: InputFieldType; label: string }> = [
  { value: "string", label: "String (文本)" },
  { value: "number", label: "Number (数字)" },
  { value: "boolean", label: "Boolean (布尔)" },
  { value: "json", label: "Object (对象)" },
  { value: "array", label: "Array (列表)" },
  { value: "file", label: "File (文件)" },
  { value: "date_range", label: "DateRange (日期)" },
];

const OUTPUT_TYPE_OPTIONS: Array<{ value: OutputFieldType; label: string }> = [
  { value: "string", label: "String (文本)" },
  { value: "number", label: "Number (数字)" },
  { value: "boolean", label: "Boolean (布尔)" },
  { value: "object", label: "Object (对象)" },
  { value: "array", label: "Array (列表)" },
  { value: "file", label: "File (文件)" },
];

const INPUT_FILE_MODE_OPTIONS: Array<{ value: WorkflowFileTransferMode; label: string }> = [
  { value: "multipart", label: "Multipart 表单上传 (multipart/form-data)" },
  { value: "base64", label: "Base64 内联对象 (content_base64)" },
  { value: "file_id", label: "平台文件 ID 引用 (file_id)" },
];

const OUTPUT_FILE_MODE_OPTIONS: Array<{ value: WorkflowFileTransferMode; label: string }> = [
  { value: "file_id", label: "返回文件 ID 与下载链接" },
  { value: "base64", label: "Base64 内联到响应体（≤5MB）" },
];

interface DraftRow {
  rowId: string;
  key: string;
  type: string;
  required: boolean;
  description: string;
  defaultRaw: string;
  valueTemplate: string;
}

export interface BatchInputResult {
  inputs: Record<string, WorkflowInputSpec>;
  inputContract: WorkflowIOContract;
}

export interface BatchOutputResult {
  outputFields: Record<string, WorkflowResponseFieldSpec>;
  outputContract: WorkflowIOContract;
  outputFileSources: string[];
}

function makeRowId() {
  return `row_${Math.random().toString(36).slice(2, 10)}`;
}

function serializeDefault(val: unknown): string {
  if (val === null || val === undefined) return "";
  return typeof val === "object" ? JSON.stringify(val) : String(val);
}

function parseDefaultValue(raw: string, type: string): unknown {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  if (type === "number") {
    const n = Number(trimmed);
    if (!Number.isFinite(n)) throw new Error("默认值须为有效数字");
    return n;
  }
  if (type === "boolean") {
    if (trimmed === "true" || trimmed === "1") return true;
    if (trimmed === "false" || trimmed === "0") return false;
    throw new Error("布尔默认值仅支持 true / false");
  }
  if (type === "json" || type === "object" || type === "array") {
    try {
      return JSON.parse(trimmed);
    } catch {
      throw new Error("默认值须为合法 JSON");
    }
  }
  return trimmed;
}

function inferFieldType(value: unknown, mode: "input" | "output"): string {
  if (typeof value === "number") return "number";
  if (typeof value === "boolean") return "boolean";
  if (Array.isArray(value)) return "array";
  if (value !== null && typeof value === "object") return mode === "input" ? "json" : "object";
  return "string";
}

function parseSampleToRows(
  sample: string,
  format: WorkflowWireFormat,
  mode: "input" | "output",
): { rows: DraftRow[]; detectedRoot?: string } {
  const clean = sample.trim();
  if (!clean) throw new Error("请粘贴 JSON 或 XML 样例报文");

  if (format === "xml" || clean.startsWith("<")) {
    if (typeof DOMParser === "undefined") {
      throw new Error("当前环境不支持 XML 解析");
    }
    const doc = new DOMParser().parseFromString(clean, "application/xml");
    const errNode = doc.querySelector("parsererror");
    if (errNode) {
      throw new Error("XML 样例解析失败，请检查标签闭合与格式");
    }
    const root = doc.documentElement;
    if (!root) throw new Error("未检测到 XML 根节点");
    const seen = new Map<string, { count: number; hasChildren: boolean; text: string }>();
    for (const child of Array.from(root.children)) {
      const tag = child.tagName;
      const prev = seen.get(tag);
      const hasChildren = child.children.length > 0;
      const text = (child.textContent ?? "").trim();
      seen.set(tag, { count: (prev?.count ?? 0) + 1, hasChildren: Boolean(prev?.hasChildren || hasChildren), text });
    }
    if (seen.size === 0) throw new Error("XML 根节点下未包含子字段元素");
    const rows: DraftRow[] = [];
    for (const [key, meta] of seen.entries()) {
      let type = "string";
      if (meta.count > 1) type = "array";
      else if (meta.hasChildren) type = mode === "input" ? "json" : "object";
      else if (/^-?\d+(\.\d+)?$/.test(meta.text)) type = "number";
      else if (meta.text === "true" || meta.text === "false") type = "boolean";
      rows.push({
        rowId: makeRowId(),
        key,
        type,
        required: true,
        description: "",
        defaultRaw: "",
        valueTemplate: "",
      });
    }
    return { rows, detectedRoot: root.tagName };
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(clean);
  } catch {
    throw new Error("JSON 样例格式无效，请检查括号与引号");
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("JSON 样例顶层须为对象（{ ... }）");
  }
  const entries = Object.entries(parsed as Record<string, unknown>);
  if (entries.length === 0) throw new Error("JSON 样例中未包含字段");
  return {
    rows: entries.map(([key, val]) => ({
      rowId: makeRowId(),
      key,
      type: inferFieldType(val, mode),
      required: true,
      description: "",
      defaultRaw: "",
      valueTemplate: "",
    })),
  };
}

export function WorkflowFieldBatchModal({
  mode,
  initialInputs,
  initialInputContract,
  initialOutputFields,
  initialOutputContract,
  initialOutputFileSources,
  variables = [],
  resolve,
  dismiss,
}: {
  mode: "input" | "output";
  initialInputs?: Record<string, WorkflowInputSpec>;
  initialInputContract?: WorkflowIOContract;
  initialOutputFields?: Record<string, WorkflowResponseFieldSpec>;
  initialOutputContract?: WorkflowIOContract | null;
  initialOutputFileSources?: string[];
  variables?: WorkflowVariable[];
} & ModalComponentProps<BatchInputResult | BatchOutputResult>) {
  const isInput = mode === "input";
  const defaultRoot = isInput ? "request" : "response";
  const initialContract = isInput ? initialInputContract : initialOutputContract;

  const [format, setFormat] = useState<WorkflowWireFormat>(initialContract?.format ?? "json");
  const [xmlRoot, setXmlRoot] = useState(initialContract?.xml_root?.trim() || defaultRoot);
  const [fileMode, setFileMode] = useState<WorkflowFileTransferMode>(
    initialContract?.file_transfer_mode ?? (isInput ? "multipart" : "file_id"),
  );
  const [maxFiles, setMaxFiles] = useState<number>(initialContract?.max_files ?? 5);
  const [acceptedExts, setAcceptedExts] = useState((initialContract?.accepted_file_types ?? []).join(", "));
  const [outputFileSourcesRaw, setOutputFileSourcesRaw] = useState((initialOutputFileSources ?? []).join("\n"));

  const [rows, setRows] = useState<DraftRow[]>(() => {
    if (isInput) {
      const entries = Object.entries(initialInputs ?? {});
      if (entries.length === 0) {
        return [{ rowId: makeRowId(), key: "", type: "string", required: true, description: "", defaultRaw: "", valueTemplate: "" }];
      }
      return entries.map(([key, spec]) => ({
        rowId: makeRowId(),
        key,
        type: spec.type ?? "string",
        required: Boolean(spec.required),
        description: spec.description ?? "",
        defaultRaw: serializeDefault(spec.default),
        valueTemplate: "",
      }));
    }
    const entries = Object.entries(initialOutputFields ?? {});
    if (entries.length === 0) {
      return [{ rowId: makeRowId(), key: "", type: "string", required: true, description: "", defaultRaw: "", valueTemplate: "" }];
    }
    return entries.map(([key, spec]) => ({
      rowId: makeRowId(),
      key,
      type: spec.type ?? "string",
      required: spec.required !== false,
      description: spec.description ?? "",
      defaultRaw: serializeDefault(spec.default),
      valueTemplate: spec.value_template ?? "",
    }));
  });

  const [showSampleImport, setShowSampleImport] = useState(false);
  const [sampleText, setSampleText] = useState("");
  const [sampleError, setSampleError] = useState("");
  const [varPickerRowId, setVarPickerRowId] = useState<string | null>(null);
  const [submitError, setSubmitError] = useState("");

  const typeOptions = isInput ? INPUT_TYPE_OPTIONS : OUTPUT_TYPE_OPTIONS;

  const groupedVariables = useMemo(() => {
    const map = new Map<string, WorkflowVariable[]>();
    for (const v of variables) {
      const list = map.get(v.group) ?? [];
      list.push(v);
      map.set(v.group, list);
    }
    return [...map.entries()];
  }, [variables]);

  const rowErrors = useMemo(() => {
    const errs: Record<string, string> = {};
    const seenKeys = new Map<string, string>();
    for (const row of rows) {
      const k = row.key.trim();
      const emptyRow = !k && !row.description.trim() && !row.defaultRaw.trim() && !row.valueTemplate.trim();
      if (emptyRow) continue;
      if (!k) {
        errs[row.rowId] = "请填写字段名";
        continue;
      }
      if (!KEY_RE.test(k) || ["constructor", "prototype", "__proto__"].includes(k)) {
        errs[row.rowId] = "须以字母或下划线开头，支持字母/数字/_/-";
        continue;
      }
      if (seenKeys.has(k)) {
        errs[row.rowId] = `字段名 '${k}' 重复`;
        continue;
      }
      seenKeys.set(k, row.rowId);
      if (row.defaultRaw.trim()) {
        try {
          parseDefaultValue(row.defaultRaw, row.type);
        } catch (err) {
          errs[row.rowId] = (err as Error).message;
        }
      }
    }
    return errs;
  }, [rows]);

  const nonEmptyRows = useMemo(
    () => rows.filter((r) => r.key.trim() || r.description.trim() || r.defaultRaw.trim() || r.valueTemplate.trim()),
    [rows],
  );
  const fileFieldRows = useMemo(() => rows.filter((r) => r.type === "file"), [rows]);
  const nonEmptyFileCount = useMemo(
    () => nonEmptyRows.filter((r) => r.type === "file").length,
    [nonEmptyRows],
  );
  const hasFileSettings =
    fileFieldRows.length > 0 || (!isInput && Boolean(outputFileSourcesRaw.trim()));

  const updateRow = (rowId: string, patch: Partial<DraftRow>) => {
    setRows((prev) => prev.map((r) => (r.rowId === rowId ? { ...r, ...patch } : r)));
    setSubmitError("");
  };

  const addEmptyRow = (initialType: string = "string") => {
    setRows((prev) => [
      ...prev,
      {
        rowId: makeRowId(),
        key: "",
        type: initialType,
        required: initialType !== "file",
        description: "",
        defaultRaw: "",
        valueTemplate: "",
      },
    ]);
  };

  const moveRow = (index: number, delta: -1 | 1) => {
    const nextIdx = index + delta;
    if (nextIdx < 0 || nextIdx >= rows.length) return;
    setRows((prev) => {
      const copy = [...prev];
      const [item] = copy.splice(index, 1);
      copy.splice(nextIdx, 0, item);
      return copy;
    });
  };

  const removeRow = (rowId: string) => {
    setRows((prev) => {
      const next = prev.filter((r) => r.rowId !== rowId);
      return next.length > 0
        ? next
        : [{ rowId: makeRowId(), key: "", type: "string", required: true, description: "", defaultRaw: "", valueTemplate: "" }];
    });
  };

  const handleImportSample = (replaceExisting: boolean) => {
    setSampleError("");
    try {
      const { rows: imported, detectedRoot } = parseSampleToRows(sampleText, format, mode);
      if (detectedRoot && format === "xml") {
        setXmlRoot(detectedRoot);
      }
      setRows((prev) => {
        if (replaceExisting) return imported;
        const cleanedPrev = prev.filter((r) => r.key.trim());
        const existingKeys = new Set(cleanedPrev.map((r) => r.key.trim()));
        return [...cleanedPrev, ...imported.filter((r) => !existingKeys.has(r.key.trim()))];
      });
      setShowSampleImport(false);
      setSampleText("");
    } catch (err) {
      setSampleError((err as Error).message);
    }
  };

  const handleConfirm = (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitError("");
    const cleanRoot = xmlRoot.trim() || defaultRoot;
    if (format === "xml" && (!XML_ROOT_RE.test(cleanRoot) || cleanRoot.toLowerCase().startsWith("xml"))) {
      setSubmitError("XML 根节点名不合法：须以字母或下划线开头，且不能以 xml 开头");
      return;
    }
    if (Object.keys(rowErrors).length > 0) {
      setSubmitError("请先修正标红字段的校验错误后再保存");
      return;
    }

    const parsedExts = acceptedExts
      .split(/[,，\s]+/)
      .map((s) => s.trim().replace(/^\./, "").toLowerCase())
      .filter(Boolean);
    const outputFileSources = outputFileSourcesRaw
      .split(/\n+/)
      .map((s) => s.trim())
      .filter(Boolean);
    const effectiveCarryFiles =
      nonEmptyRows.some((r) => r.type === "file") || (!isInput && outputFileSources.length > 0);

    const contract: WorkflowIOContract = {
      format,
      xml_root: cleanRoot,
      carry_files: effectiveCarryFiles,
      file_transfer_mode: fileMode,
      max_files: Math.max(1, Math.min(20, Number(maxFiles) || 5)),
      accepted_file_types: parsedExts,
    };

    if (isInput) {
      const inputs: Record<string, WorkflowInputSpec> = {};
      for (const row of nonEmptyRows) {
        const k = row.key.trim();
        if (!k) continue;
        inputs[k] = {
          type: row.type as InputFieldType,
          required: row.required,
          description: row.description.trim(),
          default: row.type !== "file" && row.defaultRaw.trim() ? parseDefaultValue(row.defaultRaw, row.type) : null,
        };
      }
      resolve({ inputs, inputContract: contract });
      return;
    }

    const outputFields: Record<string, WorkflowResponseFieldSpec> = {};
    for (const row of nonEmptyRows) {
      const k = row.key.trim();
      if (!k) continue;
      outputFields[k] = {
        type: row.type as OutputFieldType,
        required: row.required,
        description: row.description.trim(),
        value_template: row.valueTemplate.trim(),
        default: row.type !== "file" && row.defaultRaw.trim() ? parseDefaultValue(row.defaultRaw, row.type) : null,
      };
    }
    resolve({ outputFields, outputContract: contract, outputFileSources });
  };

  return (
    <form
      onSubmit={handleConfirm}
      data-testid={isInput ? "workflow-batch-input-modal" : "workflow-batch-output-modal"}
      className="flex max-h-[82vh] flex-col gap-3 bg-inherit text-xs"
    >
      {/* Header */}
      <div className="flex items-start justify-between gap-3 border-b border-foreground/10 pb-3 pr-7">
        <div>
          <h3 className="text-sm font-semibold text-foreground">
            {isInput ? "批量配置输入参数与请求体协议" : "批量配置输出字段与响应体协议"}
          </h3>
          <p className="mt-0.5 text-[11px] text-foreground/65">
            {isInput
              ? "一次增删多个业务入参，并设定外部后端调用时的请求报文格式与文件上传方式。"
              : "一次配置多个结构化返回字段并绑定上游变量，发布后将作为固定版本接口的响应契约。"}
          </p>
        </div>
      </div>

      {/* Wire Contract Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-foreground/10 px-3 py-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[11px] font-medium text-foreground">
            {isInput ? "请求体格式" : "响应体格式"}
          </span>
          <div className="inline-flex rounded-lg border border-foreground/10 p-0.5">
            {(["json", "xml"] as const).map((fmt) => (
              <button
                key={fmt}
                type="button"
                data-testid={`batch-format-${fmt}`}
                aria-pressed={format === fmt}
                onClick={() => setFormat(fmt)}
                className={`cursor-pointer rounded-md px-2.5 py-1 font-mono text-[11px] font-medium transition-colors ${
                  format === fmt
                    ? "text-foreground ring-1 ring-inset ring-foreground/35"
                    : "text-foreground/65 hover:text-foreground"
                }`}
              >
                {fmt.toUpperCase()}
              </button>
            ))}
          </div>
          {format === "xml" && (
            <label className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap text-[11px] text-foreground/65">
              <span className="shrink-0 whitespace-nowrap">根节点</span>
              <input
                type="text"
                data-testid="batch-xml-root-input"
                value={xmlRoot}
                onChange={(e) => setXmlRoot(e.target.value)}
                placeholder={defaultRoot}
                className={`${transparentFieldClass} h-7 w-36 py-0.5 font-mono text-[11px]`}
              />
            </label>
          )}
        </div>
        <span className="text-[11px] text-foreground/65">
          {isInput
            ? "文件也是入参字段，请在下方列表选择「File (文件)」类型"
            : "文件也是返回字段，请在下方列表选择「File (文件)」类型"}
        </span>
      </div>

      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="font-medium text-foreground">
            {isInput ? "输入字段列表" : "输出字段列表"}
          </span>
          <span className="rounded px-1.5 py-0.5 font-mono text-[10.5px] tabular-nums text-foreground/65">
            {nonEmptyRows.length} 项
          </span>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            data-testid="batch-sample-import-toggle"
            onClick={() => {
              setShowSampleImport((v) => !v);
              setSampleError("");
            }}
            className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-foreground/15 px-2.5 py-1 text-[11px] text-foreground/65 transition-colors hover:bg-muted hover:text-foreground"
          >
            <Code2 className="size-3.5" />
            从 {format.toUpperCase()} 样例导入
          </button>
          <button
            type="button"
            data-testid="batch-add-file-row"
            onClick={() => addEmptyRow("file")}
            className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-foreground/15 px-2.5 py-1 text-[11px] text-foreground/65 transition-colors hover:bg-muted hover:text-foreground"
          >
            <Paperclip className="size-3.5" />
            添加文件字段
          </button>
          <button
            type="button"
            data-testid="batch-add-field-row"
            onClick={() => addEmptyRow("string")}
            className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-foreground/15 px-2.5 py-1 text-[11px] font-medium text-foreground transition-colors hover:bg-muted"
          >
            <Plus className="size-3.5" />
            添加字段
          </button>
        </div>
      </div>

      {/* Optional Sample Import Panel */}
      {showSampleImport && (
        <div className="space-y-2 rounded-xl border border-foreground/10 p-2.5">
          <textarea
            rows={4}
            data-testid="batch-sample-textarea"
            value={sampleText}
            onChange={(e) => setSampleText(e.target.value)}
            placeholder={
              format === "xml"
                ? `<${xmlRoot || defaultRoot}>\n  <order_id>ORD-2026001</order_id>\n  <amount>128000</amount>\n  <urgent>true</urgent>\n</${xmlRoot || defaultRoot}>`
                : '{\n  "order_id": "ORD-2026001",\n  "amount": 128000,\n  "urgent": true\n}'
            }
            className={`${transparentFieldClass} font-mono text-[11px]`}
          />
          {sampleError && <p className="text-[11px] text-destructive">{sampleError}</p>}
          <div className="flex items-center justify-end gap-1.5">
            <button
              type="button"
              onClick={() => setShowSampleImport(false)}
              className="cursor-pointer rounded-lg px-2.5 py-1 text-[11px] text-foreground/65 hover:bg-muted"
            >
              收起
            </button>
            <button
              type="button"
              data-testid="batch-sample-append-btn"
              onClick={() => handleImportSample(false)}
              className="cursor-pointer rounded-lg border border-foreground/15 px-2.5 py-1 text-[11px] font-medium hover:bg-muted"
            >
              解析并追加
            </button>
            <button
              type="button"
              data-testid="batch-sample-replace-btn"
              onClick={() => handleImportSample(true)}
              className="cursor-pointer rounded-lg border border-foreground/40 px-2.5 py-1 text-[11px] font-medium text-foreground hover:bg-muted"
            >
              解析并覆盖全部
            </button>
          </div>
        </div>
      )}

      {/* Multi-row Scrollable Table */}
      <div className="min-h-0 flex-1 overflow-y-auto rounded-xl border border-foreground/10 bg-inherit">
        <div className="sticky top-0 z-10 grid grid-cols-[minmax(120px,1.15fr)_minmax(110px,0.9fr)_44px_minmax(130px,1.25fr)_minmax(110px,1fr)_68px] gap-2 border-b border-foreground/10 bg-inherit px-2.5 py-1.5 text-[10.5px] font-medium text-foreground/65">
          <span>字段名 (Key)</span>
          <span>类型</span>
          <span className="text-center">必填</span>
          <span>{isInput ? "默认值（可选）" : "取值映射 ({{变量}})"}</span>
          <span>字段说明</span>
          <span className="text-right">操作</span>
        </div>

        <div className="divide-y divide-foreground/10">
          {rows.map((row, idx) => {
            const err = rowErrors[row.rowId];
            return (
              <div key={row.rowId} className="px-2.5 py-2" data-testid={`batch-field-row-${idx}`}>
                <div className="grid grid-cols-[minmax(120px,1.15fr)_minmax(110px,0.9fr)_44px_minmax(130px,1.25fr)_minmax(110px,1fr)_68px] items-center gap-2">
                  <input
                    type="text"
                    aria-label={`字段名 ${idx + 1}`}
                    data-testid={`batch-row-key-${idx}`}
                    placeholder={isInput ? "applicant_id" : "approved"}
                    value={row.key}
                    onChange={(e) => updateRow(row.rowId, { key: e.target.value })}
                    className={`${transparentFieldClass} h-7 py-0.5 font-mono text-[11px] ${err ? "border-destructive" : ""}`}
                  />
                  <SelectMenu
                    ariaLabel={`字段类型 ${idx + 1}`}
                    testId={`batch-row-type-${idx}`}
                    value={row.type}
                    onChange={(nextType) => updateRow(row.rowId, { type: nextType })}
                    options={typeOptions}
                    className="h-7 w-full rounded-lg border-foreground/15 bg-transparent px-2 text-[11px] font-normal shadow-none dark:border-foreground/15 dark:bg-transparent"
                  />
                  <div className="flex justify-center">
                    <input
                      type="checkbox"
                      aria-label={`字段必填 ${idx + 1}`}
                      checked={row.required}
                      onChange={(e) => updateRow(row.rowId, { required: e.target.checked })}
                      className="size-3.5 cursor-pointer accent-foreground"
                    />
                  </div>

                  {isInput ? (
                    row.type === "file" ? (
                      <div className="flex h-7 items-center gap-1.5 rounded-lg border border-dashed border-foreground/10 px-2 text-[11px] text-foreground/65">
                        <Paperclip className="size-3 shrink-0" />
                        <span className="truncate font-mono">{fileMode}</span>
                      </div>
                    ) : (
                      <input
                        type="text"
                        aria-label={`默认值 ${idx + 1}`}
                        placeholder={row.type === "boolean" ? "true / false" : "选填"}
                        value={row.defaultRaw}
                        onChange={(e) => updateRow(row.rowId, { defaultRaw: e.target.value })}
                        className={`${transparentFieldClass} h-7 py-0.5 font-mono text-[11px]`}
                      />
                    )
                  ) : (
                    <div className="relative flex items-center gap-1">
                      <input
                        type="text"
                        aria-label={`取值映射 ${idx + 1}`}
                        data-testid={`batch-row-template-${idx}`}
                        placeholder="{{nodes.xxx.output}}"
                        value={row.valueTemplate}
                        onChange={(e) => updateRow(row.rowId, { valueTemplate: e.target.value })}
                        className={`${transparentFieldClass} h-7 min-w-0 flex-1 py-0.5 font-mono text-[11px]`}
                      />
                      {variables.length > 0 && (
                        <button
                          type="button"
                          title="插入上游变量"
                          aria-label={`为第 ${idx + 1} 行插入上游变量`}
                          onClick={() => setVarPickerRowId((cur) => (cur === row.rowId ? null : row.rowId))}
                          className="inline-flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-lg border border-foreground/10 text-foreground/65 hover:bg-muted hover:text-foreground"
                        >
                          <Variable className="size-3.5" />
                        </button>
                      )}
                    </div>
                  )}

                  <input
                    type="text"
                    aria-label={`字段说明 ${idx + 1}`}
                    data-testid={`batch-row-desc-${idx}`}
                    placeholder="业务含义说明"
                    value={row.description}
                    onChange={(e) => updateRow(row.rowId, { description: e.target.value })}
                    className={`${transparentFieldClass} h-7 py-0.5 text-[11px]`}
                  />

                  <div className="flex items-center justify-end gap-0.5">
                    <button
                      type="button"
                      disabled={idx === 0}
                      aria-label="上移"
                      onClick={() => moveRow(idx, -1)}
                      className="inline-flex size-6 cursor-pointer items-center justify-center rounded text-foreground/65 hover:bg-muted hover:text-foreground disabled:opacity-30"
                    >
                      <ArrowUp className="size-3" />
                    </button>
                    <button
                      type="button"
                      disabled={idx === rows.length - 1}
                      aria-label="下移"
                      onClick={() => moveRow(idx, 1)}
                      className="inline-flex size-6 cursor-pointer items-center justify-center rounded text-foreground/65 hover:bg-muted hover:text-foreground disabled:opacity-30"
                    >
                      <ArrowDown className="size-3" />
                    </button>
                    <button
                      type="button"
                      aria-label={`删除第 ${idx + 1} 行`}
                      onClick={() => removeRow(row.rowId)}
                      className="inline-flex size-6 cursor-pointer items-center justify-center rounded text-foreground/65 hover:bg-muted hover:text-destructive"
                    >
                      <Trash2 className="size-3" />
                    </button>
                  </div>
                </div>

                {/* Inline variable picker drawer for Output rows */}
                {!isInput && varPickerRowId === row.rowId && groupedVariables.length > 0 && (
                  <div className="mt-2 rounded-lg border border-foreground/10 p-2">
                    <div className="mb-1.5 flex items-center justify-between text-[10.5px] text-foreground/65">
                      <span>点选上游变量插入到「{row.key || `第 ${idx + 1} 行`}」</span>
                      <button
                        type="button"
                        onClick={() => setVarPickerRowId(null)}
                        className="cursor-pointer text-foreground/70 hover:text-foreground"
                      >
                        关闭
                      </button>
                    </div>
                    <div className="max-h-36 space-y-1.5 overflow-y-auto">
                      {groupedVariables.map(([group, vars]) => (
                        <div key={group} className="space-y-1">
                          <div className="text-[10px] font-medium text-foreground/65">{group}</div>
                          <div className="flex flex-wrap gap-1">
                            {vars.map((v) => (
                              <button
                                key={v.path}
                                type="button"
                                onClick={() => {
                                  updateRow(row.rowId, { valueTemplate: `{{${v.path}}}` });
                                  setVarPickerRowId(null);
                                }}
                                className="cursor-pointer rounded-md border border-foreground/10 px-1.5 py-0.5 font-mono text-[10px] text-foreground hover:bg-muted"
                              >
                                {v.label} <span className="text-foreground/65">({v.path})</span>
                              </button>
                            ))}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {err && <p className="mt-1 text-[10.5px] text-destructive">{err}</p>}
              </div>
            );
          })}
        </div>
      </div>

      {/* Contextual File Field Transfer Settings (shown only when File fields exist in the table) */}
      {hasFileSettings && (
        <div
          data-testid="batch-file-transfer-settings"
          className="space-y-2 rounded-xl border border-foreground/10 p-3"
        >
          <div className="flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-foreground">
              <Paperclip className="size-3.5 text-foreground/65" />
              文件字段传输方式
            </span>
            <span className="font-mono text-[10.5px] tabular-nums text-foreground/65">
              适用于列表中 {fileFieldRows.length} 个 File 字段
            </span>
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <div className="space-y-1">
              <span className="block text-[10.5px] text-foreground/65">传输协议</span>
              <SelectMenu
                ariaLabel="文件传输方式"
                testId="batch-file-mode-select"
                value={fileMode}
                onChange={(v) => setFileMode(v as WorkflowFileTransferMode)}
                options={isInput ? INPUT_FILE_MODE_OPTIONS : OUTPUT_FILE_MODE_OPTIONS}
                className="h-7 w-full rounded-lg border-foreground/15 bg-transparent px-2 text-[11px] font-normal shadow-none dark:border-foreground/15 dark:bg-transparent"
              />
            </div>
            <label className="space-y-1">
              <span className="block text-[10.5px] text-foreground/65">最大文件数（1–20）</span>
              <input
                type="number"
                min={1}
                max={20}
                value={maxFiles}
                onChange={(e) => setMaxFiles(Number(e.target.value) || 5)}
                className={`${transparentFieldClass} h-7 py-0.5 font-mono text-[11px]`}
              />
            </label>
            {isInput ? (
              <label className="space-y-1">
                <span className="block text-[10.5px] text-foreground/65">允许后缀（留空不限）</span>
                <input
                  type="text"
                  placeholder="例如：pdf, docx, xlsx"
                  value={acceptedExts}
                  onChange={(e) => setAcceptedExts(e.target.value)}
                  className={`${transparentFieldClass} h-7 py-0.5 font-mono text-[11px]`}
                />
              </label>
            ) : (
              <label className="space-y-1">
                <span className="block text-[10.5px] text-foreground/65">附件来源模板（留空继承上游成果）</span>
                <input
                  type="text"
                  placeholder="{{nodes.xxx.artifact_ids}}"
                  value={outputFileSourcesRaw}
                  onChange={(e) => setOutputFileSourcesRaw(e.target.value)}
                  className={`${transparentFieldClass} h-7 py-0.5 font-mono text-[11px]`}
                />
              </label>
            )}
          </div>
        </div>
      )}

      {/* Footer */}
      {submitError && (
        <p role="alert" className="text-[11px] font-medium text-destructive">
          {submitError}
        </p>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-foreground/10 pt-3">
        <div className="text-[11px] tabular-nums text-foreground/65">
          共 {nonEmptyRows.length} 个字段
          {nonEmptyFileCount > 0 ? `（含 ${nonEmptyFileCount} 个文件字段 · ${fileMode}）` : ""} · {format.toUpperCase()}
          {format === "xml" ? ` <${xmlRoot || defaultRoot}>` : ""}
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={dismiss}
            className="cursor-pointer rounded-lg border border-foreground/15 px-3 py-1.5 text-xs text-foreground/65 hover:bg-muted hover:text-foreground"
          >
            取消
          </button>
          <button
            type="submit"
            data-testid="batch-fields-confirm-btn"
            className="cursor-pointer rounded-lg border border-foreground/40 px-3.5 py-1.5 text-xs font-medium text-foreground hover:bg-muted"
          >
            确认保存（{nonEmptyRows.length} 个字段）
          </button>
        </div>
      </div>
    </form>
  );
}
