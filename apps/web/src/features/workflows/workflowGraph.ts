import type {
  WorkflowDSL,
  WorkflowEdgeKind,
  WorkflowEdgeSpec,
  WorkflowNodeRunItem,
  WorkflowNodeSpec,
  WorkflowNodeType,
} from "@/lib/api";

export const nodeLabels: Record<WorkflowNodeType, string> = {
  input: "输入",
  file_parse: "文件解析",
  llm: "LLM",
  code: "代码 / 校验",
  knowledge: "知识检索",
  tool: "工具",
  condition: "条件分支",
  human_review: "人工确认",
  output: "成果输出",
  parallel: "并行",
  merge: "按来源汇总",
};

export const nodeDescriptions = {
  file_parse: "确定性解析 Excel / PDF / Word / PPT / CSV 等文档为结构化数据",
  llm: "调用大模型推理、生成文本或结构化 JSON",
  code: "确定性 Python 脚本，用于数据转换与规则校验",
  knowledge: "从知识库检索相关内容",
  tool: "调用个人或组织已授权的连接器工具",
  condition: "根据单路或多路条件走不同路径",
  human_review: "请求审批或填写结构化澄清表单",
  output: "整理结果或生成 HTML / Word / Excel / PPT 交付文件",
  input: "定义运行时输入参数",
};

export type NewNodeType = keyof typeof nodeDescriptions;
export type Branch = string;
export const branchLabels: Record<string, string> = { true: "满足", false: "否则", else: "否则" };

export function branchOf(label?: string | null): Branch | undefined {
  if (label == null) return undefined;
  const clean = label.trim();
  if (!clean) return undefined;
  const lower = clean.toLowerCase();
  if (["true", "yes", "1", "match"].includes(lower)) return "true";
  if (["false", "no", "0"].includes(lower)) return "false";
  if (lower === "else") return "else";
  return clean;
}

export interface ConditionBranchPort {
  id: string;
  label: string;
  isElse: boolean;
}

export function conditionBranchesOf(node: WorkflowNodeSpec): ConditionBranchPort[] {
  if (node.cases && node.cases.length > 0) {
    return [
      ...node.cases.map((c, idx) => ({
        id: c.id,
        label: c.label?.trim() || (idx === 0 ? "IF" : `ELIF ${idx}`),
        isElse: false,
      })),
      { id: "else", label: "否则", isElse: true },
    ];
  }
  return [
    { id: "true", label: "满足", isElse: false },
    { id: "false", label: "否则", isElse: true },
  ];
}

export function branchLabelFor(node: WorkflowNodeSpec | undefined, rawLabel?: string | null): string | undefined {
  const b = branchOf(rawLabel);
  if (!b) return undefined;
  if (node?.type === "condition" && node.cases?.length) {
    const matched = node.cases.find((c) => c.id === b);
    if (matched) return matched.label?.trim() || matched.id;
    if (b === "else" || b === "false") return "否则";
  }
  return branchLabels[b] ?? b;
}

export function availableTypes(dsl: WorkflowDSL, attached = false) {
  return (Object.keys(nodeDescriptions) as NewNodeType[]).filter(
    (type) => type !== "input" || (!attached && !dsl.nodes.some((n) => n.type === "input")),
  );
}

/**
 * Forward DAG ancestor set (ignores explicit `loop_back` edges so topological scope stays acyclic).
 */
export function upstreamIds(dsl: WorkflowDSL, id: string) {
  const ids = new Set<string>();
  const stack = [id];
  while (stack.length) {
    const current = stack.pop();
    for (const edge of dsl.edges) {
      if (edge.edge_kind === "loop_back") continue;
      if (edge.target !== current || ids.has(edge.source) || edge.source === id) continue;
      ids.add(edge.source);
      stack.push(edge.source);
    }
  }
  return ids;
}

