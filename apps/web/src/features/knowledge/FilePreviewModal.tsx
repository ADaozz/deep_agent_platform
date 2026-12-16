"use client";

import {
  Check,
  Code2,
  Copy,
  Download,
  Eye,
  FileAudio,
  FileCode2,
  FileSpreadsheet,
  FileText,
  FileVideo,
  Image as ImageIcon,
  Loader2,
  Maximize2,
  Minimize2,
  Presentation,
  RotateCcw,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import React, { useEffect, useRef, useState } from "react";

import { DocxDocumentViewer } from "@/components/citation/viewers/DocxDocumentViewer";
import { PdfDocumentViewer } from "@/components/citation/viewers/PdfDocumentViewer";
import { SpreadsheetDocumentViewer } from "@/components/citation/viewers/SpreadsheetDocumentViewer";
import { TextDocumentViewer } from "@/components/citation/viewers/TextDocumentViewer";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { StreamingResponse } from "@/components/ui/streaming-response";
import {
  type ArtifactItem,
  type AuthSession,
  type LibraryFile,
  fetchAuthorizedBlob,
} from "@/lib/api";
import { copyTextToClipboard } from "@/lib/clipboard";
import { cn } from "@/lib/utils";
import {
  AUDIO_EXTS,
  classifyLibraryFile,
  fileExtension,
  fileTypeLabel,
  formatFileSize,
} from "./fileTypeMeta";
import { useFilePreview } from "./useFilePreview";

const ZOOM_MIN = 0.5;
const ZOOM_MAX = 2.0;
const ZOOM_STEP = 0.25;

function previewHeaderIcon(file: Pick<LibraryFile, "filename" | "content_type">) {
  const cat = classifyLibraryFile(file);
  const ext = fileExtension(file.filename);
  if (cat === "image") return <ImageIcon className="size-4 text-sky-500" />;
  if (cat === "spreadsheet") return <FileSpreadsheet className="size-4 text-emerald-500" />;
  if (cat === "presentation") return <Presentation className="size-4 text-amber-500" />;
  if (cat === "media") {
    return AUDIO_EXTS.has(ext) ? (
      <FileAudio className="size-4 text-indigo-500" />
    ) : (
      <FileVideo className="size-4 text-pink-500" />
    );
  }
  if (cat === "code") return <FileCode2 className="size-4 text-violet-500" />;
  return <FileText className="size-4 text-rose-500" />;
}

export interface FilePreviewModalProps {
  session: AuthSession | null;
  file?: LibraryFile | null;
  artifact?: ArtifactItem | null;
  onClose: () => void;
}

/**
 * Centered large Modal / Lightbox file preview for Library files and chat/artifact attachments.
 * Supports both uploaded LibraryFile items and assistant-generated ArtifactItem deliverables
 * without squeezing or flashing the underlying conversation layout.
 */
export function FilePreviewModal({ session, file = null, artifact = null, onClose }: FilePreviewModalProps) {
  const targetKey = file ? `file:${file.file_id}` : artifact ? `art:${artifact.artifact_id}` : null;
  const targetFilename = file?.filename ?? artifact?.filename ?? "";
  const targetContentType = file?.content_type ?? artifact?.content_type ?? "application/octet-stream";
  const targetMeta = file
    ? formatFileSize(file.size_bytes)
    : artifact
      ? `v${artifact.latest_version}`
      : "";
  const isOpen = Boolean(file || artifact);

  const { loaded, error, loading } = useFilePreview(session, file
    ? { source: "file", id: file.file_id, filename: file.filename, contentType: file.content_type }
    : artifact
      ? { source: "artifact", id: artifact.artifact_id, filename: artifact.filename,
          contentType: artifact.content_type, version: artifact.latest_version }
      : null);
  const [fullscreen, setFullscreen] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [richMode, setRichMode] = useState<"rendered" | "source">("rendered");
  const [copied, setCopied] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const copyTimerRef = useRef<number | undefined>(undefined);

  useEffect(() => {
    setZoom(1);
    setRichMode("rendered");
    setFullscreen(false);
    setCopied(false);
  }, [targetKey]);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== undefined) window.clearTimeout(copyTimerRef.current);
    };
  }, []);

  const handleDownload = async () => {
    if (!session || (!file && !artifact) || downloading) return;
    setDownloading(true);
    try {
      const endpoint = file
        ? `/api/v1/files/${encodeURIComponent(file.file_id)}/content`
        : `/api/v1/artifacts/${encodeURIComponent(artifact!.artifact_id)}/download`;
      const { blob } = await fetchAuthorizedBlob(session, endpoint);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = targetFilename;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } finally {
      setDownloading(false);
    }
  };

  const copyableText = loaded && "text" in loaded ? loaded.text : null;

  const handleCopy = async () => {
    if (!copyableText) return;
    const ok = await copyTextToClipboard(copyableText);
    if (ok) {
      setCopied(true);
      window.clearTimeout(copyTimerRef.current);
      copyTimerRef.current = window.setTimeout(() => setCopied(false), 1600);
    }
  };

  const supportsZoom = loaded?.kind === "image" || loaded?.kind === "pdf" || loaded?.kind === "docx";
  const supportsRichToggle = loaded?.kind === "markdown" || loaded?.kind === "html";

  return (
    <Dialog open={isOpen} onOpenChange={(open) => { if (!open) onClose(); }}>
      <DialogContent
        showCloseButton={false}
        finalFocus={false}
        data-testid="library-file-preview-modal"
        data-preview-fullscreen={fullscreen ? "true" : "false"}
        data-preview-kind={error ? "error" : loaded?.kind ?? "loading"}
        className={cn(
          "flex flex-col gap-0 overflow-hidden bg-background p-0 shadow-2xl transition-[width,height,border-radius] duration-200",
          fullscreen
            ? "h-dvh w-screen max-w-none rounded-none border-0 sm:max-w-none"
            : "h-[min(88dvh,860px)] w-[min(94vw,1120px)] max-w-none rounded-2xl border border-border/80 sm:max-w-[min(94vw,1120px)]",
        )}
      >
        <DialogTitle className="sr-only">
          {isOpen ? `文件预览：${targetFilename}` : "文件预览"}
        </DialogTitle>

        {/* Top Modal Header */}
        <div className="flex shrink-0 items-center justify-between gap-3 border-b border-border/70 px-4 py-3 sm:px-5">
          <div className="flex min-w-0 items-center gap-2.5">
            {isOpen && (
              <span className="flex size-8 shrink-0 items-center justify-center rounded-xl bg-foreground/[0.05]">
                {previewHeaderIcon({ filename: targetFilename, content_type: targetContentType })}
              </span>
            )}
            <div className="min-w-0">
              <div className="truncate text-sm font-semibold text-foreground" title={targetFilename}>
                {targetFilename}
              </div>
              {isOpen && (
                <div className="flex items-center gap-1.5 text-[11px] text-muted-foreground">
                  <span>{fileTypeLabel({ filename: targetFilename, content_type: targetContentType })}</span>
                  {targetMeta && (
                    <>
                      <span aria-hidden="true">·</span>
                      <span className="tabular-nums">{targetMeta}</span>
                    </>
                  )}
                </div>
              )}
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            {supportsRichToggle && (
              <div
                className="mr-1 inline-flex items-center rounded-full border border-border/70 bg-muted/40 p-0.5 text-[11px]"
                role="tablist"
                aria-label="预览模式"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={richMode === "rendered"}
                  onClick={() => setRichMode("rendered")}
                  className={cn(
                    "inline-flex cursor-pointer items-center gap-1 rounded-full px-2.5 py-1 font-medium transition-colors",
                    richMode === "rendered"
                      ? "bg-background text-foreground shadow-2xs"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  <Eye className="size-3" />
                  <span>阅读</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={richMode === "source"}
                  onClick={() => setRichMode("source")}
                  className={cn(
                    "inline-flex cursor-pointer items-center gap-1 rounded-full px-2.5 py-1 font-medium transition-colors",
                    richMode === "source"
                      ? "bg-background text-foreground shadow-2xs"
                      : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  <Code2 className="size-3" />
                  <span>源码</span>
                </button>
              </div>
            )}

            {supportsZoom && (
              <div
                data-testid="file-preview-zoom-controls"
                className="mr-1 hidden items-center gap-0.5 rounded-full border border-border/70 bg-muted/35 px-1 py-0.5 sm:inline-flex"
              >
                <button
                  type="button"
                  aria-label="缩小"
                  title="缩小"
                  disabled={zoom <= ZOOM_MIN}
                  onClick={() => setZoom((z) => Math.max(ZOOM_MIN, Math.round((z - ZOOM_STEP) * 100) / 100))}
                  className="inline-flex size-6 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-background hover:text-foreground disabled:opacity-35"
                >
                  <ZoomOut className="size-3.5" />
                </button>
                <button
                  type="button"
                  aria-label="重置缩放"
                  title="重置为 100%"
                  onClick={() => setZoom(1)}
                  className="min-w-11 cursor-pointer rounded-full px-1.5 text-center text-[11px] font-medium tabular-nums text-foreground/85 hover:bg-background"
                >
                  {Math.round(zoom * 100)}%
                </button>
                <button
                  type="button"
                  aria-label="放大"
                  title="放大"
                  disabled={zoom >= ZOOM_MAX}
                  onClick={() => setZoom((z) => Math.min(ZOOM_MAX, Math.round((z + ZOOM_STEP) * 100) / 100))}
                  className="inline-flex size-6 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-background hover:text-foreground disabled:opacity-35"
                >
                  <ZoomIn className="size-3.5" />
                </button>
                {zoom !== 1 && (
                  <button
                    type="button"
                    aria-label="适应窗口"
                    title="适应窗口"
                    onClick={() => setZoom(1)}
                    className="inline-flex size-6 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-background hover:text-foreground"
                  >
                    <RotateCcw className="size-3" />
                  </button>
                )}
              </div>
            )}

            {copyableText !== null && (
              <button
                type="button"
                aria-label="复制全文"
                title={copied ? "已复制" : "复制全文"}
                onClick={() => void handleCopy()}
                className="inline-flex size-8 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                {copied ? <Check className="size-4 text-emerald-500" /> : <Copy className="size-4" />}
              </button>
            )}

            <button
              type="button"
              aria-label="下载文件"
              title="下载原件"
              disabled={downloading}
              onClick={() => void handleDownload()}
              className="inline-flex size-8 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40"
            >
              {downloading ? <Loader2 className="size-4 animate-spin" /> : <Download className="size-4" />}
            </button>

            <button
              type="button"
              data-testid="file-preview-fullscreen-toggle"
              aria-label={fullscreen ? "退出全屏" : "全屏预览"}
              title={fullscreen ? "退出全屏" : "全屏预览"}
              onClick={() => setFullscreen((v) => !v)}
              className="inline-flex size-8 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              {fullscreen ? <Minimize2 className="size-4" /> : <Maximize2 className="size-4" />}
            </button>

            <button
              type="button"
              data-testid="file-preview-close"
              aria-label="关闭预览"
              title="关闭 (Esc)"
              onClick={onClose}
              className="inline-flex size-8 cursor-pointer items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
            >
              <X className="size-4" />
            </button>
          </div>
        </div>

        {/* Main Preview Viewport */}
        <div className="relative flex min-h-0 flex-1 flex-col overflow-hidden">
          {loading ? (
            <div className="flex flex-1 items-center justify-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="size-4 animate-spin" />
              <span>正在加载原件预览…</span>
            </div>
          ) : error ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
              <p className="text-sm font-medium text-foreground">无法加载预览</p>
              <p className="text-xs text-muted-foreground">{error}</p>
              <button
                type="button"
                onClick={() => void handleDownload()}
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-full bg-neutral-900 px-4 py-2 text-xs font-medium text-white hover:opacity-90 dark:bg-neutral-100 dark:text-neutral-900"
              >
                <Download className="size-3.5" />
                <span>下载原件</span>
              </button>
            </div>
          ) : loaded?.kind === "pdf" ? (
            <PdfDocumentViewer
              data={loaded.data}
              filename={targetFilename || "document.pdf"}
              zoom={zoom}
            />
          ) : loaded?.kind === "docx" ? (
            <DocxDocumentViewer
              blob={loaded.blob}
              filename={targetFilename || "document.docx"}
              zoom={zoom}
            />
          ) : loaded?.kind === "spreadsheet" ? (
            <SpreadsheetDocumentViewer data={loaded.data} />
          ) : loaded?.kind === "image" ? (
            <div className="flex flex-1 items-center justify-center overflow-auto bg-neutral-100/80 p-6 dark:bg-neutral-950/80">
              <img
                src={loaded.url}
                alt={targetFilename || "预览图片"}
                style={{
                  transform: `scale(${zoom})`,
                  transformOrigin: "center center",
                }}
                className="max-h-full max-w-full rounded-xl object-contain shadow-md transition-transform duration-150"
              />
            </div>
          ) : loaded?.kind === "video" ? (
            <div className="flex flex-1 items-center justify-center bg-black/90 p-6">
              <video
                src={loaded.url}
                controls
                playsInline
                className="max-h-full max-w-full rounded-xl shadow-2xl"
              />
            </div>
          ) : loaded?.kind === "audio" ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-5 bg-neutral-100/70 p-8 dark:bg-neutral-950/60">
              <span className="flex size-16 items-center justify-center rounded-2xl bg-indigo-500/12 text-indigo-500">
                <FileAudio className="size-8" />
              </span>
              <div className="text-center">
                <p className="text-sm font-medium text-foreground">{targetFilename}</p>
                {targetMeta && (
                  <p className="mt-0.5 text-xs text-muted-foreground">{targetMeta}</p>
                )}
              </div>
              <audio src={loaded.url} controls className="w-full max-w-md" />
            </div>
          ) : loaded?.kind === "markdown" ? (
            richMode === "rendered" ? (
              <div className="flex-1 overflow-auto bg-neutral-100/50 p-6 dark:bg-neutral-950/40">
                <div className="mx-auto max-w-3xl rounded-2xl border border-border/60 bg-background px-7 py-6 shadow-2xs">
                  <StreamingResponse text={loaded.text} status="done" actions={false} />
                </div>
              </div>
            ) : (
              <TextDocumentViewer text={loaded.text} codeMode />
            )
          ) : loaded?.kind === "html" ? (
            richMode === "rendered" ? (
              <iframe
                title={targetFilename || "HTML 预览"}
                sandbox=""
                srcDoc={loaded.text}
                className="size-full flex-1 border-0 bg-white"
              />
            ) : (
              <TextDocumentViewer text={loaded.text} codeMode />
            )
          ) : loaded?.kind === "code" ? (
            <TextDocumentViewer text={loaded.text} codeMode />
          ) : loaded?.kind === "text" ? (
            <TextDocumentViewer text={loaded.text} />
          ) : loaded?.kind === "unsupported" ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">
              <span className="flex size-14 items-center justify-center rounded-2xl bg-muted text-muted-foreground">
                <FileText className="size-7" />
              </span>
              <p className="text-sm font-medium text-foreground">{targetFilename}</p>
              <p className="max-w-sm text-xs text-muted-foreground">
                {loaded.reason || "暂不支持在线预览此文件格式，可下载原件在本地打开。"}
              </p>
              <button
                type="button"
                onClick={() => void handleDownload()}
                className="mt-1 inline-flex cursor-pointer items-center gap-1.5 rounded-full bg-neutral-900 px-4 py-2 text-xs font-medium text-white hover:opacity-90 dark:bg-neutral-100 dark:text-neutral-900"
              >
                <Download className="size-3.5" />
                <span>下载原件</span>
              </button>
            </div>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  );
}
