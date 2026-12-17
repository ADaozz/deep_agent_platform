import { fireEvent, render, screen } from "@testing-library/react";
import React from "react";
import { describe, expect, it, vi } from "vitest";

import { InlineFailureStatus, sanitizeFailureDetail } from "@/components/chat/InlineFailureStatus";
import { MessageActionBar } from "@/components/chat/MessageActionBar";
import { SidebarConversationItem } from "@/components/chat/SidebarConversationItem";
import type { ConversationItem, MessageItem } from "@/lib/api";

describe("Chat inline failure status and minimal retry UI", () => {
  it("renders minimal destructive label + neutral ghost retry button without red bubble/card", () => {
    const onRetry = vi.fn();
    const { container } = render(
      <InlineFailureStatus
        testId="agent-failure-inline"
        label="未能生成回复"
        actionLabel="重新生成"
        detail="凭证服务暂不可用，请检查服务状态后重试。"
        onRetry={onRetry}
      />,
    );

    const status = screen.getByTestId("agent-failure-inline");
    expect(status.className).not.toMatch(/rose-|red-|bg-|border-/);

    const retryBtn = screen.getByTestId("agent-failure-inline-retry");
    expect(retryBtn).toHaveTextContent("重新生成");
    expect(retryBtn.className).toContain("hover:bg-muted");
    expect(retryBtn.className).not.toMatch(/bg-rose-|bg-red-|border-/);

    // Detail hidden by default until clicked/hovered
    expect(screen.queryByTestId("agent-failure-inline-detail")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "未能生成回复" }));
    expect(screen.getByTestId("agent-failure-inline-detail")).toHaveTextContent(
      "凭证服务暂不可用，请检查服务状态后重试。",
    );

    fireEvent.click(retryBtn);
    expect(onRetry).toHaveBeenCalledTimes(1);

    // Lucide SVGs present cleanly
    expect(container.querySelectorAll("svg").length).toBe(2);
  });

  it("switches to in-place spinner and blocks duplicate submission when retrying", () => {
    const onRetry = vi.fn();
    render(
      <InlineFailureStatus
        testId="user-send-failure-inline"
        label="发送失败"
        actionLabel="重试"
        retrying
        onRetry={onRetry}
      />,
    );

    const retryBtn = screen.getByTestId("user-send-failure-inline-retry");
    expect(retryBtn).toBeDisabled();
    expect(retryBtn).toHaveAttribute("aria-busy", "true");
    expect(retryBtn).toHaveTextContent("重试中");
    expect(retryBtn.querySelector("svg")?.getAttribute("class")).toContain("animate-spin");

    fireEvent.click(retryBtn);
    expect(onRetry).not.toHaveBeenCalled();
  });

  it("sanitizes raw technical tracebacks and internal URLs from failure detail", () => {
    const clean = sanitizeFailureDetail(
      'Traceback (most recent call last): File "/app/worker.py" http://127.0.0.1:28200/v1/secret',
    );
    expect(clean).toBe("服务执行时遇到异常，可重试或稍后再试。");
  });

  it("attaches user send failure inline at the same hierarchy as copy & timestamp in MessageActionBar", () => {
    const userMsg: MessageItem = {
      node_id: "msg_u1",
      branch_id: "br_1",
      role: "user",
      content: "帮我查一下最近几天的ai新闻",
      run_id: null,
      attachments: [],
      created_at: "2026-12-17T01:14:00Z",
    };

    render(
      <MessageActionBar
        msg={userMsg}
        timestamp={{ label: "09:14", full: "2026-12-17 09:14:00" }}
        inlineStatus={
          <InlineFailureStatus
            testId="user-send-failure-inline"
            label="发送失败"
            actionLabel="重试"
            onRetry={vi.fn()}
          />
        }
      />,
    );

    const bar = screen.getByTestId("user-message-actions");
    const inline = screen.getByTestId("user-send-failure-inline");
    expect(bar).toContainElement(inline);
    expect(bar).toHaveTextContent("09:14");
    expect(screen.getByRole("button", { name: "复制消息" })).toBeInTheDocument();
  });

  it("renders a minimal semantic destructive icon in SidebarConversationItem without red dots or pink background", () => {
    const conv: ConversationItem = {
      conversation_id: "conv_fail",
      workspace_id: "ws_1",
      title: "AI 新闻查询",
      default_branch_id: "br_1",
      model_id: "default",
      permission_mode: "allow",
    };

    render(
      <SidebarConversationItem
        conversation={conv}
        isActive={false}
        isPinned={false}
        hasFailed
        projects={[]}
        onSelect={vi.fn()}
        onTogglePin={vi.fn()}
        onRename={vi.fn()}
        onMoveToProject={vi.fn()}
        onArchive={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    const icon = screen.getByLabelText("消息发送失败");
    const iconCls = icon.getAttribute("class") ?? "";
    expect(iconCls).toContain("text-destructive/75");
    expect(iconCls).not.toMatch(/rose-|bg-/);
  });
});
