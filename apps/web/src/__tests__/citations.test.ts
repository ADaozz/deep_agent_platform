import { describe, expect, it } from "vitest";

import { extractKnowledgeCitationKeys } from "@/features/knowledge/ChatKnowledge";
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

describe("extractKnowledgeCitationKeys", () => {
  it("extracts single, grouped, and full-width citation keys without false positives", () => {
    const keys = extractKnowledgeCitationKeys(
      "杭州住宿费上限为 480 元 [K1]，例外见 [K2, K3] 及 【K4】；普通编号 K5 不在括号内。",
    );
    expect(Array.from(keys).sort()).toEqual(["K1", "K2", "K3", "K4"]);
  });
});
