import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import React from "react";
import { describe, expect, it, vi } from "vitest";

import { RunTrace } from "@/components/chat/RunTrace";
import {
  type AuthSession,
  type PresentationEventEnvelope,
  type RunTraceItem,
  applyPresentationEventToTrace,
} from "@/lib/api";

const MOCK_SESSION: AuthSession = {
  token: "tok",
  principalId: "u1",
  email: "u@example.com",
  displayName: "User",
  tenantId: "t1",
  workspaceId: "w1",
};

function wrap(node: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={qc}>{node}</QueryClientProvider>;
}

describe("Unified RunTrace search component, collapsed live summary, and source preview", () => {
  it("updates search steps in place by search_id and deduplicates source_refs", () => {
    const base: Omit<PresentationEventEnvelope, "sequence" | "payload"> = {
      event_id: "e1",
      schema_version: "1",
      tenant_id: "t1",
      conversation_id: "c1",
      branch_id: "b1",
      run_id: "r1",
      event_type: "ActivitySummaryUpdated",
      timestamp: "2026-12-13T12:00:00Z",
    };

    let items: RunTraceItem[] = [];
    items = applyPresentationEventToTrace(items, {
      ...base,
      sequence: 1,
      payload: {
        summary: "正在检索相关资料",
        phase: "searching",
        active: true,
        search_id: "srch_file_1",
        search_kind: "file",
        status: "searching",
        source_refs: [],
        source_count: 0,
      },
    });
    expect(items).toHaveLength(1);
    expect(items[0].kind).toBe("search");

    items = applyPresentationEventToTrace(items, {
      ...base,
      sequence: 2,
      payload: {
        summary: "已找到 2 条相关依据",
        phase: "searching",
        active: false,
        search_id: "srch_file_1",
        search_kind: "file",
        status: "done",
        source_refs: [
          { id: "file:f1:p2", kind: "file", title: "差旅报销规定.docx", file_id: "f1", location: "段落 2", snippet: "杭州上限 480 元" },
          { id: "file:f1:p2", kind: "file", title: "差旅报销规定.docx", file_id: "f1", location: "段落 2", snippet: "杭州上限 480 元" },
          { id: "file:f2:p1", kind: "file", title: "补充通知.pdf", file_id: "f2", location: "第 1 页", snippet: "例外条款" },
        ],
        source_count: 2,
      },
    });
    expect(items).toHaveLength(1);
    const searchItem = items[0];
    expect(searchItem.kind).toBe("search");
    if (searchItem.kind === "search") {
      expect(searchItem.status).toBe("done");
      expect(searchItem.source_refs).toHaveLength(2);
      expect(searchItem.source_count).toBe(2);
    }
  });

  it("renders chevron-free collapsed RunTrace with live latest summary, unified file/web WebSearch, and source preview callback", () => {
    const onSelectSource = vi.fn();
    const liveItems: RunTraceItem[] = [
      {
        kind: "step",
        step_id: "tc_edit_1",
        tool_name: "edit_file",
        sequence: 1,
        summary: "WorkspaceApp.tsx",
        phase: "writing",
        active: false,
        file_diffs: [{ filename: "WorkspaceApp.tsx", added: 12, removed: 3 }],
      },
      {
        kind: "search",
        sequence: 2,
        search_id: "srch_file_1",
        search_kind: "file",
        status: "done",
        summary: "已找到 1 条相关依据",
        phase: "searching",
        source_refs: [
          {
            id: "file:f1:p2",
            kind: "file",
            title: "差旅报销规定.docx",
            file_id: "f1",
            location: "段落 2",
            snippet: "杭州上限 480 元",
          },
        ],
        source_count: 1,
        active: false,
      },
      {
        kind: "search",
        sequence: 3,
        search_id: "srch_web_1",
        search_kind: "web",
        status: "done",
        summary: "已搜索 1 个网页来源",
        phase: "searching",
        source_refs: [
          {
            id: "web:https://www.rareui.com/components/websearch",
            kind: "web",
            title: "Rare UI WebSearch",
            url: "https://www.rareui.com/components/websearch",
            snippet: "Search UI component",
          },
        ],
        source_count: 1,
        active: false,
      },
    ];

    const { rerender } = render(
      wrap(<RunTrace session={MOCK_SESSION} runId="r1" liveItems={liveItems} active onSelectSource={onSelectSource} />),
    );

    // Running state: Rare UI AiStatus shows "执行中···" and live collapsed preview directly renders the compact WebSearch capsule.
    const toggle = screen.getByRole("button", { name: /展开执行过程/ });
    expect(toggle).toHaveTextContent("执行中···");
    const liveSummary = screen.getByTestId("run-trace-latest-summary");
    expect(liveSummary).toHaveTextContent("已搜索 1 个网页来源");
    const liveCapsule = liveSummary.querySelector('[data-slot="web-search"][data-search-kind="web"][data-compact="true"]');
    expect(liveCapsule).not.toBeNull();
    expect(liveCapsule?.querySelector("img")?.getAttribute("src")).toContain("google.com/s2/favicons?domain=www.rareui.com");

    // Completed state: transitions to AiStatus done ("用时 4.2s") and retracts collapsed latest summary.
    rerender(
      wrap(
        <RunTrace
          session={MOCK_SESSION}
          runId="r1"
          liveItems={liveItems}
          active={false}
          durationMs={4200}
          onSelectSource={onSelectSource}
        />,
      ),
    );
    const doneToggle = screen.getByRole("button", { name: /用时 4\.2s/ });
    expect(doneToggle.querySelector('[data-state="done"]')).toBeTruthy();
    expect(screen.queryByTestId("run-trace-latest-summary")).not.toBeInTheDocument();

    // Expand RunTrace -> edit step shows filename + green +12 / red -3 diff counts; file & web searches render compact WebSearch pills.
    fireEvent.click(doneToggle);
    const diffBadge = screen.getByTestId("file-diff-summary");
    expect(diffBadge).toHaveTextContent("WorkspaceApp.tsx");
    expect(diffBadge).toHaveTextContent("+12");
    expect(diffBadge).toHaveTextContent("-3");
    const fileSearch = screen.getByTestId("run-trace-search-file");
    const webSearch = screen.getByTestId("run-trace-search-web");
    expect(fileSearch.querySelector('[data-search-kind="file"][data-compact="true"]')).toBeTruthy();
    expect(webSearch.querySelector('[data-search-kind="web"][data-compact="true"]')).toBeTruthy();
    expect(screen.queryByText("差旅报销规定.docx")).not.toBeInTheDocument();

    // Click file search capsule -> expands source cards; clicking source card triggers CitationPreviewDrawer callback.
    fireEvent.click(fileSearch.querySelector('[data-slot="web-search-trigger"]')!);
    const fileCard = screen.getByText("差旅报销规定.docx").closest("button")!;
    fireEvent.click(fileCard);
    expect(onSelectSource).toHaveBeenCalledWith(
      expect.objectContaining({ kind: "file", fileId: "f1", sourceName: "差旅报销规定.docx", location: "段落 2" }),
      expect.any(Array),
    );

    // Click web search capsule -> expands source cards; web card renders as external link and never invokes drawer callback.
    onSelectSource.mockClear();
    fireEvent.click(webSearch.querySelector('[data-slot="web-search-trigger"]')!);
    const webLink = screen.getByText("Rare UI WebSearch").closest("a");
    expect(webLink).not.toBeNull();
    expect(webLink).toHaveAttribute("href", "https://www.rareui.com/components/websearch");
    expect(webLink).toHaveAttribute("target", "_blank");
    expect(webLink).toHaveAttribute("rel", "noopener noreferrer");
    expect(webLink?.querySelector("img")?.getAttribute("src")).toContain("google.com/s2/favicons?domain=www.rareui.com");
    expect(webSearch.querySelector('[data-slot="web-search-stack"] img')?.getAttribute("src")).toContain(
      "google.com/s2/favicons?domain=www.rareui.com",
    );
    expect(onSelectSource).not.toHaveBeenCalled();
  });

  it("keeps live WebSearch capsule visible in collapsed preview during immediate post-search thinking", () => {
    const liveItems: RunTraceItem[] = [
      {
        kind: "search",
        sequence: 1,
        search_id: "srch_live_post",
        search_kind: "web",
        status: "done",
        summary: "已搜索 2 个网页来源",
        phase: "searching",
        source_refs: [
          { id: "w1", kind: "web", title: "Python.org", url: "https://www.python.org/downloads/" },
          { id: "w2", kind: "web", title: "Python Docs", url: "https://docs.python.org/3/" },
        ],
        source_count: 2,
        active: false,
      },
      {
        kind: "thinking",
        round: 2,
        sequence: 2,
        text: "汇总最新版本结果",
        active: true,
      },
    ];

    render(wrap(<RunTrace session={MOCK_SESSION} runId="r_post_search" liveItems={liveItems} active />));
    const liveSummary = screen.getByTestId("run-trace-latest-summary");
    expect(liveSummary.querySelector('[data-slot="web-search"][data-search-kind="web"]')).not.toBeNull();
    expect(liveSummary).toHaveTextContent("已搜索 2 个网页来源");
    expect(liveSummary).toHaveTextContent("正在思考");
  });
});
