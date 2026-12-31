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
  it("retries a managed session and its initial instruction with one group send key", async () => {
    const requests: { title: string; initial_instruction: string; idempotency_key: string }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      if (String(input).endsWith("/groups/grp_1")) return Response.json(DETAIL);
      if (String(input).endsWith("/agents/gag_eng/sessions") && init?.method === "POST") {
        requests.push(JSON.parse(String(init.body)));
        return new Response("断线" + requests.length, { status: 503 });
      }
      return Response.json([]);
    });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ModalHostProvider>
          <GroupDrawer session={SESSION} groupId="grp_1" onClose={vi.fn()}
            onGroupArchived={vi.fn()} onOpenManagedSession={vi.fn()} />
        </ModalHostProvider>
      </QueryClientProvider>,
    );
    fireEvent.click(await screen.findByRole("button", { name: "操作 工程师" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "发起托管会话" }));
    fireEvent.change(screen.getByPlaceholderText(/任务主题/), { target: { value: "报告" } });
    for (const [index, instruction] of ["核对", "核对", "修订"].entries()) {
      fireEvent.change(screen.getByPlaceholderText(/初始任务指令/), { target: { value: instruction } });
      fireEvent.click(screen.getByRole("button", { name: "创建并启动" }));
      await screen.findByText("断线" + (index + 1));
    }
    expect(requests[0]).toEqual({ title: "报告", initial_instruction: "核对", idempotency_key: expect.stringMatching(/^\S{1,128}$/) });
    expect(requests[1]).toEqual(requests[0]);
    expect(requests[2].idempotency_key).not.toBe(requests[0].idempotency_key);
  });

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

    // Top more menu contains Rename, Archive & creator-only Dissolve
    fireEvent.click(screen.getByRole("button", { name: "群组更多操作" }));
    expect(screen.getByRole("menuitem", { name: "重命名群组" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "归档群组" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "解散群聊" })).toBeInTheDocument();

    // Copy invite link button visible in members header
    expect(screen.getByTestId("copy-group-invite-link")).toBeInTheDocument();

    // Per-agent more menu contains Edit, Set Default (for non-default), Remove
    fireEvent.click(screen.getByRole("button", { name: "操作 审查员" }));
    expect(screen.getByRole("menuitem", { name: "编辑配置" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "设为默认响应者" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "移除成员" })).toBeInTheDocument();

    // Clicking "添加成员" opens unified 3-tab modal (团队 / 角色 / 自定义) without separate 自建团队 tab
    fireEvent.click(screen.getByRole("button", { name: "添加成员" }));
    await waitFor(() => {
      expect(screen.getByTestId("add-group-agent-modal")).toBeInTheDocument();
    });
    expect(screen.getByRole("tab", { name: "团队" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "角色" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "自定义" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "自建团队" })).not.toBeInTheDocument();
  });

  it("supports creating custom teams from custom + public roles and managing them in the 团队 tab", async () => {
    const createTeamCalls: unknown[] = [];
    const createInviteCalls: string[] = [];
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (url.endsWith("/groups/grp_1")) return new Response(JSON.stringify(DETAIL), { status: 200 });
      if (url.endsWith("/tenants/members")) return new Response(JSON.stringify([]), { status: 200 });
      if (url.endsWith("/knowledge/spaces")) return new Response(JSON.stringify([]), { status: 200 });
      if (url.endsWith("/groups/presets")) {
        return new Response(
          JSON.stringify({
            roles: [
              { role_id: "reviewer", name: "审查员", role_description: "独立审查", source: "public" },
            ],
            teams: [],
            custom_roles: [
              { role_id: "cr_1", name: "法务顾问", role_description: "审核合同风险", source: "custom" },
            ],
            custom_teams: [
              {
                team_id: "ct_existing",
                name: "已有自建组",
                goal: "快速合规复核",
                role_ids: ["cr_1", "reviewer"],
                role_names: ["法务顾问", "审查员"],
                default_role_id: "cr_1",
                source: "custom",
                member_roles: [
                  { source: "custom", role_id: "cr_1", name: "法务顾问" },
                  { source: "public", role_id: "reviewer", name: "审查员" },
                ],
              },
            ],
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/groups/custom-teams") && method === "POST") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        createTeamCalls.push(body);
        return new Response(
          JSON.stringify({
            team_id: "ct_new",
            name: body.name,
            goal: body.goal,
            member_roles: body.member_roles,
            role_ids: body.member_roles.map((m: { role_id: string }) => m.role_id),
            role_names: body.member_roles.map((m: { name: string }) => m.name),
            default_role_id: body.default_role_id,
            source: "custom",
          }),
          { status: 201 },
        );
      }
      if (url.endsWith("/groups/grp_1/invites") && method === "POST") {
        createInviteCalls.push(url);
        return new Response(
          JSON.stringify({
            invite_id: "ginv_1",
            group_id: "grp_1",
            token: "tok_share_xyz",
            created_by: "usr_alice",
            expires_at: "2026-12-23T00:00:00Z",
            max_uses: null,
            use_count: 0,
            revoked: false,
            created_at: "2026-12-16T00:00:00Z",
          }),
          { status: 201 },
        );
      }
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
      expect(screen.getByTestId("copy-group-invite-link")).toBeInTheDocument();
    });

    // Copy invite link calls backend & writes join URL to clipboard
    fireEvent.click(screen.getByTestId("copy-group-invite-link"));
    await waitFor(() => {
      expect(createInviteCalls.length).toBe(1);
      expect(writeText).toHaveBeenCalledWith(expect.stringContaining("/groups/join/tok_share_xyz"));
    });

    // Open AddGroupAgentModal -> 自定义 -> 创建团队 (no inline role creation) -> mix custom + public roles
    fireEvent.click(screen.getByRole("button", { name: "添加成员" }));
    await waitFor(() => {
      expect(screen.getByTestId("add-member-tab-custom")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId("add-member-tab-custom"));
    fireEvent.click(screen.getByTestId("custom-mode-team"));
    expect(screen.queryByTestId("inline-create-custom-role-toggle")).not.toBeInTheDocument();

    fireEvent.change(screen.getByTestId("custom-team-name-input"), { target: { value: "法务审查专班" } });
    fireEvent.click(screen.getByTestId("pick-custom-role-cr_1"));
    fireEvent.click(screen.getByTestId("pick-public-role-reviewer"));
    fireEvent.click(screen.getByTestId("save-custom-team-only-btn"));

    await waitFor(() => {
      expect(createTeamCalls.length).toBe(1);
    });
    expect(createTeamCalls[0]).toMatchObject({
      name: "法务审查专班",
      member_roles: [
        { source: "custom", role_id: "cr_1", name: "法务顾问" },
        { source: "public", role_id: "reviewer", name: "审查员" },
      ],
    });
    // Navigates cleanly to 团队 tab after saving, where custom teams have inline edit/delete
    await waitFor(() => {
      expect(screen.getByTestId("group-teams-panel")).toBeInTheDocument();
    });
    expect(screen.getByTestId("edit-custom-team-ct_existing")).toBeInTheDocument();
    expect(screen.getByTestId("delete-custom-team-ct_existing")).toBeInTheDocument();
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