export function canConnect(
  dsl: WorkflowDSL,
  source: string,
  target: string,
  branch?: Branch,
  edgeKind: WorkflowEdgeKind = "normal",
) {
  const from = dsl.nodes.find((node) => node.id === source);
  const to = dsl.nodes.find((node) => node.id === target);
  if (!from || !to || source === target || to.type === "input") return false;
  const isAncestor = upstreamIds(dsl, source).has(target);
  if (edgeKind === "loop_back") {
    if (!isAncestor) return false;
  } else if (isAncestor) {
    return false;
  }
  if (from.type === "condition" ? !branch : Boolean(branch)) return false;
  return !dsl.edges.some(
    (e) =>
      e.source === source &&
      e.target === target &&
      (e.edge_kind ?? "normal") === edgeKind &&
      (!branch || !e.condition_label || branchOf(e.condition_label) === branch),
  );
}

function makeEdge(
  source: string,
  target: string,
  branch?: Branch,
  opts?: { edge_kind?: WorkflowEdgeKind; max_iterations?: number; stagnation_key?: string | null },
): WorkflowEdgeSpec {
  return {
    source,
    target,
    ...(branch ? { condition_label: branch } : {}),
    ...(opts?.edge_kind === "loop_back"
      ? {
          edge_kind: "loop_back",
          max_iterations: opts.max_iterations ?? 3,
          ...(opts.stagnation_key ? { stagnation_key: opts.stagnation_key } : {}),
        }
      : {}),
  };
}

export function connectSteps(
  dsl: WorkflowDSL,
  source: string,
  target: string,
  branch?: Branch,
  opts?: { edge_kind?: WorkflowEdgeKind; max_iterations?: number; stagnation_key?: string | null },
): WorkflowDSL {
  const kind: WorkflowEdgeKind = opts?.edge_kind ?? "normal";
  if (!canConnect(dsl, source, target, branch, kind)) return dsl;
  return { ...dsl, edges: [...dsl.edges, makeEdge(source, target, branch, opts)] };
}

export function removeEdge(dsl: WorkflowDSL, index: number): WorkflowDSL {
  return { ...dsl, edges: dsl.edges.filter((_, i) => i !== index) };
}

export type Point = { x: number; y: number };
export type StepLocation = { source?: string; branch?: Branch; edgeIndex?: number; position?: Point };
export const fallbackPosition = (index: number) => ({ x: 40 + index * 330, y: 120 });

function place(nodes: WorkflowNodeSpec[], desired: Point) {
  const position = { x: Math.round(desired.x), y: Math.round(desired.y) };
  while (
    nodes.some((node, i) => {
      const p = node.position ?? fallbackPosition(i);
      return Math.abs(p.x - position.x) < 285 && Math.abs(p.y - position.y) < 120;
    })
  ) {
    position.y += 150;
  }
  return position;
}

// Move just the target column and the columns to its right to make space for an insertion.
function makeRoom(nodes: WorkflowNodeSpec[], target: string) {
  const index = nodes.findIndex((node) => node.id === target);
  const position = nodes[index].position ?? fallbackPosition(index);
  return {
    position,
    nodes: nodes.map((node, i) => {
      const p = node.position ?? fallbackPosition(i);
      return { ...node, position: p.x >= position.x ? { ...p, x: p.x + 330 } : p };
    }),
  };
}

const DEFAULT_CODE_TEMPLATE = `def main(inputs, nodes, state):
    """返回字典字段将自动暴露给下游节点与条件分支使用。"""
    return {
        "valid": True,
        "output": "",
        "error_signature": "",
    }
`;

