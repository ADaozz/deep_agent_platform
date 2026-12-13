"use client";

import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  Brain,
  FileDiff,
  FileText,
  Film,
  FolderOpen,
  GitMerge,
  Layers,
  MessageSquareMore,
  Plug,
  Sparkles,
  Terminal,
  Trash2,
} from "lucide-react";
import { useReducedMotion } from "motion/react";
import React, { useMemo, useState } from "react";

import { type CitationRef, hostLabel, stripFileExtension } from "@/components/citation/types";
import { AiStatus, AiStatusIcon, type AiStatusState } from "@/components/ui/ai-status";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import {
  Trace,
  TraceCollapsible,
  TraceCollapsibleContent,
  TraceCollapsibleTrigger,
  TraceIcon,
  TraceLine,
  TraceTitle,
} from "@/components/ui/trace";
import { Shimmer, WebSearch, type WebSource } from "@/components/ui/web-search";
import {
  type AuthSession,
  type FileDiffSummary,
  type RunTraceItem,
  type RunTraceSearch,
  fetchRunTraceDetail,
} from "@/lib/api";

function mapPhaseToIconState(phase: string): AiStatusState {
  if (phase === "searching" || phase === "memory") return "researching";
  if (phase === "writing" || phase === "deleting") return "writing";
  if (phase === "reading" || phase === "browsing" || phase === "video" || phase === "executing" || phase === "subagents" || phase === "branch" || phase === "connector") return "analyzing";
  return "thinking";
}

function StepPhaseIcon({ phase, hasDiffs }: { phase: string; hasDiffs: boolean }) {
  if (hasDiffs || phase === "writing") return <FileDiff className="size-3.5" />;
  if (phase === "reading") return <FileText className="size-3.5" />;
  if (phase === "browsing") return <FolderOpen className="size-3.5" />;
  if (phase === "video") return <Film className="size-3.5" />;
  if (phase === "deleting") return <Trash2 className="size-3.5" />;
  if (phase === "executing") return <Terminal className="size-3.5" />;
  if (phase === "memory") return <Brain className="size-3.5" />;
  if (phase === "branch") return <GitMerge className="size-3.5" />;
  if (phase === "connector") return <Plug className="size-3.5" />;
  if (phase === "subagents") return <Layers className="size-3.5" />;
  if (phase === "input") return <MessageSquareMore className="size-3.5" />;
  return <Activity className="size-3.5" />;
}

function formatDurationMs(durationMs: number | null | undefined): string | null {
  if (typeof durationMs !== "number" || !Number.isFinite(durationMs) || durationMs < 0) {
    return null;
  }
  const totalSeconds = durationMs / 1000;
  if (totalSeconds < 10) {
    return `${totalSeconds.toFixed(1)}s`;
  }
  const rounded = Math.round(totalSeconds);
  if (rounded < 60) {
    return `${rounded}s`;
  }
  const mins = Math.floor(rounded / 60);
  const secs = rounded % 60;
  return `${mins}m ${String(secs).padStart(2, "0")}s`;
}

function toWebSources(item: RunTraceSearch): WebSource[] {
  return (item.source_refs ?? []).map((ref) => ({
    id: ref.id,
    title: ref.title,
    url: ref.url || (ref.file_id ? `/api/v1/files/${ref.file_id}/content` : "#"),
    snippet: ref.snippet ?? undefined,
    favicon: ref.favicon ?? undefined,
    kind: ref.kind,
    fileId: ref.file_id ?? undefined,
    versionId: ref.version_id ?? undefined,
    location: ref.location ?? undefined,
  }));
}

function toCitationRef(source: WebSource, index: number): CitationRef {
  if (source.kind === "file") {
    return {
      id: source.id,
      index: index + 1,
      kind: "file",
      label: stripFileExtension(source.title),
      sourceName: source.title,
      title: source.location || source.title,
      snippet: source.snippet || "",
      fileId: source.fileId,
      versionId: source.versionId,
      location: source.location,
    };
  }
  return {
    id: source.id,
    index: index + 1,
    kind: "web",
    label: hostLabel(source.url),
    sourceName: hostLabel(source.url),
    title: source.title,
    snippet: source.snippet || "",
    url: source.url,
  };
}

