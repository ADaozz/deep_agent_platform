import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { GroupChatView } from "@/features/groups/GroupChatView";
import type { AuthSession, GroupDetailResponse, GroupMessageItem } from "@/lib/api";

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
    name: "后端发布协同群",
    description: "发布前架构与测试协作",
    default_agent_id: "gag_arch",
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
    { group_id: "grp_1", principal_id: "usr_bob", role: "member", display_name: "Bob", email: "bob@example.com", joined_at: "2026-12-14T01:00:00Z" },
  ],
  agents: [
    {
      agent_id: "gag_arch",
      group_id: "grp_1",
      name: "架构师",
      avatar: "bot",
      role_description: "评审系统架构",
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
      agent_id: "gag_qa",
      group_id: "grp_1",
      name: "测试官",
      avatar: "bot",
      role_description: "编写验收清单",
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

const MESSAGES: GroupMessageItem[] = [
  {
    node_id: "m1",
    branch_id: "br_1",
    role: "user",
    content: "@架构师 评审下发布方案",
    run_id: null,
    attachments: [],
    created_at: "2026-12-14T02:00:00Z",
    sender_kind: "user",
    sender_id: "usr_alice",
    sender_name: "Alice",
    sender_avatar: "",
    reply_to_node_id: null,
    mentions: ["架构师"],
    proactive: false,
  },
  {
    node_id: "m2",
    branch_id: "br_1",
    role: "assistant",
    content: "第一段：先检查灰度开关。",
    run_id: null,
    attachments: [],
    created_at: "2026-12-14T02:00:10Z",
    sender_kind: "agent",
    sender_id: "gag_arch",
    sender_name: "架构师",
    sender_avatar: "bot",
    reply_to_node_id: null,
    mentions: [],
    proactive: false,
  },
  {
    node_id: "m3",
    branch_id: "br_1",
    role: "assistant",
    content: "第二段：再核验回滚脚本。",
    run_id: null,
    attachments: [],
    created_at: "2026-12-14T02:00:25Z",
    sender_kind: "agent",
    sender_id: "gag_arch",
    sender_name: "架构师",
    sender_avatar: "bot",
    reply_to_node_id: null,
    mentions: [],
    proactive: false,
  },
];

afterEach(() => {
  vi.restoreAllMocks();
});

describe("GroupChatView (Dots-style IM layout)", () => {
  it("groups consecutive same-sender bubbles and opens @mention picker", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/groups/grp_1")) {
        return new Response(JSON.stringify(DETAIL), { status: 200 });
      }
      if (url.endsWith("/groups/grp_1/messages")) {
        return new Response(JSON.stringify(MESSAGES), { status: 200 });
      }
      return new Response("{}", { status: 404 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <GroupChatView
          session={SESSION}
          groupId="grp_1"
          onOpenDrawer={vi.fn()}
          onSelectCitation={vi.fn()}
        />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("后端发布协同群")).toBeInTheDocument();
      expect(screen.getByTestId("group-msg-m3")).toBeInTheDocument();
    });

    // Consecutive message m3 from same Agent is grouped (no duplicate avatar/header)
    expect(screen.getByTestId("group-msg-m2")).toHaveAttribute("data-sender-grouped", "false");
    expect(screen.getByTestId("group-msg-m3")).toHaveAttribute("data-sender-grouped", "true");

    // Typing @ opens mention popover listing Agents and org members
    const input = screen.getByPlaceholderText(/发送群组消息/);
    fireEvent.change(input, { target: { value: "@测" } });
    expect(screen.getByTestId("group-mention-popover")).toBeInTheDocument();
    expect(screen.getByText("测试官")).toBeInTheDocument();
    fireEvent.click(screen.getByText("测试官"));
    expect((input as HTMLTextAreaElement).value).toBe("@测试官 ");
  });
});
