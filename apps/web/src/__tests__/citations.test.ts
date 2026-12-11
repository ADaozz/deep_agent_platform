import { describe, expect, it } from "vitest";

import { extractWebSources } from "@/lib/citations";

describe("extractWebSources (Rare UI WebSearch citations)", () => {
  it("extracts safe markdown and bare URLs, deduplicates, and trims punctuation", () => {
    const sources = extractWebSources(
      "See [DeepSeek](https://www.deepseek.com/) and https://example.com/report.\n" +
        "Duplicate [DeepSeek again](https://www.deepseek.com/).\n" +
        "[Unsafe](javascript:alert(1))",
    );

    expect(sources.map((source) => source.url)).toEqual([
      "https://www.deepseek.com/",
      "https://example.com/report",
    ]);
    expect(sources[0].title).toBe("DeepSeek");
    expect(sources[1].title).toBe("example.com");
    expect(sources.every((source) => source.url.startsWith("https://"))).toBe(true);
  });

  it("caps the source list and never emits empty sources", () => {
    const markdown = Array.from({ length: 12 }, (_, i) => `[Source ${i}](https://example.com/${i})`).join("\n");
    const sources = extractWebSources(markdown, 5);

    expect(sources).toHaveLength(5);
    expect(sources[0].title).toBe("Source 0");
    expect(sources[4].title).toBe("Source 4");
  });
});
