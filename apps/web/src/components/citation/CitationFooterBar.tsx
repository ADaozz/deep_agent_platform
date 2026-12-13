"use client";

import React, { useMemo, useState } from "react";

import { InlineCitationPill } from "@/components/citation/InlineCitationPill";
import { type CitationRef, groupCitationsBySource } from "@/components/citation/types";

const DEFAULT_MAX_VISIBLE = 2;

/**
 * Compact paper-style cited files strip rendered at the end of an assistant answer:
 * collapses unique cited documents into inline bubbles with a `··· +N` overflow pill.
 */
export function CitationFooterBar({
  citations,
  onSelect,
  maxVisible = DEFAULT_MAX_VISIBLE,
}: {
  citations: CitationRef[];
  onSelect: (citation: CitationRef) => void;
  maxVisible?: number;
}) {
  const [expanded, setExpanded] = useState(false);
  const groups = useMemo(() => groupCitationsBySource(citations), [citations]);

  if (groups.length === 0) return null;

  const hiddenCount = Math.max(0, groups.length - maxVisible);
  const visibleGroups = expanded || hiddenCount === 0 ? groups : groups.slice(0, maxVisible);

  return (
    <div
      data-slot="citation-footer-bar"
      aria-label="引用文件"
      className="flex flex-wrap items-center gap-1.5 pt-1"
    >
      <span className="text-[11px] font-medium text-muted-foreground">引用</span>
      {visibleGroups.map((group) => (
        <InlineCitationPill
          key={group.groupKey}
          variant="source"
          citations={group.citations}
          onSelect={onSelect}
        />
      ))}
      {hiddenCount > 0 && !expanded && (
        <button
          type="button"
          data-slot="citation-footer-more"
          aria-label={`展开其余 ${hiddenCount} 个引用来源`}
          onClick={() => setExpanded(true)}
          className="inline-flex cursor-pointer items-center rounded-full border border-black/[0.06] bg-neutral-200/65 px-2 py-0.5 text-[11px] font-medium tabular-nums leading-4 text-neutral-600 transition-colors hover:bg-neutral-300/80 hover:text-neutral-900 dark:border-white/[0.08] dark:bg-neutral-800/85 dark:text-neutral-300 dark:hover:bg-neutral-700/90"
        >
          ··· +{hiddenCount}
        </button>
      )}
      {hiddenCount > 0 && expanded && (
        <button
          type="button"
          onClick={() => setExpanded(false)}
          className="inline-flex cursor-pointer items-center rounded-full px-2 py-0.5 text-[11px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
        >
          收起
        </button>
      )}
    </div>
  );
}