export function addStep(dsl: WorkflowDSL, request: StepLocation & { type: NewNodeType; id: string }): WorkflowDSL {
  const { type, id, edgeIndex, branch } = request;
  const selectedEdge = edgeIndex === undefined ? undefined : dsl.edges[edgeIndex];
  const source = selectedEdge?.source ?? request.source;
  const sourceIndex = dsl.nodes.findIndex((node) => node.id === source);
  const parent = dsl.nodes[sourceIndex];
  if (
    dsl.nodes.some((node) => node.id === id) ||
    (source && !parent) ||
    (edgeIndex !== undefined && !selectedEdge) ||
    !availableTypes(dsl, !!source).includes(type)
  ) {
    return dsl;
  }
  const parentPos = parent?.position ?? fallbackPosition(sourceIndex);
  const room = selectedEdge && selectedEdge.edge_kind !== "loop_back" ? makeRoom(dsl.nodes, selectedEdge.target) : null;
  const nodes = room?.nodes ?? dsl.nodes;
  const desired =
    room?.position ??
    request.position ??
    (parent
      ? { x: parentPos.x + 300, y: parentPos.y + (branch === "false" || branch === "else" ? 120 : 0) }
      : { x: Math.max(...nodes.map((n, i) => (n.position ?? fallbackPosition(i)).x)) + 300, y: 120 });
  const count = nodes.filter((n) => n.type === type).length;
  const node: WorkflowNodeSpec = {
    id,
    type,
    title: nodeLabels[type] + (count ? ` ${count + 1}` : ""),
    position: place(nodes, desired),
    ...(type === "llm" ? { instruction: "", response_format: "text" as const } : {}),
    ...(type === "file_parse" ? { file_source: "", parse_mode: "auto" as const } : {}),
    ...(type === "code" ? { code: DEFAULT_CODE_TEMPLATE, code_language: "python" as const } : {}),
    ...(type === "output" ? { artifact_type: "markdown" } : {}),
    ...(type === "human_review" ? { review_prompt: "请确认是否继续" } : {}),
  };
  let edges = dsl.edges;
  if (selectedEdge) {
    edges = dsl.edges.flatMap((e, i) =>
      i === edgeIndex ? [{ ...e, target: id }, makeEdge(id, e.target, type === "condition" ? "true" : undefined)] : [e],
    );
  } else if (source) {
    const defaultBranch =
      parent.type === "condition" ? (branch ?? conditionBranchesOf(parent)[0]?.id ?? "true") : undefined;
    edges = [...edges, makeEdge(source, id, defaultBranch)];
  }
  return { ...dsl, nodes: [...nodes, node], edges };
}

export function groupInputs(dsl: WorkflowDSL, target: string, id: string): WorkflowDSL {
  if (
    dsl.edges.filter((e) => e.target === target && e.edge_kind !== "loop_back").length < 2 ||
    dsl.nodes.some((n) => n.id === id) ||
    !dsl.nodes.some((n) => n.id === target)
  ) {
    return dsl;
  }
  const { nodes, position } = makeRoom(dsl.nodes, target);
  return {
    ...dsl,
    nodes: [...nodes, { id, type: "merge", title: nodeLabels.merge, position }],
    edges: [
      ...dsl.edges.map((e) => (e.target === target && e.edge_kind !== "loop_back" ? { ...e, target: id } : e)),
      { source: id, target },
    ],
  };
}

export function directBranches(dsl: WorkflowDSL, id: string): WorkflowDSL | null {
  const start = dsl.nodes.find((n) => n.id === id);
  const incoming = dsl.edges.filter((e) => e.target === id);
  const outgoing = dsl.edges.filter((e) => e.source === id);
  if (
    start?.type !== "parallel" ||
    incoming.length !== 1 ||
    !outgoing.length ||
    outgoing.some((e) => e.condition_label != null) ||
    Object.keys(start.input_mapping ?? {}).length
  ) {
    return null;
  }
  const nodes = dsl.nodes.filter((n) => n.id !== id);
  const references = new RegExp(`nodes(?:\\.${id}(?![a-zA-Z0-9_-])|\\[)`);
  if (nodes.some((n) => references.test(JSON.stringify(n)))) return null;
  const edges = dsl.edges.filter((e) => e.target !== id && e.source !== id);
  const parent = incoming[0];
  for (const child of outgoing) {
    if (edges.some((e) => e.source === parent.source && e.target === child.target) || parent.source === child.target) {
      return null;
    }
    edges.push({
      ...child,
      source: parent.source,
      ...(parent.condition_label != null ? { condition_label: parent.condition_label } : {}),
    });
  }
  return { ...dsl, nodes, edges };
}

export interface WorkflowVariable {
  path: string;
  label: string;
  group: string;
  kind: string;
}

