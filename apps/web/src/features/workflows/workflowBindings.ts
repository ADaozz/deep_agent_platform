import type { WorkflowDSL, WorkflowNodeSpec, WorkflowNodeType } from "@/lib/api";
import { appendTo, buildTopology, upstreamIds, type WorkflowTopology } from "./workflowTopology";

export interface WorkflowVariable {
  path: string;
  label: string;
  group: string;
  kind: string;
}

export const SYSTEM_WORKFLOW_VARIABLES: Array<{
  path: string;
  key: string;
  typeLabel: string;
  kind: string;
  description: string;
}> = [
  { path: "sys.user_id", key: "user_id", typeLabel: "String", kind: "string", description: "用户 ID" },
  { path: "sys.app_id", key: "app_id", typeLabel: "String", kind: "string", description: "应用 ID" },
  { path: "sys.workflow_id", key: "workflow_id", typeLabel: "String", kind: "string", description: "工作流 ID" },
  { path: "sys.workflow_run_id", key: "workflow_run_id", typeLabel: "String", kind: "string", description: "工作流运行 ID" },
  { path: "sys.timestamp", key: "timestamp", typeLabel: "Number", kind: "number", description: "应用开始运行的时间戳" },
];

export function variablesFor(dsl: WorkflowDSL, current: string, graph = buildTopology(dsl)): WorkflowVariable[] {
  const upstream = upstreamIds(dsl, current, graph);
  const inputNodeIds = graph.inputs.map((n) => n.id);
  const canReadInputs =
    inputNodeIds.length === 0 ||
    inputNodeIds.includes(current) ||
    inputNodeIds.some((id) => upstream.has(id));
  const options: WorkflowVariable[] = [];
  if (canReadInputs) {
    for (const [name, spec] of Object.entries(dsl.inputs ?? {})) {
      if (!/^[a-zA-Z0-9-][a-zA-Z0-9_-]*$/.test(name)) continue;
      options.push({ path: "inputs." + name, label: name, group: "工作流输入", kind: spec.type ?? "string" });
    }
  }
  for (const [name, spec] of Object.entries(dsl.state_schema ?? {})) {
    if (!/^[a-zA-Z0-9-][a-zA-Z0-9_-]*$/.test(name)) continue;
    options.push({ path: "state." + name, label: name, group: "共享状态", kind: spec.type ?? "string" });
  }
  for (const envVar of dsl.env_vars ?? []) {
    if (!envVar.name?.trim()) continue;
    options.push({
      path: `env.${envVar.name.trim()}`,
      label: envVar.name.trim(),
      group: "环境变量",
      kind: envVar.value_type === "number" ? "number" : envVar.value_type,
    });
  }
  for (const sysVar of SYSTEM_WORKFLOW_VARIABLES) {
    options.push({
      path: sysVar.path,
      label: sysVar.key,
      group: "系统变量",
      kind: sysVar.kind,
    });
  }
  if (dsl.edges.some((e) => e.edge_kind === "loop_back")) {
    options.push({ path: "loop.iteration", label: "当前循环轮次", group: "循环上下文", kind: "number" });
  }
  const hasUpstreamApproval = dsl.nodes.some((n) => n.type === "human_review" && upstream.has(n.id));
  if (hasUpstreamApproval) {
    const addApproval = (name: string, label: string, kind = "string") =>
      options.push({ path: `approval.${name}`, label, group: "审批汇总（自动）", kind });
    addApproval("final_decision", "最终结论 (APPROVED / REJECTED)", "string");
    addApproval("approved", "是否全部通过", "boolean");
    addApproval("approval_level", "完成审批层级", "string");
    addApproval("completed_stages", "已审批环节数", "number");
    addApproval("audit_trail", "完整审批记录列表", "json");
    addApproval("rejected_stage", "驳回环节名称", "string");
    addApproval("rejected_reason", "驳回原因", "string");
    addApproval("summary", "审批总结说明", "string");
  }
  for (const node of dsl.nodes) {
    if (!upstream.has(node.id)) continue;
    const add = (name: string, label: string, kind = "string") =>
      options.push({ path: `nodes.${node.id}.${name}`, label, kind, group: node.title || node.id });
    add("output", "输出文本");
    if (
      (node.type === "code" || (node.type === "llm" && node.response_format === "json_schema")) &&
      node.output_schema
    ) {
      for (const [fieldName, fspec] of Object.entries(node.output_schema)) {
        add(fieldName, fspec.description || fieldName, fspec.type === "array" || fspec.type === "object" ? "json" : (fspec.type ?? "string"));
      }
    }
    if (node.type === "knowledge") {
      add("count", "命中数量", "number");
      add("hits", "检索结果", "json");
    }
    if (node.type === "file_parse") {
      add("text", "解析文本");
      add("filename", "文件名");
      add("format", "文件格式");
      add("headers", "表头列表", "json");
      add("rows", "表格行数据", "json");
      add("tables", "全部表格", "json");
      add("sheets", "全部工作表", "json");
      add("row_count", "数据行数", "number");
    }
    if (node.type === "condition") {
      add("matched", "条件结果", "boolean");
      add("branch", "命中分支");
    }
    if (node.type === "human_review") {
      add("approved", "是否通过", "boolean");
      add("decision", "审核结果 (approved/rejected/skipped)");
      add("action", "操作动作");
      add("reason", "审核/拒绝原因");
      add("comment", "审批意见");
      add("attachments", "回传附件列表", "json");
      add("attachment_ids", "回传附件 ID", "json");
      for (const field of node.review_fields ?? []) {
        const key = field.key ?? field.name ?? field.id;
        if (typeof key === "string") add("values." + key, String(field.label ?? key), String(field.type ?? "string"));
      }
    }
    if (node.type === "subworkflow") {
      add("sub_run_id", "子流程运行 ID");
      add("status", "子流程状态");
      add("outputs", "子流程全部节点输出", "json");
      add("state", "子流程共享状态", "json");
    }
    if (node.type === "tool") add("result", "工具结果", "json");
    if (node.type === "http_request") {
      add("text", "解析正文文本");
      add("status_code", "HTTP 状态码", "number");
      add("title", "网页标题");
      add("url", "请求地址");
      add("headers", "响应头", "json");
      add("warnings", "诊断提示", "json");
    }
    if (node.type === "output") add("file_id", "文件 ID");
    add("data", "结构化数据", "json");
    add("artifact_ids", "成果文件", "json");
  }
  return options;
}

