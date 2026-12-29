import type {
  WorkflowDSL,
  WorkflowNodeRunItem,
  WorkflowNodeSpec,
  WorkflowRunItem,
} from "@/lib/api";
import { isWaitingWorkflowRunStatus } from "./workflowRunStatus";

/**
 * Unified domain model for all workflow runtime blocking / intervention states.
 * Pure functions with zero React dependencies.
 *
 * Adding a future blocking node type (e.g. tool authorization, file confirmation,
 * sensitive action approval) only requires normalizing its payload here and
 * registering a renderer in `runtimeInteractionRenderers.tsx` — never adding
 * another banner to the workflow canvas.
 */

export type RuntimeInteractionKind =
  | "approval"
  | "human_input"
  | "credential_recovery"
  | "error_recovery"
  | "tool_authorization"
  | "file_confirmation"
  | "sensitive_action";

export type RuntimeInteractionSeverity = "waiting" | "error";

export interface RuntimeInteractionField {
  key: string;
  label: string;
  required: boolean;
  placeholder: string;
}

export interface RuntimeInteractionAttachment {
  fileId: string;
  filename: string;
}

export interface RuntimeInteractionNotification {
  label: string;
  status: string;
  detail?: string;
}

export interface UpstreamPreviewEntry {
  key: string;
  label: string;
  kv: Array<[string, string]> | null;
  text: string;
}

export interface WorkflowRuntimeInteraction {
  /** Stable key per node run attempt + interaction kind, used for dismiss/auto-open tracking. */
  key: string;
  kind: RuntimeInteractionKind;
  severity: RuntimeInteractionSeverity;
  /** Whether entering this interaction should auto-open the unified runtime panel. */
  autoOpen: boolean;
  runId: string;
  nodeRunId: string;
  nodeId: string;
  nodeType: WorkflowNodeSpec["type"];
  attempt: number;
  nodeTitle: string;
  /** Concise status badge text inside the panel header. */
  categoryLabel: string;
  /** Concise trigger button text in the top 38px status bar when panel is closed. */
  actionLabel: string;
  /** Concise toggle button text in the top 38px status bar when panel is open. */
  collapseLabel: string;
  /** One-line summary for compact status cues. */
  summary: string;
  nodeRun: WorkflowNodeRunItem;
  rawPending: Record<string, unknown>;
}

export function parseInteractionFields(pending: Record<string, unknown>): RuntimeInteractionField[] {
  if (!Array.isArray(pending.fields)) return [];
  return (
    pending.fields as Array<{
      key?: string;
      name?: string;
      label?: string;
      required?: boolean;
      placeholder?: string;
    }>
  ).map((field, idx) => {
    const key = String(field.key || field.name || `field_${idx}`);
    const label = String(field.label || key);
    return {
      key,
      label,
      required: Boolean(field.required),
      placeholder: String(field.placeholder || `填写 ${label}`),
    };
  });
}

export function parseIncomingAttachments(
  pending: Record<string, unknown>,
): RuntimeInteractionAttachment[] {
  if (!Array.isArray(pending.attachments)) return [];
  return (pending.attachments as Array<{ file_id?: string; filename?: string }>)
    .filter((att) => Boolean(att?.file_id))
    .map((att) => ({
      fileId: String(att.file_id),
      filename: String(att.filename || att.file_id),
    }));
}

export function parseInteractionNotifications(
  pending: Record<string, unknown>,
): RuntimeInteractionNotification[] {
  if (!Array.isArray(pending.notifications)) return [];
  return (pending.notifications as Array<{ label?: string; status?: string; detail?: string }>)
    .filter((item) => Boolean(item?.label))
    .map((item) => ({
      label: String(item.label),
      status: String(item.status || "sent"),
      detail: item.detail ? String(item.detail) : undefined,
    }));
}

