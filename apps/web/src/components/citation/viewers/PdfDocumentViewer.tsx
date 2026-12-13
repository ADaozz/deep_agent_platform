"use client";

import { ChevronLeft, ChevronRight, Loader2, LocateFixed } from "lucide-react";
import React, { useEffect, useRef, useState } from "react";

import { buildSearchNeedles, parseTargetPage } from "@/components/citation/viewers/highlightMatch";

interface HighlightRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

interface PageRenderInfo {
  pageNumber: number;
  width: number;
  height: number;
  highlights: HighlightRect[];
}

function PdfPageCanvas({
  pdfDoc,
  pageNumber,
  containerWidth,
  highlights,
  isTarget,
  registerRef,
}: {
  pdfDoc: any;
  pageNumber: number;
  containerWidth: number;
  highlights: HighlightRect[];
  isTarget: boolean;
  registerRef: (el: HTMLDivElement | null) => void;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [dims, setDims] = useState<{ width: number; height: number } | null>(null);

  useEffect(() => {
    let cancelled = false;
    let renderTask: any = null;

    async function draw() {
      const page = await pdfDoc.getPage(pageNumber);
      if (cancelled) return;
      const baseViewport = page.getViewport({ scale: 1 });
      const targetCssWidth = Math.max(280, Math.min(containerWidth - 16, 760));
      const scale = targetCssWidth / baseViewport.width;
      const viewport = page.getViewport({ scale });
      setDims({ width: viewport.width, height: viewport.height });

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
  }, [pdfDoc, pageNumber, containerWidth]);

  return (
    <div
      ref={registerRef}
      data-pdf-page={pageNumber}
      data-target-page={isTarget || undefined}
      className="relative mx-auto overflow-hidden rounded-lg border border-black/10 bg-white shadow-sm dark:border-white/15"
      style={dims ? { width: dims.width, height: dims.height } : undefined}
    >
      <canvas ref={canvasRef} className="block" />
      {dims &&
        highlights.map((rect, idx) => (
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
            className="pointer-events-none rounded-[3px] bg-amber-300/45 ring-1 ring-amber-500/75"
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
}: {
  data: ArrayBuffer;
  filename: string;
  highlightText?: string;
  location?: string;
}) {
  const scrollWrapRef = useRef<HTMLDivElement>(null);
  const pageRefs = useRef<Map<number, HTMLDivElement>>(new Map());
  const [containerWidth, setContainerWidth] = useState(460);
  const [pdfDoc, setPdfDoc] = useState<any>(null);
  const [pages, setPages] = useState<PageRenderInfo[]>([]);
  const [targetPage, setTargetPage] = useState<number>(1);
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

  useEffect(() => {
    let active = true;
    let loadedDoc: any = null;
    setLoading(true);
    setError(false);

    async function loadPdf() {
      try {
        const pdfjsLib = await import("pdfjs-dist");
        pdfjsLib.GlobalWorkerOptions.workerSrc = "/api/pdfjs/build/pdf.worker.min.mjs";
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

        const needles = buildSearchNeedles(highlightText);
        const locationPage = parseTargetPage(location);
        const pageInfos: PageRenderInfo[] = [];
        let bestPage: number | null = null;

        for (let p = 1; p <= loadedDoc.numPages; p += 1) {
          const page = await loadedDoc.getPage(p);
          if (!active) return;
          const viewport = page.getViewport({ scale: 1 });
          const textContent = await page.getTextContent();
          const items = (textContent.items as any[]).filter((it) => typeof it?.str === "string" && it.str.length > 0);

          let norm = "";
          const charToItem: number[] = [];
          items.forEach((it, idx) => {
            for (const ch of it.str as string) {
              if (!/\s/.test(ch)) {
                norm += ch.toLowerCase();
                charToItem.push(idx);
              }
            }
          });

          const matchedItemIndexes = new Set<number>();
          for (const needle of needles) {
            const pos = norm.indexOf(needle);
            if (pos !== -1) {
              for (let c = pos; c < pos + needle.length && c < charToItem.length; c += 1) {
                matchedItemIndexes.add(charToItem[c]);
              }
              if (bestPage === null) bestPage = p;
              break;
            }
          }

          const highlights: HighlightRect[] = [];
          for (const itemIdx of matchedItemIndexes) {
            const it = items[itemIdx];
            const tx = pdfjsLib.Util.transform(viewport.transform, it.transform);
            const fontHeight = Math.hypot(tx[2], tx[3]) || Math.abs(it.height) || 12;
            const width = Math.max(8, (it.width || 0) * viewport.scale);
            const left = Math.max(0, tx[4] - 2);
            const top = Math.max(0, tx[5] - fontHeight);
            highlights.push({
              left: left / viewport.width,
              top: top / viewport.height,
              width: Math.min(viewport.width - left, width + 4) / viewport.width,
              height: Math.min(viewport.height - top, fontHeight * 1.25) / viewport.height,
            });
          }

          pageInfos.push({
            pageNumber: p,
            width: viewport.width,
            height: viewport.height,
            highlights,
          });
        }

        const resolvedTarget = Math.min(
          loadedDoc.numPages,
          Math.max(1, bestPage ?? locationPage ?? 1),
        );
        if (active) {
          setPdfDoc(loadedDoc);
          setPages(pageInfos);
          setTargetPage(resolvedTarget);
          setCurrentPage(resolvedTarget);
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
  }, [data, highlightText, location]);

  const scrollToPage = (pageNum: number) => {
    const clamped = Math.min(pages.length || 1, Math.max(1, pageNum));
    setCurrentPage(clamped);
    const node = pageRefs.current.get(clamped);
    if (!node) return;
    const hl = node.querySelector('[data-citation-highlight="true"]');
    (hl ?? node).scrollIntoView?.({ block: "center", behavior: "smooth" });
  };

  useEffect(() => {
    if (loading || pages.length === 0) return;
    const timer = window.setTimeout(() => scrollToPage(targetPage), 120);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loading, targetPage, pages.length]);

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
            第 {currentPage} / {pages.length} 页
          </span>
          <button
            type="button"
            aria-label="下一页"
            disabled={currentPage >= pages.length}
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

      <div ref={scrollWrapRef} className="flex-1 space-y-4 overflow-auto bg-neutral-100/70 p-3 dark:bg-neutral-900/50">
        {pages.map((info) => (
          <PdfPageCanvas
            key={info.pageNumber}
            pdfDoc={pdfDoc}
            pageNumber={info.pageNumber}
            containerWidth={containerWidth}
            highlights={info.highlights}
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
