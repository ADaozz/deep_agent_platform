import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { SidebarConversationItem } from "@/components/chat/SidebarConversationItem";
import type { ConversationItem, ProjectItem } from "@/lib/api";

const SAMPLE_CONV: ConversationItem = {
  conversation_id: "conv_demo_1",
  workspace_id: "ws_1",
  project_id: null,
  title: "分析附件生成 Q1 汇总报告",
  default_branch_id: "br_1",
  model_id: "default",
  permission_mode: "ask",
  updated_at: "2026-12-14T10:00:00Z",
};

const SAMPLE_PROJECTS: ProjectItem[] = [
  { project_id: "proj_a", tenant_id: "ten_1", workspace_id: "ws_1", name: "季度汇报", description: "", archived: false },
  { project_id: "proj_b", tenant_id: "ten_1", workspace_id: "ws_1", name: "产品调研", description: "", archived: false },
];

describe("SidebarConversationItem", () => {
  it("renders right-aligned Pin and More icons and toggles pin on click", () => {
    const onTogglePin = vi.fn();
    const onSelect = vi.fn();
    render(
      <SidebarConversationItem
        conversation={SAMPLE_CONV}
        isActive={false}
        isPinned={false}
        hasFailed={false}
        projects={SAMPLE_PROJECTS}
        onSelect={onSelect}
        onTogglePin={onTogglePin}
        onRename={vi.fn()}
        onMoveToProject={vi.fn()}
        onArchive={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    expect(screen.getByText("分析附件生成 Q1 汇总报告")).toBeInTheDocument();
    const pinBtn = screen.getByRole("button", { name: "置顶对话" });
    const moreBtn = screen.getByRole("button", { name: "更多对话操作" });
    expect(pinBtn).toBeInTheDocument();
    expect(moreBtn).toBeInTheDocument();

    fireEvent.click(pinBtn);
    expect(onTogglePin).toHaveBeenCalledWith("conv_demo_1");
    expect(onSelect).not.toHaveBeenCalled();
  });

  it("opens dropdown menu with pin, rename, move to project, archive, and delete actions", async () => {
    const onTogglePin = vi.fn();
    const onRename = vi.fn();
    const onMoveToProject = vi.fn();
    const onArchive = vi.fn();
    const onDelete = vi.fn();
    const onViewDocuments = vi.fn();

    render(
      <SidebarConversationItem
        conversation={{ ...SAMPLE_CONV, project_id: "proj_a" }}
        isActive={true}
        isPinned={true}
        hasFailed={false}
        projects={SAMPLE_PROJECTS}
        onSelect={vi.fn()}
        onTogglePin={onTogglePin}
        onRename={onRename}
        onMoveToProject={onMoveToProject}
        onArchive={onArchive}
        onDelete={onDelete}
        onViewDocuments={onViewDocuments}
      />,
    );

    const moreBtn = screen.getByRole("button", { name: "更多对话操作" });
    fireEvent.click(moreBtn);

    const menu = screen.getByTestId("sidebar-conv-menu");
    expect(menu).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /取消置顶/ })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /重命名/ })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /看这个会话的文档/ })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /移至项目/ })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /归档/ })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: /删除/ })).toBeInTheDocument();

    // Click 看这个会话的文档
    fireEvent.click(screen.getByRole("menuitem", { name: /看这个会话的文档/ }));
    expect(onViewDocuments).toHaveBeenCalledWith("conv_demo_1");

    // Re-open menu for remaining actions
    fireEvent.click(moreBtn);

    // Open project submenu and move to proj_b
    fireEvent.click(screen.getByRole("menuitem", { name: /移至项目/ }));
    expect(screen.getByTestId("sidebar-conv-project-submenu")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("menuitem", { name: "产品调研" }));
    await waitFor(() => expect(onMoveToProject).toHaveBeenCalledWith("conv_demo_1", "proj_b"));

    // Re-open and test inline rename via keyboard shortcut R
    fireEvent.click(moreBtn);
    fireEvent.keyDown(document, { key: "r" });
    const input = screen.getByLabelText("重命名对话");
    fireEvent.change(input, { target: { value: "Q1 财报汇总" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(onRename).toHaveBeenCalledWith("conv_demo_1", "Q1 财报汇总"));

    // Re-open and archive via shortcut A (re-query button since rename remounted actions)
    fireEvent.click(screen.getByRole("button", { name: "更多对话操作" }));
    fireEvent.keyDown(document, { key: "a" });
    await waitFor(() => expect(onArchive).toHaveBeenCalledWith("conv_demo_1"));

    // Re-open and click Delete
    fireEvent.click(screen.getByRole("button", { name: "更多对话操作" }));
    fireEvent.click(screen.getByRole("menuitem", { name: /删除/ }));
    await waitFor(() => expect(onDelete).toHaveBeenCalledWith("conv_demo_1"));
  });
});
