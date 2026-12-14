import { fireEvent, render, screen } from "@testing-library/react";
import React from "react";
import { describe, expect, it, vi } from "vitest";

import { ApprovalInteraction } from "@/components/interaction/ApprovalInteraction";
import { ModalHostProvider } from "@/components/modal/ModalHost";
import { AttentionPopover } from "@/features/attention/AttentionPopover";
import type { AttentionItem } from "@/lib/api";

describe("Sprint F1 AttentionPopover & server-trusted ApprovalInteraction", () => {
  it("hides AttentionPopover completely when there are zero L3 items and jumps/dismisses when items exist", () => {
    const onSelect = vi.fn();
    const onDismiss = vi.fn();
    const { rerender } = render(
      <AttentionPopover items={[]} onSelect={onSelect} onDismiss={onDismiss} />,
    );
    expect(screen.queryByTestId("attention-section")).not.toBeInTheDocument();

    const items: AttentionItem[] = [
      {
        item_id: "run:r1",
        kind: "approval",
        summary: "等待批准：调用外部连接器 ticketops",
        conversation_id: "c1",
        conversation_title: "工单排查",
        branch_id: "b1",
        branch_name: "主干",
        run_id: "r1",
        dismissible: false,
        updated_at: "2026-12-13T10:00:00Z",
      },
      {
        item_id: "run:r2",
        kind: "run_failed",
        summary: "任务未完成，需要核对后重试",
        conversation_id: "c2",
        conversation_title: "季度对账",
        branch_id: "b2",
        branch_name: "方案B",
        run_id: "r2",
        dismissible: true,
        updated_at: "2026-12-13T09:50:00Z",
      },
      {
        item_id: "run:r3",
        kind: "human_input",
        summary: "需要补充信息：确认目标环境",
        conversation_id: "c3",
        conversation_title: "发布流程",
        branch_id: "b3",
        branch_name: "方案B",
        run_id: "r3",
        dismissible: true,
        updated_at: "2026-12-13T09:55:00Z",
      },
    ];
    rerender(<AttentionPopover items={items} onSelect={onSelect} onDismiss={onDismiss} />);
    // run_failed is excluded from "待处理"; only blocking items (approval + human_input = 2) appear
    fireEvent.click(screen.getByRole("button", { name: /待处理 · 2/ }));
    expect(screen.getByText("等待批准：调用外部连接器 ticketops")).toBeInTheDocument();
    expect(screen.getByText("发布流程 · 方案B")).toBeInTheDocument();
    expect(screen.queryByText("任务未完成，需要核对后重试")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "忽略提示" }));
    expect(onDismiss).toHaveBeenCalledWith("run:r3");

    fireEvent.click(screen.getByText("等待批准：调用外部连接器 ticketops"));
    expect(onSelect).toHaveBeenCalledWith(items[0]);
  });

  it("obeys server-trusted risk_level: standard approves in 1 click, high requires AlertDialog confirmation", () => {
    const onSubmit = vi.fn();
    render(
      <ModalHostProvider>
        <ApprovalInteraction
          calls={[
            { tool_call_id: "c_std", name: "execute", description: "运行 Python 测试", risk_level: "standard" },
            { tool_call_id: "c_hi", name: "mcp__ticketops__create_ticket", description: "调用外部连接器 ticketops", risk_level: "high" },
          ]}
          onSubmit={onSubmit}
        />
      </ModalHostProvider>,
    );

    const allowButtons = screen.getAllByRole("button", { name: "允许" });
    // First item is server risk_level="standard" -> approves immediately without AlertDialog
    fireEvent.click(allowButtons[0]);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();

    // Second item is server risk_level="high" -> MUST open AlertDialog confirmation!
    fireEvent.click(allowButtons[1]);
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
  });
});
