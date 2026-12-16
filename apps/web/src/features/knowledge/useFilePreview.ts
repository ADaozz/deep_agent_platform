import { useEffect, useMemo, useState } from "react";

import {
  type AuthSession,
  type SpreadsheetPreview,
  fetchAuthorizedFile,
  fetchSpreadsheetPreview,
} from "@/lib/api";
import { segment } from "@/lib/api/transport";
import {
  AUDIO_EXTS,
  CODE_EXTS,
  HTML_EXTS,
  IMAGE_EXTS,
  MARKDOWN_EXTS,
  OFFICE_PDF_PREVIEW_EXTS,
  VIDEO_EXTS,
  fileExtension,
} from "./fileTypeMeta";

type PreviewTarget = {
  source: "file" | "artifact" | "citation";
  id: string;
  filename: string;
  contentType?: string;
  version?: number | string;
};

type Preview =
  | { kind: "pdf"; data: ArrayBuffer }
  | { kind: "docx"; blob: Blob }
  | { kind: "spreadsheet"; data: SpreadsheetPreview }
  | { kind: "image"; url: string }
  | { kind: "audio"; url: string }
  | { kind: "video"; url: string }
  | { kind: "markdown" | "html" | "code" | "text"; text: string }
  | { kind: "unsupported"; reason?: string };

type Request = PreviewTarget & { session: AuthSession };
type Result = { request: Request; loaded: Preview | null; error: string | null };

const TEXT = new Set(["txt", "rst", "csv", "tsv", "ndjson", "conf", "env"]);

function mediaKind(ext: string, mime: string) {
  if (IMAGE_EXTS.has(ext) || mime.startsWith("image/")) return "image";
  if (AUDIO_EXTS.has(ext) || mime.startsWith("audio/")) return "audio";
  if (VIDEO_EXTS.has(ext) || mime.startsWith("video/")) return "video";
}

function textKind(ext: string, mime: string) {
  if (MARKDOWN_EXTS.has(ext) || mime.includes("markdown")) return "markdown";
  if (HTML_EXTS.has(ext) || mime.includes("text/html")) return "html";
  if (CODE_EXTS.has(ext) || ext === "csv" || ext === "tsv" || /json|xml/.test(mime)) return "code";
  if (TEXT.has(ext) || mime.startsWith("text/") || /javascript|yaml/.test(mime)) return "text";
}

async function load({ session, source, id, filename, contentType }: Request, signal: AbortSignal): Promise<Preview> {
  const ext = filename.toLowerCase() === ".env" ? "env" : fileExtension(filename);
  const artifact = source === "artifact";
  const sheet = ext === "xlsx" || ext === "xlsm";
  if (!artifact && sheet) {
    return { kind: "spreadsheet", data: await fetchSpreadsheetPreview(session, id, signal) };
  }
  const base = `/api/v1/${artifact ? "artifacts" : "files"}/${segment(id)}`;
  const office = OFFICE_PDF_PREVIEW_EXTS.has(ext) || sheet;
  const known = ext === "pdf" || ext === "docx" || mediaKind(ext, "") || textKind(ext, "");
  const preview = office || (source === "citation" && !known);
  const url = `${base}/${preview ? "preview" : artifact ? "download" : "content"}`;
  try {
    const response = await fetchAuthorizedFile(session, url, signal);
    const mime = (response.headers.get("content-type") || contentType || "").toLowerCase();
    if (ext === "pdf" || mime.includes("pdf")) return { kind: "pdf", data: await response.arrayBuffer() };
    if (!office) {
      if (ext === "docx" || mime.includes("wordprocessingml")) return { kind: "docx", blob: await response.blob() };
      const media = mediaKind(ext, mime);
      if (media) {
        const blob = await response.blob();
        signal.throwIfAborted();
        return { kind: media, url: URL.createObjectURL(blob) };
      }
      const kind = textKind(ext, mime);
      if (kind) return { kind, text: await response.text() };
    }
    await response.body?.cancel();
  } catch (error) {
    if (!office || source === "citation" || signal.aborted) throw error;
  }
  return office ? { kind: "unsupported", reason: "当前 Office 格式暂未启用 PDF 转换预览，请直接下载原件查看。" }
    : { kind: "unsupported" };
}

// The same file may back many citations. Only resource or access changes restart I/O.
// Tie the displayed result to that request, including during the render before effect cleanup.
export function useFilePreview(session: AuthSession | null, target: PreviewTarget | null) {
  const { source, id, filename, contentType, version } = target ?? {};
  const request = useMemo(() => session && source && id && filename !== undefined
    ? { session, source, id, filename, contentType, version } : null,
    [session, source, id, filename, contentType, version]);
  const [result, setResult] = useState<Result | null>(null);
  useEffect(() => {
    setResult(null);
    if (!request) return;
    const controller = new AbortController();
    const { signal } = controller;
    let objectUrl: string | undefined;
    load(request, signal).then(
      (loaded) => {
        if ("url" in loaded) objectUrl = loaded.url;
        if (!signal.aborted) setResult({ request, loaded, error: null });
        else if (objectUrl) URL.revokeObjectURL(objectUrl);
      },
      (error) => {
        if (!signal.aborted) setResult({ request, loaded: null, error: error instanceof Error ? error.message : "加载文件预览失败" });
      },
    );
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [request]);
  const current = request && result?.request === request ? result : null;
  return { loaded: current?.loaded ?? null, error: current?.error ?? null, loading: Boolean(request && !current) };
}
