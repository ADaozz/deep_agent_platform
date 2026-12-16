"use client";

import { ChevronLeft, ChevronRight, LocateFixed } from "lucide-react";
import React, { useEffect, useMemo, useRef, useState } from "react";

import {
  findRawMatchRange,
  locateTextCitationPage,
  paginateTextDocument,
} from "@/components/citation/viewers/highlightMatch";

export function TextDocumentViewer({
  text,
  highlightText,
  location,
  jumpNonce = 0,
  codeMode = false,
}: {
  text: string;
  highlightText?: string;
  location?: string;
  jumpNonce?: number;
  codeMode?: boolean;
}) {
  const scrollWrapRef = useRef<HTMLDivElement>(null);
  const markRef = useRef<HTMLElement>(null);

  const pages = useMemo(() => paginateTextDocument(text), [text]);
  const targetPage = useMemo(
    () => locateTextCitationPage(pages, highlightText, location),
    [pages, highlightText, location],
  );
  const [currentPage, setCurrentPage] = useState<number>(targetPage);

  // Immediately jump to the cited page whenever citation / top tab changes.
  useEffect(() => {
    setCurrentPage(targetPage);
  }, [targetPage, highlightText, location, jumpNonce]);

  const activePage = pages[currentPage - 1] ?? pages[0];
  const match = useMemo(
    () => (currentPage === targetPage ? findRawMatchRange(activePage.text, highlightText) : null),
    [activePage.text, currentPage, targetPage, highlightText],
  );

  // Scroll highlighted excerpt into center of view whenever active page or tab changes.
  useEffect(() => {
    if (currentPage === targetPage && markRef.current) {
      requestAnimationFrame(() => {
        markRef.current?.scrollIntoView?.({ block: "center", behavior: "smooth" });
      });
    } else if (scrollWrapRef.current) {
      scrollWrapRef.current.scrollTop = 0;
    }
  }, [currentPage, targetPage, match, jumpNonce]);

  const goPage = (next: number) => {
    const clamped = Math.min(pages.length, Math.max(1, next));
    setCurrentPage(clamped);
  };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center justify-between border-b border-border/60 px-3 py-1.5 text-xs text-muted-foreground">
        <div className="flex items-center gap-1">
          <button
            type="button"
            aria-label="上一页"
            disabled={currentPage <= 1}
            onClick={() => goPage(currentPage - 1)}
            className="rounded p-1 hover:bg-muted hover:text-foreground disabled:opacity-35"
          >
            <ChevronLeft className="size-3.5" />
          </button>
          <span className="tabular-nums">
            第 {currentPage} / {pages.length} 页
          </span>
          <span className="ml-1 hidden text-[11px] text-muted-foreground/80 sm:inline tabular-nums">
            (行 {activePage.startLine}–{activePage.endLine})
          </span>
          <button
            type="button"
            aria-label="下一页"
            disabled={currentPage >= pages.length}
            onClick={() => goPage(currentPage + 1)}
            className="rounded p-1 hover:bg-muted hover:text-foreground disabled:opacity-35"
          >
            <ChevronRight className="size-3.5" />
          </button>
        </div>

        {highlightText && (
          <button
            type="button"
            onClick={() => {
              setCurrentPage(targetPage);
              requestAnimationFrame(() => {
                markRef.current?.scrollIntoView?.({ block: "center", behavior: "smooth" });
              });
            }}
            className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] hover:bg-muted hover:text-foreground"
          >
            <LocateFixed className="size-3" /> 跳转引用（第 {targetPage} 页）
          </button>
        )}
      </div>

      <div ref={scrollWrapRef} className="flex-1 overflow-auto bg-neutral-100/70 p-4 dark:bg-neutral-900/50">
        <div
          data-text-page={currentPage}
          className={`mx-auto min-h-[min(760px,72vh)] rounded-lg border border-black/10 shadow-sm dark:border-white/15 ${
            codeMode
              ? "max-w-[960px] bg-neutral-50 px-4 py-5 font-mono text-[12.5px] leading-6 text-neutral-900 dark:bg-neutral-950 dark:text-neutral-100"
              : "max-w-[760px] bg-white px-7 py-8 text-[13px] leading-7 text-neutral-900 dark:bg-neutral-950 dark:text-neutral-100"
          }`}
        >
          {codeMode && !match ? (
            <div className="space-y-0">
              {activePage.text.split("\n").map((line, idx) => (
                <div key={idx} className="flex gap-4">
                  <span className="w-10 shrink-0 select-none text-right text-[11px] tabular-nums text-muted-foreground/60">
                    {activePage.startLine + idx}
                  </span>
                  <span className="min-w-0 flex-1 whitespace-pre-wrap break-all">{line || " "}</span>
                </div>
              ))}
            </div>
          ) : (
            <div className={codeMode ? "whitespace-pre-wrap break-all font-mono" : "whitespace-pre-wrap break-words font-sans"}>
              {match ? (
                <>
                  {activePage.text.slice(0, match[0])}
                  <mark
                    ref={markRef}
                    data-citation-highlight="true"
                    className="rounded-xs bg-amber-300/55 px-0.5 text-inherit ring-1 ring-amber-500/80"
                  >
                    {activePage.text.slice(match[0], match[1])}
                  </mark>
                  {activePage.text.slice(match[1])}
                </>
              ) : (
                activePage.text
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
