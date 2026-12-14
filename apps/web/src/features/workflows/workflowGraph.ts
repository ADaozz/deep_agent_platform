import type { WorkflowDSL, WorkflowEdgeKind, WorkflowEdgeSpec, WorkflowNodeSpec, WorkflowNodeType } from "@/lib/api";

export const nodeLabels: Record<WorkflowNodeType, string> = {
  input: "输入",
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
  llm: "调用大模型推理、生成文本或结构化 JSON",
  code: "确定性 Python 脚本，用于数据转换与规则校验",
  knowledge: "从知识库检索相关内容",
  tool: "调用已授权的连接器工具",
  condition: "根据单路或多路条件走不同路径",
  human_review: "请求审批或填写结构化澄清表单",
  output: "整理结果或生成交付文件",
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
export const fallbackPosition = (index: number) => ({ x: 40 + index * 300, y: 120 });

function place(nodes: WorkflowNodeSpec[], desired: Point) {
  const position = { x: Math.round(desired.x), y: Math.round(desired.y) };
  while (
    nodes.some((node, i) => {
      const p = node.position ?? fallbackPosition(i);
      return Math.abs(p.x - position.x) < 255 && Math.abs(p.y - position.y) < 95;
    })
  ) {
    position.y += 120;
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
      return { ...node, position: p.x >= position.x ? { ...p, x: p.x + 300 } : p };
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
  const options: WorkflowVariable[] = [];
  for (const [name, spec] of Object.entries(dsl.inputs ?? {})) {
    if (!/^[a-zA-Z0-9-][a-zA-Z0-9_-]*$/.test(name)) continue;
    options.push({ path: "inputs." + name, label: name, group: "工作流输入", kind: spec.type ?? "string" });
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
