/** Pure helpers for matching cited excerpts and locations across original documents. */

export function normalizeForSearch(value: string): string {
  return value.replace(/\s+/g, "").toLowerCase();
}

/** Build prioritized normalized needles from a cited snippet to match reliably across line wraps. */
export function buildSearchNeedles(snippet?: string): string[] {
  const raw = (snippet || "").trim();
  if (!raw) return [];
  const needles: string[] = [];
  const push = (candidate: string) => {
    const norm = normalizeForSearch(candidate);
    if (norm.length >= 4 && !needles.includes(norm)) {
      needles.push(norm);
    }
  };

  push(raw);
  if (raw.length > 60) push(raw.slice(0, 60));

  // Full lines / sentences first so multi-paragraph chunks highlight the full matching clause.
  for (const part of raw.split(/[。！？；\n]/)) {
    const trimmed = part.trim();
    if (trimmed.length >= 8) {
      push(trimmed);
      if (trimmed.length > 48) push(trimmed.slice(0, 48));
    }
  }
  for (const part of raw.split(/[:：]/)) {
    const trimmed = part.trim();
    if (trimmed.length >= 8) {
      push(trimmed);
      if (trimmed.length > 36) push(trimmed.slice(0, 36));
    }
  }

  // Distinctive rule/reference codes as targeted fallback (e.g. TRV-HZ-01, G-001-004, TK-001001)
  for (const code of raw.matchAll(/[A-Z]{1,8}[-_][A-Z0-9-]{2,16}/g)) {
    push(code[0]);
  }

  // Sliding shorter windows as final fallback
  const compact = normalizeForSearch(raw);
  if (compact.length >= 16) {
    push(compact.slice(0, 20));
    push(compact.slice(Math.floor(compact.length / 2) - 8, Math.floor(compact.length / 2) + 12));
  }
  return needles;
}

/** Extract 1-based page/slide number from citation location like "第 3 页" or "幻灯片 2". */
export function parseTargetPage(location?: string): number | null {
  if (!location) return null;
  const match = location.match(/(?:第\s*(\d+)\s*页|幻灯片\s*(\d+)|page\s*(\d+)|slide\s*(\d+))/i);
  if (!match) return null;
  const num = Number(match[1] || match[2] || match[3] || match[4]);
  return Number.isFinite(num) && num >= 1 ? num : null;
}

/** Extract 1-based paragraph number from location like "段落 2". */
export function parseTargetParagraph(location?: string): number | null {
  if (!location) return null;
  const match = location.match(/段落\s*(\d+)/);
  if (!match) return null;
  const num = Number(match[1]);
  return Number.isFinite(num) && num >= 1 ? num : null;
}

/** Extract 1-based table and row number from Word location like "表 1 · 行 3". */
export function parseTargetTableRow(location?: string): { table?: number; row?: number } {
  if (!location) return {};
  const match = location.match(/表\s*(\d+)\s*·\s*行\s*(\d+)/);
  if (!match) return {};
  const table = Number(match[1]);
  const row = Number(match[2]);
  return {
    table: Number.isFinite(table) && table >= 1 ? table : undefined,
    row: Number.isFinite(row) && row >= 1 ? row : undefined,
  };
}

/** Extract 1-based line number from text/markdown location like "第001章 · 行 42" or "行 18". */
export function parseTargetLine(location?: string): number | null {
  if (!location || /表\s*\d+/.test(location)) return null;
  const match = location.match(/行\s*(\d+)/);
  if (!match) return null;
  const num = Number(match[1]);
  return Number.isFinite(num) && num >= 1 ? num : null;
}

/** Extract sheet name and 1-based row number from Excel location like "Sheet1!A4:D4". */
export function parseSpreadsheetTarget(location?: string): { sheet?: string; row?: number } {
  if (!location) return {};
  const bang = location.indexOf("!");
  const sheet = bang > 0 ? location.slice(0, bang).trim() : undefined;
  const cellPart = bang > 0 ? location.slice(bang + 1) : location;
  const rowMatch = cellPart.match(/[A-Z]+(\d+)/i);
  const row = rowMatch ? Number(rowMatch[1]) : undefined;
  return { sheet, row: row && Number.isFinite(row) && row >= 1 ? row : undefined };
}

