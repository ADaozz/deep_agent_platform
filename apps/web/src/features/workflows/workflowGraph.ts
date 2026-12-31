import type {
  HttpEntryKind,
  WorkflowDSL,
  WorkflowEdgeKind,
  WorkflowEdgeSpec,
  WorkflowNodeSpec,
  WorkflowNodeType,
} from "@/lib/api";

import type { WorkflowGraph } from "./workflowBindings";
import { NODE_TYPE_ICON_TOKENS } from "./nodes/workflowNodeTokens";
import { branchLabelFor, branchOf, canConnect, conditionBranchesOf, type Branch } from "./workflowTopology";

export * from "./workflowBindings";
export * from "./workflowHighlight";
export * from "./workflowMetrics";
export * from "./workflowTopology";

export const NODE_ICON_TONES: Record<WorkflowNodeType, string> = NODE_TYPE_ICON_TOKENS;

export type WorkflowEdgePathRole = "trunk" | "branch" | "fallback" | "loop_back";

export const nodeLabels: Record<WorkflowNodeType, string> = {
  input: "输入",
  file_parse: "文件解析",
  llm: "LLM",
  code: "代码 / 校验",
  knowledge: "知识检索",
  tool: "工具",
  http_request: "网络请求",
  condition: "条件分支",
  human_review: "人工确认",
  subworkflow: "子工作流",
  timer: "定时等待",
  for_each: "批量拆项",
  resource_lease: "资源租约",
  output: "成果输出",
  merge: "分支汇合",
};

export const nodeDescriptions = {
  http_request: "网页与社媒采集，或调用带凭证的 HTTP/HTTPS 接口",
  file_parse: "确定性解析 Excel / PDF / Word / PPT / CSV 等文档为结构化数据",
  llm: "调用大模型推理、生成文本或结构化 JSON",
  code: "确定性 Python 脚本，用于数据转换与规则校验",
  knowledge: "从知识库检索相关内容",
  tool: "调用个人或组织已授权的连接器工具",
  condition: "根据单路或多路条件走不同路径",
  merge: "汇合并行分支（支持全部完成 ALL / 任一完成 ANY / 多数决 QUORUM）",
  human_review: "单步人工确认原语（通过分支与汇合组合实现多级/会签/或签）",
  subworkflow: "调用可复用子工作流（支持子流程内人工审批暂停与自动恢复）",
  timer: "耐久定时等待（支持延时或指定时刻，释放线程且崩溃可恢复）",
  for_each: "将列表拆分为独立项并发处理，支持部分失败容错与逐项报告",
  resource_lease: "声明式共享资源租约（自动合并重叠有效期、去重与到期释放）",
  output: "整理结果或生成 HTML / Word / Excel / PPT 交付文件",
  input: "定义运行时输入参数",
};

export type NewNodeType = keyof typeof nodeDescriptions;

export interface StepPickerItem {
  key: string;
  type: NewNodeType;
  httpEntryKind?: HttpEntryKind;
  label: string;
  description: string;
  iconTone?: string;
  disabled?: boolean;
  disabledReason?: string;
}

export function nodeDisplayLabel(spec: Pick<WorkflowNodeSpec, "type" | "http_entry_kind">): string {
  if (spec.type === "http_request") {
    return spec.http_entry_kind === "web_collect" ? "网页与社媒采集" : "数据接口请求";
  }
  return nodeLabels[spec.type];
}

export function availableTypes(dsl: WorkflowDSL, attached = false) {
  return (Object.keys(nodeDescriptions) as NewNodeType[]).filter(
    (type) => type !== "input" || (!attached && !dsl.nodes.some((n) => n.type === "input")),
  );
}

