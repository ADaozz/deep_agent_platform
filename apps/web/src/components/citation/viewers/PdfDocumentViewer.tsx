"use client";

import { ChevronLeft, ChevronRight, Loader2, LocateFixed } from "lucide-react";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { buildSearchNeedles, parseTargetPage } from "@/components/citation/viewers/highlightMatch";

interface HighlightRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

interface PageTextIndex {
  pageNumber: number;
  width: number;
  height: number;
  transform: number[];
  items: Array<{ str: string; transform: number[]; width: number; height: number }>;
  norm: string;
  charToItem: number[];
}

function computePageHighlights(
  page: PageTextIndex,
  needles: string[],
  utilTransform: (m1: number[], m2: number[]) => number[],
): HighlightRect[] {
  const matchedItemIndexes = new Set<number>();
  for (const needle of needles) {
    const pos = page.norm.indexOf(needle);
    if (pos !== -1) {
      for (let c = pos; c < pos + needle.length && c < page.charToItem.length; c += 1) {
        matchedItemIndexes.add(page.charToItem[c]);
      }
      break;
    }
  }
  if (matchedItemIndexes.size === 0) return [];

  const highlights: HighlightRect[] = [];
  for (const itemIdx of matchedItemIndexes) {
    const it = page.items[itemIdx];
    const tx = utilTransform(page.transform, it.transform);
    const fontHeight = Math.hypot(tx[2], tx[3]) || Math.abs(it.height) || 12;
    const width = Math.max(8, it.width || 0);
    const left = Math.max(0, tx[4] - 2);
    const top = Math.max(0, tx[5] - fontHeight);
    highlights.push({
      left: left / page.width,
      top: top / page.height,
      width: Math.min(page.width - left, width + 4) / page.width,
      height: Math.min(page.height - top, fontHeight * 1.25) / page.height,
    });
  }
  return highlights;
}

