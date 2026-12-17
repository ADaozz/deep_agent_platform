"use client";

import { ChevronDown, ChevronUp } from "lucide-react";
import React, { useMemo, useState } from "react";

import { InlineCitationPill, SourceBadgeIcon } from "@/components/citation/InlineCitationPill";
import { type CitationRef, type CitedSourceGroup, groupCitationsBySource } from "@/components/citation/types";

const DEFAULT_MAX_VISIBLE = 2;

function StackedSourcePreview({ groups }: { groups: CitedSourceGroup[] }) {
  return (
    <span aria-hidden className="inline-flex items-center -space-x-1.5">
      {groups.map((group) => (
        <span
          key={group.groupKey}
          className="inline-flex size-4 items-center justify-center rounded-full bg-background ring-[1.5px] ring-background"
        >
          <SourceBadgeIcon citation={group.primary} size="sm" />
        </span>
      ))}
    </span>
  );
}

/**
 * Compact paper-style cited sources strip rendered at the end of an assistant answer:
 * collapses unique cited documents/links into inline bubbles with a collapsible source-stack capsule.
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
  const hiddenGroups = hiddenCount > 0 ? groups.slice(maxVisible) : [];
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
          aria-expanded={false}
          aria-label={`展开其余 ${hiddenCount} 个引用来源`}
          onClick={() => setExpanded(true)}
          className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-border/75 bg-muted/60 py-0.5 pl-1 pr-2 text-[11px] font-medium leading-4 text-muted-foreground transition-all hover:border-border hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
        >
          <StackedSourcePreview groups={hiddenGroups.slice(0, 3)} />
          <span className="tabular-nums">+{hiddenCount}</span>
          <ChevronDown className="size-3 opacity-75" />
        </button>
      )}
      {hiddenCount > 0 && expanded && (
        <button
          type="button"
          data-slot="citation-footer-collapse"
          aria-expanded={true}
          onClick={() => setExpanded(false)}
          className="inline-flex cursor-pointer items-center gap-1 rounded-full border border-border/75 bg-muted/60 px-2 py-0.5 text-[11px] font-medium leading-4 text-muted-foreground transition-all hover:border-border hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50"
        >
          <span>收起</span>
          <ChevronUp className="size-3 opacity-75" />
        </button>
      )}
    </div>
  );
}
