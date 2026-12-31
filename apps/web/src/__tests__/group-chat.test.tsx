import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ModalHostProvider } from "@/components/modal/ModalHost";
import { parseGroupBlocks, verifiedBlock } from "@/lib/api/groupBlocks";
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
    schema_version: 1,
    blocks: [],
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
    schema_version: 1,
    blocks: [],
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
    schema_version: 1,
    blocks: [],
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
      if (url.includes("/groups/grp_1/tasks")) {
        return new Response(JSON.stringify([]), { status: 200 });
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

  it("supports floating hover actions, emoji reactions toggle, and inline quote jump highlight", async () => {
    const msgsWithQuoteAndReaction: GroupMessageItem[] = [
      {
        ...MESSAGES[0],
        reactions: [
          {
            emoji: "👍",
            count: 2,
            reacted_by_me: true,
            reactors: [
              { kind: "user", id: "usr_alice", name: "Alice" },
              { kind: "agent", id: "gag_arch", name: "架构师" },
            ],
          },
        ],
      },
      {
        ...MESSAGES[1],
        reply_to_node_id: "m1",
      },
    ];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/groups/grp_1")) {
        return new Response(JSON.stringify(DETAIL), { status: 200 });
      }
      if (url.endsWith("/groups/grp_1/messages")) {
        return new Response(JSON.stringify(msgsWithQuoteAndReaction), { status: 200 });
      }
      if (url.includes("/messages/m1/reactions") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            node_id: "m1",
            emoji: "👍",
            action: "remove",
            reactions: [
              {
                emoji: "👍",
                count: 1,
                reacted_by_me: false,
                reactors: [{ kind: "agent", id: "gag_arch", name: "架构师" }],
              },
            ],
          }),
          { status: 200 },
        );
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
      expect(screen.getByTestId("group-reactions-m1")).toBeInTheDocument();
    });

    // Reaction pill displays aggregated count & toggles on click
    const rxPill = screen.getByRole("button", { name: /👍 2/ });
    expect(rxPill).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(rxPill);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: /👍 1/ })).toHaveAttribute("aria-pressed", "false");
    });

    // Floating action bar opens emoji picker & composer quote preview
    const m2Actions = screen.getByTestId("group-msg-actions-m2");
    fireEvent.click(m2Actions.querySelector('button[aria-label="表情回应"]')!);
    expect(screen.getByTestId("group-emoji-picker")).toBeInTheDocument();

    const replyBtn = m2Actions.querySelector('button[aria-label="引用回复"]')!;
    expect(replyBtn.querySelector("svg path")?.getAttribute("d")).toContain("M5.33334 5.66669");
    fireEvent.click(replyBtn);

    // Minimal single-line reply context renders INSIDE composer top (no external card, no @mention auto-injected)
    const composer = screen.getByTestId("group-pill-composer");
    const replyPreview = screen.getByTestId("group-composer-reply-preview");
    expect(composer.contains(replyPreview)).toBe(true);
    expect(screen.getByTestId("group-composer-reply-author")).toHaveTextContent("架构师");
    expect(screen.getByRole("textbox")).toHaveValue("");

    // Clicking composer reply summary jumps to and spotlights target bubble m2 (not full row)
    fireEvent.click(screen.getByTestId("group-composer-reply-jump"));
    expect(screen.getByTestId("group-bubble-m2")).toHaveAttribute("data-spotlight", "true");
    expect(screen.getByTestId("group-msg-m2")).not.toHaveClass("bg-sky-500/10");

    // Clicking × cancels reply context with zero residual container
    fireEvent.click(screen.getByRole("button", { name: "取消引用回复" }));
    await waitFor(() => {
      expect(screen.queryByTestId("group-composer-reply-preview")).not.toBeInTheDocument();
    });

    // Discord-style quote renders ABOVE (outside) the bubble with curved connector, unified 16px UserAvatar, author & truncated excerpt
    const quoteBtn = screen.getByTestId("group-quote-m2");
    const m2Bubble = screen.getByTestId("group-bubble-m2");
    expect(m2Bubble.contains(quoteBtn)).toBe(false);
    expect(quoteBtn).toHaveClass("bg-transparent", "border-0", "shadow-none", "text-[12px]");
    expect(screen.getByTestId("group-quote-connector-m2")).toBeInTheDocument();
    expect(screen.getByTestId("group-quote-avatar-m2")).toHaveClass("size-4");
    expect(screen.getByTestId("group-quote-avatar-m2").querySelector('[data-user-avatar="self"]')).toBeInTheDocument();
    expect(screen.getByTestId("group-quote-author-m2")).toHaveTextContent("Alice");
    expect(screen.getByTestId("group-quote-excerpt-m2")).toHaveClass("truncate");

    // Clicking quote triggers bubble-only spotlight and rapid second click toggles keyframe class to reset cleanly
    fireEvent.click(quoteBtn);
    const m1Bubble = screen.getByTestId("group-bubble-m1");
    expect(screen.getByTestId("group-msg-m1")).toHaveAttribute("data-highlighted", "true");
    expect(screen.getByTestId("group-msg-m1")).not.toHaveClass("bg-sky-500/10", "ring-2");
    expect(m1Bubble).toHaveAttribute("data-spotlight", "true");
    const firstClass = m1Bubble.className.includes("dap-msg-spotlight-a") ? "dap-msg-spotlight-a" : "dap-msg-spotlight-b";
    fireEvent.click(quoteBtn);
    const secondClass = m1Bubble.className.includes("dap-msg-spotlight-a") ? "dap-msg-spotlight-a" : "dap-msg-spotlight-b";
    expect(secondClass).not.toBe(firstClass);

    // Self bubble uses sky blue with white text, and @Mention opens inline info popover
    expect(screen.getByTestId("group-bubble-m1")).toHaveClass("bg-[#129bf2]", "text-white");
    expect(screen.getByTestId("group-bubble-m2")).toHaveClass("bg-[#f6f6f7]");
    const mentionBtn = screen.getByRole("button", { name: "@架构师" });
    expect(mentionBtn).toHaveAttribute("data-mention-kind", "member");
    fireEvent.click(mentionBtn);
    expect(screen.getByTestId("group-mention-info-popover")).toHaveTextContent("评审系统架构");

    // Count=1 reaction hides numeric "1" while keeping aria-label
    const singleRx = screen.getByRole("button", { name: /👍 1/ });
    expect(singleRx.textContent).toBe("👍");
  });

  it("removes '成员与配置' button, lets stacked avatars open drawer, assigns distinct Agent avatar colors, and collapses >3 reactions", async () => {
    const onOpenDrawer = vi.fn();
    const richMessages: GroupMessageItem[] = [
      {
        ...MESSAGES[0],
        content: "@架构师 @团队 @全体 请确认发布状态",
        reactions: [
          { emoji: "❤️", count: 1, reacted_by_me: true, reactors: [{ kind: "user", id: "usr_alice", name: "Alice" }] },
          { emoji: "👍", count: 2, reacted_by_me: false, reactors: [{ kind: "agent", id: "gag_arch", name: "架构师" }, { kind: "user", id: "usr_bob", name: "Bob" }] },
          { emoji: "😂", count: 1, reacted_by_me: false, reactors: [{ kind: "agent", id: "gag_qa", name: "测试官" }] },
          { emoji: "✅", count: 1, reacted_by_me: false, reactors: [{ kind: "user", id: "usr_bob", name: "Bob" }] },
        ],
      },
      MESSAGES[1],
    ];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/groups/grp_1")) {
        return new Response(JSON.stringify(DETAIL), { status: 200 });
      }
      if (url.endsWith("/groups/grp_1/messages")) {
        return new Response(JSON.stringify(richMessages), { status: 200 });
      }
      return new Response("{}", { status: 404 });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <GroupChatView
          session={SESSION}
          groupId="grp_1"
          onOpenDrawer={onOpenDrawer}
          onSelectCitation={vi.fn()}
        />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("group-members-trigger")).toBeInTheDocument();
    });

    // Old "成员与配置" button is removed; stacked avatars button triggers drawer
    expect(screen.queryByRole("button", { name: "群组管理" })).not.toBeInTheDocument();
    const membersBtn = screen.getByTestId("group-members-trigger");
    fireEvent.click(membersBtn);
    expect(onOpenDrawer).toHaveBeenCalledTimes(1);

    // Distinct agent tones in header stacked avatars
    const agentAvatars = membersBtn.querySelectorAll("[data-agent-tone]");
    expect(agentAvatars.length).toBe(2);
    expect(agentAvatars[0].getAttribute("data-agent-tone")).not.toBe(
      agentAvatars[1].getAttribute("data-agent-tone"),
    );

    // Semantic @mention kinds: member / team / all
    expect(screen.getByRole("button", { name: "@架构师" })).toHaveAttribute("data-mention-kind", "member");
    expect(screen.getByRole("button", { name: "@团队" })).toHaveAttribute("data-mention-kind", "team");
    expect(screen.getByRole("button", { name: "@全体" })).toHaveAttribute("data-mention-kind", "all");

    // >3 reactions collapse into +1 overflow pill
    expect(screen.getByRole("button", { name: "还有 1 种表情回应" })).toHaveTextContent("+1");

    // Permission-differentiated actions: self has direct Copy button, Agent has More menu
    const m1Actions = screen.getByTestId("group-msg-actions-m1");
    expect(m1Actions.querySelector('button[aria-label="复制消息"]')).toBeInTheDocument();
    expect(m1Actions.querySelector('button[aria-label="更多操作"]')).not.toBeInTheDocument();

    const m2Actions = screen.getByTestId("group-msg-actions-m2");
    expect(m2Actions.querySelector('button[aria-label="更多操作"]')).toBeInTheDocument();

    // Quick emoji capsule has Dot's 6 emojis + More panel
    fireEvent.click(m2Actions.querySelector('button[aria-label="表情回应"]')!);
    const picker = screen.getByTestId("group-emoji-picker");
    for (const emoji of ["❤️", "👍", "👎", "‼️", "😂", "✅"]) {
      expect(picker.querySelector(`button[aria-label="回应 ${emoji}"]`)).toBeInTheDocument();
    }
    fireEvent.click(picker.querySelector('button[aria-label="更多表情"]')!);
    expect(screen.getByTestId("group-emoji-panel")).toBeInTheDocument();
  });

  it("shows floating execution status bubble, non-blocking stop button, centered sticky title, and GroupActivityPanel", async () => {
    const stopSpy = vi.fn();
    const tasks = [
      {
        task_id: "gtk_run_1",
        group_id: "grp_1",
        trigger_message_id: "m1",
        initiator_principal_id: "usr_alice",
        owner_agent_id: "gag_arch",
        parent_task_id: null,
        status: "RUNNING",
        round_count: 1,
        delegation_depth: 0,
        max_rounds: 4,
        max_depth: 2,
        run_id: null,
        error_message: null,
        created_at: "2026-12-14T02:05:00Z",
        updated_at: "2026-12-14T02:05:05Z",
      },
      {
        task_id: "gtk_run_2",
        group_id: "grp_1",
        trigger_message_id: "m1",
        initiator_principal_id: "usr_alice",
        owner_agent_id: "gag_qa",
        parent_task_id: null,
        status: "WAITING_APPROVAL",
        round_count: 1,
        delegation_depth: 0,
        max_rounds: 4,
        max_depth: 2,
        run_id: null,
        error_message: null,
        created_at: "2026-12-14T02:05:01Z",
        updated_at: "2026-12-14T02:05:06Z",
      },
      {
        task_id: "gtk_done_removed",
        group_id: "grp_1",
        trigger_message_id: "m1",
        initiator_principal_id: "usr_alice",
        owner_agent_id: null,
        parent_task_id: null,
        status: "COMPLETED",
        round_count: 1,
        delegation_depth: 0,
        max_rounds: 4,
        max_depth: 2,
        run_id: null,
        error_message: null,
        created_at: "2026-12-12T08:00:00Z",
        updated_at: "2026-12-12T08:01:00Z",
      },
    ];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/groups/grp_1")) {
        return new Response(JSON.stringify(DETAIL), { status: 200 });
      }
      if (url.endsWith("/groups/grp_1/messages")) {
        return new Response(JSON.stringify(MESSAGES), { status: 200 });
      }
      if (url.includes("/groups/grp_1/tasks/gtk_run_1/trace")) {
        return new Response(
          JSON.stringify({
            task_id: "gtk_run_1",
            group_id: "grp_1",
            run_id: "grun_1",
            status: "RUNNING",
            error_message: null,
            latest_summary: "已阅读 3 个文件",
            has_trace: true,
            steps: [
              { id: "s1", kind: "step", status: "completed", summary: "已阅读 3 个文件", timestamp: "2026-12-14T02:05:02Z" },
              { id: "s2", kind: "step", status: "running", summary: "正在审查执行结果", timestamp: "2026-12-14T02:05:05Z" },
            ],
            created_at: "2026-12-14T02:05:00Z",
            updated_at: "2026-12-14T02:05:05Z",
          }),
          { status: 200 },
        );
      }
      if (url.includes("/groups/grp_1/tasks/gtk_done_removed/trace")) {
        return new Response(
          JSON.stringify({
            task_id: "gtk_done_removed",
            group_id: "grp_1",
            run_id: null,
            status: "COMPLETED",
            error_message: null,
            latest_summary: null,
            has_trace: false,
            steps: [],
            created_at: "2026-12-12T08:00:00Z",
            updated_at: "2026-12-12T08:01:00Z",
          }),
          { status: 200 },
        );
      }
      if (url.includes("/groups/grp_1/tasks/stop") && init?.method === "POST") {
        stopSpy();
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.includes("/groups/grp_1/tasks")) {
        return new Response(JSON.stringify(tasks), { status: 200 });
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

    // Floating status bubble shows "2 个 Agent 执行中"
    await waitFor(() => {
      expect(screen.getByTestId("group-status-bubble")).toHaveTextContent("2 个 Agent 执行中");
    });

    // Pill composer shows circular Stop button while text input stays enabled
    const textarea = screen.getByPlaceholderText(/发送群组消息/) as HTMLTextAreaElement;
    expect(textarea).not.toBeDisabled();
    fireEvent.change(textarea, { target: { value: "补充一个约束条件" } });
    expect(screen.getByRole("button", { name: "追加发送消息" })).toBeInTheDocument();

    const stopBtn = screen.getByTestId("group-stop-button");
    fireEvent.click(stopBtn);
    await waitFor(() => {
      expect(stopSpy).toHaveBeenCalledTimes(1);
    });

    // Group chat does not expose reasoning effort toggle
    expect(screen.queryByTestId("group-effort-toggle")).not.toBeInTheDocument();

    // Centered sticky title toggles floating GroupActivityPanel in list view
    fireEvent.click(screen.getByTestId("group-title-activity-trigger"));
    const panel = screen.getByTestId("group-activity-panel");
    expect(panel).toHaveAttribute("data-view", "list");
    expect(panel).toHaveTextContent("正在执行（2）");
    // Removed Agent's historical activity is preserved
    expect(screen.getByTestId("group-activity-item-gtk_done_removed")).toHaveTextContent("已移出");

    // Filter bar is collapsed by default and opens on click
    expect(screen.queryByTestId("group-activity-filters")).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId("group-activity-filter-toggle"));
    expect(screen.getByTestId("group-activity-filters")).toBeInTheDocument();

    // Clicking an activity item switches to in-panel Detail View (does NOT close panel)
    fireEvent.click(screen.getByTestId("group-activity-item-gtk_run_1"));
    expect(screen.getByTestId("group-activity-panel")).toHaveAttribute("data-view", "detail");
    await waitFor(() => {
      expect(screen.getByTestId("group-activity-timeline")).toHaveTextContent("已阅读 3 个文件");
      expect(screen.getByTestId("group-activity-timeline")).toHaveTextContent("正在审查执行结果");
    });

    // Back button returns to list view preserving filter state
    fireEvent.click(screen.getByTestId("group-activity-back"));
    expect(screen.getByTestId("group-activity-panel")).toHaveAttribute("data-view", "list");
    expect(screen.getByTestId("group-activity-filters")).toBeInTheDocument();

    // Legacy task without trace shows explicit empty trace message
    fireEvent.click(screen.getByTestId("group-activity-item-gtk_done_removed"));
    await waitFor(() => {
      expect(screen.getByTestId("group-activity-empty-trace")).toHaveTextContent("暂无详细执行记录");
    });

    // More menu inside Detail View jumps to and highlights target message
    fireEvent.click(screen.getByTestId("group-activity-detail-more"));
    fireEvent.click(screen.getByRole("menuitem", { name: "定位关联消息" }));
    expect(screen.queryByTestId("group-activity-panel")).not.toBeInTheDocument();
    expect(screen.getByTestId("group-msg-m1")).toHaveAttribute("data-highlighted", "true");
  });

  it("renders user voice messages directly as Rare UI VoiceNote bubbles", async () => {
    const voiceMsg: GroupMessageItem = {
      ...MESSAGES[0],
      node_id: "m_voice",
      content: "",
      attachments: [
        {
          file_id: "file_voice_1",
          filename: "voice-8s-1700000000.webm",
          content_type: "audio/webm",
          size_bytes: 12345,
        },
      ],
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/groups/grp_1")) {
        return new Response(JSON.stringify(DETAIL), { status: 200 });
      }
      if (url.endsWith("/groups/grp_1/messages")) {
        return new Response(JSON.stringify([voiceMsg]), { status: 200 });
      }
      if (url.includes("/groups/grp_1/tasks")) {
        return new Response(JSON.stringify([]), { status: 200 });
      }
      if (url.includes("/files/file_voice_1/content")) {
        return new Response(new Blob(["fake-audio"], { type: "audio/webm" }), { status: 200 });
      }
      return new Response("{}", { status: 404 });
    });

    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    const createObjectURL = vi.fn(() => "blob:voice-1");
    URL.createObjectURL = createObjectURL;
    URL.revokeObjectURL = vi.fn();

    try {
      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      const { unmount } = render(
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
        expect(screen.getByTestId("group-bubble-m_voice")).toHaveAttribute("data-voice-bubble", "true");
      });
      await waitFor(() => {
        expect(createObjectURL).toHaveBeenCalled();
      });
      unmount();
    } finally {
      URL.createObjectURL = origCreate;
      URL.revokeObjectURL = origRevoke;
    }
  });

  it("keeps avatars, sender headers, and multi-party styling when group has only 2 participants", async () => {
    const twoPartyDetail = {
      ...DETAIL,
      members: [DETAIL.members[0]],
      agents: [DETAIL.agents[0]],
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/groups/grp_1")) {
        return new Response(JSON.stringify(twoPartyDetail), { status: 200 });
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
      expect(screen.getByTestId("group-chat-view")).toHaveAttribute("data-chat-mode", "multi");
    });

    // Top Dot title trigger remains visible
    expect(screen.getByTestId("group-title-activity-trigger")).toBeInTheDocument();
    // Message stream keeps the same avatar column, avatar, and sender header as multi-party groups
    expect(screen.getByTestId("group-msg-avatar-col-m2")).toBeInTheDocument();
    expect(screen.getByTestId("group-msg-avatar-m2")).toBeInTheDocument();
    expect(screen.getByTestId("group-msg-sender-header-m2")).toHaveTextContent("架构师");
    // Consecutive message m3 keeps avatar alignment column without duplicate avatar/header
    expect(screen.getByTestId("group-msg-avatar-col-m3")).toBeInTheDocument();
    expect(screen.queryByTestId("group-msg-avatar-m3")).not.toBeInTheDocument();
    expect(screen.queryByTestId("group-msg-sender-header-m3")).not.toBeInTheDocument();
  });

  it("in multi-party mode omits Agent badge, groups consecutive messages, and opens member popover on avatar/name click", async () => {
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
      expect(screen.getByTestId("group-chat-view")).toHaveAttribute("data-chat-mode", "multi");
    });

    // Self message m1 has no avatar column or sender header
    expect(screen.queryByTestId("group-msg-avatar-col-m1")).not.toBeInTheDocument();
    expect(screen.queryByTestId("group-msg-sender-header-m1")).not.toBeInTheDocument();

    // First Agent message m2 shows avatar & colored sender name, with NO yellow "Agent" badge
    const m2Header = screen.getByTestId("group-msg-sender-header-m2");
    expect(m2Header).toHaveTextContent("架构师");
    expect(m2Header).not.toHaveTextContent("Agent");
    expect(screen.getByTestId("group-msg-avatar-m2")).toBeInTheDocument();

    // Consecutive Agent message m3 keeps avatar alignment column but hides avatar & sender header
    expect(screen.getByTestId("group-msg-avatar-col-m3")).toBeInTheDocument();
    expect(screen.queryByTestId("group-msg-avatar-m3")).not.toBeInTheDocument();
    expect(screen.queryByTestId("group-msg-sender-header-m3")).not.toBeInTheDocument();

    // Clicking sender name opens lightweight member info popover with role description & model
    fireEvent.click(screen.getByTestId("group-msg-sender-name-m2"));
    const popover = screen.getByTestId("group-mention-info-popover");
    expect(popover).toHaveTextContent("架构师");
    expect(popover).toHaveTextContent("评审系统架构");
    expect(popover).toHaveTextContent("模型：default");
  });

  it("aligns collapsed and expanded group composer layout with regular PromptBox", async () => {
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

    const composer = await screen.findByTestId("group-pill-composer");
    expect(composer).toHaveAttribute("data-expanded", "false");
    // Send button matches PromptBox size-9 circle
    const sendBtn = screen.getByRole("button", { name: "发送群组消息" });
    expect(sendBtn.className).toContain("size-9");

    // Focusing textarea expands composer to match PromptBox 2-row expanded state
    const input = screen.getByPlaceholderText(/发送群组消息/);
    fireEvent.focus(input);
    expect(composer).toHaveAttribute("data-expanded", "true");
  });
});

