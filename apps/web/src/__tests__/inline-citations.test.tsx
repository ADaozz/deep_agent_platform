import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CitationPreviewDrawer } from "@/components/citation/CitationPreviewDrawer";
import { type CitationRef, evidenceToCitationRef } from "@/components/citation/types";
import {
  findRawMatchRange,
  parseSpreadsheetTarget,
  parseTargetPage,
  parseTargetParagraph,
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
});

describe("Citation highlight matching helpers", () => {
  it("matches full clause across whitespace differences and parses page/paragraph/sheet targets", () => {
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
    expect(parseSpreadsheetTarget("预算表!B12:E12")).toEqual({ sheet: "预算表", row: 12 });
  });
});
