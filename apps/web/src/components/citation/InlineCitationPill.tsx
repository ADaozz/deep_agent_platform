"use client";

import { Brain, ChevronLeft, ChevronRight, FileSpreadsheet, FileText, Presentation } from "lucide-react";
import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";

import { type CitationRef, openExternalWebCitation } from "@/components/citation/types";
import { WebsiteFavicon } from "@/components/citation/WebsiteFavicon";
import { cn } from "@/lib/utils";

function badgeTone(citation: CitationRef): string {
  if (citation.kind === "web") {
    return "bg-sky-500/15 text-sky-600 dark:bg-sky-400/20 dark:text-sky-300";
  }
  if (citation.kind === "memory") {
    return "bg-violet-500/15 text-violet-600 dark:bg-violet-400/20 dark:text-violet-300";
  }
  const lower = citation.sourceName.toLowerCase();
  if (lower.endsWith(".pdf")) {
    return "bg-rose-500/15 text-rose-600 dark:bg-rose-400/20 dark:text-rose-300";
  }
  if (lower.endsWith(".xlsx") || lower.endsWith(".xls") || lower.endsWith(".csv")) {
    return "bg-emerald-500/15 text-emerald-600 dark:bg-emerald-400/20 dark:text-emerald-300";
  }
  if (lower.endsWith(".pptx") || lower.endsWith(".ppt")) {
    return "bg-amber-500/15 text-amber-600 dark:bg-amber-400/20 dark:text-amber-300";
  }
  return "bg-blue-500/15 text-blue-600 dark:bg-blue-400/20 dark:text-blue-300";
}

export function SourceBadgeIcon({ citation, size = "sm" }: { citation: CitationRef; size?: "sm" | "md" }) {
  const box = size === "sm" ? "size-3.5" : "size-5";
  const glyph = size === "sm" ? "size-2.5" : "size-3";
  const tone = badgeTone(citation);

  if (citation.kind === "web") {
    return (
      <WebsiteFavicon
        url={citation.url}
        host={citation.sourceName}
        favicon={citation.favicon}
        size={size === "sm" ? 14 : 20}
      />
    );
  }
  if (citation.kind === "memory") {
    return (
      <span className={cn("inline-flex shrink-0 items-center justify-center rounded-full", tone, box)}>
        <Brain className={glyph} />
      </span>
    );
  }

  const lower = citation.sourceName.toLowerCase();
  if (lower.endsWith(".xlsx") || lower.endsWith(".xls") || lower.endsWith(".csv")) {
    return (
      <span className={cn("inline-flex shrink-0 items-center justify-center rounded-full", tone, box)}>
        <FileSpreadsheet className={glyph} />
      </span>
    );
  }
  if (lower.endsWith(".pptx") || lower.endsWith(".ppt")) {
    return (
      <span className={cn("inline-flex shrink-0 items-center justify-center rounded-full", tone, box)}>
        <Presentation className={glyph} />
      </span>
    );
  }
  return (
    <span className={cn("inline-flex shrink-0 items-center justify-center rounded-full", tone, box)}>
      <FileText className={glyph} />
    </span>
  );
}

