"use client";

import {
  AlertTriangle,
  Check,
  ChevronRight,
  Copy,
  Download,
  ExternalLink,
  Eye,
  KeyRound,
  Paperclip,
  RefreshCw,
  RotateCcw,
  Terminal,
} from "lucide-react";
import React, { useEffect, useMemo, useState } from "react";

import { useModalHost, type ModalComponentProps } from "@/components/modal/ModalHost";
import { AnimatedDisclosure } from "@/components/ui/motion/animated-disclosure";
import { type AuthSession, type WorkflowNodeRunItem, type WorkflowRunStatus } from "@/lib/api";
import { cn } from "@/lib/utils";
import { formatDurationMs, formatTokenCount } from "./workflowGraph";
import { workflowStatusMeta } from "./workflowRunStatus";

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
        sandbox=""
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

function formatClockShort(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

function formatByteSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

function statusDotTone(status: WorkflowRunStatus): string {
  switch (status) {
    case "COMPLETED":
      return "bg-emerald-500";
    case "RUNNING":
      return "bg-sky-500";
    case "WAITING_APPROVAL":
    case "WAITING_INPUT":
    case "CANCELLING":
      return "bg-amber-500";
    case "FAILED":
      return "bg-destructive";
    case "SKIPPED":
      return "bg-muted-foreground/35";
    default:
      return "bg-muted-foreground/50";
  }
}

const LOG_LEVEL_DOT: Record<"info" | "success" | "warn" | "error", string> = {
  info: "bg-muted-foreground/60",
  success: "bg-emerald-500",
  warn: "bg-amber-500",
  error: "bg-destructive",
};

const OUTPUT_PREVIEW_CHARS = 600;

function stripInternalKeys(data: Record<string, unknown> | null | undefined): Record<string, unknown> {
  if (!data || typeof data !== "object") return {};
  const cleaned: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(data)) {
    if (k.startsWith("_")) continue;
    cleaned[k] = v;
  }
  return cleaned;
}

function DisclosureTrigger({
  open,
  onToggle,
  title,
  hint,
  icon,
  action,
}: {
  open: boolean;
  onToggle: () => void;
  title: string;
  hint?: React.ReactNode;
  icon?: React.ReactNode;
  action?: React.ReactNode;
}) {
  return (
    <div className="flex items-center justify-between gap-2">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className="flex min-w-0 flex-1 cursor-pointer items-center gap-1.5 py-0.5 text-left text-[11px] font-medium text-foreground/90 transition-colors hover:text-foreground"
      >
        <ChevronRight
          className={cn(
            "size-3.5 shrink-0 text-muted-foreground transition-transform duration-150",
            open && "rotate-90",
          )}
        />
        {icon}
        <span className="truncate">{title}</span>
        {hint !== undefined && hint !== null && (
          <span className="shrink-0 font-mono text-[10px] font-normal tabular-nums text-muted-foreground">
            {hint}
          </span>
        )}
      </button>
      {action}
    </div>
  );
}