function FileDiffInline({
  diffs,
  active,
  reduced,
}: {
  diffs: FileDiffSummary[];
  active: boolean;
  reduced: boolean;
}) {
  return (
    <span className="inline-flex flex-wrap items-center gap-x-2 gap-y-0.5" data-testid="file-diff-summary">
      {diffs.map((d) => (
        <span key={d.filename} className="inline-flex items-center gap-1">
          <span className="font-mono text-[11.5px]">
            {active ? <Shimmer reduced={reduced}>{d.filename}</Shimmer> : d.filename}
          </span>
          {d.added > 0 && (
            <span className="font-mono text-[11px] font-medium tabular-nums text-emerald-600 dark:text-emerald-400">
              +{d.added}
            </span>
          )}
          {d.removed > 0 && (
            <span className="font-mono text-[11px] font-medium tabular-nums text-rose-600 dark:text-rose-400">
              -{d.removed}
            </span>
          )}
        </span>
      ))}
    </span>
  );
}

export function RunTrace({
  session,
  runId,
  liveItems,
  active = false,
  durationMs,
  onSelectSource,
}: {
  session: AuthSession;
  runId: string;
  liveItems?: RunTraceItem[];
  active?: boolean;
  durationMs?: number | null;
  onSelectSource?: (citation: CitationRef, siblings: CitationRef[]) => void;
}) {
  const reduced = !!useReducedMotion();
  const [open, setOpen] = useState(false);
  const live = liveItems ?? [];
  const { data: traceDetail } = useQuery({
    queryKey: ["run-trace", session.tenantId, session.principalId, runId],
    queryFn: () => fetchRunTraceDetail(session, runId),
    enabled: !active,
    staleTime: 5 * 60_000,
  });

  const items = useMemo(() => {
    const hydrated = !active && traceDetail?.items && traceDetail.items.length > 0 ? traceDetail.items : null;
    const source = hydrated ?? (live.length > 0 ? live : (traceDetail?.items ?? []));
    return source.filter((item) =>
      item.kind === "thinking" ? item.active || item.text.trim().length > 0 : item.summary.trim().length > 0,
    );
  }, [active, live, traceDetail]);

  if (items.length === 0) {
    return null;
  }

  const latestItem = items[items.length - 1];
  const latestSummary =
    latestItem.kind === "thinking"
      ? latestItem.active
        ? "正在思考"
        : "思考过程"
      : latestItem.summary;
  const activePhase =
    latestItem.kind === "thinking"
      ? "thinking"
      : latestItem.kind === "search"
        ? "searching"
        : latestItem.phase;

  const effectiveDurationMs = durationMs ?? traceDetail?.duration_ms ?? null;
  const formattedDuration = formatDurationMs(effectiveDurationMs);
  const failedRun = !active && traceDetail?.status === "FAILED";
  const statusState: AiStatusState = active
    ? mapPhaseToIconState(activePhase)
    : failedRun
      ? "error"
      : "done";
  const statusLabel = active
    ? "执行中···"
    : failedRun
      ? formattedDuration
        ? `未完成 · ${formattedDuration}`
        : "未完成"
      : formattedDuration
        ? `用时 ${formattedDuration}`
        : "已完成";

  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <CollapsibleTrigger
        aria-label={active ? "展开执行过程" : `执行过程 ${statusLabel}`}
        className="flex w-fit items-center rounded-md text-left outline-none transition-opacity hover:opacity-85 focus-visible:ring-2 focus-visible:ring-ring/50"
      >
        <AiStatus
          state={statusState}
          label={statusLabel}
          timer={active}
          shimmer={active}
          className="h-6 gap-1.5 text-xs"
        />
      </CollapsibleTrigger>

      {/* Collapsed live preview: show latest step summary only while running; collapses cleanly on completion */}
      {!open && active && latestSummary && (
        <div
          data-testid="run-trace-latest-summary"
          className="mt-1 pl-6 text-xs text-muted-foreground"
        >
          {latestItem.kind === "step" && latestItem.file_diffs && latestItem.file_diffs.length > 0 ? (
            <FileDiffInline diffs={latestItem.file_diffs} active reduced={reduced} />
          ) : (
            <span className="block truncate">
              <Shimmer reduced={reduced}>{latestSummary}</Shimmer>
            </span>
          )}
        </div>
      )}

      <CollapsibleContent>
        <div className="mt-2 ml-2 border-l border-border/70 pl-3.5">
          <Trace className="gap-2">
            {items.map((item) => {
              if (item.kind === "thinking") {
                const label = item.active ? "正在思考" : "思考过程";
                return (
                  <TraceCollapsible key={`thinking-${item.round}-${item.sequence}`} defaultOpen={false}>
                    <TraceCollapsibleTrigger hideChevron>
                      <TraceLine status={item.active ? "running" : undefined} className="text-xs">
                        <TraceIcon>
                          {item.active ? (
                            <AiStatusIcon state="thinking" />
                          ) : (
                            <Sparkles className="size-3.5" />
                          )}
                        </TraceIcon>
                        <TraceTitle>
                          {item.active ? <Shimmer reduced={reduced}>{label}</Shimmer> : label}
                        </TraceTitle>
                      </TraceLine>
                    </TraceCollapsibleTrigger>
                    <TraceCollapsibleContent>
                      <div className="whitespace-pre-wrap text-xs leading-relaxed text-muted-foreground [overflow-wrap:anywhere]">
                        {item.text}
                      </div>
                    </TraceCollapsibleContent>
                  </TraceCollapsible>
                );
              }

              if (item.kind === "search") {
                const webSources = toWebSources(item);
                const siblingRefs = webSources.map((s, idx) => toCitationRef(s, idx));
                return (
                  <div key={`search-${item.search_id}`} data-testid={`run-trace-search-${item.search_kind}`}>
                    <WebSearch
                      compact
                      searchKind={item.search_kind}
                      status={item.status}
                      label={item.summary}
                      sources={webSources}
                      defaultOpen={false}
                      onSourceSelect={
                        onSelectSource
                          ? (clicked) => {
                              const idx = webSources.findIndex((s) => s.id === clicked.id);
                              const chosen = siblingRefs[idx >= 0 ? idx : 0] ?? toCitationRef(clicked, 0);
                              onSelectSource(chosen, siblingRefs);
                            }
                          : undefined
                      }
                    />
                  </div>
                );
              }

              const hasDiffs = Boolean(item.file_diffs && item.file_diffs.length > 0);
              return (
                <TraceLine
                  key={item.step_id ? `step-${item.step_id}` : `step-${item.sequence}-${item.summary}`}
                  status={item.active ? "running" : undefined}
                  className="text-xs"
                >
                  <TraceIcon>
                    {item.active ? (
                      <AiStatusIcon state={mapPhaseToIconState(item.phase)} />
                    ) : (
                      <StepPhaseIcon phase={item.phase} hasDiffs={hasDiffs} />
                    )}
                  </TraceIcon>
                  <TraceTitle>
                    {hasDiffs && item.file_diffs ? (
                      <FileDiffInline diffs={item.file_diffs} active={item.active} reduced={reduced} />
                    ) : item.active ? (
                      <Shimmer reduced={reduced}>{item.summary}</Shimmer>
                    ) : (
                      item.summary
                    )}
                  </TraceTitle>
                </TraceLine>
              );
            })}
          </Trace>
        </div>
      </CollapsibleContent>
    </Collapsible>
  );
}