export function InlineCitationPill({
  citations,
  onSelect,
  variant = "inline",
  className,
}: {
  citations: CitationRef[];
  onSelect?: (citation: CitationRef) => void;
  variant?: "inline" | "source";
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);
  const [coords, setCoords] = useState<{ top: number; left: number; above: boolean } | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const closeTimerRef = useRef<number | undefined>(undefined);

  const safeIndex = Math.min(activeIndex, Math.max(0, citations.length - 1));
  const primary = citations[0];
  const current = citations[safeIndex] ?? primary;

  useEffect(() => () => window.clearTimeout(closeTimerRef.current), []);

  useLayoutEffect(() => {
    if (!open || !triggerRef.current) return;
    const rect = triggerRef.current.getBoundingClientRect();
    const cardWidth = Math.min(340, window.innerWidth - 24);
    const estimatedHeight = 190;
    const spaceBelow = window.innerHeight - rect.bottom;
    const above = spaceBelow < estimatedHeight && rect.top > estimatedHeight;
    const left = Math.max(12, Math.min(rect.left, window.innerWidth - cardWidth - 12));
    const top = above ? Math.max(12, rect.top - 8) : Math.min(window.innerHeight - 12, rect.bottom + 8);
    setCoords({ top, left, above });
  }, [open, safeIndex]);

  if (!primary || !current) return null;

  const scheduleClose = () => {
    window.clearTimeout(closeTimerRef.current);
    closeTimerRef.current = window.setTimeout(() => setOpen(false), 140);
  };

  const cancelClose = () => {
    window.clearTimeout(closeTimerRef.current);
    setOpen(true);
  };

  const extraCount = citations.length - 1;
  const isSourcePill = variant === "source";
  const showNumberBadge = !isSourcePill && typeof primary.index === "number";

  return (
    <span className="inline-flex align-baseline">
      <button
        ref={triggerRef}
        type="button"
        data-slot={isSourcePill ? "citation-source-pill" : "inline-citation-pill"}
        data-citation-index={primary.index}
        aria-label={`查看来源 ${primary.sourceName}`}
        onMouseEnter={cancelClose}
        onMouseLeave={scheduleClose}
        onFocus={cancelClose}
        onBlur={scheduleClose}
        onClick={(e) => {
          e.preventDefault();
          e.stopPropagation();
          setOpen(false);
          if (openExternalWebCitation(current)) return;
          onSelect?.(current);
        }}
        className={cn(
          "inline-flex cursor-pointer items-center gap-1 rounded-full border border-black/[0.06] bg-neutral-200/75 px-2 py-0.5 text-[11px] font-medium leading-4 text-neutral-700 transition-colors hover:bg-neutral-300/85 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50 dark:border-white/[0.08] dark:bg-neutral-800/95 dark:text-neutral-200 dark:hover:bg-neutral-700/95",
          isSourcePill ? "max-w-[200px]" : "mx-0.5 max-w-[186px] align-[0.06em]",
          className,
        )}
      >
        {showNumberBadge && (
          <span
            data-slot="citation-index"
            className="shrink-0 text-[10px] font-semibold tabular-nums opacity-75"
          >
            {primary.index}
          </span>
        )}
        <SourceBadgeIcon citation={primary} size="sm" />
        <span className="truncate">{isSourcePill ? primary.sourceName : primary.label}</span>
        {extraCount > 0 && (
          <span className="shrink-0 tabular-nums opacity-70">
            {isSourcePill ? `${citations.length}处` : `+${extraCount}`}
          </span>
        )}
      </button>

      {open &&
        coords &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            role="tooltip"
            data-slot="citation-hover-card"
            onMouseEnter={cancelClose}
            onMouseLeave={scheduleClose}
            style={{
              position: "fixed",
              left: coords.left,
              top: coords.top,
              transform: coords.above ? "translateY(-100%)" : undefined,
              zIndex: 80,
            }}
            className="w-[min(21.5rem,calc(100vw-1.5rem))] rounded-2xl border border-black/[0.08] bg-white p-3.5 text-left shadow-xl dark:border-white/[0.1] dark:bg-neutral-900"
          >
            <div className="mb-2 flex items-center justify-between gap-2">
              <div className="flex min-w-0 items-center gap-2 text-xs text-muted-foreground">
                <SourceBadgeIcon citation={current} size="md" />
                <span className="truncate font-medium text-foreground/85">{current.sourceName}</span>
              </div>
              {citations.length > 1 && (
                <div className="flex shrink-0 items-center gap-0.5 text-[11px] text-muted-foreground">
                  <button
                    type="button"
                    aria-label="上一条引用"
                    onClick={(e) => {
                      e.stopPropagation();
                      setActiveIndex((i) => (i - 1 + citations.length) % citations.length);
                    }}
                    className="rounded p-0.5 hover:bg-muted hover:text-foreground"
                  >
                    <ChevronLeft className="size-3.5" />
                  </button>
                  <span className="tabular-nums">
                    {safeIndex + 1}/{citations.length}
                  </span>
                  <button
                    type="button"
                    aria-label="下一条引用"
                    onClick={(e) => {
                      e.stopPropagation();
                      setActiveIndex((i) => (i + 1) % citations.length);
                    }}
                    className="rounded p-0.5 hover:bg-muted hover:text-foreground"
                  >
                    <ChevronRight className="size-3.5" />
                  </button>
                </div>
              )}
            </div>

            <button
              type="button"
              onClick={(e) => {
                e.preventDefault();
                e.stopPropagation();
                setOpen(false);
                if (openExternalWebCitation(current)) return;
                onSelect?.(current);
              }}
              className="block w-full space-y-1.5 rounded-xl text-left outline-none transition-opacity hover:opacity-90 focus-visible:ring-2 focus-visible:ring-ring/50"
            >
              <div className="flex items-center gap-1.5 truncate text-[13px] font-semibold text-foreground">
                {typeof current.index === "number" && (
                  <span className="inline-flex size-4 shrink-0 items-center justify-center rounded-full bg-muted text-[10px] font-semibold tabular-nums text-muted-foreground">
                    {current.index}
                  </span>
                )}
                <span className="truncate">{current.title}</span>
              </div>
              <p className="line-clamp-4 whitespace-pre-wrap text-xs leading-relaxed text-muted-foreground [overflow-wrap:anywhere]">
                {current.snippet}
              </p>
            </button>
          </div>,
          document.body,
        )}
    </span>
  );
}