/** Map a match range on whitespace-stripped normalized text back to raw string [start, end). */
export function findRawMatchRange(rawText: string, snippet?: string): [number, number] | null {
  if (!rawText || !snippet?.trim()) return null;

  // Fast exact raw probe first (instant even on multi-MB text).
  const trimmed = snippet.trim();
  const exactIdx = rawText.indexOf(trimmed);
  if (exactIdx !== -1) {
    return [exactIdx, exactIdx + trimmed.length];
  }

  // Only perform full character-map normalization on bounded text (e.g. a single page or block).
  const needles = buildSearchNeedles(snippet);
  if (!needles.length) return null;

  let norm = "";
  const map: number[] = [];
  for (let i = 0; i < rawText.length; i += 1) {
    const ch = rawText[i];
    if (!/\s/.test(ch)) {
      norm += ch.toLowerCase();
      map.push(i);
    }
  }

  for (const needle of needles) {
    const idx = norm.indexOf(needle);
    if (idx !== -1) {
      const start = map[idx];
      const end = map[idx + needle.length - 1] + 1;
      return [start, end];
    }
  }
  return null;
}

export interface TextPage {
  pageNumber: number;
  startLine: number;
  endLine: number;
  text: string;
}

/** Paginate a plain text / Markdown document cleanly along line boundaries without dropping content. */
export function paginateTextDocument(
  fullText: string,
  opts: { maxLinesPerPage?: number; maxCharsPerPage?: number } = {},
): TextPage[] {
  const maxLines = opts.maxLinesPerPage ?? 55;
  const maxChars = opts.maxCharsPerPage ?? 2800;
  const lines = fullText.split(/\r?\n/);
  const pages: TextPage[] = [];
  let startIdx = 0;

  while (startIdx < lines.length) {
    let endIdx = startIdx;
    let charCount = 0;
    while (endIdx < lines.length) {
      const nextLen = lines[endIdx].length + 1;
      if (endIdx > startIdx && (endIdx - startIdx >= maxLines || charCount + nextLen > maxChars)) {
        break;
      }
      charCount += nextLen;
      endIdx += 1;
    }
    pages.push({
      pageNumber: pages.length + 1,
      startLine: startIdx + 1,
      endLine: endIdx,
      text: lines.slice(startIdx, endIdx).join("\n"),
    });
    startIdx = endIdx;
  }

  return pages.length ? pages : [{ pageNumber: 1, startLine: 1, endLine: 1, text: "" }];
}

/** Fast O(N) lookup of which 1-based page contains a citation (line hint first, then text probes). */
export function locateTextCitationPage(
  pages: TextPage[],
  snippet?: string,
  location?: string,
): number {
  if (!pages.length) return 1;

  // 1. Honor explicit line hint from backend parser (e.g. "第005章 · 行 1234").
  const targetLine = parseTargetLine(location);
  if (targetLine !== null) {
    const linePage = pages.find((p) => targetLine >= p.startLine && targetLine <= p.endLine);
    if (linePage) return linePage.pageNumber;
  }

  const raw = (snippet || "").trim();
  if (!raw) return 1;

  // 2. Fast literal probes (no huge allocations — handles 23 MB files in a few milliseconds).
  const quickProbes: string[] = [];
  if (raw.length >= 6) quickProbes.push(raw.slice(0, Math.min(raw.length, 48)));
  for (const code of raw.matchAll(/[A-Z]{1,8}[-_][A-Z0-9-]{2,16}/g)) {
    quickProbes.push(code[0]);
  }
  for (const part of raw.split(/[。！？；\n]/)) {
    const t = part.trim();
    if (t.length >= 8) quickProbes.push(t.slice(0, 32));
  }

  for (const probe of quickProbes) {
    const hit = pages.find((p) => p.text.includes(probe));
    if (hit) return hit.pageNumber;
  }

  // 3. Normalized fallback across pages (for whitespace/case differences).
  const needles = buildSearchNeedles(snippet).slice(0, 6);
  for (const page of pages) {
    const norm = normalizeForSearch(page.text);
    if (needles.some((needle) => norm.includes(needle))) {
      return page.pageNumber;
    }
  }

  return 1;
}
