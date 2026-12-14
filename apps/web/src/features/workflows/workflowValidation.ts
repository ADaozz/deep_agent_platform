import type { WorkflowDSL, WorkflowNodeSpec, WorkflowValidationIssue } from "@/lib/api";
import { upstreamIds } from "./workflowGraph";

export interface LocalizedNodeIssue {
  code: string;
  severity: "error" | "warning";
  nodeId: string | null;
  field?: string;
  fieldLabel?: string;
  message: string;
}

export interface WorkflowValidationSummary {
  byNode: Map<string, LocalizedNodeIssue[]>;
  globalIssues: LocalizedNodeIssue[];
  errorCount: number;
  warningCount: number;
  firstErrorNodeId: string | null;
}

const TEMPLATE_RE = /\{\{\s*([a-zA-Z0-9_.-]+)\s*\}\}/g;

const CODE_FIELD_MAP: Record<string, { field?: string; fieldLabel?: string; message: string }> = {
  missing_instruction: {
    field: "instruction",
    fieldLabel: "用户提示词",
    message: "请填写提示词，说明大模型需要执行的推理或生成任务",
  },
  missing_code: {
    field: "code",
    fieldLabel: "Python 代码",
    message: "请编写 def main(inputs, nodes, state): 入口函数",
  },
  unsafe_code: {
    field: "code",
    fieldLabel: "Python 代码",
    message: "代码包含不允许的语法、模块导入或缺少 def main(...) 入口函数",
  },
  missing_query: {
    field: "query",
    fieldLabel: "查询内容",
    message: "请填写检索内容或插入上游变量",
  },
  missing_file_source: {
    field: "file_source",
    fieldLabel: "文件来源",
    message: "请选择输入文件变量或绑定资料库文件",
  },
  missing_tool_name: {
    field: "tool_name",
    fieldLabel: "调用工具",
    message: "请选择或填写要调用的工具",
  },
  unsafe_condition: {
    field: "expression",
    fieldLabel: "判断条件",
    message: "条件规则尚未填写完整或表达式格式无效",
  },
  duplicate_condition_case: {
    field: "expression",
    fieldLabel: "多路条件分支",
    message: "存在重复的分支标识，请修改分支名称或标识",
  },
  missing_condition: {
    field: "expression",
    fieldLabel: "判断条件",
    message: "请配置至少一条判断条件",
  },
  invalid_loop_back: {
    fieldLabel: "循环回退边",
    message: "循环回退边必须指向当前节点的上游祖先节点",
  },
  unknown_node_ref: {
    fieldLabel: "变量引用",
    message: "引用了不存在的节点变量，请重新选择",
  },
  non_ancestor_ref: {
    fieldLabel: "变量引用",
    message: "不能引用非上游节点的变量，并行分支间需先汇合后再引用",
  },
  unknown_input_ref: {
    fieldLabel: "输入参数引用",
    message: "引用了尚未在「输入」节点中声明的参数",
  },
  unknown_state_ref: {
    fieldLabel: "共享状态引用",
    message: "引用了尚未在「共享状态」中声明的字段",
  },
  unauthorized_knowledge_space: {
    field: "knowledge_space_ids",
    fieldLabel: "知识库",
    message: "包含当前空间无权访问的知识库，请重新选择",
  },
  unauthorized_connector: {
    field: "tool_name",
    fieldLabel: "连接器工具",
    message: "所选工具所属连接器暂无权限，请重新选择",
  },
  unauthorized_skill: {
    field: "skill_refs",
    fieldLabel: "挂载技能",
    message: "包含当前无权使用的技能，请取消勾选",
  },
  unsafe_side_effect_retry: {
    fieldLabel: "异常处理",
    message: "带外部写操作的节点不可直接重试",
  },
  self_loop: {
    fieldLabel: "连线关系",
    message: "节点不能连接到自身",
  },
  disconnected_node: {
    fieldLabel: "连线关系",
    message: "该节点未连接到上游流程，请从「输入」或上游节点连线后再运行",
  },
  graph_cycle: {
    message: "普通连线存在循环，请将回退边标记为受控循环边",
  },
  duplicate_node_id: {
    message: "存在重复的节点标识",
  },
  schema_error: {
    message: "工作流配置格式存在错误",
  },
};

