import type { WorkflowDSL, WorkflowNodeSpec, WorkflowValidationIssue } from "@/lib/api";
import { extractTemplateRefs } from "./workflowBindings";
import { appendTo, buildTopology, reachable, upstreamIds, type WorkflowTopology } from "./workflowTopology";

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

// Local checks and server validation share the same labels and messages.
const issues: Record<string, [message: string, fieldLabel?: string, field?: string]> = {
  missing_instruction: ["请填写提示词，说明大模型需要执行的推理或生成任务", "用户提示词", "instruction"],
  missing_code: ["请编写 def main(inputs, nodes, state): 入口函数", "Python 代码", "code"],
  unsafe_code: ["代码包含不允许的语法、模块导入或缺少 def main(...) 入口函数", "Python 代码", "code"],
  missing_query: ["请填写检索内容或插入上游变量", "查询内容", "query"],
  missing_file_source: ["请选择输入文件变量或绑定资料库文件", "文件来源", "file_source"],
  missing_tool_name: ["请选择或填写要调用的工具", "调用工具", "tool_name"],
  disabled_node_type: ["数据接口请求与网页采集节点当前已禁用，无法发布或运行，请先移除该节点", "节点类型"],
  invalid_xml_root: ["XML 根节点标签名不合法，须以字母或下划线开头", "XML 根节点"],
  invalid_input_xml_root: ["输入协议 XML 根节点标签名不合法", "XML 根节点"],
  invalid_output_field_name: ["输出字段名不合法，须以字母或下划线开头", "输出字段"],
  invalid_masking_regex: ["数据脱敏自定义正则表达式语法无效或存在性能风险", "数据脱敏"],
  missing_http_url: ["请填写目标网址或接口地址（http:// 或 https://）", "目标地址", "http_url"],
  invalid_http_url: ["目标地址必须以 http://、https:// 或模板变量 {{...}} 开头", "目标地址", "http_url"],
  embedded_http_secret: ["禁止在网址参数中明文写入 token/api_key/password，请通过凭证连接器注入", "目标地址", "http_url"],
  forbidden_http_secret_header: ["禁止在请求头明文填写 Cookie / Authorization / API Key，请改用凭证连接器", "自定义请求头", "http_headers"],
  missing_http_connector: ["当前节点尚未绑定可用凭证连接器，请先检测/添加凭证，或切换为免认证", "连接凭证", "connector_id"],
  connector_auth_warning: ["所选连接器尚未连接凭证或登录态已失效，运行前建议先刷新并测试", "连接凭证", "connector_id"],
  missing_subworkflow: ["请选择要引用的已有工作流", "目标工作流", "subworkflow_id"],
  missing_timer_until: ["请填写目标触发时刻（ISO 时间或模板变量）", "目标时刻", "timer_until"],
  invalid_timer_delay: ["延时等待秒数必须大于 0", "等待时长", "timer_delay_seconds"],
  missing_for_each_items: ["请绑定需要拆分的列表变量（如 {{inputs.items}}）", "待拆分列表", "items_source"],
  missing_lease_resource_type: ["请填写共享资源类型标识（如 firewall_ip）", "资源类型", "lease_resource_type"],
  missing_lease_keys: ["请绑定目标资源 Key 列表变量（如 {{inputs.ip_list}}）", "资源键来源", "lease_keys_source"],
  invalid_merge_quorum: ["多数决（QUORUM）所需通过分支数必须不少于 1", "最少完成分支数", "merge_quorum"],
  unavailable_subworkflow: ["引用的子工作流不存在或已归档，请重新选择", "目标工作流", "subworkflow_id"],
  unauthorized_subworkflow: ["当前空间或账号无权调用所选子工作流", "目标工作流", "subworkflow_id"],
  subworkflow_cycle: ["检测到子工作流循环引用，请移除闭环引用", "目标工作流", "subworkflow_id"],
  subworkflow_depth_exceeded: ["子工作流嵌套层级超过上限（最多 5 层）", "目标工作流", "subworkflow_id"],
  missing_notify_channel: ["外部通知连接器渠道缺少连接器或工具配置", "外部通知渠道", "notify_channels"],
  invalid_webhook_url: ["Webhook 地址必须以 http:// 或 https:// 开头", "外部通知渠道", "notify_channels"],
  unsafe_loop_condition: ["循环继续条件表达式格式无效", "循环条件", "loop_condition"],
  unsafe_condition: ["条件规则尚未填写完整或表达式格式无效", "判断条件", "expression"],
  duplicate_condition_case: ["存在重复的分支标识，请修改分支名称或标识", "多路条件分支", "expression"],
  unknown_condition_branch: ["连线指向不存在的分支，请重新连接该出口", "分支连线", "expression"],
  missing_condition: ["请配置至少一条判断条件", "判断条件", "expression"],
  invalid_loop_back: ["循环回退边必须指向当前节点的上游祖先节点", "循环回退边"],
  unknown_node_ref: ["引用了不存在的节点变量，请重新选择", "变量引用"],
  non_ancestor_ref: ["不能引用非上游节点的变量，并行分支间需先汇合后再引用", "变量引用"],
  unknown_input_ref: ["引用了尚未在「输入」节点中声明的参数", "输入参数引用"],
  unknown_state_ref: ["引用了尚未在「共享状态」中声明的字段", "共享状态引用"],
  unauthorized_knowledge_space: ["包含当前空间无权访问的知识库，请重新选择", "知识库", "knowledge_space_ids"],
  unauthorized_connector: ["所选工具所属连接器暂无权限，请重新选择", "连接器工具", "tool_name"],
  unauthorized_skill: ["包含当前无权使用的技能，请取消勾选", "挂载技能", "skill_refs"],
  unsafe_side_effect_retry: ["带外部写操作的节点不可直接重试", "异常处理"],
  self_loop: ["节点不能连接到自身", "连线关系"],
  disconnected_node: ["该节点未连接到上游流程，请从「输入」或上游节点连线后再运行", "连线关系"],
  graph_cycle: ["普通连线存在循环，请将回退边标记为受控循环边"],
  duplicate_node_id: ["存在重复的节点标识"],
  schema_error: ["工作流配置格式存在错误"],
};

