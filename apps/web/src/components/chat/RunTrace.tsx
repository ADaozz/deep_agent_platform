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
  type RunTraceCommandItem,
  type RunTraceItem,
  type RunTraceSearch,
  type RunTraceStep,
  fetchRunTraceDetail,
} from "@/lib/api";

function formatStepSummary(item: RunTraceStep): string {
  if (item.phase === "executing") {
    const match = /^(Running|Ran)\s+(\d+)\s+commands?$/i.exec(item.summary.trim());
    if (match) {
      const isRunning = match[1].toLowerCase() === "running";
      const count = Number(match[2]);
      if (count === 1) {
        const label = item.commands?.[0]?.label?.trim() || "运行工作区命令";
        return `${isRunning ? "正在" : "已"}${label}`;
      }
      return isRunning ? `正在执行 ${count} 条命令` : `已执行 ${count} 条命令`;
    }
  }
  return item.summary;
}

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

function StepDuration({ durationMs }: { durationMs?: number | null }) {
  const formatted = formatDurationMs(durationMs);
  if (!formatted) return null;
  return (
    <span className="ml-1.5 text-[11px] tabular-nums text-muted-foreground/75" data-testid="trace-item-duration">
      {formatted}
    </span>
  );
}

function FileDiffExpanded({ diffs }: { diffs: FileDiffSummary[] }) {
  return (
    <div className="space-y-2 py-1" data-testid="file-diff-expanded">
      {diffs.map((d) => {
        const lines = d.lines ?? [];
        if (lines.length === 0) return null;
        return (
          <div
            key={d.filename}
            className="overflow-hidden rounded-md border border-border/70 bg-muted/25 font-mono text-[11px] leading-5"
          >
            <div className="flex items-center justify-between border-b border-border/60 bg-muted/40 px-2.5 py-1 text-[11px] text-muted-foreground">
              <span className="truncate font-medium text-foreground/85">{d.filename}</span>
              <span className="inline-flex shrink-0 items-center gap-1.5 tabular-nums">
                {d.added > 0 && <span className="text-emerald-600 dark:text-emerald-400">+{d.added}</span>}
                {d.removed > 0 && <span className="text-rose-600 dark:text-rose-400">-{d.removed}</span>}
              </span>
            </div>
            <div className="max-h-60 overflow-auto">
              {lines.map((ln, idx) => {
                const isAdd = ln.type === "add";
                const isDel = ln.type === "del";
                return (
                  <div
                    key={`${d.filename}-${idx}`}
                    className={
                      isAdd
                        ? "flex bg-emerald-500/10 text-emerald-800 dark:text-emerald-200"
                        : isDel
                          ? "flex bg-rose-500/10 text-rose-800 dark:text-rose-200"
                          : "flex text-muted-foreground"
                    }
                  >
                    <span className="w-9 shrink-0 select-none border-r border-border/40 px-1.5 text-right text-[10px] tabular-nums opacity-65">
                      {ln.old_line ?? ""}
                    </span>
                    <span className="w-9 shrink-0 select-none border-r border-border/40 px-1.5 text-right text-[10px] tabular-nums opacity-65">
                      {ln.new_line ?? ""}
                    </span>
                    <span className="w-4 shrink-0 select-none text-center font-semibold">
                      {isAdd ? "+" : isDel ? "-" : " "}
                    </span>
                    <span className="min-w-0 flex-1 whitespace-pre pr-2">{ln.text}</span>
                  </div>
                );
              })}
            </div>
          </div>
        );
      })}
    </div>
  );
}

