import { fireEvent, render, screen } from "@testing-library/react";
import React from "react";
import { describe, expect, it, vi } from "vitest";

import { AttentionPopover } from "@/features/attention/AttentionPopover";
import type { AttentionItem } from "@/lib/api";

describe("Sprint F1 AttentionPopover for workflow human_review and agent human_input", () => {
  it("hides AttentionPopover completely when there are zero L3 items and jumps/dismisses when items exist", () => {
    const onSelect = vi.fn();
    const onDismiss = vi.fn();
    const { rerender } = render(
      <AttentionPopover items={[]} onSelect={onSelect} onDismiss={onDismiss} />,
    );
    expect(screen.queryByTestId("attention-section")).not.toBeInTheDocument();

    const items: AttentionItem[] = [
      {
        item_id: "wfr:wfr_1",
        kind: "approval",
        summary: "流程等待确认：季度财务汇总",
        workflow_id: "wf_1",
        workflow_run_id: "wfr_1",
        conversation_title: "季度财务汇总",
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
    // run_failed is excluded from "待处理"; only blocking items (workflow human_review + agent human_input = 2) appear
    fireEvent.click(screen.getByRole("button", { name: /待处理 · 2/ }));
    expect(screen.getByText("流程等待确认：季度财务汇总")).toBeInTheDocument();
    expect(screen.getByText("发布流程 · 方案B")).toBeInTheDocument();
    expect(screen.queryByText("任务未完成，需要核对后重试")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "忽略提示" }));
    expect(onDismiss).toHaveBeenCalledWith("run:r3");

    fireEvent.click(screen.getByText("流程等待确认：季度财务汇总"));
    expect(onSelect).toHaveBeenCalledWith(items[0]);
  });
});