export function parseUpstreamPreviewEntries(
  raw: unknown,
  activeDsl: WorkflowDSL | null,
): UpstreamPreviewEntry[] {
  const toEntry = (key: string, label: string, val: unknown): UpstreamPreviewEntry | null => {
    let parsedObj: Record<string, unknown> | null = null;
    if (val && typeof val === "object" && !Array.isArray(val)) {
      parsedObj = val as Record<string, unknown>;
    } else if (typeof val === "string") {
      const trimmed = val.trim();
      if (!trimmed) return null;
      if (trimmed.startsWith("{") && trimmed.endsWith("}")) {
        try {
          const parsed = JSON.parse(trimmed);
          if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
            parsedObj = parsed as Record<string, unknown>;
          }
        } catch {
          // Keep plain text fallback
        }
      }
      if (!parsedObj) return { key, label, kv: null, text: trimmed };
    } else if (typeof val === "number" || typeof val === "boolean") {
      return { key, label, kv: null, text: String(val) };
    }
    if (parsedObj) {
      const kv: Array<[string, string]> = Object.entries(parsedObj)
        .filter(([fk]) => !fk.startsWith("_"))
        .map(([fk, fv]) => [
          fk,
          typeof fv === "string" || typeof fv === "number" || typeof fv === "boolean"
            ? String(fv)
            : JSON.stringify(fv),
        ]);
      return {
        key,
        label,
        kv: kv.length > 0 ? kv : null,
        text: JSON.stringify(parsedObj, null, 2),
      };
    }
    return null;
  };

  if (typeof raw === "string") {
    const entry = toEntry("content", "上游输出", raw);
    return entry ? [entry] : [];
  }
  if (raw && typeof raw === "object" && !Array.isArray(raw)) {
    const out: UpstreamPreviewEntry[] = [];
    for (const [key, value] of Object.entries(raw as Record<string, unknown>)) {
      const nodeSpec = activeDsl?.nodes.find((n) => n.id === key);
      const label = nodeSpec?.title?.trim() || (key === "content" ? "上游内容" : key);
      const entry = toEntry(key, label, value);
      if (entry) out.push(entry);
    }
    return out;
  }
  return [];
}

function classifyWaitingInteraction(
  nodeRun: WorkflowNodeRunItem,
  pending: Record<string, unknown>,
): {
  kind: RuntimeInteractionKind;
  categoryLabel: string;
  actionLabel: string;
  collapseLabel: string;
  summary: string;
} {
  const rawKind = String(pending.kind || "").trim().toLowerCase();

  if (rawKind === "credential_recovery") {
    return {
      kind: "credential_recovery",
      categoryLabel: "凭证待修复",
      actionLabel: "修复凭证",
      collapseLabel: "收起面板",
      summary: String(pending.message || "该节点缺少可用凭证或登录态已过期，修复后将原地续跑。"),
    };
  }

  if (rawKind === "tool_authorization") {
    return {
      kind: "tool_authorization",
      categoryLabel: "工具授权确认",
      actionLabel: "确认授权",
      collapseLabel: "收起面板",
      summary: String(pending.prompt || pending.message || "该工具调用需要你的明确授权后才能继续。"),
    };
  }

  if (rawKind === "file_confirmation") {
    return {
      kind: "file_confirmation",
      categoryLabel: "文件确认",
      actionLabel: "确认文件",
      collapseLabel: "收起面板",
      summary: String(pending.prompt || pending.message || "请核对当前文件产物或输入后再继续执行。"),
    };
  }

  if (rawKind === "sensitive_action") {
    return {
      kind: "sensitive_action",
      categoryLabel: "敏感操作审批",
      actionLabel: "处理审批",
      collapseLabel: "收起审批",
      summary: String(pending.prompt || pending.message || "该步骤涉及高风险操作，请确认后执行。"),
    };
  }

  const isHumanReviewNode = nodeRun.node_type === "human_review";
  const hasFields = parseInteractionFields(pending).length > 0;
  const isHumanInput = rawKind === "human_input" || (!isHumanReviewNode && hasFields);

  if (isHumanReviewNode) {
    return {
      kind: isHumanInput ? "human_input" : "approval",
      categoryLabel: "等待人工审批",
      actionLabel: "处理审批",
      collapseLabel: "收起审批",
      summary: String(pending.prompt || pending.message || "请核对节点上下文并确认是否批准继续执行。"),
    };
  }

  return {
    kind: isHumanInput ? "human_input" : "approval",
    categoryLabel: isHumanInput ? "等待人工输入" : "等待人工确认",
    actionLabel: isHumanInput ? "补充输入" : "处理确认",
    collapseLabel: "收起面板",
    summary: String(pending.prompt || pending.message || "请提供所需信息以恢复工作流运行。"),
  };
}

