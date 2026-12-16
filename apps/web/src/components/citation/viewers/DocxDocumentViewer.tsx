"use client";

import { ChevronLeft, ChevronRight, Loader2, LocateFixed } from "lucide-react";
import React, { useCallback, useEffect, useRef, useState } from "react";

import {
  findRawMatchRange,
  parseTargetParagraph,
  parseTargetTableRow,
} from "@/components/citation/viewers/highlightMatch";

function clearExistingHighlights(container: HTMLElement) {
  const marks = Array.from(container.querySelectorAll<HTMLElement>('mark[data-citation-highlight="true"]'));
  for (const mark of marks) {
    const parent = mark.parentNode;
    if (!parent) continue;
    parent.replaceChild(document.createTextNode(mark.textContent || ""), mark);
    parent.normalize();
  }
  const blocks = Array.from(container.querySelectorAll<HTMLElement>('[data-citation-highlight="true"]'));
  for (const block of blocks) {
    delete block.dataset.citationHighlight;
    block.style.backgroundColor = "";
    block.style.boxShadow = "";
    block.style.borderRadius = "";
  }
}

function highlightTextInElement(el: HTMLElement, range: [number, number]): HTMLElement | null {
  const [start, end] = range;
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  const textNodes: Text[] = [];
  let node: Node | null;
  while ((node = walker.nextNode())) {
    if (node.nodeValue) textNodes.push(node as Text);
  }

  let offset = 0;
  let firstMark: HTMLElement | null = null;
  for (const textNode of textNodes) {
    const val = textNode.nodeValue || "";
    const nodeStart = offset;
    const nodeEnd = offset + val.length;
    offset = nodeEnd;

    const overlapStart = Math.max(start, nodeStart);
    const overlapEnd = Math.min(end, nodeEnd);
    if (overlapStart >= overlapEnd) continue;

    const localStart = overlapStart - nodeStart;
    const localEnd = overlapEnd - nodeStart;
    const before = val.slice(0, localStart);
    const middle = val.slice(localStart, localEnd);
    const after = val.slice(localEnd);

    const frag = document.createDocumentFragment();
    if (before) frag.appendChild(document.createTextNode(before));
    const mark = document.createElement("mark");
    mark.dataset.citationHighlight = "true";
    mark.style.backgroundColor = "rgba(251, 191, 36, 0.5)";
    mark.style.color = "inherit";
    mark.style.borderRadius = "3px";
    mark.style.padding = "1px 2px";
    mark.style.boxShadow = "0 0 0 1px rgba(245, 158, 11, 0.8)";
    mark.textContent = middle;
    if (!firstMark) firstMark = mark;
    frag.appendChild(mark);
    if (after) frag.appendChild(document.createTextNode(after));

    textNode.parentNode?.replaceChild(frag, textNode);
  }
  return firstMark;
}

