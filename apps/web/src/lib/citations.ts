import type { WebSource } from "@/components/ui/web-search";

const MARKDOWN_LINK = /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g;
const BARE_URL = /https?:\/\/[^\s<>"')\]]+/g;

function hostOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

function trimUrl(url: string): string {
  return url.replace(/[.,;:!?]+$/, "");
}

/** Extract real, safe web citations from an assistant answer for the Rare UI WebSearch surface. */
export function extractWebSources(markdown: string, limit = 8): WebSource[] {
  const seen = new Set<string>();
  const sources: WebSource[] = [];
  const lines = markdown.split("\n");

  const add = (url: string, title?: string, line?: string) => {
    const clean = trimUrl(url);
    if (!/^https?:\/\//i.test(clean) || seen.has(clean)) return;
    seen.add(clean);
    const snippet = line?.replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").replace(/https?:\/\/\S+/g, "").trim();
    sources.push({
      id: `src_${sources.length + 1}`,
      title: title?.trim() || hostOf(clean),
      url: clean,
      ...(snippet ? { snippet: snippet.slice(0, 180) } : {}),
    });
  };

  for (const line of lines) {
    for (const match of line.matchAll(MARKDOWN_LINK)) {
      add(match[2], match[1], line);
      if (sources.length >= limit) return sources;
    }
    for (const match of line.matchAll(BARE_URL)) {
      add(match[0], undefined, line);
      if (sources.length >= limit) return sources;
    }
  }

  return sources;
}
