/** Unified citation data model shared across Chat RAG, Web Search, Knowledge Panel, and Memory. */

export type CitationKind = "file" | "web" | "memory";

export interface CitationRef {
  id: string;
  kind: CitationKind;
  /** Compact label shown inside the inline pill (e.g., filename without extension or domain). */
  label: string;
  /** Full source name shown in the hover card header and drawer header. */
  sourceName: string;
  /** Location or title shown prominently in the hover card (e.g., "段落 2", page title). */
  title: string;
  /** Exact quoted evidence text shown in the hover card and highlighted in the preview drawer. */
  snippet: string;
  fileId?: string;
  versionId?: string;
  location?: string;
  url?: string;
}

export function stripFileExtension(filename: string): string {
  return filename.replace(/\.(docx|xlsx|pptx|pdf|md|txt|csv|json|html|doc|xls|ppt)$/i, "").trim() || filename;
}

export function hostLabel(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

export function evidenceToCitationRef(
  hit: {
    source_id?: string;
    file_id: string;
    version_id?: string;
    filename: string;
    location: string;
    text: string;
    key?: string;
  },
  fallbackKey: string,
): CitationRef {
  const id = hit.key || fallbackKey;
  return {
    id,
    kind: "file",
    label: stripFileExtension(hit.filename),
    sourceName: hit.filename,
    title: hit.location || "原文摘录",
    snippet: hit.text,
    fileId: hit.file_id,
    versionId: hit.version_id,
    location: hit.location,
  };
}

export function webLinkToCitationRef(url: string, label?: string, snippet?: string, id?: string): CitationRef {
  const domain = hostLabel(url);
  const cleanLabel = label?.trim() && !/^https?:\/\//i.test(label.trim()) ? label.trim() : domain;
  return {
    id: id || url,
    kind: "web",
    label: cleanLabel,
    sourceName: domain,
    title: cleanLabel,
    snippet: snippet?.trim() || url,
    url,
  };
}
