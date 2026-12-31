import { fireEvent, render, screen } from "@testing-library/react";
import React from "react";
import { describe, expect, it, vi } from "vitest";

import { SidebarUserMenu } from "@/components/chat/SidebarUserMenu";
import { WorkspacePaneHeader, WorkspaceSplitPickerButton } from "@/components/chat/WorkspacePaneChrome";
import {
  PRIMARY_PANE_ID,
  computeMaxVisiblePanes,
  openSplitPane,
  selectVisiblePanes,
  type WorkspacePane,
} from "@/components/chat/multiPane";
import type { AuthSession, ConversationItem, GroupItem } from "@/lib/api";

describe("Adaptive multi-pane workspace rules & collapsible sidebar", () => {
  it("caps panes to 3 in fullscreen wide desktop and 2 when file preview drawer is open", () => {
    expect(computeMaxVisiblePanes(1560, false, false)).toBe(3);
    expect(computeMaxVisiblePanes(1560, true, false)).toBe(2);
    expect(computeMaxVisiblePanes(960, false, false)).toBe(3);
    expect(computeMaxVisiblePanes(720, true, false)).toBe(2);
    expect(computeMaxVisiblePanes(720, false, false)).toBe(2);
    expect(computeMaxVisiblePanes(540, true, false)).toBe(1);
    expect(computeMaxVisiblePanes(1400, false, true)).toBe(1);
  });

  it("preserves focused pane and parks overflow pane when preview drawer reduces maxVisible from 3 to 2", () => {
    const panes: WorkspacePane[] = [
      { paneId: PRIMARY_PANE_ID, target: { kind: "chat", conversationId: "c1", branchId: "b1" }, isPrimary: true },
      { paneId: "p2", target: { kind: "chat", conversationId: "c2", branchId: "b2" } },
      { paneId: "p3", target: { kind: "group", groupId: "g1" } },
    ];

    // Fullscreen (max 3): all 3 panes visible
    const full = selectVisiblePanes(panes, "p3", 3);
    expect(full.visible.map((p) => p.paneId)).toEqual([PRIMARY_PANE_ID, "p2", "p3"]);
    expect(full.hidden).toHaveLength(0);

    // File preview drawer opens (max 2) while p3 is focused: p3 stays visible, p2 parks cleanly in hidden
    const withDrawer = selectVisiblePanes(panes, "p3", 2);
    expect(withDrawer.visible.map((p) => p.paneId)).toEqual([PRIMARY_PANE_ID, "p3"]);
    expect(withDrawer.hidden.map((p) => p.paneId)).toEqual(["p2"]);

    // Closing preview drawer (max 3): all 3 panes immediately visible again
    const restored = selectVisiblePanes(panes, "p3", 3);
    expect(restored.visible).toHaveLength(3);
  });

  it("focuses only the matching conversation branch when opening a split", () => {
    const primary = { kind: "chat" as const, conversationId: "c1", branchId: "b1" };
    const branch = { ...primary, branchId: "b2" };
    const opened = openSplitPane([], primary, branch, 3, PRIMARY_PANE_ID);
    expect(opened.extraPanes.map(pane => pane.target)).toEqual([branch]);
    const again = openSplitPane(opened.extraPanes, primary, branch, 3, PRIMARY_PANE_ID);
    expect(again.focusedPaneId).toBe(opened.extraPanes[0].paneId);
    expect(again.extraPanes).toHaveLength(1);
  });

  it("deduplicates targets and respects maxTotal in openSplitPane", () => {
    const primary = { kind: "chat" as const, conversationId: "c1", branchId: "b1" };
    const r1 = openSplitPane([], primary, { kind: "group", groupId: "g1" }, 3, PRIMARY_PANE_ID);
    expect(r1.extraPanes).toHaveLength(1);
    expect(r1.reused).toBe(false);

    // Opening same group again reuses existing pane without duplicating
    const rDup = openSplitPane(r1.extraPanes, primary, { kind: "group", groupId: "g1" }, 3, PRIMARY_PANE_ID);
    expect(rDup.extraPanes).toHaveLength(1);
    expect(rDup.reused).toBe(true);
    expect(rDup.focusedPaneId).toBe(r1.extraPanes[0].paneId);

    // Opening a 3rd pane in fullscreen works
    const r2 = openSplitPane(r1.extraPanes, primary, { kind: "chat", conversationId: "c2", branchId: "b2" }, 3, r1.focusedPaneId);
    expect(r2.extraPanes).toHaveLength(2);
    expect(r2.replaced).toBe(false);

    // Opening a 4th pane replaces rightmost non-focused extra pane, never exceeding 3 total
    const r3 = openSplitPane(r2.extraPanes, primary, { kind: "chat", conversationId: "c3", branchId: "b3" }, 3, r1.focusedPaneId);
    expect(r3.extraPanes).toHaveLength(2);
    expect(r3.replaced).toBe(true);
    expect(r3.extraPanes.some((p) => p.target.kind === "group" && p.target.groupId === "g1")).toBe(true);
  });

  it("merges conversations and groups in descending execution-time order, showing 5 by default with expand toggle", () => {
    const onSelectTarget = vi.fn();
    const convs: ConversationItem[] = [
      {
        conversation_id: "c1",
        workspace_id: "ws1",
        title: "最早对话",
        default_branch_id: "b1",
        model_id: "default",
        permission_mode: "default",
        updated_at: "2026-12-28T01:00:00Z",
      },
      {
        conversation_id: "c2",
        workspace_id: "ws1",
        title: "最新执行对话",
        default_branch_id: "b2",
        model_id: "default",
        permission_mode: "default",
        updated_at: "2026-12-29T10:00:00Z",
      },
      {
        conversation_id: "c3",
        workspace_id: "ws1",
        title: "第三近对话",
        default_branch_id: "b3",
        model_id: "default",
        permission_mode: "default",
        updated_at: "2026-12-29T08:00:00Z",
      },
      {
        conversation_id: "c4",
        workspace_id: "ws1",
        title: "第四近对话",
        default_branch_id: "b4",
        model_id: "default",
        permission_mode: "default",
        updated_at: "2026-12-29T06:00:00Z",
      },
      {
        conversation_id: "c5",
        workspace_id: "ws1",
        title: "第五近对话",
        default_branch_id: "b5",
        model_id: "default",
        permission_mode: "default",
        updated_at: "2026-12-29T04:00:00Z",
      },
    ];
    const groups: GroupItem[] = [
      {
        group_id: "g1",
        tenant_id: "t1",
        workspace_id: "ws1",
        conversation_id: "gc1",
        default_branch_id: "gb1",
        name: "第二近群聊",
        description: "",
        scope: "organization",
        default_agent_id: null,
        knowledge_space_ids: [],
        connector_ids: [],
        max_collab_rounds: 3,
        max_concurrency: 2,
        max_delegation_depth: 2,
        token_budget: 100000,
        created_by: "u1",
        archived: false,
        member_count: 3,
        agent_count: 1,
        created_at: "2026-12-29T00:00:00Z",
        updated_at: "2026-12-29T01:00:00Z",
        last_activity_at: "2026-12-29T09:00:00Z",
      },
    ];

    const { rerender } = render(
      <WorkspaceSplitPickerButton
        conversations={convs}
        groups={groups}
        openTargets={[{ kind: "chat-new" }]}
        visibleCount={1}
        maxVisible={3}
        hasPreviewDrawer={false}
        onSelectTarget={onSelectTarget}
      />,
    );

    const addBtn = screen.getByTestId("workspace-add-pane-btn") as HTMLButtonElement;
    expect(addBtn.disabled).toBe(false);
    fireEvent.click(addBtn);

    // Default shows 5 items ordered strictly descending by execution/activity time
    const list = screen.getByTestId("split-picker-recent-list");
    const items = Array.from(list.querySelectorAll('[role="menuitem"]'));
    expect(items).toHaveLength(5);
    expect(items.map((el) => el.getAttribute("data-testid"))).toEqual([
      "split-picker-conv-c2",
      "split-picker-group-g1",
      "split-picker-conv-c3",
      "split-picker-conv-c4",
      "split-picker-conv-c5",
    ]);
    expect(screen.queryByTestId("split-picker-conv-c1")).toBeNull();

    // Expanding reveals the 6th item
    fireEvent.click(screen.getByTestId("split-picker-toggle-more"));
    expect(screen.getByTestId("split-picker-conv-c1")).toBeTruthy();

    // Clicking the group emits group target
    fireEvent.click(screen.getByTestId("split-picker-group-g1"));
    expect(onSelectTarget).toHaveBeenCalledWith({ kind: "group", groupId: "g1" });

    // When preview drawer caps visible panes to 2 and 2 are already open, button disables with clear tooltip
    rerender(
      <WorkspaceSplitPickerButton
        conversations={convs}
        groups={groups}
        openTargets={[{ kind: "chat-new" }, { kind: "group", groupId: "g1" }]}
        visibleCount={2}
        maxVisible={2}
        hasPreviewDrawer={true}
        onSelectTarget={onSelectTarget}
      />,
    );
    const cappedBtn = screen.getByTestId("workspace-add-pane-btn") as HTMLButtonElement;
    expect(cappedBtn.disabled).toBe(true);
    expect(cappedBtn.title).toContain("最多同时显示 2 个窗口");
  });

  it("renders compact avatar-only SidebarUserMenu when sidebar is collapsed", () => {
    const session: AuthSession = {
      token: "tok",
      tenantId: "t1",
      workspaceId: "ws1",
      principalId: "u1",
      email: "admin@example.com",
      displayName: "张总",
      role: "owner",
    };

    render(
      <SidebarUserMenu
        session={session}
        collapsed
        onOpenSettings={() => {}}
        onOpenAbout={() => {}}
      />,
    );

    const trigger = screen.getByTestId("sidebar-user-trigger");
    expect(trigger.textContent).not.toContain("个人空间");
  });

  it("highlights focused WorkspacePaneHeader with blue dot and tint without a top blue bar", () => {
    render(
      <WorkspacePaneHeader
        pane={{ paneId: "p2", target: { kind: "group", groupId: "g1" } }}
        paneIndex={1}
        title="项目测试群聊"
        focused
        hiddenPanes={[]}
        resolveTitle={() => "项目测试群聊"}
        onFocus={() => {}}
        onRestoreHiddenPane={() => {}}
        onSolo={() => {}}
        onClose={() => {}}
        showAddButton={false}
      />,
    );

    const header = screen.getByTestId("workspace-pane-header-1");
    expect(header.getAttribute("data-pane-focused")).toBe("true");
    expect(header.querySelector(".h-\\[2px\\]")).toBeNull();
    const dot = screen.getByTestId("workspace-pane-focus-dot-1");
    expect(dot.className).toContain("bg-blue-500");
  });
});