export function DocxDocumentViewer({
  blob,
  filename,
  highlightText,
  location,
  jumpNonce = 0,
  zoom = 1,
}: {
  blob: Blob;
  filename: string;
  highlightText?: string;
  location?: string;
  jumpNonce?: number;
  zoom?: number;
}) {
  const scrollWrapRef = useRef<HTMLDivElement>(null);
  const hostRef = useRef<HTMLDivElement>(null);
  const firstHighlightRef = useRef<HTMLElement | null>(null);
  const sectionRefs = useRef<HTMLElement[]>([]);
  const virtualPageHeightRef = useRef<number>(720);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [renderVersion, setRenderVersion] = useState(0);
  const [hasHighlight, setHasHighlight] = useState(false);
  const [pageMeta, setPageMeta] = useState<{ current: number; total: number }>({ current: 1, total: 1 });

  // Effect 1: Render the original Word document ONCE per blob (never reload on tab clicks).
  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(false);
    setHasHighlight(false);
    firstHighlightRef.current = null;
    sectionRefs.current = [];

    async function renderDocx() {
      const container = hostRef.current;
      if (!container) return;
      container.innerHTML = "";
      try {
        const docx = await import("docx-preview");
        if (!active) return;
        await docx.renderAsync(blob, container, undefined, {
          className: "dap-docx",
          inWrapper: true,
          ignoreWidth: true,
          ignoreHeight: true,
          ignoreFonts: false,
          breakPages: true,
          useBase64URL: true,
        });
        if (!active) return;

        // Present each Word page with authentic A4 document sheet proportions and crisp CJK typography.
        const wrapper = container.querySelector<HTMLElement>(".dap-docx-wrapper");
        if (wrapper) {
          wrapper.style.background = "transparent";
          wrapper.style.padding = "16px";
          wrapper.style.display = "flex";
          wrapper.style.flexDirection = "column";
          wrapper.style.gap = "16px";
          wrapper.style.alignItems = "center";
        }
        const availWidth = Math.max(320, Math.min((scrollWrapRef.current?.clientWidth || 520) - 32, 760));
        const a4Height = Math.round(availWidth * 1.414);
        virtualPageHeightRef.current = a4Height;

        const sections = Array.from(container.querySelectorAll<HTMLElement>("section.dap-docx"));
        sections.forEach((sec) => {
          sec.style.width = "100%";
          sec.style.maxWidth = "760px";
          sec.style.minHeight = `${a4Height}px`;
          sec.style.margin = "0";
          sec.style.padding = "36px 32px";
          sec.style.borderRadius = "8px";
          sec.style.background = "#ffffff";
          sec.style.color = "#171717";
          sec.style.border = "1px solid rgba(0,0,0,0.08)";
          sec.style.boxShadow = "0 2px 10px rgba(0,0,0,0.12)";
          sec.style.boxSizing = "border-box";
          sec.style.fontFamily = '"PingFang SC", "Microsoft YaHei", "Segoe UI", sans-serif';
          sec.style.overflowX = "auto";
        });

        sectionRefs.current = sections;
        setLoading(false);
        setRenderVersion((v) => v + 1);
      } catch {
        if (active) {
          setError(true);
          setLoading(false);
        }
      }
    }

    void renderDocx();
    return () => {
      active = false;
    };
  }, [blob]);

  // Effect 2: Instantaneously update highlight and jump to the cited page on citation / tab switches.
  useEffect(() => {
    if (loading || error || renderVersion === 0) return;
    const container = hostRef.current;
    if (!container) return;

    clearExistingHighlights(container);
    firstHighlightRef.current = null;

    let targetEl: HTMLElement | null = null;
    const sections = sectionRefs.current;

    // 1. Check table row hint ("表 t · 行 n") first when present.
    const tableHint = parseTargetTableRow(location);
    if (tableHint.table && tableHint.row) {
      const tables = Array.from(container.querySelectorAll<HTMLTableElement>("section.dap-docx table"));
      const tbl = tables[tableHint.table - 1];
      const row = tbl?.rows?.[tableHint.row - 1];
      if (row) {
        if (highlightText) {
          for (const cell of Array.from(row.cells)) {
            const match = findRawMatchRange(cell.textContent || "", highlightText);
            if (match) {
              targetEl = highlightTextInElement(cell, match) ?? cell;
              break;
            }
          }
        }
        if (!targetEl) {
          row.dataset.citationHighlight = "true";
          row.style.backgroundColor = "rgba(251, 191, 36, 0.35)";
          row.style.boxShadow = "inset 0 0 0 1px rgba(245, 158, 11, 0.75)";
          targetEl = row;
        }
      }
    }

    // 2. Prioritize matching the exact paragraph index if location specifies "段落 N".
    const paraNum = parseTargetParagraph(location);
    const allParas = Array.from(container.querySelectorAll<HTMLElement>("section.dap-docx p"));
    const nonEmptyParas = allParas.filter((p) => (p.textContent || "").trim().length > 0);
    if (!targetEl && paraNum && highlightText) {
      const candidates = [allParas[paraNum - 1], nonEmptyParas[paraNum - 1]].filter(
        (el): el is HTMLElement => Boolean(el),
      );
      for (const candidate of candidates) {
        const match = findRawMatchRange(candidate.textContent || "", highlightText);
        if (match) {
          targetEl = highlightTextInElement(candidate, match) ?? candidate;
          break;
        }
      }
    }

    // 3. Scan all rendered blocks for exact cited clause match.
    if (!targetEl && highlightText) {
      const blocks = Array.from(container.querySelectorAll<HTMLElement>("p, td, th, li, h1, h2, h3, h4"));
      for (const block of blocks) {
        const raw = block.textContent || "";
        const match = findRawMatchRange(raw, highlightText);
        if (match) {
          targetEl = highlightTextInElement(block, match) ?? block;
          break;
        }
      }
    }

    // 4. Fallback to paragraph index highlight when exact text wasn't matched.
    if (!targetEl && paraNum) {
      const para = nonEmptyParas[paraNum - 1] ?? allParas[paraNum - 1];
      if (para) {
        para.dataset.citationHighlight = "true";
        para.style.backgroundColor = "rgba(251, 191, 36, 0.38)";
        para.style.borderRadius = "4px";
        para.style.boxShadow = "0 0 0 1px rgba(245, 158, 11, 0.7)";
        targetEl = para;
      }
    }

    // Compute total & target page (supports both explicit Word page breaks and flowing multi-page docs).
    let totalPages = Math.max(1, sections.length);
    let foundPage = 1;
    if (sections.length > 1) {
      if (targetEl) {
        const parentSection = targetEl.closest("section.dap-docx");
        const idx = parentSection ? sections.indexOf(parentSection as HTMLElement) : -1;
        if (idx >= 0) foundPage = idx + 1;
      }
    } else if (sections.length === 1) {
      const sec = sections[0];
      const pageH = Math.max(480, virtualPageHeightRef.current);
      totalPages = Math.max(1, Math.ceil(sec.scrollHeight / pageH));
      if (targetEl) {
        const secRect = sec.getBoundingClientRect();
        const elRect = targetEl.getBoundingClientRect();
        const relTop = Math.max(0, elRect.top - secRect.top);
        foundPage = Math.min(totalPages, Math.max(1, Math.floor(relTop / pageH) + 1));
      }
    }

    firstHighlightRef.current = targetEl;
    setHasHighlight(Boolean(targetEl));
    setPageMeta({ current: foundPage, total: totalPages });

    if (targetEl) {
      requestAnimationFrame(() => {
        targetEl?.scrollIntoView?.({ block: "center", behavior: "smooth" });
      });
    }
  }, [loading, error, renderVersion, highlightText, location, jumpNonce]);

  const jumpToPage = useCallback(
    (pageNum: number) => {
      const clamped = Math.min(pageMeta.total, Math.max(1, pageNum));
      setPageMeta((prev) => ({ ...prev, current: clamped }));
      const sections = sectionRefs.current;
      if (sections.length > 1) {
        sections[clamped - 1]?.scrollIntoView?.({ block: "start", behavior: "smooth" });
      } else if (scrollWrapRef.current) {
        const top = (clamped - 1) * Math.max(480, virtualPageHeightRef.current);
        scrollWrapRef.current.scrollTo?.({ top, behavior: "smooth" });
      }
    },
    [pageMeta.total],
  );

  const handleScroll = useCallback(() => {
    const scroller = scrollWrapRef.current;
    const sections = sectionRefs.current;
    if (!scroller || sections.length === 0) return;
    if (sections.length > 1) {
      const mid = scroller.getBoundingClientRect().top + scroller.clientHeight / 2;
      let best = 1;
      let bestDist = Infinity;
      sections.forEach((sec, idx) => {
        const r = sec.getBoundingClientRect();
        const center = r.top + r.height / 2;
        const dist = Math.abs(center - mid);
        if (dist < bestDist) {
          bestDist = dist;
          best = idx + 1;
        }
      });
      setPageMeta((prev) => (prev.current === best ? prev : { ...prev, current: best }));
    } else if (pageMeta.total > 1) {
      const pageH = Math.max(480, virtualPageHeightRef.current);
      const next = Math.min(pageMeta.total, Math.max(1, Math.floor((scroller.scrollTop + pageH * 0.3) / pageH) + 1));
      setPageMeta((prev) => (prev.current === next ? prev : { ...prev, current: next }));
    }
  }, [pageMeta.total]);

  return (
    <div className="flex h-full min-h-0 flex-col">
      {!loading && !error && (
        <div className="flex items-center justify-between border-b border-border/60 px-3 py-1.5 text-xs text-muted-foreground">
          <div className="flex items-center gap-1">
            {pageMeta.total > 1 && (
              <button
                type="button"
                aria-label="上一页"
                disabled={pageMeta.current <= 1}
                onClick={() => jumpToPage(pageMeta.current - 1)}
                className="rounded p-1 hover:bg-muted hover:text-foreground disabled:opacity-35"
              >
                <ChevronLeft className="size-3.5" />
              </button>
            )}
            <span className="tabular-nums">
              第 {pageMeta.current} / {pageMeta.total} 页
            </span>
            {pageMeta.total > 1 && (
              <button
                type="button"
                aria-label="下一页"
                disabled={pageMeta.current >= pageMeta.total}
                onClick={() => jumpToPage(pageMeta.current + 1)}
                className="rounded p-1 hover:bg-muted hover:text-foreground disabled:opacity-35"
              >
                <ChevronRight className="size-3.5" />
              </button>
            )}
          </div>
          {hasHighlight && (
            <button
              type="button"
              onClick={() => firstHighlightRef.current?.scrollIntoView?.({ block: "center", behavior: "smooth" })}
              className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] hover:bg-muted hover:text-foreground"
            >
              <LocateFixed className="size-3" /> 定位引用处
            </button>
          )}
        </div>
      )}
      <div
        ref={scrollWrapRef}
        onScroll={handleScroll}
        className="relative flex-1 overflow-auto bg-neutral-100/70 dark:bg-neutral-900/50"
      >
        {loading && (
          <div className="flex h-64 items-center justify-center text-sm text-muted-foreground">
            <Loader2 className="mr-2 size-4 animate-spin" /> 正在渲染 {filename}
          </div>
        )}
        {error && (
          <div className="flex h-64 items-center justify-center text-sm text-muted-foreground">
            无法渲染此 Word 文档，请下载原件查看。
          </div>
        )}
        <div
          ref={hostRef}
          style={zoom !== 1 ? { zoom } : undefined}
          className={loading || error ? "hidden" : "min-h-full"}
        />
      </div>
    </div>
  );
}