export function variablesFor(dsl: WorkflowDSL, current: string): WorkflowVariable[] {
  const upstream = upstreamIds(dsl, current);
  const inputNodeIds = dsl.nodes.filter((n) => n.type === "input").map((n) => n.id);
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
  if (dsl.edges.some((e) => e.edge_kind === "loop_back")) {
    options.push({ path: "loop.iteration", label: "当前循环轮次", group: "循环上下文", kind: "number" });
  }
  for (const node of dsl.nodes) {
    if (!upstream.has(node.id)) continue;
    const add = (name: string, label: string, kind = "string") =>
      options.push({ path: `nodes.${node.id}.${name}`, label, kind, group: node.title || node.id });
    add("output", "输出文本");
    if (node.type === "llm" && node.response_format === "json_schema" && node.output_schema) {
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
      add("action", "操作动作");
      add("comment", "审批意见");
      for (const field of node.review_fields ?? []) {
        const key = field.key ?? field.name ?? field.id;
        if (typeof key === "string") add("values." + key, String(field.label ?? key), String(field.type ?? "string"));
      }
    }
    if (node.type === "tool") add("result", "工具结果", "json");
    if (node.type === "output") add("file_id", "文件 ID");
    add("data", "结构化数据", "json");
    add("artifact_ids", "成果文件", "json");
  }
  return options;
}

// ---------------------------------------------------------------------------
// Variable Reference, Upstream/Downstream Relationship & Execution Metric Helpers
// ---------------------------------------------------------------------------

const TEMPLATE_REF_RE = /\{\{\s*([a-zA-Z_][a-zA-Z0-9_.-]*)\s*\}\}/g;
const EXPR_REF_RE = /\b((?:inputs|state|loop)\.[a-zA-Z_][a-zA-Z0-9_.-]*|nodes\.[a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)+)\b/g;

export function extractTemplateRefs(text?: string | null): string[] {
  if (!text) return [];
  const found: string[] = [];
  for (const m of text.matchAll(TEMPLATE_REF_RE)) {
    if (m[1] && !found.includes(m[1])) found.push(m[1]);
  }
  return found;
}

export function extractExpressionRefs(expr?: string | null): string[] {
  if (!expr) return [];
  const found: string[] = [];
  for (const m of expr.matchAll(EXPR_REF_RE)) {
    if (m[1] && !found.includes(m[1])) found.push(m[1]);
  }
  return found;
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
  sourceKind: "input" | "node" | "state" | "loop";
  sourceNodeId?: string;
  sourceNodeTitle: string;
  fieldPath: string;
  displaySource: string;
}

export function resolveVariableBinding(
  dsl: WorkflowDSL,
  rawPath: string,
  paramName?: string,
): VariableBinding | null {
  const path = rawPath.trim();
  if (!path) return null;
  const inputNode = dsl.nodes.find((n) => n.type === "input");

  if (path.startsWith("inputs.")) {
    const fieldPath = path.slice("inputs.".length);
    const title = inputNode?.title || "输入";
    return {
      paramName,
      path,
      sourceKind: "input",
      sourceNodeId: inputNode?.id,
      sourceNodeTitle: title,
      fieldPath,
      displaySource: `${title}.${fieldPath}`,
    };
  }
  if (path.startsWith("nodes.")) {
    const rest = path.slice("nodes.".length);
    const dot = rest.indexOf(".");
    if (dot === -1) return null;
    const nodeId = rest.slice(0, dot);
    const fieldPath = rest.slice(dot + 1);
    const src = dsl.nodes.find((n) => n.id === nodeId);
    const title = src?.title || nodeId;
    return {
      paramName,
      path,
      sourceKind: "node",
      sourceNodeId: src?.id ?? nodeId,
      sourceNodeTitle: title,
      fieldPath,
      displaySource: `${title}.${fieldPath}`,
    };
  }
  if (path.startsWith("state.")) {
    const fieldPath = path.slice("state.".length);
    return {
      paramName,
      path,
      sourceKind: "state",
      sourceNodeTitle: "共享状态",
      fieldPath,
      displaySource: `state.${fieldPath}`,
    };
  }
  if (path.startsWith("loop.")) {
    const fieldPath = path.slice("loop.".length);
    return {
      paramName,
      path,
      sourceKind: "loop",
      sourceNodeTitle: "循环",
      fieldPath,
      displaySource: `loop.${fieldPath}`,
    };
  }
  return null;
}