function issue(code: string, nodeId: string | null, message?: string, severity: LocalizedNodeIssue["severity"] = "error"): LocalizedNodeIssue {
  const [localized, fieldLabel, field] = Object.hasOwn(issues, code) ? issues[code] : [];
  return { code, nodeId, field, fieldLabel, message: message ?? localized ?? code, severity };
}

export function localizeServerIssue(raw: WorkflowValidationIssue): LocalizedNodeIssue {
  return issue(raw.code, raw.node_id ?? null, Object.hasOwn(issues, raw.code) ? undefined : raw.message, raw.severity);
}

function checkRequired(node: WorkflowNodeSpec, push: (item: LocalizedNodeIssue) => void) {
  const missing = (code: string, message?: string) => push(issue(code, node.id, message));
  switch (node.type) {
    case "llm":
      if (!node.instruction?.trim()) missing("missing_instruction");
      break;
    case "code":
      if (!node.code?.trim()) missing("missing_code");
      else if (!/\bdef\s+main\s*\(/.test(node.code)) missing("unsafe_code", "代码必须定义 def main(inputs, nodes, state): 入口函数");
      break;
    case "knowledge":
      if (!node.query?.trim() && !node.instruction?.trim()) missing("missing_query");
      break;
    case "file_parse":
      if (!node.file_source?.trim() && !node.file_ids?.length) missing("missing_file_source");
      break;
    case "tool":
      if (!node.tool_name?.trim()) missing("missing_tool_name");
      break;
    case "http_request": {
      missing("disabled_node_type");
      break;
    }
    case "subworkflow":
      if (!node.subworkflow_id?.trim()) missing("missing_subworkflow");
      break;
    case "timer":
      if (node.timer_mode === "until") {
        if (!node.timer_until?.trim()) missing("missing_timer_until");
      } else if (node.timer_delay_seconds !== undefined && node.timer_delay_seconds <= 0) {
        missing("invalid_timer_delay");
      }
      break;
    case "for_each":
      if (!node.items_source?.trim()) missing("missing_for_each_items");
      break;
    case "resource_lease":
      if (!node.lease_resource_type?.trim()) missing("missing_lease_resource_type");
      if ((node.lease_action ?? "claim") !== "release" && !node.lease_keys_source?.trim()) {
        missing("missing_lease_keys");
      }
      break;
    case "merge":
      if (node.merge_join_mode === "quorum" && (node.merge_quorum ?? 0) < 1) {
        missing("invalid_merge_quorum");
      }
      break;
    case "human_review":
      for (const ch of node.notify_channels ?? []) {
        if (ch.channel_type === "connector" && (!ch.connector_id || !ch.tool_name)) {
          missing("missing_notify_channel");
        } else if (
          ch.channel_type === "webhook" &&
          !/^https?:\/\//i.test((ch.webhook_url ?? "").trim())
        ) {
          missing("invalid_webhook_url");
        }
      }
      break;
    case "condition":
      if (!node.cases?.length) {
        if (!node.expression?.trim()) missing("unsafe_condition", issues.missing_condition[0]);
        break;
      }
      if (new Set(node.cases.map(c => c.id.toLowerCase())).size < node.cases.length) missing("duplicate_condition_case");
      const empty = node.cases.find(c => !c.expression?.trim());
      if (empty) missing("unsafe_condition", `分支「${empty.label || empty.id}」的条件尚未填写`);
  }
}

function checkGraph(dsl: WorkflowDSL, graph: WorkflowTopology, push: (item: LocalizedNodeIssue) => void) {
  const { inputs, byId, outgoing } = graph;
  const connected = inputs.length ? reachable(outgoing, inputs.map(node => node.id), "target") : null;
  const indegree = new Map<string, number>();
  for (const node of dsl.nodes) {
    if (indegree.has(node.id)) push(issue("duplicate_node_id", node.id));
    indegree.set(node.id, 0);
    checkRequired(node, push);
    if (connected && !connected.has(node.id)) push(issue("disconnected_node", node.id));

    let ancestors: Set<string> | undefined;
    const scan = (value: unknown, allowSelf = false) => {
      if (!value) return;
      for (const ref of extractTemplateRefs(typeof value === "string" ? value : JSON.stringify(value))) {
        const [scope, id] = ref.split(".");
        if (!id) continue;
        if (scope === "nodes") {
          if (allowSelf && id === node.id) continue;
          const target = byId.get(id);
          if (!target) push(issue("unknown_node_ref", node.id, `引用了不存在的节点「${id}」`));
          else if (!(ancestors ??= upstreamIds(dsl, node.id, graph)).has(id)) {
            push(issue("non_ancestor_ref", node.id, `不能引用非上游节点「${target.title || id}」的变量`));
          }
        } else if (scope === "inputs" || scope === "state") {
          const schema = scope === "inputs" ? dsl.inputs : dsl.state_schema;
          if (schema && !Object.hasOwn(schema, id) && Object.keys(schema).length) {
            push(issue(scope === "inputs" ? "unknown_input_ref" : "unknown_state_ref", node.id, undefined, "warning"));
          }
        }
      }
    };
    for (const value of [
      node.system_prompt,
      node.instruction,
      node.query,
      node.file_source,
      node.review_prompt,
      ...(node.review_attachment_sources ?? []),
      ...Object.values(node.output_fields ?? {}).map((f) => f.value_template),
      ...(node.output_file_sources ?? []),
      ...(node.notify_channels ?? []).flatMap((ch) => [
        ch.title_template,
        ch.message_template,
        ...Object.values(ch.tool_args ?? {}),
      ]),
      ...Object.values(node.input_mapping ?? {}),
      ...Object.values(node.tool_args ?? {}),
      node.http_url,
      ...Object.values(node.http_headers ?? {}),
      ...Object.values(node.http_query_params ?? {}),
      node.http_body,
      node.timer_until,
      node.items_source,
      node.lease_keys_source,
      node.lease_ttl_template,
      node.lease_desired_state,
      ...(node.emit_commands ?? []).map((c) => c.params),
    ]) scan(value);
    for (const value of Object.values(node.state_updates ?? {})) scan(value, true);
  }

  for (const edge of dsl.edges) {
    const target = byId.get(edge.target);
    const source = byId.get(edge.source);
    if (!target || !source) continue;
    const label = edge.condition_label?.trim().toLowerCase();
    if (source.type === "condition" && source.cases?.length && label !== undefined &&
        label !== "else" && !source.cases.some(c => c.id.toLowerCase() === label)) {
      push(issue("unknown_condition_branch", edge.source));
    }
    if (edge.source === edge.target) push(issue("self_loop", edge.source));
    if (edge.edge_kind !== "loop_back") indegree.set(edge.target, indegree.get(edge.target)! + 1);
    else if (!upstreamIds(dsl, edge.source, graph).has(edge.target)) {
      push(issue("invalid_loop_back", edge.source, `循环目标「${target.title || edge.target}」不是当前节点的上游祖先`));
    }
  }
  const queue = [...byId.keys()].filter(id => !indegree.get(id));
  for (const id of queue) {
    for (const { edge } of outgoing.get(id) ?? []) {
      if (edge.edge_kind === "loop_back" || !indegree.has(edge.target)) continue;
      const count = indegree.get(edge.target)! - 1;
      if (!count) queue.push(edge.target);
      indegree.set(edge.target, count);
    }
  }
  if (queue.length !== byId.size) push(issue("graph_cycle", null));
}

export function buildWorkflowValidationSummary(
  dsl: WorkflowDSL | null,
  serverIssues: WorkflowValidationIssue[] | undefined,
  dirty: boolean,
  graph?: WorkflowTopology | null,
): WorkflowValidationSummary {
  const byNode = new Map<string, LocalizedNodeIssue[]>();
  const globalIssues: LocalizedNodeIssue[] = [];
  const seen = new Set<string>();
  let firstErrorNodeId: string | null = null;
  let errorCount = 0;
  const push = (item: LocalizedNodeIssue) => {
    const key = `${item.nodeId ?? ""}::${item.code}`;
    if (seen.has(key)) return;
    seen.add(key);
    if (item.nodeId) appendTo(byNode, item.nodeId, item);
    else globalIssues.push(item);
    if (item.severity === "error") {
      errorCount++;
      firstErrorNodeId ??= item.nodeId;
    }
  };
  if (dsl) checkGraph(dsl, graph ?? buildTopology(dsl), push);
  if (!dirty) for (const raw of serverIssues ?? []) push(localizeServerIssue(raw));
  return { byNode, globalIssues, errorCount, warningCount: seen.size - errorCount, firstErrorNodeId };
}
