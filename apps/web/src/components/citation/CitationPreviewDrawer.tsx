"use client";

import { Brain, Download, ExternalLink, FileText, Globe, Loader2, X } from "lucide-react";
import React, { useEffect, useRef, useState } from "react";

import { SourceBadgeIcon } from "@/components/citation/InlineCitationPill";
import type { CitationRef } from "@/components/citation/types";
import { DocxDocumentViewer } from "@/components/citation/viewers/DocxDocumentViewer";
import { PdfDocumentViewer } from "@/components/citation/viewers/PdfDocumentViewer";
import { SpreadsheetDocumentViewer } from "@/components/citation/viewers/SpreadsheetDocumentViewer";
import { TextDocumentViewer } from "@/components/citation/viewers/TextDocumentViewer";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { StreamingResponse } from "@/components/ui/streaming-response";
import {
  type AuthSession,
  type SpreadsheetPreview,
  fetchAuthorizedBlob,
  fetchSpreadsheetPreview,
} from "@/lib/api";
import { cn } from "@/lib/utils";

type LoadedOriginal =
  | { kind: "docx"; blob: Blob }
  | { kind: "pdf"; data: ArrayBuffer }
  | { kind: "spreadsheet"; data: SpreadsheetPreview }
  | { kind: "image"; url: string }
  | { kind: "audio"; url: string }
  | { kind: "video"; url: string }
  | { kind: "text"; text: string; ext: string }
  | { kind: "unsupported" };

const IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "webp", "gif", "svg", "bmp"]);
const AUDIO_EXTS = new Set(["mp3", "wav", "ogg", "m4a", "aac", "opus", "webm"]);
const VIDEO_EXTS = new Set(["mp4", "mov", "m4v", "mkv", "avi", "ogv"]);
const MARKDOWN_EXTS = new Set(["md", "markdown"]);
const HTML_EXTS = new Set(["html", "htm", "xhtml"]);
const TEXT_EXTS = new Set([
  "md",
  "markdown",
  "txt",
  "rst",
  "csv",
  "tsv",
  "json",
  "jsonl",
  "ndjson",
  "yaml",
  "yml",
  "xml",
  "html",
  "htm",
  "xhtml",
  "py",
  "ts",
  "tsx",
  "js",
  "jsx",
  "css",
  "sql",
  "sh",
  "log",
  "ini",
  "cfg",
  "conf",
  "toml",
  "env",
]);
const OFFICE_PDF_EXTS = new Set(["pptx", "ppt", "doc", "rtf", "odt", "odp"]);
const SHEET_EXTS = new Set(["xlsx", "xlsm"]);

function fileExt(filename: string): string {
  const dot = filename.lastIndexOf(".");
  return dot >= 0 ? filename.slice(dot + 1).toLowerCase() : "";
}

function isTextMime(contentType: string): boolean {
  const lower = contentType.toLowerCase();
  return (
    lower.startsWith("text/") ||
    lower.includes("json") ||
    lower.includes("xml") ||
    lower.includes("markdown") ||
    lower.includes("javascript") ||
    lower.includes("yaml")
  );
}

function readBlobAsText(blob: Blob): Promise<string> {
  if (typeof blob.text === "function") return blob.text();
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ""));
    reader.onerror = () => reject(reader.error ?? new Error("Failed to read text blob"));
    reader.readAsText(blob);
  });
}

function readBlobAsArrayBuffer(blob: Blob): Promise<ArrayBuffer> {
  if (typeof blob.arrayBuffer === "function") return blob.arrayBuffer();
  return new Promise<ArrayBuffer>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as ArrayBuffer);
    reader.onerror = () => reject(reader.error ?? new Error("Failed to read binary blob"));
    reader.readAsArrayBuffer(blob);
  });
}

