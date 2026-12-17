/** Unified citation data model shared across Chat RAG, Web Search, Knowledge Panel, and Memory. */

export type CitationKind = "file" | "web" | "memory";

export interface CitationRef {
  id: string;
  /** 1-based sequence number scoped strictly to a single answer (never shared across messages/chats). */
  index?: number;
  kind: CitationKind;
  /** Compact label shown inside the inline pill (e.g., filename without extension or domain). */
  label: string;
  /** Full source name shown in the hover card header, footer pill, and drawer header. */
  sourceName: string;
  /** Location or title shown prominently in the hover card (e.g., "段落 2", page title). */
  title: string;
  /** Exact quoted evidence text shown in the hover card and highlighted in the preview drawer. */
  snippet: string;
  fileId?: string;
  versionId?: string;
  location?: string;
  url?: string;
  favicon?: string;
}

export function isSafeHttpUrl(url: string | undefined | null): url is string {
  if (!url) return false;
  try {
    const parsed = new URL(url.trim());
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

export function openExternalWebCitation(citation: CitationRef): boolean {
  if (citation.kind !== "web" || !isSafeHttpUrl(citation.url)) {
    return false;
  }
  if (typeof window !== "undefined") {
    window.open(citation.url, "_blank", "noopener,noreferrer");
  }
  return true;
}

export interface CitedSourceGroup {
  groupKey: string;
  primary: CitationRef;
  citations: CitationRef[];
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

const INLINE_REF_SCAN_RE =
  /(?:\[|【)\s*((?:K\d+|M\d+|A\d+|\d+)(?:\s*[,，、;；]\s*(?:K\d+|M\d+|A\d+|\d+))*)\s*(?:\]|】)(?!\()|\[[^\]]+\]\((https?:\/\/[^)\s]+)\)/g;

/**
 * Assign deterministic 1-based numbers strictly within ONE assistant answer,
 * ordered by first appearance in the answer prose (never leaking across turns or conversations).
 */
export function assignAnswerCitationNumbers(
  content: string,
  rawMap: ReadonlyMap<string, CitationRef>,
  extraUnreferenced: CitationRef[] = [],
): {
  citationMap: Map<string, CitationRef>;
  orderedCitations: CitationRef[];
} {
  const refToNumbered = new Map<CitationRef, CitationRef>();
  const ordered: CitationRef[] = [];
  let seq = 0;

  const register = (orig: CitationRef): CitationRef => {
    const existing = refToNumbered.get(orig);
    if (existing) return existing;
    seq += 1;
    const numbered: CitationRef = { ...orig, index: seq };
    refToNumbered.set(orig, numbered);
    ordered.push(numbered);
    return numbered;
  };

  // 1. Scan answer text in reading order so inline badges read 1, 2, 3... naturally.
  for (const match of content.matchAll(INLINE_REF_SCAN_RE)) {
    if (match[1]) {
      for (const token of match[1].matchAll(/\b(K\d+|M\d+|A\d+|\d+)\b/g)) {
        const found = rawMap.get(token[1]);
        if (found) register(found);
      }
    } else if (match[2]) {
      const url = match[2].replace(/[.,;:!?]+$/, "");
      const found = rawMap.get(match[2]) ?? rawMap.get(url);
      if (found) register(found);
    }
  }

  // 2. Register any trailing unreferenced citations belonging to this single answer.
  for (const extra of extraUnreferenced) {
    register(extra);
  }

  // 3. Build a fresh cloned map preserving all lookup aliases (e.g. "1" and "K1" pointing to the same numbered ref).
  const citationMap = new Map<string, CitationRef>();
  for (const [key, orig] of rawMap.entries()) {
    const numbered = refToNumbered.get(orig) ?? orig;
    citationMap.set(key, numbered);
  }

  return { citationMap, orderedCitations: ordered };
}

/** Group an answer's citations by unique file / web source for the compact paper-style footer strip. */
export function groupCitationsBySource(citations: CitationRef[]): CitedSourceGroup[] {
  const groups = new Map<string, CitedSourceGroup>();
  for (const ref of citations) {
    const groupKey =
      ref.kind === "file"
        ? `file:${ref.fileId || ref.sourceName}`
        : ref.kind === "web"
          ? `web:${ref.url || ref.sourceName}`
          : `memory:${ref.id}`;
    const existing = groups.get(groupKey);
    if (existing) {
      existing.citations.push(ref);
    } else {
      groups.set(groupKey, { groupKey, primary: ref, citations: [ref] });
    }
  }
  return Array.from(groups.values());
}