export function availableStepPickerItems(dsl: WorkflowDSL, attached = false): StepPickerItem[] {
  const items: StepPickerItem[] = [];
  for (const type of availableTypes(dsl, attached)) {
    if (type === "http_request") continue;
    items.push({
      key: type,
      type,
      label: nodeLabels[type],
      description: nodeDescriptions[type],
      iconTone: NODE_ICON_TONES[type],
    });
  }
  items.push(
    {
      key: "http_api_request",
      type: "http_request",
      httpEntryKind: "api_request",
      label: "数据接口请求",
      description: "当前已禁用，业务集成请通过发布固定版本 API 对接",
      iconTone: "bg-muted text-muted-foreground",
      disabled: true,
      disabledReason: "已禁用",
    },
    {
      key: "http_web_collect",
      type: "http_request",
      httpEntryKind: "web_collect",
      label: "网页与社媒采集",
      description: "当前已禁用",
      iconTone: "bg-muted text-muted-foreground",
      disabled: true,
      disabledReason: "已禁用",
    },
  );
  return items;
}

function makeEdge(
  source: string,
  target: string,
  branch?: Branch,
  opts?: {
    edge_kind?: WorkflowEdgeKind;
    max_iterations?: number;
    stagnation_key?: string | null;
    loop_condition?: string | null;
  },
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
          ...(opts.loop_condition ? { loop_condition: opts.loop_condition } : {}),
        }
      : {}),
  };
}

export function connectSteps(
  dsl: WorkflowDSL,
  source: string,
  target: string,
  branch?: Branch,
  opts?: {
    edge_kind?: WorkflowEdgeKind;
    max_iterations?: number;
    stagnation_key?: string | null;
    loop_condition?: string | null;
  },
): WorkflowDSL {
  const kind: WorkflowEdgeKind = opts?.edge_kind ?? "normal";
  if (!canConnect(dsl, source, target, branch, kind)) return dsl;
  return { ...dsl, edges: [...dsl.edges, makeEdge(source, target, branch, opts)] };
}

export function removeEdge(dsl: WorkflowDSL, index: number): WorkflowDSL {
  return { ...dsl, edges: dsl.edges.filter((_, i) => i !== index) };
}

/** Save a condition and its port changes together, including every parallel edge. */
export function patchWorkflowNode(dsl: WorkflowDSL, id: string, patch: Partial<WorkflowNodeSpec>): WorkflowDSL {
  const current = dsl.nodes.find(n => n.id === id);
  if (!current) return dsl;
  const updated = { ...current, ...patch };
  let edges = dsl.edges;
  if (current.type === "condition" && patch.cases?.length) {
    const first = patch.cases[0].id;
    const keep = new Set(patch.cases.map(c => c.id.toLowerCase()));
    const removed = new Set(current.cases?.map(c => c.id.toLowerCase()).filter(key => !keep.has(key)));
    delete updated.expression;
    edges = edges.flatMap(edge => {
      if (edge.source !== id || !edge.condition_label) return edge;
      if (removed.has(edge.condition_label.trim().toLowerCase())) return [];
      if (current.cases?.length) return edge;
      const port = branchOf(edge.condition_label);
      if (port === "true") return { ...edge, condition_label: first };
      if (port === "false") return { ...edge, condition_label: "else" };
      return edge;
    });
  }
  return { ...dsl, edges, nodes: dsl.nodes.map(n => n === current ? updated : n) };
}

export type Point = { x: number; y: number };
export type StepLocation = {
  source?: string;
  branch?: Branch;
  edgeIndex?: number;
  position?: Point;
  exactPosition?: boolean;
};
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