/**
 * Extracts an ordered queue of active runtime interactions directly from real backend `runDetail`.
 * - Blocking waiting nodes (`WAITING_APPROVAL` / `WAITING_INPUT`) come first with `autoOpen: true`.
 * - Terminal `FAILED` node runs are exposed as `error_recovery` with `autoOpen: false` so viewing
 *   historical failed runs never triggers unsolicited popups while still reusing the exact same panel.
 */
export function extractRuntimeInteractions(
  runDetail: WorkflowRunItem | null | undefined,
  activeDsl: WorkflowDSL | null,
): WorkflowRuntimeInteraction[] {
  if (!runDetail) return [];

  const dslOrder = new Map<string, number>();
  const dslTitleMap = new Map<string, string>();
  (activeDsl?.nodes ?? []).forEach((spec, idx) => {
    dslOrder.set(spec.id, idx);
    if (spec.title?.trim()) dslTitleMap.set(spec.id, spec.title.trim());
  });

  const sortedNodes = [...(runDetail.nodes ?? [])].sort((a, b) => {
    const ia = dslOrder.get(a.node_id) ?? Number.MAX_SAFE_INTEGER;
    const ib = dslOrder.get(b.node_id) ?? Number.MAX_SAFE_INTEGER;
    return ia - ib;
  });

  const interactions: WorkflowRuntimeInteraction[] = [];

  for (const nodeRun of sortedNodes) {
    if (isWaitingWorkflowRunStatus(nodeRun.status)) {
      const pending = (nodeRun.pending_interaction ?? {}) as Record<string, unknown>;
      const meta = classifyWaitingInteraction(nodeRun, pending);
      const nodeTitle =
        String(pending.title || "").trim() ||
        dslTitleMap.get(nodeRun.node_id) ||
        nodeRun.node_id;

      interactions.push({
        key: `${nodeRun.node_run_id}:${nodeRun.attempt}:${meta.kind}`,
        kind: meta.kind,
        severity: "waiting",
        autoOpen: true,
        runId: runDetail.workflow_run_id,
        nodeRunId: nodeRun.node_run_id,
        nodeId: nodeRun.node_id,
        nodeType: nodeRun.node_type,
        attempt: nodeRun.attempt,
        nodeTitle,
        categoryLabel: meta.categoryLabel,
        actionLabel: meta.actionLabel,
        collapseLabel: meta.collapseLabel,
        summary: meta.summary,
        nodeRun,
        rawPending: pending,
      });
    }
  }

  // Expose failed nodes into the same interaction registry when run has failed (never auto-opens).
  if (runDetail.status === "FAILED") {
    for (const nodeRun of sortedNodes) {
      if (nodeRun.status !== "FAILED") continue;
      const nodeTitle = dslTitleMap.get(nodeRun.node_id) || nodeRun.node_id;
      const errorText = nodeRun.error_message || runDetail.error_message || "节点执行失败";
      interactions.push({
        key: `${nodeRun.node_run_id}:${nodeRun.attempt}:error_recovery`,
        kind: "error_recovery",
        severity: "error",
        autoOpen: false,
        runId: runDetail.workflow_run_id,
        nodeRunId: nodeRun.node_run_id,
        nodeId: nodeRun.node_id,
        nodeType: nodeRun.node_type,
        attempt: nodeRun.attempt,
        nodeTitle,
        categoryLabel: "节点执行异常",
        actionLabel: "处理异常",
        collapseLabel: "收起面板",
        summary: errorText,
        nodeRun,
        rawPending: (nodeRun.pending_interaction ?? {}) as Record<string, unknown>,
      });
    }
  }

  return interactions;
}