export function NodeExecutionDetailsSection({
  session,
  selectedRunNode,
  selectedRunId,
  metricSummary,
  onRecoverCredential,
  onDownloadFile,
  onRetryNode,
  onOpenSubworkflowRun,
}: {
  session: AuthSession;
  selectedRunNode: WorkflowNodeRunItem;
  selectedRunId?: string | null;
  metricSummary: string | null;
  onRecoverCredential?: (nodeId: string, pending: Record<string, unknown>, openWizard?: boolean) => void;
  onDownloadFile: (fileId: string, filename?: string) => void;
  onRetryNode?: () => void;
  onOpenSubworkflowRun?: (subWorkflowId: string, subRunId: string) => void;
}) {
  const modal = useModalHost();
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);

  const [tokenBreakdownOpen, setTokenBreakdownOpen] = useState(false);
  const [outputOpen, setOutputOpen] = useState(true);
  const [outputExpanded, setOutputExpanded] = useState(false);
  const [jsonOpen, setJsonOpen] = useState(false);
  const [inputsOpen, setInputsOpen] = useState(false);
  const [roundsOpen, setRoundsOpen] = useState(false);
  const [artifactsOpen, setArtifactsOpen] = useState(true);
  const [logsOpen, setLogsOpen] = useState(true);
  const [logLevelFilter, setLogLevelFilter] = useState<"all" | "warn" | "error">("all");
  const [expandedLogDetails, setExpandedLogDetails] = useState<Record<number, boolean>>({});
  const [liveNowMs, setLiveNowMs] = useState<number>(() => Date.now());

  // Reset per-node disclosure state cleanly when inspecting a different node run
  useEffect(() => {
    setTokenBreakdownOpen(false);
    setOutputOpen(true);
    setOutputExpanded(false);
    setJsonOpen(false);
    setInputsOpen(false);
    setRoundsOpen(false);
    setArtifactsOpen(true);
    setLogsOpen(true);
    setLogLevelFilter("all");
    setExpandedLogDetails({});
  }, [selectedRunNode.node_run_id]);

  // Live elapsed timer ONLY while RUNNING with a real started_at timestamp
  const startedMs = useMemo(() => {
    if (!selectedRunNode.started_at) return null;
    const ms = Date.parse(selectedRunNode.started_at);
    return Number.isFinite(ms) ? ms : null;
  }, [selectedRunNode.started_at]);

  useEffect(() => {
    if (selectedRunNode.status !== "RUNNING" || startedMs === null) return;
    setLiveNowMs(Date.now());
    const id = window.setInterval(() => setLiveNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [selectedRunNode.status, startedMs]);

  const liveElapsedLabel =
    selectedRunNode.status === "RUNNING" && startedMs !== null
      ? formatDurationMs(Math.max(0, liveNowMs - startedMs))
      : null;

  const copyText = async (key: string, text: string) => {
    if (!text || typeof navigator === "undefined" || !navigator.clipboard) return;
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey((cur) => (cur === key ? null : cur)), 1500);
    } catch {
      // Ignore clipboard permission failures.
    }
  };

  const logs = selectedRunNode.logs ?? [];
  const cleanOutputData = useMemo(
    () => stripInternalKeys(selectedRunNode.output_data),
    [selectedRunNode.output_data],
  );
  const cleanOutputKeys = useMemo(() => Object.keys(cleanOutputData), [cleanOutputData]);
  const inputKeys = useMemo(
    () => Object.keys(selectedRunNode.inputs ?? {}),
    [selectedRunNode.inputs],
  );

  const artifactType = String(cleanOutputData.artifact_type ?? "");
  const artifactFilename = String(cleanOutputData.filename ?? "");
  const isHtmlArtifact =
    artifactType === "html" ||
    artifactFilename.toLowerCase().endsWith(".html") ||
    selectedRunNode.output_text.trim().slice(0, 200).toLowerCase().includes("<!doctype html");

  // Resolve filenames for ALL artifact_ids and attachments without dropping secondary files
  const resolvedArtifacts = useMemo(() => {
    const nameById = new Map<string, string>();
    const rawAttachments = [
      ...(Array.isArray(cleanOutputData.attachments)
        ? (cleanOutputData.attachments as Array<{ file_id?: string; filename?: string }>)
        : []),
      ...(Array.isArray(cleanOutputData.review_attachments)
        ? (cleanOutputData.review_attachments as Array<{ file_id?: string; filename?: string }>)
        : []),
      ...(Array.isArray(cleanOutputData.artifacts)
        ? (cleanOutputData.artifacts as Array<{ file_id?: string; filename?: string }>)
        : []),
    ];
    for (const att of rawAttachments) {
      if (att?.file_id && att?.filename) {
        nameById.set(String(att.file_id), String(att.filename));
      }
    }
    const items: Array<{ fileId: string; filename: string; isHtml: boolean; source: "artifact" | "attachment" }> = [];
    const seen = new Set<string>();
    const artIds = selectedRunNode.artifact_ids ?? [];
    artIds.forEach((fid, idx) => {
      if (!fid || seen.has(fid)) return;
      seen.add(fid);
      const fallbackName = idx === 0 && artifactFilename ? artifactFilename : fid;
      const filename = nameById.get(fid) ?? fallbackName;
      const htmlMatch =
        filename.toLowerCase().endsWith(".html") || (idx === 0 && isHtmlArtifact);
      items.push({ fileId: fid, filename, isHtml: htmlMatch, source: "artifact" });
    });
    for (const att of rawAttachments) {
      const fid = att?.file_id ? String(att.file_id) : "";
      if (!fid || seen.has(fid)) continue;
      seen.add(fid);
      const filename = att.filename ? String(att.filename) : fid;
      items.push({
        fileId: fid,
        filename,
        isHtml: filename.toLowerCase().endsWith(".html"),
        source: "attachment",
      });
    }
    return items;
  }, [selectedRunNode.artifact_ids, cleanOutputData, artifactFilename, isHtmlArtifact]);

  const handlePreviewHtml = async (fileId?: string, title?: string) => {
    setPreviewBusy(true);
    try {
      let htmlDoc = selectedRunNode.output_text || "";
      const targetFileId = fileId ?? selectedRunNode.artifact_ids[0];
      if (targetFileId) {
        const res = await fetch(`/api/v1/files/${targetFileId}/content`, {
          headers: { Authorization: `Bearer ${session.token}`, "X-Tenant-Id": session.tenantId },
        });
        if (res.ok) {
          htmlDoc = await res.text();
        }
      }
      if (!htmlDoc.trim()) return;
      void modal.open(
        HtmlArtifactPreviewModal,
        { title: title || artifactFilename || "HTML 可视化表单预览", html: htmlDoc },
        { wide: true },
      );
    } finally {
      setPreviewBusy(false);
    }
  };

  const handleCopyLogs = async () => {
    if (!logs.length) return;
    const text = logs
      .map(
        (entry) =>
          `[${formatNodeLogTime(entry.ts)}] [${entry.level.toUpperCase()}] ${entry.message}${
            entry.detail ? `\n  ${entry.detail}` : ""
          }`,
      )
      .join("\n");
    await copyText("logs", text);
  };

  const statusMeta = workflowStatusMeta(selectedRunNode.status);
  const m = selectedRunNode.metrics;
  const startedClock = formatClockShort(selectedRunNode.started_at);
  const completedClock = formatClockShort(selectedRunNode.completed_at);

  const docStatsLabel = useMemo(() => {
    if (!m) return null;
    const parts: string[] = [];
    if (typeof m.file_count === "number" && m.file_count > 0) parts.push(`${m.file_count} 文件`);
    if (typeof m.sheet_count === "number" && m.sheet_count > 0) parts.push(`${m.sheet_count} 工作表`);
    if (typeof m.page_count === "number" && m.page_count > 0) parts.push(`${m.page_count} 页`);
    if (typeof m.row_count === "number" && m.row_count > 0) parts.push(`${m.row_count} 行`);
    return parts.length > 0 ? parts.join(" · ") : null;
  }, [m]);

  const httpSummaryLabel = useMemo(() => {
    if (!m) return null;
    const parts: string[] = [];
    if (typeof m.http_status === "number" && m.http_status > 0) parts.push(`HTTP ${m.http_status}`);
    if (typeof m.response_bytes === "number" && m.response_bytes > 0) parts.push(formatByteSize(m.response_bytes));
    return parts.length > 0 ? parts.join(" · ") : null;
  }, [m]);

  const durationLabel = formatDurationMs(m?.duration_ms);
  const waitDurationLabel =
    typeof m?.wait_duration_ms === "number" && m.wait_duration_ms > 0
      ? formatDurationMs(m.wait_duration_ms)
      : null;
  const totalTokensLabel =
    m?.usage && typeof m.usage.total_tokens === "number"
      ? formatTokenCount(m.usage.total_tokens)
      : null;
  const hasTokenBreakdown = Boolean(
    m?.usage &&
      (typeof m.usage.input_tokens === "number" ||
        typeof m.usage.output_tokens === "number" ||
        (typeof m.usage.cached_tokens === "number" && m.usage.cached_tokens > 0)),
  );

  const hasTelemetryGrid = Boolean(
    durationLabel ||
      waitDurationLabel ||
      m?.model ||
      totalTokensLabel ||
      httpSummaryLabel ||
      docStatsLabel ||
      typeof m?.result_count === "number",
  );

  const recoveryPending =
    selectedRunNode.status === "WAITING_INPUT" &&
    selectedRunNode.pending_interaction?.kind === "credential_recovery"
      ? selectedRunNode.pending_interaction
      : null;

  const httpWarnings = Array.isArray(cleanOutputData.warnings)
    ? (cleanOutputData.warnings as unknown[]).map((w) => String(w)).filter(Boolean)
    : [];

  const nodeSummaryBlock = useMemo(() => {
    const type = selectedRunNode.node_type;
    if (type === "condition") {
      const branch =
        (typeof cleanOutputData.matched_label === "string" && cleanOutputData.matched_label) ||
        (typeof cleanOutputData.branch === "string" && cleanOutputData.branch) ||
        (typeof cleanOutputData.matched_case === "string" && cleanOutputData.matched_case) ||
        (typeof cleanOutputData.matched === "boolean"
          ? cleanOutputData.matched
            ? "true"
            : "false"
          : null);
      const expr = typeof cleanOutputData.expression === "string" ? cleanOutputData.expression : null;
      if (!branch && !expr) return null;
      return { kind: "condition" as const, branch, expr };
    }
    if (type === "human_review") {
      const decision = typeof cleanOutputData.decision === "string" ? cleanOutputData.decision : null;
      const reviewer =
        (typeof cleanOutputData.reviewed_by === "string" && cleanOutputData.reviewed_by) ||
        (typeof cleanOutputData.reviewer === "string" && cleanOutputData.reviewer) ||
        null;
      const reason =
        (typeof cleanOutputData.reason === "string" && cleanOutputData.reason) ||
        (typeof cleanOutputData.comment === "string" && cleanOutputData.comment) ||
        null;
      const values =
        cleanOutputData.values && typeof cleanOutputData.values === "object" && !Array.isArray(cleanOutputData.values)
          ? (cleanOutputData.values as Record<string, unknown>)
          : null;
      const valueEntries = values ? Object.entries(values).filter(([, v]) => v !== "" && v !== null && v !== undefined) : [];
      if (!decision && !reviewer && !reason && valueEntries.length === 0) return null;
      return { kind: "human_review" as const, decision, reviewer, reason, valueEntries };
    }
    if (type === "http_request") {
      const statusCode =
        typeof cleanOutputData.status_code === "number"
          ? cleanOutputData.status_code
          : typeof m?.http_status === "number"
            ? m.http_status
            : null;
      const method = typeof cleanOutputData.method === "string" ? cleanOutputData.method : null;
      const url = typeof cleanOutputData.url === "string" ? cleanOutputData.url : null;
      const diagnosis =
        typeof cleanOutputData.diagnosis === "string" && cleanOutputData.diagnosis && cleanOutputData.diagnosis !== "ok"
          ? cleanOutputData.diagnosis
          : null;
      if (!statusCode && !method && !url && !diagnosis && httpWarnings.length === 0) return null;
      return { kind: "http_request" as const, statusCode, method, url, diagnosis, warnings: httpWarnings };
    }
    if (type === "knowledge") {
      const query = typeof cleanOutputData.query === "string" ? cleanOutputData.query : null;
      const count =
        typeof cleanOutputData.count === "number"
          ? cleanOutputData.count
          : typeof m?.result_count === "number"
            ? m.result_count
            : null;
      if (!query && count === null) return null;
      return { kind: "knowledge" as const, query, count };
    }
    if (type === "subworkflow") {
      const subWorkflowId = typeof cleanOutputData.sub_workflow_id === "string" ? cleanOutputData.sub_workflow_id : null;
      const subRunId = typeof cleanOutputData.sub_run_id === "string" ? cleanOutputData.sub_run_id : null;
      const subName =
        (typeof cleanOutputData.sub_workflow_name === "string" && cleanOutputData.sub_workflow_name) ||
        subWorkflowId;
      const subStatus = typeof cleanOutputData.status === "string" ? cleanOutputData.status : null;
      if (!subWorkflowId && !subRunId) return null;
      return { kind: "subworkflow" as const, subWorkflowId, subRunId, subName, subStatus };
    }
    return null;
  }, [selectedRunNode.node_type, cleanOutputData, m?.http_status, m?.result_count, httpWarnings]);

  const hasOutputSection = Boolean(
    selectedRunNode.output_text || nodeSummaryBlock || cleanOutputKeys.length > 0,
  );
  const outputText = selectedRunNode.output_text || "";
  const isLongOutput = outputText.length > OUTPUT_PREVIEW_CHARS;
  const displayedOutput =
    isLongOutput && !outputExpanded ? `${outputText.slice(0, OUTPUT_PREVIEW_CHARS)}…` : outputText;

  const hasWarnOrErrorLogs = useMemo(
    () => logs.some((l) => l.level === "warn" || l.level === "error"),
    [logs],
  );
  const visibleLogs = useMemo(() => {
    if (!hasWarnOrErrorLogs || logLevelFilter === "all") return logs;
    return logs.filter((l) => l.level === logLevelFilter);
  }, [logs, hasWarnOrErrorLogs, logLevelFilter]);

  const rounds = Array.isArray(m?.rounds) && m.rounds.length > 1 ? m.rounds : null;
  const hasArtifactsSection = resolvedArtifacts.length > 0 || isHtmlArtifact;

  return (
    <div data-testid="workflow-node-execution-details" className="space-y-3 text-[11px]">
      {/* 1. Compact Header */}
      <div className="space-y-1.5 rounded-lg border border-border/70 bg-muted/20 px-3 py-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-1.5">
            <span className={cn("size-2 shrink-0 rounded-full", statusDotTone(selectedRunNode.status))} />
            <span className={cn("font-medium", statusMeta.tone)}>{statusMeta.label}</span>
            {selectedRunNode.attempt > 1 && (
              <span className="rounded bg-muted px-1.5 py-0.25 font-mono text-[10px] tabular-nums text-muted-foreground">
                第 {selectedRunNode.attempt} 轮
              </span>
            )}
            <span className="font-mono text-[10px] tabular-nums text-muted-foreground">
              {selectedRunId ? `Run #${selectedRunId.slice(-6)}` : `#${selectedRunNode.attempt}`}
            </span>
          </div>

          <div className="flex shrink-0 items-center gap-2">
            {liveElapsedLabel && (
              <span className="font-mono text-[10.5px] tabular-nums text-foreground/85">
                {liveElapsedLabel}
              </span>
            )}
            {metricSummary && (
              <span className="font-mono text-[10.5px] tabular-nums text-foreground/90">
                {metricSummary}
              </span>
            )}
            {selectedRunNode.status === "FAILED" && onRetryNode && (
              <button
                type="button"
                onClick={onRetryNode}
                className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-destructive/35 bg-destructive/[0.06] px-2 py-0.5 text-[10.5px] font-medium text-destructive transition-colors hover:bg-destructive/12"
              >
                <RotateCcw className="size-3" />
                重试
              </button>
            )}
          </div>
        </div>

        {(startedClock || completedClock) && (
          <div className="flex items-center gap-1.5 font-mono text-[10px] tabular-nums text-muted-foreground">
            <span>{startedClock ?? "—"}</span>
            {completedClock && (
              <>
                <span className="opacity-50">→</span>
                <span>{completedClock}</span>
              </>
            )}
          </div>
        )}
      </div>

      {/* 2. Primary Telemetry Grid (hairline 2-column grid, populated real metrics only) */}
      {hasTelemetryGrid && m && (
        <div className="rounded-lg border border-border/65 bg-background">
          <div className="grid grid-cols-2 divide-x divide-y divide-border/50 text-[10.5px]">
            {durationLabel && (
              <div className="px-2.5 py-1.5">
                <div className="text-[10px] text-muted-foreground">耗时</div>
                <div className="mt-0.5 font-mono font-medium tabular-nums text-foreground">
                  {durationLabel}
                </div>
              </div>
            )}
            {waitDurationLabel && (
              <div className="px-2.5 py-1.5">
                <div className="text-[10px] text-muted-foreground">等待时长</div>
                <div className="mt-0.5 font-mono font-medium tabular-nums text-foreground">
                  {waitDurationLabel}
                </div>
              </div>
            )}
            {totalTokensLabel && (
              <div className="px-2.5 py-1.5">
                <div className="flex items-center justify-between gap-1 text-[10px] text-muted-foreground">
                  <span>Token</span>
                  {hasTokenBreakdown && (
                    <button
                      type="button"
                      onClick={() => setTokenBreakdownOpen((v) => !v)}
                      className="inline-flex cursor-pointer items-center gap-0.5 text-[9.5px] text-muted-foreground transition-colors hover:text-foreground"
                    >
                      <span>{tokenBreakdownOpen ? "收起" : "明细"}</span>
                      <ChevronRight
                        className={cn(
                          "size-2.5 transition-transform duration-150",
                          tokenBreakdownOpen && "rotate-90",
                        )}
                      />
                    </button>
                  )}
                </div>
                <div className="mt-0.5 font-mono font-medium tabular-nums text-foreground">
                  {totalTokensLabel}
                </div>
              </div>
            )}
            {httpSummaryLabel && (
              <div className="px-2.5 py-1.5">
                <div className="text-[10px] text-muted-foreground">HTTP</div>
                <div className="mt-0.5 font-mono font-medium tabular-nums text-foreground">
                  {httpSummaryLabel}
                </div>
              </div>
            )}
            {docStatsLabel && (
              <div className="px-2.5 py-1.5">
                <div className="text-[10px] text-muted-foreground">文档统计</div>
                <div className="mt-0.5 font-mono font-medium tabular-nums text-foreground">
                  {docStatsLabel}
                </div>
              </div>
            )}
            {typeof m.result_count === "number" && (
              <div className="px-2.5 py-1.5">
                <div className="text-[10px] text-muted-foreground">命中条数</div>
                <div className="mt-0.5 font-mono font-medium tabular-nums text-foreground">
                  {m.result_count} 条
                </div>
              </div>
            )}
            {m.model && (
              <div className="col-span-2 px-2.5 py-1.5">
                <div className="text-[10px] text-muted-foreground">模型</div>
                <div className="mt-0.5 truncate font-mono text-foreground" title={m.model}>
                  {m.model}
                </div>
              </div>
            )}
          </div>

          {hasTokenBreakdown && m.usage && (
            <AnimatedDisclosure open={tokenBreakdownOpen}>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-border/50 bg-muted/20 px-2.5 py-1.5 font-mono text-[10px] tabular-nums text-muted-foreground">
                {typeof m.usage.input_tokens === "number" && (
                  <span>
                    输入 <strong className="font-medium text-foreground">{formatTokenCount(m.usage.input_tokens)}</strong>
                  </span>
                )}
                {typeof m.usage.output_tokens === "number" && (
                  <span>
                    输出 <strong className="font-medium text-foreground">{formatTokenCount(m.usage.output_tokens)}</strong>
                  </span>
                )}
                {typeof m.usage.cached_tokens === "number" && m.usage.cached_tokens > 0 && (
                  <span>
                    缓存 <strong className="font-medium text-foreground">{formatTokenCount(m.usage.cached_tokens)}</strong>
                  </span>
                )}
              </div>
            </AnimatedDisclosure>
          )}
        </div>
      )}

      {/* 3. Credential Recovery Card (preserved intact) */}
      {recoveryPending && (
        <div
          data-testid="workflow-node-credential-recovery-card"
          className="space-y-2 rounded-lg border border-amber-500/35 bg-amber-500/[0.06] p-2.5 text-[11px] text-amber-900 dark:text-amber-200"
        >
          <div className="flex items-start gap-1.5 font-medium">
            <KeyRound className="mt-0.5 size-3.5 shrink-0" />
            <span>{String(recoveryPending.message || "节点凭证不可用或已失效，修复后可原地续跑")}</span>
          </div>
          {onRecoverCredential && (
            <div className="flex flex-wrap items-center gap-1.5">
              {Boolean(recoveryPending.login_url) && (
                <a
                  href={String(recoveryPending.login_url)}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex h-7 items-center gap-1 rounded-md border border-current/25 bg-background px-2 text-[10.5px] font-medium text-foreground"
                >
                  前往登录 <ExternalLink className="size-3" />
                </a>
              )}
              <button
                type="button"
                onClick={() => onRecoverCredential(selectedRunNode.node_id, recoveryPending, true)}
                className="inline-flex h-7 cursor-pointer items-center gap-1 rounded-md bg-foreground px-2.5 text-[10.5px] font-medium text-background hover:opacity-90"
              >
                <RefreshCw className="size-3" />
                {recoveryPending.transport === "http_session" ? "刷新 Chrome 登录态并续跑" : "更新凭证并续跑"}
              </button>
            </div>
          )}
        </div>
      )}

      {/* 4. Error Box */}
      {selectedRunNode.error_message && (
        <div className="space-y-1.5 rounded-lg border border-destructive/35 bg-destructive/[0.05] p-2.5">
          <div className="flex items-center justify-between gap-2">
            <span className="font-medium text-destructive">错误信息</span>
            <button
              type="button"
              onClick={() => void copyText("error", selectedRunNode.error_message || "")}
              className="inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 text-[10px] text-destructive/80 transition-colors hover:bg-destructive/10 hover:text-destructive"
            >
              {copiedKey === "error" ? <Check className="size-3" /> : <Copy className="size-3" />}
              <span>{copiedKey === "error" ? "已复制" : "复制"}</span>
            </button>
          </div>
          <p className="whitespace-pre-wrap break-words font-mono text-[10.5px] leading-relaxed text-destructive">
            {selectedRunNode.error_message}
          </p>
        </div>
      )}

      {/* 5A. Progressive Disclosure: Output Content + Node-Specific Summary + Structured JSON */}
      {hasOutputSection && (
        <div className="space-y-1.5 border-t border-border/55 pt-2.5">
          <DisclosureTrigger
            open={outputOpen}
            onToggle={() => setOutputOpen((v) => !v)}
            title="输出内容"
            hint={outputText ? `${outputText.length} 字符` : `${cleanOutputKeys.length} 字段`}
            action={
              outputText ? (
                <button
                  type="button"
                  onClick={() => void copyText("output", outputText)}
                  className="inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 text-[10px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                >
                  {copiedKey === "output" ? <Check className="size-3 text-emerald-500" /> : <Copy className="size-3" />}
                  <span>{copiedKey === "output" ? "已复制" : "复制"}</span>
                </button>
              ) : null
            }
          />

          <AnimatedDisclosure open={outputOpen}>
            <div className="space-y-2 pt-1">
              {/* Node-Specific Structured Summary */}
              {nodeSummaryBlock?.kind === "condition" && (
                <div className="space-y-1 rounded-lg border border-border/60 bg-muted/20 px-2.5 py-2">
                  {nodeSummaryBlock.branch && (
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[10px] text-muted-foreground">命中分支</span>
                      <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[10.5px] font-medium text-foreground">
                        {nodeSummaryBlock.branch}
                      </span>
                    </div>
                  )}
                  {nodeSummaryBlock.expr && (
                    <div className="space-y-0.5">
                      <div className="text-[10px] text-muted-foreground">求值表达式</div>
                      <div className="break-all font-mono text-[10px] text-foreground/85">
                        {nodeSummaryBlock.expr}
                      </div>
                    </div>
                  )}
                </div>
              )}

              {nodeSummaryBlock?.kind === "human_review" && (
                <div className="space-y-1.5 rounded-lg border border-border/60 bg-muted/20 px-2.5 py-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[10px] text-muted-foreground">审核结论</span>
                    <span className="font-medium text-foreground">
                      {nodeSummaryBlock.decision === "approved"
                        ? "已通过"
                        : nodeSummaryBlock.decision === "rejected"
                          ? "已拒绝"
                          : nodeSummaryBlock.decision === "skipped"
                            ? "已跳过"
                            : nodeSummaryBlock.decision || "—"}
                    </span>
                  </div>
                  {nodeSummaryBlock.reviewer && (
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[10px] text-muted-foreground">处理人</span>
                      <span className="font-mono text-[10px] text-foreground/85">{nodeSummaryBlock.reviewer}</span>
                    </div>
                  )}
                  {nodeSummaryBlock.reason && (
                    <div className="space-y-0.5">
                      <div className="text-[10px] text-muted-foreground">审核意见</div>
                      <p className="whitespace-pre-wrap text-[10.5px] text-foreground/90">
                        {nodeSummaryBlock.reason}
                      </p>
                    </div>
                  )}
                  {nodeSummaryBlock.valueEntries.length > 0 && (
                    <div className="space-y-1 border-t border-border/50 pt-1.5">
                      <div className="text-[10px] text-muted-foreground">提交字段</div>
                      <div className="space-y-0.5">
                        {nodeSummaryBlock.valueEntries.map(([k, v]) => (
                          <div key={k} className="flex items-baseline justify-between gap-2 text-[10.5px]">
                            <span className="font-mono text-muted-foreground">{k}</span>
                            <span className="truncate text-foreground">
                              {typeof v === "string" ? v : JSON.stringify(v)}
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}

              {nodeSummaryBlock?.kind === "http_request" && (
                <div className="space-y-1.5">
                  {(nodeSummaryBlock.method || nodeSummaryBlock.url || nodeSummaryBlock.statusCode) && (
                    <div className="space-y-1 rounded-lg border border-border/60 bg-muted/20 px-2.5 py-2">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono font-medium text-foreground">
                          {nodeSummaryBlock.method || "GET"}
                          {nodeSummaryBlock.statusCode ? ` · ${nodeSummaryBlock.statusCode}` : ""}
                        </span>
                        {nodeSummaryBlock.diagnosis && (
                          <span className="rounded bg-amber-500/12 px-1.5 py-0.5 text-[10px] text-amber-700 dark:text-amber-300">
                            {nodeSummaryBlock.diagnosis}
                          </span>
                        )}
                      </div>
                      {nodeSummaryBlock.url && (
                        <div className="break-all font-mono text-[10px] text-muted-foreground">
                          {nodeSummaryBlock.url}
                        </div>
                      )}
                    </div>
                  )}
                  {nodeSummaryBlock.warnings.length > 0 && (
                    <div className="space-y-1 rounded-lg border border-amber-500/30 bg-amber-500/[0.05] p-2 text-[10.5px] text-amber-900 dark:text-amber-300">
                      <div className="flex items-center gap-1.5 font-medium">
                        <AlertTriangle className="size-3 shrink-0" />
                        <span>页面与请求诊断提示</span>
                      </div>
                      {nodeSummaryBlock.warnings.map((w, i) => (
                        <p key={i} className="leading-relaxed opacity-90">
                          {w}
                        </p>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {nodeSummaryBlock?.kind === "knowledge" && (
                <div className="space-y-1 rounded-lg border border-border/60 bg-muted/20 px-2.5 py-2">
                  {nodeSummaryBlock.query && (
                    <div className="space-y-0.5">
                      <div className="text-[10px] text-muted-foreground">检索语句</div>
                      <div className="text-[10.5px] text-foreground/90">{nodeSummaryBlock.query}</div>
                    </div>
                  )}
                  {nodeSummaryBlock.count !== null && (
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[10px] text-muted-foreground">命中片段</span>
                      <span className="font-mono font-medium tabular-nums text-foreground">
                        {nodeSummaryBlock.count} 条
                      </span>
                    </div>
                  )}
                </div>
              )}

              {nodeSummaryBlock?.kind === "subworkflow" && (
                <div className="flex items-center justify-between gap-2 rounded-lg border border-border/65 bg-muted/20 px-2.5 py-2">
                  <div className="min-w-0">
                    <div className="truncate font-medium text-foreground">
                      子工作流：{nodeSummaryBlock.subName}
                    </div>
                    <div className="font-mono text-[10px] tabular-nums text-muted-foreground">
                      {nodeSummaryBlock.subRunId ? `Run #${nodeSummaryBlock.subRunId.slice(-6)}` : ""}
                      {nodeSummaryBlock.subStatus ? ` · ${nodeSummaryBlock.subStatus}` : ""}
                    </div>
                  </div>
                  {nodeSummaryBlock.subWorkflowId &&
                    (onOpenSubworkflowRun && nodeSummaryBlock.subRunId ? (
                      <button
                        type="button"
                        onClick={() =>
                          onOpenSubworkflowRun(nodeSummaryBlock.subWorkflowId!, nodeSummaryBlock.subRunId!)
                        }
                        className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-md border border-border bg-background px-2 py-1 text-[10.5px] font-medium text-foreground transition-colors hover:bg-muted"
                      >
                        <ExternalLink className="size-3" /> 查看子流程
                      </button>
                    ) : (
                      <a
                        href={`/workflows/${encodeURIComponent(nodeSummaryBlock.subWorkflowId)}`}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex shrink-0 items-center gap-1 rounded-md border border-border bg-background px-2 py-1 text-[10.5px] font-medium text-foreground transition-colors hover:bg-muted"
                      >
                        <ExternalLink className="size-3" /> 查看子流程
                      </a>
                    ))}
                </div>
              )}

              {/* Output Text Viewer (no silent 800-char cutoff) */}
              {outputText && (
                <div className="space-y-1">
                  <pre className="max-h-64 overflow-y-auto whitespace-pre-wrap break-words rounded-lg border border-border/60 bg-muted/25 p-2.5 font-mono text-[10.5px] leading-relaxed text-foreground/90">
                    {displayedOutput}
                  </pre>
                  {isLongOutput && (
                    <button
                      type="button"
                      onClick={() => setOutputExpanded((v) => !v)}
                      className="cursor-pointer text-[10.5px] font-medium text-muted-foreground transition-colors hover:text-foreground"
                    >
                      {outputExpanded ? "收起内容" : `展开全文（共 ${outputText.length} 字符）`}
                    </button>
                  )}
                </div>
              )}

              {/* Collapsible Structured JSON Subsection */}
              {cleanOutputKeys.length > 0 && (
                <div className="rounded-lg border border-border/60 bg-muted/15 px-2.5 py-1.5">
                  <DisclosureTrigger
                    open={jsonOpen}
                    onToggle={() => setJsonOpen((v) => !v)}
                    title="结构化 JSON"
                    hint={`${cleanOutputKeys.length} 键`}
                    action={
                      jsonOpen ? (
                        <button
                          type="button"
                          onClick={() => void copyText("json", JSON.stringify(cleanOutputData, null, 2))}
                          className="inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 text-[10px] text-muted-foreground hover:bg-muted hover:text-foreground"
                        >
                          {copiedKey === "json" ? <Check className="size-3 text-emerald-500" /> : <Copy className="size-3" />}
                          <span>{copiedKey === "json" ? "已复制" : "复制"}</span>
                        </button>
                      ) : null
                    }
                  />
                  <AnimatedDisclosure open={jsonOpen}>
                    <pre className="mt-1.5 max-h-56 overflow-auto rounded-md border border-border/55 bg-background p-2 font-mono text-[10px] leading-relaxed text-foreground/85">
                      {JSON.stringify(cleanOutputData, null, 2)}
                    </pre>
                  </AnimatedDisclosure>
                </div>
              )}
            </div>
          </AnimatedDisclosure>
        </div>
      )}

      {/* 5B. Progressive Disclosure: Input Mapping (collapsed by default) */}
      {inputKeys.length > 0 && (
        <div className="space-y-1.5 border-t border-border/55 pt-2.5">
          <DisclosureTrigger
            open={inputsOpen}
            onToggle={() => setInputsOpen((v) => !v)}
            title="输入映射"
            hint={`${inputKeys.length} 项`}
            action={
              inputsOpen ? (
                <button
                  type="button"
                  onClick={() => void copyText("inputs", JSON.stringify(selectedRunNode.inputs, null, 2))}
                  className="inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 text-[10px] text-muted-foreground hover:bg-muted hover:text-foreground"
                >
                  {copiedKey === "inputs" ? <Check className="size-3 text-emerald-500" /> : <Copy className="size-3" />}
                  <span>{copiedKey === "inputs" ? "已复制" : "复制"}</span>
                </button>
              ) : null
            }
          />
          <AnimatedDisclosure open={inputsOpen}>
            <pre className="mt-1 max-h-48 overflow-auto rounded-lg border border-border/60 bg-muted/25 p-2 font-mono text-[10px] leading-relaxed text-foreground/85">
              {JSON.stringify(selectedRunNode.inputs, null, 2)}
            </pre>
          </AnimatedDisclosure>
        </div>
      )}

      {/* 5C. Progressive Disclosure: Multi-Round Metrics (collapsed by default) */}
      {rounds && (
        <div className="space-y-1.5 border-t border-border/55 pt-2.5">
          <DisclosureTrigger
            open={roundsOpen}
            onToggle={() => setRoundsOpen((v) => !v)}
            title="多轮记录"
            hint={`${rounds.length} 轮`}
          />
          <AnimatedDisclosure open={roundsOpen}>
            <div className="mt-1 overflow-hidden rounded-lg border border-border/65 bg-background">
              <table className="w-full border-collapse text-left font-mono text-[10px] tabular-nums">
                <thead>
                  <tr className="border-b border-border/60 bg-muted/30 font-sans text-muted-foreground">
                    <th className="px-2.5 py-1 font-medium">轮次</th>
                    <th className="px-2.5 py-1 font-medium">耗时</th>
                    <th className="px-2.5 py-1 text-right font-medium">Token</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border/45">
                  {rounds.map((r) => (
                    <tr key={r.attempt}>
                      <td className="px-2.5 py-1 text-foreground">第 {r.attempt} 轮</td>
                      <td className="px-2.5 py-1 text-foreground/85">
                        {formatDurationMs(r.metrics?.duration_ms) ?? "—"}
                      </td>
                      <td className="px-2.5 py-1 text-right text-foreground/85">
                        {formatTokenCount(r.metrics?.usage?.total_tokens) ?? "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </AnimatedDisclosure>
        </div>
      )}

      {/* 5D. Progressive Disclosure: All Artifacts & Attachments */}
      {hasArtifactsSection && (
        <div className="space-y-1.5 border-t border-border/55 pt-2.5">
          <DisclosureTrigger
            open={artifactsOpen}
            onToggle={() => setArtifactsOpen((v) => !v)}
            title="产物与附件"
            hint={resolvedArtifacts.length > 0 ? `${resolvedArtifacts.length} 个` : "HTML"}
          />
          <AnimatedDisclosure open={artifactsOpen}>
            <div className="space-y-1.5 pt-1">
              {resolvedArtifacts.map((art, idx) => (
                <div
                  key={art.fileId}
                  className="flex items-center justify-between gap-2 rounded-lg border border-border/65 bg-muted/20 px-2.5 py-1.5"
                >
                  <div className="flex min-w-0 items-center gap-1.5">
                    <Paperclip className="size-3 shrink-0 text-muted-foreground" />
                    <span className="truncate font-medium text-foreground" title={art.filename}>
                      {art.filename}
                    </span>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    {art.isHtml && (
                      <button
                        type="button"
                        disabled={previewBusy}
                        onClick={() => void handlePreviewHtml(art.fileId, art.filename)}
                        data-testid={idx === 0 ? "workflow-preview-html-btn" : undefined}
                        className="inline-flex cursor-pointer items-center gap-1 text-[10.5px] font-medium text-teal-600 hover:underline disabled:opacity-50 dark:text-teal-400"
                      >
                        <Eye className="size-3" /> {previewBusy ? "加载预览…" : "预览 HTML"}
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => onDownloadFile(art.fileId, art.filename)}
                      className="inline-flex cursor-pointer items-center gap-1 text-[10.5px] font-medium text-foreground/85 hover:underline"
                    >
                      <Download className="size-3" /> 下载
                    </button>
                  </div>
                </div>
              ))}

              {resolvedArtifacts.length === 0 && isHtmlArtifact && (
                <button
                  type="button"
                  disabled={previewBusy}
                  onClick={() => void handlePreviewHtml()}
                  data-testid="workflow-preview-html-btn"
                  className="inline-flex cursor-pointer items-center gap-1 text-[10.5px] font-medium text-teal-600 hover:underline disabled:opacity-50 dark:text-teal-400"
                >
                  <Eye className="size-3" /> {previewBusy ? "加载预览…" : "预览 HTML"}
                </button>
              )}
            </div>
          </AnimatedDisclosure>
        </div>
      )}

      {/* 5E. Progressive Disclosure: Execution Logs (preserved testid) */}
      <div className="space-y-1.5 border-t border-border/55 pt-2.5" data-testid="workflow-node-logs">
        <DisclosureTrigger
          open={logsOpen}
          onToggle={() => setLogsOpen((v) => !v)}
          title="运行日志"
          icon={<Terminal className="size-3 shrink-0 text-muted-foreground" />}
          hint={logs.length > 0 ? `${logs.length}` : undefined}
          action={
            <div className="flex items-center gap-1">
              {logsOpen && hasWarnOrErrorLogs && (
                <div className="flex items-center gap-0.5 rounded-md border border-border/65 bg-muted/35 p-0.5 text-[9.5px]">
                  {(
                    [
                      ["all", "全部"],
                      ["warn", "警告"],
                      ["error", "错误"],
                    ] as const
                  ).map(([level, label]) => (
                    <button
                      key={level}
                      type="button"
                      onClick={() => setLogLevelFilter(level)}
                      className={cn(
                        "cursor-pointer rounded px-1.5 py-0.25 transition-colors",
                        logLevelFilter === level
                          ? "bg-background font-medium text-foreground shadow-2xs"
                          : "text-muted-foreground hover:text-foreground",
                      )}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              )}
              {logs.length > 0 && (
                <button
                  type="button"
                  onClick={() => void handleCopyLogs()}
                  aria-label="复制运行日志"
                  className="inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 text-[10px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                >
                  {copiedKey === "logs" ? <Check className="size-3 text-emerald-500" /> : <Copy className="size-3" />}
                  <span>{copiedKey === "logs" ? "已复制" : "复制"}</span>
                </button>
              )}
            </div>
          }
        />

        <AnimatedDisclosure open={logsOpen}>
          {logs.length === 0 ? (
            <div className="mt-1 rounded-lg border border-dashed border-border/60 px-2.5 py-2 text-[10.5px] text-muted-foreground">
              暂无运行日志
            </div>
          ) : visibleLogs.length === 0 ? (
            <div className="mt-1 rounded-lg border border-dashed border-border/60 px-2.5 py-2 text-[10.5px] text-muted-foreground">
              当前级别下暂无日志
            </div>
          ) : (
            <div className="mt-1 max-h-56 space-y-1.5 overflow-y-auto rounded-lg border border-border/60 bg-muted/20 p-2 font-mono text-[10.5px] leading-relaxed">
              {visibleLogs.map((entry, idx) => {
                const detailOpen = Boolean(expandedLogDetails[idx]);
                const hasLongDetail = Boolean(entry.detail && entry.detail.length > 90);
                return (
                  <div key={`${entry.ts}-${idx}`} className="flex items-start gap-1.5">
                    <span
                      className={cn(
                        "mt-1.5 size-1.5 shrink-0 rounded-full",
                        LOG_LEVEL_DOT[entry.level] ?? LOG_LEVEL_DOT.info,
                      )}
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
                        hasLongDetail ? (
                          <div className="mt-0.5">
                            <button
                              type="button"
                              onClick={() =>
                                setExpandedLogDetails((prev) => ({ ...prev, [idx]: !prev[idx] }))
                              }
                              className="inline-flex cursor-pointer items-center gap-0.5 font-sans text-[9.5px] text-muted-foreground hover:text-foreground"
                            >
                              <ChevronRight
                                className={cn(
                                  "size-2.5 transition-transform duration-150",
                                  detailOpen && "rotate-90",
                                )}
                              />
                              <span>{detailOpen ? "收起详情" : "查看详情"}</span>
                            </button>
                            <AnimatedDisclosure open={detailOpen}>
                              <div className="mt-0.5 whitespace-pre-wrap break-all rounded border border-border/50 bg-background/70 p-1.5 text-[10px] text-muted-foreground">
                                {entry.detail}
                              </div>
                            </AnimatedDisclosure>
                          </div>
                        ) : (
                          <div className="mt-0.5 whitespace-pre-wrap break-all text-[10px] text-muted-foreground">
                            {entry.detail}
                          </div>
                        )
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </AnimatedDisclosure>
      </div>
    </div>
  );
}