function CommandListExpanded({ commands }: { commands: RunTraceCommandItem[] }) {
  return (
    <div
      className="space-y-1 py-0.5 text-[11px]"
      data-testid="run-trace-commands-expanded"
    >
      {commands.map((cmd, idx) => {
        const dur = formatDurationMs(cmd.duration_ms);
        return (
          <div key={cmd.id || idx} className="flex items-center justify-between gap-2 text-muted-foreground">
            <span className="inline-flex min-w-0 items-center gap-1.5 truncate">
              <span
                className={
                  cmd.status === "error"
                    ? "size-1.5 shrink-0 rounded-full bg-destructive"
                    : cmd.status === "running"
                      ? "size-1.5 shrink-0 animate-pulse rounded-full bg-amber-500"
                      : "size-1.5 shrink-0 rounded-full bg-emerald-500"
                }
              />
              <span className="truncate text-foreground/85">{cmd.label}</span>
            </span>
            {dur && <span className="shrink-0 tabular-nums text-muted-foreground/75">{dur}</span>}
          </div>
        );
      })}
    </div>
  );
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
      : latestItem.kind === "step"
        ? formatStepSummary(latestItem)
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

  const renderSearchItem = (searchItem: RunTraceSearch, keyPrefix: string) => {
    const webSources = toWebSources(searchItem);
    const siblingRefs = webSources.map((s, idx) => toCitationRef(s, idx));
    const searchDur = !searchItem.active ? formatDurationMs(searchItem.duration_ms) : null;
    const searchLabel = searchDur ? `${searchItem.summary} · ${searchDur}` : searchItem.summary;
    return (
      <div
        key={`${keyPrefix}-search-${searchItem.search_id}`}
        data-testid={`run-trace-search-${searchItem.search_kind}`}
      >
        <WebSearch
          compact
          searchKind={searchItem.search_kind}
          status={searchItem.status}
          label={searchLabel}
          sources={webSources}
          defaultOpen={false}
          onSourceSelect={
            onSelectSource && searchItem.search_kind === "file"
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
  };

  const prevItem = items.length >= 2 ? items[items.length - 2] : null;
  const liveSearchItem: RunTraceSearch | null =
    latestItem.kind === "search"
      ? latestItem
      : latestItem.kind === "thinking" && prevItem?.kind === "search"
        ? prevItem
        : null;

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

      {/* Collapsed live preview: show WebSearch capsule / latest step summary while running; collapses cleanly on completion */}
      {!open && active && latestSummary && (
        <div
          data-testid="run-trace-latest-summary"
          className="mt-1 pl-6 text-xs text-muted-foreground"
        >
          {latestItem.kind === "search" ? (
            renderSearchItem(latestItem, "live")
          ) : liveSearchItem !== null ? (
            <div className="space-y-1.5">
              {renderSearchItem(liveSearchItem, "live")}
              <span className="block truncate">
                <Shimmer reduced={reduced}>{latestSummary}</Shimmer>
              </span>
            </div>
          ) : latestItem.kind === "step" && latestItem.file_diffs && latestItem.file_diffs.length > 0 ? (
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
                          {!item.active && <StepDuration durationMs={item.duration_ms} />}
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
                return renderSearchItem(item, "trace");
              }

              const hasDiffs = Boolean(item.file_diffs && item.file_diffs.length > 0);
              const hasExpandableDiff = Boolean(
                item.file_diffs && item.file_diffs.some((d) => Array.isArray(d.lines) && d.lines.length > 0),
              );
              const hasExpandableCommands = Boolean(item.commands && item.commands.length > 1);
              const displaySummary = formatStepSummary(item);
              const stepKey = item.step_id ? `step-${item.step_id}` : `step-${item.sequence}-${displaySummary}`;
              const stepRow = (
                <TraceLine status={item.active ? "running" : undefined} className="text-xs">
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
                      <Shimmer reduced={reduced}>{displaySummary}</Shimmer>
                    ) : (
                      displaySummary
                    )}
                    {!item.active && <StepDuration durationMs={item.duration_ms} />}
                  </TraceTitle>
                </TraceLine>
              );

              if (hasExpandableDiff && item.file_diffs) {
                return (
                  <TraceCollapsible key={stepKey} defaultOpen={false}>
                    <TraceCollapsibleTrigger hideChevron>{stepRow}</TraceCollapsibleTrigger>
                    <TraceCollapsibleContent>
                      <FileDiffExpanded diffs={item.file_diffs} />
                    </TraceCollapsibleContent>
                  </TraceCollapsible>
                );
              }

              if (hasExpandableCommands && item.commands) {
                return (
                  <TraceCollapsible key={stepKey} defaultOpen={false}>
                    <TraceCollapsibleTrigger hideChevron>{stepRow}</TraceCollapsibleTrigger>
                    <TraceCollapsibleContent>
                      <CommandListExpanded commands={item.commands} />
                    </TraceCollapsibleContent>
                  </TraceCollapsible>
                );
              }

              return <React.Fragment key={stepKey}>{stepRow}</React.Fragment>;
            })}
          </Trace>
        </div>
      </CollapsibleContent>
    </Collapsible>
  );
}