export function CitationPreviewDrawer({
  session,
  citation,
  siblings = [],
  jumpNonce = 0,
  compact = false,
  onSelectSibling,
  onClose,
}: {
  session: AuthSession;
  citation: CitationRef;
  siblings?: CitationRef[];
  jumpNonce?: number;
  compact?: boolean;
  onSelectSibling?: (next: CitationRef) => void;
  onClose: () => void;
}) {
  const [loaded, setLoaded] = useState<{ fileId: string; payload: LoadedOriginal } | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const [localJumpNonce, setLocalJumpNonce] = useState(0);
  const [imageZoomOpen, setImageZoomOpen] = useState(false);
  const [viewMode, setViewMode] = useState<"rendered" | "source">("rendered");
  const objectUrlRef = useRef<string | null>(null);
  const effectiveJumpNonce = jumpNonce + localJumpNonce;

  useEffect(() => {
    setViewMode(citation.snippet?.trim() ? "source" : "rendered");
  }, [citation.fileId, citation.snippet]);

  useEffect(() => {
    if (citation.kind !== "file" || !citation.fileId) {
      setLoaded(null);
      setLoading(false);
      setLoadError(false);
      return;
    }

    const fileId = citation.fileId;
    if (loaded?.fileId === fileId) {
      return;
    }

    let active = true;
    const revokePrevious = () => {
      if (objectUrlRef.current) {
        URL.revokeObjectURL(objectUrlRef.current);
        objectUrlRef.current = null;
      }
    };

    setLoading(true);
    setLoadError(false);
    setLoaded(null);
    revokePrevious();

    const ext = fileExt(citation.sourceName);

    async function loadOriginal() {
      try {
        if (ext === "docx") {
          const { blob } = await fetchAuthorizedBlob(session, `/api/v1/files/${fileId}/content`);
          if (!active) return;
          setLoaded({ fileId, payload: { kind: "docx", blob } });
          return;
        }

        if (ext === "pdf") {
          const { blob } = await fetchAuthorizedBlob(session, `/api/v1/files/${fileId}/content`);
          const data = await readBlobAsArrayBuffer(blob);
          if (!active) return;
          setLoaded({ fileId, payload: { kind: "pdf", data } });
          return;
        }

        if (SHEET_EXTS.has(ext)) {
          const data = await fetchSpreadsheetPreview(session, fileId);
          if (!active) return;
          setLoaded({ fileId, payload: { kind: "spreadsheet", data } });
          return;
        }

        if (OFFICE_PDF_EXTS.has(ext)) {
          const { blob, contentType } = await fetchAuthorizedBlob(session, `/api/v1/files/${fileId}/preview`);
          if (!active) return;
          if (contentType.toLowerCase().includes("pdf")) {
            const data = await readBlobAsArrayBuffer(blob);
            if (!active) return;
            setLoaded({ fileId, payload: { kind: "pdf", data } });
          } else {
            setLoaded({ fileId, payload: { kind: "unsupported" } });
          }
          return;
        }

        if (IMAGE_EXTS.has(ext)) {
          const { blob } = await fetchAuthorizedBlob(session, `/api/v1/files/${fileId}/content`);
          if (!active) return;
          const url = URL.createObjectURL(blob);
          objectUrlRef.current = url;
          setLoaded({ fileId, payload: { kind: "image", url } });
          return;
        }

        if (VIDEO_EXTS.has(ext)) {
          const { blob } = await fetchAuthorizedBlob(session, `/api/v1/files/${fileId}/content`);
          if (!active) return;
          const url = URL.createObjectURL(blob);
          objectUrlRef.current = url;
          setLoaded({ fileId, payload: { kind: "video", url } });
          return;
        }

        if (AUDIO_EXTS.has(ext)) {
          const { blob } = await fetchAuthorizedBlob(session, `/api/v1/files/${fileId}/content`);
          if (!active) return;
          const url = URL.createObjectURL(blob);
          objectUrlRef.current = url;
          setLoaded({ fileId, payload: { kind: "audio", url } });
          return;
        }

        if (TEXT_EXTS.has(ext)) {
          const { blob } = await fetchAuthorizedBlob(session, `/api/v1/files/${fileId}/content`);
          const text = await readBlobAsText(blob);
          if (!active) return;
          setLoaded({ fileId, payload: { kind: "text", text, ext } });
          return;
        }

        // Unknown extension: inspect /preview first so PDF/image/text formats still render natively.
        const { blob, contentType } = await fetchAuthorizedBlob(session, `/api/v1/files/${fileId}/preview`);
        if (!active) return;
        const lowerType = contentType.toLowerCase();
        if (lowerType.includes("pdf")) {
          const data = await readBlobAsArrayBuffer(blob);
          if (!active) return;
          setLoaded({ fileId, payload: { kind: "pdf", data } });
        } else if (lowerType.startsWith("image/")) {
          const url = URL.createObjectURL(blob);
          objectUrlRef.current = url;
          setLoaded({ fileId, payload: { kind: "image", url } });
        } else if (lowerType.startsWith("video/")) {
          const url = URL.createObjectURL(blob);
          objectUrlRef.current = url;
          setLoaded({ fileId, payload: { kind: "video", url } });
        } else if (lowerType.startsWith("audio/")) {
          const url = URL.createObjectURL(blob);
          objectUrlRef.current = url;
          setLoaded({ fileId, payload: { kind: "audio", url } });
        } else if (isTextMime(lowerType)) {
          const text = await readBlobAsText(blob);
          if (!active) return;
          setLoaded({ fileId, payload: { kind: "text", text, ext } });
        } else {
          setLoaded({ fileId, payload: { kind: "unsupported" } });
        }
      } catch {
        if (active) setLoadError(true);
      } finally {
        if (active) setLoading(false);
      }
    }

    void loadOriginal();
    return () => {
      active = false;
    };
    // Keep loaded payload cached when switching between citations within the same file.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session, citation.kind, citation.fileId, citation.sourceName]);

  useEffect(() => {
    return () => {
      if (objectUrlRef.current) {
        URL.revokeObjectURL(objectUrlRef.current);
        objectUrlRef.current = null;
      }
    };
  }, []);

  const handleDownload = async () => {
    if (!citation.fileId) return;
    const { blob } = await fetchAuthorizedBlob(session, `/api/v1/files/${citation.fileId}/content`);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = citation.sourceName;
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
  };

  const payload = loaded?.fileId === citation.fileId ? loaded?.payload : null;

  return (
    <aside
      data-testid="citation-preview-drawer"
      aria-label="来源文件预览"
      className={cn(
        "fixed inset-y-0 right-0 z-40 flex h-full w-full flex-col border-l border-neutral-200 bg-white shadow-xl xl:static xl:shrink-0 xl:shadow-none dark:border-neutral-800 dark:bg-neutral-950",
        compact ? "max-w-md xl:w-[min(420px,34vw)]" : "max-w-xl xl:w-[min(520px,42vw)]",
      )}
    >
      <div className="flex items-center justify-between gap-2 border-b border-neutral-200 px-4 py-3 dark:border-neutral-800">
        <div className="flex min-w-0 items-center gap-2">
          {citation.kind === "web" ? (
            <Globe className="size-4 shrink-0 text-sky-500" />
          ) : citation.kind === "memory" ? (
            <Brain className="size-4 shrink-0 text-violet-500" />
          ) : (
            <FileText className="size-4 shrink-0 text-blue-500" />
          )}
          <div className="min-w-0">
            <div className="truncate text-sm font-medium text-neutral-900 dark:text-neutral-100">
              {citation.sourceName}
            </div>
            <div className="truncate text-[11px] text-muted-foreground">
              {typeof citation.index === "number" ? `${citation.index} · ${citation.title}` : citation.title}
            </div>
          </div>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {citation.kind === "file" && citation.fileId && (
            <button
              type="button"
              aria-label="下载原件"
              title="下载原件"
              onClick={() => void handleDownload()}
              className="flex size-8 items-center justify-center rounded-lg text-neutral-600 hover:bg-neutral-100 dark:text-neutral-300 dark:hover:bg-neutral-800"
            >
              <Download className="size-4" />
            </button>
          )}
          {citation.kind === "web" && citation.url && (
            <a
              href={citation.url}
              target="_blank"
              rel="noopener noreferrer"
              aria-label="打开原网页"
              title="打开原网页"
              className="flex size-8 items-center justify-center rounded-lg text-neutral-600 hover:bg-neutral-100 dark:text-neutral-300 dark:hover:bg-neutral-800"
            >
              <ExternalLink className="size-4" />
            </a>
          )}
          <button
            type="button"
            aria-label="关闭来源预览"
            title="关闭来源预览"
            onClick={onClose}
            className="flex size-8 items-center justify-center rounded-lg text-neutral-600 hover:bg-neutral-100 dark:text-neutral-300 dark:hover:bg-neutral-800"
          >
            <X className="size-4" />
          </button>
        </div>
      </div>

      {siblings.length > 1 && (
        <div
          role="tablist"
          aria-label="引用位置切换"
          className="flex flex-wrap items-center gap-1.5 border-b border-neutral-200/70 px-4 py-2 dark:border-neutral-800/70"
        >
          {siblings.map((sib, idx) => {
            const selected =
              sib.id === citation.id &&
              sib.sourceName === citation.sourceName &&
              sib.location === citation.location;
            const displayIndex = typeof sib.index === "number" ? sib.index : idx + 1;
            return (
              <button
                key={`${sib.id}-${sib.sourceName}-${idx}`}
                type="button"
                role="tab"
                aria-selected={selected}
                title={`${displayIndex} · ${sib.sourceName} · ${sib.title}`}
                onClick={() => {
                  setLocalJumpNonce((n) => n + 1);
                  onSelectSibling?.(sib);
                }}
                className={cn(
                  "inline-flex max-w-[186px] cursor-pointer items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium leading-4 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/50",
                  selected
                    ? "border-foreground bg-foreground text-background"
                    : "border-black/[0.06] bg-neutral-200/75 text-neutral-700 hover:bg-neutral-300/85 dark:border-white/[0.08] dark:bg-neutral-800/95 dark:text-neutral-200 dark:hover:bg-neutral-700/95",
                )}
              >
                <span
                  data-slot="citation-index"
                  className={cn(
                    "shrink-0 text-[10px] font-semibold tabular-nums",
                    selected ? "opacity-85" : "opacity-75",
                  )}
                >
                  {displayIndex}
                </span>
                <SourceBadgeIcon citation={sib} size="sm" />
                <span className="truncate">{sib.label}</span>
              </button>
            );
          })}
        </div>
      )}

      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        {citation.kind === "web" ? (
          <div className="flex-1 space-y-4 overflow-auto p-4">
            <div className="rounded-xl border border-border bg-muted/40 p-3.5">
              <div className="mb-1 text-xs font-medium text-muted-foreground">{citation.sourceName}</div>
              <div className="text-sm font-semibold text-foreground">{citation.title}</div>
              <p className="mt-2 whitespace-pre-wrap text-xs leading-relaxed text-foreground/85 [overflow-wrap:anywhere]">
                {citation.snippet}
              </p>
            </div>
            {citation.url && (
              <a
                href={citation.url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 rounded-xl bg-foreground px-3.5 py-2 text-xs font-medium text-background"
              >
                <ExternalLink className="size-3.5" /> 打开原网页
              </a>
            )}
          </div>
        ) : citation.kind === "memory" ? (
          <div className="flex-1 overflow-auto p-4">
            <div className="rounded-xl border border-border bg-muted/40 p-4">
              <div className="mb-1 text-xs font-medium text-muted-foreground">{citation.title}</div>
              <p className="whitespace-pre-wrap text-sm leading-relaxed text-foreground [overflow-wrap:anywhere]">
                {citation.snippet}
              </p>
            </div>
          </div>
        ) : !citation.fileId ? (
          <div className="flex-1 overflow-auto p-4">
            <div className="rounded-xl border border-amber-500/35 bg-amber-500/[0.08] p-4">
              <div className="mb-1.5 text-xs font-medium text-amber-700 dark:text-amber-300">{citation.title}</div>
              <p className="whitespace-pre-wrap text-sm leading-relaxed text-foreground [overflow-wrap:anywhere]">
                {citation.snippet}
              </p>
            </div>
          </div>
        ) : loading ? (
          <div className="flex flex-1 items-center justify-center text-sm text-muted-foreground">
            <Loader2 className="mr-2 size-4 animate-spin" /> 正在加载原件
          </div>
        ) : loadError || !payload || payload.kind === "unsupported" ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center text-sm text-muted-foreground">
            <span>{loadError ? "无法加载原件，请下载查看" : "暂不支持此格式原件预览"}</span>
            <button
              type="button"
              onClick={() => void handleDownload()}
              className="rounded-xl bg-foreground px-3.5 py-1.5 text-xs font-medium text-background"
            >
              下载原件
            </button>
          </div>
        ) : payload.kind === "docx" ? (
          <DocxDocumentViewer
            blob={payload.blob}
            filename={citation.sourceName}
            highlightText={citation.snippet}
            location={citation.location}
            jumpNonce={effectiveJumpNonce}
          />
        ) : payload.kind === "pdf" ? (
          <PdfDocumentViewer
            data={payload.data}
            filename={citation.sourceName}
            highlightText={citation.snippet}
            location={citation.location}
            jumpNonce={effectiveJumpNonce}
          />
        ) : payload.kind === "spreadsheet" ? (
          <SpreadsheetDocumentViewer
            data={payload.data}
            highlightText={citation.snippet}
            location={citation.location}
            jumpNonce={effectiveJumpNonce}
          />
        ) : payload.kind === "image" ? (
          <div className="flex flex-1 flex-col items-center justify-center overflow-auto p-4">
            <button
              type="button"
              onClick={() => setImageZoomOpen(true)}
              aria-label={`放大查看 ${citation.sourceName}`}
              className="cursor-zoom-in rounded-xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
            >
              <img
                src={payload.url}
                alt={citation.sourceName}
                className="max-h-[75dvh] max-w-full rounded-xl border border-border bg-muted/30 object-contain shadow-xs"
              />
            </button>
            <Dialog open={imageZoomOpen} onOpenChange={setImageZoomOpen}>
              <DialogContent
                showCloseButton={false}
                onClick={() => setImageZoomOpen(false)}
                className="h-dvh w-screen max-w-none place-items-center rounded-none bg-black/70 p-4 backdrop-blur-xs sm:max-w-none"
              >
                <DialogTitle className="sr-only">预览图片 {citation.sourceName}</DialogTitle>
                <button
                  type="button"
                  aria-label="关闭图片预览"
                  onClick={() => setImageZoomOpen(false)}
                  className="absolute top-4 right-4 flex size-9 cursor-pointer items-center justify-center rounded-full bg-white/15 text-white transition-colors hover:bg-white/25"
                >
                  <X className="size-5" />
                </button>
                <img
                  src={payload.url}
                  alt={citation.sourceName}
                  onClick={(e) => e.stopPropagation()}
                  className="max-h-[90dvh] max-w-[92vw] rounded-2xl object-contain shadow-2xl"
                />
              </DialogContent>
            </Dialog>
          </div>
        ) : payload.kind === "video" ? (
          <div className="flex flex-1 items-center justify-center overflow-auto p-4">
            <video
              src={payload.url}
              controls
              playsInline
              aria-label={citation.sourceName}
              className="max-h-[75dvh] max-w-full rounded-xl border border-border bg-black object-contain shadow-xs"
            />
          </div>
        ) : payload.kind === "audio" ? (
          <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6">
            <audio src={payload.url} controls aria-label={citation.sourceName} className="w-full max-w-md" />
          </div>
        ) : (
          (() => {
            const isMarkdown = MARKDOWN_EXTS.has(payload.ext);
            const isHtml = HTML_EXTS.has(payload.ext);
            const canRenderRich = isMarkdown || isHtml;
            const showRendered = canRenderRich && viewMode === "rendered";
            return (
              <div className="flex h-full min-h-0 flex-col">
                {canRenderRich && (
                  <div className="flex items-center justify-end gap-1 border-b border-border/60 px-3 py-1.5 text-xs">
                    <button
                      type="button"
                      onClick={() => setViewMode("rendered")}
                      className={cn(
                        "cursor-pointer rounded-md px-2 py-0.5 font-medium transition-colors",
                        showRendered
                          ? "bg-foreground/10 text-foreground"
                          : "text-muted-foreground hover:bg-muted hover:text-foreground",
                      )}
                    >
                      预览
                    </button>
                    <button
                      type="button"
                      onClick={() => setViewMode("source")}
                      className={cn(
                        "cursor-pointer rounded-md px-2 py-0.5 font-medium transition-colors",
                        !showRendered
                          ? "bg-foreground/10 text-foreground"
                          : "text-muted-foreground hover:bg-muted hover:text-foreground",
                      )}
                    >
                      源码
                    </button>
                  </div>
                )}
                {showRendered && isHtml ? (
                  <iframe
                    title={`预览 ${citation.sourceName}`}
                    sandbox=""
                    srcDoc={payload.text}
                    className="h-full min-h-0 w-full flex-1 bg-white"
                  />
                ) : showRendered && isMarkdown ? (
                  <div className="flex-1 overflow-auto p-5">
                    <StreamingResponse text={payload.text} status="done" actions={false} />
                  </div>
                ) : (
                  <div className="min-h-0 flex-1">
                    <TextDocumentViewer
                      text={payload.text}
                      highlightText={citation.snippet}
                      location={citation.location}
                      jumpNonce={effectiveJumpNonce}
                    />
                  </div>
                )}
              </div>
            );
          })()
        )}
      </div>
    </aside>
  );
}
