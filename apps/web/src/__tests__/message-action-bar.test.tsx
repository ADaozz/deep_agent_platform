import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React from "react";
import { describe, expect, it, vi } from "vitest";

import { MessageActionBar, MessageInfoModal } from "@/components/chat/MessageActionBar";
import type { MessageItem } from "@/lib/api";

const baseUserMsg: MessageItem = {
  node_id: "node_user_001",
  branch_id: "br_001",
  role: "user",
  content: "请用三点简要说明你能为团队做什么。",
  run_id: null,
  attachments: [],
  created_at: "2026-12-10T09:03:00Z",
};

const baseAssistantMsg: MessageItem = {
  node_id: "node_asst_001",
  branch_id: "br_001",
  role: "assistant",
  content: "我可以从以下三个方面协助团队...",
  run_id: "run_001",
  attachments: [],
  created_at: "2026-12-10T09:03:05Z",
  duration_ms: 4200,
  usage: {
    input_tokens: 800,
    output_tokens: 400,
    reasoning_tokens: 150,
    total_tokens: 1200,
  },
};

describe("MessageActionBar", () => {
  it("renders only copy and 11px timestamp for user messages without fork or more actions", () => {
    render(
      <MessageActionBar
        msg={baseUserMsg}
        timestamp={{ label: "12-10 17:03", full: "2026-12-10 17:03:00" }}
        onFork={vi.fn()}
        onInspectExecution={vi.fn()}
        onShowInfo={vi.fn()}
      />,
    );

    expect(screen.getByRole("button", { name: "复制消息" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "从此创建分支" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "更多操作" })).not.toBeInTheDocument();
    expect(screen.getByText("12-10 17:03")).toHaveClass("text-[11px]");
  });

  it("renders copy, persistent fork, and more menu for assistant messages without inline tokens or copy-link", async () => {
    const user = userEvent.setup();
    const onFork = vi.fn();
    const onInspectExecution = vi.fn();
    const onShowInfo = vi.fn();

    render(
      <MessageActionBar
        msg={baseAssistantMsg}
        timestamp={{ label: "12-10 17:03", full: "2026-12-10 17:03:05" }}
        onFork={onFork}
        onInspectExecution={onInspectExecution}
        onShowInfo={onShowInfo}
      />,
    );

    expect(screen.queryByTestId("message-token-usage")).not.toBeInTheDocument();

    const forkBtn = screen.getByRole("button", { name: "从此创建分支" });
    expect(forkBtn).toHaveClass("size-7", "rounded-[6px]", "opacity-60");
    await user.click(forkBtn);
    expect(onFork).toHaveBeenCalledWith("node_asst_001");

    await user.click(screen.getByRole("button", { name: "更多操作" }));
    expect(screen.getByRole("menuitem", { name: "导出为 Markdown" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "查看执行详情" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "消息信息" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "复制消息链接" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("menuitem", { name: "查看执行详情" }));
    expect(onInspectExecution).toHaveBeenCalledWith(baseAssistantMsg);

    await user.click(screen.getByRole("button", { name: "更多操作" }));
    await user.click(screen.getByRole("menuitem", { name: "消息信息" }));
    expect(onShowInfo).toHaveBeenCalledWith(baseAssistantMsg);
  });

  it("displays token breakdown and metadata in MessageInfoModal", () => {
    render(
      <MessageInfoModal
        msg={baseAssistantMsg}
        fullTimestamp="2026-12-10 17:03:05"
        resolve={vi.fn()}
        dismiss={vi.fn()}
      />,
    );

    expect(screen.getByText("消息信息")).toBeInTheDocument();
    expect(screen.getByText("4.2s")).toBeInTheDocument();
    expect(screen.getByText("总计 1,200")).toBeInTheDocument();
    expect(screen.getByText("node_asst_001")).toBeInTheDocument();
    expect(screen.getByText("run_001")).toBeInTheDocument();
  });
});