export function addStep(
  dsl: WorkflowDSL,
  request: StepLocation & { type: NewNodeType; id: string; httpEntryKind?: HttpEntryKind },
): WorkflowDSL {
  const { type, id, edgeIndex, branch, httpEntryKind } = request;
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
      ? {
          x: parentPos.x + 300,
          y: parentPos.y + (branch === "false" || branch === "else" || branch === "rejected" ? 120 : 0),
        }
      : { x: Math.max(...nodes.map((n, i) => (n.position ?? fallbackPosition(i)).x)) + 300, y: 120 });
  const entryKind: HttpEntryKind = httpEntryKind ?? "api_request";
  const count =
    type === "http_request"
      ? nodes.filter((n) => n.type === "http_request" && (n.http_entry_kind ?? "api_request") === entryKind).length
      : nodes.filter((n) => n.type === type).length;
  const baseTitle =
    type === "http_request"
      ? entryKind === "web_collect"
        ? "网页与社媒采集"
        : "数据接口请求"
      : nodeLabels[type];
  const finalPosition =
    request.exactPosition && request.position
      ? { x: Math.round(request.position.x), y: Math.round(request.position.y) }
      : place(nodes, desired);
  const node: WorkflowNodeSpec = {
    id,
    type,
    title: baseTitle + (count ? ` ${count + 1}` : ""),
    position: finalPosition,
    ...(type === "http_request"
      ? entryKind === "web_collect"
        ? {
            http_entry_kind: "web_collect" as const,
            http_scenario: "xiaohongshu",
            http_auth_mode: "connector" as const,
            http_method: "GET" as const,
            http_url: "https://www.xiaohongshu.com/explore",
            http_parse_mode: "auto" as const,
            http_expected_domains: ["www.xiaohongshu.com", "edith.xiaohongshu.com"],
          }
        : {
            http_entry_kind: "api_request" as const,
            http_scenario: "github_public",
            http_auth_mode: "none" as const,
            http_method: "GET" as const,
            http_url: "https://api.github.com/repos/octocat/Hello-World",
            http_parse_mode: "json" as const,
            http_expected_domains: ["api.github.com", "github.com"],
          }
      : {}),
    ...(type === "llm" ? { instruction: "", response_format: "text" as const } : {}),
    ...(type === "file_parse" ? { file_source: "", parse_mode: "auto" as const } : {}),
    ...(type === "code" ? { code: DEFAULT_CODE_TEMPLATE, code_language: "python" as const } : {}),
    ...(type === "output" ? { artifact_type: "markdown" } : {}),
    ...(type === "human_review"
      ? {
          review_prompt: "请确认是否继续",
          notify_platform: true,
          allow_response_attachments: true,
          on_reject: "cancel" as const,
        }
      : {}),
    ...(type === "subworkflow" ? { subworkflow_id: null, subworkflow_name: "", input_mapping: {} } : {}),
    ...(type === "merge" ? { merge_join_mode: "all" as const, merge_cancel_remaining: true } : {}),
    ...(type === "timer" ? { timer_mode: "duration" as const, timer_delay_seconds: 3600 } : {}),
    ...(type === "for_each"
      ? {
          items_source: "",
          item_var: "item",
          for_each_mode: "code" as const,
          for_each_on_error: "continue" as const,
          for_each_concurrency: 4,
          code: 'def main(item, index):\n    return {"item": item, "ok": True}\n',
        }
      : {}),
    ...(type === "resource_lease"
      ? {
          lease_action: "claim" as const,
          lease_resource_type: "firewall_ip",
          lease_keys_source: "{{inputs.ips}}",
          lease_desired_state: "blocked",
          lease_ttl_seconds: 86400,
          lease_merge_policy: "presence_union" as const,
          lease_reconcile_mode: "hybrid" as const,
        }
      : {}),
  };
  let edges = dsl.edges;
  if (selectedEdge) {
    const insertedBranch = type === "condition" ? "true" : type === "human_review" ? "approved" : undefined;
    edges = dsl.edges.flatMap((e, i) =>
      i === edgeIndex ? [{ ...e, target: id }, makeEdge(id, e.target, insertedBranch)] : [e],
    );
  } else if (source) {
    const defaultBranch =
      parent.type === "condition"
        ? (branch ?? conditionBranchesOf(parent)[0]?.id ?? "true")
        : parent.type === "human_review"
          ? (branch ?? "approved")
          : undefined;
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


export function canDeleteNode(dsl: WorkflowDSL, nodeId: string): boolean {
  const node = dsl.nodes.find((n) => n.id === nodeId);
  if (!node) return false;
  if (node.type === "input") {
    return dsl.nodes.filter((n) => n.type === "input").length > 1;
  }
  return true;
}

export function cloneNodeSpec(
  dsl: WorkflowDSL,
  sourceNode: WorkflowNodeSpec,
  offset: Point = { x: 48, y: 48 },
): { dsl: WorkflowDSL; clonedId: string } | null {
  if (sourceNode.type === "input" && dsl.nodes.some((n) => n.type === "input")) {
    return null;
  }
  const existingIds = new Set(dsl.nodes.map((n) => n.id));
  const prefix = sourceNode.type.replace(/[^a-zA-Z0-9_]/g, "_");
  let clonedId = `${prefix}_${Math.random().toString(36).slice(2, 6)}`;
  let guard = 0;
  while (existingIds.has(clonedId) && guard < 20) {
    clonedId = `${prefix}_${Math.random().toString(36).slice(2, 6)}`;
    guard++;
  }
  const deepCopy = JSON.parse(JSON.stringify(sourceNode)) as WorkflowNodeSpec;
  const sourceIdx = Math.max(
    0,
    dsl.nodes.findIndex((n) => n.id === sourceNode.id),
  );
  const basePos = sourceNode.position ?? fallbackPosition(sourceIdx);
  const desired = { x: Math.round(basePos.x + offset.x), y: Math.round(basePos.y + offset.y) };
  const baseTitle = (sourceNode.title || nodeLabels[sourceNode.type]).replace(/\s*\(副本(?:\s*\d+)?\)$/, "");
  const title = `${baseTitle} (副本)`;
  const cloned: WorkflowNodeSpec = {
    ...deepCopy,
    id: clonedId,
    title,
    position: place(dsl.nodes, desired),
  };
  return {
    dsl: { ...dsl, nodes: [...dsl.nodes, cloned] },
    clonedId,
  };
}

const FALLBACK_BRANCH_PATTERN = /拒绝|驳回|失败|异常|修复|兜底|降级|取消|不通过|\belse\b|\breject\b|\berror\b|\bfail\b|\bfallback\b/i;

/**
 * Classify each workflow edge into main trunk, secondary branch, fallback/exception, or loop-back
 * so far-view / overview zoom emphasizes the primary execution spine without hiding branches.
 */
export function computeEdgePathRoles(
  dsl: WorkflowDSL,
  graph: WorkflowGraph,
): Map<number, WorkflowEdgePathRole> {
  const roles = new Map<number, WorkflowEdgePathRole>();
  const normalOutgoing = new Map<string, Array<{ edgeIndex: number; target: string; isFallback: boolean }>>();
  const normalInDegree = new Map<string, number>();

  for (const node of dsl.nodes) {
    normalOutgoing.set(node.id, []);
    normalInDegree.set(node.id, 0);
  }

  dsl.edges.forEach((edge, idx) => {
    if (edge.edge_kind === "loop_back") {
      roles.set(idx, "loop_back");
      return;
    }
    const src = graph.byId.get(edge.source);
    let isFallback = false;
    if (src?.type === "condition") {
      const branch = branchOf(edge.condition_label) ?? conditionBranchesOf(src)[0]?.id;
      const label = (branch ? branchLabelFor(src, branch) : edge.condition_label) ?? "";
      isFallback =
        branch === "else" ||
        branch === "false" ||
        FALLBACK_BRANCH_PATTERN.test(label);
    } else if (src?.type === "human_review") {
      const branch = branchOf(edge.condition_label) ?? "approved";
      isFallback = branch === "rejected";
    } else if (edge.condition_label && FALLBACK_BRANCH_PATTERN.test(edge.condition_label)) {
      isFallback = true;
    }

    const list = normalOutgoing.get(edge.source);
    if (list) list.push({ edgeIndex: idx, target: edge.target, isFallback });
    normalInDegree.set(edge.target, (normalInDegree.get(edge.target) ?? 0) + 1);
  });

  type NodeScore = {
    reachesOutput: boolean;
    cleanSteps: number;
    depth: number;
    bestEdgeIndex: number | null;
    bestTarget: string | null;
  };
  const memo = new Map<string, NodeScore>();
  const visiting = new Set<string>();

  const scoreNode = (nodeId: string): NodeScore => {
    const cached = memo.get(nodeId);
    if (cached) return cached;
    const node = graph.byId.get(nodeId);
    const isOutput = node?.type === "output";
    const outs = normalOutgoing.get(nodeId) ?? [];
    if (outs.length === 0 || visiting.has(nodeId)) {
      const leaf: NodeScore = {
        reachesOutput: isOutput,
        cleanSteps: 0,
        depth: 0,
        bestEdgeIndex: null,
        bestTarget: null,
      };
      if (!visiting.has(nodeId)) memo.set(nodeId, leaf);
      return leaf;
    }

    visiting.add(nodeId);
    let best: NodeScore = {
      reachesOutput: isOutput,
      cleanSteps: 0,
      depth: 0,
      bestEdgeIndex: null,
      bestTarget: null,
    };

    for (const edge of outs) {
      if (visiting.has(edge.target)) continue;
      const child = scoreNode(edge.target);
      const cand: NodeScore = {
        reachesOutput: child.reachesOutput || isOutput,
        cleanSteps: child.cleanSteps + (edge.isFallback ? 0 : 1),
        depth: child.depth + 1,
        bestEdgeIndex: edge.edgeIndex,
        bestTarget: edge.target,
      };
      const better =
        best.bestEdgeIndex === null ||
        (cand.reachesOutput !== best.reachesOutput
          ? cand.reachesOutput
          : cand.cleanSteps !== best.cleanSteps
            ? cand.cleanSteps > best.cleanSteps
            : cand.depth > best.depth);
      if (better) best = cand;
    }

    visiting.delete(nodeId);
    memo.set(nodeId, best);
    return best;
  };

  // Start primary spine from the input node (or the highest-scoring root node).
  const roots = dsl.nodes.filter((n) => n.type === "input");
  const fallbackRoots = roots.length
    ? roots
    : dsl.nodes.filter((n) => (normalInDegree.get(n.id) ?? 0) === 0);
  const startCandidates = fallbackRoots.length ? fallbackRoots : dsl.nodes.slice(0, 1);

  let bestRootId: string | null = null;
  let bestRootScore: NodeScore | null = null;
  for (const r of startCandidates) {
    const s = scoreNode(r.id);
    if (
      !bestRootScore ||
      (s.reachesOutput !== bestRootScore.reachesOutput
        ? s.reachesOutput
        : s.cleanSteps !== bestRootScore.cleanSteps
          ? s.cleanSteps > bestRootScore.cleanSteps
          : s.depth > bestRootScore.depth)
    ) {
      bestRootId = r.id;
      bestRootScore = s;
    }
  }

  const trunkEdges = new Set<number>();
  if (bestRootId) {
    let cur: string | null = bestRootId;
    const seen = new Set<string>();
    while (cur && !seen.has(cur)) {
      seen.add(cur);
      const sc = scoreNode(cur);
      if (sc.bestEdgeIndex === null || !sc.bestTarget) break;
      trunkEdges.add(sc.bestEdgeIndex);
      cur = sc.bestTarget;
    }
  }

  dsl.edges.forEach((edge, idx) => {
    if (roles.has(idx)) return;
    if (trunkEdges.has(idx)) {
      roles.set(idx, "trunk");
      return;
    }
    const out = normalOutgoing.get(edge.source)?.find((e) => e.edgeIndex === idx);
    roles.set(idx, out?.isFallback ? "fallback" : "branch");
  });

  return roles;
}
