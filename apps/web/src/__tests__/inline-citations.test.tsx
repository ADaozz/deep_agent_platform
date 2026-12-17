import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CitationFooterBar } from "@/components/citation/CitationFooterBar";
import { CitationPreviewDrawer } from "@/components/citation/CitationPreviewDrawer";
import {
  type CitationRef,
  assignAnswerCitationNumbers,
  evidenceToCitationRef,
  webLinkToCitationRef,
} from "@/components/citation/types";
import {
  findRawMatchRange,
  locateTextCitationPage,
  paginateTextDocument,
  parseSpreadsheetTarget,
  parseTargetLine,
  parseTargetPage,
  parseTargetParagraph,
  parseTargetTableRow,
} from "@/components/citation/viewers/highlightMatch";
import { StreamingResponse } from "@/components/ui/streaming-response";
import type { AuthSession } from "@/lib/api";

const SESSION: AuthSession = {
  token: "tok",
  principalId: "usr_1",
  email: "dev@deep-agent.local",
  displayName: "Dev",
  tenantId: "ten_1",
  workspaceId: "ws_1",
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Unified inline citation pills, hover card, and direct original preview drawer", () => {
  it("renders [K1] inline as a compact pill, shows filename + excerpt on hover, and triggers drawer on click", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    const ref1 = evidenceToCitationRef(
      {
        file_id: "file_1",
        filename: "差旅报销规定_动态验收.docx",
        location: "段落 2",
        text: "第三条 住宿标准：员工赴杭州出差，住宿费报销上限为每人每晚 480 元（TRV-HZ-01）。",
        key: "K1",
      },
      "K1",
    );
    const map = new Map<string, CitationRef>([["K1", ref1]]);

    render(
      <StreamingResponse
        text="杭州住宿费上限为 480 元 [K1]。"
        status="done"
        actions={false}
        citations={map}
        onSelectCitation={onSelect}
      />,
    );

    const pill = screen.getByRole("button", { name: "查看来源 差旅报销规定_动态验收.docx" });
    expect(pill).toHaveTextContent("差旅报销规定_动态验收");
    expect(screen.queryByText("[K1]")).not.toBeInTheDocument();

    // Hover displays source filename, location, and exact cited excerpt.
    await user.hover(pill);
    const card = await screen.findByRole("tooltip");
    expect(card).toHaveTextContent("差旅报销规定_动态验收.docx");
    expect(card).toHaveTextContent("段落 2");
    expect(card).toHaveTextContent("每人每晚 480 元");

    // Clicking opens the preview drawer callback.
    await user.click(pill);
    expect(onSelect).toHaveBeenCalledWith(ref1);
  });

  it("groups adjacent [K1][K2] citations into one pill with +1 badge and renders web links as pills too", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    const ref1 = evidenceToCitationRef(
      { file_id: "f1", filename: "policy.docx", location: "段落 1", text: "第一条内容", key: "K1" },
      "K1",
    );
    const ref2 = evidenceToCitationRef(
      { file_id: "f1", filename: "policy.docx", location: "段落 2", text: "第二条内容", key: "K2" },
      "K2",
    );
    const map = new Map<string, CitationRef>([
      ["K1", ref1],
      ["K2", ref2],
    ]);

    render(
      <StreamingResponse
        text="结论如下 [K1][K2]，另见 [ChatGPT Learn](https://example.com/learn)。"
        status="done"
        actions={false}
        citations={map}
        onSelectCitation={onSelect}
      />,
    );

    const filePill = screen.getByRole("button", { name: "查看来源 policy.docx" });
    expect(filePill).toHaveTextContent("policy");
    expect(filePill).toHaveTextContent("+1");

    await user.hover(filePill);
    expect(await screen.findByText("1/2")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "下一条引用" }));
    expect(screen.getByText("2/2")).toBeInTheDocument();
    expect(screen.getByText("第二条内容")).toBeInTheDocument();

    const webPill = screen.getByRole("button", { name: "查看来源 example.com" });
    expect(webPill).toHaveTextContent("ChatGPT Learn");
    const webPillImg = webPill.querySelector("img");
    expect(webPillImg).not.toBeNull();
    expect(webPillImg?.getAttribute("src")).toContain("google.com/s2/favicons?domain=example.com");

    // Clicking a web citation opens the webpage directly instead of calling onSelect (right drawer).
    const openSpy = vi.spyOn(window, "open").mockImplementation(() => null);
    try {
      await user.click(webPill);
      expect(openSpy).toHaveBeenCalledWith("https://example.com/learn", "_blank", "noopener,noreferrer");
      expect(onSelect).not.toHaveBeenCalled();

      // Clicking a file citation still invokes onSelect for the right-hand preview drawer.
      await user.click(filePill);
      expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ kind: "file", sourceName: "policy.docx" }));
    } finally {
      openSpy.mockRestore();
    }
  });

  it("opens original text/markdown file directly with highlighted excerpt and no chunk-list tab", async () => {
    const fullDoc = [
      "# 公司差旅报销管理规定（2026版）",
      "",
      "第三条 住宿标准：员工赴杭州出差的住宿费上限为每人每晚 480 元（规则编号 TRV-HZ-01）。",
      "第四条 交通标准：高铁二等座实报实销。",
    ].join("\n");

    const fetchMock = vi.fn().mockResolvedValue(
      new Response(fullDoc, {
        status: 200,
        headers: { "content-type": "text/markdown; charset=utf-8" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const ref1 = evidenceToCitationRef(
      {
        file_id: "file_md",
        filename: "差旅报销规定.md",
        location: "段落 2",
        text: "第三条 住宿标准：员工赴杭州出差的住宿费上限为每人每晚 480 元（规则编号 TRV-HZ-01）。",
        key: "K1",
      },
      "K1",
    );

    const { container } = render(<CitationPreviewDrawer session={SESSION} citation={ref1} onClose={() => {}} />);

    await waitFor(() => expect(container.querySelector('[data-citation-highlight="true"]')).not.toBeNull());
    const mark = container.querySelector('[data-citation-highlight="true"]');
    expect(mark?.textContent).toContain("480 元");
    expect(screen.queryByText("原文定位")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "原件预览" })).not.toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/v1/files/file_md/content",
      expect.objectContaining({ headers: expect.any(Object) }),
    );
  });

  it("opens original spreadsheet preview, selects cited sheet, and highlights target row", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          file_id: "file_xlsx",
          filename: "差旅标准.xlsx",
          sheets: [
            { name: "总览", rows: [["城市", "说明"], ["北京", "一线"]] },
            { name: "住宿上限", rows: [["城市", "标准"], ["上海", "650"], ["杭州", "480"]] },
          ],
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const refSheet = evidenceToCitationRef(
      {
        file_id: "file_xlsx",
        filename: "差旅标准.xlsx",
        location: "住宿上限!A3:B3",
        text: "杭州 480",
        key: "K1",
      },
      "K1",
    );

    const { container } = render(<CitationPreviewDrawer session={SESSION} citation={refSheet} onClose={() => {}} />);

    await waitFor(() => expect(container.querySelector('tr[data-citation-highlight="true"]')).not.toBeNull());
    const row = container.querySelector('tr[data-citation-highlight="true"]');
    expect(row?.textContent).toContain("杭州");
    expect(row?.textContent).toContain("480");
    expect(screen.queryByText("原文定位")).not.toBeInTheDocument();
  });

  it("jumps directly to the cited page and switches highlight when clicking top sibling tabs without refetching", async () => {
    const user = userEvent.setup();
    const lines: string[] = [];
    for (let i = 1; i <= 180; i += 1) {
      if (i === 10) {
        lines.push("[G-001-010] 第一章总则：北岬站点正式口径以唯一提交事件为准（口令 ORCHID-91）。");
      } else if (i === 145) {
        lines.push("[G-003-145] 第三章复核条款：跨窗口汇总前必须核对隔离批次恢复记录（规则 REV-309）。");
      } else {
        lines.push(`第 ${i} 行普通正文记录，用于验证多页原件完整展示与跳页高亮。`);
      }
    }
    const fullDoc = lines.join("\n");

    const fetchMock = vi.fn().mockImplementation(async () =>
      new Response(fullDoc, {
        status: 200,
        headers: { "content-type": "text/markdown; charset=utf-8" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const refPage1: CitationRef = {
      ...evidenceToCitationRef(
        {
          file_id: "file_long_md",
          filename: "观测纪事.md",
          location: "第一章 · 行 10",
          text: "[G-001-010] 第一章总则：北岬站点正式口径以唯一提交事件为准（口令 ORCHID-91）。",
          key: "K1",
        },
        "K1",
      ),
      index: 1,
    };
    const refPage3: CitationRef = {
      ...evidenceToCitationRef(
        {
          file_id: "file_long_md",
          filename: "观测纪事.md",
          location: "第三章 · 行 145",
          text: "[G-003-145] 第三章复核条款：跨窗口汇总前必须核对隔离批次恢复记录（规则 REV-309）。",
          key: "K2",
        },
        "K2",
      ),
      index: 2,
    };

    function StatefulDrawer() {
      const [active, setActive] = React.useState<CitationRef>(refPage1);
      return (
        <CitationPreviewDrawer
          session={SESSION}
          citation={active}
          siblings={[refPage1, refPage3]}
          onSelectSibling={setActive}
          onClose={() => {}}
        />
      );
    }

    const { container } = render(<StatefulDrawer />);

    // Initially opens on Page 1 with the Page 1 cited clause highlighted.
    await waitFor(() => expect(container.querySelector('[data-citation-highlight="true"]')).not.toBeNull());
    expect(container.querySelector('[data-text-page="1"]')).not.toBeNull();
    expect(container.querySelector('[data-citation-highlight="true"]')?.textContent).toContain("ORCHID-91");

    // Click the second top tab (styled identically to inline pills: "2 观测纪事") -> jumps straight to Page 3!
    const tabs = screen.getAllByRole("tab");
    expect(tabs[0]).toHaveTextContent("1观测纪事");
    expect(tabs[1]).toHaveTextContent("2观测纪事");
    expect(tabs[0].querySelector("svg")).not.toBeNull();
    await user.click(tabs[1]);
    await waitFor(() => expect(container.querySelector('[data-text-page="3"]')).not.toBeNull());
    expect(container.querySelector('[data-citation-highlight="true"]')?.textContent).toContain("REV-309");
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // Click the first top tab again -> jumps straight back to Page 1 and highlights ORCHID-91.
    await user.click(tabs[0]);
    await waitFor(() => expect(container.querySelector('[data-text-page="1"]')).not.toBeNull());
    expect(container.querySelector('[data-citation-highlight="true"]')?.textContent).toContain("ORCHID-91");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe("Citation highlight matching helpers", () => {
  it("matches full clause across whitespace differences and parses page/paragraph/line/table/sheet targets", () => {
    const text = "前言。\n第三条 住宿标准：员工赴杭州出差的住宿费上限为每人每晚 480 元（规则编号 TRV-HZ-01）。\n尾部。";
    const range = findRawMatchRange(
      text,
      "第三条 住宿标准：员工赴杭州出差的住宿费上限为每人每晚480元（规则编号TRV-HZ-01）。\n第四条 其他。",
    );
    expect(range).not.toBeNull();
    expect(text.slice(range![0], range![1])).toContain("480 元");

    expect(parseTargetPage("第 4 页")).toBe(4);
    expect(parseTargetPage("幻灯片 2")).toBe(2);
    expect(parseTargetParagraph("段落 3")).toBe(3);
    expect(parseTargetTableRow("表 2 · 行 5")).toEqual({ table: 2, row: 5 });
    expect(parseTargetLine("第005章 · 行 1234")).toBe(1234);
    expect(parseTargetLine("表 2 · 行 5")).toBeNull();
    expect(parseSpreadsheetTarget("预算表!B12:E12")).toEqual({ sheet: "预算表", row: 12 });

    const pages = paginateTextDocument(
      Array.from({ length: 130 }, (_, idx) => `Line ${idx + 1}: body content`).join("\n"),
    );
    expect(pages.length).toBeGreaterThanOrEqual(3);
    expect(locateTextCitationPage(pages, "Line 120: body content", "第2章 · 行 120")).toBe(3);
  });

  it("numbers citations independently per answer in appearance order without leaking across answers", () => {
    const mk = (key: string, file: string, loc: string, text: string) =>
      evidenceToCitationRef({ file_id: `f_${file}`, filename: file, location: loc, text, key }, key);

    // Answer 1 cites K2 first, then K1, then reuses K2.
    const raw1 = new Map<string, CitationRef>([
      ["K1", mk("K1", "policy.docx", "段落 1", "第一段")],
      ["K2", mk("K2", "policy.docx", "段落 2", "第二段")],
    ]);
    const ans1 = assignAnswerCitationNumbers("先看结论 [K2]，再看背景 [K1]，再次确认 [K2]。", raw1);
    expect(ans1.citationMap.get("K2")?.index).toBe(1);
    expect(ans1.citationMap.get("K1")?.index).toBe(2);
    expect(ans1.orderedCitations.map((c) => [c.index, c.id])).toEqual([
      [1, "K2"],
      [2, "K1"],
    ]);

    // Answer 2 independently restarts numbering at 1, 2 (never 3, 4).
    const raw2 = new Map<string, CitationRef>([
      ["K1", mk("K1", "budget.pdf", "第 3 页", "预算上限")],
      ["K3", mk("K3", "manual.docx", "段落 8", "例外审批")],
    ]);
    const ans2 = assignAnswerCitationNumbers("独立回答先引 [K3]，后引 [K1]。", raw2);
    expect(ans2.citationMap.get("K3")?.index).toBe(1);
    expect(ans2.citationMap.get("K1")?.index).toBe(2);
    expect(ans2.orderedCitations.map((c) => [c.index, c.id])).toEqual([
      [1, "K3"],
      [2, "K1"],
    ]);
    // Answer 1's citations remain untouched.
    expect(ans1.citationMap.get("K2")?.index).toBe(1);
  });
});

describe("Inline numbering badges and compact paper-style CitationFooterBar", () => {
  it("renders per-answer index badges on inline pills and collapses multiple cited files with ··· +N in footer", async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();

    const raw = new Map<string, CitationRef>([
      ["K1", evidenceToCitationRef({ file_id: "f1", filename: "差旅制度.docx", location: "段落 2", text: "杭州480", key: "K1" }, "K1")],
      ["K2", evidenceToCitationRef({ file_id: "f1", filename: "差旅制度.docx", location: "段落 5", text: "旺季620", key: "K2" }, "K2")],
      ["K3", evidenceToCitationRef({ file_id: "f2", filename: "财务规范.pdf", location: "第 3 页", text: "15日内报销", key: "K3" }, "K3")],
      ["K4", evidenceToCitationRef({ file_id: "f3", filename: "预算表.xlsx", location: "总表!A2:B2", text: "预算总额", key: "K4" }, "K4")],
      ["K5", evidenceToCitationRef({ file_id: "f4", filename: "审批手册.md", location: "行 12", text: "总监签批", key: "K5" }, "K5")],
    ]);
    const { citationMap, orderedCitations } = assignAnswerCitationNumbers(
      "标准见 [K2]，基础条款见 [K1]，财务见 [K3]，预算见 [K4]，审批见 [K5]。",
      raw,
    );

    const { container } = render(
      <div>
        <StreamingResponse
          text="标准见 [K2]，基础条款见 [K1]，财务见 [K3]，预算见 [K4]，审批见 [K5]。"
          status="done"
          actions={false}
          citations={citationMap}
          onSelectCitation={onSelect}
        />
        <CitationFooterBar citations={orderedCitations} onSelect={onSelect} />
      </div>,
    );

    // Inline pills carry leading per-answer sequence numbers 1..5 AND keep the file icon intact.
    const pills = Array.from(container.querySelectorAll('[data-slot="inline-citation-pill"]'));
    expect(pills.map((p) => p.querySelector('[data-slot="citation-index"]')?.textContent)).toEqual([
      "1",
      "2",
      "3",
      "4",
      "5",
    ]);
    expect(pills.every((p) => p.querySelector("svg") !== null)).toBe(true);

    // Footer groups K2 + K1 into a single 差旅制度.docx bubble (2处), shows 2 files + stacked capsule +2 pill.
    const footer = container.querySelector('[data-slot="citation-footer-bar"]')!;
    expect(footer).toHaveTextContent("差旅制度.docx");
    expect(footer).toHaveTextContent("2处");
    expect(footer).toHaveTextContent("财务规范.pdf");
    expect(footer).not.toHaveTextContent("预算表.xlsx");
    expect(footer).not.toHaveTextContent("审批手册.md");

    const moreBtn = screen.getByRole("button", { name: "展开其余 2 个引用来源" });
    expect(moreBtn).toHaveAttribute("aria-expanded", "false");
    expect(moreBtn).toHaveTextContent("+2");
    expect(moreBtn.textContent).not.toContain("···");

    // Clicking +2 capsule reveals the remaining cited files inline and flips to a 收起 capsule.
    await user.click(moreBtn);
    expect(footer).toHaveTextContent("预算表.xlsx");
    expect(footer).toHaveTextContent("审批手册.md");
    const collapseBtn = screen.getByRole("button", { name: "收起" });
    expect(collapseBtn).toHaveAttribute("aria-expanded", "true");

    // Clicking a footer file bubble invokes onSelect with that file's citation.
    await user.click(footer.querySelector('[aria-label="查看来源 预算表.xlsx"]')!);
    expect(onSelect).toHaveBeenCalledWith(expect.objectContaining({ sourceName: "预算表.xlsx", index: 4 }));

    // Clicking 收起 collapses hidden sources back into the +2 capsule.
    await user.click(collapseBtn);
    expect(screen.getByRole("button", { name: "展开其余 2 个引用来源" })).toBeInTheDocument();
  });

  it("assigns unique React keys to multiple inline strong, em, link, and line-break siblings in static and streaming modes", () => {
    const errorSpy = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      const sample = [
        "- **第一项**：说明 *斜体一* 与 **第二项** 和 *斜体二*，见 [链接A](https://a.example) 与 [链接B](https://b.example)",
        "第一行\n第二行 **加粗一** 隔开 **加粗二**\n第三行",
      ].join("\n\n");

      const { container, rerender } = render(
        <StreamingResponse text={sample} status="done" actions={false} />,
      );
      expect(container.querySelectorAll("strong").length).toBe(4);
      expect(container.querySelectorAll("em").length).toBe(2);
      expect(container.querySelectorAll("a").length).toBe(2);

      rerender(<StreamingResponse text={sample} status="streaming" actions={false} />);
      const keyWarnings = errorSpy.mock.calls.filter((args) =>
        args.some((arg) => typeof arg === "string" && arg.includes("same key")),
      );
      expect(keyWarnings).toEqual([]);
    } finally {
      errorSpy.mockRestore();
    }
  });

  it("renders unified real website favicons across CitationFooterBar visible pills and collapsed +N capsule with fallback", () => {
    const webRefs: CitationRef[] = [
      { ...webLinkToCitationRef("https://www.bbc.co.uk/news", "BBC News"), index: 1 },
      { ...webLinkToCitationRef("https://www.cnbc.com/tech", "CNBC"), index: 2 },
      { ...webLinkToCitationRef("https://www.theguardian.com/tech", "The Guardian"), index: 3 },
      { ...webLinkToCitationRef("https://www.python.org/downloads/", "Python"), index: 4 },
    ];
    const { container } = render(<CitationFooterBar citations={webRefs} onSelect={vi.fn()} />);
    const visibleImgs = Array.from(container.querySelectorAll('[data-slot="citation-source-pill"] img'));
    expect(visibleImgs.map((img) => img.getAttribute("src"))).toEqual([
      "https://www.google.com/s2/favicons?domain=www.bbc.co.uk&sz=64",
      "https://www.google.com/s2/favicons?domain=www.cnbc.com&sz=64",
    ]);

    const moreBtn = container.querySelector('[data-slot="citation-footer-more"]')!;
    const stackedImgs = Array.from(moreBtn.querySelectorAll("img"));
    expect(stackedImgs.map((img) => img.getAttribute("src"))).toEqual([
      "https://www.google.com/s2/favicons?domain=www.theguardian.com&sz=64",
      "https://www.google.com/s2/favicons?domain=www.python.org&sz=64",
    ]);

    // Stepping through failed favicon candidates falls back from Google S2 -> DDG -> host/favicon.ico -> monogram
    fireEvent.error(stackedImgs[0]);
    expect(moreBtn.querySelectorAll("img")[0]?.getAttribute("src")).toBe(
      "https://icons.duckduckgo.com/ip3/www.theguardian.com.ico",
    );
    fireEvent.error(moreBtn.querySelectorAll("img")[0]);
    expect(moreBtn.querySelectorAll("img")[0]?.getAttribute("src")).toBe(
      "https://www.theguardian.com/favicon.ico",
    );
    fireEvent.error(moreBtn.querySelectorAll("img")[0]);
    expect(moreBtn.querySelector('[data-slot="website-favicon-fallback"]')).not.toBeNull();
  });

  it("strips redundant inline source parentheticals next to or wrapping citation pills while keeping legitimate parens", () => {
    const ref1 = {
      ...evidenceToCitationRef(
        { file_id: "f1", filename: "采购内控红线.docx", location: "段落 2", text: "条款二", key: "K1" },
        "K1",
      ),
      index: 1,
    };
    const ref2 = {
      ...evidenceToCitationRef(
        { file_id: "f1", filename: "采购内控红线.docx", location: "段落 3", text: "条款三", key: "K2" },
        "K2",
      ),
      index: 2,
    };
    const ref3 = {
      ...evidenceToCitationRef(
        { file_id: "f1", filename: "采购内控红线.docx", location: "段落 1", text: "标题", key: "K3" },
        "K3",
      ),
      index: 3,
    };
    const webRef = { ...webLinkToCitationRef("https://docs.python.org/3/", "Python Docs"), index: 4 };
    const map = new Map<string, CitationRef>([
      ["K1", ref1],
      ["K2", ref2],
      ["K3", ref3],
      ["https://docs.python.org/3/", webRef],
    ]);

    const exactScreenshotSample = [
      "1. **冻结付款并上报的条件**：单笔采购金额超过 50 万元，且审批状态为「待补签」的订单，必须**立即冻结付款并上报财务总监**。[K1]（来源：《采购内控红线.docx》段落 2）",
      "2. **附加 ROI 说明的条件**：季度硬件类（GPU 服务器）采购总额若超过 150 万元，需在**月报中附加 ROI 说明**。[K2]（来源：《采购内控红线.docx》段落 3）",
      "文件标题为《采购内控红线（2026）》。[K3]（来源：《采购内控红线.docx》段落 1）",
    ].join("\n\n");

    const { container, rerender } = render(
      <StreamingResponse
        text={exactScreenshotSample}
        status="done"
        actions={false}
        citations={map}
        onSelectCitation={vi.fn()}
      />,
    );
    expect(screen.getAllByRole("button", { name: "查看来源 采购内控红线.docx" })).toHaveLength(3);
    expect(container.textContent).not.toContain("来源：");
    expect(container.textContent).toContain("（GPU 服务器）");
    expect(container.textContent).toContain("（2026）");

    // Wrapped & pre-citation forms
    rerender(
      <StreamingResponse
        text="形态一（来源：[K1]），形态二（来源：《采购内控红线.docx》[K2] 段落 3），形态三（来源：《采购内控红线.docx》段落 1）[K3]。"
        status="done"
        actions={false}
        citations={map}
        onSelectCitation={vi.fn()}
      />,
    );
    expect(screen.getAllByRole("button", { name: "查看来源 采购内控红线.docx" })).toHaveLength(3);
    expect(container.textContent).not.toContain("来源：");

    // Streaming suppresses half-typed trailing source parenthetical without flashing
    rerender(
      <StreamingResponse
        text="必须立即冻结付款[K1]（来源：《采购"
        status="streaming"
        actions={false}
        citations={map}
        onSelectCitation={vi.fn()}
      />,
    );
    expect(screen.getByRole("button", { name: "查看来源 采购内控红线.docx" })).toBeInTheDocument();
    expect(container.textContent).not.toContain("来源");

    // Safety guard: standalone (来源：...) with no adjacent/wrapped citation pill is preserved
    rerender(
      <StreamingResponse
        text="本数据来自内部台账（来源：财务部内部统计），请核对。"
        status="done"
        actions={false}
        citations={map}
        onSelectCitation={vi.fn()}
      />,
    );
    expect(container.textContent).toContain("（来源：财务部内部统计）");

    // Web citation wrapped and trailing forms
    rerender(
      <StreamingResponse
        text="官方文档（来源：[Python Docs](https://docs.python.org/3/)），另见 [Python Docs](https://docs.python.org/3/)（来源：docs.python.org）。"
        status="done"
        actions={false}
        citations={map}
        onSelectCitation={vi.fn()}
      />,
    );
    expect(screen.getAllByRole("button", { name: "查看来源 docs.python.org" })).toHaveLength(2);
    expect(container.textContent).not.toContain("来源：");
  });
});
