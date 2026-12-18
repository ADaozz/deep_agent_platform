"use client";

import { Check, Copy, Download, ExternalLink, Eye, Paperclip, Terminal } from "lucide-react";
import { useState } from "react";
import { useModalHost, type ModalComponentProps } from "@/components/modal/ModalHost";
import { type AuthSession, type WorkflowNodeRunItem } from "@/lib/api";
import { workflowStatusMeta } from "./workflowRunStatus";
import { formatDurationMs, formatTokenCount } from "./workflowGraph";

function HtmlArtifactPreviewModal({
  title,
  html,
}: { title: string; html: string } & ModalComponentProps<void>) {
  return (
    <div className="flex h-[78vh] w-full flex-col gap-3">
      <div className="min-w-0 pr-8">
        <h3 className="truncate text-sm font-semibold text-foreground">{title}</h3>
      </div>
      <iframe
        title={title}
        sandbox="allow-scripts"
        srcDoc={html}
        className="min-h-0 flex-1 rounded-xl border border-border bg-white"
      />
    </div>
  );
}

function formatNodeLogTime(iso: string): string {
  if (!iso) return "--:--:--";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "--:--:--";
  const pad = (n: number, len = 2) => String(n).padStart(len, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`;
}

const LOG_LEVEL_DOT: Record<"info" | "success" | "warn" | "error", string> = {
  info: "bg-muted-foreground/60",
  success: "bg-emerald-500",
  warn: "bg-amber-500",
  error: "bg-rose-500",
};

export function NodeExecutionDetailsSection({
  session,
  selectedRunNode,
  selectedRunId,
  metricSummary,
  onDownloadFile,
}: {
  session: AuthSession;
  selectedRunNode: WorkflowNodeRunItem;
  selectedRunId?: string | null;
  metricSummary: string | null;
  onDownloadFile: (fileId: string) => void;
}) {
  const modal = useModalHost();
  const [copiedLogs, setCopiedLogs] = useState(false);
  const [previewBusy, setPreviewBusy] = useState(false);
  const logs = selectedRunNode.logs ?? [];
  const artifactType = String(selectedRunNode.output_data?.artifact_type ?? "");
  const artifactFilename = String(selectedRunNode.output_data?.filename ?? "");
  const isHtmlArtifact =
    artifactType === "html" ||
    artifactFilename.toLowerCase().endsWith(".html") ||
    selectedRunNode.output_text.trim().slice(0, 200).toLowerCase().includes("<!doctype html");

  const handlePreviewHtml = async () => {
    setPreviewBusy(true);
    try {
      let htmlDoc = selectedRunNode.output_text || "";
      if (selectedRunNode.artifact_ids.length > 0) {
        const res = await fetch(`/api/v1/files/${selectedRunNode.artifact_ids[0]}/content`, {
          headers: { Authorization: `Bearer ${session.token}`, "X-Tenant-Id": session.tenantId },
        });
        if (res.ok) {
          htmlDoc = await res.text();
        }
      }
      if (!htmlDoc.trim()) return;
      void modal.open(
        HtmlArtifactPreviewModal,
        { title: artifactFilename || "HTML 可视化表单预览", html: htmlDoc },
        { wide: true },
      );
    } finally {
      setPreviewBusy(false);
    }
  };

  const handleCopyLogs = async () => {
    if (!logs.length || typeof navigator === "undefined" || !navigator.clipboard) return;
    const text = logs
      .map(
        (entry) =>
          `[${formatNodeLogTime(entry.ts)}] [${entry.level.toUpperCase()}] ${entry.message}${
            entry.detail ? `\n  ${entry.detail}` : ""
          }`,
      )
      .join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setCopiedLogs(true);
      window.setTimeout(() => setCopiedLogs(false), 1500);
    } catch {
      // Ignore clipboard permission failures.
    }
  };

  const statusMeta = workflowStatusMeta(selectedRunNode.status);

  const m = selectedRunNode.metrics;
  const hasDetailedMetrics = Boolean(
    m &&
      ((typeof m.wait_duration_ms === "number" && m.wait_duration_ms > 0) ||
        typeof m.result_count === "number" ||
        Boolean(m.model) ||
        Boolean(m.usage)),
  );

  return (
    <div data-testid="workflow-node-execution-details" className="space-y-3 text-[11px]">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border/65 bg-muted/25 px-3 py-2">
        <div className="flex items-center gap-2">
          <span className={`font-medium ${statusMeta.tone}`}>
            {statusMeta.label}
            {selectedRunNode.attempt > 1 ? ` · 第 ${selectedRunNode.attempt} 轮` : ""}
          </span>
          <span className="font-mono text-[10px] text-muted-foreground">
            {selectedRunId ? `Run #${selectedRunId.slice(-6)}` : `Attempt #${selectedRunNode.attempt}`}
          </span>
        </div>
        {metricSummary && <span className="tabular-nums text-[10.5px] text-foreground/90">{metricSummary}</span>}
      </div>

      {/* Extra telemetry grid only when detailed metrics beyond header duration exist */}
      {hasDetailedMetrics && m && (
        <div className="grid grid-cols-2 gap-1.5 rounded-lg bg-muted/40 p-2 text-[10.5px]">
          {typeof m.wait_duration_ms === "number" && m.wait_duration_ms > 0 && (
            <div>
              <div className="text-[10px] text-muted-foreground">人工等待</div>
              <div className="font-medium tabular-nums text-foreground">
                {formatDurationMs(m.wait_duration_ms)}
              </div>
            </div>
          )}
          {typeof m.result_count === "number" && (
            <div>
              <div className="text-[10px] text-muted-foreground">检索命中</div>
              <div className="font-medium tabular-nums text-foreground">
                {m.result_count} 条
              </div>
            </div>
          )}
          {m.model && (
            <div className="col-span-2">
              <div className="text-[10px] text-muted-foreground">实际模型</div>
              <div className="truncate font-mono text-foreground">{m.model}</div>
            </div>
          )}
          {m.usage && (
            <>
              {typeof m.usage.input_tokens === "number" && (
                <div>
                  <div className="text-[10px] text-muted-foreground">输入 Tokens</div>
                  <div className="font-medium tabular-nums text-foreground">
                    {formatTokenCount(m.usage.input_tokens)}
                  </div>
                </div>
              )}
              {typeof m.usage.output_tokens === "number" && (
                <div>
                  <div className="text-[10px] text-muted-foreground">输出 Tokens</div>
                  <div className="font-medium tabular-nums text-foreground">
                    {formatTokenCount(m.usage.output_tokens)}
                  </div>
                </div>
              )}
              {typeof m.usage.cached_tokens === "number" && m.usage.cached_tokens > 0 && (
                <div>
                  <div className="text-[10px] text-muted-foreground">缓存 Tokens</div>
                  <div className="font-medium tabular-nums text-foreground">
                    {formatTokenCount(m.usage.cached_tokens)}
                  </div>
                </div>
              )}
              {typeof m.usage.total_tokens === "number" && (
                <div>
                  <div className="text-[10px] text-muted-foreground">总 Tokens</div>
                  <div className="font-medium tabular-nums text-foreground">
                    {formatTokenCount(m.usage.total_tokens)}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      )}

          {/* Node Execution Logs */}
          <div className="space-y-1.5" data-testid="workflow-node-logs">
            <div className="flex items-center justify-between">
              <div className="inline-flex items-center gap-1 text-[10.5px] font-medium text-muted-foreground">
                <Terminal className="size-3" />
                <span>运行日志</span>
                {logs.length > 0 && (
                  <span className="rounded bg-muted px-1 text-[9.5px] tabular-nums text-muted-foreground">
                    {logs.length}
                  </span>
                )}
              </div>
              {logs.length > 0 && (
                <button
                  type="button"
                  onClick={() => void handleCopyLogs()}
                  aria-label="复制运行日志"
                  className="inline-flex cursor-pointer items-center gap-1 rounded-md px-1.5 py-0.5 text-[10px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                >
                  {copiedLogs ? <Check className="size-3 text-emerald-500" /> : <Copy className="size-3" />}
                  <span>{copiedLogs ? "已复制" : "复制"}</span>
                </button>
              )}
            </div>
            {logs.length === 0 ? (
              <div className="rounded-lg border border-dashed border-border/60 px-2.5 py-2 text-[10.5px] text-muted-foreground">
                暂无运行日志
              </div>
            ) : (
              <div className="max-h-52 space-y-1.5 overflow-y-auto rounded-lg border border-border/60 bg-muted/25 p-2 font-mono text-[10.5px] leading-relaxed">
                {logs.map((entry, idx) => (
                  <div key={`${entry.ts}-${idx}`} className="flex items-start gap-1.5">
                    <span
                      className={`mt-1.5 size-1.5 shrink-0 rounded-full ${LOG_LEVEL_DOT[entry.level] ?? LOG_LEVEL_DOT.info}`}
                    />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-baseline gap-x-1.5">
                        <span className="shrink-0 text-[9.5px] tabular-nums text-muted-foreground/80">
                          {formatNodeLogTime(entry.ts)}
                        </span>
                        <span
                          className={
                            entry.level === "error"
                              ? "text-destructive"
                              : entry.level === "warn"
                                ? "text-amber-600 dark:text-amber-400"
                                : entry.level === "success"
                                  ? "text-emerald-600 dark:text-emerald-400"
                                  : "text-foreground/90"
                          }
                        >
                          {entry.message}
                        </span>
                      </div>
                      {entry.detail && (
                        <div className="mt-0.5 whitespace-pre-wrap break-all text-[10px] text-muted-foreground">
                          {entry.detail}
                        </div>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {Boolean(selectedRunNode.output_data?.sub_run_id && selectedRunNode.output_data?.sub_workflow_id) && (
            <div className="flex items-center justify-between gap-2 rounded-lg border border-border/70 bg-muted/25 px-2.5 py-2">
              <div className="min-w-0">
                <div className="truncate font-medium text-foreground">
                  子工作流：{String(selectedRunNode.output_data.sub_workflow_name || selectedRunNode.output_data.sub_workflow_id)}
                </div>
                <div className="font-mono text-[10px] text-muted-foreground">
                  Run #{String(selectedRunNode.output_data.sub_run_id).slice(-6)} · {String(selectedRunNode.output_data.status || "")}
                </div>
              </div>
              <a
                href={`/workflows/${encodeURIComponent(String(selectedRunNode.output_data.sub_workflow_id))}`}
                target="_blank"
                rel="noreferrer"
                className="inline-flex shrink-0 items-center gap-1 rounded-md border border-border bg-background px-2 py-1 text-[10.5px] text-indigo-600 hover:bg-muted dark:text-indigo-400"
              >
                <ExternalLink className="size-3" /> 查看子流程
              </a>
            </div>
          )}

          {Array.isArray(selectedRunNode.output_data?.attachments) &&
            (selectedRunNode.output_data.attachments as Array<{ file_id?: string; filename?: string }>).length > 0 && (
              <div className="space-y-1">
                <div className="text-[10px] text-muted-foreground">回传附件</div>
                <div className="flex flex-wrap gap-1.5">
                  {(selectedRunNode.output_data.attachments as Array<{ file_id?: string; filename?: string }>).map((att) =>
                    att?.file_id ? (
                      <button
                        key={att.file_id}
                        type="button"
                        onClick={() => onDownloadFile(String(att.file_id))}
                        className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-border/75 bg-background px-2 py-1 text-[10.5px] text-foreground hover:border-indigo-500/50 hover:text-indigo-600 dark:hover:text-indigo-300"
                      >
                        <Paperclip className="size-3 shrink-0" />
                        <span className="max-w-[160px] truncate">{att.filename || att.file_id}</span>
                      </button>
                    ) : null,
                  )}
                </div>
              </div>
            )}

          {(selectedRunNode.artifact_ids.length > 0 || isHtmlArtifact) && (
            <div className="flex flex-wrap items-center gap-3">
              {selectedRunNode.artifact_ids.length > 0 && (
                <button
                  type="button"
                  onClick={() => onDownloadFile(selectedRunNode.artifact_ids[0])}
                  className="inline-flex cursor-pointer items-center gap-1 text-indigo-600 hover:underline dark:text-indigo-400"
                >
                  <Download className="size-3" /> 下载成果文件
                </button>
              )}
              {isHtmlArtifact && (
                <button
                  type="button"
                  disabled={previewBusy}
                  onClick={() => void handlePreviewHtml()}
                  data-testid="workflow-preview-html-btn"
                  className="inline-flex cursor-pointer items-center gap-1 text-teal-600 hover:underline disabled:opacity-50 dark:text-teal-400"
                >
                  <Eye className="size-3" /> {previewBusy ? "加载预览…" : "预览 HTML"}
                </button>
              )}
            </div>
          )}

          {selectedRunNode.error_message && (
            <p className="rounded-lg bg-destructive/10 p-2 text-[11px] text-destructive">
              {selectedRunNode.error_message}
            </p>
          )}

          {selectedRunNode.output_text && (
            <div className="space-y-1">
              <div className="text-[10px] text-muted-foreground">输出摘要</div>
              <p className="max-h-48 overflow-y-auto whitespace-pre-wrap rounded-lg bg-muted/35 p-2.5 font-mono text-[10.5px] text-foreground/90">
                {selectedRunNode.output_text.slice(0, 800)}
              </p>
            </div>
          )}
    </div>
  );
}
