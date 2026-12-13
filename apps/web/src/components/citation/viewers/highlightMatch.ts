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

  // Distinctive rule/reference codes as targeted fallback (e.g. TRV-HZ-01, REV-204, C-01)
  for (const code of raw.matchAll(/[A-Z]{2,8}[-_][A-Z0-9-]{2,16}/g)) {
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
  const needles = buildSearchNeedles(snippet);
  if (!needles.length || !rawText) return null;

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
