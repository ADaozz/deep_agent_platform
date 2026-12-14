import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ModalHostProvider } from "@/components/modal/ModalHost";
import { CreateGroupModal } from "@/features/groups/CreateGroupModal";
import { GroupDrawer } from "@/features/groups/GroupDrawer";
import type { AuthSession, GroupDetailResponse } from "@/lib/api";

const SESSION: AuthSession = {
  token: "tok",
  principalId: "usr_alice",
  email: "alice@example.com",
  displayName: "Alice",
  tenantId: "ten_org",
  workspaceId: "ws_org",
};

const DETAIL: GroupDetailResponse = {
  group: {
    group_id: "grp_1",
    tenant_id: "ten_org",
    workspace_id: "ws_org",
    conversation_id: "conv_1",
    default_branch_id: "br_1",
    name: "研发团队",
    description: "",
    default_agent_id: "gag_eng",
    knowledge_space_ids: [],
    connector_ids: [],
    max_collab_rounds: 4,
    max_concurrency: 2,
    max_delegation_depth: 2,
    token_budget: 120000,
    archived: false,
    created_by: "usr_alice",
    created_at: "2026-12-14T01:00:00Z",
    updated_at: "2026-12-14T01:00:00Z",
  },
  members: [
    { group_id: "grp_1", principal_id: "usr_alice", role: "owner", display_name: "Alice", email: "alice@example.com", joined_at: "2026-12-14T01:00:00Z" },
  ],
  agents: [
    {
      agent_id: "gag_eng",
      group_id: "grp_1",
      name: "工程师",
      avatar: "bot",
      role_description: "负责技术实现与系统构建",
      model_id: "default",
      skill_ids: [],
      connector_ids: [],
      knowledge_space_ids: [],
      max_tokens: 60000,
      is_default: true,
      enabled: true,
      created_at: "2026-12-14T01:00:00Z",
      updated_at: "2026-12-14T01:00:00Z",
    },
    {
      agent_id: "gag_rev",
      group_id: "grp_1",
      name: "审查员",
      avatar: "bot",
      role_description: "负责独立审查与风险识别",
      model_id: "default",
      skill_ids: [],
      connector_ids: [],
      knowledge_space_ids: [],
      max_tokens: 60000,
      is_default: false,
      enabled: true,
      created_at: "2026-12-14T01:00:00Z",
      updated_at: "2026-12-14T01:00:00Z",
    },
  ],
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe("GroupDrawer & CreateGroupModal progressive disclosure", () => {
  it("keeps GroupDrawer minimal by default and opens AddGroupAgentModal on demand", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/groups/grp_1")) return new Response(JSON.stringify(DETAIL), { status: 200 });
      if (url.endsWith("/tenants/ten_org/members")) return new Response(JSON.stringify([]), { status: 200 });
      if (url.endsWith("/knowledge/spaces")) return new Response(JSON.stringify([]), { status: 200 });
      if (url.endsWith("/groups/presets")) return new Response("{}", { status: 404 });
      return new Response("[]", { status: 200 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <ModalHostProvider>
          <GroupDrawer session={SESSION} groupId="grp_1" onClose={vi.fn()} onGroupArchived={vi.fn()} />
        </ModalHostProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("drawer-agent-gag_eng")).toBeInTheDocument();
    });

    // No permanent preset cards, role buttons, or custom creation form in the default drawer
    expect(screen.queryByTestId("group-team-presets")).not.toBeInTheDocument();
    expect(screen.queryByTestId("group-role-presets")).not.toBeInTheDocument();
    expect(screen.queryByPlaceholderText(/自定义 Agent/)).not.toBeInTheDocument();

    // Shared knowledge status & collapsed advanced settings
    expect(screen.getByText("共享知识库")).toBeInTheDocument();
    expect(screen.getByText("未配置")).toBeInTheDocument();
    expect(screen.getByText("高级设置")).toBeInTheDocument();
    expect(screen.queryByText("最大协作轮数")).not.toBeInTheDocument();

    // Top more menu contains Rename & Archive
    fireEvent.click(screen.getByRole("button", { name: "群组更多操作" }));
    expect(screen.getByRole("menuitem", { name: "重命名群组" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "归档群组" })).toBeInTheDocument();

    // Per-agent more menu contains Edit, Set Default (for non-default), Remove
    fireEvent.click(screen.getByRole("button", { name: "操作 审查员" }));
    expect(screen.getByRole("menuitem", { name: "编辑配置" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "设为默认响应者" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "移除成员" })).toBeInTheDocument();

    // Clicking "添加成员" opens unified 3-tab modal
    fireEvent.click(screen.getByRole("button", { name: "添加成员" }));
    await waitFor(() => {
      expect(screen.getByTestId("add-group-agent-modal")).toBeInTheDocument();
    });
    expect(screen.getByRole("tab", { name: "团队" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "角色" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "自定义" })).toBeInTheDocument();
  });

  it("lets CreateGroupModal pick a preset team or blank group and auto-fills group name", () => {
    const resolve = vi.fn();
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <CreateGroupModal session={null} resolve={resolve} dismiss={vi.fn()} />
      </QueryClientProvider>,
    );

    const nameInput = screen.getByPlaceholderText("输入群组名称") as HTMLInputElement;
    expect(nameInput.value).toBe("研发团队");

    fireEvent.click(screen.getByRole("button", { name: /研究团队/ }));
    expect(nameInput.value).toBe("研究团队");

    fireEvent.click(screen.getByRole("button", { name: "开始对话" }));
    expect(resolve).toHaveBeenCalledWith({
      name: "研究团队",
      teamId: "research",
      scope: "personal",
      projectId: null,
    });
  });
});
