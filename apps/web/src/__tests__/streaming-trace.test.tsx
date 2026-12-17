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

  it("never reopens completed historical thinking rounds when round numbers reset after pause/resume", () => {
    let items: RunTraceItem[] = [];
    items = applyPresentationEventToTrace(items, envelope(1, "ThinkingDelta", { round: 1, text: "首段1" }));
    items = applyPresentationEventToTrace(items, envelope(2, "ThinkingDelta", { round: 1, text: "", done: true, duration_ms: 800 }));
    items = applyPresentationEventToTrace(items, envelope(3, "ThinkingDelta", { round: 3, text: "暂停前3" }));
    items = applyPresentationEventToTrace(items, envelope(4, "RunStateChanged", { status: "PAUSED" }));
    items = applyPresentationEventToTrace(items, envelope(5, "ThinkingDelta", { round: 1, text: "恢复后1" }));
    items = applyPresentationEventToTrace(items, envelope(6, "ActivitySummaryUpdated", { step_id: "s1", summary: "已读取", phase: "reading", active: true }));
    items = applyPresentationEventToTrace(items, envelope(7, "ThinkingDelta", { round: 3, text: "恢复后3" }));

    expect(items.map((item) => (item.kind === "thinking" ? { round: item.round, text: item.text, active: item.active } : item.kind))).toEqual([
      { round: 1, text: "首段1", active: false },
      { round: 3, text: "暂停前3", active: false },
      { round: 1, text: "恢复后1", active: false },
      "step",
      { round: 3, text: "恢复后3", active: true },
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

describe("RunTrace green check, per-item durations, expandable diffs & commands", () => {
  it("renders green done checkmark, per-item durations, expandable line-numbered diff and commands", async () => {
    const user = userEvent.setup();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const liveItems: RunTraceItem[] = [
      { kind: "thinking", round: 1, sequence: 1, text: "先写文件再校验", active: false, duration_ms: 1400 },
      {
        kind: "step",
        step_id: "ed_1",
        sequence: 2,
        summary: "calc_verify.py",
        phase: "writing",
        active: false,
        duration_ms: 350,
        file_diffs: [
          {
            filename: "calc_verify.py",
            added: 2,
            removed: 1,
            lines: [
              { type: "context", old_line: 10, new_line: 10, text: "def add(a, b):" },
              { type: "del", old_line: 11, new_line: null, text: "    return a" },
              { type: "add", old_line: null, new_line: 11, text: "    return a + b" },
            ],
          },
        ],
      },
      {
        kind: "step",
        step_id: "cmd_1",
        sequence: 3,
        summary: "Ran 2 commands",
        phase: "executing",
        active: false,
        duration_ms: 620,
        commands: [
          { id: "c1", label: "执行 Python 代码", status: "done", duration_ms: 400 },
          { id: "c2", label: "查看工作区目录内容", status: "done", duration_ms: 220 },
        ],
      },
    ];
    const { container } = render(
      <QueryClientProvider client={qc}>
        <RunTrace session={SESSION} runId="run_polish" liveItems={liveItems} active={false} durationMs={15000} />
      </QueryClientProvider>,
    );

    // Completed checkmark icon uses emerald green.
    const doneSvg = container.querySelector('[data-slot="ai-status-icon"] svg');
    expect(doneSvg?.getAttribute("class")).toContain("text-emerald-600");

    // Expand outer trace
    await user.click(screen.getByRole("button", { name: /执行过程 用时 15s/ }));

    // Per-item durations visible on thinking + steps
    expect(screen.getAllByTestId("trace-item-duration").map((el) => el.textContent)).toEqual(["1.4s", "0.3s", "0.6s"]);

    // Click file diff row to expand line-numbered unified diff
    expect(screen.queryByTestId("file-diff-expanded")).not.toBeInTheDocument();
    await user.click(screen.getByTestId("file-diff-summary"));
    const diffBox = await screen.findByTestId("file-diff-expanded");
    expect(diffBox).toHaveTextContent("10");
    expect(diffBox).toHaveTextContent("11");
    expect(diffBox).toHaveTextContent("return a + b");

    // Click localized multi-command summary (including legacy English "Ran 2 commands") to expand command list
    expect(screen.queryByTestId("run-trace-commands-expanded")).not.toBeInTheDocument();
    await user.click(screen.getByText("已执行 2 条命令"));
    const cmdBox = await screen.findByTestId("run-trace-commands-expanded");
    expect(cmdBox).toHaveTextContent("执行 Python 代码");
    expect(cmdBox).toHaveTextContent("查看工作区目录内容");
  });

  it("renders a single command cleanly in Chinese without a redundant collapsible wrapper", async () => {
    const user = userEvent.setup();
    const liveItems: RunTraceItem[] = [
      {
        kind: "step",
        step_id: "cmd_single",
        sequence: 1,
        summary: "Ran 1 command",
        phase: "executing",
        active: false,
        duration_ms: 4800,
        commands: [{ id: "c1", label: "运行工作区命令", status: "done", duration_ms: 4800 }],
      },
    ];
    render(<RunTrace session={SESSION} runId="run_single_cmd" liveItems={liveItems} active={false} durationMs={4800} />, {
      wrapper: makeWrapper(),
    });

    await user.click(screen.getByRole("button", { name: /执行过程 用时 4.8s/ }));
    expect(screen.getByText("已运行工作区命令")).toBeInTheDocument();
    expect(screen.queryByText(/Ran 1 command/i)).not.toBeInTheDocument();
    expect(screen.queryByTestId("run-trace-commands-expanded")).not.toBeInTheDocument();
  });
});