function PdfPageCanvas({
  pdfDoc,
  pageNumber,
  pageWidth,
  pageHeight,
  containerWidth,
  zoom = 1,
  highlights,
  isTarget,
  registerRef,
}: {
  pdfDoc: any;
  pageNumber: number;
  pageWidth: number;
  pageHeight: number;
  containerWidth: number;
  zoom?: number;
  highlights: HighlightRect[];
  isTarget: boolean;
  registerRef: (el: HTMLDivElement | null) => void;
}) {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [visible, setVisible] = useState(isTarget);

  const baseWidth = Math.max(280, Math.min(containerWidth - 24, 820));
  const cssWidth = Math.round(baseWidth * zoom);
  const cssHeight = Math.round(cssWidth * (pageHeight / pageWidth));

  useEffect(() => {
    if (isTarget) setVisible(true);
  }, [isTarget]);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el || typeof IntersectionObserver === "undefined") {
      setVisible(true);
      return;
    }
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setVisible(true);
        }
      },
      { rootMargin: "900px 0px" },
    );
    io.observe(el);
    return () => io.disconnect();
  }, []);

  useEffect(() => {
    if (!visible) return;
    let cancelled = false;
    let renderTask: any = null;

    async function draw() {
      const page = await pdfDoc.getPage(pageNumber);
      if (cancelled) return;
      const scale = cssWidth / pageWidth;
      const viewport = page.getViewport({ scale });

      const canvas = canvasRef.current;
      if (!canvas) return;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;

      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.floor(viewport.width * dpr);
      canvas.height = Math.floor(viewport.height * dpr);
      canvas.style.width = `${viewport.width}px`;
      canvas.style.height = `${viewport.height}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      renderTask = page.render({ canvasContext: ctx, viewport });
      try {
        await renderTask.promise;
      } catch {
        // Ignore cancellation during rapid resize/unmount.
      }
    }

    void draw();
    return () => {
      cancelled = true;
      renderTask?.cancel?.();
    };
  }, [pdfDoc, pageNumber, pageWidth, cssWidth, visible]);

  return (
    <div
      ref={(el) => {
        wrapRef.current = el;
        registerRef(el);
      }}
      data-pdf-page={pageNumber}
      data-target-page={isTarget || undefined}
      className="relative mx-auto overflow-hidden rounded-lg border border-black/10 bg-white shadow-sm dark:border-white/15"
      style={{ width: cssWidth, height: cssHeight }}
    >
      <canvas ref={canvasRef} className="block" />
      {highlights.map((rect, idx) => (
        <div
          key={idx}
          data-citation-highlight="true"
          style={{
            position: "absolute",
            left: `${rect.left * 100}%`,
            top: `${rect.top * 100}%`,
            width: `${rect.width * 100}%`,
            height: `${rect.height * 100}%`,
          }}
          className="pointer-events-none rounded-[3px] bg-amber-300/50 ring-1 ring-amber-500/80"
        />
      ))}
    </div>
  );
}

export function PdfDocumentViewer({
  data,
  filename,
  highlightText,
  location,
  jumpNonce = 0,
  zoom = 1,
}: {
  data: ArrayBuffer;
  filename: string;
  highlightText?: string;
  location?: string;
  jumpNonce?: number;
  zoom?: number;
}) {
  const scrollWrapRef = useRef<HTMLDivElement>(null);
  const pageRefs = useRef<Map<number, HTMLDivElement>>(new Map());
  const utilTransformRef = useRef<((m1: number[], m2: number[]) => number[]) | null>(null);
  const [containerWidth, setContainerWidth] = useState(500);
  const [pdfDoc, setPdfDoc] = useState<any>(null);
  const [pageIndex, setPageIndex] = useState<PageTextIndex[]>([]);
  const [currentPage, setCurrentPage] = useState<number>(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);

  useEffect(() => {
    const el = scrollWrapRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const update = () => {
      if (el.clientWidth > 0) setContainerWidth(el.clientWidth);
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Effect 1: Load and index PDF pages ONCE per ArrayBuffer (zero reload when clicking top tabs).
  useEffect(() => {
    let active = true;
    let loadedDoc: any = null;
    setLoading(true);
    setError(false);

    async function loadPdf() {
      try {
        const pdfjsLib = await import("pdfjs-dist");
        pdfjsLib.GlobalWorkerOptions.workerSrc = "/api/pdfjs/build/pdf.worker.min.mjs";
        utilTransformRef.current = pdfjsLib.Util.transform;

        const loadingTask = pdfjsLib.getDocument({
          data: new Uint8Array(data.slice(0)),
          cMapUrl: "/api/pdfjs/cmaps/",
          cMapPacked: true,
          standardFontDataUrl: "/api/pdfjs/standard_fonts/",
        });
        loadedDoc = await loadingTask.promise;
        if (!active) {
          void loadedDoc.destroy();
          return;
        }

        const indexed: PageTextIndex[] = [];
        for (let p = 1; p <= loadedDoc.numPages; p += 1) {
          const page = await loadedDoc.getPage(p);
          if (!active) return;
          const viewport = page.getViewport({ scale: 1 });
          const textContent = await page.getTextContent();
          const items = (textContent.items as any[])
            .filter((it) => typeof it?.str === "string" && it.str.length > 0)
            .map((it) => ({
              str: it.str as string,
              transform: it.transform as number[],
              width: Number(it.width || 0),
              height: Number(it.height || 0),
            }));

          let norm = "";
          const charToItem: number[] = [];
          items.forEach((it, idx) => {
            for (const ch of it.str) {
              if (!/\s/.test(ch)) {
                norm += ch.toLowerCase();
                charToItem.push(idx);
              }
            }
          });

          indexed.push({
            pageNumber: p,
            width: viewport.width,
            height: viewport.height,
            transform: viewport.transform,
            items,
            norm,
            charToItem,
          });
        }

        if (active) {
          setPdfDoc(loadedDoc);
          setPageIndex(indexed);
          setLoading(false);
        }
      } catch {
        if (active) {
          setError(true);
          setLoading(false);
        }
      }
    }

    void loadPdf();
    return () => {
      active = false;
      void loadedDoc?.destroy?.();
    };
  }, [data]);

  // Pure in-memory target page & highlight calculation: checks locationPage first, then scans all pages.
  const { targetPage, highlightsByPage } = useMemo(() => {
    const map = new Map<number, HighlightRect[]>();
    if (!pageIndex.length || !utilTransformRef.current) {
      return { targetPage: 1, highlightsByPage: map };
    }
    const needles = buildSearchNeedles(highlightText);
    const locationPage = parseTargetPage(location);
    const clampedLocation =
      locationPage && locationPage <= pageIndex.length ? locationPage : null;

    let matchedPage: number | null = null;
    if (needles.length > 0) {
      // Check cited page first so duplicate text on earlier pages never hijacks a specific page citation.
      if (clampedLocation !== null) {
        const rects = computePageHighlights(pageIndex[clampedLocation - 1], needles, utilTransformRef.current);
        if (rects.length > 0) {
          map.set(clampedLocation, rects);
          matchedPage = clampedLocation;
        }
      }
      if (matchedPage === null) {
        for (const info of pageIndex) {
          if (info.pageNumber === clampedLocation) continue;
          const rects = computePageHighlights(info, needles, utilTransformRef.current);
          if (rects.length > 0) {
            map.set(info.pageNumber, rects);
            matchedPage = info.pageNumber;
            break;
          }
        }
      }
    }

    const resolvedTarget = Math.min(pageIndex.length, Math.max(1, matchedPage ?? clampedLocation ?? 1));
    return { targetPage: resolvedTarget, highlightsByPage: map };
  }, [pageIndex, highlightText, location]);

  const scrollToPage = useCallback(
    (pageNum: number) => {
      const clamped = Math.min(pageIndex.length || 1, Math.max(1, pageNum));
      setCurrentPage(clamped);
      const node = pageRefs.current.get(clamped);
      if (!node) return;
      const hl = node.querySelector('[data-citation-highlight="true"]');
      (hl ?? node).scrollIntoView?.({ block: "center", behavior: "smooth" });
    },
    [pageIndex.length],
  );

  // Instantaneously jump to targetPage & highlight whenever citation / top tab changes.
  useEffect(() => {
    if (loading || pageIndex.length === 0) return;
    setCurrentPage(targetPage);
    const id = requestAnimationFrame(() => scrollToPage(targetPage));
    return () => cancelAnimationFrame(id);
  }, [loading, pageIndex.length, targetPage, highlightText, location, jumpNonce, scrollToPage]);

  const handleScroll = useCallback(() => {
    const scroller = scrollWrapRef.current;
    if (!scroller || pageIndex.length <= 1) return;
    const mid = scroller.getBoundingClientRect().top + scroller.clientHeight / 2;
    let best = 1;
    let bestDist = Infinity;
    for (const [pageNum, el] of pageRefs.current.entries()) {
      const r = el.getBoundingClientRect();
      const dist = Math.abs(r.top + r.height / 2 - mid);
      if (dist < bestDist) {
        bestDist = dist;
        best = pageNum;
      }
    }
    setCurrentPage((prev) => (prev === best ? prev : best));
  }, [pageIndex.length]);

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center text-sm text-muted-foreground">
        <Loader2 className="mr-2 size-4 animate-spin" /> 正在渲染 {filename}
      </div>
    );
  }

  if (error || !pdfDoc) {
    return (
      <div className="flex h-64 items-center justify-center text-sm text-muted-foreground">
        无法渲染此 PDF 文档，请下载原件查看。
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center justify-between border-b border-border/60 px-3 py-1.5 text-xs text-muted-foreground">
        <div className="flex items-center gap-1">
          <button
            type="button"
            aria-label="上一页"
            disabled={currentPage <= 1}
            onClick={() => scrollToPage(currentPage - 1)}
            className="rounded p-1 hover:bg-muted hover:text-foreground disabled:opacity-35"
          >
            <ChevronLeft className="size-3.5" />
          </button>
          <span className="tabular-nums">
            第 {currentPage} / {pageIndex.length} 页
          </span>
          <button
            type="button"
            aria-label="下一页"
            disabled={currentPage >= pageIndex.length}
            onClick={() => scrollToPage(currentPage + 1)}
            className="rounded p-1 hover:bg-muted hover:text-foreground disabled:opacity-35"
          >
            <ChevronRight className="size-3.5" />
          </button>
        </div>
        {highlightText && (
          <button
            type="button"
            onClick={() => scrollToPage(targetPage)}
            className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[11px] hover:bg-muted hover:text-foreground"
          >
            <LocateFixed className="size-3" /> 跳转引用（第 {targetPage} 页）
          </button>
        )}
      </div>

      <div
        ref={scrollWrapRef}
        onScroll={handleScroll}
        className="flex-1 space-y-4 overflow-auto bg-neutral-100/70 p-3 dark:bg-neutral-900/50"
      >
        {pageIndex.map((info) => (
          <PdfPageCanvas
            key={info.pageNumber}
            pdfDoc={pdfDoc}
            pageNumber={info.pageNumber}
            pageWidth={info.width}
            pageHeight={info.height}
            containerWidth={containerWidth}
            zoom={zoom}
            highlights={highlightsByPage.get(info.pageNumber) ?? []}
            isTarget={info.pageNumber === targetPage}
            registerRef={(el) => {
              if (el) pageRefs.current.set(info.pageNumber, el);
              else pageRefs.current.delete(info.pageNumber);
            }}
          />
        ))}
      </div>
    </div>
  );
}
