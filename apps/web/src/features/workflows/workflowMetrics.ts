import type { WorkflowNodeRunItem } from "@/lib/api";

export function formatDurationMs(ms?: number | null): string | null {
  if (typeof ms !== "number" || !Number.isFinite(ms) || ms < 0) return null;
  if (ms < 1000) return `${Math.round(ms)}ms`;
  const sec = ms / 1000;
  if (sec < 59.95) return `${sec >= 10 ? sec.toFixed(1) : sec.toFixed(2).replace(/\.?0+$/, "")}s`;
  const mins = Math.floor(Math.round(sec) / 60);
  const rem = Math.round(sec) % 60;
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
  if (nodeRun.status === "WAITING_INPUT") {
    return nodeRun.pending_interaction?.kind === "credential_recovery" ? "待修复凭证" : "等待人工输入";
  }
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
  } else if (nodeRun.node_type === "knowledge") {
    const cnt = typeof m?.result_count === "number" ? m.result_count : typeof nodeRun.output_data?.count === "number" ? Number(nodeRun.output_data.count) : null;
    if (cnt !== null) parts.push(`${cnt} 条结果`);
  } else if (nodeRun.node_type === "file_parse") {
    if (typeof m?.row_count === "number" && m.row_count > 0) parts.push(`${m.row_count} 行`);
    else if (typeof m?.page_count === "number" && m.page_count > 0) parts.push(`${m.page_count} 页`);
    else if (typeof m?.file_count === "number" && m.file_count > 0) parts.push(`${m.file_count} 个文件`);
  } else if (nodeRun.node_type === "http_request") {
    const code =
      typeof m?.http_status === "number"
        ? m.http_status
        : typeof nodeRun.output_data?.status_code === "number"
          ? Number(nodeRun.output_data.status_code)
          : null;
    if (code && code > 0) parts.push(`HTTP ${code}`);
  } else if (nodeRun.node_type === "human_review") {
    const wait = formatDurationMs(m?.wait_duration_ms);
    if (wait && (m?.wait_duration_ms ?? 0) > 0) parts.push(`等待 ${wait}`);
  }
  if (dur) parts.push(nodeRun.node_type === "human_review" && m?.wait_duration_ms ? `执行 ${dur}` : dur);

  if (nodeRun.status === "FAILED") {
    return parts.length ? `失败 · ${parts.join(" · ")}` : "执行失败";
  }
  return parts.length ? parts.join(" · ") : null;
}
