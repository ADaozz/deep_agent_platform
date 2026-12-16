import type { LibraryFile } from "@/lib/api";

export type LibraryFileCategory =
  | "document"
  | "spreadsheet"
  | "presentation"
  | "image"
  | "media"
  | "code"
  | "other";

export const IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "gif", "webp", "bmp", "svg", "avif"]);
export const AUDIO_EXTS = new Set(["mp3", "wav", "m4a", "ogg", "oga", "flac", "aac", "opus"]);
export const VIDEO_EXTS = new Set(["mp4", "webm", "mov", "mkv", "ogv", "m4v", "avi"]);
export const SPREADSHEET_EXTS = new Set(["xlsx", "xlsm", "xls", "csv", "tsv"]);
export const PRESENTATION_EXTS = new Set(["pptx", "ppt", "odp", "key"]);
export const DOCUMENT_EXTS = new Set(["pdf", "docx", "doc", "odt", "rtf", "md", "markdown", "mdx", "txt"]);
export const CODE_EXTS = new Set([
  "py", "ts", "tsx", "js", "jsx", "mjs", "cjs", "json", "jsonl",
  "yaml", "yml", "toml", "ini", "cfg", "xml", "html", "htm", "css",
  "scss", "sql", "sh", "bash", "zsh", "go", "rs", "java", "kt", "c", "cpp", "h", "log",
]);
export const MARKDOWN_EXTS = new Set(["md", "markdown", "mdx"]);
export const HTML_EXTS = new Set(["html", "htm", "xhtml"]);
export const OFFICE_PDF_PREVIEW_EXTS = new Set(["pptx", "ppt", "doc", "xls", "odt", "odp", "rtf"]);

export function fileExtension(filename: string): string {
  const clean = (filename || "").trim().toLowerCase();
  const dot = clean.lastIndexOf(".");
  return dot > 0 ? clean.slice(dot + 1) : "";
}

export function classifyLibraryFile(file: Pick<LibraryFile, "filename" | "content_type">): LibraryFileCategory {
  const ext = fileExtension(file.filename);
  const ct = (file.content_type || "").toLowerCase();
  if (IMAGE_EXTS.has(ext) || ct.startsWith("image/")) return "image";
  if (AUDIO_EXTS.has(ext) || VIDEO_EXTS.has(ext) || ct.startsWith("audio/") || ct.startsWith("video/")) {
    return "media";
  }
  if (SPREADSHEET_EXTS.has(ext) || ct.includes("spreadsheet") || ct.includes("excel")) return "spreadsheet";
  if (PRESENTATION_EXTS.has(ext) || ct.includes("presentation") || ct.includes("powerpoint")) return "presentation";
  if (DOCUMENT_EXTS.has(ext) || ct === "application/pdf" || ct.includes("wordprocessing")) return "document";
  if (CODE_EXTS.has(ext) || ct.startsWith("text/") || ct.includes("json") || ct.includes("xml")) return "code";
  return "other";
}

export function fileTypeLabel(file: Pick<LibraryFile, "filename" | "content_type">): string {
  const ext = fileExtension(file.filename);
  if (ext === "pdf") return "PDF";
  if (ext === "docx" || ext === "doc") return "Word";
  if (ext === "xlsx" || ext === "xlsm" || ext === "xls") return "Excel";
  if (ext === "pptx" || ext === "ppt") return "PPT";
  if (MARKDOWN_EXTS.has(ext)) return "Markdown";
  if (HTML_EXTS.has(ext)) return "HTML";
  if (ext === "csv" || ext === "tsv") return ext.toUpperCase();
  if (IMAGE_EXTS.has(ext)) return "图片";
  if (AUDIO_EXTS.has(ext)) return "音频";
  if (VIDEO_EXTS.has(ext)) return "视频";
  if (ext && CODE_EXTS.has(ext)) return ext.toUpperCase();
  if (ext) return ext.toUpperCase();
  return "文件";
}

export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${Math.max(1, Math.round(kb))} KB`;
  const mb = kb / 1024;
  if (mb < 1024) return `${mb >= 10 ? mb.toFixed(0) : mb.toFixed(1)} MB`;
  return `${(mb / 1024).toFixed(1)} GB`;
}

export function fileSourceLabel(source: string | undefined): string {
  switch ((source || "").toLowerCase()) {
    case "artifact":
      return "任务产物";
    case "knowledge":
      return "知识库";
    case "upload":
    default:
      return "手动上传";
  }
}