const TEMPLATE_REF_RE = /\{\{\s*([a-zA-Z_][a-zA-Z0-9_.-]*)\s*\}\}/g;
const EXPR_REF_RE = /\b((?:inputs|state|loop|approval)\.[a-zA-Z_][a-zA-Z0-9_.-]*|nodes\.[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)+)\b/g;

function matches(text: string | null | undefined, pattern: RegExp): string[] {
  if (!text) return [];
  return [...new Set(Array.from(text.matchAll(pattern), m => m[1]))];
}

export function extractTemplateRefs(text?: string | null) {
  return matches(text, TEMPLATE_REF_RE);
}

export function extractExpressionRefs(expr?: string | null) {
  return matches(expr, EXPR_REF_RE);
}

/** Light static extraction of inputs/nodes/state reads inside Python `def main(inputs, nodes, state):` code. */
export function extractCodeRefs(code?: string | null): string[] {
  if (!code) return [];
  const found: string[] = [];
  const add = (p: string) => {
    if (!found.includes(p)) found.push(p);
  };
  for (const m of code.matchAll(/\binputs(?:\.get\(\s*["']([a-zA-Z0-9_-]+)["']|\[\s*["']([a-zA-Z0-9_-]+)["']\s*\])/g)) {
    const key = m[1] || m[2];
    if (key) add(`inputs.${key}`);
  }
  for (const m of code.matchAll(/\bstate(?:\.get\(\s*["']([a-zA-Z0-9_-]+)["']|\[\s*["']([a-zA-Z0-9_-]+)["']\s*\])/g)) {
    const key = m[1] || m[2];
    if (key) add(`state.${key}`);
  }
  for (const m of code.matchAll(
    /\bnodes(?:\.get\(\s*["']([a-zA-Z0-9_-]+)["']|\[\s*["']([a-zA-Z0-9_-]+)["']\s*\])(?:\s*(?:\)\s*or\s*\{\s*\}\s*\)|\)?)?\s*(?:\.get\(\s*["']([a-zA-Z0-9_-]+)["']|\[\s*["']([a-zA-Z0-9_-]+)["']\s*\]))?/g,
  )) {
    const nid = m[1] || m[2];
    const fld = m[3] || m[4] || "output";
    if (nid) add(`nodes.${nid}.${fld}`);
  }
  return found;
}

/** Statically infer dictionary keys returned by a Python code node for concise output previews. */
export function extractCodeReturnKeys(code?: string | null): string[] {
  if (!code) return [];
  const idx = code.lastIndexOf("return");
  if (idx === -1) return [];
  const slice = code.slice(idx);
  const braceStart = slice.indexOf("{");
  const braceEnd = slice.lastIndexOf("}");
  if (braceStart === -1 || braceEnd <= braceStart) return [];
  const body = slice.slice(braceStart + 1, braceEnd);
  const keys: string[] = [];
  for (const m of body.matchAll(/["']([a-zA-Z_][a-zA-Z0-9_-]*)["']\s*:/g)) {
    if (m[1] && !keys.includes(m[1])) keys.push(m[1]);
  }
  return keys;
}

export interface VariableBinding {
  paramName?: string;
  path: string;
  sourceKind: "input" | "node" | "state" | "loop" | "approval";
  sourceNodeId?: string;
  sourceNodeTitle: string;
  fieldPath: string;
  displaySource: string;
}

export function resolveVariableBinding(
  dsl: WorkflowDSL, rawPath: string, paramName?: string, graph: WorkflowTopology = buildTopology(dsl),
): VariableBinding | null {
  const path = rawPath.trim();
  const match = /^(inputs|state|loop|approval|nodes)\.(.+)$/.exec(path);
  if (!match) return null;
  const [, scope, rest] = match;
  if (scope === "state" || scope === "loop" || scope === "approval") {
    return {
      paramName, path, sourceKind: scope, fieldPath: rest,
      sourceNodeTitle: scope === "state" ? "共享状态" : scope === "approval" ? "审批汇总" : "循环",
      displaySource: scope === "approval" ? `审批汇总.${rest}` : path,
    };
  }
  const input = scope === "inputs";
  const dot = rest.indexOf(".");
  if (!input && dot < 1) return null;
  const sourceNodeId = input ? graph.inputs[0]?.id : rest.slice(0, dot);
  const fieldPath = input ? rest : rest.slice(dot + 1);
  const sourceNodeTitle = graph.byId.get(sourceNodeId ?? "")?.title || (input ? "输入" : rest.slice(0, dot));
  return {
    paramName, path, sourceKind: input ? "input" : "node", sourceNodeId,
    sourceNodeTitle, fieldPath, displaySource: `${sourceNodeTitle}.${fieldPath}`,
  };
}

export function nodeInputBindings(dsl: WorkflowDSL, node: WorkflowNodeSpec, graph: WorkflowTopology = buildTopology(dsl)): VariableBinding[] {
  const bindings: VariableBinding[] = [];
  const seen = new Set<string>();
  const push = (path: string, paramName?: string) => {
    const resolved = resolveVariableBinding(dsl, path, paramName, graph);
    if (!resolved) return;
    const key = `${paramName ?? ""}|${resolved.path}`;
    if (seen.has(key)) return;
    seen.add(key);
    bindings.push(resolved);
  };

  for (const [k, v] of Object.entries(node.input_mapping ?? {})) {
    const refs = extractTemplateRefs(String(v ?? ""));
    for (const ref of refs) push(ref, k);
  }
  if (node.type === "llm") {
    for (const ref of extractTemplateRefs(node.system_prompt)) push(ref, "system");
    for (const ref of extractTemplateRefs(node.instruction)) push(ref, "prompt");
  } else if (node.type === "knowledge") {
    for (const ref of extractTemplateRefs(node.query || node.instruction)) push(ref, "query");
  } else if (node.type === "file_parse") {
    for (const ref of extractTemplateRefs(node.file_source)) push(ref, "file");
  } else if (node.type === "tool") {
    for (const [k, v] of Object.entries(node.tool_args ?? {})) {
      const refs = extractTemplateRefs(typeof v === "string" ? v : JSON.stringify(v));
      for (const ref of refs) push(ref, k);
    }
  } else if (node.type === "http_request") {
    for (const ref of extractTemplateRefs(node.http_url)) push(ref, "url");
    for (const [k, v] of Object.entries(node.http_query_params ?? {})) {
      for (const ref of extractTemplateRefs(typeof v === "string" ? v : JSON.stringify(v))) push(ref, k);
    }
    for (const [k, v] of Object.entries(node.http_headers ?? {})) {
      for (const ref of extractTemplateRefs(String(v ?? ""))) push(ref, k);
    }
    if (node.http_body !== undefined && node.http_body !== null) {
      const rawBody = typeof node.http_body === "string" ? node.http_body : JSON.stringify(node.http_body);
      for (const ref of extractTemplateRefs(rawBody)) push(ref, "body");
    }
  } else if (node.type === "code") {
    for (const ref of extractCodeRefs(node.code)) push(ref);
  } else if (node.type === "condition") {
    if (node.cases && node.cases.length > 0) {
      for (const c of node.cases) {
        for (const ref of extractExpressionRefs(c.expression)) push(ref, c.label || c.id);
      }
    } else if (node.expression) {
      for (const ref of extractExpressionRefs(node.expression)) push(ref, "IF");
    }
  } else if (node.type === "human_review") {
    for (const ref of extractTemplateRefs(node.review_prompt)) push(ref, "审批说明");
    for (const src of node.review_attachment_sources ?? []) {
      for (const ref of extractTemplateRefs(src)) push(ref, "审核附件");
    }
    for (const ch of node.notify_channels ?? []) {
      for (const ref of extractTemplateRefs(ch.title_template)) push(ref, ch.label || "通知标题");
      for (const ref of extractTemplateRefs(ch.message_template)) push(ref, ch.label || "通知正文");
      for (const [k, v] of Object.entries(ch.tool_args ?? {})) {
        for (const ref of extractTemplateRefs(typeof v === "string" ? v : JSON.stringify(v))) push(ref, k);
      }
    }
  } else if (node.type === "output") {
    for (const ref of extractTemplateRefs(node.instruction)) push(ref, "输出内容");
    for (const [fname, fspec] of Object.entries(node.output_fields ?? {})) {
      for (const ref of extractTemplateRefs(fspec.value_template)) push(ref, fname);
    }
    for (const src of node.output_file_sources ?? []) {
      for (const ref of extractTemplateRefs(src)) push(ref, "输出文件");
    }
  }
  return bindings;
}

export interface NodeOutputField {
  name: string;
  type: string;
  desc: string;
  required?: boolean;
}

const SHORT_TYPE_LABELS: Record<string, string> = {
  string: "String",
  number: "Number",
  boolean: "Boolean",
  array: "Array",
  list: "Array",
  object: "Object",
  json: "Object",
  file: "File",
};

export function shortTypeLabel(raw?: string | null): string {
  if (!raw) return "String";
  return SHORT_TYPE_LABELS[raw.toLowerCase()] ?? raw;
}

export function nodeOutputFields(dsl: WorkflowDSL, spec: WorkflowNodeSpec): NodeOutputField[] {
  if (spec.type === "input") {
    return Object.entries(dsl.inputs ?? {}).map(([name, field]) => ({
      name,
      type: shortTypeLabel(field.type),
      desc: field.description || "工作流输入参数",
      required: Boolean(field.required),
    }));
  }
  if (spec.type === "llm") {
    if (spec.response_format === "json_schema" && spec.output_schema && Object.keys(spec.output_schema).length > 0) {
      return Object.entries(spec.output_schema).map(([fname, fspec]) => ({
        name: fname,
        type: shortTypeLabel(fspec.type),
        desc: fspec.description || "结构化输出字段",
        required: fspec.required !== false,
      }));
    }
    return [{ name: "output", type: "String", desc: "模型生成文本" }];
  }
  if (spec.type === "code") {
    if (spec.output_schema && Object.keys(spec.output_schema).length > 0) {
      return Object.entries(spec.output_schema).map(([fname, fspec]) => ({
        name: fname,
        type: shortTypeLabel(fspec.type),
        desc: fspec.description || "代码返回字段",
        required: fspec.required !== false,
      }));
    }
    const keys = extractCodeReturnKeys(spec.code);
    if (keys.length > 0) {
      return keys.map((k) => ({ name: k, type: "Any", desc: "代码返回字段" }));
    }
    return [
      { name: "output", type: "String", desc: "代码输出" },
      { name: "data", type: "Object", desc: "返回字典" },
    ];
  }
  if (spec.type === "knowledge") {
    return [
      { name: "output", type: "String", desc: "命中知识片段" },
      { name: "count", type: "Number", desc: "命中条数" },
      { name: "hits", type: "Array", desc: "检索命中列表" },
    ];
  }
  if (spec.type === "file_parse") {
    return [
      { name: "text", type: "String", desc: "解析文本摘要" },
      { name: "tables", type: "Array", desc: "结构化表格列表" },
      { name: "sheets", type: "Array", desc: "工作表 / 模板结构" },
      { name: "rows", type: "Array", desc: "主表行数据" },
      { name: "row_count", type: "Number", desc: "数据行数" },
    ];
  }
  if (spec.type === "tool") {
    return [
      { name: "result", type: "Object", desc: "工具返回结果" },
      { name: "output", type: "String", desc: "结果文本" },
    ];
  }
  if (spec.type === "http_request") {
    return [
      { name: "text", type: "String", desc: "提取后的文本/JSON 摘要" },
      { name: "data", type: "Object", desc: "结构化 JSON 或元数据" },
      { name: "status_code", type: "Number", desc: "HTTP 状态码" },
      { name: "title", type: "String", desc: "网页标题" },
      { name: "url", type: "String", desc: "实际请求地址" },
    ];
  }
  if (spec.type === "condition") {
    return [
      { name: "branch", type: "String", desc: "命中分支" },
      { name: "matched", type: "Boolean", desc: "是否命中" },
    ];
  }
  if (spec.type === "human_review") {
    const base: NodeOutputField[] = [
      { name: "approved", type: "Boolean", desc: "是否通过" },
      { name: "decision", type: "String", desc: "approved / rejected / skipped" },
      { name: "reason", type: "String", desc: "审核或拒绝原因" },
      { name: "attachment_ids", type: "Array", desc: "回传附件 ID 列表" },
    ];
    for (const f of spec.review_fields ?? []) {
      const key = String(f.key ?? f.name ?? f.id ?? "");
      if (key) base.push({ name: `values.${key}`, type: shortTypeLabel(String(f.type ?? "string")), desc: String(f.label ?? key) });
    }
    return base;
  }
  if (spec.type === "subworkflow") {
    return [
      { name: "output", type: "String", desc: "子工作流主输出" },
      { name: "outputs", type: "Object", desc: "子工作流全部节点结果" },
      { name: "sub_run_id", type: "String", desc: "子运行 ID" },
      { name: "artifact_ids", type: "Array", desc: "子流程成果附件" },
    ];
  }
  if (spec.type === "output") {
    const structured = Object.entries(spec.output_fields ?? {});
    if (structured.length > 0) {
      return structured.map(([fname, fspec]) => ({
        name: fname,
        type: shortTypeLabel(fspec.type),
        desc: fspec.description || "结构化响应字段",
        required: fspec.required !== false,
      }));
    }
    return [
      { name: "output", type: "String", desc: "最终输出文本" },
      ...(spec.artifact_type && spec.artifact_type !== "text"
        ? [{ name: "file_id", type: "File", desc: "生成的文件 ID" }]
        : []),
    ];
  }
  if (spec.type === "merge") {
    return [
      { name: "output", type: "String", desc: "汇总后文本" },
      { name: "data", type: "Object", desc: "各分支结果字典" },
    ];
  }
  return [{ name: "output", type: "String", desc: "节点输出" }];
}

export interface OutputConsumer {
  fieldName: string;
  targetNodeId: string;
  targetNodeTitle: string;
  targetNodeType: WorkflowNodeType;
  paramName?: string;
}


/** One immutable draft owns one set of relations. It is safe to discard with the draft. */
export function buildWorkflowGraph(dsl: WorkflowDSL) {
  const topology = buildTopology(dsl);
  const bindings = new Map<string, VariableBinding[]>();
  const outputs = new Map<string, NodeOutputField[]>();
  const consumers = new Map<string, OutputConsumer[]>();
  const byField = new Map<string, Map<string, OutputConsumer[]>>();
  for (const node of dsl.nodes) {
    consumers.set(node.id, []);
    byField.set(node.id, new Map());
    outputs.set(node.id, nodeOutputFields(dsl, node));
  }
  for (const node of dsl.nodes) {
    const inputs = nodeInputBindings(dsl, node, topology);
    bindings.set(node.id, inputs);
    const seen = new Set<string>();
    const roots = new Set<string>();
    for (const { sourceNodeId, fieldPath, paramName } of inputs) {
      if (!sourceNodeId || sourceNodeId === node.id || !consumers.has(sourceNodeId)) continue;
      const key = sourceNodeId + "." + fieldPath;
      if (seen.has(key)) continue;
      seen.add(key);
      const consumer = {
        fieldName: fieldPath, targetNodeId: node.id, targetNodeTitle: node.title || node.id,
        targetNodeType: node.type, paramName,
      };
      consumers.get(sourceNodeId)!.push(consumer);
      const root = fieldPath.split(".", 1)[0];
      const groupKey = sourceNodeId + "." + root;
      if (!roots.has(groupKey)) appendTo(byField.get(sourceNodeId)!, root, consumer);
      roots.add(groupKey);
    }
  }
  return { ...topology, bindings, outputs, consumers, byField };
}

export type WorkflowGraph = ReturnType<typeof buildWorkflowGraph>;

export function nodeOutputConsumers(dsl: WorkflowDSL, sourceNodeId: string, graph = buildWorkflowGraph(dsl)) {
  return graph.consumers.get(sourceNodeId) ?? [];
}

/** Human-readable concise expression preview for a condition CASE inside node cards. */
export function formatConditionPreview(dsl: WorkflowDSL, expr?: string | null, graph = buildTopology(dsl)): string {
  const raw = (expr ?? "").trim();
  if (!raw) return "未配置条件";
  const inputTitle = graph.inputs[0]?.title || "输入";
  return raw
    .replace(/\binputs\.([a-zA-Z0-9_-]+)/g, `${inputTitle}.$1`)
    .replace(/\bnodes\.([a-zA-Z0-9_-]+)\.([a-zA-Z0-9_.-]+)/g, (_, nid: string, field: string) => `${graph.byId.get(nid)?.title || nid}.${field}`)
    .replace(/\s+and\s+/g, " 且 ")
    .replace(/\s+or\s+/g, " 或 ");
}
