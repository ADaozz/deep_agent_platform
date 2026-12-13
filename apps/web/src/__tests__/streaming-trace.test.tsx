import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { describe, expect, it, vi } from "vitest";

import { CopyMessageButton } from "@/components/chat/CopyMessageButton";
import { RunTrace } from "@/components/chat/RunTrace";
import { StreamingResponse, wordEnds } from "@/components/ui/streaming-response";
import {
  type AuthSession,
  type PresentationEventEnvelope,
  type RunTraceItem,
  applyPresentationEventToTrace,
} from "@/lib/api";

const SESSION: AuthSession = {
  token: "tok",
  principalId: "usr_1",
  email: "dev@deep-agent.local",
  displayName: "Dev",
  tenantId: "ten_1",
  workspaceId: "ws_1",
};

function makeWrapper() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return function Wrapper({ children }: { children: React.ReactNode }) {
    return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  };
}

function envelope(
  sequence: number,
  event_type: PresentationEventEnvelope["event_type"],
  payload: Record<string, unknown>,
): PresentationEventEnvelope {
  return {
    event_id: `evt_${sequence}`,
    sequence,
    schema_version: "1.0",
    tenant_id: SESSION.tenantId,
    conversation_id: "conv_1",
    branch_id: "br_1",
    run_id: "run_1",
    event_type,
    payload,
    timestamp: new Date().toISOString(),
  };
}

describe("CJK-aware streaming wordEnds", () => {
  it("reveals Chinese text without spaces incrementally while streaming", () => {
    const src = "全局解释器锁是CPython中的互斥锁";
    const ends = wordEnds(src, false);
    expect(ends.length).toBeGreaterThan(5);
    expect(ends.at(-1)).toBe(src.length);
  });

  it("holds trailing incomplete Latin words until delimited while streaming", () => {
    const src = "Python inter";
    const streamingEnds = wordEnds(src, false);
    expect(streamingEnds).toEqual([6]);
    const finalEnds = wordEnds(src, true);
    expect(finalEnds).toEqual([6, 12]);
  });
});

describe("applyPresentationEventToTrace", () => {
  it("preserves chronological order across thinking rounds and tool steps", () => {
    let items: RunTraceItem[] = [];
    items = applyPresentationEventToTrace(items, envelope(1, "ThinkingDelta", { round: 1, text: "先分析" }));
    items = applyPresentationEventToTrace(items, envelope(2, "ThinkingDelta", { round: 1, text: "问题" }));
    items = applyPresentationEventToTrace(items, envelope(3, "ThinkingDelta", { round: 1, text: "", done: true }));
    items = applyPresentationEventToTrace(
      items,
      envelope(4, "ActivitySummaryUpdated", { summary: "正在检索相关资料", phase: "searching", active: true }),
    );
    items = applyPresentationEventToTrace(
      items,
      envelope(5, "ActivitySummaryUpdated", { summary: "已找到 3 条相关依据", phase: "searching", active: false }),
    );
    items = applyPresentationEventToTrace(items, envelope(6, "ThinkingDelta", { round: 2, text: "整理结论" }));

    expect(items).toEqual([
      { kind: "thinking", round: 1, sequence: 1, text: "先分析问题", active: false },
      { kind: "step", sequence: 4, summary: "已找到 3 条相关依据", phase: "searching", active: false },
      { kind: "thinking", round: 2, sequence: 6, text: "整理结论", active: true },
    ]);
  });
});

describe("RunTrace nested thinking & empty suppression", () => {
  it("renders nothing when a run has neither steps nor thinking", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ run_id: "run_empty", status: "COMPLETED", items: [] }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      ),
    );
    const { container } = render(<RunTrace session={SESSION} runId="run_empty" />, { wrapper: makeWrapper() });
    expect(container.firstChild).toBeNull();
    expect(screen.queryByText(/执行过程/)).not.toBeInTheDocument();
    vi.unstubAllGlobals();
  });

  it("shows indented animated '正在思考' inside expanded 执行过程 and reveals text on nested click", async () => {
    const user = userEvent.setup();
    const liveItems: RunTraceItem[] = [
      { kind: "thinking", round: 1, sequence: 2, text: "步骤1：核对杭州住宿标准", active: true },
    ];
    render(<RunTrace session={SESSION} runId="run_think" liveItems={liveItems} active />, {
      wrapper: makeWrapper(),
    });

    const outerTrigger = screen.getByRole("button", { name: /执行过程/ });
    // Collapsed state shows latest summary live underneath, while detailed thinking body stays hidden.
    expect(screen.getByTestId("run-trace-latest-summary")).toHaveTextContent("正在思考");
    expect(screen.queryByText("步骤1：核对杭州住宿标准")).not.toBeInTheDocument();

    await user.click(outerTrigger);
    const thinkingLabel = screen.getByText("正在思考");
    expect(thinkingLabel).toBeInTheDocument();
    expect(thinkingLabel.closest('[data-slot="trace-line"]')).toHaveAttribute("data-status", "running");
    // No trailing chevron arrow on nested thinking trigger — click the text directly to expand.
    const thinkingTrigger = screen.getByRole("button", { name: /正在思考/ });
    expect(thinkingTrigger.querySelectorAll('[data-slot="trace-icon"]')).toHaveLength(1);
    expect(screen.queryByText("步骤1：核对杭州住宿标准")).not.toBeInTheDocument();

    await user.click(thinkingTrigger);
    expect(screen.getByText("步骤1：核对杭州住宿标准")).toBeInTheDocument();
  });

  it("renders completed thinking and tool steps in chronological order", async () => {
    const user = userEvent.setup();
    const liveItems: RunTraceItem[] = [
      { kind: "thinking", round: 1, sequence: 1, text: "需要检索规范", active: false },
      { kind: "step", sequence: 2, summary: "正在检索相关资料", phase: "searching", active: false },
      { kind: "step", sequence: 3, summary: "已找到 5 条相关依据", phase: "searching", active: false },
    ];
    render(<RunTrace session={SESSION} runId="run_done" liveItems={liveItems} active={false} />, {
      wrapper: makeWrapper(),
    });

    const outer = screen.getByRole("button", { name: /执行过程/ });
    expect(screen.queryByTestId("run-trace-latest-summary")).not.toBeInTheDocument();
    await user.click(outer);
    expect(screen.getByText("思考过程")).toBeInTheDocument();
    expect(screen.getByText("正在检索相关资料")).toBeInTheDocument();
    expect(screen.getByText("已找到 5 条相关依据")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /思考过程/ }));
    expect(screen.getByText("需要检索规范")).toBeInTheDocument();
  });
});

describe("StreamingResponse Markdown table support", () => {
  it("renders tables cleanly without raw pipe markup", () => {
    const md = "| 城市 | 上限 |\n| --- | --- |\n| 杭州 | 600 元 |";
    render(<StreamingResponse text={md} status="done" actions={false} />);
    expect(screen.getByRole("table")).toBeInTheDocument();
    expect(screen.getByText("杭州")).toBeInTheDocument();
    expect(screen.getByRole("table")).toHaveTextContent("600 元");
  });
});

describe("CopyMessageButton", () => {
  it("copies message content and shows checked feedback", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    render(<CopyMessageButton text="测试复制内容" />);
    await user.click(screen.getByRole("button", { name: "复制消息" }));
    expect(writeText).toHaveBeenCalledWith("测试复制内容");
    expect(await screen.findByRole("button", { name: "已复制" })).toBeInTheDocument();
  });
});