describe("Group chat lifecycle", () => {
  function fixture(options: {
    messages?: () => unknown[];
    tasks?: unknown[];
    resolveBlock?: (path: string) => Response;
    post?: (body: { content: string; idempotency_key: string; reply_to_node_id: string | null }) => Response | Promise<Response>;
  } = {}) {
    const open = vi.fn();
    let events!: ReadableStreamDefaultController<Uint8Array>;
    let revoked = false;
    const reads = { messages: 0, tasks: 0, posts: 0 };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = new URL(String(input), "http://test").pathname;
      if (revoked || new Headers(init?.headers).get("Authorization") === "Bearer revoked") {
        return new Response("无权限", { status: 403 });
      }
      if (path.endsWith("/events")) return new Response(new ReadableStream({ start(c) { events = c; } }));
      if (init?.method === "POST") {
        reads.posts++;
        if (options.post) return options.post(JSON.parse(String(init.body)));
        return new Response("暂时无法发送", { status: 503 });
      }
      if (path.endsWith("/messages")) {
        reads.messages++;
        return Response.json(options.messages?.() ?? MESSAGES);
      }
      if (path.includes("/blocks/")) return options.resolveBlock?.(path) ?? new Response(null, { status: 403 });
      if (path.endsWith("/sessions")) return Response.json([]);
      if (path.endsWith("/tasks")) {
        reads.tasks++;
        return Response.json(options.tasks ?? []);
      }
      return Response.json(DETAIL);
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const view = (session: AuthSession, active = true, split = false) => (
      <QueryClientProvider client={client}>
        <ModalHostProvider>
          {active && <GroupChatView key={split ? "split" : "single"} canSplit compactHeader={split}
            session={session} groupId="grp_1" onOpenDrawer={vi.fn()}
            onOpenManagedSession={open} onSelectCitation={vi.fn()} />}
        </ModalHostProvider>
      </QueryClientProvider>
    );
    const result = render(view(SESSION));
    open.mockImplementation((_id, _branch, split) => { if (split) result.rerender(view(SESSION, true, true)); });
    return {
      reads, open,
      disconnect() { events.close(); },
      leave() { result.rerender(view(SESSION, false)); },
      back() { result.rerender(view(SESSION)); },
      deny() { revoked = true; },
      otherMember() {
        result.rerender(view({ ...SESSION, principalId: "usr_other", token: "revoked" }));
      },
      emit(type: string, count = 1) {
        events.enqueue(new TextEncoder().encode((`data: ${JSON.stringify({ type })}\n\n`).repeat(count)));
      },
    };
  }

  it("shows the running status once when the task is already visible in its session block", async () => {
    fixture({
      messages: () => [{ ...MESSAGES[1], blocks: [{
        block_id: "block_a", type: "execution_session", title: "核对台账", status: "running",
        task_id: "a", resource: { type: "conversation", id: "conv_a" },
      }] }],
      tasks: [{ task_id: "a", status: "RUNNING", owner_agent_id: MESSAGES[1].sender_id }],
    });
    await screen.findByText("核对台账");
    await screen.findByTestId("group-stop-button");
    expect(screen.queryByTestId("group-status-bubble")).toBeNull();
    expect(screen.getAllByText("执行中")).toHaveLength(1);
  });

  it("excludes legacy envelopes from both the timeline and resource actions", async () => {
    const resource = { type: "conversation", id: "conv_1" };
    const blocks = [{ type: "execution_session", block_id: "legacy", title: "旧会话", resource }];
    fixture({ messages: () => [
      MESSAGES[0], { ...MESSAGES[1], blocks, schema_version: undefined },
      { ...MESSAGES[2], blocks, schema_version: 2 }, { ...MESSAGES[1], node_id: "bad", blocks: null },
    ] });
    await screen.findByTestId("group-msg-m1");
    for (const id of ["m2", "m3", "bad"]) expect(screen.queryByTestId(`group-msg-${id}`)).toBeNull();
    expect(screen.queryByRole("button", { name: "打开旧会话" })).toBeNull();
  });

  it("rejects oversized block collections and ambiguous ids across task groups", () => {
    const items = Array.from({ length: 21 }, (_, i) => ({
      block_id: `item_${i}`, type: "execution_session", title: "核验",
      resource: { type: "conversation", id: `conv_${i}` },
    }));
    const group = { type: "task_group", block_id: "group", title: "任务", items: items.slice(0, 12) };
    expect(parseGroupBlocks(items.slice(0, 20))).toHaveLength(20);
    expect(parseGroupBlocks([group])[0].type).toBe("task_group");
    expect(parseGroupBlocks(items)).toEqual([]);
    expect(parseGroupBlocks([{ ...group, items: items.slice(0, 13) }])).toEqual([]);
    expect(parseGroupBlocks([items[0], group])).toEqual([]);
    expect(parseGroupBlocks([group, { ...group, block_id: "other" }])).toEqual([]);
  });

  it("counts uncertain results separately and shows execution phases", async () => {
    const items = ["unverified", "cleanup_pending", "analysis_ready", "partial_success", "waiting_authorization"].map((status, i) => ({
      type: "execution_session", block_id: `item_${i}`, title: "核验", status, phase: i === 4 ? "同步审批记录" : undefined,
      resource: { type: "conversation", id: `conv_${i}` },
    }));
    fixture({ messages: () => [{ ...MESSAGES[1], blocks: [{ type: "task_group", block_id: "group", title: "核验任务", items }] }] });
    fireEvent.click(await screen.findByText("核验任务"));
    for (const count of ["待核实 2", "已整理 1", "部分成功 1", "等待 1"]) expect(screen.getByText(count)).toBeVisible();
    expect(screen.getByText(/同步审批记录/)).toBeVisible();
    expect(screen.getByText("待授权")).toBeVisible();
  });

  it("keeps the latest message visible after the group is narrowed again", async () => {
    const resize = new Map<Element, () => void>();
    const observer = window.ResizeObserver;
    window.ResizeObserver = class extends observer {
      constructor(private cb: ResizeObserverCallback) { super(cb); }
      observe(element: Element) {
        resize.set(element, () => this.cb([], this));
      }
    };
    try {
      fixture();
      await screen.findByTestId("group-msg-m3");
      const list = screen.getByLabelText("群组消息");
      let height = 900;
      Object.defineProperties(list, { scrollHeight: { get: () => height }, clientHeight: { value: 400 } });
      fireEvent.scroll(list, { target: { scrollTop: 500 } });
      height = 1030;
      resize.get(screen.getByTestId("group-chat-content-container"))?.();
      expect(list.scrollTop).toBeGreaterThanOrEqual(630);
      height = 1210;
      resize.get(list)?.();
      expect(list.scrollTop).toBeGreaterThanOrEqual(810);
      let anchorTop = -10;
      vi.spyOn(screen.getByTestId("group-msg-m2"), "getBoundingClientRect")
        .mockImplementation(() => new DOMRect(0, anchorTop, 100, 60));
      fireEvent.scroll(list, { target: { scrollTop: 101 } });
      height = 1500;
      anchorTop += 92;
      resize.get(list)?.();
      expect(list.scrollTop).toBe(193);
    } finally {
      window.ResizeObserver = observer;
    }
  });

  it("opens the selected same-name task by verified branch and refreshes its status in place", async () => {
    const task = (n: number, status: string) => ({
      block_id: `child_${n}`, type: "execution_session", title: "验证发布", status, agent_name: "测试官",
      resource: { type: "conversation", id: `conv_${n}`, branch_id: `br_${n}` },
    });
    let status = "running";
    const { open, emit, disconnect } = fixture({
      messages: () => [{ ...MESSAGES[1], schema_version: 1, blocks: [
        { block_id: "tasks", type: "task_group", title: "发布任务", items: [task(1, "completed"), task(2, status)] },
      ] }],
      resolveBlock: path => path === "/api/v1/groups/grp_1/messages/m2/blocks/child_2"
        ? Response.json(task(2, status)) : new Response(null, { status: 404 }),
    });
    await screen.findByTestId("group-bubble-m2");
    expect(screen.getByText("发布任务").closest("details")).not.toHaveAttribute("open");
    fireEvent.click(screen.getByText("发布任务"));
    fireEvent.click(screen.getAllByRole("button", { name: "打开验证发布" })[1]);
    await waitFor(() => expect(open).toHaveBeenCalledWith("conv_2", "br_2", false));
    status = "waiting_authorization";
    emit("managed_session_updated", 5);
    await screen.findByText("待授权");
    status = "failed";
    disconnect();
    await screen.findByText("失败 1", {}, { timeout: 1800 });
    expect(screen.getAllByRole("button", { name: "打开验证发布" })).toHaveLength(2);
  });

  it("keeps the expanded task, draft, selection and scroll when the first split remounts the group in one commit", async () => {
    const task = { block_id: "task", type: "execution_session", title: "核对审批分支", status: "completed",
      resource: { type: "conversation", id: "conv_2", branch_id: "br_2" } };
    const { open, back } = fixture({
      messages: () => [MESSAGES[0], { ...MESSAGES[1], schema_version: 1, reply_to_node_id: "m1", blocks: [
        { block_id: "tasks", type: "task_group", title: "审批任务", items: [task] },
      ] }],
      resolveBlock: () => Response.json(task),
    });
    fireEvent.click(await screen.findByText("审批任务"));
    const input = screen.getByRole("textbox") as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: "请保留草稿，暂不发布。" } });
    input.setSelectionRange(1, 4);
    fireEvent.scroll(screen.getByLabelText("群组消息"), { target: { scrollTop: 134 } });
    fireEvent.click(screen.getByRole("button", { name: "在新分屏中打开核对审批分支" }));
    await waitFor(() => expect(open).toHaveBeenCalledWith("conv_2", "br_2", true));
    expect(input.isConnected).toBe(false);
    const restored = await screen.findByRole("textbox");
    expect(restored).toHaveValue("请保留草稿，暂不发布。");
    expect(restored).toHaveProperty("selectionStart", 1);
    expect(restored).toHaveProperty("selectionEnd", 4);
    expect(screen.getByLabelText("群组消息").scrollTop).toBe(134);
    expect(screen.getByRole("button", { name: "打开核对审批分支" })).toHaveAttribute("aria-current", "true");
    expect(screen.getByText("审批任务").closest("details")).toHaveAttribute("open");
    expect(screen.queryByTestId("group-quote-m2")).toBeNull();
    fireEvent.change(restored, { target: { value: "补充草稿" } });
    back();
    expect(await screen.findByRole("textbox")).toHaveValue("补充草稿");
    expect(screen.getByText("审批任务").closest("details")).toHaveAttribute("open");
  });

  it("rejects revoked, redirected and malformed resource links", async () => {
    const item = { type: "execution_session", title: "发布验证", block_id: "valid",
      resource: { type: "conversation", id: "conv_1", branch_id: "br_1" } };
    const { open } = fixture({
      messages: () => [{ ...MESSAGES[1], schema_version: 1, blocks: [
        item, { ...item, block_id: "gone", title: "已移除" },
        { ...item, block_id: "bad", resource: { type: "conversation", id: "https://example.org" } },
      ] }],
      resolveBlock: path => path.endsWith("/gone") ? new Response(null, { status: 403 }) :
        Response.json({ ...item, resource: { ...item.resource, branch_id: "br_2" } }),
    });
    await screen.findByTestId("group-bubble-m2");
    expect(screen.getAllByRole("button", { name: "打开发布验证" })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "打开发布验证" }));
    fireEvent.click(screen.getByRole("button", { name: "打开已移除" }));
    await waitFor(() => expect(screen.getAllByText("资源不可用")).toHaveLength(3));
    expect(open).not.toHaveBeenCalled();
  });

  it("restores the same member's group draft, selection and scroll position after returning", async () => {
    const { leave, back } = fixture();
    await screen.findByTestId("group-bubble-m1");
    const input = screen.getByRole("textbox") as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: "未发送草稿" } });
    input.setSelectionRange(1, 3);
    const list = screen.getByLabelText("群组消息");
    fireEvent.scroll(list, { target: { scrollTop: 280 } });
    leave();
    back();
    await screen.findByTestId("group-bubble-m1");
    expect(screen.getByRole("textbox")).toHaveValue("未发送草稿");
    expect(screen.getByRole("textbox")).toHaveProperty("selectionStart", 1);
    expect(screen.getByLabelText("群组消息").scrollTop).toBe(280);
  });

  it("does not reuse a draft or cached messages when another member opens the same group", async () => {
    const { otherMember } = fixture();
    await screen.findByTestId("group-bubble-m1");
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "未发送" } });
    otherMember();
    expect(screen.queryByTestId("group-bubble-m1")).toBeNull();
    expect(screen.queryByDisplayValue("未发送")).toBeNull();
    await screen.findByTestId("group-detail-error");
  });

  it("coalesces a reaction burst into one message refresh and does not fetch tasks", async () => {
    const { reads, emit } = fixture();
    await screen.findByTestId("group-bubble-m1");
    emit("reaction_updated", 250);
    await waitFor(() => expect(reads.messages).toBeGreaterThan(1));
    expect(reads.messages).toBe(2);
    expect(reads.tasks).toBe(1);
  });

  it("hides cached messages after the server revokes access", async () => {
    const { deny, emit } = fixture();
    await screen.findByTestId("group-bubble-m1");
    deny();
    emit("message_created");
    await screen.findByTestId("group-detail-error");
    expect(screen.queryByTestId("group-bubble-m1")).toBeNull();
  });

  it("preserves a group send key across a lost response and remount, then rotates after success or editing", async () => {
    const keys: string[] = [];
    const { leave, back } = fixture({ post(body) {
      keys.push(body.idempotency_key);
      if (keys.length === 2) return Response.json({ tasks: [] });
      return new Response("断线", { status: 503 });
    } });
    const send = () => fireEvent.keyDown(screen.getByRole("textbox"), { key: "Enter" });
    fireEvent.change(await screen.findByRole("textbox"), { target: { value: "核对" } });
    send();
    leave();
    back();
    await screen.findByDisplayValue("核对");
    send();
    await waitFor(() => expect(screen.queryByTestId("group-stop-button")).toBeNull());
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "核对" } });
    send();
    await screen.findByText("断线");
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "修订" } });
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "核对" } });
    send();
    await screen.findByText("断线");
    expect(keys).toHaveLength(4);
    expect(keys[0]).toMatch(/^\S{1,128}$/);
    expect(keys[1]).toBe(keys[0]);
    expect(new Set([keys[0], keys[2], keys[3]]).size).toBe(3);
  });

  it("reuses a quote send key only for an unchanged comment on the same message", async () => {
    const keys: string[] = [];
    const { reads, otherMember } = fixture({ post(body) {
      expect(body.reply_to_node_id).toBe("m2");
      keys.push(body.idempotency_key);
      return new Response("断线" + keys.length, { status: 503 });
    } });
    const bubble = await screen.findByTestId("group-bubble-m2");
    const range = document.createRange();
    range.selectNodeContents(bubble);
    range.getBoundingClientRect = () => new DOMRect(100, 100, 150, 20);
    window.getSelection()!.addRange(range);
    fireEvent.mouseUp(bubble);
    fireEvent.click(await screen.findByTestId("chat-selection-comment-btn"));
    const input = await screen.findByLabelText("输入评论内容");
    for (const [index, comment] of ["确认", "确认", "修订"].entries()) {
      fireEvent.change(input, { target: { value: comment } });
      fireEvent.click(screen.getByTestId("quote-comment-send-btn"));
      await screen.findByText("断线" + (index + 1));
    }
    expect(reads.posts).toBe(3);
    expect(keys[0]).toMatch(/^\S{1,128}$/);
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[0]);
    otherMember();
    await waitFor(() => expect(screen.queryByTestId("quote-comment-modal")).toBeNull());
  });

  it("keeps IME confirmation separate from sending and restores a failed draft", async () => {
    const { reads } = fixture();
    const input = await screen.findByRole("textbox");
    fireEvent.change(input, { target: { value: "检查中文输入" } });
    fireEvent.keyDown(input, { key: "Enter", isComposing: true, keyCode: 229 });
    expect(reads.posts).toBe(0);
    fireEvent.keyDown(input, { key: "Enter" });
    await screen.findByText("暂时无法发送");
    expect(reads.posts).toBe(1);
    expect(input).toHaveValue("检查中文输入");
  });

  it("renders Discord-style right-aligned reply quote above self bubble and jumps to Agent target", async () => {
    const replyMessages: GroupMessageItem[] = [
      MESSAGES[1],
      {
        ...MESSAGES[0],
        node_id: "m_self_reply",
        reply_to_node_id: "m2",
        content: "收到，我会按建议推进。",
        created_at: "2026-06-01T10:02:00Z",
      },
    ];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input instanceof Request ? input.url : String(input);
      if (url.endsWith("/groups/grp_1")) return new Response(JSON.stringify(DETAIL), { status: 200 });
      if (url.includes("/groups/grp_1/messages")) return new Response(JSON.stringify(replyMessages), { status: 200 });
      if (url.includes("/groups/grp_1/tasks")) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes("/models")) return new Response(JSON.stringify([]), { status: 200 });
      return new Response("{}", { status: 200 });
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

    const selfQuote = await screen.findByTestId("group-quote-m_self_reply");
    const selfBubble = screen.getByTestId("group-bubble-m_self_reply");
    expect(selfBubble.contains(selfQuote)).toBe(false);
    expect(selfQuote).toHaveAttribute("data-reply-align", "right");
    expect(selfQuote).toHaveAttribute("data-reply-target", "m2");
    expect(screen.getByTestId("group-quote-author-m_self_reply")).toHaveTextContent("架构师");
    expect(screen.getByTestId("group-quote-avatar-m_self_reply").querySelector("svg")).toBeInTheDocument();

    fireEvent.click(selfQuote);
    expect(screen.getByTestId("group-msg-m2")).toHaveAttribute("data-highlighted", "true");
    expect(screen.getByTestId("group-bubble-m2")).toHaveAttribute("data-spotlight", "true");
  });

  it("strips Markdown syntax cleanly in composer reply summary and skips scrolling when target bubble is already visible", async () => {
    const mdMessages: GroupMessageItem[] = [
      {
        ...MESSAGES[1],
        node_id: "m_md",
        content: "### 方案总结\n- **协作推进**：查看 [架构文档](https://example.com) 与 `group_service.py`",
      },
    ];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input instanceof Request ? input.url : String(input);
      if (url.endsWith("/groups/grp_1")) return new Response(JSON.stringify(DETAIL), { status: 200 });
      if (url.includes("/groups/grp_1/messages")) return new Response(JSON.stringify(mdMessages), { status: 200 });
      if (url.includes("/groups/grp_1/tasks")) return new Response(JSON.stringify([]), { status: 200 });
      if (url.includes("/models")) return new Response(JSON.stringify([]), { status: 200 });
      return new Response("{}", { status: 200 });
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

    const actions = await screen.findByTestId("group-msg-actions-m_md");
    fireEvent.click(actions.querySelector('button[aria-label="引用回复"]')!);

    const excerpt = await screen.findByTestId("group-composer-reply-excerpt");
    expect(excerpt.textContent).toBe("方案总结 协作推进：查看 架构文档 与 group_service.py");

    // Simulate target bubble already fully visible inside the scroll container's safe band -> no scrollIntoView call
    const scroller = screen.getByLabelText("群组消息");
    const bubble = screen.getByTestId("group-bubble-m_md");
    const scrollSpy = vi.fn();
    bubble.scrollIntoView = scrollSpy;
    vi.spyOn(scroller, "getBoundingClientRect").mockReturnValue({
      top: 0, bottom: 800, left: 0, right: 1000, width: 1000, height: 800, x: 0, y: 0, toJSON: () => ({}),
    });
    vi.spyOn(bubble, "getBoundingClientRect").mockReturnValue({
      top: 300, bottom: 380, left: 100, right: 500, width: 400, height: 80, x: 100, y: 300, toJSON: () => ({}),
    });

    fireEvent.click(screen.getByTestId("group-composer-reply-jump"));
    expect(scrollSpy).not.toHaveBeenCalled();
    expect(bubble).toHaveAttribute("data-spotlight", "true");
  });
});


it("only opens revalidated manual guidance in the matching platform surface", () => {
  const item = { type: "manual_action", title: "安装与授权连接器", block_id: "hint", reason: "需要本人授权",
    resource: { type: "manual_action", id: "authorize_connector", group_id: "grp_1", destination: "connectors" } };
  const [selected] = parseGroupBlocks([item]);
  expect(selected.type).toBe("manual_action");
  if (selected.type === "error" || selected.type === "task_group") throw new Error("missing hint");
  expect(verifiedBlock(item, selected, "ws_org")).toMatchObject(item);
  for (const changed of [{ group_id: "grp_else" }, { destination: "skills" }, { destination: "https://example.org" }]) {
    expect(() => verifiedBlock({ ...item, resource: { ...item.resource, ...changed } }, selected, "ws_org")).toThrow();
  }
  expect(parseGroupBlocks([{ ...item, resource: { ...item.resource, destination: "unknown" } }])[0].type).toBe("error");
});
