"use client";

import { ChevronLeft, ChevronRight, Loader2, LocateFixed } from "lucide-react";
import React, { useEffect, useRef, useState } from "react";

import { findRawMatchRange, parseTargetParagraph } from "@/components/citation/viewers/highlightMatch";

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
    mark.style.backgroundColor = "rgba(251, 191, 36, 0.45)";
    mark.style.color = "inherit";
    mark.style.borderRadius = "3px";
    mark.style.padding = "1px 2px";
    mark.style.boxShadow = "0 0 0 1px rgba(245, 158, 11, 0.65)";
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
}: {
  blob: Blob;
  filename: string;
  highlightText?: string;
  location?: string;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const firstHighlightRef = useRef<HTMLElement | null>(null);
  const sectionRefs = useRef<HTMLElement[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const [hasHighlight, setHasHighlight] = useState(false);
  const [pageMeta, setPageMeta] = useState<{ current: number; total: number }>({ current: 1, total: 1 });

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

        // Style rendered pages cleanly inside the drawer regardless of light/dark theme.
        const wrapper = container.querySelector<HTMLElement>(".dap-docx-wrapper");
        if (wrapper) {
          wrapper.style.background = "transparent";
          wrapper.style.padding = "12px";
          wrapper.style.display = "flex";
          wrapper.style.flexDirection = "column";
          wrapper.style.gap = "12px";
          wrapper.style.alignItems = "stretch";
        }
        const sections = Array.from(container.querySelectorAll<HTMLElement>("section.dap-docx"));
        sections.forEach((sec) => {
          sec.style.width = "100%";
          sec.style.minHeight = "auto";
          sec.style.margin = "0";
          sec.style.padding = "28px 24px";
          sec.style.borderRadius = "10px";
          sec.style.background = "#ffffff";
          sec.style.color = "#171717";
          sec.style.boxShadow = "0 1px 4px rgba(0,0,0,0.08)";
          sec.style.boxSizing = "border-box";
          sec.style.fontFamily = '"PingFang SC", "Microsoft YaHei", "Segoe UI", sans-serif';
          sec.style.overflowX = "auto";
        });

        // Locate & highlight the exact cited passage inside the real rendered document.
        const blocks = Array.from(container.querySelectorAll<HTMLElement>("p, td, th, li, h1, h2, h3, h4"));
        let targetEl: HTMLElement | null = null;
        if (highlightText) {
          for (const block of blocks) {
            const raw = block.textContent || "";
            const match = findRawMatchRange(raw, highlightText);
            if (match) {
              targetEl = highlightTextInElement(block, match) ?? block;
              break;
            }
          }
        }
        if (!targetEl) {
          const paraNum = parseTargetParagraph(location);
          const nonEmptyParas = Array.from(container.querySelectorAll<HTMLElement>("section.dap-docx p")).filter(
            (p) => (p.textContent || "").trim().length > 0,
          );
          if (paraNum && nonEmptyParas[paraNum - 1]) {
            const para = nonEmptyParas[paraNum - 1];
            para.style.backgroundColor = "rgba(251, 191, 36, 0.35)";
            para.style.borderRadius = "4px";
            para.style.padding = "2px 4px";
            para.dataset.citationHighlight = "true";
            targetEl = para;
          }
        }

        const totalPages = Math.max(1, sections.length);
        sectionRefs.current = sections;
        let foundPage = 1;
        if (targetEl) {
          const parentSection = targetEl.closest("section.dap-docx");
          const idx = parentSection ? sections.indexOf(parentSection as HTMLElement) : -1;
          if (idx >= 0) foundPage = idx + 1;
          firstHighlightRef.current = targetEl;
        }
        setHasHighlight(Boolean(targetEl));
        setPageMeta({ current: foundPage, total: totalPages });
        setLoading(false);

        if (targetEl) {
          window.setTimeout(() => {
            targetEl?.scrollIntoView?.({ block: "center", behavior: "smooth" });
          }, 80);
        }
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
  }, [blob, highlightText, location]);

  const jumpToPage = (pageNum: number) => {
    const clamped = Math.min(pageMeta.total, Math.max(1, pageNum));
    setPageMeta((prev) => ({ ...prev, current: clamped }));
    sectionRefs.current[clamped - 1]?.scrollIntoView?.({ block: "start", behavior: "smooth" });
  };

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
      <div className="relative flex-1 overflow-auto bg-neutral-100/70 dark:bg-neutral-900/50">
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
        <div ref={hostRef} className={loading || error ? "hidden" : "min-h-full"} />
      </div>
    </div>
  );
}