export function nodeInputBindings(dsl: WorkflowDSL, node: WorkflowNodeSpec): VariableBinding[] {
  const bindings: VariableBinding[] = [];
  const seen = new Set<string>();
  const push = (path: string, paramName?: string) => {
    const resolved = resolveVariableBinding(dsl, path, paramName);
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
    for (const ref of extractTemplateRefs(node.review_prompt)) push(ref, "确认内容");
  } else if (node.type === "output") {
    for (const ref of extractTemplateRefs(node.instruction)) push(ref, "输出内容");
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
  if (spec.type === "condition") {
    return [
      { name: "branch", type: "String", desc: "命中分支" },
      { name: "matched", type: "Boolean", desc: "是否命中" },
    ];
  }
  if (spec.type === "human_review") {
    const base: NodeOutputField[] = [
      { name: "approved", type: "Boolean", desc: "是否通过" },
      { name: "action", type: "String", desc: "submit / skip / reject" },
      { name: "comment", type: "String", desc: "审批意见" },
    ];
    for (const f of spec.review_fields ?? []) {
      const key = String(f.key ?? f.name ?? f.id ?? "");
      if (key) base.push({ name: `values.${key}`, type: shortTypeLabel(String(f.type ?? "string")), desc: String(f.label ?? key) });
    }
    return base;
  }
  if (spec.type === "output") {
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

export function nodeOutputConsumers(dsl: WorkflowDSL, sourceNodeId: string): OutputConsumer[] {
  const srcNode = dsl.nodes.find((n) => n.id === sourceNodeId);
  if (!srcNode) return [];
  const consumers: OutputConsumer[] = [];
  const seen = new Set<string>();
  for (const candidate of dsl.nodes) {
    if (candidate.id === sourceNodeId) continue;
    const bindings = nodeInputBindings(dsl, candidate);
    for (const b of bindings) {
      if (b.sourceNodeId !== sourceNodeId) continue;
      const key = `${b.fieldPath}|${candidate.id}`;
      if (seen.has(key)) continue;
      seen.add(key);
      consumers.push({
        fieldName: b.fieldPath,
        targetNodeId: candidate.id,
        targetNodeTitle: candidate.title || candidate.id,
        targetNodeType: candidate.type,
        paramName: b.paramName,
      });
    }
  }
  return consumers;
}

export interface NextStepTarget {
  edgeIndex: number;
  node: WorkflowNodeSpec;
  edgeKind: WorkflowEdgeKind;
  maxIterations?: number;
}

export interface NextStepBranchGroup {
  branchId?: string;
  branchLabel?: string;
  isElse?: boolean;
  targets: NextStepTarget[];
}

export function nodeNextSteps(dsl: WorkflowDSL, spec: WorkflowNodeSpec): NextStepBranchGroup[] {
  const byId = new Map(dsl.nodes.map((n) => [n.id, n]));
  const outgoing = dsl.edges
    .map((edge, idx) => ({ edge, idx }))
    .filter(({ edge }) => edge.source === spec.id);

  if (spec.type === "condition") {
    const ports = conditionBranchesOf(spec);
    return ports.map((port) => ({
      branchId: port.id,
      branchLabel: port.label,
      isElse: port.isElse,
      targets: outgoing
        .filter(({ edge }) => (branchOf(edge.condition_label) ?? ports[0]?.id ?? "true") === port.id)
        .flatMap<NextStepTarget>(({ edge, idx }) => {
          const targetNode = byId.get(edge.target);
          return targetNode
            ? [
                {
                  edgeIndex: idx,
                  node: targetNode,
                  edgeKind: edge.edge_kind ?? "normal",
                  maxIterations: edge.max_iterations,
                },
              ]
            : [];
        }),
    }));
  }

  return [
    {
      targets: outgoing.flatMap<NextStepTarget>(({ edge, idx }) => {
        const targetNode = byId.get(edge.target);
        return targetNode
          ? [
              {
                edgeIndex: idx,
                node: targetNode,
                edgeKind: edge.edge_kind ?? "normal",
                maxIterations: edge.max_iterations,
              },
            ]
          : [];
      }),
    },
  ];
}

/** Human-readable concise expression preview for a condition CASE inside node cards. */
export function formatConditionPreview(dsl: WorkflowDSL, expr?: string | null): string {
  const raw = (expr ?? "").trim();
  if (!raw) return "未配置条件";
  const inputTitle = dsl.nodes.find((n) => n.type === "input")?.title || "输入";
  const byId = new Map(dsl.nodes.map((n) => [n.id, n.title || n.id]));
  return raw
    .replace(/\binputs\.([a-zA-Z0-9_-]+)/g, `${inputTitle}.$1`)
    .replace(/\bnodes\.([a-zA-Z0-9_-]+)\.([a-zA-Z0-9_.-]+)/g, (_, nid: string, field: string) => `${byId.get(nid) ?? nid}.${field}`)
    .replace(/\s+and\s+/g, " 且 ")
    .replace(/\s+or\s+/g, " 或 ");
}

export type WorkflowHoverFocus =
  | { kind: "var"; path: string; sourceNodeId?: string; consumerNodeId: string }
  | { kind: "output"; sourceNodeId: string; fieldName: string }
  | { kind: "branch"; sourceNodeId: string; branchId: string };

export interface WorkflowHighlightSet {
  nodeIds: Set<string>;
  edgeIndices: Set<number>;
  handleKeys: Set<string>;
}

/**
 * Compute exact nodes, handles, and edges related to a hovered variable or condition branch.
 * Keeps execution edges visually distinct from variable data-flow without adding extra wires.
 */
export function computeHoverHighlight(
  dsl: WorkflowDSL,
  focus: WorkflowHoverFocus | null,
): WorkflowHighlightSet | null {
  if (!focus) return null;
  const nodeIds = new Set<string>();
  const edgeIndices = new Set<number>();
  const handleKeys = new Set<string>();

  if (focus.kind === "branch") {
    nodeIds.add(focus.sourceNodeId);
    handleKeys.add(`${focus.sourceNodeId}:${focus.branchId}`);
    const srcNode = dsl.nodes.find((n) => n.id === focus.sourceNodeId);
    const defaultPort = srcNode ? conditionBranchesOf(srcNode)[0]?.id ?? "true" : "true";
    dsl.edges.forEach((edge, idx) => {
      if (edge.source !== focus.sourceNodeId) return;
      const b = branchOf(edge.condition_label) ?? defaultPort;
      if (b === focus.branchId) {
        edgeIndices.add(idx);
        nodeIds.add(edge.target);
      }
    });
    return { nodeIds, edgeIndices, handleKeys };
  }

  const highlightPathBetween = (srcId: string, dstId: string) => {
    nodeIds.add(srcId);
    nodeIds.add(dstId);
    // Find forward DAG edges lying on any path from srcId -> dstId
    const forwardReach = new Set<string>([srcId]);
    const q1 = [srcId];
    while (q1.length) {
      const cur = q1.pop()!;
      for (const e of dsl.edges) {
        if (e.edge_kind === "loop_back") continue;
        if (e.source === cur && !forwardReach.has(e.target)) {
          forwardReach.add(e.target);
          q1.push(e.target);
        }
      }
    }
    const backwardReach = new Set<string>([dstId]);
    const q2 = [dstId];
    while (q2.length) {
      const cur = q2.pop()!;
      for (const e of dsl.edges) {
        if (e.edge_kind === "loop_back") continue;
        if (e.target === cur && !backwardReach.has(e.source)) {
          backwardReach.add(e.source);
          q2.push(e.source);
        }
      }
    }
    dsl.edges.forEach((edge, idx) => {
      if (edge.edge_kind === "loop_back") return;
      if (forwardReach.has(edge.source) && backwardReach.has(edge.target)) {
        edgeIndices.add(idx);
      }
    });
  };

  if (focus.kind === "var") {
    nodeIds.add(focus.consumerNodeId);
    if (focus.sourceNodeId) {
      highlightPathBetween(focus.sourceNodeId, focus.consumerNodeId);
    }
    return { nodeIds, edgeIndices, handleKeys };
  }

  if (focus.kind === "output") {
    nodeIds.add(focus.sourceNodeId);
    const consumers = nodeOutputConsumers(dsl, focus.sourceNodeId).filter(
      (c) => c.fieldName === focus.fieldName || c.fieldName.startsWith(`${focus.fieldName}.`),
    );
    for (const c of consumers) {
      highlightPathBetween(focus.sourceNodeId, c.targetNodeId);
    }
    return { nodeIds, edgeIndices, handleKeys };
  }

  return null;
}

// ---------------------------------------------------------------------------
// Real Execution Metric Formatters (never fabricate metrics for un-run nodes)
// ---------------------------------------------------------------------------

export function formatDurationMs(ms?: number | null): string | null {
  if (typeof ms !== "number" || !Number.isFinite(ms) || ms < 0) return null;
  if (ms < 1000) return `${Math.round(ms)}ms`;
  const sec = ms / 1000;
  if (sec < 60) return `${sec >= 10 ? sec.toFixed(1) : sec.toFixed(2).replace(/\.?0+$/, "")}s`;
  const mins = Math.floor(sec / 60);
  const rem = Math.round(sec % 60);
  return rem > 0 ? `${mins}m ${rem}s` : `${mins}m`;
}

export function formatTokenCount(count?: number | null): string | null {
  if (typeof count !== "number" || !Number.isFinite(count) || count < 0) return null;
  if (count < 1000) return `${Math.round(count)}`;
  if (count < 100_000) return `${(count / 1000).toFixed(1).replace(/\.0$/, "")}k`;
  return `${Math.round(count / 1000)}k`;
}

export function formatNodeMetricSummary(nodeRun: WorkflowNodeRunItem | undefined | null): string | null {
  if (!nodeRun) return null;
  if ((nodeRun.status === "PENDING" || nodeRun.status === "READY") && nodeRun.attempt === 0) return null;
  if (nodeRun.status === "RUNNING") return "执行中…";
  if (nodeRun.status === "WAITING_APPROVAL") return "等待人工确认";
  if (nodeRun.status === "WAITING_INPUT") return "等待人工输入";
  if (nodeRun.status === "CANCELLING") return "取消中…";
  if (nodeRun.status === "CANCELLED") return "已取消";
  if (nodeRun.status === "SKIPPED") {
    const dur = formatDurationMs(nodeRun.metrics?.duration_ms);
    return nodeRun.attempt > 0 && dur ? `已跳过 · 上轮 ${dur}` : "已跳过";
  }

  const m = nodeRun.metrics;
  const dur = formatDurationMs(m?.duration_ms);
  const parts: string[] = [];

  if (nodeRun.node_type === "llm") {
    const tok = formatTokenCount(m?.usage?.total_tokens);
    if (tok) parts.push(`${tok} tokens`);
    if (dur) parts.push(dur);
  } else if (nodeRun.node_type === "knowledge") {
    const cnt = typeof m?.result_count === "number" ? m.result_count : typeof nodeRun.output_data?.count === "number" ? Number(nodeRun.output_data.count) : null;
    if (cnt !== null) parts.push(`${cnt} 条结果`);
    if (dur) parts.push(dur);
  } else if (nodeRun.node_type === "file_parse") {
    if (typeof m?.row_count === "number" && m.row_count > 0) parts.push(`${m.row_count} 行`);
    else if (typeof m?.page_count === "number" && m.page_count > 0) parts.push(`${m.page_count} 页`);
    else if (typeof m?.file_count === "number" && m.file_count > 0) parts.push(`${m.file_count} 个文件`);
    if (dur) parts.push(dur);
  } else if (nodeRun.node_type === "human_review") {
    const wait = formatDurationMs(m?.wait_duration_ms);
    if (wait && (m?.wait_duration_ms ?? 0) > 0) parts.push(`等待 ${wait}`);
    if (dur) parts.push(wait ? `执行 ${dur}` : dur);
  } else {
    if (dur) parts.push(dur);
  }

  if (nodeRun.status === "FAILED") {
    return parts.length ? `失败 · ${parts.join(" · ")}` : "执行失败";
  }
  return parts.length ? parts.join(" · ") : null;
}