export function localizeServerIssue(issue: WorkflowValidationIssue): LocalizedNodeIssue {
  const mapped = CODE_FIELD_MAP[issue.code];
  if (mapped) {
    return {
      code: issue.code,
      severity: issue.severity,
      nodeId: issue.node_id ?? null,
      field: mapped.field,
      fieldLabel: mapped.fieldLabel,
      message: mapped.message,
    };
  }
  return {
    code: issue.code,
    severity: issue.severity,
    nodeId: issue.node_id ?? null,
    message: issue.message,
  };
}

function collectLocalIssues(dsl: WorkflowDSL): LocalizedNodeIssue[] {
  const issues: LocalizedNodeIssue[] = [];
  const nodeById = new Map<string, WorkflowNodeSpec>(dsl.nodes.map((n) => [n.id, n]));

  for (const node of dsl.nodes) {
    if (node.type === "llm" && !node.instruction?.trim()) {
      issues.push({
        code: "missing_instruction",
        severity: "error",
        nodeId: node.id,
        field: "instruction",
        fieldLabel: "用户提示词",
        message: "请填写提示词，说明大模型需要执行的推理或生成任务",
      });
    }
    if (node.type === "code") {
      if (!node.code?.trim()) {
        issues.push({
          code: "missing_code",
          severity: "error",
          nodeId: node.id,
          field: "code",
          fieldLabel: "Python 代码",
          message: "请编写 def main(inputs, nodes, state): 入口函数",
        });
      } else if (!/\bdef\s+main\s*\(/.test(node.code)) {
        issues.push({
          code: "unsafe_code",
          severity: "error",
          nodeId: node.id,
          field: "code",
          fieldLabel: "Python 代码",
          message: "代码必须定义 def main(inputs, nodes, state): 入口函数",
        });
      }
    }
    if (node.type === "knowledge" && !(node.query?.trim() || node.instruction?.trim())) {
      issues.push({
        code: "missing_query",
        severity: "error",
        nodeId: node.id,
        field: "query",
        fieldLabel: "查询内容",
        message: "请填写检索内容或插入上游变量",
      });
    }
    if (node.type === "file_parse" && !node.file_source?.trim() && !(node.file_ids?.length)) {
      issues.push({
        code: "missing_file_source",
        severity: "error",
        nodeId: node.id,
        field: "file_source",
        fieldLabel: "文件来源",
        message: "请选择输入文件变量或绑定资料库文件",
      });
    }
    if (node.type === "tool" && !node.tool_name?.trim()) {
      issues.push({
        code: "missing_tool_name",
        severity: "error",
        nodeId: node.id,
        field: "tool_name",
        fieldLabel: "调用工具",
        message: "请选择或填写要调用的工具",
      });
    }
    if (node.type === "condition") {
      if (node.cases && node.cases.length > 0) {
        const emptyCase = node.cases.find((c) => !c.expression?.trim());
        if (emptyCase) {
          issues.push({
            code: "unsafe_condition",
            severity: "error",
            nodeId: node.id,
            field: "expression",
            fieldLabel: "判断条件",
            message: `分支「${emptyCase.label || emptyCase.id}」的条件尚未填写`,
          });
        }
      } else if (!node.expression?.trim()) {
        issues.push({
          code: "unsafe_condition",
          severity: "error",
          nodeId: node.id,
          field: "expression",
          fieldLabel: "判断条件",
          message: "请配置至少一条判断条件",
        });
      }
    }

    const upstream = upstreamIds(dsl, node.id);
    const upstreamTexts = [
      node.system_prompt ?? "",
      node.instruction ?? "",
      node.query ?? "",
      node.file_source ?? "",
      node.review_prompt ?? "",
      ...Object.values(node.input_mapping ?? {}),
    ];
    const stateUpdateTexts = Object.values(node.state_updates ?? {});
    const seenRefError = new Set<string>();
    const scanList = (list: string[], allowSelf: boolean) => {
      for (const txt of list) {
        TEMPLATE_RE.lastIndex = 0;
        let match: RegExpExecArray | null;
        while ((match = TEMPLATE_RE.exec(txt)) !== null) {
          const ref = match[1] ?? "";
          const parts = ref.split(".");
          if (parts[0] === "nodes" && parts.length >= 2) {
            const refNodeId = parts[1];
            if (!nodeById.has(refNodeId)) {
              const key = `unknown:${refNodeId}`;
              if (!seenRefError.has(key)) {
                seenRefError.add(key);
                issues.push({
                  code: "unknown_node_ref",
                  severity: "error",
                  nodeId: node.id,
                  fieldLabel: "变量引用",
                  message: `引用了不存在的节点「${refNodeId}」`,
                });
              }
            } else if (!upstream.has(refNodeId) && !(allowSelf && refNodeId === node.id)) {
              const key = `non_anc:${refNodeId}`;
              if (!seenRefError.has(key)) {
                seenRefError.add(key);
                const targetTitle = nodeById.get(refNodeId)?.title || refNodeId;
                issues.push({
                  code: "non_ancestor_ref",
                  severity: "error",
                  nodeId: node.id,
                  fieldLabel: "变量引用",
                  message: `不能引用非上游节点「${targetTitle}」的变量`,
                });
              }
            }
          }
        }
      }
    };
    scanList(upstreamTexts, false);
    scanList(stateUpdateTexts, true);
  }

  for (const edge of dsl.edges) {
    if (edge.edge_kind === "loop_back" && nodeById.has(edge.source) && nodeById.has(edge.target)) {
      if (!upstreamIds(dsl, edge.source).has(edge.target)) {
        issues.push({
          code: "invalid_loop_back",
          severity: "error",
          nodeId: edge.source,
          fieldLabel: "循环回退边",
          message: `循环目标「${nodeById.get(edge.target)?.title || edge.target}」不是当前节点的上游祖先`,
        });
      }
    }
  }

  // Enforce real graph connectivity: when the workflow has an input node, every other node must be
  // reachable from an input node via forward edges (cannot run disconnected nodes).
  const inputNodeIds = dsl.nodes.filter((n) => n.type === "input").map((n) => n.id);
  if (inputNodeIds.length > 0) {
    const outgoing = new Map<string, string[]>();
    for (const edge of dsl.edges) {
      if (edge.edge_kind === "loop_back") continue;
      const list = outgoing.get(edge.source) ?? [];
      list.push(edge.target);
      outgoing.set(edge.source, list);
    }
    const reachable = new Set<string>();
    const stack = [...inputNodeIds];
    while (stack.length > 0) {
      const cur = stack.pop()!;
      if (reachable.has(cur)) continue;
      reachable.add(cur);
      for (const nxt of outgoing.get(cur) ?? []) {
        if (!reachable.has(nxt)) stack.push(nxt);
      }
    }
    for (const node of dsl.nodes) {
      if (!reachable.has(node.id)) {
        issues.push({
          code: "disconnected_node",
          severity: "error",
          nodeId: node.id,
          fieldLabel: "连线关系",
          message: "该节点未连接到上游流程，请从「输入」或上游节点连线后再运行",
        });
      }
    }
  }

  return issues;
}

export function buildWorkflowValidationSummary(
  dsl: WorkflowDSL | null,
  serverIssues: WorkflowValidationIssue[] | undefined,
  dirty: boolean,
): WorkflowValidationSummary {
  const byNode = new Map<string, LocalizedNodeIssue[]>();
  const globalIssues: LocalizedNodeIssue[] = [];
  const seen = new Set<string>();

  const push = (item: LocalizedNodeIssue) => {
    const dedupeKey = `${item.nodeId ?? "__global__"}::${item.code}`;
    if (seen.has(dedupeKey)) return;
    seen.add(dedupeKey);
    if (item.nodeId) {
      const list = byNode.get(item.nodeId) ?? [];
      list.push(item);
      byNode.set(item.nodeId, list);
    } else {
      globalIssues.push(item);
    }
  };

  if (dsl) {
    for (const issue of collectLocalIssues(dsl)) {
      push(issue);
    }
  }
  if (!dirty && serverIssues?.length) {
    for (const raw of serverIssues) {
      push(localizeServerIssue(raw));
    }
  }

  let errorCount = 0;
  let warningCount = 0;
  let firstErrorNodeId: string | null = null;

  for (const [nodeId, list] of byNode.entries()) {
    for (const item of list) {
      if (item.severity === "error") {
        errorCount += 1;
        if (!firstErrorNodeId) firstErrorNodeId = nodeId;
      } else {
        warningCount += 1;
      }
    }
  }
  for (const item of globalIssues) {
    if (item.severity === "error") errorCount += 1;
    else warningCount += 1;
  }

  return { byNode, globalIssues, errorCount, warningCount, firstErrorNodeId };
}
